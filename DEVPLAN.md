# GeoPilot 开发记录

## Web 界面（当前）

- `backend/runner.py`: 统一运行核心（CLI 与 Web 共用），管理设备连接、轨迹生成、
  停止/清除定位、`last_location` 持久化；`CalibrationSession` 实现四角链式校准
- `backend/api.py`: FastAPI 本地服务（仅 127.0.0.1），REST + SSE 推送运行事件
- `web/`: 零构建单页前端（原生 HTML/CSS/JS），设备/三种模式/校准/预设/运行仪表盘
- `main.py --web`: 启动 Web 界面（`run.sh` 默认走这里）
- 校准基准：浏览器定位（电脑定位）→ `last_location` → 上次保存的左上角 → 默认坐标

## macOS CLI 迁移

- 移除 PySide6 GUI（`ui/`, `app.py`）
- 移除 Windows tunneld（`tunneld_service.py`）
- `backend/device.py`: tunneld HTTP API → macOS 系统 usbmuxd + start-tunnel RSD
- 设备发现按序列号去重（USB 优先，避免 Wi-Fi 同步重复上报）
- 隧道进程按进程组回收（连 sudo 子进程一起杀）
- 依赖：`pymobiledevice3` + `fastapi` + `uvicorn`

## 历史

- WinUI 3 + FastAPI → PySide6 GUI → macOS CLI → Web 界面
