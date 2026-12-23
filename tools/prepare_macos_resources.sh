#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ "$(uname -s)" == Darwin && "$(uname -m)" == x86_64 ]] || { echo 'Requires native Intel macOS'; exit 1; }
mkdir -p src-tauri/bin
# Static macOS Intel distributions avoid dependencies on the runner's Homebrew prefix.
for tool in ffmpeg ffprobe; do
  curl --fail --location --retry 3 "https://evermeet.cx/ffmpeg/${tool}-7.1.1.zip" -o "$RUNNER_TEMP/$tool.zip"
  unzip -o "$RUNNER_TEMP/$tool.zip" -d src-tauri/bin
  chmod +x "src-tauri/bin/$tool"
  file "src-tauri/bin/$tool" | grep -q x86_64
  "src-tauri/bin/$tool" -version
  otool -L "src-tauri/bin/$tool"
done
"${PYTHON:-python3.11}" -m venv "$RUNNER_TEMP/ocr-venv"
py="$RUNNER_TEMP/ocr-venv/bin/python"
"$py" -m pip install -r tools/ocr-worker-requirements-macos.txt
"$py" -m PyInstaller --noconfirm --clean --onedir --name mk-ocr-worker \
  --distpath "$RUNNER_TEMP/ocr-dist" --workpath "$RUNNER_TEMP/ocr-work" --specpath "$RUNNER_TEMP" \
  --collect-data rapidocr --collect-data omegaconf --collect-data yaml \
  --collect-data pyclipper --collect-data shapely \
  --hidden-import rapidocr.ch_ppocr_det --hidden-import rapidocr.ch_ppocr_cls \
  --hidden-import rapidocr.ch_ppocr_rec --hidden-import rapidocr.inference_engine.onnxruntime \
  --hidden-import onnxruntime.capi._pybind_state \
  --exclude-module torch --exclude-module torchvision --exclude-module paddle \
  --exclude-module openvino --exclude-module tensorflow --exclude-module matplotlib \
  --exclude-module pandas --exclude-module scipy --exclude-module pytest \
  --exclude-module cryptography --exclude-module bcrypt tools/ocr_worker.py
cp -R "$RUNNER_TEMP/ocr-dist/mk-ocr-worker" src-tauri/bin/
models=src-tauri/bin/mk-ocr-worker/_internal/rapidocr/models
mkdir -p "$models"
curl -fL --retry 3 https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/det/ch_PP-OCRv5_det_mobile.onnx -o "$models/ch_PP-OCRv5_det_mobile.onnx"
curl -fL --retry 3 https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/PP-OCRv5/rec/latin_PP-OCRv5_rec_mobile.onnx -o "$models/latin_PP-OCRv5_rec_mobile.onnx"
echo "4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae  $models/ch_PP-OCRv5_det_mobile.onnx" | shasum -a 256 -c -
echo "b20bd37c168a570f583afbc8cd7925603890efbcdc000a59e22c269d160b5f5a  $models/latin_PP-OCRv5_rec_mobile.onnx" | shasum -a 256 -c -
curl -fL --retry 3 https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/paddle/PP-OCRv4/rec/latin_PP-OCRv3_rec_mobile/latin_dict.txt -o "$models/../latin_dict.txt"
test "$(wc -c < "$models/../latin_dict.txt")" -gt 100
cp tools/OCR_THIRD_PARTY_NOTICES.txt src-tauri/bin/mk-ocr-worker/THIRD_PARTY_NOTICES.txt
file src-tauri/bin/mk-ocr-worker/mk-ocr-worker | grep -q x86_64
echo '{"images":[]}' | src-tauri/bin/mk-ocr-worker/mk-ocr-worker
shasum -a 256 src-tauri/bin/ffmpeg src-tauri/bin/ffprobe
