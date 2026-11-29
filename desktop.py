"""光屿 · Windows 桌面版入口。

启动本地服务后打开一个独立应用窗口；关闭窗口即退出，数据仍保存在本地。
开发调试：python desktop.py
打包命令：python -m PyInstaller --noconfirm --clean desktop.spec
"""
from __future__ import annotations

import argparse
import ctypes
import sys
import threading
import traceback
from pathlib import Path

import webview

from app import create_server, default_data_dir

APP_TITLE = "光屿 · 本地照片库"
WINDOW_WIDTH = 1280
WINDOW_HEIGHT = 840


def resource_path(relative: str) -> Path:
    """开发时取源码目录，打包后取 PyInstaller 解包目录。"""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / relative
    return Path(__file__).resolve().parent / relative


def show_fatal(message: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, message, "光屿启动失败", 0x10)
    except Exception:
        print(message, file=sys.stderr)


def main() -> None:
    parser = argparse.ArgumentParser(description="光屿桌面版")
    parser.add_argument("--data-dir", default=str(default_data_dir()), help="数据目录（默认 exe 同级 data）")
    parser.add_argument("--port", type=int, default=0, help="监听端口，0 表示自动选择空闲端口")
    parser.add_argument("--debug", action="store_true", help="显示窗口调试信息")
    args = parser.parse_args()

    server = None
    url_file = Path(args.data_dir) / "desktop-url.txt"
    try:
        server, _ctx, port = create_server(args.data_dir, args.port)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{port}/"
        try:
            url_file.parent.mkdir(parents=True, exist_ok=True)
            url_file.write_text(url, encoding="utf-8")
        except OSError:
            pass
        icon = resource_path("assets/icon.ico")
        webview.create_window(
            APP_TITLE,
            url=url,
            width=WINDOW_WIDTH,
            height=WINDOW_HEIGHT,
            min_size=(960, 640),
            background_color="#F6F7F9",
            text_select=True,
        )
        webview.start(debug=args.debug, icon=str(icon) if icon.is_file() else None)
    except Exception:
        detail = traceback.format_exc()
        log_path = Path(args.data_dir) / "desktop-error.log"
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            log_path.write_text(detail, encoding="utf-8")
        except OSError:
            pass
        show_fatal(f"启动失败，详情见：\n{log_path}\n\n{detail[-800:]}")
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
        try:
            url_file.unlink(missing_ok=True)
        except OSError:
            pass


if __name__ == "__main__":
    main()
