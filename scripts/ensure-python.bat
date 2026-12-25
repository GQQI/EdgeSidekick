@echo off
REM Resolve a portable project-local Python for Sidekick (no machine-specific paths).
REM Priority:
REM   1) SIDEKICK_PYTHON (env)
REM   2) .sidekick-python tip file
REM   3) bundled payload Python (packaging\windows\payload\python)
REM   4) existing runnable .venv
REM   5) create .venv via uv / py / python
REM On success, sets SIDEKICK_PYTHON for the caller. Exit 1 on failure.
setlocal EnableExtensions EnableDelayedExpansion

cd /d "%~dp0.."
set "REPO=%CD%"
set "VENV_PY=%REPO%\.venv\Scripts\python.exe"
set "BUNDLED_PY=%REPO%\packaging\windows\payload\python\python.exe"
set "TIP_OUT=%~dp0.ensure-python.tmp"
set "RESOLVED="

if defined SIDEKICK_PYTHON (
  set "RESOLVED=%SIDEKICK_PYTHON%"
  goto :export
)

if exist "%REPO%\.sidekick-python" (
  set /p RESOLVED=<"%REPO%\.sidekick-python"
)
if defined RESOLVED if exist "!RESOLVED!" goto :export
set "RESOLVED="

REM Prefer the project's own .venv when it is runnable and has pip. A .venv
REM copied from another PC can look present but fail to run because pyvenv.cfg
REM points at a missing base interpreter, so verify it actually works.
if exist "%VENV_PY%" (
  "%VENV_PY%" -c "import encodings" >nul 2>nul
  if not errorlevel 1 (
    "%VENV_PY%" -m pip --version >nul 2>nul
    if not errorlevel 1 (
      set "RESOLVED=%VENV_PY%"
      goto :export
    )
  )
  echo  Existing .venv is not runnable on this machine - rebuilding...
)

REM Fall back to the bundled payload Python only when it is usable (has pip).
if exist "%BUNDLED_PY%" (
  "%BUNDLED_PY%" -c "import encodings" >nul 2>nul
  if not errorlevel 1 (
    "%BUNDLED_PY%" -m pip --version >nul 2>nul
    if not errorlevel 1 (
      set "RESOLVED=%BUNDLED_PY%"
      goto :export
    )
  )
)

echo  Creating project .venv (portable isolated env)...
where uv >nul 2>nul
if not errorlevel 1 (
  uv venv --seed --clear "%REPO%\.venv"
  if exist "%VENV_PY%" (
    set "RESOLVED=%VENV_PY%"
    goto :export
  )
)

where py >nul 2>nul
if not errorlevel 1 (
  py -3 -m venv "%REPO%\.venv"
  if exist "%VENV_PY%" (
    set "RESOLVED=%VENV_PY%"
    goto :export
  )
)

where python >nul 2>nul
if not errorlevel 1 (
  python -m venv "%REPO%\.venv"
  if exist "%VENV_PY%" (
    set "RESOLVED=%VENV_PY%"
    goto :export
  )
)

echo.
echo Failed to create .venv. Install Python 3.11+ ^(or uv^), then re-run.
echo Or set SIDEKICK_PYTHON / write its path into .sidekick-python.
endlocal
exit /b 1

:export
> "%TIP_OUT%" echo(!RESOLVED!
endlocal

set "SIDEKICK_PYTHON="
set /p SIDEKICK_PYTHON=<"%~dp0.ensure-python.tmp"
del /q "%~dp0.ensure-python.tmp" 2>nul

if not defined SIDEKICK_PYTHON exit /b 1
if not exist "%SIDEKICK_PYTHON%" (
  echo ERROR: Python not found: %SIDEKICK_PYTHON%
  exit /b 1
)
exit /b 0
