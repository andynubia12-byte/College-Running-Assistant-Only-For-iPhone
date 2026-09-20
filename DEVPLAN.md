# GeoPilot macOS CLI 迁移完成

## 改动记录

- 移除 PySide6 GUI（`ui/`, `app.py`）
- 移除 Windows tunneld（`tunneld_service.py`）
- `backend/device.py`: tunneld HTTP API → macOS 系统 usbmuxd + start-tunnel RSD
- `main.py`: 精简为纯 CLI，支持 `--rsd` 和 `--list-devices`
- 依赖缩减到 `pymobiledevice3` 一个包
