# Build portable Windows app (Electron + PyInstaller backend).
# Run from PowerShell at repo root.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONUTF8 = "1"

function Invoke-Native {
  param(
    [Parameter(Mandatory = $true)]
    [string] $FilePath,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]] $Arguments
  )
  & $FilePath @Arguments
  if ($LASTEXITCODE -ne 0) {
    throw "Lenh that bai ($LASTEXITCODE): $FilePath $($Arguments -join ' ')"
  }
}

$pyExe = "python"
if (Get-Command py -ErrorAction SilentlyContinue) {
  $try = py -3.11 -c "import sys; print(sys.executable)" 2>$null
  if ($LASTEXITCODE -eq 0 -and $try) {
    $pyExe = ($try | Select-Object -First 1).ToString().Trim()
  }
}
Write-Host "[1/3] PyInstaller backend (mk-studio-backend.exe) - Python: $pyExe"
Invoke-Native $pyExe -m pip install -q -r "$root\requirements.txt"
Invoke-Native $pyExe -m pip install -q pyinstaller

$oldBackendExe = Join-Path $root "dist\mk-studio-backend.exe"
$oldBundledBackendExe = Join-Path $root "app_desktop\backend-bundle\mk-studio-backend.exe"
Remove-Item -LiteralPath $oldBackendExe -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $oldBundledBackendExe -Force -ErrorAction SilentlyContinue

$pyiWorkPath = Join-Path $env:LOCALAPPDATA "Temp\mkstudio-pyinstaller-build"
if (Test-Path $pyiWorkPath) {
  Remove-Item -LiteralPath $pyiWorkPath -Recurse -Force -ErrorAction SilentlyContinue
}

Invoke-Native $pyExe -m PyInstaller --noconfirm --clean --onefile --name mk-studio-backend `
  --paths "$root" `
  --workpath "$pyiWorkPath" `
  --distpath "$root\dist" `
  --collect-all uvicorn `
  --collect-all fastapi `
  --collect-all starlette `
  --collect-all pydantic `
  --collect-all pydantic_core `
  --collect-all edge_tts `
  --collect-all gtts `
  --collect-all fastembed `
  --collect-all playwright `
  --collect-binaries torch `
  --collect-data torch `
  --collect-binaries torchaudio `
  --collect-data torchaudio `
  --collect-all soundfile `
  --collect-submodules app_backend `
  --hidden-import torch `
  --hidden-import torchaudio `
  --hidden-import soundfile `
  --hidden-import numpy `
  --hidden-import PIL `
  --hidden-import PIL.Image `
  --exclude-module torch.testing `
  --exclude-module torch.utils.tensorboard `
  --exclude-module torchvision `
  --exclude-module matplotlib `
  --exclude-module IPython `
  "$root\app_backend\server_entry.py"

$bundleDir = Join-Path $root "app_desktop\backend-bundle"
New-Item -ItemType Directory -Force -Path $bundleDir | Out-Null
Copy-Item -Force (Join-Path $root "dist\mk-studio-backend.exe") (Join-Path $bundleDir "mk-studio-backend.exe")

Write-Host "[2/3] npm (app_desktop)..."
Set-Location (Join-Path $root "app_desktop")
if (-not (Test-Path "node_modules")) {
  Invoke-Native npm install
}

$ffmpegBundleDir = Join-Path (Get-Location) "ffmpeg-bundle"
New-Item -ItemType Directory -Force -Path $ffmpegBundleDir | Out-Null
$ffmpegResolveScriptPath = Join-Path (Get-Location) ".resolve-ffmpeg-static.cjs"
@'
const ff = require("ffmpeg-static");
const fp = require("ffprobe-static");
console.log(JSON.stringify({
  ffmpeg: ff,
  ffprobe: typeof fp === "string" ? fp : fp.path
}));
'@ | Set-Content -LiteralPath $ffmpegResolveScriptPath -Encoding UTF8
try {
  $ffmpegInfoRaw = node $ffmpegResolveScriptPath
  if ($LASTEXITCODE -ne 0) {
    throw "Khong resolve duoc ffmpeg-static."
  }
} finally {
  Remove-Item -LiteralPath $ffmpegResolveScriptPath -Force -ErrorAction SilentlyContinue
}
$ffmpegInfo = $ffmpegInfoRaw | ConvertFrom-Json
if (-not $ffmpegInfo.ffmpeg -or -not (Test-Path $ffmpegInfo.ffmpeg)) {
  throw "Khong tim thay ffmpeg-static de dong goi."
}
if (-not $ffmpegInfo.ffprobe -or -not (Test-Path $ffmpegInfo.ffprobe)) {
  throw "Khong tim thay ffprobe-static de dong goi."
}
Copy-Item -Force $ffmpegInfo.ffmpeg (Join-Path $ffmpegBundleDir "ffmpeg.exe")
Copy-Item -Force $ffmpegInfo.ffprobe (Join-Path $ffmpegBundleDir "ffprobe.exe")


$portableSettingsDir = Join-Path $desktopDir "portable-settings"
$portableSettingsFile = Join-Path $portableSettingsDir "settings.json"
New-Item -ItemType Directory -Force -Path $portableSettingsDir | Out-Null
$rootSettingsFile = Join-Path $root "settings.json"
if (Test-Path $rootSettingsFile) {
  Copy-Item -Force $rootSettingsFile $portableSettingsFile
  Write-Host "[2/3] Bundled portable settings: $rootSettingsFile"
} else {
  "{}" | Set-Content -LiteralPath $portableSettingsFile -Encoding UTF8
  Write-Warning "Khong tim thay settings.json o repo root; portable se khoi dong voi settings rong."
}

Write-Host "[3/3] electron-builder portable zip..."
Invoke-Native npm run pack:win

Write-Host "Done. Portable zip: app_desktop\release\MK Studio *.zip"
