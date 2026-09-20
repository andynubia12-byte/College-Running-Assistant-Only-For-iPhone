# GeoPilot — iOS 虚拟定位 CLI 工具 (macOS)

模拟 GPS 定位，用于校园跑等场景。

## 系统要求

- macOS
- Python 3.12+
- USB 连接的 iPhone（已解锁、信任此电脑、开发者模式已开启）

## 快速开始

```bash
# 1. 创建虚拟环境
python3 -m venv .venv
source .venv/bin/activate
pip install pymobiledevice3

# 2. 查看已连接设备
python main.py --list-devices

# 3. 启动 RSD 隧道（新终端，需要 sudo）
sudo python -m pymobiledevice3 remote start-tunnel --udid <UDID> --protocol tcp --script-mode

# 4. 运行虚拟定位
python main.py --mode pace --rsd <HOST>:<PORT>
```

## 用法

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
```

### 示例

```bash
# 交互式菜单
python main.py

# 配速跑道（需先在 config.json 中配置矩形坐标）
python main.py -m pace --rsd 49151

# 播放预设路线
python main.py -m route -r jxufe --loop 5 --rsd 49151

# 随机游走，10 分钟
python main.py -m random_walk -d 600 --rsd 49151

# 检查开发者模式
python main.py --devmode --rsd 49151
```

### 停止运行

按 `Ctrl+C` 停止。如安装了 `pynput`，也可按 `F12` 停止。

## 项目结构

```
├── main.py                 # CLI 入口
├── config.json             # 配置文件
├── configs/                # 场地预设
├── routes/                 # 路线文件
├── backend/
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

## 许可

内部工具，仅供开发测试使用。请勿用于违法行为。
