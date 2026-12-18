#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")" && pwd)"
DIST_DIR="$ROOT_DIR/dist"

if [ ! -f "$DIST_DIR/index.html" ]; then
  echo "未找到 dist/index.html，正在尝试构建..."
  if command -v npm >/dev/null 2>&1; then
    (cd "$ROOT_DIR" && npm run build)
  else
    echo "错误：未找到 dist/index.html 且系统未安装 npm。"
    exit 1
  fi
fi

if command -v python3 >/dev/null 2>&1; then
  PORT=$(python3 -c '
import socket
for p in range(8766, 8866):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        if s.connect_ex(("127.0.0.1", p)) != 0:
            print(p)
            break
')
  URL="http://127.0.0.1:${PORT}/"
  echo "正在启动本地离线服务: $URL"
  echo "按 Ctrl+C 可关闭服务。"
  if command -v open >/dev/null 2>&1; then
    (sleep 0.6 && open "$URL") &
  elif command -v xdg-open >/dev/null 2>&1; then
    (sleep 0.6 && xdg-open "$URL") &
  fi
  exec python3 -m http.server "$PORT" --bind 127.0.0.1 --directory "$DIST_DIR"
else
  echo "未检测到 python3，直接以浏览器打开离线单文件 dist/index.html ..."
  if command -v open >/dev/null 2>&1; then
    open "$DIST_DIR/index.html"
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$DIST_DIR/index.html"
  else
    echo "请手动用浏览器打开: $DIST_DIR/index.html"
  fi
fi
