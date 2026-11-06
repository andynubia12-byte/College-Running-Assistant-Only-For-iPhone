# GeoPilot — iOS 虚拟定位工具 (macOS)

模拟 GPS 定位，用于校园跑等场景。提供本地 Web 界面和 CLI。

## 系统要求

- macOS
- Python 3.12+
- USB 连接的 iPhone（已解锁、信任此电脑、开发者模式已开启）

## 快速开始

```bash
# 1. 创建虚拟环境
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 2. 启动（1 = TUI 终端菜单，2 = GUI 浏览器界面）
./run.sh
# 或直接指定：./run.sh 1  /  ./run.sh 2

# 3. GUI：浏览器中点击「连接设备」→ 配置模式 → 开始
#    TUI：按菜单提示操作（隧道需要 sudo 密码，会在此终端提示）
```

## GUI（Web 界面）

- **设备**：扫描/连接 iPhone、隧道状态、开发者模式检查与激活、日志
- **配速跑道**：配速/时长/抖动/横向偏移，跑道预览
- **随机游走**：速度/时长/方向变化，矩形预览
- **路线播放**：routes/ 路线列表、圈数、GPX 导入
- **校准场地**：链式四角校准（左上 → 右上 → 右下 → 左下），可用浏览器定位作为基准；看手机地图把蓝点挪到角上即可
- **场地预设**：configs/ 预设的加载/保存/删除

服务只监听 `127.0.0.1`。`./run.sh 2` 使用端口 **8876**，可通过 `GEOPILOT_PORT=8877 ./run.sh 2` 覆盖。直接运行 `main.py --web` 的默认端口仍为 8765，可用 `--port` 修改。

## TUI / CLI 用法

```
python main.py [选项]

选项:
  --mode, -m {route,random_walk,pace,developer_mode}
                        运行模式
  --route, -r ROUTE     路线名称或编号
  --loop, -l LOOP       循环圈数（route 模式）
  --duration, -d DURATION
                        运行时长/秒（random_walk/pace 模式）
  --rsd RSD             start-tunnel 地址，格式：
                          host:port   (IPv4)
                          [ipv6]:port
                          host port   (空格分隔)
                          纯端口号    (默认 127.0.0.1)
  --udid, -u UDID       目标设备 UDID
  --devmode             检查/激活开发者模式
  --list-devices        列出 USB 连接的 iOS 设备
  --web                 启动本地 Web 界面
  --port PORT           Web 端口（默认 8765）
  --no-browser          启动 Web 时不自动开浏览器
  --json                JSON 行输出（供脚本调用）
```

### 示例

```bash
# 交互式菜单
python main.py

# 配速跑道（需先在 config.json 中配置矩形坐标）
python main.py -m pace

# 播放预设路线
python main.py -m route -r jxufe --loop 5

# 随机游走，10 分钟
python main.py -m random_walk -d 600

# 检查开发者模式
python main.py --devmode
```

不指定 `--rsd` 时会自动通过 `sudo start-tunnel` 建立隧道，密码提示会出现在终端。

### 停止运行

Web 界面点「停止」；CLI 按 `Ctrl+C`（如安装了 `pynput` 也可按 `F12`）。停止时会自动清除虚拟定位。

## 项目结构

```
├── main.py                 # 入口（CLI / --web）
├── web/                    # 前端单页（零构建 HTML/CSS/JS）
├── config.json             # 配置文件（含 last_location）
├── configs/                # 场地预设
├── routes/                 # 路线文件
├── backend/
│   ├── runner.py           # 统一运行核心（CLI/Web 共用）+ 四角校准会话
│   ├── api.py              # FastAPI 本地服务 + SSE
│   ├── device.py           # 设备连接（RSD via start-tunnel）
│   ├── device_models.py    # 设备型号映射表
│   ├── localization.py     # DVT LocationSimulation 虚拟定位
│   ├── modes.py            # 轨迹生成（跑道/随机/路线）
│   ├── routes.py           # 路线文件管理
│   └── config.py           # 配置管理
└── requirements.txt        # Python 依赖
```

## 依赖

| 包 | 用途 |
|---|---|
| pymobiledevice3 | iOS 设备通信（RSD, DVT, LocationSimulation） |
| fastapi + uvicorn | 本地 Web 服务与 SSE |

## 许可

内部工具，仅供开发测试使用。请勿用于违法行为。
