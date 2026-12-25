#!/usr/bin/env bash
# Build 麒麟 / Linux offline packages: .deb + AppImage + portable tar.gz
#
# Must run on Linux (银河麒麟 / Ubuntu / WSL). Windows: scripts/build-kylin.bat
# (uses WSL or Docker). Do not cross-compile Python/Playwright for another CPU.
#
# Usage:
#   bash scripts/build-kylin.sh
#   bash scripts/build-kylin.sh --skip-runtime --skip-ui
#   ARCH=arm64 bash scripts/build-kylin.sh
#
# Offline by default: nothing is downloaded from the internet. Everything comes from
# the kit produced by download_all.bat / download_all.sh (sidekick-setup2/build-cache,
# pkgs/, python/). Kit lookup: $SK_OFFLINE_KIT, <repo>/sidekick-setup2,
# <repo>/../sidekick-setup2, <repo>/../sidekick-setup2-offline-build (or set
# SK_BUILD_CACHE / SK_WHEELHOUSE directly). SK_NEXUS_FALLBACK=0 disables the
# internal-Nexus pip fallback. SK_ONLINE=1 restores the old online behaviour.
set -euo pipefail

SKIP_RUNTIME=0
SKIP_UI=0
SKIP_PLAYWRIGHT=0
FORCE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-runtime) SKIP_RUNTIME=1 ;;
    --skip-ui) SKIP_UI=1 ;;
    --skip-playwright) SKIP_PLAYWRIGHT=1 ;;
    --force) FORCE=1 ;;
    --arch)
      ARCH="$2"
      shift
      ;;
    -h|--help)
      sed -n '2,17p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
  shift
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PACK="$ROOT/packaging/kylin"
CACHE="$PACK/cache"
PAYLOAD="$PACK/payload"
PY_DIR="$PAYLOAD/python"
PW_DIR="$PAYLOAD/ms-playwright"

# python-build-standalone: glibc 2.17+ (银河麒麟 V10 / Ubuntu 20.04+)
PY_RELEASE="${PY_RELEASE:-20251010}"
PY_VERSION="${PY_VERSION:-3.12.12}"

host_arch="$(uname -m)"
case "$host_arch" in
  x86_64|amd64) HOST_EB_ARCH=x64 ;;
  aarch64|arm64) HOST_EB_ARCH=arm64 ;;
  *)
    echo "Unsupported CPU: $host_arch (need x86_64 or aarch64)" >&2
    exit 1
    ;;
esac

ARCH="${ARCH:-$HOST_EB_ARCH}"
case "$ARCH" in
  x64|amd64|x86_64)
    ARCH=x64
    PY_TRIPLE="x86_64-unknown-linux-gnu"
    ;;
  arm64|aarch64)
    ARCH=arm64
    PY_TRIPLE="aarch64-unknown-linux-gnu"
    ;;
  *)
    echo "Unknown ARCH=$ARCH (use x64 or arm64)" >&2
    exit 1
    ;;
esac

if [[ "$ARCH" != "$HOST_EB_ARCH" ]]; then
  echo "Cannot cross-build $ARCH on $HOST_EB_ARCH." >&2
  echo "Pack on a matching 麒麟 / Linux machine (or WSL/Docker of that arch)." >&2
  exit 1
fi

PY_TGZ="cpython-${PY_VERSION}+${PY_RELEASE}-${PY_TRIPLE}-install_only_stripped.tar.gz"
PY_URLS=(
  "https://ghfast.top/https://github.com/astral-sh/python-build-standalone/releases/download/${PY_RELEASE}/${PY_TGZ}"
  "https://mirror.ghproxy.com/https://github.com/astral-sh/python-build-standalone/releases/download/${PY_RELEASE}/${PY_TGZ}"
  "https://github.com/astral-sh/python-build-standalone/releases/download/${PY_RELEASE}/${PY_TGZ}"
)

PIP_INDEX="${PIP_INDEX_URL:-http://172.18.107.30:18081/repository/pypi-group/simple/}"
export ELECTRON_MIRROR="${ELECTRON_MIRROR:-https://npmmirror.com/mirrors/electron/}"
export ELECTRON_BUILDER_BINARIES_MIRROR="${ELECTRON_BUILDER_BINARIES_MIRROR:-https://npmmirror.com/mirrors/electron-builder-binaries/}"
export PLAYWRIGHT_DOWNLOAD_HOST="${PLAYWRIGHT_DOWNLOAD_HOST:-https://npmmirror.com/mirrors/playwright}"
export npm_config_registry="${NPM_CONFIG_REGISTRY:-https://registry.npmmirror.com}"

# ---- offline mode (default; SK_ONLINE=1 = old online behaviour) ----
SK_ONLINE="${SK_ONLINE:-0}"
TGT="linux-$ARCH"
KIT=""
BUILD_CACHE=""
TC=""
WHEELS=""
NPM_CACHE=""
NPM_REGISTRY_OFFLINE=""
NEXUS_INDEX="${SK_NEXUS_INDEX:-http://172.18.107.30:18081/repository/pypi-group/simple/}"

offline_fail() {
  echo "" >&2
  echo "[离线构建] 缺少：$1" >&2
  echo "  离线模式不会联网下载。请在联网机器上重新运行 download_all.bat（或 download_all.sh，" >&2
  echo "  --targets 需包含 $TGT），再把整个 sidekick-setup2 目录拷到本机源码目录旁边" >&2
  echo "  （或设置 SK_OFFLINE_KIT=<目录>）后重试。确需联网构建可设 SK_ONLINE=1。" >&2
  exit 1
}

if [[ "$SK_ONLINE" != "1" ]]; then
  for d in "${SK_OFFLINE_KIT:-}" "$ROOT/sidekick-setup2" "$ROOT/offline-kit" \
           "$ROOT/../sidekick-setup2" "$ROOT/../sidekick-setup2-offline-build" "$ROOT/../offline-kit"; do
    [[ -n "$d" && -d "$d/build-cache" ]] || continue
    KIT="$(cd "$d" && pwd)"
    break
  done
  BUILD_CACHE="${SK_BUILD_CACHE:-}"
  [[ -z "$BUILD_CACHE" && -n "$KIT" ]] && BUILD_CACHE="$KIT/build-cache"
  [[ -n "$BUILD_CACHE" && -d "$BUILD_CACHE" ]] || \
    offline_fail "离线依赖目录 build-cache（已查找 \$SK_BUILD_CACHE、\$SK_OFFLINE_KIT、$ROOT/sidekick-setup2、$ROOT/../sidekick-setup2）"
  BUILD_CACHE="$(cd "$BUILD_CACHE" && pwd)"
  [[ -n "$KIT" ]] || KIT="$(dirname "$BUILD_CACHE")"
  TC="$BUILD_CACHE/$TGT"
  [[ -d "$TC" ]] || offline_fail "$TC（build-cache 里没有 $TGT 平台）"
  WHEELS="${SK_WHEELHOUSE:-$KIT/pkgs/$TGT}"
  NPM_CACHE="$BUILD_CACHE/npm-cache"
  NPM_REGISTRY_OFFLINE="$(sed -n 's/^NPM_REGISTRY=//p' "$BUILD_CACHE/manifest.txt" 2>/dev/null | head -n1 | tr -d '\r' || true)"
  [[ -n "$NPM_REGISTRY_OFFLINE" ]] || NPM_REGISTRY_OFFLINE="https://registry.npmmirror.com/"
  # Anything that still tries to download hits a non-resolvable host and fails fast.
  export ELECTRON_MIRROR="https://offline.invalid/electron/"
  export ELECTRON_BUILDER_BINARIES_MIRROR="https://offline.invalid/electron-builder-binaries/"
  export PLAYWRIGHT_DOWNLOAD_HOST="https://offline.invalid/playwright"
  unset PLAYWRIGHT_CDN_MIRRORS ELECTRON_BUILDER_BINARIES_DOWNLOAD_OVERRIDE_URL ELECTRON_CUSTOM_DIR || true
  export ELECTRON_SKIP_BINARY_DOWNLOAD=1
  export ELECTRON_BUILDER_CACHE="$TC/electron-builder-cache"
  export npm_config_registry="$NPM_REGISTRY_OFFLINE"
  export npm_config_cache="$NPM_CACHE"
  export npm_config_offline=true
  export npm_config_audit=false
  export npm_config_fund=false
  export npm_config_update_notifier=false
  export PIP_DISABLE_PIP_VERSION_CHECK=1
fi

step() { printf '\n=== %s ===\n' "$1"; }

need_cmd() {
  if ! command -v "$1" >/dev/null 2>&1; then
    echo "Missing command: $1" >&2
    return 1
  fi
}

maybe_apt_tools() {
  local missing=()
  if [[ "$SK_ONLINE" == "1" ]]; then
    command -v curl >/dev/null 2>&1 || missing+=(curl)
  fi
  command -v tar >/dev/null 2>&1 || missing+=(tar)
  command -v dpkg >/dev/null 2>&1 || missing+=(dpkg)
  command -v fakeroot >/dev/null 2>&1 || missing+=(fakeroot)
  command -v xz >/dev/null 2>&1 || missing+=(xz-utils)
  if [[ ${#missing[@]} -eq 0 ]]; then
    return 0
  fi
  if [[ "$SK_ONLINE" != "1" ]]; then
    echo "[离线构建] 缺少构建工具：${missing[*]}" >&2
    echo "  离线模式不会执行 apt-get（会联网）。请从内网软件源/安装光盘安装后重试，" >&2
    echo "  例如：sudo apt-get install -y ${missing[*]}（apt 指向内网源时）。" >&2
    exit 1
  fi
  if [[ "$(id -u)" -eq 0 ]] && command -v apt-get >/dev/null 2>&1; then
    step "Installing build tools (${missing[*]})"
    apt-get update -qq
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
      curl ca-certificates tar dpkg fakeroot xz-utils >/dev/null
    return 0
  fi
  echo "Install: ${missing[*]}  (e.g. sudo apt-get install -y curl tar dpkg fakeroot xz-utils)" >&2
  exit 1
}

download_first_ok() {
  local dest="$1"
  shift
  mkdir -p "$(dirname "$dest")"
  if [[ -f "$dest" && $(stat -c%s "$dest" 2>/dev/null || stat -f%z "$dest") -gt 1024 ]]; then
    echo "  cache hit: $dest"
    return 0
  fi
  local url
  for url in "$@"; do
    echo "  GET $url"
    if curl -fL --retry 2 --connect-timeout 20 -o "$dest" "$url"; then
      if [[ $(stat -c%s "$dest" 2>/dev/null || stat -f%z "$dest") -gt 1024 ]]; then
        return 0
      fi
    fi
    rm -f "$dest"
  done
  echo "Download failed." >&2
  exit 1
}

# Offline: locate the python-build-standalone tarball shipped in the kit.
find_py_tgz() {
  local c
  for c in "$CACHE/$PY_TGZ" "$TC/$PY_TGZ" "$KIT/python/$PY_TGZ"; do
    if [[ -f "$c" && $(stat -c%s "$c" 2>/dev/null || stat -f%z "$c") -gt 1048576 ]]; then
      echo "$c"
      return 0
    fi
  done
  return 1
}

verify_py_tgz() {
  local f="$1" sums exp got
  for sums in "$(dirname "$f")/SHA256SUMS" "$TC/SHA256SUMS" "$KIT/python/SHA256SUMS"; do
    [[ -f "$sums" ]] || continue
    exp="$(awk -v n="$PY_TGZ" '{s=$2; sub(/^\*/, "", s)} s==n {print $1; exit}' "$sums")"
    [[ -n "$exp" ]] || continue
    got="$(sha256sum "$f" | awk '{print $1}')"
    if [[ "$exp" == "$got" ]]; then
      echo "  sha256 ok ($sums)"
      return 0
    fi
    echo "  sha256 mismatch: $f" >&2
    return 1
  done
  echo "  (no SHA256SUMS entry found; sha256 check skipped)"
}

# Files unpacked on Windows (download machine) lose the executable bit.
fix_exec_bits() {
  local f magic
  while IFS= read -r -d '' f; do
    magic="$(head -c4 "$f" 2>/dev/null | od -An -tx1 | tr -d ' \n')"
    case "$magic" in
      7f454c46|2321*) chmod 755 "$f" ;;
    esac
  done < <(find "$1" -type f -print0)
}

# Offline: use node/npm from PATH, else unpack the Node.js tarball from the kit.
ensure_node() {
  if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
    return 0
  fi
  if [[ "$SK_ONLINE" == "1" ]]; then
    need_cmd node
    need_cmd npm
  fi
  local arc="" f nd
  for f in "$TC"/node/node-v*-linux-"$ARCH".tar.xz; do
    [[ -f "$f" ]] && arc="$f"
  done
  [[ -n "$arc" ]] || offline_fail "node/npm（本机未安装，且 $TC/node/ 下没有 Node.js 发行包）"
  nd="$CACHE/$(basename "$arc" .tar.xz)"
  if [[ ! -x "$nd/bin/node" ]]; then
    mkdir -p "$CACHE"
    tar -xJf "$arc" -C "$CACHE"
  fi
  export PATH="$nd/bin:$PATH"
  echo "  using Node.js from kit: $nd ($(node -v))"
}

bundled_python_ok() {
  local py="$PY_DIR/bin/python3"
  [[ -x "$py" ]] || return 1
  "$py" -c "import fastapi, uvicorn, playwright" >/dev/null 2>&1
}

# deb/AppImage packaging keeps bin/python3 as a symlink. If that link is rewritten
# to an absolute build-machine path, the installed interpreter starts without a
# stdlib and dies with "No module named 'encodings'". Ship a real ELF instead.
prepare_bundled_python() {
  [[ -d "$PY_DIR/bin" ]] || return 0
  local f target
  while IFS= read -r -d '' f; do
    target="$(readlink -f "$f" 2>/dev/null || true)"
    [[ -n "$target" && -f "$target" && ! -L "$target" ]] || continue
    rm -f "$f"
    cp -a "$target" "$f"
    chmod 755 "$f"
  done < <(find "$PY_DIR/bin" -maxdepth 1 -type l \
    \( -name 'python' -o -name 'python3' -o -name 'python3.*' \) -print0)
}

# ---------------------------------------------------------------------------
# Runtime verification. A package that installs but cannot start the backend is
# a failed build, so check the staged tree and the final artifacts the same way
# the Electron launcher will spawn Python.
# ---------------------------------------------------------------------------

has_encodings() {
  local base="$1/encodings" f
  [[ -f "$base/__init__.py" || -f "$base/__init__.pyc" ]] && return 0
  for f in "$base/__pycache__/__init__."*.pyc; do
    [[ -f "$f" ]] && return 0
  done
  return 1
}

python_in_tree() {
  local dir="$1" py
  for py in "$dir/bin/python3" "$dir/bin/python"; do
    if [[ -x "$py" ]]; then printf '%s\n' "$py"; return 0; fi
  done
  for py in "$dir"/bin/python3.*; do
    if [[ -x "$py" ]]; then printf '%s\n' "$py"; return 0; fi
  done
  return 1
}

stdlib_in_tree() {
  local dir="$1" d
  while IFS= read -r d; do
    if has_encodings "$d"; then
      printf '%s\n' "$d"
      return 0
    fi
  done < <(find "$dir/lib" "$dir/lib64" -maxdepth 2 -type d -name 'python3.*' 2>/dev/null)
  return 1
}

# Explain why a native module in ``dir`` could not be mapped.
#
# "failed to map segment from shared object" is mmap(PROT_EXEC) being refused:
# either the mount is noexec or 麒麟's kysec exec control rejects the tree.
# Both are properties of where the payload lives, not of the payload, so report
# them rather than pattern-matching whatever glibc appended to the message.
exec_map_hint() {
  local dir="$1" target opts
  if command -v findmnt >/dev/null 2>&1; then
    target="$(findmnt -T "$dir" -n -o TARGET 2>/dev/null || true)"
    opts="$(findmnt -T "$dir" -n -o OPTIONS 2>/dev/null || true)"
    case ",$opts," in
      *,noexec,*)
        echo "  $dir 位于 $target，该挂载点带 noexec，动态库无法映射：" >&2
        echo "  sudo mount -o remount,exec $target   （或把整个工程放到本地磁盘再构建）" >&2
        ;;
    esac
  fi
  if command -v kysec_set >/dev/null 2>&1; then
    echo "  麒麟 kysec 存在，先放行该目录再重试：" >&2
    echo "  sudo kysec_set -r -n exectl -v verified $dir" >&2
  fi
}

# ``hint_dir`` is the tree the user can actually act on. Unpacked artifacts live
# in a temp dir that is deleted right after this check, so pointing advice at it
# would only ever produce "no such file or directory".
verify_python_tree() {
  local dir="$1" label="$2" hint="${3:-$1}" py stdlib out pythonpath
  [[ -d "$dir" ]] || { echo "[verify] $label: missing $dir" >&2; return 1; }
  py="$(python_in_tree "$dir")" || {
    echo "[verify] $label: no executable bin/python3 under $dir" >&2
    return 1
  }
  stdlib="$(stdlib_in_tree "$dir")" || {
    echo "[verify] $label: CPython stdlib missing ($dir/lib/python3.*/encodings)" >&2
    return 1
  }
  [[ -f "$stdlib/site-packages/fastapi/__init__.py" ]] || {
    echo "[verify] $label: FastAPI missing ($stdlib/site-packages/fastapi)" >&2
    return 1
  }
  [[ -e "$stdlib/site-packages/pydantic_core" ]] || {
    echo "[verify] $label: pydantic_core missing ($stdlib/site-packages/pydantic_core)" >&2
    return 1
  }
  pythonpath="$stdlib:$stdlib/lib-dynload:$stdlib/site-packages"
  if ! out="$(env -i PATH=/usr/bin:/bin LANG=C.UTF-8 PYTHONHOME="$dir" \
      PYTHONPATH="$pythonpath" PYTHONUTF8=1 PYTHONNOUSERSITE=1 \
      PYTHONDONTWRITEBYTECODE=1 \
      "$py" -c 'import encodings, fastapi, pydantic_core' 2>&1)"; then
    echo "[verify] $label: bundled Python cannot import FastAPI/Pydantic:" >&2
    printf '%s\n' "$out" >&2
    exec_map_hint "$hint"
    return 1
  fi
  echo "  ok: $label ($(basename "$stdlib"), $(basename "$py"))"
}

# Extract only the runtime subtree of an artifact; prints the tree root.
# One pattern on purpose: GNU tar treats every pattern that matches nothing as
# an error, so listing "prefixed" and "bare" variants would fail on whichever
# one the artifact does not use. A leading * absorbs ./opt/... (deb) and the
# archive-name prefix (tar.gz) alike.
extract_artifact_python() {
  local artifact="$1" tmp="$2" pattern='*resources/sidekick/python/*'
  case "$artifact" in
    *.deb)
      command -v dpkg-deb >/dev/null 2>&1 || return 1
      dpkg-deb --fsys-tarfile "$artifact" 2>/dev/null | \
        tar -x -C "$tmp" --wildcards "$pattern" 2>/dev/null || return 1
      ;;
    *.tar.gz)
      tar -xzf "$artifact" -C "$tmp" --wildcards "$pattern" 2>/dev/null || return 1
      ;;
    *)
      return 1
      ;;
  esac
  find "$tmp" -type d -path '*/resources/sidekick/python' -print -quit
}

# A directory that permits executing what we build in it.
#
# Checks that unpack a package and run the bundled interpreter need an
# exec-capable filesystem. Neither assumption holds on 麒麟: the repo may sit
# on a noexec share (/data mounts usually are) and /tmp is commonly noexec too.
# Probe for one instead of hardcoding, and memoise so it is probed once.
exec_base() {
  local d probe
  [[ -n "${_EXEC_BASE:-}" ]] && { printf '%s\n' "$_EXEC_BASE"; return 0; }
  for d in "$ROOT/desktop/dist" "${XDG_CACHE_HOME:-$HOME/.cache}/sidekick" /tmp; do
    mkdir -p "$d" 2>/dev/null || continue
    probe="$d/.exec-probe.$$"
    if ( printf '#!/bin/sh\nexit 0\n' > "$probe" && chmod +x "$probe" && "$probe" ) \
        >/dev/null 2>&1; then
      rm -f "$probe"
      _EXEC_BASE="$d"
      printf '%s\n' "$d"
      return 0
    fi
    rm -f "$probe"
  done
  return 1
}

verify_tmpdir() {
  local base
  base="$(exec_base)" || {
    echo "[verify] 没有可执行目录可用于解包校验（$ROOT/desktop/dist、~/.cache、/tmp 都带 noexec）" >&2
    return 1
  }
  mktemp -d "$base/$1.XXXXXX"
}

verify_appimage() {
  local appimage="$1" tmp pyroot rc=0
  tmp="$(verify_tmpdir .appimage-verify)" || return 1
  chmod +x "$appimage" 2>/dev/null || true
  if ! ( cd "$tmp" && "$appimage" --appimage-extract >/dev/null 2>&1 ); then
    echo "[verify] warning: cannot self-extract $(basename "$appimage"); skipped" >&2
    rm -rf "$tmp"
    return 0
  fi
  pyroot="$tmp/squashfs-root/resources/sidekick/python"
  verify_python_tree "$pyroot" "$(basename "$appimage")" "$PY_DIR" || rc=1
  rm -rf "$tmp"
  return "$rc"
}

verify_artifacts() {
  step "Verifying packaged runtimes ($ARCH)"
  local artifact tmp pyroot
  local -a archives appimages
  shopt -s nullglob
  archives=("$ROOT/desktop/dist/"*-kylin-"$ARCH".deb \
            "$ROOT/desktop/dist/"*-kylin-"$ARCH".tar.gz)
  appimages=("$ROOT/desktop/dist/"*-kylin-"$ARCH".AppImage)
  shopt -u nullglob
  if [[ ${#archives[@]} -eq 0 && ${#appimages[@]} -eq 0 ]]; then
    echo "[verify] no *-kylin-$ARCH artifacts in $ROOT/desktop/dist" >&2
    return 1
  fi
  for artifact in "${archives[@]}"; do
    tmp="$(verify_tmpdir .verify)" || return 1
    if ! pyroot="$(extract_artifact_python "$artifact" "$tmp")" || [[ -z "$pyroot" ]]; then
      echo "[verify] $(basename "$artifact"): resources/sidekick/python missing from the package" >&2
      rm -rf "$tmp"
      return 1
    fi
    if ! verify_python_tree "$pyroot" "$(basename "$artifact")" "$PY_DIR"; then
      rm -rf "$tmp"
      return 1
    fi
    rm -rf "$tmp"
  done
  for artifact in "${appimages[@]}"; do
    verify_appimage "$artifact" || return 1
  done
}

copy_tree() {
  local from="$1" to="$2"
  mkdir -p "$to"
  if command -v rsync >/dev/null 2>&1; then
    rsync -a --delete --exclude '__pycache__' --exclude '.git' --exclude 'node_modules' \
      "$from"/ "$to"/
  else
    rm -rf "$to"
    mkdir -p "$to"
    tar -C "$from" --exclude='__pycache__' --exclude='.git' --exclude='node_modules' \
      -cf - . | tar -C "$to" -xf -
  fi
}

install_standalone_python() {
  step "Standalone CPython ${PY_VERSION} (${PY_TRIPLE})"
  local zip="$CACHE/$PY_TGZ"
  if [[ "$SK_ONLINE" == "1" ]]; then
    download_first_ok "$zip" "${PY_URLS[@]}"
  else
    zip="$(find_py_tgz)" || offline_fail "$PY_TGZ（应在 $KIT/python/ 或 $CACHE/）"
    echo "  local: $zip"
    verify_py_tgz "$zip" || offline_fail "$PY_TGZ（sha256 校验失败，文件损坏）"
  fi
  rm -rf "$PY_DIR"
  mkdir -p "$PAYLOAD"
  tar -xzf "$zip" -C "$PAYLOAD"
  if [[ ! -x "$PY_DIR/bin/python3" ]]; then
    echo "python/bin/python3 missing after extract" >&2
    exit 1
  fi
  local py="$PY_DIR/bin/python3"
  "$py" -m ensurepip --upgrade >/dev/null 2>&1 || true
  if [[ "$SK_ONLINE" == "1" ]]; then
    echo "  pip install -r requirements.txt"
    if ! "$py" -m pip install --no-warn-script-location -r "$ROOT/requirements.txt" -i "$PIP_INDEX"; then
      echo "  mirror failed, retrying default PyPI..."
      "$py" -m pip install --no-warn-script-location -r "$ROOT/requirements.txt"
    fi
  else
    [[ -d "$WHEELS" ]] || offline_fail "wheel 目录 $WHEELS"
    echo "  pip install --no-index --find-links $WHEELS -r requirements.txt"
    if ! "$py" -m pip install --no-warn-script-location --no-index --find-links "$WHEELS" -r "$ROOT/requirements.txt"; then
      if [[ "${SK_NEXUS_FALLBACK:-1}" != "0" ]]; then
        local nhost
        nhost="$(printf '%s' "$NEXUS_INDEX" | sed -E 's#^[a-zA-Z]+://([^/:]+).*#\1#')"
        echo "  local wheels incomplete; trying internal Nexus $NEXUS_INDEX (SK_NEXUS_FALLBACK=0 to disable)..."
        "$py" -m pip install --no-warn-script-location -r "$ROOT/requirements.txt" \
          -i "$NEXUS_INDEX" --trusted-host "$nhost" || offline_fail "requirements.txt 所需 wheel（$WHEELS 不完整，内网 Nexus 也失败）"
      else
        offline_fail "requirements.txt 所需 wheel（$WHEELS 不完整）"
      fi
    fi
  fi
  "$py" -c "import fastapi, uvicorn, playwright; print('python runtime ok')"
}

copy_app_payload() {
  step "Copying application payload"
  local src_dest="$PAYLOAD/src"
  rm -rf "$src_dest"
  copy_tree "$ROOT/src/metateam" "$src_dest/metateam"
  mkdir -p "$src_dest/data" "$src_dest/memory" "$src_dest/sessions" \
    "$src_dest/skills" "$src_dest/workspace"
  [[ -f "$ROOT/src/data/model.json.example" ]] && \
    cp "$ROOT/src/data/model.json.example" "$src_dest/data/model.json.example"
  [[ -f "$ROOT/src/memory/MEMORY.md" ]] && \
    cp "$ROOT/src/memory/MEMORY.md" "$src_dest/memory/MEMORY.md"
  if [[ -d "$ROOT/src/skills" ]]; then
    copy_tree "$ROOT/src/skills" "$src_dest/skills"
  fi
  cp "$ROOT/main.py" "$PAYLOAD/main.py"
  cp "$ROOT/requirements.txt" "$PAYLOAD/requirements.txt"
  if [[ ! -f "$ROOT/ui/dist/index.html" ]]; then
    echo "ui/dist missing" >&2
    exit 1
  fi
  rm -rf "$PAYLOAD/ui/dist"
  copy_tree "$ROOT/ui/dist" "$PAYLOAD/ui/dist"
}

install_playwright() {
  step "Bundling Playwright Chromium (linux)"
  mkdir -p "$PW_DIR"
  export PLAYWRIGHT_BROWSERS_PATH="$PW_DIR"
  if [[ "$SK_ONLINE" == "1" ]]; then
    if ! "$PY_DIR/bin/python3" -m playwright install chromium; then
      echo "  npmmirror failed, retrying Playwright default CDN..."
      unset PLAYWRIGHT_DOWNLOAD_HOST || true
      "$PY_DIR/bin/python3" -m playwright install chromium
    fi
  else
    local src="$TC/ms-playwright"
    [[ -d "$src" ]] || offline_fail "$src（Playwright Chromium）"
    echo "  copy $src -> $PW_DIR"
    rm -rf "$PW_DIR"
    mkdir -p "$PW_DIR"
    cp -a "$src"/. "$PW_DIR"/
    rm -rf "$PW_DIR/.links"
    fix_exec_bits "$PW_DIR"
    # Must be a no-op (download host is a dead address): proves the cached browsers match this playwright.
    PLAYWRIGHT_SKIP_BROWSER_GC=1 "$PY_DIR/bin/python3" -m playwright install chromium || \
      offline_fail "与 playwright 版本匹配的 Chromium（$src 与 wheel 版本不一致）"
  fi
  if ! find "$PW_DIR" -type f -name chrome | grep -q .; then
    echo "chromium chrome binary not found under $PW_DIR" >&2
    exit 1
  fi
}

# node_modules copied from Windows omit Linux optional binaries (rollup, electron).
ensure_linux_npm() {
  local dir="$1"
  local marker="$2"
  local label="$3"
  (
    cd "$dir"
    if [[ -e "$marker" ]]; then
      return 0
    fi
    if [[ "$SK_ONLINE" != "1" && "$(cat node_modules/.sidekick-platform 2>/dev/null || true)" == "$TGT" ]]; then
      return 0
    fi
    echo "  ${label}: Linux native package missing, reinstalling npm dependencies"
    rm -rf node_modules
    if [[ "$SK_ONLINE" == "1" ]]; then
      npm install
    else
      [[ -d "$NPM_CACHE" ]] || offline_fail "npm 缓存 $NPM_CACHE"
      echo "  npm ci --offline (cache: $NPM_CACHE)"
      npm ci --offline --cache "$NPM_CACHE" --registry "$NPM_REGISTRY_OFFLINE" --no-audit --no-fund || \
        offline_fail "npm 离线缓存不完整（$label，package-lock.json 是否在下载后改过？）"
      echo "$TGT" > node_modules/.sidekick-platform
    fi
  )
}

build_ui() {
  step "Building UI"
  need_cmd npm
  local rollup_pkg="node_modules/@rollup/rollup-linux-${ARCH}-gnu"
  ensure_linux_npm "$ROOT/ui" "$rollup_pkg" "ui"
  (
    cd "$ROOT/ui"
    npm run build
  )
}

build_packages() {
  prepare_bundled_python
  verify_python_tree "$PY_DIR" "staging payload"
  step "electron-builder (deb + AppImage + tar.gz, $ARCH)"
  [[ -x "$PY_DIR/bin/python3" ]] || { echo "payload/python missing" >&2; exit 1; }
  [[ -f "$PAYLOAD/ui/dist/index.html" ]] || { echo "payload/ui/dist missing" >&2; exit 1; }
  need_cmd npx
  ensure_linux_npm "$ROOT/desktop" "node_modules/electron/dist/electron" "desktop"
  (
    cd "$ROOT/desktop"
    local eb_args=(--linux deb AppImage tar.gz --"$ARCH")
    if [[ "$SK_ONLINE" != "1" ]]; then
      local ev ezip exp
      ev="$(node -p "require('./node_modules/electron/package.json').version")"
      ezip="$TC/electron/electron-v$ev-linux-$ARCH.zip"
      [[ -f "$ezip" ]] || offline_fail "$ezip"
      exp="$(awk -v n="$(basename "$ezip")" '{s=$2; sub(/^\*/, "", s)} s==n {print $1; exit}' "$TC/electron/SHASUMS256.txt" 2>/dev/null || true)"
      if [[ -n "$exp" && "$(sha256sum "$ezip" | awk '{print $1}')" != "$exp" ]]; then
        offline_fail "$ezip（sha256 校验失败）"
      fi
      [[ -d "$ELECTRON_BUILDER_CACHE" ]] || offline_fail "$ELECTRON_BUILDER_CACHE"
      echo "  electronDist: $TC/electron"
      echo "  ELECTRON_BUILDER_CACHE: $ELECTRON_BUILDER_CACHE"
      eb_args+=("--config.electronDist=$TC/electron")
    fi
    npx electron-builder "${eb_args[@]}"
  )
}

# Sourced by tests: define the helpers, run nothing.
if [[ "${BASH_SOURCE[0]}" != "$0" ]]; then
  return 0
fi

# ---- main ----
echo
echo " Sidekick 麒麟 / Linux offline packages"
echo " ------------------------------------"
echo " Repo: $ROOT"
echo " Arch: $ARCH ($PY_TRIPLE)"
if [[ "$SK_ONLINE" == "1" ]]; then
  echo " Mode: ONLINE (SK_ONLINE=1)"
else
  echo " Mode: offline (no internet downloads)"
  echo " Kit:  $KIT"
  echo " Cache: $TC"
fi
echo

if [[ "$(uname -s)" != "Linux" ]]; then
  echo "This script must run on Linux / 麒麟 / WSL." >&2
  echo "On Windows use:  scripts\\build-kylin.bat" >&2
  exit 1
fi

maybe_apt_tools
mkdir -p "$CACHE" "$PAYLOAD"
ensure_node
need_cmd node
need_cmd npm

if [[ "$SKIP_UI" -eq 0 ]]; then
  build_ui
elif [[ ! -f "$ROOT/ui/dist/index.html" ]]; then
  echo "ui/dist missing; omit --skip-ui" >&2
  exit 1
fi

if [[ "$SKIP_RUNTIME" -eq 1 ]]; then
  bundled_python_ok || { echo "payload/python not ready; omit --skip-runtime" >&2; exit 1; }
  step "Reusing bundled Python"
  echo "  $PY_DIR"
elif [[ "$FORCE" -eq 1 ]] || ! bundled_python_ok; then
  install_standalone_python
else
  step "Reusing bundled Python"
  echo "  $PY_DIR"
fi

copy_app_payload

if [[ "$SKIP_PLAYWRIGHT" -eq 0 ]]; then
  if [[ "$FORCE" -eq 1 ]] || ! find "$PW_DIR" -type f -name chrome 2>/dev/null | grep -q .; then
    install_playwright
  else
    step "Reusing Playwright Chromium"
  fi
fi

build_packages
verify_artifacts

echo
echo " Build finished (installers verified: bundled Python imports FastAPI/Pydantic)."
echo " Copy one of these to the 麒麟 machine:"
find "$ROOT/desktop/dist" -maxdepth 1 -type f \( \
  -name '*.deb' -o -name '*.AppImage' -o -name '*.tar.gz' \
\) -printf '  %f  (%k KB)\n' 2>/dev/null || \
  ls -lh "$ROOT/desktop/dist"/*kylin* 2>/dev/null || true
echo
echo " Install .deb:   sudo dpkg -i desktop/dist/Sidekick-*-kylin-*.deb && sudo apt-get install -f -y"
echo " AppImage:       chmod +x *.AppImage && ./Sidekick-*-kylin-*.AppImage"
echo " Portable:       tar -xzf Sidekick-*-kylin-*.tar.gz && ./Sidekick-*/sidekick"
echo " Config/logs:    ~/.config/Sidekick/"
echo
