#!/usr/bin/env bash
# LightNav 启动脚本（在本机终端直接运行即可，进程会一直前台驻留）
set -e
cd "$(dirname "$0")"
echo "LightNav 启动中…"
exec python3 server.py
