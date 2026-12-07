#!/usr/bin/env python3
"""Initialize and manage the qualifying RSI Rule Registry from seed_rule_registry.json (Futu-free)."""

import json
import sys
from datetime import datetime, timezone
from typing import Any

from .config import APP_DATA_DIR, RULE_REGISTRY_PATH, SEED_RULE_REGISTRY_PATH

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def make_rule_id(direction: str, rsi_n: int, thr_pair: str, persistence: str, trigger: str) -> str:
    thr_tag = str(thr_pair).replace("/", "_")
    return f"{direction}_RSI{int(rsi_n)}_{thr_tag}_{persistence}_{trigger}"


def format_rule_label_tc(direction: str, rsi_n: int, thr_pair: str, persistence: str, trigger: str) -> str:
    hi_s, lo_s = str(thr_pair).split("/")
    dir_txt = "超買回落(沽)" if direction == "High" else "超賣反彈(購)"
    thr_txt = f"≥{hi_s}" if direction == "High" else f"≤{lo_s}"
    pers_map = {
        "strict_1d": "1日",
        "strict_2d": "連2日",
        "strict_3d": "連3日",
        "strict_5d": "連5日",
        "relaxed_3of4": "4日內3日",
        "relaxed_4of5": "5日內4日",
    }
    p_txt = pers_map.get(persistence, persistence)
    trig_txt = "區間觸發" if trigger == "in_streak" else "離區訊號(Exit)"
    return f"RSI-{int(rsi_n)} {thr_txt} {p_txt}・{trig_txt} [{dir_txt}]"


def build_rule_registry(force_rebuild: bool = False) -> dict[str, Any]:
    """Load data/app/rule_registry.json or initialize it cleanly from data/seed_rule_registry.json."""
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    if RULE_REGISTRY_PATH.exists() and not force_rebuild:
        return json.loads(RULE_REGISTRY_PATH.read_text(encoding="utf-8"))

    if not SEED_RULE_REGISTRY_PATH.exists():
        raise FileNotFoundError(f"Seed rule registry not found at {SEED_RULE_REGISTRY_PATH}")

    registry = json.loads(SEED_RULE_REGISTRY_PATH.read_text(encoding="utf-8"))
    registry["generated_at"] = datetime.now(timezone.utc).isoformat()
    RULE_REGISTRY_PATH.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")
    return registry


def save_rule_registry(registry: dict[str, Any]) -> None:
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    registry["updated_at"] = datetime.now(timezone.utc).isoformat()
    RULE_REGISTRY_PATH.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    reg = build_rule_registry(force_rebuild=True)
    print("Rule registry initialized:", reg.get("summary_counts"))
