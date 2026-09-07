@echo off
setlocal
cd /d "%~dp0"

echo ===================================================
echo     KHOI DONG MK STUDIO V2 (TAURI DEV)
echo ===================================================

:: Chuyen thu muc target rust ve o C local de tranh loi Google Drive virtual filesystem
if not exist "C:\temp\mk_target" mkdir "C:\temp\mk_target"
set CARGO_TARGET_DIR=C:\temp\mk_target

:: Tu dong giai phong port 1420 va 8765 neu bi chiem
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":1420" ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>nul
)

for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8765" ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>nul
)

call npm run tauri dev
if %errorlevel% neq 0 (
    echo.
    echo [LOI] Khong the khoi dong ung dung. Ma loi: %errorlevel%
    pause
)

