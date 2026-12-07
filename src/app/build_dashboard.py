#!/usr/bin/env python3
"""Inject latest_scan.json + web assets into self-contained static HTML dashboards (+ optional GitHub Pages index)."""

import json
import sys
from pathlib import Path
from typing import Any

from .config import APP_OUT_DIR, LATEST_SCAN_JSON_PATH, PAGES_OUT_DIR, WEB_DIR

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def build_dashboard(
    payload: dict[str, Any] | None = None,
    write_pages_index: bool = False,
) -> tuple[Path, Path]:
    """Build self-contained dashboard_YYYYMMDD.html and dashboard_latest.html (+ pages/index.html if requested)."""
    APP_OUT_DIR.mkdir(parents=True, exist_ok=True)
    if payload is None:
        payload = json.loads(LATEST_SCAN_JSON_PATH.read_text(encoding="utf-8"))

    template = (WEB_DIR / "template.html").read_text(encoding="utf-8")
    styles = (WEB_DIR / "styles.css").read_text(encoding="utf-8")
    script = (WEB_DIR / "app.js").read_text(encoding="utf-8")

    # Safely serialize JSON for inline <script type="application/json"> (prevent </script> breakout)
    json_safe = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    html_out = (
        template.replace("/* __INLINE_CSS__ */", styles)
        .replace("__INLINE_JSON__", json_safe)
        .replace("/* __INLINE_JS__ */", script)
    )

    date_tag = str(payload.get("scan_date", "latest")).replace("-", "")
    dated_path = APP_OUT_DIR / f"dashboard_{date_tag}.html"
    latest_path = APP_OUT_DIR / "dashboard_latest.html"
    dated_path.write_text(html_out, encoding="utf-8")
    latest_path.write_text(html_out, encoding="utf-8")

    if write_pages_index:
        PAGES_OUT_DIR.mkdir(parents=True, exist_ok=True)
        (PAGES_OUT_DIR / "index.html").write_text(html_out, encoding="utf-8")
        (PAGES_OUT_DIR / f"dashboard_{date_tag}.html").write_text(html_out, encoding="utf-8")
        (PAGES_OUT_DIR / ".nojekyll").write_text("", encoding="utf-8")

    return dated_path, latest_path


if __name__ == "__main__":
    d_p, l_p = build_dashboard()
    print(f"Built dashboards: {l_p} and {d_p}")
