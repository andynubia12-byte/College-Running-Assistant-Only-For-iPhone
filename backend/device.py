#!/usr/bin/env python3
"""设备连接和管理模块 (macOS — 通过 start-tunnel RSD)"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import time

from .config import CONFIG_FILE
from .device_models import DEVICE_MODELS


# ==================== 设备发现（usbmux，无需 root） ====================


def _dedupe_devices(devices):
    """
    同一台设备可能同时以 USB 和 Wi-Fi（Network）两种连接出现，
    按序列号去重，优先保留 USB 条目。
    """
    result = {}
    for d in devices:
        prev = result.get(d.serial)
        if prev is None or (d.connection_type == "USB" and prev.connection_type != "USB"):
            result[d.serial] = d
    return list(result.values())


async def list_usb_devices():
    """列出 USB 连接的 iOS 设备（通过系统 usbmuxd，无需 root）"""
    from pymobiledevice3.usbmux import list_devices
    return _dedupe_devices(await list_devices())


async def list_devices_with_info():
    """列出 USB 设备并获取完整信息（型号、系统版本、设备名）"""
    from pymobiledevice3.lockdown import create_using_usbmux

    mux_devices = await list_usb_devices()
    result = []
    for mux in mux_devices:
        info = {
            "serial": mux.serial,
            "connection_type": mux.connection_type,
        }
        try:
            lockdown = await create_using_usbmux(serial=mux.serial)
            all_values = lockdown.all_values
            info["device_name"] = all_values.get("DeviceName", "?")
            info["product_type"] = all_values.get("ProductType", "?")
            info["product_version"] = all_values.get("ProductVersion", "?")
            info["build_version"] = all_values.get("BuildVersion", "?")
            info["device_class"] = all_values.get("DeviceClass", "?")
        except Exception:
            info["device_name"] = mux.serial[:16] + "..."
            info["product_type"] = "?"
            info["product_version"] = "?"
        result.append(info)
    return result


# ==================== 自动启动隧道（平台自适应） ====================

_tunnel_process = None
_tunnel_address = None


def get_tunnel_address():
    """返回当前隧道 (host, port)，未建立时为 None"""
    return _tunnel_address


async def _auto_start_tunnel_macos(udid=None):
    """macOS: 通过系统 usbmuxd + start-tunnel 建立 RSD 隧道。"""
    global _tunnel_process, _tunnel_address

    stop_tunnel()  # 重复运行时先清掉旧隧道

    if udid is None:
        devices = await list_devices_with_info()
        if not devices:
            raise ConnectionError("未发现 iOS 设备")
        if len(devices) > 1:
            _print_device_list(devices)
            raise ConnectionError("多台设备，请用 --udid 指定")
        udid = devices[0]["serial"]
        print(f"[INFO] 自动选择: {devices[0]['device_name']} ({udid[:16]}...)")

    print(f"[INFO] 启动设备隧道（可能需要输入管理员密码）...")

    cmd = [
        "sudo", sys.executable, "-m", "pymobiledevice3", "remote", "start-tunnel",
        "--udid", udid, "--protocol", "tcp", "--script-mode",
    ]

    _tunnel_process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, text=True, start_new_session=True,
    )

    try:
        line = (await asyncio.to_thread(_tunnel_process.stdout.readline)).strip()
        parts = line.split()
        if len(parts) == 2:
            try:
                host, port = parts[0], int(parts[1])
            except ValueError:
                raise RuntimeError(f"start-tunnel 输出异常: {line!r}")
        elif _tunnel_process.poll() is not None:
            raise RuntimeError(
                f"start-tunnel 已退出 (code={_tunnel_process.returncode})，"
                "请确认 sudo 密码正确且设备已通过 USB 连接"
            )
        else:
            raise RuntimeError(f"start-tunnel 输出异常: {line!r}")
    except Exception:
        stop_tunnel()
        raise

    _tunnel_address = (host, port)
    print(f"[INFO] 隧道已建立: {host}:{port}")
    return host, port


async def _auto_start_tunnel_windows(udid=None):
    """Windows: 启动 tunneld 守护进程，通过 HTTP API 获取设备。"""
    global _tunnel_process
    from pymobiledevice3.tunneld.api import get_tunneld_devices, TUNNELD_DEFAULT_ADDRESS
    from pymobiledevice3.exceptions import TunneldConnectionError

    # 尝试连接已运行的 tunneld
    try:
        devices = await get_tunneld_devices()
        if devices:
            print("[INFO] tunneld 已在运行，直接使用")
            return TUNNELD_DEFAULT_ADDRESS
    except TunneldConnectionError:
        pass

    # 启动 tunneld
    print("[INFO] 启动 tunneld 服务（需要管理员权限）...")
    if getattr(sys, 'frozen', False):
        # 打包后的 exe
        _tunnel_process = subprocess.Popen(
            [sys.executable, "--tunneld"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    else:
        _tunnel_process = subprocess.Popen(
            [sys.executable, "-m", "pymobiledevice3", "remote", "tunneld"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )

    # 等待 tunneld 就绪
    for _ in range(30):
        time.sleep(0.5)
        try:
            devices = await get_tunneld_devices()
            if devices:
                print("[INFO] tunneld 已就绪")
                return TUNNELD_DEFAULT_ADDRESS
        except TunneldConnectionError:
            continue

    raise ConnectionError("tunneld 启动超时，请手动运行: python -m pymobiledevice3 remote tunneld")


async def auto_start_tunnel(udid=None):
    """
    自动启动 RSD 隧道（平台自适应）。

    macOS → start-tunnel (通过系统 usbmuxd)
    Windows → tunneld (TUN 虚拟网卡)
    """
    if sys.platform == "win32":
        return await _auto_start_tunnel_windows(udid)
    else:
        return await _auto_start_tunnel_macos(udid)


def stop_tunnel():
    """停止自动启动的隧道进程（连同 sudo 下的特权子进程一起结束）"""
    global _tunnel_process, _tunnel_address
    if _tunnel_process:
        try:
            os.killpg(os.getpgid(_tunnel_process.pid), signal.SIGTERM)
            _tunnel_process.wait(timeout=3)
        except Exception:
            try:
                os.killpg(os.getpgid(_tunnel_process.pid), signal.SIGKILL)
            except Exception:
                pass
        try:
            _tunnel_process.stdout.close()
        except Exception:
            pass
        _tunnel_process = None
    _tunnel_address = None


# ==================== RSD 连接 ====================


def parse_rsd(value):
    """
    解析 --rsd 字符串，返回 (host, port)。
    支持 "host:port" / "[ipv6]:port" / "host port" / 纯端口。
    """
    s = (value or "").strip()
    if not s:
        return "127.0.0.1", None
    if " " in s:
        host, port = s.rsplit(" ", 1)
        return host.strip("[]"), int(port)
    if s.startswith("[") and "]:" in s:
        i = s.index("]")
        return s[1:i], int(s[i + 2:])
    if ":" in s and s.count(":") == 1:
        host, port = s.rsplit(":", 1)
        return host, int(port)
    return "127.0.0.1", int(s)


async def connect_via_rsd(host="127.0.0.1", port=None, udid=None):
    """
    通过 start-tunnel 的 RSD 端点连接设备。

    start-tunnel 需提前启动：
        sudo python -m pymobiledevice3 remote start-tunnel --script-mode
    """
    from pymobiledevice3.remote.remote_service_discovery import RemoteServiceDiscoveryService

    if port is None:
        raise ConnectionError(
            "未指定 RSD 端口。请先启动 start-tunnel:\n"
            "  sudo python -m pymobiledevice3 remote start-tunnel --script-mode"
        )

    rsd = RemoteServiceDiscoveryService((host, port), name="usb")
    await rsd.connect()

    if udid:
        peer_udid = rsd.peer_info["Properties"]["UniqueDeviceID"]
        if peer_udid != udid:
            raise ValueError(
                f"设备 UDID 不匹配: 期望 {udid[:16]}..., 实际 {peer_udid[:16]}..."
            )

    return rsd


async def discover_and_connect(udid=None, rsd_host="127.0.0.1", rsd_port=None):
    """
    统一入口：发现设备并建立连接（平台自适应）。

    - 有 --rsd → 直连
    - 无 --rsd → 自动启动隧道
      - macOS: start-tunnel (usbmuxd)
      - Windows: tunneld (TUN 虚拟网卡)
    """
    if rsd_port:
        return await connect_via_rsd(host=rsd_host, port=rsd_port, udid=udid)

    if sys.platform == "win32":
        return await _discover_and_connect_windows(udid)
    else:
        host, port = await auto_start_tunnel(udid=udid)
        return await connect_via_rsd(host=host, port=port, udid=udid)


async def _discover_and_connect_windows(udid=None):
    """Windows: 通过 tunneld 发现并连接设备。"""
    from pymobiledevice3.tunneld.api import get_tunneld_devices
    from pymobiledevice3.exceptions import TunneldConnectionError

    # 启动 tunneld
    await _auto_start_tunnel_windows(udid)

    # 获取设备
    try:
        devices = await get_tunneld_devices()
    except TunneldConnectionError:
        raise ConnectionError("tunneld 已启动但无法获取设备列表")

    if not devices:
        raise ConnectionError("未发现 iOS 设备，请检查 USB 连接且设备已解锁")

    if len(devices) == 1:
        return devices[0]

    # 多设备选择
    if udid:
        for d in devices:
            if d.peer_info["Properties"]["UniqueDeviceID"] == udid:
                return d
        raise ValueError(f"未找到 UDID 为 {udid} 的设备")

    # 尝试上次选择的 UDID
    last_udid = None
    if CONFIG_FILE.exists():
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            last_udid = json.load(f).get("last_udid")
    if last_udid:
        for d in devices:
            if d.peer_info["Properties"]["UniqueDeviceID"] == last_udid:
                return d

    _print_device_list([
        {
            "device_name": d.peer_info["Properties"].get("DeviceName", "?"),
            "product_type": d.peer_info["Properties"].get("ProductType", "?"),
            "product_version": d.peer_info["Properties"].get("OSVersion", "?"),
            "serial": d.peer_info["Properties"]["UniqueDeviceID"],
        }
        for d in devices
    ])
    raise ConnectionError("多台设备，请用 --udid 指定")


def _print_device_list(devices):
    """打印设备列表"""
    print(f"\n发现 {len(devices)} 台设备:")
    for i, d in enumerate(devices, 1):
        name = d.get("device_name", "?")
        pt = d.get("product_type", "?")
        ver = d.get("product_version", "?")
        serial = d.get("serial", "?")
        print(f"  [{i}] {name}  {pt}  iOS {ver}  {serial[:16]}...")


# ==================== 设备信息 ====================


def format_device_info(rsd):
    """提取设备可读信息"""
    p = rsd.peer_info["Properties"]
    pt = p["ProductType"]
    name = p.get("DeviceName")
    if not name:
        try:
            all_vals = rsd.all_values
            if isinstance(all_vals, dict):
                name = all_vals.get("DeviceName")
        except Exception:
            pass
    if not name:
        name = p.get("DeviceClass") or pt
    return {
        "udid": p["UniqueDeviceID"],
        "product_type": pt,
        "model_name": DEVICE_MODELS.get(pt, pt),
        "os_version": p["OSVersion"],
        "name": name,
    }


# ==================== 开发者模式 ====================


async def check_developer_mode(rsd):
    """检查开发者模式状态，返回 True=已开启 / False=未开启 / None=不支持"""
    try:
        return await rsd.get_developer_mode_status()
    except Exception:
        return None  # iOS 15- 设备不支持此检查


async def reveal_developer_mode_option(rsd):
    """在设备上显示开发者模式选项"""
    from pymobiledevice3.services.amfi import AmfiService
    amfi = AmfiService(rsd)
    await amfi.reveal_developer_mode_option_in_ui()


async def enable_developer_mode(rsd):
    """完全激活开发者模式（设备会重启）"""
    from pymobiledevice3.services.amfi import AmfiService
    from pymobiledevice3.exceptions import DeviceHasPasscodeSetError
    amfi = AmfiService(rsd)
    try:
        await amfi.enable_developer_mode(enable_post_restart=True)
        return True
    except DeviceHasPasscodeSetError:
        raise RuntimeError("设备设置了锁屏密码，无法自动激活开发者模式。请先关闭锁屏密码再试。")
