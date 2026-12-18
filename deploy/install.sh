#!/usr/bin/env bash
set -euo pipefail

if ((BASH_VERSINFO[0] < 4)); then
  echo "Error: Bash 4.0 or newer is required (found ${BASH_VERSION})." >&2
  exit 1
fi

APP_NAME="xigai-exam-prep"
REPO_DEFAULT="${XIGAI_REPO:-HugehardJiang/xigai-exam-prep}"
DEFAULT_PORT="17891"
DEFAULT_HOST="0.0.0.0"
SYSTEMD_UNIT="/etc/systemd/system/${APP_NAME}.service"

COMMAND="install"
CLI_PORT=""
CLI_HOST=""
CLI_VERSION=""
CLI_DIR=""
CLI_MIRROR=""
CLI_LOCAL_TARBALL=""
FORCE=0
ASSUME_YES=0
LOG_LINES=100
LOG_FOLLOW=0
ARG_PORT_POS=""

TMP_DIR=""

cleanup() {
  if [[ -n "$TMP_DIR" && -d "$TMP_DIR" ]]; then
    rm -rf "$TMP_DIR"
  fi
}
trap cleanup EXIT

log_info() {
  printf '[INFO] %s\n' "$*"
}

log_warn() {
  printf '[WARN] %s\n' "$*" >&2
}

log_err() {
  printf '[ERROR] %s\n' "$*" >&2
}

die() {
  log_err "$*"
  exit 1
}

usage() {
  cat <<'EOF'
习概备考通 (xigai-exam-prep) Linux 一键部署与管理工具

用法:
  xigai <command> [options]
  install.sh [command] [options]

命令:
  install             安装服务 (默认命令)
  update              更新到最新版本或指定版本 (失败自动回滚)
  rollback            回滚到上一个已保留的版本
  status              查看运行状态、版本与访问地址
  logs                查看服务日志 (-n/--lines <N>, -f/--follow)
  restart             重启服务
  port <PORT>         修改监听端口并重启服务
  telemetry-status    检查 MySQL / Redis 连通性与遥测运行摘要 (CLI 专用)
  telemetry-reset     重置并重新开放一次性遥测可视化配置向导 (CLI 专用)
  version             查看当前已安装版本
  uninstall           彻底卸载服务与安装目录
  help                显示本帮助信息

选项:
  --port <N>          监听端口 (默认: 17891, 环境变量: XIGAI_PORT)
  --host <ADDR>       监听地址 (默认: 0.0.0.0, 环境变量: XIGAI_HOST)
  --version <VER>     指定版本 (如 v2.0.0 或 latest)
  --dir <DIR>         自定义安装目录 (环境变量: XIGAI_DIR)
  --mirror <PREFIX>   GitHub 加速镜像前缀 (如 https://gh-proxy.com/, 环境变量: GH_PROXY)
  --local-tarball <P> 使用本地离线包 .tar.gz 安装/更新 (跳过下载与校验)
  --force             强制覆盖安装
  -y, --yes           跳过交互确认
  -n, --lines <N>     logs 显示行数 (默认: 100)
  -f, --follow        logs 持续跟踪输出
  -h, --help          显示帮助

示例:
  curl -fsSL https://raw.githubusercontent.com/HugehardJiang/xigai-exam-prep/main/deploy/install.sh | sudo bash
  curl -fsSL https://gh-proxy.com/https://raw.githubusercontent.com/HugehardJiang/xigai-exam-prep/main/deploy/install.sh | sudo bash -s -- --mirror https://gh-proxy.com/
  xigai port 3000
  xigai update --mirror https://gh-proxy.com/
  xigai rollback
  xigai uninstall -y
EOF
}

resolve_realpath() {
  local target="$1"
  if command -v readlink >/dev/null 2>&1 && readlink -f "$target" >/dev/null 2>&1; then
    readlink -f "$target"
  elif command -v python3 >/dev/null 2>&1; then
    python3 -c 'import os, sys; print(os.path.realpath(sys.argv[1]))' "$target"
  else
    printf '%s\n' "$target"
  fi
}

is_root_systemd() {
  [[ "$(id -u)" -eq 0 ]] && command -v systemctl >/dev/null 2>&1 && [[ -d /run/systemd/system ]]
}

normalize_mirror() {
  local raw="${1:-}"
  if [[ -z "$raw" ]]; then
    printf ''
    return
  fi
  while [[ "$raw" == */ ]]; do
    raw="${raw%/}"
  done
  printf '%s/' "$raw"
}

normalize_version() {
  local raw="${1:-}"
  if [[ -z "$raw" || "$raw" == "latest" ]]; then
    printf '%s' "$raw"
    return
  fi
  if [[ "$raw" == v* ]]; then
    printf '%s' "$raw"
  else
    printf 'v%s' "$raw"
  fi
}

validate_port() {
  local port="$1"
  [[ "$port" =~ ^[0-9]+$ ]] || die "无效端口号: $port"
  ((port >= 1 && port <= 65535)) || die "端口号必须在 1-65535 之间: $port"
}

require_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "缺少依赖命令: $1，请先安装后重试。"
}

parse_args() {
  if (($# > 0)) && [[ "$1" != -* ]]; then
    case "$1" in
      install|update|uninstall|rollback|status|logs|restart|port|telemetry-status|telemetry-reset|version|help)
        COMMAND="$1"
        shift
        ;;
      *)
        die "未知命令: $1 (运行 help 查看用法)"
        ;;
    esac
  fi

  while (($# > 0)); do
    case "$1" in
      --port)
        (($# >= 2)) || die "--port 需要参数"
        CLI_PORT="$2"
        shift 2
        ;;
      --host)
        (($# >= 2)) || die "--host 需要参数"
        CLI_HOST="$2"
        shift 2
        ;;
      --version)
        (($# >= 2)) || die "--version 需要参数"
        CLI_VERSION="$2"
        shift 2
        ;;
      --dir)
        (($# >= 2)) || die "--dir 需要参数"
        CLI_DIR="$2"
        shift 2
        ;;
      --mirror)
        (($# >= 2)) || die "--mirror 需要参数"
        CLI_MIRROR="$2"
        shift 2
        ;;
      --local-tarball)
        (($# >= 2)) || die "--local-tarball 需要参数"
        CLI_LOCAL_TARBALL="$2"
        shift 2
        ;;
      --force)
        FORCE=1
        shift
        ;;
      -y|--yes)
        ASSUME_YES=1
        shift
        ;;
      -n|--lines)
        (($# >= 2)) || die "--lines 需要参数"
        LOG_LINES="$2"
        shift 2
        ;;
      -f|--follow)
        LOG_FOLLOW=1
        shift
        ;;
      -h|--help)
        COMMAND="help"
        shift
        ;;
      *)
        if [[ "$COMMAND" == "port" && -z "$ARG_PORT_POS" && "$1" != -* ]]; then
          ARG_PORT_POS="$1"
          shift
        else
          die "未知参数: $1 (运行 help 查看用法)"
        fi
        ;;
    esac
  done
}

detect_layout() {
  local self_path=""
  local self_dir=""
  if [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
    self_path="$(resolve_realpath "${BASH_SOURCE[0]}")"
    if [[ "$self_path" == */bin/xigai ]]; then
      self_dir="$(dirname "$(dirname "$self_path")")"
    fi
  fi

  if is_root_systemd; then
    USE_SYSTEMD=1
  else
    USE_SYSTEMD=0
  fi

  if [[ -n "$CLI_DIR" ]]; then
    INSTALL_DIR="${CLI_DIR%/}"
  elif [[ -n "${XIGAI_DIR:-}" ]]; then
    INSTALL_DIR="${XIGAI_DIR%/}"
  elif [[ -n "$self_dir" ]]; then
    INSTALL_DIR="$self_dir"
  elif ((USE_SYSTEMD == 1)); then
    INSTALL_DIR="/opt/${APP_NAME}"
  else
    INSTALL_DIR="${HOME}/.local/share/${APP_NAME}"
  fi

  if ((USE_SYSTEMD == 1)); then
    CLI_LINK="/usr/local/bin/xigai"
  elif [[ "$INSTALL_DIR" == "${HOME}/.local/share/${APP_NAME}" ]]; then
    CLI_LINK="${HOME}/.local/bin/xigai"
  else
    CLI_LINK=""
  fi

  CONFIG_FILE="${INSTALL_DIR}/config.env"
  CURRENT_LINK="${INSTALL_DIR}/current"
  RELEASES_DIR="${INSTALL_DIR}/releases"
  BIN_SCRIPT="${INSTALL_DIR}/bin/xigai"
  PID_FILE="${INSTALL_DIR}/run/xigai.pid"
  LOG_FILE="${INSTALL_DIR}/logs/xigai.log"
}

load_config() {
  CFG_PORT=""
  CFG_HOST=""
  CFG_REPO=""
  CFG_GH_PROXY=""

  if [[ -f "$CONFIG_FILE" ]]; then
    while IFS='=' read -r key val; do
      key="${key#"${key%%[![:space:]]*}"}"
      [[ -z "$key" || "$key" == \#* ]] && continue
      val="${val%$'\r'}"
      val="${val#\"}"
      val="${val%\"}"
      val="${val#\'}"
      val="${val%\'}"
      case "$key" in
        PORT) CFG_PORT="$val" ;;
        HOST) CFG_HOST="$val" ;;
        REPO) CFG_REPO="$val" ;;
        GH_PROXY) CFG_GH_PROXY="$val" ;;
      esac
    done < "$CONFIG_FILE"
  fi

  if [[ "$COMMAND" == "install" ]]; then
    PORT="${CLI_PORT:-${XIGAI_PORT:-${CFG_PORT:-$DEFAULT_PORT}}}"
    HOST="${CLI_HOST:-${XIGAI_HOST:-${CFG_HOST:-$DEFAULT_HOST}}}"
    REPO="${CFG_REPO:-$REPO_DEFAULT}"
    GH_PROXY="$(normalize_mirror "${CLI_MIRROR:-${GH_PROXY:-${CFG_GH_PROXY:-}}}")"
  else
    PORT="${CLI_PORT:-${CFG_PORT:-${XIGAI_PORT:-$DEFAULT_PORT}}}"
    HOST="${CLI_HOST:-${CFG_HOST:-${XIGAI_HOST:-$DEFAULT_HOST}}}"
    REPO="${CFG_REPO:-$REPO_DEFAULT}"
    GH_PROXY="$(normalize_mirror "${CLI_MIRROR:-${CFG_GH_PROXY:-${GH_PROXY:-}}}")"
  fi

  validate_port "$PORT"
}

save_config() {
  mkdir -p "$INSTALL_DIR"
  cat > "$CONFIG_FILE" <<EOF
PORT=${PORT}
HOST=${HOST}
REPO=${REPO}
GH_PROXY=${GH_PROXY}
EOF
}

http_download() {
  local url="$1"
  local dest="$2"
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL --retry 2 --connect-timeout 15 -o "$dest" "$url"
  elif command -v wget >/dev/null 2>&1; then
    wget -qO "$dest" "$url"
  else
    die "需要 curl 或 wget 以下载发布包。"
  fi
}

resolve_latest_version() {
  local latest_url="${GH_PROXY}https://github.com/${REPO}/releases/latest"
  local effective=""
  local tag=""

  if command -v curl >/dev/null 2>&1; then
    effective="$(curl -fsSLI --connect-timeout 15 -o /dev/null -w '%{url_effective}' "$latest_url" 2>/dev/null || true)"
    if [[ "$effective" == */releases/tag/* ]]; then
      tag="${effective##*/releases/tag/}"
      tag="${tag%%\?*}"
    fi
  fi

  if [[ -z "$tag" ]]; then
    local api_url="https://api.github.com/repos/${REPO}/releases/latest"
    local json_tmp="${TMP_DIR}/latest.json"
    if http_download "$api_url" "$json_tmp" 2>/dev/null; then
      tag="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("tag_name",""))' "$json_tmp" 2>/dev/null || true)"
    fi
  fi

  [[ -n "$tag" ]] || die "无法获取 ${REPO} 最新版本号，请检查网络或使用 --version / --mirror 指定。"
  normalize_version "$tag"
}

sha256_verify() {
  local file_path="$1"
  local expected_hex="$2"
  local actual_hex=""

  if command -v sha256sum >/dev/null 2>&1; then
    actual_hex="$(sha256sum "$file_path" | awk '{print $1}')"
  elif command -v shasum >/dev/null 2>&1; then
    actual_hex="$(shasum -a 256 "$file_path" | awk '{print $1}')"
  else
    actual_hex="$(python3 -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$file_path")"
  fi

  [[ "${actual_hex,,}" == "${expected_hex,,}" ]]
}

check_healthz() {
  local check_port="$1"
  local url="http://127.0.0.1:${check_port}/healthz"
  local body=""

  if command -v curl >/dev/null 2>&1; then
    body="$(curl -fsS --max-time 2 "$url" 2>/dev/null || true)"
  else
    body="$(python3 -c '
import sys, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=2) as r:
        if r.status == 200:
            print(r.read().decode("utf-8", "replace"))
except Exception:
    pass
' "$url" 2>/dev/null || true)"
  fi

  [[ "$body" == *'"status"'*'"ok"'* ]]
}

is_daemon_running() {
  if [[ ! -f "$PID_FILE" ]]; then
    return 1
  fi
  local pid=""
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  [[ "$pid" =~ ^[0-9]+$ ]] || return 1
  if ! kill -0 "$pid" 2>/dev/null; then
    return 1
  fi
  if [[ -r "/proc/${pid}/cmdline" ]]; then
    if ! tr '\0' ' ' < "/proc/${pid}/cmdline" 2>/dev/null | grep -q "serve\.py"; then
      return 1
    fi
  fi
  return 0
}

stop_daemon() {
  if [[ ! -f "$PID_FILE" ]]; then
    return 0
  fi
  local pid=""
  pid="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
    if [[ ! -r "/proc/${pid}/cmdline" ]] || tr '\0' ' ' < "/proc/${pid}/cmdline" 2>/dev/null | grep -q "serve\.py"; then
      kill -TERM "$pid" 2>/dev/null || true
      local i=0
      while kill -0 "$pid" 2>/dev/null && ((i < 25)); do
        sleep 0.2
        ((i += 1))
      done
      if kill -0 "$pid" 2>/dev/null; then
        kill -KILL "$pid" 2>/dev/null || true
      fi
    fi
  fi
  rm -f "$PID_FILE"
}

write_systemd_unit() {
  local py_bin=""
  py_bin="$(command -v python3)"
  cat > "$SYSTEMD_UNIT" <<EOF
[Unit]
Description=XiGai Exam Prep Web Service
After=network.target

[Service]
Type=simple
EnvironmentFile=${CONFIG_FILE}
EnvironmentFile=-${INSTALL_DIR}/telemetry.env
Environment=TELEMETRY_ENV_FILE=${INSTALL_DIR}/telemetry.env
WorkingDirectory=${CURRENT_LINK}
ExecStart=${py_bin} ${CURRENT_LINK}/deploy/serve.py --host \${HOST} --port \${PORT} --dir ${CURRENT_LINK}/dist
LimitNOFILE=65536
Restart=on-failure
RestartSec=3
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF
  chmod 644 "$SYSTEMD_UNIT"
  systemctl daemon-reload
  systemctl enable "${APP_NAME}.service" >/dev/null 2>&1 || true
}

migrate_legacy_telemetry_env() {
  local target_env="${INSTALL_DIR}/telemetry.env"
  [[ -f "$target_env" ]] && return 0

  local src=""
  local cand=""
  if [[ -f "${CURRENT_LINK}/telemetry.env" ]]; then
    src="${CURRENT_LINK}/telemetry.env"
  fi
  if [[ -z "$src" && -d "$RELEASES_DIR" ]]; then
    while IFS= read -r cand; do
      if [[ -f "$cand" ]]; then
        src="$cand"
        break
      fi
    done < <(ls -1dt "${RELEASES_DIR}"/*/telemetry.env 2>/dev/null || true)
  fi

  if [[ -n "$src" ]]; then
    mkdir -p "$INSTALL_DIR"
    local tmp_env="${target_env}.tmp.$$"
    cp -f "$src" "$tmp_env"
    chmod 600 "$tmp_env"
    mv -f "$tmp_env" "$target_env"
    chmod 600 "$target_env"
    rm -f "$src" 2>/dev/null || true
    log_info "已自动迁移旧版遥测配置: ${src} -> ${target_env}"
  fi
}

start_or_restart_service() {
  migrate_legacy_telemetry_env
  if ((USE_SYSTEMD == 1)); then
    write_systemd_unit
    systemctl restart "${APP_NAME}.service"
  else
    mkdir -p "$(dirname "$PID_FILE")" "$(dirname "$LOG_FILE")"
    stop_daemon
    (
      export TELEMETRY_ENV_FILE="${INSTALL_DIR}/telemetry.env"
      if [[ -f "${INSTALL_DIR}/telemetry.env" ]]; then
        set -a
        # shellcheck disable=SC1091
        source "${INSTALL_DIR}/telemetry.env"
        set +a
      fi
      nohup python3 "${CURRENT_LINK}/deploy/serve.py" \
        --host "$HOST" --port "$PORT" --dir "${CURRENT_LINK}/dist" \
        </dev/null >>"$LOG_FILE" 2>&1 &
      printf '%s\n' "$!" > "$PID_FILE"
    )
  fi
}

wait_for_healthy() {
  local attempts=30
  local i=0
  while ((i < attempts)); do
    if ((USE_SYSTEMD == 0)) && ! is_daemon_running; then
      return 1
    fi
    if check_healthz "$PORT"; then
      return 0
    fi
    sleep 0.5
    ((i += 1))
  done
  return 1
}

flip_current_symlink() {
  local target_dir="$1"
  ln -sfn "$target_dir" "${CURRENT_LINK}.tmp"
  mv -Tf "${CURRENT_LINK}.tmp" "$CURRENT_LINK"
}

locate_payload_root() {
  local extract_dir="$1"
  if [[ -f "${extract_dir}/dist/index.html" && -f "${extract_dir}/deploy/serve.py" ]]; then
    printf '%s' "$extract_dir"
    return
  fi

  local sub=""
  local count=0
  for entry in "$extract_dir"/*; do
    [[ -d "$entry" ]] || continue
    ((count += 1))
    sub="$entry"
  done
  if ((count == 1)) && [[ -f "${sub}/dist/index.html" && -f "${sub}/deploy/serve.py" ]]; then
    printf '%s' "$sub"
    return
  fi
  die "安装包结构无效: 未找到 dist/index.html 与 deploy/serve.py"
}

prune_old_releases() {
  local keep_a="${1:-}"
  local keep_b="${2:-}"
  local -a dirs=()
  while IFS= read -r d; do
    [[ -n "$d" ]] && dirs+=("$d")
  done < <(ls -1dt "${RELEASES_DIR}"/*/ 2>/dev/null | sed 's:/*$::' || true)

  local kept=0
  local d=""
  for d in "${dirs[@]}"; do
    if [[ "$d" == "$keep_a" || "$d" == "$keep_b" ]]; then
      ((kept += 1))
      continue
    fi
    if ((kept < 2)); then
      ((kept += 1))
      continue
    fi
    rm -rf "$d"
  done
}

collect_access_urls() {
  local urls=("http://127.0.0.1:${PORT}")
  local ip=""
  if command -v hostname >/dev/null 2>&1; then
    for ip in $(hostname -I 2>/dev/null || true); do
      [[ "$ip" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] || continue
      [[ "$ip" == 127.* ]] && continue
      urls+=("http://${ip}:${PORT}")
    done
  fi
  printf '%s\n' "${urls[@]}"
}

installed_version() {
  if [[ -f "${CURRENT_LINK}/VERSION" ]]; then
    tr -d '[:space:]' < "${CURRENT_LINK}/VERSION"
  else
    printf 'unknown'
  fi
}

print_success_summary() {
  local action_label="$1"
  local ver=""
  local cli_cmd="xigai"
  ver="$(installed_version)"
  if [[ -z "$CLI_LINK" ]]; then
    cli_cmd="${BIN_SCRIPT}"
  fi

  echo ""
  echo "=========================================="
  echo "  习概备考通 ${action_label}成功 (${ver})"
  echo "=========================================="
  echo "安装目录: ${INSTALL_DIR}"
  if ((USE_SYSTEMD == 1)); then
    echo "运行模式: systemd (${APP_NAME}.service)"
  else
    echo "运行模式: 用户态后台进程 (PID: $(cat "$PID_FILE" 2>/dev/null || echo '-'))"
  fi
  echo "访问地址:"
  while IFS= read -r u; do
    echo "  -> ${u}"
  done < <(collect_access_urls)
  echo "防火墙提示: 如通过公网或外部反代访问，请确保已放行 ${PORT}/tcp"
  echo ""
  echo "常用管理命令:"
  echo "  ${cli_cmd} status            查看状态"
  echo "  ${cli_cmd} telemetry-status  检查 MySQL/Redis 连接状态"
  echo "  ${cli_cmd} telemetry-reset   重置遥测可视化配置向导"
  echo "  ${cli_cmd} update            一键更新"
  echo "  ${cli_cmd} port 3000         修改端口"
  echo "  ${cli_cmd} rollback          回滚上一版本"
  echo "  ${cli_cmd} uninstall         彻底卸载"
  echo "=========================================="
}

install_self_cli() {
  local source_script=""
  if [[ -f "${CURRENT_LINK}/deploy/install.sh" ]]; then
    source_script="${CURRENT_LINK}/deploy/install.sh"
  elif [[ -n "${BASH_SOURCE[0]:-}" && -f "${BASH_SOURCE[0]}" ]]; then
    source_script="${BASH_SOURCE[0]}"
  fi

  mkdir -p "${INSTALL_DIR}/bin"
  if [[ -n "$source_script" ]]; then
    local real_src real_dst
    real_src="$(resolve_realpath "$source_script")"
    real_dst="$(resolve_realpath "$BIN_SCRIPT")"
    if [[ "$real_src" != "$real_dst" ]]; then
      local tmp_bin="${BIN_SCRIPT}.tmp.$$"
      cp -f "$source_script" "$tmp_bin"
      chmod 755 "$tmp_bin"
      mv -f "$tmp_bin" "$BIN_SCRIPT"
    fi
  fi
  [[ -f "$BIN_SCRIPT" ]] && chmod 755 "$BIN_SCRIPT"

  if [[ -n "$CLI_LINK" ]]; then
    mkdir -p "$(dirname "$CLI_LINK")"
    ln -sfn "$BIN_SCRIPT" "$CLI_LINK"
  fi
}

deploy_release() {
  local mode="$1" # install | update
  require_cmd python3
  require_cmd tar

  TMP_DIR="$(mktemp -d)"
  local extract_dir="${TMP_DIR}/extract"
  mkdir -p "$extract_dir"

  local target_ver=""
  local tarball_path=""
  local payload_root=""

  if [[ -n "$CLI_LOCAL_TARBALL" ]]; then
    [[ -f "$CLI_LOCAL_TARBALL" ]] || die "本地离线包不存在: $CLI_LOCAL_TARBALL"
    tarball_path="$CLI_LOCAL_TARBALL"
    tar -xzf "$tarball_path" -C "$extract_dir"
    payload_root="$(locate_payload_root "$extract_dir")"
    if [[ -n "$CLI_VERSION" && "$CLI_VERSION" != "latest" ]]; then
      target_ver="$(normalize_version "$CLI_VERSION")"
    elif [[ -f "${payload_root}/VERSION" ]]; then
      target_ver="$(normalize_version "$(tr -d '[:space:]' < "${payload_root}/VERSION")")"
    else
      target_ver="vlocal-$(date +%Y%m%d%H%M%S)"
    fi
  else
    if [[ -z "$CLI_VERSION" || "$CLI_VERSION" == "latest" ]]; then
      log_info "正在查询最新版本 (${REPO})..."
      target_ver="$(resolve_latest_version)"
    else
      target_ver="$(normalize_version "$CLI_VERSION")"
    fi

    local asset_name="${APP_NAME}-linux-server-${target_ver}.tar.gz"
    local base_dl="${GH_PROXY}https://github.com/${REPO}/releases/download/${target_ver}"
    tarball_path="${TMP_DIR}/${asset_name}"
    local sums_path="${TMP_DIR}/SHA256SUMS.txt"

    log_info "正在下载 ${asset_name}..."
    http_download "${base_dl}/${asset_name}" "$tarball_path"
    log_info "正在下载 SHA256SUMS.txt 校验完整性..."
    http_download "${base_dl}/SHA256SUMS.txt" "$sums_path"

    local expected_sha=""
    expected_sha="$(awk -v f="$asset_name" '$2 == f || $2 == ("*" f) {print $1; exit}' "$sums_path")"
    [[ -n "$expected_sha" ]] || die "SHA256SUMS.txt 中未找到 ${asset_name} 的校验记录"
    sha256_verify "$tarball_path" "$expected_sha" || die "SHA256 校验失败，已中止安装！"
    log_info "SHA256 校验通过。"

    tar -xzf "$tarball_path" -C "$extract_dir"
    payload_root="$(locate_payload_root "$extract_dir")"
  fi

  mkdir -p "$RELEASES_DIR" "${INSTALL_DIR}/bin" "${INSTALL_DIR}/logs" "${INSTALL_DIR}/run"

  local prev_target=""
  if [[ -L "$CURRENT_LINK" || -d "$CURRENT_LINK" ]]; then
    prev_target="$(resolve_realpath "$CURRENT_LINK")"
  fi

  local release_dir="${RELEASES_DIR}/${target_ver}"
  if [[ -e "$release_dir" ]]; then
    if [[ "$release_dir" == "$prev_target" ]]; then
      release_dir="${RELEASES_DIR}/${target_ver}-$(date +%Y%m%d%H%M%S)"
    else
      rm -rf "$release_dir"
    fi
  fi

  mkdir -p "$release_dir"
  cp -a "${payload_root}/." "$release_dir/"
  if [[ ! -f "${release_dir}/VERSION" ]]; then
    printf '%s\n' "$target_ver" > "${release_dir}/VERSION"
  fi
  chmod 755 "${release_dir}/deploy/serve.py"
  [[ -f "${release_dir}/deploy/telemetry_engine.py" ]] && chmod 755 "${release_dir}/deploy/telemetry_engine.py"
  [[ -f "${release_dir}/deploy/sync_engine.py" ]] && chmod 755 "${release_dir}/deploy/sync_engine.py"
  [[ -f "${release_dir}/deploy/install.sh" ]] && chmod 755 "${release_dir}/deploy/install.sh"
  if [[ -f "${release_dir}/deploy/telemetry.env.example" ]]; then
    cp -f "${release_dir}/deploy/telemetry.env.example" "${INSTALL_DIR}/telemetry.env.example"
  fi

  save_config
  flip_current_symlink "$release_dir"
  install_self_cli

  log_info "正在启动服务 (端口: ${PORT})..."
  start_or_restart_service

  if wait_for_healthy; then
    prune_old_releases "$release_dir" "$prev_target"
    if [[ "$mode" == "update" ]]; then
      print_success_summary "更新"
    else
      print_success_summary "安装"
    fi
    return 0
  fi

  log_err "健康检查失败: http://127.0.0.1:${PORT}/healthz 未在预期时间内返回 200 OK。"
  if ((USE_SYSTEMD == 1)); then
    journalctl -u "${APP_NAME}.service" -n 20 --no-pager >&2 || true
  elif [[ -f "$LOG_FILE" ]]; then
    tail -n 20 "$LOG_FILE" >&2 || true
  fi

  if [[ -n "$prev_target" && -d "$prev_target" ]]; then
    log_warn "正在自动回滚到上一版本 (${prev_target})..."
    flip_current_symlink "$prev_target"
    start_or_restart_service
    if wait_for_healthy; then
      log_warn "已成功回滚至上一版本，服务已恢复。"
    else
      log_err "自动回滚后服务仍未就绪，请检查日志。"
    fi
    rm -rf "$release_dir"
  fi
  exit 1
}

cmd_install() {
  if [[ -L "$CURRENT_LINK" && -d "$CURRENT_LINK" && "$FORCE" -eq 0 ]]; then
    die "检测到已安装在 ${INSTALL_DIR} (当前版本: $(installed_version))。如需更新请运行 update，或添加 --force 覆盖安装。"
  fi
  deploy_release "install"
}

cmd_update() {
  [[ -L "$CURRENT_LINK" && -d "$CURRENT_LINK" ]] || die "未检测到现有安装 (${INSTALL_DIR})，请先执行 install。"
  deploy_release "update"
}

cmd_rollback() {
  [[ -L "$CURRENT_LINK" && -d "$CURRENT_LINK" ]] || die "未检测到现有安装 (${INSTALL_DIR})。"
  local cur_target=""
  cur_target="$(resolve_realpath "$CURRENT_LINK")"

  local prev_candidate=""
  local d=""
  while IFS= read -r d; do
    [[ -n "$d" && "$d" != "$cur_target" && -d "${d}/dist" && -f "${d}/deploy/serve.py" ]] || continue
    prev_candidate="$d"
    break
  done < <(ls -1dt "${RELEASES_DIR}"/*/ 2>/dev/null | sed 's:/*$::' || true)

  [[ -n "$prev_candidate" ]] || die "没有可回滚的历史版本 (仅保留最近 2 个版本)。"

  log_info "正在回滚: ${cur_target##*/} -> ${prev_candidate##*/}"
  flip_current_symlink "$prev_candidate"
  start_or_restart_service

  if wait_for_healthy; then
    print_success_summary "回滚"
  else
    log_err "回滚版本健康检查失败，恢复原版本..."
    flip_current_symlink "$cur_target"
    start_or_restart_service
    exit 1
  fi
}

cmd_status() {
  if [[ ! -L "$CURRENT_LINK" || ! -d "$CURRENT_LINK" ]]; then
    echo "状态: 未安装 (${INSTALL_DIR})"
    return 1
  fi

  local ver=""
  ver="$(installed_version)"
  echo "应用名称: ${APP_NAME}"
  echo "安装目录: ${INSTALL_DIR}"
  echo "当前版本: ${ver}"
  echo "监听地址: ${HOST}:${PORT}"

  if ((USE_SYSTEMD == 1)); then
    local active="inactive"
    active="$(systemctl is-active "${APP_NAME}.service" 2>/dev/null || true)"
    echo "运行模式: systemd (${active})"
  else
    if is_daemon_running; then
      echo "运行模式: user-daemon (running, PID=$(cat "$PID_FILE"))"
    else
      echo "运行模式: user-daemon (stopped)"
    fi
  fi

  if check_healthz "$PORT"; then
    echo "健康检查: OK (http://127.0.0.1:${PORT}/healthz)"
    echo "访问地址:"
    while IFS= read -r u; do
      echo "  -> ${u}"
    done < <(collect_access_urls)
  else
    echo "健康检查: FAILED (http://127.0.0.1:${PORT}/healthz)"
    return 1
  fi
}

cmd_logs() {
  if ((USE_SYSTEMD == 1)); then
    if ((LOG_FOLLOW == 1)); then
      journalctl -u "${APP_NAME}.service" -n "$LOG_LINES" -f
    else
      journalctl -u "${APP_NAME}.service" -n "$LOG_LINES" --no-pager
    fi
  else
    [[ -f "$LOG_FILE" ]] || die "日志文件不存在: $LOG_FILE"
    if ((LOG_FOLLOW == 1)); then
      tail -n "$LOG_LINES" -f "$LOG_FILE"
    else
      tail -n "$LOG_LINES" "$LOG_FILE"
    fi
  fi
}

cmd_restart() {
  [[ -L "$CURRENT_LINK" && -d "$CURRENT_LINK" ]] || die "未检测到现有安装 (${INSTALL_DIR})。"
  log_info "正在重启服务..."
  start_or_restart_service
  wait_for_healthy || die "重启后健康检查失败。"
  log_info "服务重启成功 (http://127.0.0.1:${PORT}/healthz)。"
}

cmd_port() {
  [[ -L "$CURRENT_LINK" && -d "$CURRENT_LINK" ]] || die "未检测到现有安装 (${INSTALL_DIR})。"
  local new_port="${ARG_PORT_POS:-${CLI_PORT:-}}"
  [[ -n "$new_port" ]] || die "请指定端口号，例如: xigai port 3000"
  validate_port "$new_port"

  local old_port="$PORT"
  PORT="$new_port"
  save_config
  log_info "端口已修改: ${old_port} -> ${PORT}，正在重启服务..."
  start_or_restart_service

  if wait_for_healthy; then
    print_success_summary "端口修改"
  else
    log_err "新端口 ${PORT} 健康检查失败，正在恢复原端口 ${old_port}..."
    PORT="$old_port"
    save_config
    start_or_restart_service
    wait_for_healthy || true
    exit 1
  fi
}

cmd_version() {
  if [[ -L "$CURRENT_LINK" && -d "$CURRENT_LINK" ]]; then
    echo "$(installed_version)"
  else
    echo "not installed"
    return 1
  fi
}

cmd_telemetry_status() {
  [[ -L "$CURRENT_LINK" && -d "$CURRENT_LINK" ]] || die "未检测到现有安装 (${INSTALL_DIR})。"
  require_cmd python3
  migrate_legacy_telemetry_env
  local engine="${CURRENT_LINK}/deploy/telemetry_engine.py"
  [[ -f "$engine" ]] || die "当前版本不支持遥测诊断 (${engine} 不存在)。"
  python3 "$engine" --check --env-file "${INSTALL_DIR}/telemetry.env" --port "${PORT}"
}

cmd_telemetry_reset() {
  [[ -L "$CURRENT_LINK" && -d "$CURRENT_LINK" ]] || die "未检测到现有安装 (${INSTALL_DIR})。"
  migrate_legacy_telemetry_env
  local env_file="${INSTALL_DIR}/telemetry.env"
  if [[ -f "$env_file" ]]; then
    cp -f "$env_file" "${env_file}.bak"
    chmod 600 "${env_file}.bak"
    rm -f "$env_file"
    log_info "已归档旧遥测配置至 ${env_file}.bak 并移除当前锁定配置。"
  else
    log_info "未发现现有 ${env_file}，向导入口处于未锁定状态。"
  fi
  log_info "正在重启服务以重新开放 Web 图形化配置向导..."
  start_or_restart_service
  wait_for_healthy || die "重启后健康检查失败。"
  echo "=========================================="
  echo "  遥测配置已重置（Web 一次性向导已重新开放）"
  echo "  请访问站点并完成 Redis/MySQL 配置；保存后入口将自动永久锁定。"
  echo "=========================================="
}

cmd_uninstall() {
  if ((ASSUME_YES == 0)) && [[ -t 0 ]]; then
    printf '确认彻底卸载 %s (%s) 吗? [y/N]: ' "$APP_NAME" "$INSTALL_DIR"
    local reply=""
    read -r reply
    case "$reply" in
      y|Y|yes|YES) ;;
      *)
        echo "已取消卸载。"
        return 0
        ;;
    esac
  fi

  if ((USE_SYSTEMD == 1)); then
    systemctl stop "${APP_NAME}.service" 2>/dev/null || true
    systemctl disable "${APP_NAME}.service" 2>/dev/null || true
    if [[ -f "$SYSTEMD_UNIT" ]]; then
      rm -f "$SYSTEMD_UNIT"
      systemctl daemon-reload 2>/dev/null || true
    fi
  else
    stop_daemon
  fi

  if [[ -n "$CLI_LINK" && -L "$CLI_LINK" ]]; then
    local target=""
    target="$(resolve_realpath "$CLI_LINK")"
    if [[ "$target" == "$BIN_SCRIPT" || "$target" == "${INSTALL_DIR}/"* ]]; then
      rm -f "$CLI_LINK"
    fi
  elif [[ -n "$CLI_LINK" && -f "$CLI_LINK" ]]; then
    rm -f "$CLI_LINK"
  fi

  if [[ -d "$INSTALL_DIR" ]]; then
    rm -rf "$INSTALL_DIR"
  fi

  echo "已成功卸载 ${APP_NAME} 并清理目录 ${INSTALL_DIR}。"
}

main() {
  parse_args "$@"
  if [[ "$COMMAND" == "help" ]]; then
    usage
    return 0
  fi

  detect_layout
  load_config

  case "$COMMAND" in
    install) cmd_install ;;
    update) cmd_update ;;
    rollback) cmd_rollback ;;
    status) cmd_status ;;
    logs) cmd_logs ;;
    restart) cmd_restart ;;
    port) cmd_port ;;
    telemetry-status) cmd_telemetry_status ;;
    telemetry-reset) cmd_telemetry_reset ;;
    version) cmd_version ;;
    uninstall) cmd_uninstall ;;
    *) die "未知命令: $COMMAND" ;;
  esac
}

{
  main "$@"
  exit $?
}
