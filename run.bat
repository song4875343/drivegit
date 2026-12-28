@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"

where uv >nul 2>nul
if %errorlevel% neq 0 (
    echo 未找到 uv，请先双击运行 setup_and_run.bat 完成环境初始化。
    pause
    exit /b 1
)

uv run foldrive-ui %*
if %errorlevel% neq 0 (
    echo.
    echo 程序异常退出 (错误码: %errorlevel%)。
    pause
    exit /b %errorlevel%
)

endlocal
