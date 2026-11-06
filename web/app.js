"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

const CORNERS = ["nw", "ne", "se", "sw"];
const CORNER_LABELS = { nw: "左上角 (NW)", ne: "右上角 (NE)", se: "右下角 (SE)", sw: "左下角 (SW)" };
const MODE_NAMES = { pace: "配速跑道", random_walk: "随机游走", route: "路线播放" };

const S = {
  config: null,
  status: null,
  devices: [],
  routes: [],
  presets: [],
  routeSelected: null,
  viewing: "home",
  run: { active: false, mode: null, info: null, state: { tick: 0, dist: 0, elapsed: 0, lat: null, lng: null, lap: null } },
  trail: [],
  calib: null,
  calibStep: 20,
  log: [],
};

/* ==================== 基础工具 ==================== */

async function api(path, opts = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch (e) { /* ignore */ }
    throw new Error(msg);
  }
  if (res.status === 204) return null;
  return res.json();
}

let toastTimer = null;
function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), 3200);
}

function fmtTime(sec) {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

function distMeters(a, b) {
  const dLat = (b.lat - a.lat) * 111320;
  const dLng = (b.lng - a.lng) * 111320 * Math.cos(((a.lat + b.lat) / 2) * Math.PI / 180);
  return Math.hypot(dLat, dLng);
}

function addLog(msg) {
  const line = `[${new Date().toLocaleTimeString("zh-CN", { hour12: false })}] ${msg}`;
  S.log.push(line);
  if (S.log.length > 200) S.log.shift();
  const el = $("#log");
  el.textContent = S.log.join("\n");
  el.scrollTop = el.scrollHeight;
  const r = $("#run-info");
  r.textContent = S.log.slice(-60).join("\n");
  r.scrollTop = r.scrollHeight;
}

/* ==================== 画布 ==================== */

function drawCanvas(canvas, coords, opts = {}) {
  const ns = "http://www.w3.org/2000/svg";
  const w = 600, h = 330, pad = 40;
  canvas.replaceChildren();
  const append = (tag, attrs, text) => {
    const el = document.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
    if (text !== undefined) el.textContent = text;
    canvas.appendChild(el);
    return el;
  };
  for (let x = 0; x < w; x += 30) {
    append("path", { d: `M${x} 0V${h}`, stroke: "var(--plot-grid, #e6ede3)", "stroke-width": .7 });
  }
  for (let y = 0; y < h; y += 30) {
    append("path", { d: `M0 ${y}H${w}`, stroke: "var(--plot-grid, #e6ede3)", "stroke-width": .7 });
  }
  const pts = [...(coords || []), ...(opts.include || []), ...(opts.trail || []), opts.point]
    .filter((p) => p && Number.isFinite(p.lat) && Number.isFinite(p.lng));
  if (!pts.length) {
    append("text", { x: w / 2, y: h / 2, fill: "var(--plot-muted, #84958a)", "text-anchor": "middle", "font-size": 13 }, opts.empty || "暂无数据");
    return;
  }
  const lats = pts.map((p) => p.lat), lngs = pts.map((p) => p.lng);
  const minLat = Math.min(...lats), minLng = Math.min(...lngs);
  const spanLat = Math.max(Math.max(...lats) - minLat, 1e-6);
  const spanLng = Math.max(Math.max(...lngs) - minLng, 1e-6);
  const longitudeScale = Math.cos((minLat + spanLat / 2) * Math.PI / 180);
  const scale = Math.min((w - 2 * pad) / (spanLng * longitudeScale), (h - 2 * pad) / spanLat);
  const X = (lng) => (w - spanLng * longitudeScale * scale) / 2 + (lng - minLng) * longitudeScale * scale;
  const Y = (lat) => (h + spanLat * scale) / 2 - (lat - minLat) * scale;
  const path = (points, color, closed = false) => {
    if (!points?.length) return;
    append("path", {
      d: points.map((p, i) => `${i ? "L" : "M"}${X(p.lng)} ${Y(p.lat)}`).join(" ") + (closed ? " Z" : ""),
      fill: closed ? "var(--plot-fill, #287c6008)" : "none", stroke: color, "stroke-width": 2.5,
      "stroke-linecap": "round", "stroke-linejoin": "round",
    });
  };
  path(coords, opts.color || "var(--plot-line, #879b8b)", opts.closed);
  path(opts.trail, "var(--plot-green, #288365)");
  for (const [key, point] of Object.entries(opts.corners || {})) {
    append("circle", { cx: X(point.lng), cy: Y(point.lat), r: 4, fill: opts.doneCorners?.includes(key) ? "var(--plot-green, #288365)" : "var(--plot-line, #879b8b)" });
    append("text", { x: X(point.lng), y: Y(point.lat) - 12, fill: "var(--plot-muted, #748779)", "text-anchor": "middle", "font-size": 11 }, key.toUpperCase());
  }
  if (opts.markStart && coords?.length) {
    append("circle", { cx: X(coords[0].lng), cy: Y(coords[0].lat), r: 5, fill: "white", stroke: "var(--plot-green, #288365)", "stroke-width": 2 });
  }
  if (opts.point) {
    const attrs = { cx: X(opts.point.lng), cy: Y(opts.point.lat) };
    append("circle", { ...attrs, r: 13, fill: "var(--plot-halo, #28836525)" });
    append("circle", { ...attrs, r: 5, fill: "var(--plot-green, #288365)", stroke: "white", "stroke-width": 2 });
  }
}

/* ==================== 视图 ==================== */

function show(view) {
  S.viewing = view;
  const headings = {
    home: ["设备概览", "连接你的设备，开启下一段探索。"],
    pace: ["配速跑道", "设定你的节奏，让每一圈都恰到好处。"],
    walk: ["随机游走", "在选定区域内，自然地探索每一个方向。"],
    route: ["路线播放", "选择或导入路线，重现一段完整的旅程。"],
    calibrate: ["校准场地", "精确标记四个角，为你的轨迹建立起点。"],
    presets: ["场地预设", "保存常用场地，让下一次出发更简单。"],
    run: ["运行仪表盘", "实时查看轨迹、配速与运行进度。"],
  };
  $("#page-title").textContent = headings[view][0];
  $("#breadcrumb-title").textContent = headings[view][0];
  $("#page-description").textContent = headings[view][1];
  $$(".nav-item").forEach((b) => {
    if (b.dataset.view === view) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  $$(".view").forEach((v) => v.classList.toggle("active", v.id === "view-" + view));
  if (view === "pace") refreshPreview("pace");
  if (view === "walk") refreshPreview("walk");
  if (view === "route") refreshPreview("route");
  if (view === "calibrate") renderCalib();
  if (view === "presets") renderPresets();
}

/* ==================== 状态 / 顶栏 ==================== */

function updateTopbar() {
  const st = S.status || {};
  const dev = st.device;
  $("#device-chip").textContent = dev
    ? `${dev.name || dev.product_type} · iOS ${dev.os_version}`
    : "未连接设备";
  $("#device-chip").classList.toggle("ok", !!dev);

  const tunnel = st.tunnel;
  const tchip = $("#tunnel-chip");
  if (tunnel) {
    tchip.textContent = `隧道 ${tunnel[0]}:${tunnel[1]}`;
    tchip.classList.remove("hidden");
  } else {
    tchip.classList.add("hidden");
  }

  $("#conn-state").textContent = st.running
    ? "运行中"
    : st.connected ? "已连接" : "待连接";

  $(".sidebar-foot").classList.toggle("connected", !!st.connected);
  const connected = !!st.connected;
  $("#btn-connect").classList.toggle("hidden", connected);
  $("#btn-disconnect").classList.toggle("hidden", !connected);
  $("#btn-stop").classList.toggle("hidden", !st.running);
  $("#btn-run-stop").classList.toggle("hidden", !st.running);
  $("#btn-run-back").classList.toggle("hidden", st.running);

  $$(".btn-start").forEach((b) => { if (!connected) b.disabled = true; });
  $("#btn-start-pace").disabled = !connected;
  $("#btn-start-walk").disabled = !connected;
  $("#btn-start-route").disabled = !connected || !S.routeSelected;
}

async function refreshStatus(initial = false) {
  const st = await api("/api/status");
  S.status = st;
  S.config = st.config;
  S.calib = st.calibration;
  if (initial) syncInputs();
  updateTopbar();
  if (st.running) {
    S.run.active = true;
    S.run.mode = st.mode;
    S.run.state = st.state;
    if (S.viewing !== "run") show("run");
  }
  if (!st.connected && S.viewing === "calibrate" && S.calib && !S.calib.active) {
    renderCalib();
  }
}

async function refreshDevices() {
  try {
    S.devices = await api("/api/devices");
  } catch (e) {
    S.devices = [];
  }
  renderDevices();
}

function renderDevices() {
  const el = $("#device-list");
  if (!S.devices.length) {
    el.innerHTML = '<div class="device-empty"><div class="empty-icon"><svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="6" y="2" width="12" height="20" rx="3"/><path d="M10 5h4m-3 14h2"/></svg></div><b>等待你的 iPhone</b><p>通过 USB 连接设备并解锁屏幕，<br>在手机上选择「信任此电脑」。</p><span class="empty-status"><span class="status-dot"></span>尚未发现设备</span></div>';
    return;
  }
  const connectedSerial = S.status?.device?.udid;
  el.innerHTML = "";
  for (const d of S.devices) {
    const div = document.createElement("div");
    div.className = "device";
    const isThis = connectedSerial === d.serial;
    div.innerHTML = `
      <div style="font-size:22px"><svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="6" y="2" width="12" height="20" rx="3"/><path d="M10 5h4m-3 14h2"/></svg></div>
      <div class="info">
        <div class="name">${d.device_name || "?"}</div>
        <div class="meta">${d.product_type || "?"} · iOS ${d.product_version || "?"} · ${d.connection_type || ""}</div>
      </div>
      ${isThis ? '<span class="check">已连接</span>' : `<button class="btn small" data-udid="${d.serial}">连接</button>`}
    `;
    if (!isThis) {
      div.querySelector("button").onclick = () => connect(d.serial);
    }
    el.appendChild(div);
  }
}

async function connect(udid = null) {
  $("#btn-connect").disabled = true;
  addLog("正在建立连接（如需管理员密码，请在终端输入）…");
  try {
    const res = await api("/api/connect", { method: "POST", body: JSON.stringify({ udid }) });
    addLog(`已连接: ${res.device.product_type} (iOS ${res.device.os_version})`);
    toast("设备已连接");
  } catch (e) {
    toast("连接失败: " + e.message);
    addLog("连接失败: " + e.message);
  }
  $("#btn-connect").disabled = false;
  await refreshStatus();
  await refreshDevices();
}

async function disconnect() {
  await api("/api/disconnect", { method: "POST" });
  addLog("已断开连接");
  await refreshStatus();
  await refreshDevices();
}

/* ==================== 配置 ==================== */

function syncInputs() {
  if (!S.config) return;
  $$("input[data-path]").forEach((input) => {
    const path = input.dataset.path;
    let value;
    if (path.endsWith("duration_minutes")) {
      value = ((S.config.random_walk?.duration_seconds ?? 1800) / 60).toFixed(1);
      value = String(parseFloat(value));
    } else {
      let v = S.config;
      for (const p of path.split(".")) v = v ? v[p] : undefined;
      value = v;
    }
    if (value != null) input.value = value;
  });
  renderCornerSummary();
}

function bindConfigInputs() {
  $$("input[data-path]").forEach((input) => {
    input.addEventListener("change", async () => {
      const path = input.dataset.path;
      const value = parseFloat(input.value);
      if (Number.isNaN(value)) return;
      let patch;
      if (path.endsWith("duration_minutes")) {
        patch = { random_walk: { duration_seconds: Math.round(value * 60) } };
      } else if (path.includes(".")) {
        const [k, sub] = path.split(".");
        patch = { [k]: { [sub]: value } };
      } else {
        patch = { [path]: value };
      }
      try {
        S.config = await api("/api/config", { method: "PUT", body: JSON.stringify(patch) });
        syncInputs();
        if (S.viewing === "pace") refreshPreview("pace");
      } catch (e) {
        toast(e.message);
      }
    });
  });
}

function renderCornerSummary() {
  const corners = S.config?.random_walk?.corners || {};
  const lines = CORNERS.map((k) => {
    const c = corners[k];
    return c ? `${k.toUpperCase()}: ${c.lat.toFixed(6)}, ${c.lng.toFixed(6)}` : `${k.toUpperCase()}: 未设置`;
  });
  const text = lines.join("\n");
  $("#pace-corners").textContent = text;
  $("#walk-corners").textContent = text;
}

/* ==================== 预览 ==================== */

async function refreshPreview(mode) {
  if (mode === "pace") {
    const canvas = $("#canvas-pace");
    try {
      const res = await api("/api/track/preview?mode=pace");
      drawCanvas(canvas, res.coords, { closed: true, color: "var(--plot-green, #288365)", markStart: true });
    } catch (e) {
      drawCanvas(canvas, [], { empty: e.message });
    }
  } else if (mode === "walk") {
    const canvas = $("#canvas-walk");
    try {
      const res = await api("/api/track/preview?mode=random_walk");
      drawCanvas(canvas, res.coords, { closed: true, color: "var(--plot-yellow, #b58b30)" });
    } catch (e) {
      drawCanvas(canvas, [], { empty: e.message });
    }
  } else if (mode === "route") {
    const canvas = $("#canvas-route");
    if (!S.routeSelected) {
      drawCanvas(canvas, [], { empty: "请选择一条路线" });
      return;
    }
    try {
      const res = await api(`/api/track/preview?mode=route&route=${encodeURIComponent(S.routeSelected)}`);
      drawCanvas(canvas, res.coords, { color: "var(--plot-blue, #4485aa)" });
    } catch (e) {
      drawCanvas(canvas, [], { empty: e.message });
    }
  }
}

/* ==================== 运行 ==================== */

async function startRun(mode) {
  try {
    await api("/api/run/start", {
      method: "POST",
      body: JSON.stringify({ mode, route: mode === "route" ? S.routeSelected : null }),
    });
  } catch (e) {
    toast(e.message);
  }
}

async function stopRun() {
  try {
    await api("/api/run/stop", { method: "POST" });
  } catch (e) {
    toast(e.message);
  }
}

function applyProgress(p) {
  S.run.state = p;
  S.trail.push({ lat: p.lat, lng: p.lng });
  if (S.trail.length > 4000) S.trail.shift();
  S.run.active = true;

  $("#run-dist").textContent = Math.round(p.dist);
  $("#run-time").textContent = fmtTime(p.elapsed);
  $("#run-tick").textContent = p.tick;
  const pace = p.dist > 0 && p.elapsed > 0 ? (p.elapsed / 60) / (p.dist / 1000) : null;
  $("#run-pace").textContent = pace ? pace.toFixed(1) : "--";
  $("#run-coord").textContent = `${p.lat.toFixed(8)}, ${p.lng.toFixed(8)}`;

  const lapDist = S.run.info?.lap_dist;
  if (lapDist) $("#run-lap").textContent = Math.floor(p.dist / lapDist) + 1;
  else if (p.lap) $("#run-lap").textContent = p.lap;

  const duration = S.run.info?.duration || S.config?.random_walk?.duration_seconds || 0;
  const pct = duration > 0 ? Math.min(100, (p.elapsed / duration) * 100) : Math.min(100, (p.tick / 5000) * 100);
  $("#run-bar").style.width = pct.toFixed(1) + "%";

  scheduleRunDraw();
}

let runDrawPending = false;
function scheduleRunDraw() {
  if (runDrawPending) return;
  runDrawPending = true;
  requestAnimationFrame(() => {
    runDrawPending = false;
    drawCanvas($("#canvas-run"), S.run.previewCoords || [], {
      trail: S.trail,
      point: S.run.state.lat != null ? { lat: S.run.state.lat, lng: S.run.state.lng } : null,
      color: "var(--plot-line, #3a4150)",
      markStart: false,
      empty: "等待定位点…",
    });
  });
}

function finishRun(data) {
  S.run.active = false;
  const p = S.run.state;
  addLog(`完成：${data.tick} 次定位，${Math.round(data.total_dist)}m，耗时 ${fmtTime(data.elapsed)}`);
  toast(`完成：${Math.round(data.total_dist)} 米`);
  updateTopbar();
  refreshStatus();
}

/* ==================== SSE ==================== */

function connectSSE() {
  const es = new EventSource("/api/events");
  es.onmessage = (ev) => {
    let e;
    try { e = JSON.parse(ev.data); } catch (err) { return; }
    handleEvent(e);
  };
  es.onerror = () => { /* EventSource 自动重连 */ };
}

function handleEvent(e) {
  switch (e.type) {
    case "started":
      S.run.mode = e.mode;
      S.run.active = true;
      S.run.info = null;
      S.run.previewCoords = null;
      S.trail = [];
      S.run.state = { tick: 0, dist: 0, elapsed: 0, lat: null, lng: null, lap: null };
      $("#run-title").textContent = MODE_NAMES[e.mode] + " 运行中";
      $("#run-mode-chip").textContent = MODE_NAMES[e.mode] || e.mode;
      $("#run-dist").textContent = "0";
      $("#run-pace").textContent = "--";
      $("#run-time").textContent = "0:00";
      $("#run-tick").textContent = "0";
      $("#run-lap").textContent = "—";
      $("#run-bar").style.width = "0%";
      addLog(`开始 ${MODE_NAMES[e.mode] || e.mode}`);
      show("run");
      updateTopbar();
      refreshStatus();
      loadRunPreview(e.mode);
      break;
    case "info":
      S.run.info = e.data;
      if (e.mode === "pace") {
        addLog(`配速 ${e.data.pace_min_per_km} min/km，圈长 ${Math.round(e.data.lap_dist)}m，时长 ${Math.round(e.data.duration / 60)}min`);
      } else if (e.mode === "random_walk") {
        addLog(`速度 ${e.data.speed_ms} m/s，时长 ${Math.round(e.data.duration / 60)}min`);
      } else {
        addLog(`路线 ${e.data.name}，${e.data.points} 点 × ${e.data.loop_count} 圈`);
      }
      break;
    case "progress":
      applyProgress(e);
      break;
    case "done":
      finishRun(e.data);
      break;
    case "error":
      addLog("错误: " + e.message);
      toast(e.message);
      break;
    case "status":
    case "config":
      refreshStatus();
      refreshDevices();
      break;
    case "calibrate":
      S.calib = e.data;
      if (S.viewing === "calibrate" || e.data.active) renderCalib();
      break;
    default:
      break;
  }
}

async function loadRunPreview(mode) {
  try {
    if (mode === "route" && S.routeSelected) {
      const res = await api(`/api/track/preview?mode=route&route=${encodeURIComponent(S.routeSelected)}`);
      S.run.previewCoords = res.coords;
    } else if (mode === "pace" || mode === "walk") {
      const res = await api(`/api/track/preview?mode=${mode}`);
      S.run.previewCoords = res.coords;
    }
  } catch (e) { /* 预览失败不影响运行 */ }
  scheduleRunDraw();
}

/* ==================== 校准 ==================== */

function renderCalib() {
  const c = S.calib;
  const startPanel = $("#calib-start");
  const panel = $("#calib-panel");
  const canvas = $("#canvas-calib");

  if (!c || !c.active) {
    startPanel.classList.remove("hidden");
    panel.classList.add("hidden");
    $("#calib-source").textContent = c?.source || (S.config?.last_location ? "上次位置（未校准）" : "—");
    const corners = S.config?.random_walk?.corners || {};
    drawCanvas(canvas, CORNERS.map((k) => corners[k]).filter(Boolean), {
      closed: true, color: "var(--plot-muted, #8b93a3)", corners, empty: "还没有矩形数据",
    });
    return;
  }

  startPanel.classList.add("hidden");
  panel.classList.remove("hidden");
  $("#calib-step-label").textContent = `${c.index + 1}/${c.total} · ${c.label}`;
  $("#calib-source2").textContent = c.source;
  $("#calib-lat").textContent = c.lat.toFixed(8);
  $("#calib-lng").textContent = c.lng.toFixed(8);

  const prevKey = c.index > 0 ? CORNERS[c.index - 1] : null;
  const prev = prevKey ? c.corners[prevKey] : null;
  if (prev) {
    const d = distMeters(prev, { lat: c.lat, lng: c.lng });
    $("#calib-dist").textContent = `距 ${prevKey.toUpperCase()} ${d.toFixed(1)} m`;
  } else {
    $("#calib-dist").textContent = "第一个角：把蓝点挪到左上角";
  }

  $$("#calib-steps .btn").forEach((b) => b.classList.toggle("active", Number(b.dataset.step) === S.calibStep));

  const doneCorners = CORNERS.slice(0, c.index);
  drawCanvas(canvas, CORNERS.map((k) => c.corners[k]).filter(Boolean), {
    closed: true,
    color: "var(--plot-blue, #4485aa)",
    corners: c.corners,
    doneCorners,
    point: { lat: c.lat, lng: c.lng },
  });
}

async function calibStart(baseline) {
  const body = { step_m: S.calibStep };
  if (baseline) { body.lat = baseline.lat; body.lng = baseline.lng; }
  try {
    S.calib = await api("/api/calibrate/start", { method: "POST", body: JSON.stringify(body) });
    addLog(`开始校准（基准：${S.calib.source}）`);
    renderCalib();
  } catch (e) {
    toast(e.message);
  }
}

function useComputerLocation() {
  const hint = $("#calib-geo-hint");
  if (!navigator.geolocation) {
    hint.textContent = "浏览器不支持定位，使用上次位置";
    calibStart(null);
    return;
  }
  hint.textContent = "正在获取电脑定位…（浏览器会请求一次权限）";
  navigator.geolocation.getCurrentPosition(
    (p) => {
      hint.textContent = `电脑定位精度 ±${Math.round(p.coords.accuracy)}m`;
      calibStart({ lat: p.coords.latitude, lng: p.coords.longitude });
    },
    (err) => {
      hint.textContent = `定位失败：${err.message}，改用上次位置`;
      calibStart(null);
    },
    { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 }
  );
}

async function calibAction(path, body) {
  try {
    S.calib = await api(path, { method: "POST", body: body ? JSON.stringify(body) : undefined });
    if (S.calib.done) {
      addLog("四角校准完成，已保存");
      toast("校准完成，矩形已保存");
      await refreshStatus();
    }
    renderCalib();
  } catch (e) {
    toast(e.message);
  }
}

function calibMove(dir) {
  calibAction("/api/calibrate/move", { dir, step_m: S.calibStep });
}

/* ==================== 路线 / 预设 ==================== */

async function refreshRoutes() {
  try { S.routes = await api("/api/routes"); } catch (e) { S.routes = []; }
  if (!S.routeSelected && S.routes.length) S.routeSelected = S.routes[0].filename;
  renderRoutes();
}

function renderRoutes() {
  const el = $("#route-list");
  if (!S.routes.length) {
    el.innerHTML = '<div class="muted">routes/ 下没有路线文件，可导入 GPX</div>';
    return;
  }
  el.innerHTML = "";
  for (const r of S.routes) {
    const div = document.createElement("div");
    div.className = "item" + (r.filename === S.routeSelected ? " selected" : "");
    div.innerHTML = `<div class="grow">${r.name || r.filename}</div><span class="muted small">${r.points} 点</span>`;
    div.onclick = () => {
      S.routeSelected = r.filename;
      renderRoutes();
      refreshPreview("route");
      updateTopbar();
    };
    el.appendChild(div);
  }
}

async function refreshPresets() {
  try { S.presets = await api("/api/presets"); } catch (e) { S.presets = []; }
  renderPresets();
}

function renderPresets() {
  const el = $("#preset-list");
  if (!S.presets.length) {
    el.innerHTML = '<div class="muted">configs/ 下没有预设</div>';
    return;
  }
  el.innerHTML = "";
  for (const name of S.presets) {
    const div = document.createElement("div");
    div.className = "item";
    div.innerHTML = `<div class="grow"><svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 7V5a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Z"/></svg> ${name}</div>
      <button class="btn small">加载</button>
      <button class="btn small ghost danger-text">删除</button>`;
    const [load, del] = div.querySelectorAll("button");
    load.onclick = async () => {
      try {
        S.config = await api(`/api/presets/${encodeURIComponent(name)}/load`, { method: "POST" });
        syncInputs();
        await refreshStatus();
        toast(`已加载预设 ${name}`);
        addLog(`已加载预设 ${name}`);
      } catch (e) { toast(e.message); }
    };
    del.onclick = async () => {
      if (!confirm(`删除预设 ${name}？`)) return;
      await api(`/api/presets/${encodeURIComponent(name)}`, { method: "DELETE" });
      await refreshPresets();
      toast("已删除");
    };
    el.appendChild(div);
  }
}

async function importGpx(file) {
  const status = $("#import-status");
  status.textContent = "导入中…";
  try {
    const text = await file.text();
    const name = file.name.replace(/\.gpx$/i, "");
    const res = await api(`/api/routes/import?name=${encodeURIComponent(name)}`, {
      method: "POST",
      headers: { "Content-Type": "application/gpx+xml" },
      body: text,
    });
    status.textContent = `已导入 ${res.name}（${res.points} 点）`;
    await refreshRoutes();
  } catch (e) {
    status.textContent = "导入失败：" + e.message;
  }
}

/* ==================== 开发者模式 ==================== */

async function devmodeStatus() {
  try {
    const res = await api("/api/devmode");
    const txt = res.enabled === true ? "已开启" : res.enabled === false ? "未开启" : "未知（设备不支持查询）";
    $("#devmode-text").textContent = txt;
  } catch (e) {
    $("#devmode-text").textContent = "设备未连接";
  }
}

/* ==================== 事件绑定 ==================== */

function bind() {
  $$(".nav-item").forEach((b) => b.addEventListener("click", () => show(b.dataset.view)));
  $$("[data-goto]").forEach((b) => b.addEventListener("click", () => show(b.dataset.goto)));

  $("#btn-connect").onclick = () => connect(null);
  $("#btn-disconnect").onclick = disconnect;
  $("#btn-stop").onclick = stopRun;
  $("#btn-run-stop").onclick = stopRun;
  $("#btn-run-back").onclick = () => {
    const view = { pace: "pace", random_walk: "walk", route: "route" }[S.run.mode] || "pace";
    show(view);
  };
  $("#btn-refresh-devices").onclick = refreshDevices;
  $("#btn-refresh-routes").onclick = refreshRoutes;
  $("#btn-preview-pace").onclick = () => refreshPreview("pace");

  $("#btn-start-pace").onclick = () => startRun("pace");
  $("#btn-start-walk").onclick = () => startRun("random_walk");
  $("#btn-start-route").onclick = () => startRun("route");

  $("#btn-devmode-check").onclick = devmodeStatus;
  $("#btn-devmode-reveal").onclick = async () => {
    try { await api("/api/devmode/reveal", { method: "POST" }); toast("已发送，请到 iPhone 设置中开启"); }
    catch (e) { toast(e.message); }
  };
  $("#btn-devmode-enable").onclick = async () => {
    if (!confirm("完全激活会重启手机，确定继续？")) return;
    try { await api("/api/devmode/enable", { method: "POST" }); toast("已开始激活，手机会重启"); }
    catch (e) { toast(e.message); }
  };

  $("#btn-copy-log").onclick = () => {
    navigator.clipboard.writeText(S.log.join("\n"));
    toast("日志已复制");
  };
  $("#btn-copy-coord").onclick = () => {
    const p = S.run.state;
    if (p.lat == null) return;
    navigator.clipboard.writeText(`${p.lat}, ${p.lng}`);
    toast("坐标已复制");
  };

  // 校准
  $("#btn-calib-geo").onclick = useComputerLocation;
  $("#btn-calib-manual").onclick = () => calibStart(null);
  $$("#calib-steps .btn").forEach((b) => {
    b.onclick = () => { S.calibStep = Number(b.dataset.step); renderCalib(); };
  });
  $$(".dpad-btn").forEach((b) => { b.onclick = () => calibMove(b.dataset.dir); });
  $("#btn-calib-confirm").onclick = () => calibAction("/api/calibrate/confirm");
  $("#btn-calib-back").onclick = () => calibAction("/api/calibrate/back");
  $("#btn-calib-skip").onclick = () => calibAction("/api/calibrate/confirm?keep=true");
  $("#btn-calib-cancel").onclick = async () => {
    await calibAction("/api/calibrate/cancel");
    addLog("已取消校准");
  };

  // 预设
  $("#btn-preset-save").onclick = async () => {
    const name = $("#preset-name").value.trim();
    if (!name) { toast("请输入预设名称"); return; }
    try {
      await api(`/api/presets/${encodeURIComponent(name)}`, { method: "PUT" });
      $("#preset-name").value = "";
      await refreshPresets();
      toast(`已保存预设 ${name}`);
    } catch (e) { toast(e.message); }
  };

  // GPX
  $("#btn-import-gpx").onclick = () => $("#gpx-file").click();
  $("#gpx-file").onchange = (ev) => {
    const f = ev.target.files[0];
    if (f) importGpx(f);
    ev.target.value = "";
  };

  // 键盘方向键校准
  document.addEventListener("keydown", (ev) => {
    if (S.viewing !== "calibrate" || !S.calib?.active) return;
    const map = { ArrowUp: "n", ArrowDown: "s", ArrowLeft: "w", ArrowRight: "e" };
    if (map[ev.key]) { ev.preventDefault(); calibMove(map[ev.key]); }
  });
}

/* ==================== 启动 ==================== */

async function init() {
  bind();
  bindConfigInputs();
  connectSSE();
  try {
    await refreshStatus(true);
    await refreshDevices();
    await refreshRoutes();
    await refreshPresets();
  } catch (e) {
    toast("初始化失败: " + e.message);
  }
  if (S.status?.running) {
    S.run.mode = S.status.mode;
    $("#run-title").textContent = (MODE_NAMES[S.status.mode] || "") + " 运行中";
    show("run");
  } else {
    show("home");
  }
  addLog("GeoPilot 就绪");
  const hint = $("#calib-geo-hint");
  if (!navigator.geolocation) hint.textContent = "此浏览器不支持定位，可用上次位置开始";
}

init();
