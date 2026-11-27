#!/usr/bin/env bash
# LightNav systemd 安装 / 卸载脚本（需 root）
# 用法：
#   sudo bash install.sh              # 安装并启动
#   sudo bash install.sh --uninstall  # 卸载（保留数据和密码）
set -euo pipefail

APP_NAME="lightnav"
SERVICE_USER="lightnav"
CONF_DIR="/etc/lightnav"
CONF_FILE="${CONF_DIR}/${APP_NAME}.env"
UNIT_FILE="/etc/systemd/system/${APP_NAME}.service"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${NAV_INSTALL_DIR:-$SCRIPT_DIR}"
PYTHON_BIN="$(command -v python3 || true)"

log() { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m==>\033[0m %s\n' "$*"; }
die() { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "请用 sudo 或 root 运行本脚本"
[ -f "$INSTALL_DIR/server.py" ] || die "在 $INSTALL_DIR 找不到 server.py，请用 NAV_INSTALL_DIR 指定项目目录"
[ -f "$INSTALL_DIR/lightnav.service" ] || die "找不到 lightnav.service 模板"
[ -n "$PYTHON_BIN" ] || die "找不到 python3"

uninstall() {
  log "停止并禁用服务…"
  systemctl stop "$APP_NAME" 2>/dev/null || true
  systemctl disable "$APP_NAME" 2>/dev/null || true
  [ -f "$UNIT_FILE" ] && rm -f "$UNIT_FILE"
  log "删除 systemd unit：$UNIT_FILE"
  systemctl daemon-reload
  warn "已卸载服务。数据目录（$INSTALL_DIR/data）与密码配置（$CONF_FILE）已保留。"
  warn "如需彻底清除，请手动删除它们以及用户 $SERVICE_USER。"
  exit 0
}

if [[ "${1:-}" == "--uninstall" ]]; then
  uninstall
fi

log "安装目录：$INSTALL_DIR"
log "Python：$PYTHON_BIN"

# 1. 专用系统用户（无登录 shell、无 home）
if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
  log "创建系统用户 $SERVICE_USER …"
  useradd --system --no-create-home --shell /usr/sbin/nologin "$SERVICE_USER"
else
  warn "用户 $SERVICE_USER 已存在，跳过创建"
fi

# 2. 数据目录与权限
log "准备数据目录…"
mkdir -p "$INSTALL_DIR/data"
chown -R "$SERVICE_USER":"$SERVICE_USER" "$INSTALL_DIR/data"
chmod 750 "$INSTALL_DIR/data"

# 3. 密码配置：已有则保留，没有则生成随机密码
mkdir -p "$CONF_DIR"
chmod 750 "$CONF_DIR"
if [ -f "$CONF_FILE" ]; then
  warn "密码配置已存在（$CONF_FILE），保留原密码"
else
  GEN_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')"
  cat > "$CONF_FILE" <<EOF
# LightNav 环境变量（仅 root 可读，请勿提交到 git）
NAV_PORT=8000
NAV_PASSWORD=${GEN_PASSWORD}
EOF
  chmod 640 "$CONF_FILE"
  chown root:"$SERVICE_USER" "$CONF_FILE"
  log "已生成随机密码，写入 $CONF_FILE"
fi
# 确保属主/权限正确（即使文件是手工创建的）
chown root:"$SERVICE_USER" "$CONF_FILE"
chmod 640 "$CONF_FILE"
SHOW_PASSWORD="$(grep -E '^NAV_PASSWORD=' "$CONF_FILE" | head -1 | cut -d= -f2- || true)"

# 4. 由模板生成 unit（替换占位符）
log "生成 systemd unit…"
sed -e "s|__INSTALL_DIR__|$INSTALL_DIR|g" \
    -e "s|__PYTHON__|$PYTHON_BIN|g" \
    "$INSTALL_DIR/lightnav.service" > "$UNIT_FILE"
chmod 644 "$UNIT_FILE"

# 5. 启用并启动
log "重载 systemd 并启动服务…"
systemctl daemon-reload
systemctl enable "$APP_NAME"
systemctl restart "$APP_NAME"

# 6. 状态检查
sleep 1
if systemctl is-active --quiet "$APP_NAME"; then
  log "服务已启动 ✅"
else
  warn "服务未处于 active 状态，最近日志："
  journalctl -u "$APP_NAME" -n 20 --no-pager 2>/dev/null || true
  die "启动失败，请检查日志"
fi

PORT="$(grep -E '^NAV_PORT=' "$CONF_FILE" | head -1 | cut -d= -f2- || echo 8000)"
echo
log "访问地址： http://localhost:${PORT:-8000}"
[ -n "$SHOW_PASSWORD" ] && log "登录密码： $SHOW_PASSWORD （也保存在 $CONF_FILE）"
echo
echo "常用命令："
echo "  sudo systemctl status $APP_NAME"
echo "  sudo journalctl -u $APP_NAME -f"
echo "  sudo bash $SCRIPT_DIR/$(basename "$0") --uninstall"
