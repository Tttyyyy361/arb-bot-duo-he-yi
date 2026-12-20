#!/usr/bin/env bash
# 多平台可选极速价差监控 & 自动交易系统（多合一版）：一键安装 / 升级脚本
#
#   ./install.sh                    安装并启动（HTTPS 自签证书 + 登录密码，默认端口 8920）
#   ./install.sh --local            仅监听本机 127.0.0.1（配合 SSH 隧道访问，最安全）
#   ./install.sh --port 8925        指定面板端口（默认 8920，可与 8910 旧版并排共存）
#   ./install.sh --no-service       仅安装编译，不注册 systemd 服务
#   ./install.sh --reset-password   重新生成面板登录密码
#   ./install.sh --uninstall        停用并删除 systemd 服务（保留 data/ 加密凭据与账本）
#
# 环境要求：x86_64 Linux（Ubuntu 22.04 / 24.04 / 26.04 或 Debian 12 / 13）
set -euo pipefail
cd "$(dirname "$0")"
DIR="$(pwd)"
umask 077

# 独立版 CPython（固定版本 + SHA-256 校验，不动系统 Python）
PYTHON_VERSION="3.11.18"
PYTHON_BUILD="20261201"
PYTHON_SHA256="7fd4150a294393de06f419a5b4f4b76ade73ca6f8e976efc3363e7fe5a2044b2"
PYTHON_FILE="cpython-${PYTHON_VERSION}%2B${PYTHON_BUILD}-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
PYTHON_URLS="https://github.com/astral-sh/python-build-standalone/releases/download/${PYTHON_BUILD}/${PYTHON_FILE}
https://releases.astral.sh/github/python-build-standalone/releases/download/${PYTHON_BUILD}/${PYTHON_FILE}"
PY_HOME="lib/python-${PYTHON_VERSION}"

# Lighter 官方签名库（与 crates/exec/src/lighter_broker.rs 中的钉住版本和 SHA-256 严格一致）
SIGNER_VERSION="v1.0.10"
SIGNER_SHA256="1022a277cbb8fb9647886a611bc02151ad28cdbc5a02f7ac6416faa2898be392"
SIGNER_URL="https://github.com/elliottech/lighter-go/releases/download/${SIGNER_VERSION}/lighter-signer-linux-amd64.so"
SIGNER_PATH="lib/lighter-signer-linux-amd64.so"

ENGINE_BIN="bin/arb-web"
ENGINE_SHA_FILE="bin/.arb-web.sha256"
SERVICE="${DUOBOT_SERVICE:-arb-duo}"
UNIT="/etc/systemd/system/${SERVICE}.service"
INTERNAL_PORT="${DUOBOT_INTERNAL_PORT:-18921}"
SWAP_FILE="/var/tmp/arb-duo.swap"
SWAP_CREATED=0

say()  { printf '\n==> %s\n' "$*"; }
fail() { printf '\n安装未完成：%s\n' "$*" >&2; exit 1; }

cleanup_swap() {
  if [ "$SWAP_CREATED" = 1 ] && [ -f "$SWAP_FILE" ]; then
    $SUDO swapoff "$SWAP_FILE" >/dev/null 2>&1 || true
    $SUDO rm -f "$SWAP_FILE" >/dev/null 2>&1 || true
    SWAP_CREATED=0
  fi
}
trap cleanup_swap EXIT

mkdir -p data lib bin
chmod 700 data

MODE=""; PORT=""; WANT_SERVICE=1; RESET_PW=0; UNINSTALL=0
[ -f data/install.env ] && . data/install.env
MODE="${MODE:-public}"
PORT="${PORT:-8920}"
INTERNAL_PORT="${SAVED_INTERNAL_PORT:-$INTERNAL_PORT}"

while [ $# -gt 0 ]; do
  case "$1" in
    --local) MODE=local ;;
    --public) MODE=public ;;
    --port) shift; PORT="${1:-}" ;;
    --port=*) PORT="${1#*=}" ;;
    --internal-port) shift; INTERNAL_PORT="${1:-}" ;;
    --internal-port=*) INTERNAL_PORT="${1#*=}" ;;
    --no-service) WANT_SERVICE=0 ;;
    --reset-password) RESET_PW=1 ;;
    --uninstall) UNINSTALL=1 ;;
    -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) fail "未知参数：$1（运行 ./install.sh --help 查看帮助）" ;;
  esac
  shift
done

case "$DIR" in *[[:space:]]*) fail "安装路径不能包含空格：${DIR}" ;; esac
case "$PORT" in ''|*[!0-9]*) fail "端口必须是数字" ;; esac
[ "$PORT" -ge 1024 ] && [ "$PORT" -le 65535 ] || fail "端口范围须在 1024 ~ 65535"

HOST="${DUOBOT_HOST:-}"
if [ -z "$HOST" ]; then
  if [ "$MODE" = local ]; then HOST=127.0.0.1; else HOST=0.0.0.0; fi
fi

SUDO=""
if [ "$(id -u)" -ne 0 ]; then
  if command -v sudo >/dev/null 2>&1; then
    SUDO="sudo"
  else
    fail "当前不是 root 用户且系统没有 sudo，请切换到 root 后再运行"
  fi
fi
as_root() { if [ -n "$SUDO" ]; then $SUDO "$@"; else "$@"; fi; }
have_systemd() { command -v systemctl >/dev/null 2>&1 && [ -d /run/systemd/system ]; }

if [ "$UNINSTALL" = 1 ]; then
  if have_systemd && [ -f "$UNIT" ]; then
    as_root systemctl disable --now "$SERVICE" >/dev/null 2>&1 || true
    as_root rm -f "$UNIT"
    as_root systemctl daemon-reload
    echo "已停用并删除 systemd 服务 ${SERVICE}。"
  else
    echo "未找到 systemd 服务 ${SERVICE}。"
  fi
  echo "data/（加密密钥与账本）已保留。确认无仓位后可手动删除 ${DIR}"
  exit 0
fi

# ---------------------------------------------------------------- 1. 系统检查与依赖包
[ "$(uname -s)-$(uname -m)" = "Linux-x86_64" ] \
  || fail "只支持 x86_64（Intel/AMD）Linux 服务器，当前为 $(uname -s)-$(uname -m)"
getconf GNU_LIBC_VERSION >/dev/null 2>&1 \
  || fail "需要 glibc Linux（如 Ubuntu / Debian）"

APT_UPDATED=0
ensure_pkgs() {
  local missing=()
  for pair in "$@"; do
    local cmd="${pair%%:*}" pkg="${pair#*:}"
    if ! command -v "$cmd" >/dev/null 2>&1; then
      missing+=("$pkg")
    fi
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    command -v apt-get >/dev/null 2>&1 || fail "缺少系统依赖：${missing[*]}，请手动安装"
    say "安装系统基础依赖：${missing[*]}"
    if [ "$APT_UPDATED" = 0 ]; then
      as_root env DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=180 update -qq
      APT_UPDATED=1
    fi
    as_root env DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=180 install -y -qq "${missing[@]}"
  fi
}

ensure_pkgs "curl:curl" "tar:tar" "sha256sum:coreutils" "openssl:openssl" "gcc:build-essential" "pkg-config:pkg-config"
if [ "$MODE" = public ] && ! command -v openssl >/dev/null 2>&1; then
  fail "需要 openssl 生成 HTTPS 证书"
fi

# ---------------------------------------------------------------- 2. 下载并校验 Lighter 官方签名库 v1.0.10
check_signer() {
  [ -f "$SIGNER_PATH" ] && echo "${SIGNER_SHA256}  ${SIGNER_PATH}" | sha256sum -c --status
}
if check_signer; then
  say "Lighter 官方签名库已在（${SIGNER_VERSION}，SHA-256 校验通过）"
else
  say "下载 Lighter 官方签名库 ${SIGNER_VERSION}（elliottech/lighter-go）"
  curl -fL --retry 3 -sS -o "${SIGNER_PATH}.part" "$SIGNER_URL" || fail "签名库下载失败，请检查网络后重试"
  mv "${SIGNER_PATH}.part" "$SIGNER_PATH"
  if ! check_signer; then
    rm -f "$SIGNER_PATH"
    fail "签名库 SHA-256 与代码内钉住值不匹配，已删除！请勿绕过校验"
  fi
  echo "    SHA-256 校验通过"
fi
chmod 755 lib bin
chmod 644 "$SIGNER_PATH"

# ---------------------------------------------------------------- 3. 安装/升级 Rust 并编译高频引擎 arb-web
SRC_SHA="$( (cat Cargo.toml Cargo.lock; find crates -type f | LC_ALL=C sort | xargs sha256sum) | sha256sum | cut -d' ' -f1 )"
if [ -x "$ENGINE_BIN" ] && [ "$(cat "$ENGINE_SHA_FILE" 2>/dev/null || true)" = "$SRC_SHA" ]; then
  say "Rust 高频引擎 bin/arb-web 已是最新（跳过重复编译）"
else
  export PATH="$HOME/.cargo/bin:$PATH"
  rust_ok() {
    command -v cargo >/dev/null 2>&1 && command -v rustc >/dev/null 2>&1 || return 1
    local ver major minor
    ver="$(rustc --version 2>/dev/null | awk '{print $2}')"
    major="$(echo "$ver" | cut -d. -f1)"
    minor="$(echo "$ver" | cut -d. -f2)"
    [ "${major:-0}" -gt 1 ] || { [ "${major:-0}" -eq 1 ] && [ "${minor:-0}" -ge 88 ]; }
  }
  if ! rust_ok; then
    say "安装 / 更新 Rust stable 工具链（需要 >= 1.88）"
    curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --profile minimal --default-toolchain stable
    export PATH="$HOME/.cargo/bin:$PATH"
    rust_ok || fail "Rust 工具链安装后版本仍低于 1.88，请执行 rustup update stable 后重试"
  fi

  # 低内存服务器自动挂载 2GB 临时 Swap，防止 Rust Release 编译 OOM
  MEM_KB="$(awk '/MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)"
  SWP_KB="$(awk '/SwapTotal:/ {print $2}' /proc/meminfo 2>/dev/null || echo 0)"
  TOTAL_MB=$(( (MEM_KB + SWP_KB) / 1024 ))
  if [ "$TOTAL_MB" -lt 3800 ] && [ ! -f "$SWAP_FILE" ]; then
    say "检测到内存+Swap 仅 ${TOTAL_MB}MB，自动挂载 2GB 临时编译 Swap 防 OOM…"
    if as_root fallocate -l 2G "$SWAP_FILE" 2>/dev/null || as_root dd if=/dev/zero of="$SWAP_FILE" bs=1M count=2048 status=none; then
      as_root chmod 600 "$SWAP_FILE"
      as_root mkswap "$SWAP_FILE" >/dev/null
      as_root swapon "$SWAP_FILE"
      SWAP_CREATED=1
    fi
  fi

  say "编译 Rust 高频引擎 arb-web（首次约 3~8 分钟，请耐心等待）…"
  cargo build --release -p arb-web --bin arb-web --locked \
    || fail "Rust 高频引擎编译失败，请查看上方报错信息"
  cp target/release/arb-web "${ENGINE_BIN}.tmp"
  chmod 755 "${ENGINE_BIN}.tmp"
  mv "${ENGINE_BIN}.tmp" "$ENGINE_BIN"
  printf '%s\n' "$SRC_SHA" > "$ENGINE_SHA_FILE"
  cleanup_swap
  echo "    高频引擎编译完成：${ENGINE_BIN}"
fi

# ---------------------------------------------------------------- 4. 安装独立 Python 3.11.18 + 锁定依赖
rm -rf lib/.dl.* 2>/dev/null || true
py_ok() {
  [ -x "${PY_HOME}/bin/python3" ] \
    && [ "$("${PY_HOME}/bin/python3" -c 'import platform; print(platform.python_version())' 2>/dev/null)" = "$PYTHON_VERSION" ]
}
if ! py_ok; then
  say "下载独立版 Python ${PYTHON_VERSION}（置于 lib/，不污染系统 Python）"
  PY_TMP="$(mktemp -d "${DIR}/lib/.dl.XXXXXX")"
  PY_GOT=0
  for url in $PYTHON_URLS; do
    if curl -fL --retry 2 -sS -o "${PY_TMP}/python.tar.gz" "$url"; then PY_GOT=1; break; fi
  done
  [ "$PY_GOT" = 1 ] || { rm -rf "$PY_TMP"; fail "Python 下载失败，请检查网络连接后重试"; }
  if ! echo "${PYTHON_SHA256}  ${PY_TMP}/python.tar.gz" | sha256sum -c --status; then
    rm -rf "$PY_TMP"
    fail "Python 安装包 SHA-256 校验失败，已删除"
  fi
  tar -xzf "${PY_TMP}/python.tar.gz" -C "$PY_TMP" || { rm -rf "$PY_TMP"; fail "Python 解压失败"; }
  rm -rf "$PY_HOME"
  mv "${PY_TMP}/python" "$PY_HOME"
  rm -rf "$PY_TMP"
  py_ok || fail "独立 Python 在当前系统无法运行"
  echo "    SHA-256 校验通过"
fi

REQ_SHA="$(sha256sum requirements.txt | cut -d' ' -f1)"
venv_ok() {
  [ -x .venv/bin/python ] \
    && [ "$(.venv/bin/python -c 'import platform; print(platform.python_version())' 2>/dev/null)" = "$PYTHON_VERSION" ] \
    && [ "$(cat .venv/.requirements.sha256 2>/dev/null || true)" = "$REQ_SHA" ]
}
if venv_ok; then
  say "Python ${PYTHON_VERSION} 与锁定依赖已就绪"
else
  say "安装哈希锁定 Python 依赖（--require-hashes）"
  rm -rf .venv
  "${PY_HOME}/bin/python3" -m venv .venv || fail "创建虚拟环境失败"
  .venv/bin/python -m pip install --disable-pip-version-check --no-cache-dir -q \
    --require-hashes --only-binary :all: -r requirements.txt \
    || fail "依赖安装失败，请检查网络后重试"
  printf '%s\n' "$REQ_SHA" > .venv/.requirements.sha256
fi

# ---------------------------------------------------------------- 5. HTTPS 证书与面板密码
PUBLIC_IP=""
if [ "$MODE" = public ]; then
  PUBLIC_IP="$(curl -fsS -m 6 https://api.ipify.org 2>/dev/null || true)"
  case "$PUBLIC_IP" in *[!0-9a-fA-F.:]*|'') PUBLIC_IP="$(hostname -I 2>/dev/null | awk '{print $1}')" ;; esac
  if [ ! -s data/tls/cert.pem ] || [ ! -s data/tls/key.pem ]; then
    say "生成 10 年自签 HTTPS 证书（保护密码与私钥传输）"
    mkdir -p data/tls; chmod 700 data/tls
    SAN="DNS:localhost,IP:127.0.0.1"
    [ -n "$PUBLIC_IP" ] && SAN="${SAN},IP:${PUBLIC_IP}"
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 \
      -keyout data/tls/key.pem -out data/tls/cert.pem -subj "/CN=arb-duo-panel" \
      -addext "subjectAltName=${SAN}" >/dev/null 2>&1 || fail "HTTPS 证书生成失败"
    chmod 600 data/tls/key.pem data/tls/cert.pem
  fi
fi

NEW_PASSWORD=""
if [ ! -s data/auth.json ] || [ "$RESET_PW" = 1 ]; then
  NEW_PASSWORD="$(.venv/bin/python main.py passwd --generate | sed -n 's/^面板密码：//p')"
  [ -n "$NEW_PASSWORD" ] || fail "面板密码生成失败"
fi

# ---------------------------------------------------------------- 6. 离线单元测试自检
say "运行离线单元测试自检"
SELFTEST_LOG="$(mktemp)"
if ! .venv/bin/python -m unittest discover -s tests >"$SELFTEST_LOG" 2>&1; then
  tail -35 "$SELFTEST_LOG"; rm -f "$SELFTEST_LOG"
  fail "自测未通过，请把上方报错发给开发者排查"
fi
tail -2 "$SELFTEST_LOG"; rm -f "$SELFTEST_LOG"

printf 'MODE=%s\nPORT=%s\nSAVED_INTERNAL_PORT=%s\n' "$MODE" "$PORT" "$INTERNAL_PORT" > data/install.env

# ---------------------------------------------------------------- 7. 注册并启动 systemd 服务
SERVE_ARGS="--host ${HOST} --port ${PORT} --internal-port ${INTERNAL_PORT}"
[ "$MODE" = local ] && SERVE_ARGS="${SERVE_ARGS} --no-tls"
SCHEME=https; [ "$MODE" = local ] && SCHEME=http
STARTED=0

if [ "$WANT_SERVICE" = 1 ] && have_systemd; then
  say "配置并启动 systemd 服务 ${SERVICE}（开机自启 · 优雅停机）"
  as_root tee "$UNIT" >/dev/null <<EOF
[Unit]
Description=Multi-Venue High-Frequency Spread Arbitrage DuoBot (port ${PORT})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$(id -un)
WorkingDirectory=${DIR}
ExecStart=${DIR}/.venv/bin/python ${DIR}/main.py serve ${SERVE_ARGS}
Restart=on-failure
RestartSec=5
TimeoutStopSec=60
KillMode=mixed
UMask=0077
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF
  as_root systemctl daemon-reload
  as_root systemctl enable "$SERVICE" >/dev/null 2>&1 || true
  as_root systemctl restart "$SERVICE"
  for _ in $(seq 1 20); do
    if as_root systemctl is-active --quiet "$SERVICE"; then STARTED=1; break; fi
    sleep 0.5
  done
fi

echo ""
echo "================================================================"
echo "  多平台极速价差对冲（多合一版）安装完成！"
echo "================================================================"
if [ "$MODE" = public ]; then
  echo "  面板地址：https://${PUBLIC_IP:-你的服务器IP}:${PORT}"
  echo "  （浏览器首次打开会提示自签证书警告，点「高级 → 继续访问」即可）"
  echo "  （务必在云服务器安全组/防火墙放行 TCP ${PORT} 端口）"
else
  echo "  面板地址：http://127.0.0.1:${PORT}（本机模式，请用 SSH 隧道访问）"
fi
if [ -n "$NEW_PASSWORD" ]; then
  echo ""
  echo "  面板登录密码：${NEW_PASSWORD}"
  echo "  （请立刻记下！忘记可运行 ./install.sh --reset-password 重置）"
fi
echo ""
if [ "$STARTED" = 1 ]; then
  echo "  服务状态：运行中（systemd 服务名：${SERVICE}）"
  echo "  查看日志：sudo journalctl -u ${SERVICE} -f"
  echo "  重启服务：sudo systemctl restart ${SERVICE}"
else
  echo "  手动启动：.venv/bin/python main.py serve ${SERVE_ARGS}"
fi
echo "  升级更新：git pull && ./install.sh"
echo "================================================================"
