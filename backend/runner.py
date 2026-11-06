#!/usr/bin/env python3
"""统一运行核心 — CLI 与 Web 共用"""

import asyncio
import math

from .config import load_config, save_config
from .device import discover_and_connect, format_device_info
from .localization import DeviceLocalizer
from .modes import (
    METERS_PER_DEG_LAT,
    gen_pace,
    gen_random_walk,
    gen_route,
)
from .routes import load_route

MODES = ("pace", "random_walk", "route")


def distance_m(a, b):
    """两点间近似距离（米）"""
    return math.hypot(
        (b[0] - a[0]) * METERS_PER_DEG_LAT,
        (b[1] - a[1]) * METERS_PER_DEG_LAT * math.cos(math.radians((a[0] + b[0]) / 2)),
    )


def save_last_location(lat, lng):
    """记住最后设置的坐标，供下次校准作基准"""
    if lat is None or lng is None:
        return
    try:
        cfg = load_config()
        cfg["last_location"] = {"lat": round(lat, 8), "lng": round(lng, 8)}
        save_config(cfg)
    except Exception:
        pass


class Runner:
    """设备连接 + 轨迹运行（同一时间只跑一个任务）"""

    def __init__(self):
        self.rsd = None
        self.localizer = None
        self.device = None
        self.mode = None
        self.state = self._empty_state()
        self._stop = asyncio.Event()
        self._task = None
        self._last = None

    @staticmethod
    def _empty_state():
        return {"tick": 0, "dist": 0.0, "elapsed": 0.0, "lat": None, "lng": None, "lap": None}

    @property
    def connected(self):
        return self.localizer is not None

    @property
    def running(self):
        return self._task is not None and not self._task.done()

    async def connect(self, udid=None, rsd_host="127.0.0.1", rsd_port=None):
        await self.close()
        self.rsd = await discover_and_connect(udid=udid, rsd_host=rsd_host, rsd_port=rsd_port)
        self.device = format_device_info(self.rsd)
        self.localizer = DeviceLocalizer(self.rsd)
        await self.localizer.open()
        return self.device

    async def close(self):
        await self.stop()
        if self.localizer:
            try:
                await self.localizer.close()
            except Exception:
                pass
            self.localizer = None
        if self.rsd:
            try:
                await self.rsd.close()
            except Exception:
                pass
            self.rsd = None
        self.device = None
        self.mode = None

    async def run(self, mode, config=None, route_name=None, emit=None):
        if self.running:
            raise RuntimeError("已有任务在运行")
        if not self.connected:
            raise RuntimeError("设备未连接")
        if mode not in MODES:
            raise ValueError(f"未知模式: {mode}")
        config = config or load_config()
        route_data = load_route(route_name) if mode == "route" and route_name else None
        if mode == "route" and route_data is None:
            raise ValueError("route 模式需要指定路线")
        self._stop = asyncio.Event()
        self.mode = mode
        self.state = self._empty_state()
        self._task = asyncio.create_task(self._run(mode, config, route_data, emit))
        return self._task

    def request_stop(self):
        self._stop.set()

    async def stop(self):
        """请求停止并等待任务收尾（清除虚拟定位）"""
        self._stop.set()
        task = self._task
        self._task = None
        if not task or task.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=10)
        except asyncio.TimeoutError:
            task.cancel()
            try:
                await task
            except BaseException:
                pass
        except BaseException:
            pass

    async def _run(self, mode, config, route_data, emit):
        async def fire(event):
            if emit is None:
                return
            try:
                result = emit(event)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                pass

        clock = asyncio.get_running_loop().time
        t0 = clock()
        tick = 0
        total_dist = 0.0
        prev = None
        self._last = None

        try:
            if mode == "pace":
                gen = gen_pace(config, self._stop)
            elif mode == "random_walk":
                gen = gen_random_walk(config, self._stop)
            else:
                gen = gen_route(route_data, config, self._stop)

            async for data, meta in gen:
                if self._stop.is_set():
                    break
                if meta is not None:
                    if "done" in meta:
                        tick = meta.get("tick", tick)
                        total_dist = meta.get("total_dist") or total_dist
                        break
                    await fire({"type": "info", "mode": mode, "data": meta})
                    continue
                if data is None:
                    continue

                lat, lng, tick, dist, _step, extra = data
                await self.localizer.set(lat, lng)
                self._last = (lat, lng)
                if dist is None:
                    if prev is not None:
                        total_dist += distance_m(prev, (lat, lng))
                    dist = total_dist
                else:
                    total_dist = dist
                prev = (lat, lng)
                self.state = {
                    "tick": tick,
                    "dist": total_dist,
                    "elapsed": clock() - t0,
                    "lat": lat,
                    "lng": lng,
                    "lap": extra if mode == "route" else None,
                }
                await fire({"type": "progress", **self.state})
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await fire({"type": "error", "message": str(e)})
        finally:
            elapsed = clock() - t0
            self.state.update({"tick": tick, "dist": total_dist, "elapsed": elapsed})
            try:
                await self.localizer.clear()
            except Exception:
                pass
            if self._last:
                save_last_location(*self._last)
            await fire({"type": "done", "data": {"tick": tick, "total_dist": total_dist, "elapsed": elapsed}})


# ==================== 四角链式校准 ====================

CORNER_ORDER = ("nw", "ne", "se", "sw")
CORNER_LABELS = {"nw": "左上角", "ne": "右上角", "se": "右下角", "sw": "左下角"}


class CalibrationSession:
    """
    链式校准：确认一个角后，当前坐标成为下一个角的起点。

    NW → NE → SE → SW，每个角用方向按钮边走边看手机地图。
    """

    def __init__(self, runner):
        self.runner = runner
        self.active = False
        self.corners = {}
        self.index = 0
        self.lat = None
        self.lng = None
        self.step_m = 20.0
        self.source = None
        self._confirmed = []
        self._start = (None, None)

    def state(self):
        return {
            "active": self.active,
            "corner": CORNER_ORDER[self.index] if self.active else None,
            "label": CORNER_LABELS[CORNER_ORDER[self.index]] if self.active else None,
            "index": self.index,
            "total": len(CORNER_ORDER),
            "lat": self.lat,
            "lng": self.lng,
            "step_m": self.step_m,
            "source": self.source,
            "corners": self.corners,
            "done": False,
        }

    async def start(self, baseline=None, step_m=20.0):
        if self.runner.running:
            raise RuntimeError("运行中不能校准")
        if not self.runner.connected:
            raise RuntimeError("设备未连接")

        cfg = load_config()
        saved = (cfg.get("random_walk") or {}).get("corners") or {}
        if baseline and baseline.get("lat") is not None and baseline.get("lng") is not None:
            self.lat, self.lng = float(baseline["lat"]), float(baseline["lng"])
            self.source = "电脑定位"
        else:
            last = cfg.get("last_location") or {}
            nw = saved.get("nw") or {}
            if last.get("lat") is not None:
                self.lat, self.lng = float(last["lat"]), float(last["lng"])
                self.source = "上次位置"
            elif nw.get("lat") is not None:
                self.lat, self.lng = float(nw["lat"]), float(nw["lng"])
                self.source = "上次保存的左上角"
            else:
                self.lat, self.lng = 28.735, 115.825
                self.source = "默认坐标"

        self.corners = {k: dict(v) for k, v in saved.items() if isinstance(v, dict)}
        self.index = 0
        self.step_m = float(step_m or 20.0)
        self._confirmed = []
        self._start = (self.lat, self.lng)
        self.active = True
        await self.runner.localizer.set(self.lat, self.lng)
        return self.state()

    async def move(self, direction, step_m=None):
        if not self.active:
            raise RuntimeError("校准未开始")
        if step_m:
            self.step_m = float(step_m)
        dlat = self.step_m / METERS_PER_DEG_LAT
        dlng = self.step_m / (METERS_PER_DEG_LAT * math.cos(math.radians(self.lat)))
        d = (direction or "").lower()
        if d in ("n", "north"):
            self.lat += dlat
        elif d in ("s", "south"):
            self.lat -= dlat
        elif d in ("e", "east"):
            self.lng += dlng
        elif d in ("w", "west"):
            self.lng -= dlng
        else:
            raise ValueError(f"未知方向: {direction}")
        await self.runner.localizer.set(self.lat, self.lng)
        return self.state()

    async def confirm(self, keep=False):
        """确认当前角。keep=True 表示跳过：不覆盖已保存的角"""
        if not self.active:
            raise RuntimeError("校准未开始")
        key = CORNER_ORDER[self.index]
        if not keep or key not in self.corners:
            self.corners[key] = {"lat": round(self.lat, 8), "lng": round(self.lng, 8)}
        self._confirmed.append({"key": key, "lat": self.lat, "lng": self.lng})
        self.index += 1
        if self.index >= len(CORNER_ORDER):
            await self._finish()
            return {**self.state(), "done": True}
        return self.state()

    async def back(self):
        """重来：回到当前角起点；已在起点时再按一次则撤销上一个已确认的角"""
        if not self.active:
            raise RuntimeError("校准未开始")

        baseline = self._confirmed[-1] if self._confirmed else None
        at_baseline = baseline is not None and self.lat == baseline["lat"] and self.lng == baseline["lng"]

        if at_baseline:
            # 撤销上一个已确认的角，退回去重校
            self._confirmed.pop()
            self.index -= 1
            self.corners.pop(CORNER_ORDER[self.index], None)
            if self._confirmed:
                self.lat = self._confirmed[-1]["lat"]
                self.lng = self._confirmed[-1]["lng"]
            else:
                self.lat, self.lng = self._start
        elif baseline is not None:
            # 回到当前角的起点（上一个已确认角的位置）
            self.lat = baseline["lat"]
            self.lng = baseline["lng"]
        else:
            # 第一个角：回到起始基准
            self.lat, self.lng = self._start

        await self.runner.localizer.set(self.lat, self.lng)
        return self.state()

    async def cancel(self):
        if not self.active:
            return self.state()
        self.active = False
        save_last_location(self.lat, self.lng)
        return self.state()

    async def _finish(self):
        cfg = load_config()
        rw = cfg.setdefault("random_walk", {})
        rw["corners"] = self.corners
        cfg["last_location"] = {"lat": round(self.lat, 8), "lng": round(self.lng, 8)}
        save_config(cfg)
        self.active = False
