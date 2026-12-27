@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" (
    set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
)
if not defined PY (
    where python >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    echo 未检测到 Python 3.10+，请先安装 Python 与 requirements.txt 中的依赖。
    echo pip install -r requirements.txt
    pause
    exit /b 1
)
"%PY%" -c "import PySide6, qfluentwidgets, requests" >nul 2>nul
if errorlevel 1 (
    echo 缺少运行依赖，请先执行：pip install -r requirements.txt
    pause
    exit /b 1
)
"%PY%" main.py
if errorlevel 1 (
    echo 程序异常退出，请查看上方错误信息或底部运行日志。
    pause
    exit /b 1
)
