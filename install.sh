#!/usr/bin/env bash
# LightNav systemd 安装 / 卸载脚本（需 root）
# 用法：
#   sudo bash install.sh                        # 安装并启动（已有配置则保留）
#   sudo bash install.sh --port 8123            # 指定端口（覆盖已有）
#   sudo bash install.sh --password 'my-secret' # 指定密码（覆盖已有）
#   sudo bash install.sh --port 8123 --password 'p@ss'
#   sudo bash install.sh --uninstall            # 卸载（保留数据和密码）
set -euo pipefail

APP_NAME="lightnav"
SERVICE_USER="lightnav"
CONF_DIR="/etc/lightnav"
CONF_FILE="${CONF_DIR}/${APP_NAME}.env"
UNIT_FILE="/etc/systemd/system/${APP_NAME}.service"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIR="${NAV_INSTALL_DIR:-$SCRIPT_DIR}"
PYTHON_BIN="$(command -v python3 || true)"

log()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m==>\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<EOF
LightNav 安装脚本
  --port <1-65535>       指定监听端口（覆盖已有配置）
  --password <密码>      指定登录密码（覆盖已有配置）
  --uninstall            卸载服务（保留数据与密码）
  -h, --help             显示帮助
也可通过环境变量 NAV_INSTALL_DIR 指定项目目录（默认脚本所在目录）。
EOF
}

# ---- 参数解析 ----
PORT_ARG=""
PASS_ARG=""
DO_UNINSTALL=0
while [ "$#" -gt 0 ]; do
  case "$1" in
    --uninstall) DO_UNINSTALL=1; shift ;;
    --port)
      [ "$#" -ge 2 ] || die "--port 需要一个端口号"
      PORT_ARG="$2"; shift 2 ;;
    --port=*) PORT_ARG="${1#*=}"; shift ;;
    --password)
      [ "$#" -ge 2 ] || die "--password 需要一个密码"
      PASS_ARG="$2"; shift 2 ;;
    --password=*) PASS_ARG="${1#*=}"; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "未知参数：$1（用 --help 查看用法）" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "请用 sudo 或 root 运行本脚本"
[ -f "$INSTALL_DIR/server.py" ] || die "在 $INSTALL_DIR 找不到 server.py，请用 NAV_INSTALL_DIR 指定项目目录"
[ -f "$INSTALL_DIR/lightnav.service" ] || die "找不到 lightnav.service 模板"
[ -n "$PYTHON_BIN" ] || die "找不到 python3"

if [ -n "$PORT_ARG" ]; then
  [[ "$PORT_ARG" =~ ^[0-9]+$ ]] || die "--port 必须是 1-65535 的整数"
  [ "$((10#$PORT_ARG))" -ge 1 ] && [ "$((10#$PORT_ARG))" -le 65535 ] || die "--port 必须在 1-65535 之间"
fi

# 从 env 文件读取某个键的值（兼容带双引号的值）
read_env() {
  local key="$1" line val
  line="$(grep -E "^${key}=" "$CONF_FILE" 2>/dev/null | tail -1 || true)"
  [ -z "$line" ] && return 0
  val="${line#*=}"
  if [[ "$val" == \"*\" ]]; then
    val="${val:1:${#val}-2}"
    val="${val//\\\"/\"}"
    val="${val//\\\\/\\}"
  fi
  printf '%s' "$val"
}

uninstall() {
  log "停止并禁用服务…"
  systemctl stop "$APP_NAME" 2>/dev/null || true
  systemctl disable "$APP_NAME" 2>/dev/null || true
  if [ -f "$UNIT_FILE" ]; then rm -f "$UNIT_FILE"; log "删除 systemd unit：$UNIT_FILE"; fi
  systemctl daemon-reload
  warn "已卸载服务。数据目录（$INSTALL_DIR/data）与密码配置（$CONF_FILE）已保留。"
  warn "如需彻底清除，请手动删除它们以及用户 $SERVICE_USER。"
  exit 0
}

[ "$DO_UNINSTALL" -eq 1 ] && uninstall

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

# 3. 密码与端口配置
mkdir -p "$CONF_DIR"
chmod 750 "$CONF_DIR"

EXISTING_PORT="$(read_env NAV_PORT)"
EXISTING_PASS="$(read_env NAV_PASSWORD)"
FINAL_PORT="${PORT_ARG:-${EXISTING_PORT:-8000}}"
if [ -n "$PASS_ARG" ]; then
  FINAL_PASSWORD="$PASS_ARG"
elif [ -n "$EXISTING_PASS" ]; then
  FINAL_PASSWORD="$EXISTING_PASS"
else
  FINAL_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')"
  log "已生成随机密码"
fi
# 显式指定 --password 时，删除 web 端改密生成的 password.txt，
# 否则它优先级高于环境变量，会让 --password 看起来没生效。
if [ -n "$PASS_ARG" ] && [ -f "$INSTALL_DIR/data/password.txt" ]; then
  rm -f "$INSTALL_DIR/data/password.txt"
  log "已清除旧的 password.txt，使用 --password 指定的密码"
fi

# 重写 env 文件：更新已知键，原样保留其他行（如用户手工添加的 NAV_DATA_DIR）
ESC_PASS="${FINAL_PASSWORD//\\/\\\\}"
ESC_PASS="${ESC_PASS//\"/\\\"}"
TMP_CONF="${CONF_FILE}.tmp.$$"
{
  [ -f "$CONF_FILE" ] || echo "# LightNav 环境变量（仅 root 可读，请勿提交到 git）"
  if [ -f "$CONF_FILE" ]; then
    while IFS= read -r line || [ -n "$line" ]; do
      case "${line%%=*}" in
        NAV_PORT)     printf 'NAV_PORT=%s\n' "$FINAL_PORT" ;;
        NAV_PASSWORD) printf 'NAV_PASSWORD="%s"\n' "$ESC_PASS" ;;
        *)            printf '%s\n' "$line" ;;
      esac
    done < "$CONF_FILE"
  fi
  grep -q '^NAV_PORT=' "$CONF_FILE" 2>/dev/null     || printf 'NAV_PORT=%s\n' "$FINAL_PORT"
  grep -q '^NAV_PASSWORD=' "$CONF_FILE" 2>/dev/null || printf 'NAV_PASSWORD="%s"\n' "$ESC_PASS"
} > "$TMP_CONF"
mv -f "$TMP_CONF" "$CONF_FILE"
chown root:"$SERVICE_USER" "$CONF_FILE"
chmod 640 "$CONF_FILE"
log "配置已写入 $CONF_FILE（端口 $FINAL_PORT）"

# 4. 由模板生成 unit（替换占位符）
log "生成 systemd unit…"
sed -e "s|__INSTALL_DIR__|$INSTALL_DIR|g" \
    -e "s|__PYTHON__|$PYTHON_BIN|g" \
    "$INSTALL_DIR/lightnav.service" > "$UNIT_FILE"
chmod 644 "$UNIT_FILE"

# 5. 启用并启动
log "重载 systemd 并启动服务…"
systemctl daemon-reload
systemctl enable "$APP_NAME" >/dev/null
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

echo
log "访问地址： http://localhost:${FINAL_PORT}"
log "登录密码： $FINAL_PASSWORD （也保存在 $CONF_FILE）"
echo
echo "常用命令："
echo "  sudo systemctl status $APP_NAME"
echo "  sudo journalctl -u $APP_NAME -f"
echo "  sudo bash $SCRIPT_DIR/$(basename "$0") --uninstall"
