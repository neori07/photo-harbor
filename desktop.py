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


class DesktopApi:
    """暴露给页面调用的桌面能力（页面里通过 window.pywebview.api 调用）。"""

    def __init__(self) -> None:
        # pywebview 会反射 js_api 的公开属性；窗口对象必须放在下划线私有属性里
        self._window = None

    def pick_folder(self, initial_dir: str = "") -> dict[str, object]:
        if self._window is None:
            return {"ok": False, "error": "窗口未就绪"}
        start = ""
        raw = str(initial_dir or "").strip()
        if raw:
            try:
                candidate = Path(raw).expanduser()
                if not candidate.is_dir():
                    candidate = candidate.parent if candidate.parent.is_dir() else Path.home()
                start = str(candidate)
            except OSError:
                start = ""
        try:
            selected = self._window.create_file_dialog(
                webview.FileDialog.FOLDER, directory=start, allow_multiple=False
            )
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        if not selected:
            return {"ok": True, "path": "", "cancelled": True}
        path = selected[0] if isinstance(selected, (list, tuple)) else selected
        return {"ok": True, "path": str(path)}


def main() -> None:
    parser = argparse.ArgumentParser(description="光屿桌面版")
    parser.add_argument("--data-dir", default=None, help="数据目录（默认固定在本机 PhotoHarbor 目录，更新版本后自动沿用）")
    parser.add_argument("--port", type=int, default=0, help="监听端口，0 表示自动选择空闲端口")
    parser.add_argument("--debug", action="store_true", help="显示窗口调试信息")
    args = parser.parse_args()

    server = None
    url_file = None
    try:
        server, ctx, port = create_server(args.data_dir, args.port)
        url_file = ctx.data_dir / "desktop-url.txt"
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{port}/"
        try:
            url_file.parent.mkdir(parents=True, exist_ok=True)
            url_file.write_text(url, encoding="utf-8")
        except OSError:
            pass
        icon = resource_path("assets/icon.ico")
        api = DesktopApi()
        window = webview.create_window(
            APP_TITLE,
            url=url,
            js_api=api,
            width=WINDOW_WIDTH,
            height=WINDOW_HEIGHT,
            min_size=(960, 640),
            background_color="#F6F7F9",
            text_select=True,
        )
        api._window = window
        webview.start(debug=args.debug, icon=str(icon) if icon.is_file() else None)
    except Exception:
        detail = traceback.format_exc()
        log_dir = Path(args.data_dir) if args.data_dir else default_data_dir()
        log_path = log_dir / "desktop-error.log"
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
        if url_file is not None:
            try:
                url_file.unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == "__main__":
    main()
