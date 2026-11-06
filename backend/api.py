#!/usr/bin/env python3
"""本地 Web API（FastAPI）— 浏览器控制台

只监听 127.0.0.1，配合 web/ 下的单页前端使用。
运行核心是 backend/runner.py，与 CLI 共用。
"""

import asyncio
import json
import threading
import webbrowser
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .config import (
    delete_config_preset,
    list_config_presets,
    load_config,
    load_config_preset,
    save_config,
    save_config_preset,
)
from .device import (
    check_developer_mode,
    enable_developer_mode,
    get_tunnel_address,
    list_devices_with_info,
    parse_rsd,
    reveal_developer_mode_option,
    stop_tunnel,
)
from .modes import build_pace_track, pace_geometry, parse_rectangle
from .routes import import_gpx_content, list_routes, load_route
from .runner import CalibrationSession, Runner

WEB_DIR = Path(__file__).resolve().parent.parent / "web"

runner = Runner()
calib = CalibrationSession(runner)
subscribers = set()

ALLOWED_TOP = {
    "mode", "loop_count", "point_interval", "jitter_meters",
    "midpoint_probability", "lateral_offset_meters",
}
ALLOWED_RW = {
    "pace_min_per_km", "duration_seconds", "speed_ms", "direction_change_stddev",
    "ellipse_margin_meters", "ellipse_points", "ellipse_ratio", "corners",
}


def broadcast(event):
    """向所有 SSE 订阅者推送事件"""
    for q in list(subscribers):
        try:
            q.put_nowait(event)
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app):
    yield
    await runner.close()
    stop_tunnel()


app = FastAPI(title="GeoPilot", lifespan=lifespan)


# ==================== 状态 / 设备 ====================


@app.get("/api/status")
async def api_status():
    return {
        "connected": runner.connected,
        "device": runner.device,
        "tunnel": get_tunnel_address(),
        "running": runner.running,
        "mode": runner.mode,
        "state": runner.state,
        "calibration": calib.state(),
        "config": load_config(),
    }


@app.get("/api/devices")
async def api_devices():
    try:
        return await list_devices_with_info()
    except Exception as e:
        raise HTTPException(500, str(e))


class ConnectBody(BaseModel):
    udid: str | None = None
    rsd: str | None = None


@app.post("/api/connect")
async def api_connect(body: ConnectBody):
    try:
        host, port = parse_rsd(body.rsd) if body.rsd else ("127.0.0.1", None)
        info = await runner.connect(udid=body.udid, rsd_host=host, rsd_port=port)
        cfg = load_config()
        cfg["last_udid"] = info["udid"]
        save_config(cfg)
        broadcast({"type": "status"})
        return {"ok": True, "device": info}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/disconnect")
async def api_disconnect():
    await runner.close()
    stop_tunnel()
    broadcast({"type": "status"})
    return {"ok": True}


# ==================== 配置 / 预设 ====================


@app.get("/api/config")
async def api_get_config():
    return load_config()


@app.put("/api/config")
async def api_put_config(patch: dict = Body(...)):
    cfg = load_config()
    for k, v in patch.items():
        if k in ALLOWED_TOP:
            cfg[k] = v
        elif k == "random_walk" and isinstance(v, dict):
            rw = cfg.setdefault("random_walk", {})
            for rk, rv in v.items():
                if rk in ALLOWED_RW:
                    rw[rk] = rv
    save_config(cfg)
    return cfg


@app.get("/api/presets")
async def api_presets():
    return list_config_presets()


@app.post("/api/presets/{name}/load")
async def api_preset_load(name: str):
    try:
        cfg = load_config_preset(name)
    except FileNotFoundError as e:
        raise HTTPException(404, str(e))
    save_config(cfg)
    broadcast({"type": "config"})
    return cfg


@app.put("/api/presets/{name}")
async def api_preset_save(name: str):
    save_config_preset(name, load_config())
    return {"ok": True}


@app.delete("/api/presets/{name}")
async def api_preset_delete(name: str):
    delete_config_preset(name)
    return {"ok": True}


# ==================== 路线 ====================


@app.get("/api/routes")
async def api_routes():
    return list_routes()


@app.post("/api/routes/import")
async def api_route_import(request: Request, name: str | None = None):
    content = await request.body()
    if not content:
        raise HTTPException(400, "文件内容为空")
    try:
        return import_gpx_content(content, name)
    except Exception as e:
        raise HTTPException(400, str(e))


# ==================== 轨迹预览 ====================


@app.get("/api/track/preview")
async def api_preview(mode: str, route: str | None = None):
    cfg = load_config()
    if mode == "pace":
        try:
            g = pace_geometry(cfg)
            coords, lap_dist, R, L = build_pace_track(g)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"coords": coords, "info": {
            "lap_dist": lap_dist, "R": R, "L": L, "vertical": g["vertical"],
        }}
    if mode == "random_walk":
        corners = (cfg.get("random_walk") or {}).get("corners") or {}
        return {"coords": [corners[k] for k in ("nw", "ne", "se", "sw") if k in corners],
                "info": parse_rectangle(corners) if corners else {}}
    if mode == "route":
        if not route:
            raise HTTPException(400, "缺少路线参数")
        try:
            data = load_route(route)
        except (FileNotFoundError, ValueError) as e:
            raise HTTPException(404, str(e))
        coords = data["coordinates"]
        step = max(1, len(coords) // 500)
        return {"coords": coords[::step], "info": {
            "name": data.get("route_name"), "points": len(coords),
        }}
    raise HTTPException(400, f"未知模式: {mode}")


# ==================== 运行 ====================


class RunBody(BaseModel):
    mode: str
    route: str | None = None


@app.post("/api/run/start")
async def api_run_start(body: RunBody):
    if calib.active:
        raise HTTPException(400, "校准中不能开始跑步")
    try:
        await runner.run(body.mode, load_config(), route_name=body.route, emit=broadcast)
    except Exception as e:
        raise HTTPException(400, str(e))
    broadcast({"type": "started", "mode": body.mode})
    return {"ok": True}


@app.post("/api/run/stop")
async def api_run_stop():
    await runner.stop()
    broadcast({"type": "stopped", "state": runner.state})
    return {"ok": True, "state": runner.state}


# ==================== 四角校准 ====================


class CalibStartBody(BaseModel):
    lat: float | None = None
    lng: float | None = None
    step_m: float = 20.0


class CalibMoveBody(BaseModel):
    dir: str
    step_m: float | None = None


def _calib_guard(fn):
    async def wrapper(*args, **kwargs):
        try:
            state = await fn(*args, **kwargs)
        except Exception as e:
            raise HTTPException(400, str(e))
        broadcast({"type": "calibrate", "data": state})
        if state.get("done"):
            broadcast({"type": "config"})
        return state

    return wrapper


@app.get("/api/calibrate/state")
async def api_calib_state():
    return calib.state()


@app.post("/api/calibrate/start")
async def api_calib_start(body: CalibStartBody):
    baseline = {"lat": body.lat, "lng": body.lng} if body.lat is not None else None
    return await _calib_guard(calib.start)(baseline=baseline, step_m=body.step_m)


@app.post("/api/calibrate/move")
async def api_calib_move(body: CalibMoveBody):
    return await _calib_guard(calib.move)(body.dir, body.step_m)


@app.post("/api/calibrate/confirm")
async def api_calib_confirm(keep: bool = False):
    return await _calib_guard(calib.confirm)(keep=keep)


@app.post("/api/calibrate/back")
async def api_calib_back():
    return await _calib_guard(calib.back)()


@app.post("/api/calibrate/cancel")
async def api_calib_cancel():
    return await _calib_guard(calib.cancel)()


# ==================== 开发者模式 ====================


@app.get("/api/devmode")
async def api_devmode():
    if not runner.connected:
        raise HTTPException(400, "设备未连接")
    return {"enabled": await check_developer_mode(runner.rsd)}


@app.post("/api/devmode/reveal")
async def api_devmode_reveal():
    if not runner.connected:
        raise HTTPException(400, "设备未连接")
    try:
        await reveal_developer_mode_option(runner.rsd)
        return {"ok": True}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/devmode/enable")
async def api_devmode_enable():
    if not runner.connected:
        raise HTTPException(400, "设备未连接")
    try:
        await enable_developer_mode(runner.rsd)
        return {"ok": True}
    except Exception as e:
        raise HTTPException(400, str(e))


# ==================== SSE ====================


@app.get("/api/events")
async def api_events():
    q = asyncio.Queue()
    subscribers.add(q)

    async def stream():
        try:
            yield ": connected\n\n"
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            subscribers.discard(q)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# ==================== 前端页面 ====================

app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


@app.get("/")
async def index():
    return FileResponse(WEB_DIR / "index.html")


def serve(port=8765, open_browser=True):
    """启动本地 Web 服务"""
    url = f"http://127.0.0.1:{port}"
    print(f"[INFO] GeoPilot Web 界面: {url}")
    print("[INFO] 按 Ctrl+C 退出")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
