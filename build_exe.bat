@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PY="
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe" (
    set "PY=%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\python.exe"
)
if not defined PY set "PY=python"
if exist "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\pyside6-rcc.exe" (
    "%USERPROFILE%\.workbuddy\binaries\python\envs\default\Scripts\pyside6-rcc.exe" assets\icons.qrc -o cftunfun\resources_rc.py
)
"%PY%" -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name cftunfun ^
    --icon assets\cftunfun.ico ^
    --version-file version_info.txt ^
    --collect-all qfluentwidgets ^
    main.py
echo.
echo 构建完成：dist\cftunfun.exe
pause
