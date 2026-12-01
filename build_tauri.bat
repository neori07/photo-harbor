@echo off
chcp 65001 >nul
setlocal

echo ============================================================
echo  光屿 · Tauri 桌面版一键构建
echo ============================================================
echo.
echo 前置要求（本次构建环境需安装一次）：
echo   1. Rust 工具链：https://rustup.rs/
echo   2. Visual Studio Build Tools 2022，勾选“使用 C++ 的桌面开发”
echo   3. Node.js 18+
echo   4. Python 3.10+，且已 pip install -r requirements-desktop.txt
echo.

cd /d "%~dp0"

echo [1/4] 打包 Python 后台服务 (sidecar)...
if not exist "build_tauri" mkdir "build_tauri"
python -m PyInstaller --noconfirm sidecar.spec --distpath dist_tauri --workpath build_tauri
if errorlevel 1 goto :fail
if not exist "dist_tauri\photo-harbor-sidecar-x86_64-pc-windows-msvc.exe" (
  echo 错误：sidecar exe 未生成
  goto :fail
)
if not exist "src-tauri\binaries" mkdir "src-tauri\binaries"
copy /Y "dist_tauri\photo-harbor-sidecar-x86_64-pc-windows-msvc.exe" "src-tauri\binaries\photo-harbor-sidecar-x86_64-pc-windows-msvc.exe" >nul
if errorlevel 1 goto :fail

echo [2/4] 检查 npm 依赖...
if not exist "node_modules\@tauri-apps\cli" call npm install --no-audit --no-fund
if errorlevel 1 goto :fail

echo [3/4] 构建 Tauri 应用（NSIS 安装包）...
rem 让 Tauri 在构建时自动生成 .sig 签名文件（私钥只在本地，绝不入库）
if exist ".tauri-keys\guangyu-v2.key" set "TAURI_SIGNING_PRIVATE_KEY=%CD%\.tauri-keys\guangyu-v2.key"
call npx tauri build
if errorlevel 1 goto :fail

echo [4/4] 构建完成！
echo.
echo 安装包位置：src-tauri\target\release\bundle\nsis\
echo.
echo 发布更新步骤：
echo   1. 把安装包上传到 GitHub Releases（tag 用 v版本号）
echo   2. 运行 python tools/make_update.py --version 版本号 --file 安装包路径
echo   3. 把生成的 updater\latest.json 上传到本仓库同名路径
echo.
goto :end

:fail
echo.
echo 构建失败，请检查上面的错误信息。
exit /b 1

:end
endlocal
