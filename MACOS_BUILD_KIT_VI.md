# Bộ mã nguồn tự build MK Studio v2 trên iMac Intel Sonoma

Đây là **bộ mã nguồn và công cụ build**, chưa phải bộ cài. Chưa có DMG/app macOS được tạo hoặc chạy kiểm thử. GitHub Actions đang bị chặn bởi thông báo thanh toán hoặc giới hạn chi tiêu của tài khoản; bộ này cho phép build trực tiếp trên iMac mà không dùng Actions.

## Chuẩn bị một lần trên iMac

Máy phải dùng Intel (`uname -m` trả về `x86_64`) và macOS Sonoma 14. Cần mạng để tải các dependency, OCR model và công cụ.

1. Mở Terminal, chạy `xcode-select --install`, hoàn tất cửa sổ cài Command Line Tools. Nếu đã cài, giữ bản hiện có.
2. Cài Node.js nhánh 22, phiên bản **22.12 trở lên**, từ nodejs.org. Nếu đã có Homebrew có thể dùng `brew install node@22`.
3. Cài Python **3.11 cho Intel** từ python.org. Nếu đã có Homebrew có thể dùng `brew install python@3.11`. Script dùng môi trường ảo riêng, không cài package vào Python hệ thống.
4. Cài Rust bằng hướng dẫn chính thức tại rustup.rs. Mở Terminal mới sau khi cài.

Không cần chạy script bằng sudo. Bộ này không cài hoặc sửa Homebrew, cấu hình tài khoản GitHub hay thanh toán.

Nếu đã có Homebrew, có thể cài prerequisite bằng:

```bash
xcode-select --install
brew install node@22 python@3.11 rustup
export PATH="/usr/local/opt/node@22/bin:/usr/local/opt/python@3.11/bin:/usr/local/opt/rustup/bin:$HOME/.cargo/bin:$PATH"
rustup default stable
```

Nếu chưa có Homebrew, mở https://brew.sh và thực hiện lệnh cài chính thức hiển thị tại đó, đọc yêu cầu trước khi xác nhận. Có thể dùng bộ cài Node/Python và hướng dẫn Rust chính thức ở trên thay vì cài Homebrew. Chỉ cần Command Line Tools, không cần tải toàn bộ Xcode. Rustup có thể yêu cầu chọn cài đặt mặc định lần đầu.

## Build

Giải nén ZIP vào thư mục của bạn, mở Terminal tại thư mục chứa `package.json`, rồi chạy:

```bash
bash tools/build_macos_intel.sh
```

Nếu giải nén trong Downloads với tên thư mục chuẩn của bộ ZIP này, có thể chạy một lệnh:

```bash
bash "$HOME/Downloads/MK-Studio-v2-2.3.83-macos-intel-source/tools/build_macos_intel.sh"
```

Script kiểm tra điều kiện trước, cài dependency của dự án, chạy typecheck/test, đóng gói OCR native Intel và tải FFmpeg/FFprobe/OpenCode, sau đó build app và DMG. OCR dùng ONNX Runtime 1.23.2 vì phiên bản 1.25.1 của cấu hình Windows không có wheel Intel macOS. Wheel Python 3.11/Intel tương thích Sonoma đã được kiểm tra tải từ PyPI; việc chạy native vẫn phải xác nhận trên iMac.

Kết quả mỗi lần chạy nằm trong `mac-builds/<version>/<thời gian>/`: log build, `.dmg`, `.app.zip` và `SHA256.txt`. Script dừng ngay khi có lỗi. Chỉ thông báo thành công sau khi kiểm kiến trúc/minimum macOS của các Mach-O trong app, chạy smoke các công cụ đi kèm và kiểm checksum.

## Dùng bản tạo được và kiểm tra

Mở DMG, kéo MK Studio v2 vào Applications. Bản này chưa ký/notarize bởi Apple nên macOS có thể chặn mở; dùng cơ chế Open Anyway trong System Settings > Privacy & Security sau khi xác nhận nguồn. Không tắt Gatekeeper hoặc SIP.

Kiểm thử mở ứng dụng, import ảnh, OCR, narration với cấu hình provider của bạn, TTS và render video mẫu. Build thành công không tự chứng minh các chức năng này hoạt động đúng.

Nếu lỗi, gửi log trong thư mục kết quả. Không gửi API key/settings riêng. Sau khi có artifact hợp lệ, bản phát hành cần được sao chép vào `G:\My Drive\Code\MK_Studio_v2\releases\<version>` trên máy Windows và so sánh SHA-256; copy cục bộ không xác nhận đồng bộ cloud.
