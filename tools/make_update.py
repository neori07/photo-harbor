"""生成 Tauri updater 所需的 latest.json 更新清单。

用法：
  python tools/make_update.py --version 2.0.1 --notes "修复若干问题" \
      --file "src-tauri/target/release/bundle/nsis/光屿_2.0.1_x64-setup.exe"

发布到 Releases 的安装包用 ASCII 文件名 PhotoHarbor_<版本>_x64-setup.exe（中文名在部分上传工具里会丢字符）。

签名由 Tauri 官方 CLI `tauri signer sign` 生成（rsign 格式，base64 字符串），
与 src-tauri/tauri.conf.json 里的 pubkey 配对。签名私钥只在本机使用，
通过环境变量 TAURI_SIGNING_PRIVATE_KEY_PATH 传给 CLI，绝不写进仓库。

环境变量（也可由参数覆盖）：
  TAURI_SIGNING_PRIVATE_KEY_PATH  私钥路径，默认 .tauri-keys/guangyu-v2.key
  TAURI_SIGNING_PRIVATE_KEY_PASSWORD  私钥密码（本例密钥无密码，可留空）

产物写入 updater/latest.json：
  {
    "version": "...",
    "notes": "...",
    "pub_date": "...",
    "platforms": {
      "windows-x86_64": { "url": "...", "signature": "<.sig 文件内容>" }
    }
  }

注意：Tauri 2 的 updater 使用 rsign 签名校验，signature 字段必须是
`tauri signer sign` 输出的完整 base64 字符串（.sig 文件内容），
不能用 openssl 的裸 ed25519 签名代替，否则客户端会拒绝安装。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_KEY = REPO_ROOT / ".tauri-keys" / "guangyu-v2.key"


def tauri_signer() -> list[str]:
    """返回调用 tauri signer 的命令前缀。"""
    # 优先用本地 node_modules 里的 CLI，避免依赖全局安装。
    cli_js = REPO_ROOT / "node_modules" / "@tauri-apps" / "cli" / "tauri.js"
    if cli_js.exists():
        return ["node", str(cli_js), "signer"]
    return ["npx", "tauri", "signer"]


def sign_file(file_path: Path, key_path: Path, version: str, password: str = "") -> str:
    """用官方 tauri signer 对安装包签名，返回 .sig 文件内容（base64 字符串）。"""
    env = os.environ.copy()
    env["TAURI_SIGNING_PRIVATE_KEY_PATH"] = str(key_path)
    if password:
        env["TAURI_SIGNING_PRIVATE_KEY_PASSWORD"] = password
    cmd = tauri_signer() + [
        "sign",
        "--app-version", version,
        str(file_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, env=env, cwd=REPO_ROOT)
    if result.returncode != 0:
        raise RuntimeError(f"签名失败：{result.stderr or result.stdout}")

    sig_path = Path(str(file_path) + ".sig")
    if not sig_path.exists():
        # 某些平台会把签名写到临时目录并打印到 stdout，这里兜底从输出里解析。
        for line in result.stdout.splitlines():
            line = line.strip()
            if line.startswith("dW50cnVzdGVkIGNvbW1lbnQ6"):
                return line
        raise RuntimeError("签名成功但找不到 .sig 文件")
    return sig_path.read_text(encoding="utf-8").strip()


def main() -> int:
    parser = argparse.ArgumentParser(description="生成 Tauri 更新清单 latest.json")
    parser.add_argument("--version", required=True, help="版本号，如 2.0.1")
    parser.add_argument("--notes", default="", help="更新说明")
    parser.add_argument("--file", required=True, help="本地安装包路径（用于生成签名）")
    parser.add_argument("--url", help="安装包下载地址；不填则用 GitHub Releases 规则推断")
    parser.add_argument("--key", default=str(DEFAULT_KEY), help="签名私钥路径")
    parser.add_argument("--password", default=os.environ.get("TAURI_SIGNING_PRIVATE_KEY_PASSWORD", ""),
                        help="私钥密码（本例密钥无密码）")
    parser.add_argument("--out", default="updater/latest.json", help="输出文件")
    args = parser.parse_args()

    key = Path(args.key)
    if not key.is_file():
        print(f"签名私钥不存在：{key}", file=sys.stderr)
        return 1

    file_path = Path(args.file)
    if not file_path.is_file():
        print(f"安装包不存在：{file_path}", file=sys.stderr)
        return 1

    url = args.url
    if not url:
        # 发布到 GitHub Releases 时用 ASCII 文件名（中文名在部分工具链上传会丢字符）
        name = f"PhotoHarbor_{args.version}_x64-setup.exe"
        url = (
            "https://github.com/neori07/photo-harbor/releases/download/"
            f"v{args.version}/{name}"
        )

    try:
        signature = sign_file(file_path, key, args.version, args.password)
    except Exception as exc:  # noqa: BLE001
        print(str(exc), file=sys.stderr)
        return 1

    manifest = {
        "version": args.version,
        "notes": args.notes,
        "pub_date": datetime.datetime.now(datetime.timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
        "platforms": {
            "windows-x86_64": {
                "url": url,
                "signature": signature,
            }
        },
    }

    out = Path(args.out)
    if not out.is_absolute():
        out = REPO_ROOT / out
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"已写入 {out}")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
