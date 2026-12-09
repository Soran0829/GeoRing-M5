from __future__ import annotations

import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import uvicorn

BASE_DIR = Path(__file__).resolve().parent
TOKEN_FILE = BASE_DIR / "data" / "api_token.txt"


def load_or_create_token() -> str:
    env_tok = os.environ.get("GEORING_API_TOKEN", "").strip()
    if env_tok:
        return env_tok
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    if TOKEN_FILE.exists():
        saved = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if saved:
            return saved
    token = secrets.token_urlsafe(18)
    TOKEN_FILE.write_text(token, encoding="utf-8")
    return token


def find_cloudflared() -> str | None:
    local_bin = BASE_DIR / "bin" / "cloudflared.exe"
    if local_bin.exists():
        return str(local_bin)
    return shutil.which("cloudflared")


def run_cloudflare_tunnel(port: int, token: str) -> None:
    cf = find_cloudflared()
    if not cf:
        print()
        print("[INFO] cloudflared が見つかりません（無料・アカウント不要で導入可能）:")
        print("       PowerShell で次を実行してください: winget install Cloudflare.cloudflared")
        print("       導入後に再度 start_public_tunnel.bat を起動すると https:// URL が自動発行されます。")
        print()
        return

    time.sleep(1.5)
    proc = subprocess.Popen(
        [cf, "tunnel", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    url_pattern = re.compile(r"https://[a-zA-Z0-9.-]+\.trycloudflare\.com")
    printed = False

    assert proc.stdout is not None
    for line in proc.stdout:
        match = url_pattern.search(line)
        if match and not printed:
            printed = True
            public_url = match.group(0)
            os.environ["GEORING_PUBLIC_URL"] = public_url
            host_only = public_url.replace("https://", "")
            print()
            print("================================================================")
            print("  [PUBLIC TUNNEL READY - FREE / TLS ENABLED]")
            print(f"  Android App Server URL : {public_url}")
            print(f"  API Token              : {token}")
            print(f"  Browser Dashboard URL  : {public_url}/?token={token}")
            print("  (管理画面の「スマホ連携QRを表示」からスマホで読み込めます)")
            print("  --- M5StickC Plus2 config.h / Setup Portal ---")
            print(f'  SERVER_HOST      = "{host_only}";')
            print("  SERVER_PORT      = 443;")
            print("  SERVER_USE_TLS   = true;")
            print(f'  SERVER_API_TOKEN = "{token}";')
            print("================================================================")
            sys.stdout.flush()


def main() -> None:
    port = int(os.environ.get("PORT", "8000"))
    token = load_or_create_token()
    os.environ["GEORING_API_TOKEN"] = token

    print("================================================================")
    print("  GeoRing-M5 Remote Server (Token Auth Enabled)")
    print(f"  API Token : {token}")
    print(f"  Local URL : http://127.0.0.1:{port}/?token={token}")
    print("================================================================")
    sys.stdout.flush()

    threading.Thread(target=run_cloudflare_tunnel, args=(port, token), daemon=True).start()
    uvicorn.run("app:app", host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
