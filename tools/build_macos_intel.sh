#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
fail() { echo "LỖI: $*" >&2; exit 1; }
[[ $(uname -s) == Darwin && $(uname -m) == x86_64 ]] || fail 'Cần chạy trực tiếp trên máy Mac Intel.'
[[ $(sw_vers -productVersion | cut -d. -f1) == 14 ]] || fail 'Bộ này dành cho macOS Sonoma 14.'
xcode-select -p >/dev/null 2>&1 || fail 'Hãy chạy xcode-select --install, hoàn tất cài đặt rồi chạy lại.'
export PATH="/usr/local/opt/node@22/bin:/usr/local/opt/python@3.11/bin:/usr/local/opt/rustup/bin:$HOME/.cargo/bin:$PATH"
command -v node >/dev/null || fail 'Cần Node.js 22 (nodejs.org), hoặc brew install node@22 nếu đã có Homebrew.'
[[ $(node -p 'process.versions.node.split(".")[0]') == 22 ]] || fail 'Cần Node.js phiên bản 22.'
node -e 'if (Number(process.versions.node.split(".")[1]) < 12) process.exit(1)' || fail 'Cần Node.js >=22.12 trong nhánh 22.'
command -v cargo >/dev/null || fail 'Cần Rust/rustup: cài từ rustup.rs rồi chạy lại.'
command -v rustup >/dev/null || fail 'Cần rustup để thêm target x86_64-apple-darwin.'
command -v python3.11 >/dev/null || fail 'Cần Python 3.11 (python.org), hoặc brew install python@3.11 nếu đã có Homebrew.'
export PYTHON=python3.11
version=$(node -p 'JSON.parse(require("fs").readFileSync("package.json","utf8")).version')
out="$PWD/mac-builds/$version/$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out"
export RUNNER_TEMP=$(mktemp -d "${TMPDIR:-/tmp}/mk-studio-build.XXXXXX")
# mktemp creates this private directory; never clean a caller-supplied path.
trap '[[ "$RUNNER_TEMP" == "${TMPDIR:-/tmp}/mk-studio-build."* ]] && rm -rf -- "$RUNNER_TEMP"' EXIT
exec > >(tee "$out/build-$(date +%Y%m%d-%H%M%S).log") 2>&1
trap 'echo "Build bị dừng. Xem log trong mac-builds/$version; chưa có xác nhận giao bản phát hành."' ERR
export MACOSX_DEPLOYMENT_TARGET=14.0
export CARGO_TERM_COLOR=always
rustup target add x86_64-apple-darwin
npm ci || npm install --no-audit --no-fund
npm run typecheck
npm test
bash tools/prepare_macos_resources.sh
cargo test --locked --manifest-path src-tauri/Cargo.toml --target x86_64-apple-darwin
npm run tauri build -- --target x86_64-apple-darwin --bundles app,dmg
bundle=target/x86_64-apple-darwin/release/bundle
app="$bundle/macos/MK Studio v2.app"
test -d "$app"
python3.11 tools/verify_macos_bundle.py "$app"
echo '{"images":[]}' | "$app/Contents/Resources/bin/mk-ocr-worker/mk-ocr-worker"
for tool in ffmpeg ffprobe; do "$app/Contents/Resources/bin/$tool" -version; done
"$app/Contents/Resources/bin/opencode" --version
cp "$bundle"/dmg/*.dmg "$out/"
ditto -c -k --sequesterRsrc --keepParent "$app" "$out/MK-Studio-v2-$version-macos-intel.app.zip"
cd "$out"
shasum -a 256 *.dmg *.zip > SHA256.txt
shasum -a 256 -c SHA256.txt
echo "Đã tạo và kiểm SHA256 bộ cài tại $out. Chưa ký/notarize Apple; cần kiểm thử mở app, OCR và render trên máy."
