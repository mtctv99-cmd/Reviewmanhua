@echo off
setlocal
cd /d "%~dp0"

if exist "src-tauri\target\release\mk-studio-v2.exe" (
    start "" "src-tauri\target\release\mk-studio-v2.exe"
    exit /b 0
)

if exist "src-tauri\target\debug\mk-studio-v2.exe" (
    start "" "src-tauri\target\debug\mk-studio-v2.exe"
    exit /b 0
)

echo [LOI] Chua co ban build. Hay chay build truoc: npm run tauri build
pause
