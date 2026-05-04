# Sửa Codex / Node / npm khi shell Windows bị thiếu biến môi trường

Tài liệu này dùng khi `codex`, `node`, `npm`, hoặc `npx` lỗi trên Windows vì shell mở ra với môi trường không đầy đủ.

## Triệu chứng

- `codex --help` không chạy hoặc chết ngay.
- `npm run ...` báo:

```text
Could not determine Node.js install directory
```

- `node` chết với lỗi kiểu:

```text
Assertion failed: ncrypto::CSPRNG(nullptr, 0)
```

- Trong PowerShell, các biến như `APPDATA`, `LOCALAPPDATA`, `HOMEDRIVE`, `HOMEPATH`, `SystemRoot`, `ProgramFiles` bị trống hoặc mất hẳn.

## Nguyên nhân gốc

Một số shell/IDE mở PowerShell với môi trường Windows bị strip bớt biến user/system quan trọng. Khi đó:

- wrapper của `codex`/`npm` suy đường dẫn sai
- `node.exe` có thể crash ngay lúc khởi tạo crypto
- PowerShell mới mở ra vẫn tiếp tục lỗi nếu không tự bù env

## Cách fix nhanh trên máy khác

### Cách khuyến nghị

1. Mang repo này sang máy đó.
2. Mở PowerShell thường bằng tài khoản user cần dùng Codex.
3. Chạy:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\fix-codex-node-env.ps1
```

Nếu Node không nằm ở `C:\Program Files\nodejs`, truyền thêm:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\fix-codex-node-env.ps1 -NodeInstallDir "D:\Tools\nodejs"
```

### Script này làm gì

- thêm block tự bù env vào PowerShell profile hiện tại
- ưu tiên `C:\Users\<user>\AppData\Roaming\npm` lên đầu `PATH` trong PowerShell
- tạo wrapper user-level cho:
  - `node`
  - `npm`
  - `npx`
  - `codex`
- lưu lại user env cơ bản:
  - `APPDATA`
  - `LOCALAPPDATA`
  - `HOMEDRIVE`
  - `HOMEPATH`

Không cần quyền admin.

## Kiểm tra sau khi fix

Đóng terminal cũ, mở terminal PowerShell mới, rồi chạy:

```powershell
node -e "console.log('ok')"
npm --version
npx --version
codex --help
```

Kết quả mong đợi:

- `node` in ra `ok`
- `npm --version` có số version
- `npx --version` có số version
- `codex --help` hiện usage bình thường

## Nếu muốn áp ngay trong terminal hiện tại

Chạy:

```powershell
. $PROFILE
```

Rồi test lại:

```powershell
node -e "console.log('ok')"
codex --help
```

## Các file bị tác động

### Profile

- `C:\Users\<user>\Documents\PowerShell\Microsoft.PowerShell_profile.ps1`

### Wrapper user-level

- `C:\Users\<user>\AppData\Roaming\npm\node.ps1`
- `C:\Users\<user>\AppData\Roaming\npm\node.cmd`
- `C:\Users\<user>\AppData\Roaming\npm\npm.ps1`
- `C:\Users\<user>\AppData\Roaming\npm\npm.cmd`
- `C:\Users\<user>\AppData\Roaming\npm\npx.ps1`
- `C:\Users\<user>\AppData\Roaming\npm\npx.cmd`
- `C:\Users\<user>\AppData\Roaming\npm\codex.ps1`
- `C:\Users\<user>\AppData\Roaming\npm\codex.cmd`

## Kiểm tra root-cause thủ công

Nếu muốn xác nhận đúng bệnh trước khi fix:

```powershell
Get-ChildItem Env:APPDATA,Env:LOCALAPPDATA,Env:HOMEDRIVE,Env:HOMEPATH,Env:SystemRoot,Env:ProgramFiles
```

Nếu nhiều biến báo mất/trống, rất có thể đúng case này.

## Gỡ bỏ

Nếu cần rollback:

- xóa block `MK-CODEX-NODE-FIX` trong PowerShell profile
- xóa các wrapper `node/npm/npx` trong `AppData\Roaming\npm`
- nếu muốn, reset lại user env vars vừa set

## Ghi chú

- Cách fix này ưu tiên tính thực dụng: không sửa `Program Files\nodejs` nên không cần admin.
- Nếu `codex` chưa được cài global trên máy đích, cài trước rồi chạy lại script.
- Nếu shell không phải PowerShell mà là CMD, wrapper `.cmd` vẫn có tác dụng miễn `AppData\Roaming\npm` có trong `PATH`.
