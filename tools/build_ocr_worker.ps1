$ErrorActionPreference = 'Stop'

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$buildRoot = Join-Path $env:LOCALAPPDATA 'MKStudio\ocr-worker-build'
$venvPath = Join-Path $buildRoot 'venv'
$distPath = Join-Path $buildRoot 'dist'
$workPath = Join-Path $buildRoot 'work'
$specPath = Join-Path $buildRoot 'spec'
$destination = Join-Path $repoRoot 'src-tauri\bin\mk-ocr-worker'
$binRoot = (Resolve-Path (Join-Path $repoRoot 'src-tauri\bin')).Path

if (-not $destination.StartsWith($binRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Unexpected OCR worker destination: $destination"
}

New-Item -ItemType Directory -Force -Path $buildRoot | Out-Null
if (-not (Test-Path (Join-Path $venvPath 'Scripts\python.exe'))) {
    python -m venv $venvPath
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the OCR build virtual environment' }
}

$python = Join-Path $venvPath 'Scripts\python.exe'
$pyinstaller = Join-Path $venvPath 'Scripts\pyinstaller.exe'
& $python -m pip install -r (Join-Path $PSScriptRoot 'ocr-worker-requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Could not install the pinned OCR worker dependencies' }

foreach ($path in @($distPath, $workPath, $specPath)) {
    if (Test-Path $path) {
        $resolved = (Resolve-Path $path).Path
        if (-not $resolved.StartsWith($buildRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Refusing to clear path outside OCR build directory: $resolved"
        }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}

& $pyinstaller --noconfirm --clean --onedir --name mk-ocr-worker `
    --distpath $distPath --workpath $workPath --specpath $specPath `
    --collect-data rapidocr --collect-data omegaconf --collect-data yaml `
    --collect-data pyclipper --collect-data shapely `
    --hidden-import rapidocr.ch_ppocr_det --hidden-import rapidocr.ch_ppocr_cls `
    --hidden-import rapidocr.ch_ppocr_rec --hidden-import rapidocr.inference_engine.onnxruntime `
    --hidden-import onnxruntime.capi._pybind_state `
    --exclude-module torch --exclude-module torchvision --exclude-module paddle `
    --exclude-module openvino --exclude-module tensorflow --exclude-module matplotlib `
    --exclude-module pandas --exclude-module scipy --exclude-module pytest `
    --exclude-module cryptography --exclude-module bcrypt `
    (Join-Path $PSScriptRoot 'ocr_worker.py')
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller could not build the OCR worker' }

$workerRoot = Join-Path $distPath 'mk-ocr-worker'
$modelRoot = Join-Path $workerRoot '_internal\rapidocr\models'
New-Item -ItemType Directory -Force -Path $modelRoot | Out-Null

$models = @(
    @{
        Url = 'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx'
        Name = 'ch_PP-OCRv5_det_mobile.onnx'
        Sha256 = '4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae'
    },
    @{
        Url = 'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/latin_PP-OCRv5_rec_mobile.onnx'
        Name = 'latin_PP-OCRv5_rec_mobile.onnx'
        Sha256 = 'b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a'
    }
)

foreach ($model in $models) {
    $modelPath = Join-Path $modelRoot $model.Name
    Invoke-WebRequest -Uri $model.Url -OutFile $modelPath
    $actualHash = (Get-FileHash -LiteralPath $modelPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actualHash -ne $model.Sha256) { throw "Model checksum mismatch for $($model.Name)" }
}

$dictionaryUrl = 'https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/paddle/PP-OCRv4/rec/latin_PP-OCRv3_rec_mobile/latin_dict.txt'
$dictionaryPath = Join-Path $workerRoot '_internal\rapidocr\latin_dict.txt'
Invoke-WebRequest -Uri $dictionaryUrl -OutFile $dictionaryPath
if ((Get-Item -LiteralPath $dictionaryPath).Length -lt 100) { throw 'Latin OCR dictionary download is incomplete' }

$localLama = Join-Path $repoRoot 'target\models\lama-manga.onnx'
if (Test-Path $localLama) {
    Copy-Item -LiteralPath $localLama -Destination (Join-Path $modelRoot 'lama-manga.onnx') -Force
}

Get-ChildItem -LiteralPath $modelRoot -File | Where-Object { $_.Name -match 'PP-OCRv6|cls' } | Remove-Item -Force
Get-ChildItem -LiteralPath (Join-Path $workerRoot '_internal\cv2') -Filter 'opencv_videoio_ffmpeg*.dll' -File | Remove-Item -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'OCR_THIRD_PARTY_NOTICES.txt') -Destination (Join-Path $workerRoot 'THIRD_PARTY_NOTICES.txt')

if (Test-Path -LiteralPath $destination) {
    $resolved = (Resolve-Path $destination).Path
    if (-not $resolved.StartsWith($binRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to replace path outside Tauri bin directory: $resolved"
    }
    Remove-Item -LiteralPath $resolved -Recurse -Force
}
Copy-Item -LiteralPath $workerRoot -Destination $destination -Recurse

Write-Host "OCR worker built at $destination"
