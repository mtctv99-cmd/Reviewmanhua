@echo off
setlocal

set "ROOT=%~dp0"
set "DESKTOP_DIR=%ROOT%app_desktop"
set "PYTHON_CMD="
set "NPM_CMD=npm.cmd"

if /I "%~1"=="help" goto :help
if /I "%~1"=="--help" goto :help
if /I "%~1"=="-h" goto :help

if not exist "%DESKTOP_DIR%\package.json" (
    echo [ERROR] Khong tim thay app_desktop\package.json
    exit /b 1
)

if exist "%ROOT%venv\Scripts\python.exe" (
    set "PYTHON_CMD=%ROOT%venv\Scripts\python.exe"
) else (
    if exist "%ROOT%.venv\Scripts\python.exe" (
        set "PYTHON_CMD=%ROOT%.venv\Scripts\python.exe"
    ) else (
        where python >nul 2>nul
        if errorlevel 1 (
            echo [ERROR] Khong tim thay Python. Hay cai Python hoac tao venv cho du an.
            exit /b 1
        )
        set "PYTHON_CMD=python"
    )
)

where %NPM_CMD% >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Khong tim thay npm.cmd. Hay cai Node.js.
    exit /b 1
)

if not exist "%DESKTOP_DIR%\node_modules" (
    echo [ERROR] Chua co node_modules trong app_desktop.
    echo [INFO] Hay chay: cd app_desktop ^&^& npm install
    exit /b 1
)

pushd "%DESKTOP_DIR%" >nul
set "MK_STUDIO_PYTHON=%PYTHON_CMD%"

if /I "%~1"=="dev" goto :dev
if /I "%~1"=="preview" goto :preview
if /I "%~1"=="fast" goto :run_existing

echo [INFO] Dang build lai MK Studio v1 de cap nhat thay doi moi nhat...
call %NPM_CMD% run desktop:build
if errorlevel 1 (
    popd >nul
    echo [ERROR] Build that bai.
    exit /b 1
)

:run_existing
echo [INFO] Dang mo MK Studio v1...
call %NPM_CMD% run electron:run
set "EXIT_CODE=%ERRORLEVEL%"
popd >nul
exit /b %EXIT_CODE%

:dev
echo [INFO] Dang chay MK Studio v1 o che do dev...
call %NPM_CMD% run desktop:dev
set "EXIT_CODE=%ERRORLEVEL%"
popd >nul
exit /b %EXIT_CODE%

:preview
popd >nul
if exist "%ROOT%preview_rewrite.bat" (
    call "%ROOT%preview_rewrite.bat"
    exit /b %ERRORLEVEL%
)
echo [ERROR] Khong tim thay preview_rewrite.bat
exit /b 1

:help
echo.
echo MK Studio v1 launcher
echo.
echo Cach dung:
echo   run.bat           Build lai roi mo app de lay thay doi moi nhat.
echo   run.bat fast      Mo app bang ban build hien co ^(nhanh hon, co the cu^).
echo   run.bat dev       Chay che do dev ^(Vite + Electron^).
echo   run.bat preview   Mo preview HTML nhanh.
echo   run.bat help      Hien tro giup.
echo.
echo Ghi chu:
echo   - Script uu tien Python trong venv hoac .venv cua repo neu co.
echo   - Script yeu cau Node.js + npm va thu muc app_desktop\node_modules da duoc cai.
exit /b 0
