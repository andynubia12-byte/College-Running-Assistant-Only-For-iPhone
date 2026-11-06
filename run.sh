#!/bin/bash
cd "$(dirname "$0")" || exit 1
source ./.venv/bin/activate

choice="$1"
if [ -z "$choice" ]; then
  echo "GeoPilot"
  echo "  1) TUI  终端菜单"
  echo "  2) GUI  浏览器界面"
  printf "请选择 [1/2]: "
  read -r choice
fi

case "$choice" in
  1|tui|TUI) exec python3 main.py ;;
  2|gui|GUI) exec python3 main.py --web --port "${GEOPILOT_PORT:-8876}" ;;
  *) echo "无效选择: $choice"; echo "用法: ./run.sh [1|2]"; exit 1 ;;
esac
