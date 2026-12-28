@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion

cd /d "%~dp0"

echo ========================================================
echo   Foldrive UI - uv 环境安装与启动脚本 (Windows)
echo ========================================================
echo.

REM 1. 检查 uv 是否已安装
where uv >nul 2>nul
if %errorlevel% neq 0 (
    echo [1/3] 未检测到 uv，正在通过官方 PowerShell 脚本自动安装 uv...
    powershell -ExecutionPolicy ByPass -NoProfile -Command "irm https://astral.sh/uv/install.ps1 | iex"
    if %errorlevel% neq 0 (
        echo.
        echo [错误] uv 自动安装失败，请检查网络连接或手动访问:
        echo        https://docs.astral.sh/uv/getting-started/installation/
        pause
        exit /b 1
    )
    REM 将默认安装路径加入当前会话 PATH
    set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"
) else (
    echo [1/3] 已检测到 uv:
    uv --version
)

echo.
echo [2/3] 正在使用 uv 同步 Python 环境与依赖 (foldrive + pywebview)...
echo       提示: 首次运行会自动从 GitHub 拉取 udbhav07/foldrive，需要系统已安装 Git。
uv sync
if %errorlevel% neq 0 (
    echo.
    echo [错误] uv sync 失败！请确认已安装 Git 且网络可访问 GitHub 与 PyPI。
    echo        如需使用国内 PyPI 镜像，请编辑同目录下的 uv.toml 并取消镜像注释。
    pause
    exit /b 1
)

echo.
echo [3/3] 正在启动 Foldrive 桌面客户端...
uv run foldrive-ui %*
if %errorlevel% neq 0 (
    echo.
    echo [提示] 程序异常退出 (错误码: %errorlevel%)。
    pause
    exit /b %errorlevel%
)

endlocal
