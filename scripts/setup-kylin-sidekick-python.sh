#!/usr/bin/env bash
# ============================================================================
# setup-kylin-sidekick-python.sh  （完全离线，不下载任何东西）
#
# 1) 解压同目录里的 Sidekick Python 3.12 (aarch64) 到 /opt/sidekick-python
# 2) 配置环境变量：/etc/profile.d/sidekick-python.sh（PATH 置前）+ /usr/local/bin 软链接
# 3) 把 ./pkgs 里的 wheel 上传到 Nexus hosted 仓库
# 4) 自动检测镜像源地址（优先 group，不通则退到 hosted），写入 /etc/pip.conf
# 5) 用 pip 做一次 --dry-run 验证能从镜像源解析依赖
#
# 用法（root）：
#   sudo NEXUS_URL=http://192.168.1.10:8081 NEXUS_USER=admin NEXUS_PASS='xxx' \
#        bash setup-kylin-sidekick-python.sh
#
# 可选环境变量：
#   PYTHON_TARBALL  Python 压缩包路径（默认自动找同目录 cpython-*.tar.gz）
#   PYTHON_DIR      已解压好的 Python 目录（含 bin/python3，例如 Sidekick 的 payload/python）
#   PKGS_DIR        wheel 目录（默认 ./pkgs）
#   REQ_FILE        用于验证的 requirements.txt（默认同目录 requirements.txt）
#   PREFIX          安装位置（默认 /opt/sidekick-python）
#   NEXUS_URL / NEXUS_USER / NEXUS_PASS
#   REPO            hosted 仓库名，默认 pypi-local
#   GROUP_REPO      group 仓库名，默认 pypi-group
#   SKIP_UPLOAD=1   不上传（wheel 已经在 Nexus 里）
#   SKIP_SYMLINK=1  不建 /usr/local/bin 软链接（只配 PATH）
#   FORCE=1         已安装也强制重装
# ============================================================================
set -euo pipefail

PREFIX="${PREFIX:-/opt/sidekick-python}"
NEXUS_URL="${NEXUS_URL:-http://127.0.0.1:8081}"
NEXUS_USER="${NEXUS_USER:-admin}"
NEXUS_PASS="${NEXUS_PASS:-}"
REPO="${REPO:-pypi-local}"
GROUP_REPO="${GROUP_REPO:-pypi-group}"
SKIP_UPLOAD="${SKIP_UPLOAD:-0}"
SKIP_SYMLINK="${SKIP_SYMLINK:-0}"
FORCE="${FORCE:-0}"
HERE="$(cd "$(dirname "$0")" && pwd)"
PKGS_DIR="${PKGS_DIR:-$HERE/pkgs}"
REQ_FILE="${REQ_FILE:-$HERE/requirements.txt}"
PYTHON_TARBALL="${PYTHON_TARBALL:-}"
PYTHON_DIR="${PYTHON_DIR:-}"
NEXUS_URL="${NEXUS_URL%/}"

log()  { printf '>>> %s\n' "$*"; }
warn() { printf '[WARN] %s\n' "$*" >&2; }
die()  { printf '[ERROR] %s\n' "$*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || die "缺少命令: $1"; }

[[ "$(uname -m)" == "aarch64" ]] || die "当前架构是 $(uname -m)，本脚本只支持 aarch64 麒麟"
[[ $EUID -eq 0 ]] || die "请用 sudo / root 执行"
need curl
need tar

# ---------- 1) 安装 Python（只用本地文件）----------
install_python() {
  local py="$PREFIX/bin/python3"
  if [[ "$FORCE" != "1" && -x "$py" ]]; then
    log "已存在 $py ($($py -V 2>&1))，跳过解压（FORCE=1 可重装）"
    return 0
  fi

  local backup=""
  if [[ -e "$PREFIX" ]]; then
    backup="${PREFIX}.bak.$(date +%Y%m%d%H%M%S)"
    mv "$PREFIX" "$backup"
    log "旧目录已备份: $backup"
  fi
  mkdir -p "$(dirname "$PREFIX")"

  if [[ -n "$PYTHON_DIR" ]]; then
    [[ -x "$PYTHON_DIR/bin/python3" ]] || die "PYTHON_DIR 里没有 bin/python3: $PYTHON_DIR"
    log "复制已解压的 Python: $PYTHON_DIR"
    cp -a "$PYTHON_DIR" "$PREFIX"
  else
    if [[ -z "$PYTHON_TARBALL" ]]; then
      PYTHON_TARBALL="$(ls "$HERE"/cpython-3.12*-aarch64-unknown-linux-gnu-*.tar.gz 2>/dev/null | sort -V | tail -1 || true)"
    fi
    [[ -n "$PYTHON_TARBALL" && -f "$PYTHON_TARBALL" ]] || die "找不到 Python 压缩包。请把 cpython-3.12*-aarch64-unknown-linux-gnu-*.tar.gz 放到 $HERE，或设 PYTHON_TARBALL= / PYTHON_DIR="
    log "解压 Python: $PYTHON_TARBALL"
    local tmp; tmp="$(mktemp -d)"
    tar xzf "$PYTHON_TARBALL" -C "$tmp"
    [[ -d "$tmp/python/bin" ]] || die "压缩包结构不对（应有顶层 python/ 目录）"
    mv "$tmp/python" "$PREFIX"
    rm -rf "$tmp"
  fi

  [[ -x "$PREFIX/bin/python3" ]] || die "安装后找不到 $PREFIX/bin/python3"
  "$PREFIX/bin/python3" -m pip --version >/dev/null 2>&1 \
    || "$PREFIX/bin/python3" -m ensurepip --upgrade >/dev/null 2>&1 \
    || warn "pip 不可用（ensurepip 失败），后面验证会报错"
  log "Python OK: $("$PREFIX/bin/python3" -V)"
}

# ---------- 2) 环境变量 ----------
config_env() {
  cat > /etc/profile.d/sidekick-python.sh <<EOF
# Sidekick Python (由 setup-kylin-sidekick-python.sh 生成)
export SIDEKICK_PYTHON_HOME="$PREFIX"
case ":\$PATH:" in
  *":$PREFIX/bin:"*) ;;
  *) export PATH="$PREFIX/bin:\$PATH" ;;
esac
EOF
  chmod 644 /etc/profile.d/sidekick-python.sh
  log "已写入 /etc/profile.d/sidekick-python.sh（新开终端或 source 后生效）"

  if [[ "$SKIP_SYMLINK" != "1" ]]; then
    local py="$PREFIX/bin/python3"
    local pipw="/usr/local/bin/pip3.12"
    cat > "$pipw" <<EOF
#!/bin/sh
exec "$py" -m pip "\$@"
EOF
    chmod +x "$pipw"
    ln -sfn "$py"   /usr/local/bin/python3.12
    ln -sfn "$py"   /usr/local/bin/python3
    ln -sfn "$py"   /usr/local/bin/python
    ln -sfn "$pipw" /usr/local/bin/pip3
    ln -sfn "$pipw" /usr/local/bin/pip
    log "已建软链接: /usr/local/bin/{python,python3,pip,pip3} -> $PREFIX"
  fi
  export PATH="$PREFIX/bin:$PATH"
  hash -r 2>/dev/null || true
}

# ---------- 3) 上传 wheel ----------
upload_pkgs() {
  if [[ "$SKIP_UPLOAD" == "1" ]]; then log "SKIP_UPLOAD=1，跳过上传"; return 0; fi
  [[ -n "$NEXUS_PASS" ]] || die "请设置 NEXUS_PASS（或 SKIP_UPLOAD=1 跳过上传）"
  [[ -d "$PKGS_DIR" ]] || die "找不到 wheel 目录: $PKGS_DIR"

  local api="${NEXUS_URL}/service/rest/v1/components?repository=${REPO}"
  local failed="/tmp/sidekick_upload_failed.txt"; : > "$failed"
  mapfile -t FILES < <(find "$PKGS_DIR" -maxdepth 1 -type f \( -name '*.whl' -o -name '*.tar.gz' \) | sort)
  local total=${#FILES[@]} ok=0 skip=0 fail=0 i=0
  [[ $total -gt 0 ]] || die "$PKGS_DIR 里没有 wheel"
  log "上传 $total 个文件 -> 仓库 $REPO @ $NEXUS_URL"

  local f name resp http body
  for f in "${FILES[@]}"; do
    i=$((i+1)); name="$(basename "$f")"
    printf '[%3d/%3d] %s ... ' "$i" "$total" "$name"
    resp=$(curl -s -w '\n%{http_code}' -u "${NEXUS_USER}:${NEXUS_PASS}" -X POST "$api" -F "pypi.asset=@${f}" 2>&1 || true)
    http=$(printf '%s' "$resp" | tail -n1)
    body=$(printf '%s' "$resp" | sed '$d' | tr '\n' ' ' | cut -c1-160)
    case "$http" in
      200|201|204) echo OK; ok=$((ok+1)) ;;
      400) if echo "$body" | grep -qiE 'redeploy|already|exists|updating assets'; then
             echo "SKIP(已存在)"; skip=$((skip+1))
           else echo "FAIL(400)"; echo "$name # $body" >> "$failed"; fail=$((fail+1)); fi ;;
      401) echo "FAIL(401 账号/密码错误)"; echo "$name # 401" >> "$failed"; fail=$((fail+1)) ;;
      404) echo "FAIL(404 仓库 $REPO 不存在或不是 hosted)"; echo "$name # 404" >> "$failed"; fail=$((fail+1)) ;;
      *)   echo "FAIL($http)"; echo "$name # HTTP $http $body" >> "$failed"; fail=$((fail+1)) ;;
    esac
  done
  log "上传完成: 成功=$ok 已存在=$skip 失败=$fail"
  [[ $fail -eq 0 ]] || warn "有失败文件，见 $failed"
}

# ---------- 4) 自动检测镜像源并写 pip.conf ----------
url_ok() { # 返回 0 表示该 simple 地址可访问
  local code
  code=$(curl -s -o /dev/null -m 10 -w '%{http_code}' -u "${NEXUS_USER}:${NEXUS_PASS}" "$1" 2>/dev/null || echo 000)
  [[ "$code" == "200" ]]
}

detect_and_write_pip_conf() {
  local host; host="$(printf '%s' "$NEXUS_URL" | sed -E 's#^https?://##' | cut -d/ -f1 | cut -d: -f1)"
  local group_url="${NEXUS_URL}/repository/${GROUP_REPO}/simple/"
  local hosted_url="${NEXUS_URL}/repository/${REPO}/simple/"
  local chosen=""

  log "检测 Nexus 是否可达: $NEXUS_URL"
  local st; st=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "${NEXUS_URL}/service/rest/v1/status" 2>/dev/null || echo 000)
  [[ "$st" == "200" || "$st" == "401" || "$st" == "403" ]] || warn "Nexus 状态接口返回 $st（地址或端口可能不对，仍继续检测仓库）"

  if url_ok "${group_url}pip/"; then
    chosen="$group_url"; log "镜像源可用（group）: $group_url"
  elif url_ok "$group_url"; then
    chosen="$group_url"; log "镜像源可用（group）: $group_url"
  elif url_ok "${hosted_url}pip/" || url_ok "$hosted_url"; then
    chosen="$hosted_url"; warn "group($GROUP_REPO) 不可用，改用 hosted($REPO): $hosted_url（请检查 group 是否存在）"
  else
    die "镜像源都访问不了：$group_url 和 $hosted_url。请检查 NEXUS_URL、仓库名、匿名访问或账号"
  fi

  [[ -f /etc/pip.conf ]] && cp /etc/pip.conf "/etc/pip.conf.bak.$(date +%s)"
  cat > /etc/pip.conf <<EOF
[global]
index-url = ${chosen}
trusted-host = ${host}
timeout = 60
disable-pip-version-check = true
EOF
  log "已写入 /etc/pip.conf -> $chosen"
  PIP_INDEX_USED="$chosen"
}

# ---------- 5) 验证 ----------
verify() {
  local py="$PREFIX/bin/python3"
  "$py" -c "import ssl,sys; print('python', sys.version.split()[0], 'ssl ok')"
  "$py" -m pip --version
  if [[ -f "$REQ_FILE" ]]; then
    log "验证：pip 从镜像源解析 $REQ_FILE（--dry-run，不真正安装）"
    if "$py" -m pip install --dry-run -r "$REQ_FILE" -q; then
      log "验证通过：镜像源地址正确，依赖可全部解析"
    else
      warn "验证失败：镜像源可访问但依赖解析不全，通常是有 wheel 没上传成功，见上面的上传结果"
      return 1
    fi
  else
    warn "未找到 $REQ_FILE，跳过依赖验证（把 requirements.txt 放到脚本同目录即可）"
  fi
}

log "PKGS_DIR=$PKGS_DIR  PREFIX=$PREFIX"
log "NEXUS=$NEXUS_URL  hosted=$REPO  group=$GROUP_REPO"
install_python
config_env
upload_pkgs
detect_and_write_pip_conf
verify
echo
log "全部完成。新开终端（或执行 source /etc/profile.d/sidekick-python.sh）后："
log "  python -V        # 3.12.x"
log "  pip install -r requirements.txt"
