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

$requiredF5Modules = @("f5_tts", "torch", "torchaudio", "soundfile", "vocos")
$requiredF5ModulesCsv = $requiredF5Modules -join ","
$missingF5Modules = & $pyExe -c "import importlib.util; mods='$requiredF5ModulesCsv'.split(','); print(' '.join([m for m in mods if importlib.util.find_spec(m) is None]))"
$missingF5ModulesText = (($missingF5Modules | Out-String).Trim())
if ($missingF5ModulesText) {
  throw "Python dung de build thieu F5 TTS modules: $missingF5Modules. Hay cai F5 vao Python nay truoc khi build."
}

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
  --collect-all f5_tts `
  --collect-binaries torch `
  --collect-data torch `
  --collect-binaries torchaudio `
  --collect-data torchaudio `
  --collect-all soundfile `
  --collect-all vocos `
  --collect-all ema_pytorch `
  --collect-submodules app_backend `
  --hidden-import torch `
  --hidden-import torchaudio `
  --hidden-import soundfile `
  --hidden-import vocos `
  --hidden-import ema_pytorch `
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

$f5BundleDir = Join-Path (Get-Location) "f5-vivoice-bundle"
if (Test-Path $f5BundleDir) {
  Remove-Item -LiteralPath $f5BundleDir -Recurse -Force
}
New-Item -ItemType Directory -Force -Path (Join-Path $f5BundleDir "model") | Out-Null
New-Item -ItemType Directory -Force -Path (Join-Path $f5BundleDir "f5_voice_refs") | Out-Null
$f5SourceModel = Join-Path $root "data\vbee\F5-TTS-Vietnamese-ViVoice"
if (-not (Test-Path (Join-Path $f5SourceModel "model_last.pt")) -or -not (Test-Path (Join-Path $f5SourceModel "vocab.txt"))) {
  $f5SourceModel = Join-Path $root "data\vbee\f5_vivoice"
}
if (-not (Test-Path (Join-Path $f5SourceModel "model_last.pt")) -or -not (Test-Path (Join-Path $f5SourceModel "vocab.txt"))) {
  throw "Khong tim thay model F5 ViVoice trong data\vbee."
}
Copy-Item -Force (Join-Path $f5SourceModel "model_last.pt") (Join-Path $f5BundleDir "model\model_last.pt")
Copy-Item -Force (Join-Path $f5SourceModel "vocab.txt") (Join-Path $f5BundleDir "model\vocab.txt")
$f5RefsSource = Join-Path $root "data\vbee\f5_voice_refs"
if (-not (Test-Path $f5RefsSource)) {
  throw "Khong tim thay ref F5 trong data\vbee\f5_voice_refs."
}
Copy-Item -Recurse -Force (Join-Path $f5RefsSource "*") (Join-Path $f5BundleDir "f5_voice_refs")

$vocosBundleDir = Join-Path $f5BundleDir "vocos-mel-24khz"
$vocosCandidates = @(
  (Join-Path $root "data\vbee\vocos-mel-24khz"),
  (Join-Path $root "data\vocos-mel-24khz")
)
$hfHome = if ($env:HF_HOME) { $env:HF_HOME } else { Join-Path $env:USERPROFILE ".cache\huggingface" }
$vocosSnapshots = Join-Path $hfHome "hub\models--charactr--vocos-mel-24khz\snapshots"
if (Test-Path $vocosSnapshots) {
  $snapshotCandidates = Get-ChildItem -LiteralPath $vocosSnapshots -Directory |
    Sort-Object LastWriteTime -Descending |
    ForEach-Object { $_.FullName }
  $vocosCandidates += $snapshotCandidates
}
$vocosSource = $null
foreach ($candidate in $vocosCandidates) {
  if (
    $candidate -and
    (Test-Path (Join-Path $candidate "config.yaml")) -and
    (Test-Path (Join-Path $candidate "pytorch_model.bin"))
  ) {
    $vocosSource = $candidate
    break
  }
}
if (-not $vocosSource) {
  throw "Khong tim thay Vocos local cache (config.yaml + pytorch_model.bin). Hay render F5 mot lan de tai Vocos hoac dat MK_STUDIO_VOCOS_LOCAL_PATH."
}
New-Item -ItemType Directory -Force -Path $vocosBundleDir | Out-Null
Copy-Item -Force (Join-Path $vocosSource "config.yaml") (Join-Path $vocosBundleDir "config.yaml")
Copy-Item -Force (Join-Path $vocosSource "pytorch_model.bin") (Join-Path $vocosBundleDir "pytorch_model.bin")
Write-Host "[2/3] Bundled Vocos: $vocosSource"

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
