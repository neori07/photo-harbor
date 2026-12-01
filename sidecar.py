"""光屿 · Tauri 版后台服务（sidecar）。

只启动本地 HTTP 服务，不创建任何窗口；把可访问的 URL 打印到 stdout，
由 Tauri 主进程读取后加载。数据目录与桌面版一致（固定在本机 PhotoHarbor 目录）。

开发调试：python sidecar.py
打包：见 build_tauri.bat
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

from app import create_server, default_data_dir


def _resource_path(relative: str) -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / relative
    return Path(__file__).resolve().parent / relative


def main() -> None:
    # 允许用环境变量覆盖数据目录（Rust 侧可传入）
    import os

    data_dir = os.environ.get("PHOTOHARBOR_DATA_DIR") or None
    server, ctx, port = create_server(Path(data_dir) if data_dir else None, 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    print(url, flush=True)
    # 保持进程存活；收到 EOF/终止信号时随主进程退出
    threading.Event().wait()


if __name__ == "__main__":
    main()
