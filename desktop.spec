# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 单文件打包配置：python -m PyInstaller --noconfirm --clean desktop.spec"""
import os

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

block_cipher = None

datas = [
    (os.path.join(SPECPATH, "static"), "static"),
    (os.path.join(SPECPATH, "demo_photos"), "demo_photos"),
    (os.path.join(SPECPATH, "assets", "icon.ico"), "assets"),
    (os.path.join(SPECPATH, "assets", "icon.png"), "assets"),
]
# pywebview 的 Edge/WebView2 支持文件，官方 hook 也会收集，这里显式补充以确保单文件可用
datas += collect_data_files("webview", subdir="lib")
binaries = collect_dynamic_libs("webview")

hiddenimports = [
    "webview.platforms.winforms",
    "clr",
]

a = Analysis(
    [os.path.join(SPECPATH, "desktop.py")],
    pathex=[SPECPATH],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PyQt5", "PySide2", "PySide6"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    [],
    name="光屿",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    icon=os.path.join(SPECPATH, "assets", "icon.ico"),
)
