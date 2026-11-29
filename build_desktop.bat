@echo off
setlocal
chcp 65001 >nul 2>nul
set "PYTHONUTF8=1"
cd /d "%~dp0"
title 构建光屿桌面版

echo [1/2] 安装/检查打包依赖...
python -m pip install --disable-pip-version-check -r requirements-desktop.txt
if errorlevel 1 goto :fail

echo [2/2] 打包单文件 exe...
python -m PyInstaller --noconfirm --clean desktop.spec
if errorlevel 1 goto :fail

echo.
echo 构建完成：%~dp0dist\光屿.exe
echo 可把 exe 单独复制到任意文件夹使用；数据固定保存在本机 PhotoHarbor 数据目录，更新版本后自动沿用。
pause
exit /b 0

:fail
echo.
echo 构建失败，请查看上方错误信息。
pause
exit /b 1
