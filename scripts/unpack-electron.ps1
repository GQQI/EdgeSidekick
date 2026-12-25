# Unpack the cached Electron runtime into desktop\node_modules\electron\dist.
#
# Extracting straight into dist is fragile: a running app keeps dist\*.dll open,
# and a failed run leaves a partial tree that every later start retries against.
# Some AV / non-system-volume setups also deny .NET's ZipFile.ExtractToDirectory
# even though the same writes succeed directly. So extract into a fresh temp
# directory, check it, then swap the finished tree into place.
param([string]$Dest = "")

$ErrorActionPreference = "Stop"

$repo = Split-Path -Parent $PSScriptRoot
if (-not $Dest) {
  $Dest = Join-Path $repo "desktop\node_modules\electron\dist"
}

function Write-Info([string]$message) {
  Write-Host "[electron] $message"
}

function Throw-WithHint([string]$message) {
  throw $message
}

function Remove-Tree([string]$path) {
  if (-not (Test-Path -LiteralPath $path)) { return }
  for ($i = 1; $i -le 6; $i++) {
    try {
      Get-ChildItem -LiteralPath $path -Recurse -Force -ErrorAction SilentlyContinue |
        ForEach-Object { $_.Attributes = "Normal" }
      Remove-Item -LiteralPath $path -Recurse -Force -ErrorAction Stop
      return
    } catch {
      if ($i -eq 6) {
        $busy = Get-Process electron, sidekick, yutianlang -ErrorAction SilentlyContinue
        $who = if ($busy) {
          ($busy | ForEach-Object { "$($_.ProcessName) (PID $($_.Id))" }) -join ", "
        } else {
          "a running app or an antivirus scan"
        }
        Throw-WithHint ("cannot replace {0} - close {1} and retry: {2}" -f $path, $who, $_.Exception.Message)
      }
      Start-Sleep -Milliseconds (500 * $i)
    }
  }
}

function Copy-TreeRetry([string]$from, [string]$to) {
  for ($i = 1; $i -le 6; $i++) {
    try {
      Copy-Item -Path (Join-Path $from "*") -Destination $to -Recurse -Force -ErrorAction Stop
      return
    } catch {
      if ($i -eq 6) {
        throw ("copy to {0} failed after {1} attempts: {2}. Close the app and add an antivirus exclusion for {0}." -f $to, $i, $_.Exception.Message)
      }
      Write-Info ("copy attempt {0} failed ({1}); retrying" -f $i, $_.Exception.Message)
      Start-Sleep -Milliseconds (750 * $i)
    }
  }
}

function Expand-Zip([string]$zipPath, [string]$dir) {
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $failure = $null
  try {
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zipPath, $dir)
  } catch {
    $failure = $_.Exception
  }
  if (-not $failure) { return }

  $inner = $failure
  while ($inner.InnerException) { $inner = $inner.InnerException }
  if (-not ($inner -is [System.UnauthorizedAccessException])) { throw $failure }

  Write-Info ("API extraction denied ({0}); copying entries directly" -f $inner.Message)
  $archive = [System.IO.Compression.ZipFile]::OpenRead($zipPath)
  try {
    $root = [System.IO.Path]::GetFullPath($dir).TrimEnd("\") + "\"
    foreach ($entry in $archive.Entries) {
      $target = [System.IO.Path]::GetFullPath([System.IO.Path]::Combine($dir, $entry.FullName))
      if (-not $target.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) {
        throw ("zip entry escapes target directory: {0}" -f $entry.FullName)
      }
      if ([string]::IsNullOrEmpty($entry.Name)) {
        New-Item -ItemType Directory -Force -Path $target | Out-Null
        continue
      }
      New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target) | Out-Null
      $src = $entry.Open()
      try {
        $dst = [System.IO.File]::Open(
          $target,
          [System.IO.FileMode]::CreateNew,
          [System.IO.FileAccess]::Write,
          [System.IO.FileShare]::None
        )
        try { $src.CopyTo($dst) } finally { $dst.Dispose() }
      } finally { $src.Dispose() }
    }
  } finally {
    $archive.Dispose()
  }
}

$cache = Join-Path $env:LOCALAPPDATA "electron\Cache"
$zip = Get-ChildItem -Path $cache -Recurse -Filter "electron-v*-win32-x64.zip" -ErrorAction SilentlyContinue |
  Sort-Object LastWriteTime -Descending |
  Select-Object -First 1
if (-not $zip) {
  Write-Host ("[electron] no cached electron zip under {0}" -f $cache) -ForegroundColor Red
  Write-Host "[electron] run: node node_modules/electron/install.js" -ForegroundColor Red
  exit 1
}

$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("electron-unpack-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tmp -Force | Out-Null

try {
  Write-Info ("extracting {0}" -f $zip.Name)
  Expand-Zip $zip.FullName $tmp
  if (-not (Test-Path -LiteralPath (Join-Path $tmp "electron.exe"))) {
    throw ("electron.exe missing after extracting {0}" -f $zip.Name)
  }

  Remove-Tree $Dest
  New-Item -ItemType Directory -Path $Dest -Force | Out-Null
  Copy-TreeRetry $tmp $Dest
  $pathFile = Join-Path (Split-Path -Parent $Dest) "path.txt"
  Set-Content -Encoding ascii -NoNewline -Path $pathFile -Value "electron.exe"
  Write-Info ("unpacked {0} -> {1}" -f $zip.Name, $Dest)
} catch {
  Write-Host ("[electron] {0}" -f $_.Exception.Message) -ForegroundColor Red
  exit 1
} finally {
  Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
}
