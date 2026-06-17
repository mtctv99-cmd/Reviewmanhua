@echo off
setlocal

set "ROOT=%~dp0"
set "DESKTOP_DIR=%ROOT%app_desktop"
set "PYTHON_CMD="
set "NPM_CMD=npm.cmd"
set "PYTHONHASHSEED=0"
set "PYTHONIOENCODING=utf-8"

if /I "%~1"=="help" goto :help
if /I "%~1"=="--help" goto :help
if /I "%~1"=="-h" goto :help
if /I "%~1"=="setup" goto :setup
if /I "%~1"=="deps" goto :setup

if not exist "%DESKTOP_DIR%\package.json" (
    echo [ERROR] Khong tim thay app_desktop\package.json
    exit /b 1
)

call :select_python
if not defined PYTHON_CMD (
    echo [INFO] Chua co moi truong Python san sang. Dang tu cai dat...
    call :setup_internal
    if errorlevel 1 exit /b 1
    call :select_python
)

call :ensure_python_deps
if errorlevel 1 (
    echo [INFO] Python backend chua san sang. Dang thu cai dat tu dong...
    call :setup_internal
    if errorlevel 1 exit /b 1
    call :select_python
    call :ensure_python_deps
    if errorlevel 1 (
        echo [ERROR] Khong the kich hoat backend Python sau khi tu cai dat.
        exit /b 1
    )
)

where %NPM_CMD% >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Khong tim thay npm.cmd. Hay cai Node.js.
    exit /b 1
)

if not exist "%DESKTOP_DIR%\node_modules" (
    echo [INFO] Chua co node_modules. Dang tu cai dat npm...
    pushd "%DESKTOP_DIR%" >nul
    call %NPM_CMD% install
    set "NPM_INSTALL_EXIT=%ERRORLEVEL%"
    popd >nul
    if not "%NPM_INSTALL_EXIT%"=="0" (
        echo [ERROR] npm install that bai.
        exit /b 1
    )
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

:select_python
set "PYTHON_CMD="
call :cleanup_invalid_envs
if exist "%ROOT%venv\Scripts\python.exe" if exist "%ROOT%venv\Scripts\pip.exe" (
    set "PYTHON_CMD=%ROOT%venv\Scripts\python.exe"
    exit /b 0
)
if exist "%ROOT%.venv\Scripts\python.exe" if exist "%ROOT%.venv\Scripts\pip.exe" (
    set "PYTHON_CMD=%ROOT%.venv\Scripts\python.exe"
    exit /b 0
)
where python >nul 2>nul
if not errorlevel 1 (
    set "PYTHON_CMD=python"
)
exit /b 0

:cleanup_invalid_envs
if exist "%ROOT%venv\Scripts\python.exe" if not exist "%ROOT%venv\Scripts\pip.exe" (
    echo [WARN] Tim thay venv\ dang hong ^(co python.exe nhung thieu pip^). Dang xoa...
    rmdir /s /q "%ROOT%venv" >nul 2>nul
)
if exist "%ROOT%.venv\Scripts\python.exe" if not exist "%ROOT%.venv\Scripts\pip.exe" (
    echo [WARN] Tim thay .venv\ dang hong ^(co python.exe nhung thieu pip^). Dang xoa...
    rmdir /s /q "%ROOT%.venv" >nul 2>nul
)
exit /b 0

:ensure_python_deps
"%PYTHON_CMD%" -c "import fastapi,numpy,PIL,DrissionPage" 2>nul
if errorlevel 1 exit /b 1
exit /b 0

:setup
call :setup_internal
exit /b %ERRORLEVEL%

:setup_internal
cd /d "%ROOT%"
call :cleanup_invalid_envs
if not exist "requirements.txt" (
    echo [ERROR] Khong tim thay requirements.txt
    exit /b 1
)
if not exist "app_desktop\package.json" (
    echo [ERROR] Khong tim thay app_desktop\package.json
    exit /b 1
)
where python >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Khong tim thay python tren PATH. Hay cai Python 3.11+.
    exit /b 1
)

set "SETUP_PY="
if exist "%ROOT%venv\Scripts\python.exe" if exist "%ROOT%venv\Scripts\pip.exe" (
    set "SETUP_PY=%ROOT%venv\Scripts\python.exe"
)
if not defined SETUP_PY if exist "%ROOT%.venv\Scripts\python.exe" if exist "%ROOT%.venv\Scripts\pip.exe" (
    set "SETUP_PY=%ROOT%.venv\Scripts\python.exe"
)
if not defined SETUP_PY (
    echo [INFO] Tao moi truong ao venv\ ^(giong uu tien khi chay app^) ...
    python -m venv "%ROOT%venv"
    if errorlevel 1 (
        echo [ERROR] Tao venv that bai.
        echo [INFO] Python he thong hien tai co van de, khong dung de tao moi truong ao.
        echo [INFO] Hay cai Python 3.11+ sach roi chay lai run.bat.
        exit /b 1
    )
    if not exist "%ROOT%venv\Scripts\pip.exe" (
        echo [ERROR] venv duoc tao nhung khong co pip. Moi truong Python he thong dang loi.
        exit /b 1
    )
    set "SETUP_PY=%ROOT%venv\Scripts\python.exe"
)

echo [INFO] pip install / upgrade ...
"%SETUP_PY%" -m pip install --upgrade pip -q
if errorlevel 1 (
    echo [ERROR] pip upgrade that bai.
    exit /b 1
)
"%SETUP_PY%" -m pip install -r "%ROOT%requirements.txt"
if errorlevel 1 (
    echo [ERROR] pip install that bai.
    exit /b 1
)

echo [INFO] playwright install chromium ...
"%SETUP_PY%" -m playwright install chromium
if errorlevel 1 (
    echo [WARN] playwright install chromium that bai — co the chay lai sau.
)

pushd "%DESKTOP_DIR%" >nul
echo [INFO] npm install ...
call %NPM_CMD% install
set "SETUP_NPM=%ERRORLEVEL%"
popd >nul
if not "%SETUP_NPM%"=="0" (
    echo [ERROR] npm install that bai.
    exit /b 1
)

echo [OK] Da kiem tra va cai dat xong moi truong.
exit /b 0

:help
echo.
echo MK Studio v1 launcher
echo.
echo Cach dung:
echo   run.bat setup     Tu kiem tra va cai dat pip, Playwright Chromium, npm
echo   run.bat           Tu kiem tra moi truong, build lai roi mo app
echo   run.bat fast      Mo app bang ban build hien co
echo   run.bat dev       Che do dev ^(Vite + Electron^)
echo   run.bat preview   Mo preview HTML nhanh
echo   run.bat help      Tro giup
echo.
echo Ghi chu:
echo   - Uu tien Python: venv\ roi .venv\ trong repo, sau do python he thong.
echo   - Neu env hong, script se tu xoa env hong va tao lai.
exit /b 0
