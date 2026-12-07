#!/usr/bin/env python3
"""Local HTTP server for the Standalone Free HK EOD RSI Dashboard (Yahoo Finance + HKEX fallback)."""

import argparse
import json
import re
import sys
import threading
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .build_dashboard import build_dashboard
from .config import APP_OUT_DIR, EOD_SERVER_PORT, LATEST_SCAN_JSON_PATH
from .scan import run_scan

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

_SCAN_LOCK = threading.Lock()


def _read_last_scan_date() -> str | None:
    if not LATEST_SCAN_JSON_PATH.exists():
        return None
    try:
        data = json.loads(LATEST_SCAN_JSON_PATH.read_text(encoding="utf-8"))
        return data.get("scan_date")
    except Exception:
        return None


class EodDashboardHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        sys.stdout.write(f"[HTTP] {self.address_string()} - {format % args}\n")

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cache-Control", "no-store")

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]

        if path in ("/", "/index.html"):
            html_path = APP_OUT_DIR / "dashboard_latest.html"
            if not html_path.exists():
                build_dashboard()
            raw = html_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(raw)
            return

        if re.fullmatch(r"/dashboard_\d{8}\.html", path):
            arch_path = APP_OUT_DIR / path.lstrip("/")
            if not arch_path.exists():
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            raw = arch_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self._send_security_headers()
            self.end_headers()
            self.wfile.write(raw)
            return

        if path == "/api/status":
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "mode": "free_eod",
                    "busy": _SCAN_LOCK.locked(),
                    "scan_date": _read_last_scan_date(),
                },
            )
            return

        self.send_error(HTTPStatus.NOT_FOUND, "Not Found")

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]
        if path != "/api/refresh":
            self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
            return

        if not _SCAN_LOCK.acquire(blocking=False):
            self._send_json(
                HTTPStatus.CONFLICT,
                {"ok": False, "error": "正在刷新收市數據中，請稍候…"},
            )
            return

        try:
            payload = run_scan(no_refresh=False)
            self._send_json(HTTPStatus.OK, {"ok": True, "payload": payload})
        except Exception as exc:
            self._send_json(
                HTTPStatus.INTERNAL_SERVER_ERROR,
                {"ok": False, "error": f"刷新失敗：{exc}"},
            )
        finally:
            _SCAN_LOCK.release()


def main() -> None:
    parser = argparse.ArgumentParser(description="Start local Free HK EOD RSI Dashboard server.")
    parser.add_argument("--port", type=int, default=EOD_SERVER_PORT, help=f"Local port to bind (default: {EOD_SERVER_PORT}).")
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically.")
    args = parser.parse_args()

    html_path = APP_OUT_DIR / "dashboard_latest.html"
    if not html_path.exists():
        if not LATEST_SCAN_JSON_PATH.exists():
            print("No cached scan found; running initial Free EOD bootstrap scan ...")
            run_scan(no_refresh=False)
        else:
            build_dashboard()

    url = f"http://127.0.0.1:{args.port}/"
    server = ThreadingHTTPServer(("127.0.0.1", args.port), EodDashboardHandler)
    print(f"HK EOD RSI Dashboard server running at {url} (Ctrl+C to stop)")

    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server ...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
