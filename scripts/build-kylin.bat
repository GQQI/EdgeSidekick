@echo off
setlocal EnableExtensions
cd /d "%~dp0.."

rem Kylin / Linux packager. OFFLINE by default: build-kylin.sh downloads nothing and uses
rem the kit made by download_all.bat (sidekick-setup2\build-cache, pkgs, python).
rem SK_ONLINE=1 restores the old online behaviour. This file must stay ASCII-only.
echo.
powershell -NoProfile -Command "Write-Host (' ' + (-join [char[]](0x9A6D,0x5929,0x72FC)) + ' Kylin / Linux packager')" 2>nul
echo  ------------------------------------
echo.

rem ---- locate the offline kit so WSL / Docker can see it ----
set "SK_KIT="
if defined SK_OFFLINE_KIT if exist "%SK_OFFLINE_KIT%\build-cache\" set "SK_KIT=%SK_OFFLINE_KIT%"
if not defined SK_KIT if exist "%CD%\sidekick-setup2\build-cache\" set "SK_KIT=%CD%\sidekick-setup2"
if not defined SK_KIT if exist "%CD%\offline-kit\build-cache\" set "SK_KIT=%CD%\offline-kit"
if not defined SK_KIT if exist "%CD%\..\sidekick-setup2\build-cache\" set "SK_KIT=%CD%\..\sidekick-setup2"
if not defined SK_KIT if exist "%CD%\..\sidekick-setup2-offline-build\build-cache\" set "SK_KIT=%CD%\..\sidekick-setup2-offline-build"
if not defined SK_KIT if exist "%CD%\..\offline-kit\build-cache\" set "SK_KIT=%CD%\..\offline-kit"
if defined SK_KIT for %%I in ("%SK_KIT%") do set "SK_KIT=%%~fI"
if /i "%SK_ONLINE%"=="1" (
  echo  Mode: ONLINE ^(SK_ONLINE=1^)
) else (
  if defined SK_KIT (
    echo  Mode: offline, kit: %SK_KIT%
  ) else (
    echo  Mode: offline, kit NOT found - build-kylin.sh will stop with instructions.
  )
)
echo.

where wsl >nul 2>nul
if not errorlevel 1 (
  echo Using WSL...
  if defined SK_KIT set "SK_OFFLINE_KIT=%SK_KIT%"
  if defined WSLENV (
    set "WSLENV=%WSLENV%:SK_OFFLINE_KIT/p:SK_BUILD_CACHE/p:SK_WHEELHOUSE/p:SK_ONLINE:SK_NEXUS_FALLBACK:SK_NEXUS_INDEX"
  ) else (
    set "WSLENV=SK_OFFLINE_KIT/p:SK_BUILD_CACHE/p:SK_WHEELHOUSE/p:SK_ONLINE:SK_NEXUS_FALLBACK:SK_NEXUS_INDEX"
  )
  wsl.exe --cd "%CD%" -e bash scripts/build-kylin.sh %*
  exit /b %ERRORLEVEL%
)

where docker >nul 2>nul
if not errorlevel 1 (
  echo WSL not found. Using Docker ^(node:20-bookworm, glibc compatible with Kylin V10+^)...
  if /i "%SK_ONLINE%"=="1" goto docker_online
  goto docker_offline
)

echo Kylin packages must be built on Linux ^(needs Linux Python and Chromium^).
echo.
echo Pick one, then run this script again:
echo   1. On Kylin / Ubuntu:        bash scripts/build-kylin.sh
echo   2. Install WSL on Windows:   wsl --install
echo   3. Install Docker Desktop
echo.
exit /b 1

:docker_online
docker run --rm ^
  -v "%CD%":/src ^
  -w /src ^
  -e SK_ONLINE=1 ^
  -e ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/ ^
  -e ELECTRON_BUILDER_BINARIES_MIRROR=https://npmmirror.com/mirrors/electron-builder-binaries/ ^
  -e PLAYWRIGHT_DOWNLOAD_HOST=https://npmmirror.com/mirrors/playwright ^
  -e PIP_INDEX_URL=http://172.18.107.30:18081/repository/pypi-group/simple/ ^
  node:20-bookworm ^
  bash scripts/build-kylin.sh %*
exit /b %ERRORLEVEL%

:docker_offline
if not defined SK_KIT (
  echo [offline] Offline kit ^(sidekick-setup2\build-cache^) not found.
  echo           Run download_all.bat on an internet PC, copy the sidekick-setup2 folder next to
  echo           the repo ^(or set SK_OFFLINE_KIT^), then retry. SK_ONLINE=1 = online build.
  exit /b 1
)
rem Docker on an x64 PC builds linux-x64; set SK_DOCKER_PLATFORM=linux/arm64 for arm64 (emulated).
set "DK_ARCH=amd64"
set "DK_TGT=linux-x64"
if /i "%SK_DOCKER_PLATFORM%"=="linux/arm64" (
  set "DK_ARCH=arm64"
  set "DK_TGT=linux-arm64"
)
set "DK_PLAT="
if defined SK_DOCKER_PLATFORM set "DK_PLAT=--platform %SK_DOCKER_PLATFORM%"
set "DK_IMG=sidekick-kylin-build:%DK_ARCH%"
set "DK_TAR=%SK_KIT%\build-cache\%DK_TGT%\docker\sidekick-kylin-build-%DK_ARCH%.tar"
docker image inspect %DK_IMG% >nul 2>nul
if errorlevel 1 if exist "%DK_TAR%" (
  echo Loading Docker image from kit: %DK_TAR%
  docker load -i "%DK_TAR%"
)
docker image inspect %DK_IMG% >nul 2>nul
if errorlevel 1 (
  docker image inspect node:20-bookworm >nul 2>nul
  if errorlevel 1 (
    echo [offline] Docker image %DK_IMG% / node:20-bookworm is not available locally.
    echo           Run "download_all.bat --docker-image --targets ... %DK_TGT%" on an internet PC,
    echo           or build natively on a Kylin/arm64 machine: bash scripts/build-kylin.sh
    exit /b 1
  )
  set "DK_IMG=node:20-bookworm"
)
echo Docker image: %DK_IMG%
docker run --rm --pull never %DK_PLAT% ^
  -v "%CD%":/src ^
  -v "%SK_KIT%":/kit ^
  -w /src ^
  -e SK_OFFLINE_KIT=/kit ^
  -e SK_NEXUS_FALLBACK ^
  -e SK_NEXUS_INDEX ^
  %DK_IMG% ^
  bash scripts/build-kylin.sh %*
exit /b %ERRORLEVEL%
