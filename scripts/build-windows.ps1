#Requires -Version 5.1
<#
.SYNOPSIS
  Build a fully offline Windows installer (NSIS .exe) and portable zip.

.DESCRIPTION
  Run on an online build PC. The output Setup.exe can be copied to an air-gapped
  machine and installed without Python, Node, or internet.

  Bundles: Electron shell + embeddable CPython + pip packages + Playwright Chromium
  + built UI + application source.

.PARAMETER SkipRuntime
  Reuse packaging/windows/payload/python if it already imports fastapi.

.PARAMETER SkipUi
  Reuse existing ui/dist instead of running npm run build.

.PARAMETER SkipPlaywright
  Do not download Chromium (agent browser_* tools will not work offline).

.PARAMETER Force
  Rebuild the bundled Python runtime even if it already exists.

.NOTES
  OFFLINE BY DEFAULT: nothing is downloaded from the internet. All inputs come from
  the kit made by download_all.bat (sidekick-setup2\build-cache\win-x64, pkgs\win-x64,
  pkgs\bootstrap, build-cache\npm-cache). Kit lookup: $env:SK_OFFLINE_KIT,
  <repo>\sidekick-setup2, <repo>\..\sidekick-setup2, <repo>\..\sidekick-setup2-offline-build
  (or set SK_BUILD_CACHE / SK_WHEELHOUSE). SK_NEXUS_FALLBACK=0 disables the internal
  Nexus pip fallback. ONLINE BY DEFAULT: just run build-windows.bat. Set
  SK_ONLINE=0 to use an offline kit (build-cache + wheelhouse).
  Keep this file ASCII-only (Windows PowerShell 5.1 reads BOM-less files as ANSI/GBK).
#>
param(
  [switch]$SkipRuntime,
  [switch]$SkipUi,
  [switch]$SkipPlaywright,
  [switch]$Force
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
# Native tools (python/pip/npm) write warnings to stderr. Windows PowerShell 5.1
# treats that as a terminating error when ErrorActionPreference=Stop.
$ErrorActionPreference = "Continue"
$PackDir = Join-Path $RepoRoot "packaging\windows"
$CacheDir = Join-Path $PackDir "cache"
$Payload = Join-Path $PackDir "payload"
$PythonDir = Join-Path $Payload "python"
$PwDir = Join-Path $Payload "ms-playwright"

$PythonVersion = "3.12.10"
$EmbedZipName = "python-$PythonVersion-embed-amd64.zip"

$PythonUrls = @(
  "https://mirrors.huaweicloud.com/python/$PythonVersion/$EmbedZipName",
  "https://www.python.org/ftp/python/$PythonVersion/$EmbedZipName"
)
$GetPipUrls = @(
  "https://bootstrap.pypa.io/get-pip.py",
  "https://mirrors.aliyun.com/pypi/get-pip.py"
)

# Product name (3 CJK chars) built from codepoints so this file stays ASCII-safe for PS 5.1.
$ProductName = -join @([char]0x9A6D, [char]0x5929, [char]0x72FC)

# ---- online by default; SK_ONLINE=0 uses an offline kit ----
$Online = ($env:SK_ONLINE -ne "0")
$Kit = $null
$BuildCache = $null
$Tc = $null
$Wheels = $null
$BootstrapDir = $null
$NpmCache = $null
$NpmRegistry = "https://registry.npmmirror.com/"
$NexusIndex = "http://172.18.107.30:18081/repository/pypi-group/simple/"
if ($env:SK_NEXUS_INDEX) { $NexusIndex = $env:SK_NEXUS_INDEX }

function Fail-Offline([string]$what) {
  Write-Host ""
  Write-Host "[offline build] missing: $what" -ForegroundColor Red
  Write-Host "  Offline mode never downloads anything. Re-run download_all.bat on an internet PC," -ForegroundColor Yellow
  Write-Host "  copy the whole sidekick-setup2 folder next to the repo (or set SK_OFFLINE_KIT=<folder>)" -ForegroundColor Yellow
  Write-Host "  and run this build again. (Omit SK_ONLINE for the online build.)" -ForegroundColor Yellow
  throw "offline build: missing $what"
}

function Initialize-OfflineKit {
  $parent = Split-Path -Parent $RepoRoot
  $cands = @()
  if ($env:SK_OFFLINE_KIT) { $cands += $env:SK_OFFLINE_KIT }
  $cands += @(
    (Join-Path $RepoRoot "sidekick-setup2"),
    (Join-Path $RepoRoot "offline-kit"),
    (Join-Path $parent "sidekick-setup2"),
    (Join-Path $parent "sidekick-setup2-offline-build"),
    (Join-Path $parent "offline-kit")
  )
  foreach ($c in $cands) {
    if ($c -and (Test-Path -LiteralPath (Join-Path $c "build-cache"))) {
      $script:Kit = (Resolve-Path -LiteralPath $c).Path
      break
    }
  }
  if ($env:SK_BUILD_CACHE) { $script:BuildCache = $env:SK_BUILD_CACHE }
  elseif ($script:Kit) { $script:BuildCache = Join-Path $script:Kit "build-cache" }
  if (-not $script:BuildCache -or -not (Test-Path -LiteralPath $script:BuildCache)) {
    Fail-Offline "build-cache folder (looked at SK_BUILD_CACHE, SK_OFFLINE_KIT, <repo>\sidekick-setup2, <repo>\..\sidekick-setup2)"
  }
  $script:BuildCache = (Resolve-Path -LiteralPath $script:BuildCache).Path
  if (-not $script:Kit) { $script:Kit = Split-Path -Parent $script:BuildCache }
  $script:Tc = Join-Path $script:BuildCache "win-x64"
  if (-not (Test-Path -LiteralPath $script:Tc)) { Fail-Offline "$($script:Tc) (build-cache has no win-x64)" }
  if ($env:SK_WHEELHOUSE) { $script:Wheels = $env:SK_WHEELHOUSE } else { $script:Wheels = Join-Path $script:Kit "pkgs\win-x64" }
  $script:BootstrapDir = Join-Path $script:Kit "pkgs\bootstrap"
  $script:NpmCache = Join-Path $script:BuildCache "npm-cache"
  $manifest = Join-Path $script:BuildCache "manifest.txt"
  if (Test-Path -LiteralPath $manifest) {
    foreach ($line in (Get-Content -LiteralPath $manifest -Encoding UTF8)) {
      if ($line -match '^NPM_REGISTRY=(.+)$') { $script:NpmRegistry = $Matches[1].Trim() }
    }
  }
  # Anything that still tries to download hits a non-resolvable host and fails fast.
  $env:ELECTRON_MIRROR = "https://offline.invalid/electron/"
  $env:ELECTRON_BUILDER_BINARIES_MIRROR = "https://offline.invalid/electron-builder-binaries/"
  $env:PLAYWRIGHT_DOWNLOAD_HOST = "https://offline.invalid/playwright"
  foreach ($v in @("PLAYWRIGHT_CDN_MIRRORS", "ELECTRON_BUILDER_BINARIES_DOWNLOAD_OVERRIDE_URL", "ELECTRON_CUSTOM_DIR")) {
    Remove-Item -Path "Env:$v" -ErrorAction SilentlyContinue
  }
  $env:ELECTRON_SKIP_BINARY_DOWNLOAD = "1"
  $env:ELECTRON_BUILDER_CACHE = Join-Path $script:Tc "electron-builder-cache"
  $env:npm_config_registry = $script:NpmRegistry
  $env:npm_config_cache = $script:NpmCache
  $env:npm_config_offline = "true"
  $env:npm_config_audit = "false"
  $env:npm_config_fund = "false"
  $env:npm_config_update_notifier = "false"
  $env:PIP_DISABLE_PIP_VERSION_CHECK = "1"
  $env:UV_OFFLINE = "1"
}

function Use-KitNode {
  $zip = Get-ChildItem -LiteralPath (Join-Path $Tc "node") -Filter "node-v*-win-x64.zip" -ErrorAction SilentlyContinue |
    Sort-Object Name | Select-Object -Last 1
  if (-not $zip) { Fail-Offline "Node.js (not installed, and no node-v*-win-x64.zip in $Tc\node)" }
  $dirName = [IO.Path]::GetFileNameWithoutExtension($zip.Name)
  $nodeDir = Join-Path $CacheDir $dirName
  if (-not (Test-Path -LiteralPath (Join-Path $nodeDir "node.exe"))) {
    Write-Host "  extracting $($zip.FullName)"
    Expand-Archive -LiteralPath $zip.FullName -DestinationPath $CacheDir -Force
  }
  $env:PATH = "$nodeDir;$env:PATH"
  Write-Host "  using Node.js from kit: $nodeDir"
}

function Invoke-NpmCiOffline([string]$label) {
  if (-not (Test-Path -LiteralPath $NpmCache)) { Fail-Offline "npm cache $NpmCache" }
  Write-Host "  npm ci --offline ($label, cache: $NpmCache)"
  npm ci --offline --cache $NpmCache --registry $NpmRegistry --no-audit --no-fund
  if ($LASTEXITCODE -ne 0) {
    Fail-Offline "complete npm cache for $label (was package-lock.json changed after download_all?)"
  }
}

function Get-BootstrapPipWheel {
  $w = Get-ChildItem -LiteralPath $BootstrapDir -Filter "pip-*.whl" -ErrorAction SilentlyContinue |
    Sort-Object Name | Select-Object -Last 1
  if ($w) { return $w.FullName }
  return $null
}

function Invoke-PipInstallOffline {
  param(
    [string]$EmbedPy,
    [string]$Requirements
  )
  if (-not (Test-Path -LiteralPath $Wheels)) { Fail-Offline "wheel folder $Wheels" }
  $localArgs = @("--no-index", "--find-links", $Wheels)

  Write-Host "  bundled python -m pip install --no-index --find-links (kit) -r requirements.txt"
  & $EmbedPy -m pip install --no-warn-script-location -r $Requirements @localArgs
  if ($LASTEXITCODE -eq 0) { return $true }
  Write-Host "  bundled pip failed, trying uv..." -ForegroundColor Yellow

  if (Get-Command uv -ErrorAction SilentlyContinue) {
    Write-Host "  uv pip install --offline --no-index --find-links (kit) -r requirements.txt"
    & uv pip install --offline --python $EmbedPy -r $Requirements @localArgs
    if ($LASTEXITCODE -eq 0) { return $true }
    Write-Host "  uv failed, trying host pip (offline)..." -ForegroundColor Yellow
  }

  $hostPy = Get-HostPipPython
  if ($hostPy) {
    Write-Host "  host pip --python (bundled) --no-index via $hostPy"
    & $hostPy -m pip --python $EmbedPy install --no-warn-script-location -r $Requirements @localArgs
    if ($LASTEXITCODE -eq 0) { return $true }
    Write-Host "  host pip failed, trying the pip wheel from the kit..." -ForegroundColor Yellow
  }

  $pipWhl = Get-BootstrapPipWheel
  if (-not $pipWhl) { Fail-Offline "pip wheel ($BootstrapDir\pip-*.whl)" }
  $pipMain = Join-Path $pipWhl "pip"
  Write-Host "  bundled python + $pipWhl (no get-pip.py download)"
  & $EmbedPy $pipMain install --no-warn-script-location -r $Requirements @localArgs
  if ($LASTEXITCODE -eq 0) { return $true }

  if ($env:SK_NEXUS_FALLBACK -ne "0") {
    $nh = ([Uri]$NexusIndex).Host
    Write-Host "  local wheels incomplete; trying internal Nexus $NexusIndex (SK_NEXUS_FALLBACK=0 to disable)..." -ForegroundColor Yellow
    & $EmbedPy $pipMain install --no-warn-script-location -r $Requirements -i $NexusIndex --trusted-host $nh
    if ($LASTEXITCODE -eq 0) { return $true }
  }
  Fail-Offline "wheels for requirements.txt ($Wheels is incomplete)"
}

function Write-Step([string]$msg) {
  Write-Host ""
  Write-Host "=== $msg ===" -ForegroundColor Cyan
}

function Ensure-Dir([string]$path) {
  if (-not (Test-Path -LiteralPath $path)) {
    New-Item -ItemType Directory -Path $path | Out-Null
  }
}

function Get-PipIndex {
  if ($env:PIP_INDEX_URL) { return $env:PIP_INDEX_URL }
  return "http://172.18.107.30:18081/repository/pypi-group/simple/"
}

function Get-HostPipPython {
  $candidates = @()
  if ($env:SIDEKICK_PYTHON) { $candidates += $env:SIDEKICK_PYTHON }
  $candidates += (Join-Path $RepoRoot ".venv\Scripts\python.exe")
  $cmd = Get-Command py -ErrorAction SilentlyContinue
  if ($cmd) { $candidates += $cmd.Source }
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd) { $candidates += $cmd.Source }
  foreach ($p in $candidates) {
    if (-not $p) { continue }
    if ($p -eq "py" -or $p -eq "python") { }
    elseif (-not (Test-Path -LiteralPath $p)) { continue }
    $code = Invoke-QuietExitCode { & $p -m pip --version }
    if ($code -eq 0) { return $p }
  }
  return $null
}

function Invoke-PipInstall {
  param(
    [string]$EmbedPy,
    [string]$Requirements
  )
  if (-not $Online) {
    return (Invoke-PipInstallOffline -EmbedPy $EmbedPy -Requirements $Requirements)
  }
  $index = Get-PipIndex
  $extraIndex = @("-i", $index)

  Write-Host "  bundled python -m pip install -r requirements.txt"
  & $EmbedPy -m pip install --no-warn-script-location -r $Requirements @extraIndex
  if ($LASTEXITCODE -eq 0) { return $true }
  Write-Host "  mirror failed, retrying PyPI with bundled pip..." -ForegroundColor Yellow
  & $EmbedPy -m pip install --no-warn-script-location -r $Requirements
  if ($LASTEXITCODE -eq 0) { return $true }
  Write-Host "  bundled pip failed, trying uv..." -ForegroundColor Yellow

  if (Get-Command uv -ErrorAction SilentlyContinue) {
    Write-Host "  uv pip install --python (bundled) -r requirements.txt"
    & uv pip install --python $EmbedPy -r $Requirements --index-url $index
    if ($LASTEXITCODE -eq 0) { return $true }
    Write-Host "  uv failed, trying host pip..." -ForegroundColor Yellow
  }

  $hostPy = Get-HostPipPython
  if ($hostPy) {
    Write-Host "  host pip --python (bundled) via $hostPy"
    & $hostPy -m pip --python $EmbedPy install --no-warn-script-location -r $Requirements @extraIndex
    if ($LASTEXITCODE -eq 0) { return $true }
    Write-Host "  mirror failed, retrying PyPI with host pip..." -ForegroundColor Yellow
    & $hostPy -m pip --python $EmbedPy install --no-warn-script-location -r $Requirements
    if ($LASTEXITCODE -eq 0) { return $true }
  }

  Write-Host "  bootstrapping pip into embeddable Python (official get-pip)..."
  $getPip = Join-Path $CacheDir "get-pip-pypa.py"
  Download-FirstOk -Urls $GetPipUrls -OutFile $getPip
  & $EmbedPy $getPip --no-warn-script-location
  if ($LASTEXITCODE -ne 0) { return $false }
  Write-Host "  bundled python -m pip install -r requirements.txt"
  & $EmbedPy -m pip install --no-warn-script-location -r $Requirements @extraIndex
  if ($LASTEXITCODE -eq 0) { return $true }
  & $EmbedPy -m pip install --no-warn-script-location -r $Requirements
  return ($LASTEXITCODE -eq 0)
}

function Download-FirstOk {
  param(
    [string[]]$Urls,
    [string]$OutFile
  )
  Ensure-Dir (Split-Path -Parent $OutFile)
  foreach ($url in $Urls) {
    Write-Host "  GET $url"
    try {
      Invoke-WebRequest -Uri $url -OutFile $OutFile -UseBasicParsing
      if ((Get-Item $OutFile).Length -gt 1024) { return }
    } catch {
      Write-Host "  failed: $($_.Exception.Message)" -ForegroundColor Yellow
    }
  }
  throw "Download failed. Tried: $($Urls -join ', ')"
}

function Invoke-RobocopySafe {
  param(
    [string]$From,
    [string]$To,
    [string[]]$ExtraArgs = @()
  )
  Ensure-Dir $To
  $args = @($From, $To, "/E", "/NFL", "/NDL", "/NJH", "/NJS", "/nc", "/ns", "/np", "/XD", "__pycache__", ".git", "node_modules") + $ExtraArgs
  & robocopy @args | Out-Null
  if ($LASTEXITCODE -ge 8) {
    throw "robocopy failed ($LASTEXITCODE): $From -> $To"
  }
}

function Invoke-QuietExitCode {
  param([scriptblock]$Block)
  $prev = $ErrorActionPreference
  $ErrorActionPreference = "Continue"
  try {
    & $Block 2>$null | Out-Null
    if ($null -eq $LASTEXITCODE) { return 0 }
    return $LASTEXITCODE
  } catch {
    return 1
  } finally {
    $ErrorActionPreference = $prev
  }
}

function Test-BundledPythonOk {
  $py = Join-Path $PythonDir "python.exe"
  if (-not (Test-Path -LiteralPath $py)) { return $false }
  # pydantic_core is the actual compiled DLL that tends to break (stale
  # cached wheel, antivirus stripping a file, ABI mismatch) - import it
  # explicitly instead of only the pure-Python fastapi/uvicorn wrappers,
  # which can appear to "pass" a shallow check while the real import chain
  # is broken (this is exactly what caused installed .exe to crash with
  # "DLL load failed while importing _pydantic_core").
  $savedHome = $env:PYTHONHOME
  $savedPath = $env:PYTHONPATH
  Remove-Item Env:PYTHONHOME -ErrorAction SilentlyContinue
  Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
  try {
    $code = Invoke-QuietExitCode { & $py -c "import encodings, fastapi, uvicorn, playwright, pydantic_core, pylsp" }
    if ($code -ne 0) { return $false }
    # The bundled Python must also be able to install packages into itself.
    $pipCode = Invoke-QuietExitCode { & $py -m pip --version }
    return ($pipCode -eq 0)
  } finally {
    if ($null -ne $savedHome) { $env:PYTHONHOME = $savedHome }
    if ($null -ne $savedPath) { $env:PYTHONPATH = $savedPath }
  }
}

function Get-EmbedStdlibZip {
  Get-ChildItem -LiteralPath $PythonDir -File -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^python\d+\.zip$' } |
    Select-Object -First 1
}

function Write-EmbedPth {
  $zip = Get-EmbedStdlibZip
  if (-not $zip) { throw "pythonXX.zip not found in $PythonDir" }
  $pthPath = Join-Path $PythonDir ([IO.Path]::ChangeExtension($zip.Name, "._pth"))
  # Isolated-mode search path. "Lib" is the unpacked stdlib so encodings is
  # found even if pythonXX.zip is stripped by antivirus after install.
  $content = (@(
    "Lib"
    $zip.Name
    "Lib\site-packages"
    "import site"
  ) -join "`r`n") + "`r`n"
  $utf8 = New-Object System.Text.UTF8Encoding $false
  [System.IO.File]::WriteAllText($pthPath, $content, $utf8)
  Write-Host ("  wrote {0}" -f (Split-Path -Leaf $pthPath))
}

function Expand-EmbedStdlib {
  $zip = Get-EmbedStdlibZip
  if (-not $zip) { throw "pythonXX.zip not found in $PythonDir" }
  $lib = Join-Path $PythonDir "Lib"
  Ensure-Dir $lib
  $marker = Join-Path $lib "encodings"
  if (Test-Path -LiteralPath $marker) {
    Write-Host "  stdlib already unpacked: $marker"
    return
  }
  Write-Host ("  extracting {0} into Lib (stdlib on disk, not zip-only)" -f $zip.Name)
  $tmp = Join-Path $CacheDir "python-stdlib-extract"
  if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
  New-Item -ItemType Directory -Path $tmp | Out-Null
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  [System.IO.Compression.ZipFile]::ExtractToDirectory($zip.FullName, $tmp)
  Invoke-RobocopySafe -From $tmp -To $lib
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
  if (-not (Test-Path -LiteralPath $marker)) {
    throw ("failed to extract encodings from {0}" -f $zip.Name)
  }
}

function Write-EmbedUserSite {
  $sitePackages = Join-Path $PythonDir "Lib\site-packages"
  Ensure-Dir $sitePackages
  $body = @'
"""Expose pip's per-user install directory to the bundled Windows Python.

The embeddable distribution does not add the user site-packages directory to
sys.path. When the app is installed under a read-only location (for example
Program Files), pip automatically falls back to installing packages there, so
this interpreter must be able to import them.
"""
import os
import site
import sys

_user_site = ""
try:
    _user_site = site.getusersitepackages() or ""
except Exception:
    _user_site = ""
if not _user_site and os.name == "nt":
    _appdata = os.environ.get("APPDATA")
    if _appdata:
        _user_site = os.path.join(
            _appdata,
            "Python",
            "Python%d%d" % sys.version_info[:2],
            "site-packages",
        )
if _user_site and _user_site not in sys.path:
    sys.path.append(_user_site)
'@ + "`n"
  $utf8 = New-Object System.Text.UTF8Encoding $false
  [System.IO.File]::WriteAllText((Join-Path $sitePackages "sitecustomize.py"), $body, $utf8)
}

function Initialize-EmbeddablePythonLayout {
  Write-EmbedPth
  Expand-EmbedStdlib
  Ensure-Dir (Join-Path $PythonDir "Lib\site-packages")
  Write-EmbedUserSite
}

function Write-EmbedPipWrappers {
  # pip.exe generated by distlib embeds the build-PC absolute python path, so it
  # breaks after the app is moved to another machine. Put path-relative .cmd
  # wrappers next to python.exe (that directory is prepended to PATH at runtime)
  # so `pip` always resolves to THIS python.
  $utf8 = New-Object System.Text.UTF8Encoding $false
  foreach ($name in @("pip.cmd", "pip3.cmd")) {
    $body = "@echo off`r`n`"%~dp0python.exe`" -m pip %*`r`n"
    [System.IO.File]::WriteAllText((Join-Path $PythonDir $name), $body, $utf8)
  }
}

function Test-EmbedPip {
  $py = Join-Path $PythonDir "python.exe"
  if (-not (Test-Path -LiteralPath $py)) { return $false }
  return ((Invoke-QuietExitCode { & $py -m pip --version }) -eq 0)
}

function Ensure-EmbedPip {
  if (Test-EmbedPip) {
    Write-EmbedPipWrappers
    return
  }
  $py = Join-Path $PythonDir "python.exe"
  Write-Host "  bootstrapping pip into bundled Python..."
  $getPip = Join-Path $CacheDir "get-pip-pypa.py"
  if (-not (Test-Path -LiteralPath $getPip) -or (Get-Item $getPip).Length -lt 1024) {
    if ($Online) {
      Download-FirstOk -Urls $GetPipUrls -OutFile $getPip
    } elseif (Test-Path -LiteralPath (Join-Path $Tc "get-pip-pypa.py")) {
      Copy-Item -LiteralPath (Join-Path $Tc "get-pip-pypa.py") -Destination $getPip -Force
    }
  }
  if (Test-Path -LiteralPath $getPip) {
    & $py $getPip --no-warn-script-location --disable-pip-version-check
  }
  if (-not (Test-EmbedPip)) {
    $pipWhl = Get-BootstrapPipWheel
    if ($pipWhl) {
      Write-Host "  extracting pip wheel into bundled site-packages: $pipWhl"
      $tmp = Join-Path $CacheDir "pip-bootstrap"
      if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
      Ensure-Dir $tmp
      Add-Type -AssemblyName System.IO.Compression.FileSystem
      [System.IO.Compression.ZipFile]::ExtractToDirectory($pipWhl, $tmp)
      Invoke-RobocopySafe -From $tmp -To (Join-Path $PythonDir "Lib\site-packages")
      Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
  if (-not (Test-EmbedPip)) {
    throw ("failed to install pip into bundled Python ($PythonDir). " +
      "Need packaging\\windows\\cache\\get-pip-pypa.py or a pip wheel in the offline kit.")
  }
  Write-EmbedPipWrappers
}

function Install-EmbeddablePython {
  Write-Step "Preparing embeddable Python $PythonVersion"
  $zip = Join-Path $CacheDir $EmbedZipName
  if (-not (Test-Path -LiteralPath $zip) -or (Get-Item $zip).Length -lt 1024) {
    if ($Online) {
      Download-FirstOk -Urls $PythonUrls -OutFile $zip
    } else {
      $kitZip = Join-Path $Tc $EmbedZipName
      if (-not (Test-Path -LiteralPath $kitZip)) { Fail-Offline $kitZip }
      Write-Host "  from kit: $kitZip"
      Copy-Item -LiteralPath $kitZip -Destination $zip -Force
    }
  } else {
    Write-Host "  cache hit: $zip"
  }

  if (Test-Path -LiteralPath $PythonDir) {
    Remove-Item -LiteralPath $PythonDir -Recurse -Force
  }
  Ensure-Dir $PythonDir
  Expand-Archive -LiteralPath $zip -DestinationPath $PythonDir -Force
  Initialize-EmbeddablePythonLayout
  Ensure-EmbedPip

  $py = Join-Path $PythonDir "python.exe"
  $req = Join-Path $RepoRoot "requirements.txt"
  $ok = Invoke-PipInstall -EmbedPy $py -Requirements $req
  if (-not $ok) { throw "failed to install Python packages into bundled runtime" }

  # Explicitly test pydantic_core (the compiled DLL most likely to be broken
  # by a stale pip cache, an ABI/arch mismatch, or antivirus stripping a
  # file during extraction) and print where it actually loaded from, so a
  # future "DLL load failed" only shows up here — at build time — instead of
  # after install on the target machine.
  & $py -c "import fastapi, uvicorn, playwright, pydantic_core; print('python runtime ok'); print('pydantic_core:', pydantic_core.__file__)"
  if ($LASTEXITCODE -ne 0) {
    Write-Host "  pydantic_core import failed — forcing a clean reinstall (no cache) and retrying..." -ForegroundColor Yellow
    if ($Online) {
      & $py -m pip uninstall -y pydantic pydantic-core 2>$null | Out-Null
      & $py -m pip install --no-cache-dir --force-reinstall -r $req --index-url (Get-PipIndex)
    } else {
      $pipWhl = Get-BootstrapPipWheel
      if (-not $pipWhl) { Fail-Offline "pip wheel ($BootstrapDir\pip-*.whl)" }
      $pipMain = Join-Path $pipWhl "pip"
      & $py $pipMain uninstall -y pydantic pydantic-core 2>$null | Out-Null
      & $py $pipMain install --no-warn-script-location --no-cache-dir --force-reinstall -r $req --no-index --find-links $Wheels
    }
    & $py -c "import fastapi, uvicorn, playwright, pydantic_core; print('python runtime ok (after clean reinstall)')"
    if ($LASTEXITCODE -ne 0) {
      throw ("bundled Python import check failed even after a clean reinstall. " +
        "This is almost always antivirus quarantining/stripping a DLL under " +
        "'$PythonDir\Lib\site-packages\pydantic_core' during extraction, or a 32/64-bit " +
        "mismatch. Add an antivirus exclusion for '$PythonDir' and re-run with -Force.")
    }
  }

  # Python LSP is part of the app, not an optional host dependency.
  & $py -c "import pylsp; print('pylsp ok')"
  if ($LASTEXITCODE -ne 0) {
    throw "pylsp missing from bundled runtime; add python-lsp-server to requirements.txt"
  }
}

function Install-BundledLanguageServers {
  Write-Step "Bundling language servers"
  $LspTs = Join-Path $Payload "lsp\ts"
  $cli = Join-Path $LspTs "node_modules\typescript-language-server\lib\cli.mjs"
  $tsserver = Join-Path $LspTs "node_modules\typescript\lib\tsserver.js"
  if ((Test-Path -LiteralPath $cli) -and (Test-Path -LiteralPath $tsserver)) {
    Write-Host "  reuse TS: $LspTs"
  } elseif ($Online) {
    Ensure-Dir $LspTs
    Push-Location $LspTs
    try {
      npm install --no-audit --no-fund --prefer-online --registry $NpmRegistry typescript@5.9.3 typescript-language-server
      if ($LASTEXITCODE -ne 0) { throw "npm install for bundled TypeScript LSP failed" }
    } finally {
      Pop-Location
    }
  } else {
    Write-Host "  WARNING: lsp/ts missing in offline build; add typescript@5.9.3 + typescript-language-server to the kit." -ForegroundColor Yellow
  }
  if (-not (Test-Path -LiteralPath $cli) -or -not (Test-Path -LiteralPath $tsserver)) {
    if ($Online) { throw "bundled TypeScript LSP is incomplete: $LspTs" }
  }

  $LspPy = Join-Path $Payload "lsp\py"
  $pyright = Join-Path $LspPy "node_modules\pyright\langserver.index.js"
  if (Test-Path -LiteralPath $pyright) {
    Write-Host "  reuse pyright: $LspPy"
  } elseif ($Online) {
    Ensure-Dir $LspPy
    Push-Location $LspPy
    try {
      npm install --no-audit --no-fund --prefer-online --registry $NpmRegistry pyright
      if ($LASTEXITCODE -ne 0) { throw "npm install for bundled pyright failed" }
    } finally {
      Pop-Location
    }
  } else {
    Write-Host "  WARNING: lsp/py missing in offline build; Python will use bundled pylsp." -ForegroundColor Yellow
  }
  if ($Online -and -not (Test-Path -LiteralPath $pyright)) {
    throw "bundled pyright is incomplete: $LspPy"
  }

  $node = Join-Path $PythonDir "Lib\site-packages\playwright\driver\node.exe"
  if (-not (Test-Path -LiteralPath $node)) {
    Write-Host "  WARNING: Playwright node.exe missing; bundled LSPs will need a host Node." -ForegroundColor Yellow
  } else {
    & $node --version
  }
}

function Copy-AppPayload {
  Write-Step "Copying application payload"
  $srcDest = Join-Path $Payload "src"
  if (Test-Path -LiteralPath $srcDest) {
    Remove-Item -LiteralPath $srcDest -Recurse -Force
  }
  Invoke-RobocopySafe -From (Join-Path $RepoRoot "src\metateam") -To (Join-Path $srcDest "metateam")

  Ensure-Dir (Join-Path $srcDest "data")
  Ensure-Dir (Join-Path $srcDest "memory")
  Ensure-Dir (Join-Path $srcDest "sessions")
  Ensure-Dir (Join-Path $srcDest "skills")
  Ensure-Dir (Join-Path $srcDest "workspace")

  $example = Join-Path $RepoRoot "src\data\model.json.example"
  if (Test-Path -LiteralPath $example) {
    Copy-Item -LiteralPath $example -Destination (Join-Path $srcDest "data\model.json.example") -Force
  }
  $mem = Join-Path $RepoRoot "src\memory\MEMORY.md"
  if (Test-Path -LiteralPath $mem) {
    Copy-Item -LiteralPath $mem -Destination (Join-Path $srcDest "memory\MEMORY.md") -Force
  }
  $skillsSrc = Join-Path $RepoRoot "src\skills"
  if (Test-Path -LiteralPath $skillsSrc) {
    Invoke-RobocopySafe -From $skillsSrc -To (Join-Path $srcDest "skills")
  }

  Copy-Item -LiteralPath (Join-Path $RepoRoot "main.py") -Destination (Join-Path $Payload "main.py") -Force
  Copy-Item -LiteralPath (Join-Path $RepoRoot "requirements.txt") -Destination (Join-Path $Payload "requirements.txt") -Force

  $uiDist = Join-Path $RepoRoot "ui\dist"
  if (-not (Test-Path -LiteralPath $uiDist)) {
    throw "ui/dist missing. UI build did not run (or failed)."
  }
  $uiDest = Join-Path $Payload "ui\dist"
  if (Test-Path -LiteralPath $uiDest) {
    Remove-Item -LiteralPath $uiDest -Recurse -Force
  }
  Invoke-RobocopySafe -From $uiDist -To $uiDest
}

function Install-PlaywrightChromium {
  Write-Step "Bundling Playwright Chromium"
  $py = Join-Path $PythonDir "python.exe"
  Ensure-Dir $PwDir
  $env:PLAYWRIGHT_BROWSERS_PATH = $PwDir
  if (-not $Online) {
    $src = Join-Path $Tc "ms-playwright"
    if (-not (Test-Path -LiteralPath $src)) { Fail-Offline "$src (Playwright Chromium)" }
    Write-Host "  copy $src -> $PwDir"
    Remove-TreeRetry $PwDir
    Invoke-RobocopySafe -From $src -To $PwDir
    Remove-TreeRetry (Join-Path $PwDir ".links")
    # Must be a no-op (download host is a dead address): proves the cached browsers match this playwright.
    $env:PLAYWRIGHT_SKIP_BROWSER_GC = "1"
    & $py -m playwright install chromium
    $pwCode = $LASTEXITCODE
    Remove-Item Env:PLAYWRIGHT_SKIP_BROWSER_GC -ErrorAction SilentlyContinue
    if ($pwCode -ne 0) { Fail-Offline "Chromium matching the bundled playwright version (in $src)" }
  } else {
  if (-not $env:PLAYWRIGHT_DOWNLOAD_HOST) {
    $env:PLAYWRIGHT_DOWNLOAD_HOST = "https://npmmirror.com/mirrors/playwright"
  }
  & $py -m playwright install chromium
  if ($LASTEXITCODE -ne 0) {
    Write-Host "  npmmirror failed, retrying default Playwright CDN..." -ForegroundColor Yellow
    Remove-Item Env:PLAYWRIGHT_DOWNLOAD_HOST -ErrorAction SilentlyContinue
    & $py -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { throw "playwright install chromium failed" }
  }
  }
  $chrome = Get-ChildItem -LiteralPath $PwDir -Recurse -Filter "chrome.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
  if (-not $chrome) { throw "chrome.exe not found under $PwDir" }
  Write-Host "  $($chrome.FullName)"
}

function Build-Ui {
  Write-Step "Building UI"
  $ui = Join-Path $RepoRoot "ui"
  Push-Location $ui
  try {
    $needUiDeps = (-not (Test-Path -LiteralPath (Join-Path $ui "node_modules"))) -or
      (-not (Test-Path -LiteralPath (Join-Path $ui "node_modules\@codemirror\state")))
    if ($needUiDeps) {
      if ($Online) {
        Write-Host "  npm install (ui)"
        npm install
        if ($LASTEXITCODE -ne 0) { throw "npm install failed in ui/" }
      } else {
        Invoke-NpmCiOffline "ui"
      }
    }
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "npm run build failed in ui/" }
  } finally {
    Pop-Location
  }
}

function Stop-SidekickBuildLockers {
  # Include legacy exe names so an old install cannot keep dist files locked.
  $names = @("electron", "sidekick", "yutianlang", "app-builder")
  foreach ($name in $names) {
    Get-Process -Name $name -ErrorAction SilentlyContinue | ForEach-Object {
      Write-Host ("  stopping PID {0} ({1}) to unlock dist files" -f $_.Id, $_.ProcessName)
      Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
    }
  }
}

function Remove-TreeRetry([string]$path) {
  if (-not (Test-Path -LiteralPath $path)) { return }
  for ($i = 0; $i -lt 6; $i++) {
    try {
      Get-ChildItem -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue | ForEach-Object {
        $_.Attributes = "Normal"
      }
      Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
      return
    } catch {
      Start-Sleep -Seconds 1
    }
  }
  Write-Host "  warning: could not fully delete $path (file lock)" -ForegroundColor Yellow
}

function Test-PathHasNonAscii([string]$path) {
  foreach ($ch in $path.ToCharArray()) {
    if ([int][char]$ch -gt 127) { return $true }
  }
  return $false
}

function Build-Installer {
  Write-Step "electron-builder (NSIS + zip)"
  $desktop = Join-Path $RepoRoot "desktop"
  $dist = Join-Path $desktop "dist"
  if (-not (Test-Path -LiteralPath (Join-Path $Payload "python\python.exe"))) {
    throw "payload/python missing - runtime was not prepared"
  }
  if (-not (Test-Path -LiteralPath (Join-Path $Payload "ui\dist\index.html"))) {
    throw "payload/ui/dist missing - UI was not copied"
  }
  Push-Location $desktop
  try {
    if ($Online -and -not $env:ELECTRON_MIRROR) {
      $env:ELECTRON_MIRROR = "https://npmmirror.com/mirrors/electron/"
    }
    if ($Online -and -not $env:ELECTRON_BUILDER_BINARIES_MIRROR) {
      $env:ELECTRON_BUILDER_BINARIES_MIRROR = "https://npmmirror.com/mirrors/electron-builder-binaries/"
    }
    # Skip Windows code-sign discovery; rcedit/signing often EPERM-locks d3dcompiler_47.dll.
    if (-not $env:CSC_IDENTITY_AUTO_DISCOVERY) {
      $env:CSC_IDENTITY_AUTO_DISCOVERY = "false"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $desktop "node_modules\electron-builder"))) {
      if ($Online) {
        Write-Host "  npm install (desktop / electron-builder)"
        npm install
        if ($LASTEXITCODE -ne 0) { throw "npm install failed in desktop/" }
      } else {
        Invoke-NpmCiOffline "desktop"
      }
    }

    # Offline: Electron comes from the kit zip (electronDist), tools from ELECTRON_BUILDER_CACHE.
    $ebExtra = @()
    if (-not $Online) {
      $ePkg = Join-Path $desktop "node_modules\electron\package.json"
      if (-not (Test-Path -LiteralPath $ePkg)) { Fail-Offline $ePkg }
      $ev = (Get-Content -Raw -LiteralPath $ePkg | ConvertFrom-Json).version
      $eDir = Join-Path $Tc "electron"
      $eZip = Join-Path $eDir "electron-v$ev-win32-x64.zip"
      if (-not (Test-Path -LiteralPath $eZip)) { Fail-Offline $eZip }
      $sums = Join-Path $eDir "SHASUMS256.txt"
      if (Test-Path -LiteralPath $sums) {
        $leaf = Split-Path -Leaf $eZip
        $line = Get-Content -LiteralPath $sums | Where-Object { $_ -match ("\s\*?" + [regex]::Escape($leaf) + "$") } | Select-Object -First 1
        if ($line) {
          $exp = ($line -split '\s+')[0].ToLower()
          $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $eZip).Hash.ToLower()
          if ($exp -ne $got) { Fail-Offline "$eZip (sha256 mismatch)" }
        }
      }
      if (-not (Test-Path -LiteralPath $env:ELECTRON_BUILDER_CACHE)) { Fail-Offline $env:ELECTRON_BUILDER_CACHE }
      Write-Host "  electronDist: $eDir"
      Write-Host "  ELECTRON_BUILDER_CACHE: $env:ELECTRON_BUILDER_CACHE"
      $ebExtra += "--config.electronDist=$eDir"
    }

    # Unpack Electron under an ASCII path. Defender + a Chinese repo path commonly
    # yields: EPERM open '...dist\win-unpacked.tmp\d3dcompiler_47.dll'
    $packOut = $dist
    if (Test-PathHasNonAscii $dist) {
      $packOut = Join-Path $env:LOCALAPPDATA "sidekick-electron-dist"
      Write-Host "  output dir (ASCII to avoid EPERM on DLL extract): $packOut"
    }

    Stop-SidekickBuildLockers
    foreach ($leaf in @("win-unpacked", "win-unpacked.tmp", "win-ia32-unpacked", "win-ia32-unpacked.tmp")) {
      Remove-TreeRetry (Join-Path $packOut $leaf)
      if ($packOut -ne $dist) { Remove-TreeRetry (Join-Path $dist $leaf) }
    }

    $ok = $false
    $maxAttempts = 3
    for ($attempt = 1; $attempt -le $maxAttempts; $attempt++) {
      Write-Host "  electron-builder --win (attempt $attempt/$maxAttempts)"
      if ($packOut -ne $dist) {
        npx electron-builder --win "--config.directories.output=$packOut" @ebExtra
      } else {
        npx electron-builder --win @ebExtra
      }
      if ($LASTEXITCODE -eq 0) {
        $ok = $true
        break
      }
      Write-Host "  electron-builder failed ($LASTEXITCODE); retrying after unlocking dist..." -ForegroundColor Yellow
      Stop-SidekickBuildLockers
      Start-Sleep -Seconds (3 * $attempt)
      foreach ($leaf in @("win-unpacked", "win-unpacked.tmp")) {
        Remove-TreeRetry (Join-Path $packOut $leaf)
      }
    }
    if (-not $ok) {
      throw ("electron-builder failed after {0} attempts. EPERM on d3dcompiler_47.dll is usually Defender/360 locking the unpacked DLL. Close Electron if it is running, add an AV exclusion for '{1}' and '{2}', then re-run scripts\build-windows.bat" -f $maxAttempts, $packOut, $desktop)
    }

    if ($packOut -ne $dist) {
      Ensure-Dir $dist
      Get-ChildItem -LiteralPath $packOut -File -ErrorAction SilentlyContinue | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $dist $_.Name) -Force
      }
    }
  } finally {
    Pop-Location
  }
}

# ---- main ----
Write-Host ""
Write-Host " $ProductName Windows offline installer"
Write-Host " ----------------------------------"
Write-Host " Repo: $RepoRoot"
if ($Online) {
  if ($env:SK_ONLINE -eq "1") {
    Write-Host " Mode: ONLINE (SK_ONLINE=1)" -ForegroundColor Yellow
  } else {
    Write-Host " Mode: ONLINE (default; SK_ONLINE=0 for offline kit)" -ForegroundColor Yellow
  }
} else {
  Initialize-OfflineKit
  Write-Host " Mode: offline (no internet downloads)"
  Write-Host " Kit:  $Kit"
  Write-Host " Cache: $Tc"
}
Ensure-Dir $CacheDir
Ensure-Dir $Payload

if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
  if ($Online) {
    throw "Node.js is required on the build machine (not on the target PC)."
  }
  Use-KitNode
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
  throw "npm is required on the build machine."
}

if (-not $SkipUi) {
  Build-Ui
} elseif (-not (Test-Path -LiteralPath (Join-Path $RepoRoot "ui\dist\index.html"))) {
  throw "ui/dist missing; omit -SkipUi"
}

$needRuntime = $Force -or -not (Test-BundledPythonOk)
if ($SkipRuntime -and -not (Test-BundledPythonOk)) {
  throw "payload/python is not ready; omit -SkipRuntime or pass -Force"
}
if (-not $SkipRuntime -and $needRuntime) {
  Install-EmbeddablePython
} else {
  Write-Step "Reusing bundled Python"
  Write-Host "  $PythonDir"
  Initialize-EmbeddablePythonLayout
  Ensure-EmbedPip
  if (-not (Test-BundledPythonOk)) {
    throw "payload/python failed import check after layout fix; omit -SkipRuntime or pass -Force"
  }
}

Copy-AppPayload
Install-BundledLanguageServers

if (-not $SkipPlaywright) {
  $chrome = Get-ChildItem -LiteralPath $PwDir -Recurse -Filter "chrome.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($Force -or -not $chrome) {
    Install-PlaywrightChromium
  } else {
    Write-Step "Reusing Playwright Chromium"
    Write-Host "  $($chrome.FullName)"
  }
}

Build-Installer

$dist = Join-Path $RepoRoot "desktop\dist"
Write-Host ""
Write-Host " Build finished." -ForegroundColor Green
Write-Host " Copy one of these to the offline PC:"
Get-ChildItem -LiteralPath $dist -File | Where-Object {
  $_.Extension -in ".exe", ".zip"
} | ForEach-Object {
  Write-Host ("  {0,-12} {1:N1} MB  {2}" -f $_.Extension, ($_.Length / 1MB), $_.FullName)
}
Write-Host ""
Write-Host " Install: double-click the Setup .exe (no Python/Node/network required)."
Write-Host " Chat still needs a model API (cloud or LAN Ollama) unless you use a local endpoint."
