@echo off
echo Dang tai va cai dat ma nguon F5-TTS vao Python 3.11...
set "ROOT=%~dp0"
set "PY=%ROOT%venv\Scripts\python.exe"
if not exist "%PY%" set "PY=%ROOT%.venv\Scripts\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m pip install git+https://github.com/SWivid/F5-TTS.git soundfile
echo Xong!
