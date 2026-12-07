from __future__ import annotations

import sys
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from app import detect_local_ips


def open_browser_when_ready(url: str) -> None:
    for _ in range(40):
        try:
            with urllib.request.urlopen(f"{url}/api/status", timeout=1.0) as resp:
                if resp.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.25)


def main() -> None:
    port = 8000
    url = f"http://127.0.0.1:{port}"
    ips = detect_local_ips()

    print("====================================================")
    print("  M5StickC Plus2 GPS Tracker Server")
    print(f"  Dashboard : {url}")
    if ips:
        print("  LAN / Hotspot IPs:")
        for ip in ips:
            tag = "  <-- Mobile Hotspot" if ip == "192.168.137.1" else ""
            print(f"    http://{ip}:{port}{tag}")
    print("  Press Ctrl+C to stop.")
    print("====================================================")
    sys.stdout.flush()

    if "--no-browser" not in sys.argv:
        threading.Thread(target=open_browser_when_ready, args=(url,), daemon=True).start()

    uvicorn.run("app:app", host="0.0.0.0", port=port, log_level="info")


if __name__ == "__main__":
    main()
