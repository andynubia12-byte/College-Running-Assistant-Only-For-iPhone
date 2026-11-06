#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
GeoPilot — iOS 虚拟定位 CLI 工具 (macOS)
"""

import argparse
import asyncio
import atexit
import math
import sys

from backend.config import load_config, save_config, CONFIG_FILE, CONFIGS_DIR, load_config_preset, list_config_presets
from backend.routes import list_routes, ROUTES_DIR
from backend.device import check_developer_mode, \
    reveal_developer_mode_option, enable_developer_mode, list_devices_with_info, stop_tunnel, parse_rsd
from backend.modes import METERS_PER_DEG_LAT
from backend.runner import Runner

_json_lock = None


def _json_out(obj):
    """输出 JSON 行（线程安全）。"""
    import json as _json
    line = _json.dumps(obj, ensure_ascii=False)
    if _json_lock:
        with _json_lock:
            print(line, flush=True)
    else:
        print(line, flush=True)


async def _stdin_reader(runner):
    """后台读取 stdin，收到 stop 时停止运行。"""
    loop = asyncio.get_running_loop()
    while True:
        try:
            line = await loop.run_in_executor(None, sys.stdin.readline)
            if not line:
                break
            if line.strip() == "stop":
                runner.request_stop()
                break
        except Exception:
            break


# ==================== CLI 设备连接包装 ====================


async def cli_connect(udid=None, rsd_host="127.0.0.1", rsd_port=None):
    """CLI 版设备连接：打印信息、保存 UDID，返回 Runner"""
    runner = Runner()
    info = await runner.connect(udid=udid, rsd_host=rsd_host, rsd_port=rsd_port)
    print(f"[INFO] 已连接: {info['product_type']} (iOS {info['os_version']})")
    try:
        cfg = load_config()
        cfg["last_udid"] = info["udid"]
        save_config(cfg)
    except Exception:
        pass
    return runner


# ==================== CLI 输出回调 ====================


def make_cli_emit(mode, use_json=False):
    """把 Runner 事件打印成原来的 CLI 输出"""
    ctx = {"info": {}, "last_report": 0.0, "lap": 0}

    def pace_of(dist, elapsed):
        return (elapsed / 60) / (dist / 1000) if dist > 0 else 0.0

    async def emit(event):
        etype = event.get("type")

        if etype == "info":
            data = event.get("data") or {}
            ctx["info"] = data
            if use_json:
                _json_out({"type": "info", "mode": mode, "data": data})
                return
            print(f"\n{'=' * 50}")
            if mode == "route":
                print(f"路线: {data.get('name', '?')}")
                print(f"圈数: {data.get('loop_count')}  |  点数: {data.get('points')}")
                print(f"间隔: {data.get('point_interval')}s")
            elif mode == "random_walk":
                b = data.get("bounds", {})
                print("模式: 随机游走 (random_walk)")
                print(f"矩形: {b.get('min_lat', 0):.8f},{b.get('min_lng', 0):.8f} -> "
                      f"{b.get('max_lat', 0):.8f},{b.get('max_lng', 0):.8f}")
                print(f"速度: {data.get('speed_ms', 0):.1f} m/s ({data.get('speed_ms', 0) * 3.6:.1f} km/h)")
                print(f"方向变化: +/-{data.get('dir_stddev', 0):.0f}deg  |  间隔: {data.get('point_interval')}s")
                print(f"持续: {data.get('duration')}s ({data.get('duration', 0) / 60:.1f}min)")
            else:
                print("模式: 配速跑道 (pace)")
                print(f"配速: {data.get('pace_min_per_km', 0):.1f} min/km ({data.get('speed_ms', 0):.1f} m/s)")
                print(f"跑道: 直道{data.get('base_L', 0):.0f}m 半圆R{data.get('base_R', 0):.0f}m  |  "
                      f"边距{data.get('margin_m', 0):.0f}m")
                print(f"总长: {data.get('duration')}s ({data.get('duration', 0) / 60:.1f}min)")
            print(f"{'=' * 50}\n")

        elif etype == "progress":
            elapsed = event.get("elapsed", 0.0)
            tick = event.get("tick", 0)
            dist = event.get("dist", 0.0)
            lat = event.get("lat")
            lng = event.get("lng")
            if use_json:
                if elapsed - ctx["last_report"] >= 0.5:
                    ctx["last_report"] = elapsed
                    _json_out({"type": "progress", "tick": tick, "lat": lat, "lng": lng,
                               "dist": dist, "elapsed": elapsed, "lap": event.get("lap")})
                return
            if mode == "route":
                lap = event.get("lap")
                if lap and lap != ctx["lap"]:
                    ctx["lap"] = lap
                    print(f"[第 {lap}/{ctx['info'].get('loop_count', '?')} 圈]")
            elif mode == "random_walk":
                if elapsed - ctx["last_report"] >= 10:
                    ctx["last_report"] = elapsed
                    print(f"  [{elapsed:.0f}s] {tick} ticks  |  {dist:.0f}m  |  ({lat:.8f}, {lng:.8f})")
            elif elapsed - ctx["last_report"] >= 1:
                ctx["last_report"] = elapsed
                print(f"  [{elapsed:.0f}s] {tick} ticks  |  {dist:.0f}m  |  实际配速 {pace_of(dist, elapsed):.1f} min/km")

        elif etype == "done":
            data = event.get("data") or {}
            if use_json:
                _json_out({"type": "done", "data": data})
                return
            elapsed = data.get("elapsed", 0.0)
            tick = data.get("tick", 0)
            dist = data.get("total_dist", 0.0)
            rate = tick / elapsed if elapsed > 0 else 0.0
            if mode == "pace":
                print(f"\n[DONE] {tick} 次  |  {dist:.0f}m  |  实际配速 {pace_of(dist, elapsed):.1f} min/km")
            elif mode == "random_walk":
                print(f"\n[DONE] {tick} 次定位  |  {dist:.0f}m  |  耗时 {elapsed:.1f}s  |  速率 {rate:.1f} Hz")
            else:
                print(f"\n[DONE] {tick} 次定位  |  耗时 {elapsed:.1f}s  |  速率 {rate:.1f} Hz")

        elif etype == "error":
            msg = event.get("message", "未知错误")
            if use_json:
                _json_out({"type": "error", "message": msg})
            else:
                print(f"[ERROR] {msg}")

    return emit


# ==================== 交互式菜单 ====================


def _input_float(prompt, default=None):
    while True:
        raw = input(prompt).strip()
        if not raw and default is not None:
            return default
        try:
            return float(raw)
        except ValueError:
            print("  请输入数字")


def _input_corners(last=None):
    nw = last["nw"] if last else None
    se = last["se"] if last else None

    print("  输入矩形两个对角坐标：")
    lat1 = _input_float(f"  西北角 纬度 ({nw['lat']}): " if nw else "  西北角 纬度: ", nw["lat"] if nw else None)
    lng1 = _input_float(f"  西北角 经度 ({nw['lng']}): " if nw else "  西北角 经度: ", nw["lng"] if nw else None)
    lat2 = _input_float(f"  东南角 纬度 ({se['lat']}): " if se else "  东南角 纬度: ", se["lat"] if se else None)
    lng2 = _input_float(f"  东南角 经度 ({se['lng']}): " if se else "  东南角 经度: ", se["lng"] if se else None)

    return {
        "nw": {"lat": max(lat1, lat2), "lng": min(lng1, lng2)},
        "ne": {"lat": max(lat1, lat2), "lng": max(lng1, lng2)},
        "se": {"lat": min(lat1, lat2), "lng": max(lng1, lng2)},
        "sw": {"lat": min(lat1, lat2), "lng": min(lng1, lng2)},
    }


def interactive_setup(config):
    rw = config.get("random_walk", {})

    print()
    print("=" * 50)
    print("  GeoPilot — 校园跑虚拟定位")
    print("=" * 50)
    print("  [1] 配速跑道 — 矩形内半圆+直道跑道，精确配速")
    print("  [2] 随机游走 — 矩形区域内随机移动")
    print("  [3] 路线播放 — 按预设路线文件移动")
    print("  [4] 校准矩形 — 连设备微调四角坐标")
    print("  [5] 开发者模式 — 检查/激活开发者模式")
    print("  [6] 加载预设 — 从 configs/ 导入场地配置")
    print("  [Q] 退出")
    print()

    while True:
        choice = input("请选择: ").strip().lower()
        if choice in ("q", "quit"):
            sys.exit(0)
        if choice in ("1", "2", "3", "4", "5", "6"):
            break
        print("  请输入 1-6 或 Q")

    if choice == "1":
        print()
        print("--- 配速跑道设置 ---")
        print("（直接回车使用括号内的上次值）")
        last_corners = rw.get("corners")
        corners = _input_corners(last_corners)
        pace = _input_float(f"  配速 min/km ({rw.get('pace_min_per_km', 5.0)}): ", rw.get("pace_min_per_km", 5.0))
        duration = int(_input_float(f"  持续时长 秒 ({rw.get('duration_seconds', 1800)}): ", rw.get("duration_seconds", 1800)))
        jitter = _input_float(f"  抖动 米 ({config.get('jitter_meters', 1.0)}): ", config.get("jitter_meters", 1.0))
        lateral = _input_float(f"  横向偏移 米 ({config.get('lateral_offset_meters', 4.0)}): ", config.get("lateral_offset_meters", 4.0))

        config["jitter_meters"] = jitter
        config["lateral_offset_meters"] = lateral
        config["random_walk"] = {
            "pace_min_per_km": pace,
            "duration_seconds": duration,
            "corners": corners,
            "ellipse_margin_meters": rw.get("ellipse_margin_meters", 2),
            "ellipse_points": rw.get("ellipse_points", 200),
        }
        config["mode"] = "pace"
        save_config(config)
        return "pace", None, {}

    elif choice == "2":
        print()
        print("--- 矩形游走设置 ---")
        last_corners = rw.get("corners")
        corners = _input_corners(last_corners)
        speed = _input_float(f"  移动速度 m/s ({rw.get('speed_ms', 3.0)}): ", rw.get("speed_ms", 3.0))
        duration = int(_input_float(f"  持续时长 秒 ({rw.get('duration_seconds', 1800)}): ", rw.get("duration_seconds", 1800)))

        config["random_walk"] = {"speed_ms": speed, "duration_seconds": duration, "corners": corners,
                                  "direction_change_stddev": rw.get("direction_change_stddev", 5.0)}
        config["mode"] = "random_walk"
        save_config(config)
        return "random_walk", None, {}

    elif choice == "3":
        return "route", None, {}

    elif choice == "4":
        return "calibrate", None, {}

    elif choice == "5":
        return "developer_mode", None, {}

    else:
        return "load_preset", None, {}


def select_route(route_arg=None):
    """选择路线（交互或按参数）"""
    routes_list = list_routes()
    if not routes_list:
        print(f"[ERROR] {ROUTES_DIR}/ 下没有路线文件")
        sys.exit(1)

    if route_arg:
        if route_arg.isdigit():
            idx = int(route_arg) - 1
            if 0 <= idx < len(routes_list):
                return routes_list[idx]["filename"]
        else:
            for r in routes_list:
                if r["name"] == route_arg or r["filename"] == route_arg:
                    return r["filename"]
        print(f"[ERROR] 未找到路线: {route_arg}")
        sys.exit(1)

    if len(routes_list) == 1:
        print(f"[INFO] 自动选择唯一路线: {routes_list[0]['filename']}")
        return routes_list[0]["filename"]

    print("\n可用的路线:")
    for i, r in enumerate(routes_list, 1):
        print(f"  [{i}] {r['name']} ({r['points']} 个点)")

    while True:
        try:
            choice = int(input("\n选择路线编号: ").strip())
            return routes_list[choice - 1]["filename"]
        except (ValueError, IndexError):
            print(f"请输入 1-{len(routes_list)}")
        except EOFError:
            print("[ERROR] 非交互模式请用 --route 指定路线")
            sys.exit(1)


# ==================== 校准矩形 ====================


async def calibrate_corners(config, udid=None, rsd_host="127.0.0.1", rsd_port=None):
    runner = await cli_connect(udid=udid, rsd_host=rsd_host, rsd_port=rsd_port)
    localizer = runner.localizer

    rw = config.get("random_walk", {})
    old = rw.get("corners")

    if old:
        corners = {k: dict(v) for k, v in old.items()}
    else:
        default = {"lat": 28.735, "lng": 115.825}
        corners = {"nw": dict(default), "ne": dict(default), "se": dict(default), "sw": dict(default)}

    labels = [("nw", "西北"), ("ne", "东北"), ("se", "东南"), ("sw", "西南")]
    step_m = 20.0

    for key, label in labels:
        pos = corners[key]
        await localizer.set(pos["lat"], pos["lng"])

        print(f"\n--- 校准 {label}角 ({key}) ---")
        print(f"  步长: {step_m:.0f}m  |  W/S 南北 +/-  |  A/D 东西 +/-")
        print(f"  +/- 调步长  |  Enter 确认  |  当前位置: {pos['lat']:.8f}, {pos['lng']:.8f}")

        while True:
            cmd = input("  > ").strip().lower()

            if cmd == "":
                corners[key] = {"lat": round(pos["lat"], 8), "lng": round(pos["lng"], 8)}
                print(f"  已记录: {corners[key]['lat']:.8f}, {corners[key]['lng']:.8f}")
                break

            if cmd in ("w", "s"):
                delta = step_m / METERS_PER_DEG_LAT * (1 if cmd == "w" else -1)
                pos["lat"] += delta
            elif cmd in ("d", "a"):
                delta = step_m / (METERS_PER_DEG_LAT * math.cos(math.radians(pos["lat"])))
                pos["lng"] += delta * (1 if cmd == "d" else -1)
            elif cmd == "+":
                step_m = min(step_m * 2, 100)
            elif cmd == "-":
                step_m = max(step_m / 2, 1)
            elif cmd == "q":
                print("  已取消校准")
                await runner.close()
                return
            else:
                print(f"  W=北 S=南 A=西 D=东  +=放大步长 -=缩小步长  Enter=确认")
                continue

            await localizer.set(pos["lat"], pos["lng"])
            print(f"  ({pos['lat']:.8f}, {pos['lng']:.8f})  步长={step_m:.0f}m")

    rw["corners"] = corners
    config["random_walk"] = rw
    save_config(config)
    print(f"\n[OK] 四角已保存到 {CONFIG_FILE}")
    print(f"  NW: {corners['nw']['lat']:.8f}, {corners['nw']['lng']:.8f}")
    print(f"  NE: {corners['ne']['lat']:.8f}, {corners['ne']['lng']:.8f}")
    print(f"  SE: {corners['se']['lat']:.8f}, {corners['se']['lng']:.8f}")
    print(f"  SW: {corners['sw']['lat']:.8f}, {corners['sw']['lng']:.8f}")
    await runner.close()


# ==================== 开发者模式 ====================


async def handle_developer_mode(config, udid=None, rsd_host="127.0.0.1", rsd_port=None):
    runner = await cli_connect(udid=udid, rsd_host=rsd_host, rsd_port=rsd_port)
    rsd = runner.rsd

    try:
        status = await check_developer_mode(rsd)
    except Exception as e:
        print(f"[WARN] 无法查询开发者模式状态: {e}")
        print("  设备可能不支持此操作（iOS 15 及以下无此限制）")
        await runner.close()
        return True

    if status:
        print("[OK] 开发者模式已开启，无需额外操作")
        await runner.close()
        return True

    dev_info = rsd.peer_info.get("Properties", {})
    print(f"\n{'=' * 50}")
    print(f"  开发者模式 — 未开启")
    print(f"  设备: {dev_info.get('ProductType', '?')}  iOS {dev_info.get('OSVersion', '?')}")
    print(f"{'=' * 50}")
    print()
    print("  iOS 16+ 需要开启开发者模式才能使用虚拟定位。")
    print()
    print("  请选择操作：")
    print("  [1] 显示选项 — 在 iPhone 设置中显示开发者模式开关")
    print("     （无需重启，推荐）")
    print("     然后手动: 设置 → 隐私与安全性 → 开发者模式 → 开启")
    print("  [2] 完全激活 — 自动开启开发者模式（设备会重启一次）")
    print("  [Q] 返回菜单")
    print()

    while True:
        choice = input("请选择: ").strip().lower()
        if choice in ("q", "quit", ""):
            print("[SKIP] 跳过开发者模式设置")
            await runner.close()
            return False
        if choice == "1":
            try:
                await reveal_developer_mode_option(rsd)
                print()
                print("[OK] 已发送「显示开发者模式选项」指令")
                print("  请前往 iPhone: 设置 → 隐私与安全性 → 开发者模式")
                print("  打开开关后设备会自动重启，之后本工具即可正常使用。")
            except Exception as e:
                print(f"[ERROR] 操作失败: {e}")
            await runner.close()
            return False
        elif choice == "2":
            print()
            print("[INFO] 正在激活开发者模式...")
            print("  设备将重启，请勿断开连接。重启后会自动确认。")
            try:
                await enable_developer_mode(rsd)
                print("[OK] 开发者模式已激活！")
                await runner.close()
                return True
            except RuntimeError as e:
                print(f"[ERROR] {e}")
            except Exception as e:
                print(f"[ERROR] 激活失败: {e}")
            await runner.close()
            return False
        print("  请输入 1, 2 或 Q")


def start_stop_listener(runner):
    """F12 键停止（可选，pynput 不可用时跳过）"""
    try:
        from pynput import keyboard
    except ImportError:
        print("[INFO] pynput 未安装，使用 Ctrl+C 停止")
        return

    def on_press(key):
        if key == keyboard.Key.f12:
            print("\n[STOP] F12 停止")
            runner.request_stop()
            return False

    keyboard.Listener(on_press=on_press).start()


# ==================== 主流程 ====================


async def async_main(args, preset_mode=None, preset_route_name=None, rsd_host="127.0.0.1", rsd_port=None):
    global _json_lock

    use_json = getattr(args, "json", False)
    if use_json:
        import threading
        _json_lock = threading.Lock()

    config = load_config()

    if args.mode:
        if args.loop:
            config["loop_count"] = args.loop
        if args.duration:
            config.setdefault("random_walk", {})["duration_seconds"] = args.duration
        if args.interval is not None:
            config["point_interval"] = args.interval
        mode = args.mode
    else:
        mode = preset_mode

    if mode not in ("route", "random_walk", "pace", "calibrate", "developer_mode"):
        print(f"[ERROR] 未知模式: {mode}")
        sys.exit(1)

    if mode == "calibrate":
        await calibrate_corners(config, udid=args.udid, rsd_host=rsd_host, rsd_port=rsd_port)
        return

    if mode == "developer_mode":
        await handle_developer_mode(config, udid=args.udid, rsd_host=rsd_host, rsd_port=rsd_port)
        return

    if mode == "route":
        route_name = preset_route_name or select_route(route_arg=args.route)
    else:
        route_name = None
        rw = config.get("random_walk", {})
        if not rw.get("corners"):
            print("[ERROR] random_walk 模式需要在 config.json 中设置 random_walk.corners")
            print("  请使用交互模式设置矩形区域，或编辑 config.json")
            sys.exit(1)

    runner = await cli_connect(udid=args.udid, rsd_host=rsd_host, rsd_port=rsd_port)

    try:
        if not await check_developer_mode(runner.rsd):
            print("\n[WARN] 开发者模式未开启 — 虚拟定位可能不生效")
            print("  可用 python main.py --devmode 检查并开启")
            print()
    except Exception:
        pass

    start_stop_listener(runner)
    if use_json:
        asyncio.create_task(_stdin_reader(runner))

    try:
        await runner.run(mode, config, route_name=route_name, emit=make_cli_emit(mode, use_json))
    except asyncio.CancelledError:
        await runner.stop()
        raise
    except KeyboardInterrupt:
        print("\n[STOP] 用户中断")
    finally:
        await runner.close()


def main():
    atexit.register(stop_tunnel)

    parser = argparse.ArgumentParser(
        description="GeoPilot — iOS 虚拟定位 CLI 工具 (macOS)",
        allow_abbrev=False,
    )
    parser.add_argument("--mode", "-m", choices=["route", "random_walk", "pace", "developer_mode"],
                        help="运行模式")
    parser.add_argument("--route", "-r", help="路线名称或编号 (route 模式)")
    parser.add_argument("--loop", "-l", type=int, help="循环圈数 (route 模式)")
    parser.add_argument("--duration", "-d", type=int, help="运行时长/秒 (random_walk 模式)")
    parser.add_argument("--udid", "-u", help="目标设备 UDID")
    parser.add_argument("--rsd", help="手动指定 RSD 地址（不指定则自动启动 tunnel）")
    parser.add_argument("--interval", "-i", type=float, help="定位间隔（秒）")
    parser.add_argument("--devmode", action="store_true", help="检查/激活开发者模式")
    parser.add_argument("--json", action="store_true", help="JSON 行输出模式（供脚本调用）")
    parser.add_argument("--list-devices", action="store_true", help="列出 USB 连接的 iOS 设备")
    parser.add_argument("--web", action="store_true", help="启动本地 Web 界面")
    parser.add_argument("--port", type=int, default=8765, help="Web 界面端口（默认 8765）")
    parser.add_argument("--no-browser", action="store_true", help="启动 Web 界面时不自动打开浏览器")
    args = parser.parse_args()

    # --web: 本地 Web 界面
    if args.web:
        from backend.api import serve
        serve(port=args.port, open_browser=not args.no_browser)
        return

    # 解析 --rsd: 支持 "host:port" / "[ipv6]:port" / "host port" / 纯端口
    rsd_host, rsd_port = parse_rsd(args.rsd)

    # --list-devices: 仅列出设备
    if args.list_devices:
        devices = asyncio.run(list_devices_with_info())
        if not devices:
            print("未发现 iOS 设备")
            return
        print(f"发现 {len(devices)} 台设备:\n")
        for d in devices:
            print(f"  {d['device_name']}")
            print(f"    型号: {d['product_type']}")
            print(f"    系统: iOS {d['product_version']} ({d.get('build_version', '?')})")
            print(f"    UDID: {d['serial']}")
            print(f"    连接: {d['connection_type']}")
            print(f"    类型: {d.get('device_class', '?')}")
            print()
        return

    # --devmode
    if args.devmode:
        try:
            asyncio.run(handle_developer_mode(load_config(), udid=args.udid, rsd_host=rsd_host, rsd_port=rsd_port))
        except Exception as e:
            print(f"\n[ERROR] {e}")
            import traceback
            traceback.print_exc()
        print("\n程序结束")
        return

    # --mode: 命令行直跑
    if args.mode:
        try:
            asyncio.run(async_main(args, preset_mode=args.mode, rsd_host=rsd_host, rsd_port=rsd_port))
        except Exception as e:
            print(f"\n[ERROR] {e}")
            import traceback
            traceback.print_exc()
        finally:
            print("\n程序结束")
            if not args.json:
                try:
                    input("按回车键退出...")
                except EOFError:
                    pass
        return

    # 交互式菜单
    while True:
        config = load_config()
        mode, _, _ = interactive_setup(config)
        route_name = None

        if mode == "load_preset":
            # 加载预设配置
            presets = list_config_presets()
            if not presets:
                print(f"[INFO] {CONFIGS_DIR}/ 下没有预设文件")
                continue
            print("\n可用的场地预设:")
            for i, name in enumerate(presets, 1):
                print(f"  [{i}] {name}")
            print("  [0] 返回")
            while True:
                try:
                    c = input("\n选择预设: ").strip()
                    if c == "0":
                        break
                    idx = int(c) - 1
                    if 0 <= idx < len(presets):
                        preset = load_config_preset(presets[idx])
                        save_config(preset)
                        rw = preset.get("random_walk", {})
                        corners = rw.get("corners", {})
                        nw, se = corners.get("nw", {}), corners.get("se", {})
                        print(f"[OK] 已加载: {presets[idx]}")
                        print(f"     矩形: ({nw.get('lat', '?')}, {nw.get('lng', '?')}) → ({se.get('lat', '?')}, {se.get('lng', '?')})")
                        print(f"     配速: {rw.get('pace_min_per_km', '?')} min/km")
                        break
                    print(f"  请输入 0-{len(presets)}")
                except ValueError:
                    print(f"  请输入 0-{len(presets)}")
                except EOFError:
                    break
            continue

        if mode == "route":
            route_name = select_route()

        if mode in ("calibrate", "developer_mode"):
            try:
                asyncio.run(globals()[f"{'calibrate_corners' if mode == 'calibrate' else 'handle_developer_mode'}"](
                    load_config(), udid=args.udid, rsd_host=rsd_host, rsd_port=rsd_port))
            except Exception as e:
                print(f"\n[ERROR] {e}")
                import traceback
                traceback.print_exc()
            continue

        try:
            asyncio.run(async_main(args, preset_mode=mode, preset_route_name=route_name,
                                   rsd_host=rsd_host, rsd_port=rsd_port))
        except Exception as e:
            print(f"\n[ERROR] {e}")
            import traceback
            traceback.print_exc()
        break

    print("\n程序结束")
    try:
        input("按回车键退出...")
    except EOFError:
        pass


if __name__ == "__main__":
    main()
