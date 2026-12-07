#!/usr/bin/env python3
"""Main standalone Free EOD scanner orchestrator: Yahoo/HKEX EOD -> RSI signals -> evidence -> BSM options -> log/learn -> HTML."""

import argparse
import json
import math
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

from .build_dashboard import build_dashboard
from .config import (
    APP_DATA_DIR,
    APP_OUT_DIR,
    DEFAULT_ALLOC_PCT,
    DEFAULT_CAPITAL_HKD,
    DEFAULT_MAX_CONCURRENT,
    EXIT_POLICY_ID,
    LATEST_SCAN_JSON_PATH,
    PRIMARY_HORIZON,
    RULE_HIT_MIN_PCT,
    RULE_LIFT_MIN_PP,
)
from .eod_data_refresh import load_eod_datasets
from .evaluate import annotate_trade_groups, append_recommendations_log, evaluate_recommendations
from .evidence import score_fired_signals
from .option_picker import pick_options_for_signals
from .revisit_rules import revisit_rules
from .rules_registry import build_rule_registry
from .signals import scan_as_of_date

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

HKT = timezone(timedelta(hours=8))


def _json_sanitize(obj: Any) -> Any:
    """Recursively replace NaN/Inf floats with None so strict JSON serialization never fails."""
    if isinstance(obj, dict):
        return {str(k): _json_sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_sanitize(v) for v in obj]
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    return obj


def run_scan(
    no_refresh: bool = False,
    bootstrap_range: str = "2y",
    as_of: str | None = None,
    skip_log: bool = False,
    write_pages_index: bool = False,
) -> dict[str, Any]:
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    APP_OUT_DIR.mkdir(parents=True, exist_ok=True)

    dataset_ctx = load_eod_datasets(
        no_refresh=no_refresh,
        bootstrap_range=bootstrap_range,
    )
    registry = build_rule_registry(force_rebuild=False)

    scan_res = scan_as_of_date(
        ohlcv_df=dataset_ctx["ohlcv_df"],
        universe_df=dataset_ctx["universe_df"],
        rules=registry["rules"],
        as_of_date=as_of,
    )
    scored = score_fired_signals(scan_res["fired_items"])
    picked = pick_options_for_signals(scored, dataset_ctx)
    primary_picked, all_picked = annotate_trade_groups(picked)

    opt_uni_df = dataset_ctx.get("optionable_df")
    opt_set = set(opt_uni_df["code"].astype(str).tolist()) if (opt_uni_df is not None and not opt_uni_df.empty) else set()
    for w in scan_res["watchlist_items"]:
        w["has_hk_options"] = w["code"] in opt_set
    for ex in scan_res["rsi_low_extremes"]:
        ex["has_hk_options"] = ex["code"] in opt_set
    for ex in scan_res["rsi_high_extremes"]:
        ex["has_hk_options"] = ex["code"] in opt_set

    recent_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for rh in scan_res["recent_10d_hits"]:
        rh["has_hk_options"] = rh["code"] in opt_set
        rkey = (str(rh["date"]), str(rh["code"]), str(rh["direction"]))
        recent_groups.setdefault(rkey, []).append(rh)

    deduped_recent: list[dict[str, Any]] = []
    for rgrp in recent_groups.values():
        rgrp_sorted = sorted(
            rgrp,
            key=lambda x: (
                -float(x.get("posterior_win_pct", 0.0)),
                -abs(float(x.get("mean_excess_c2c_10d_pct", 0.0))),
                str(x.get("rule_id", "")),
            ),
        )
        top_rh = dict(rgrp_sorted[0])
        top_rh["matched_rule_count"] = len(rgrp_sorted)
        top_rh["matched_rule_ids"] = [str(g.get("rule_id", "")) for g in rgrp_sorted]
        deduped_recent.append(top_rh)
    deduped_recent.sort(key=lambda x: (x["date"], x.get("posterior_win_pct", 0.0)), reverse=True)

    logged_new = 0
    if (not skip_log) and all_picked:
        logged_new = append_recommendations_log(all_picked)

    eval_res = evaluate_recommendations(ohlcv_df=dataset_ctx["ohlcv_df"])

    open_keys = {
        (str(r["code"]), str(r["direction"]))
        for r in eval_res["rows"]
        if str(r.get("status", "")).startswith("進行中") and str(r.get("scan_date", "")) < str(scan_res["scan_date"])
    }
    for item in primary_picked:
        item["has_open_overlap"] = (str(item["code"]), str(item["rule"]["direction"])) in open_keys

    rev_res = revisit_rules(
        registry=registry,
        write_registry=True,
        write_report=True,
        full_recompute=False,
    )
    updated_reg = rev_res["registry"]

    opt_count = sum(1 for x in primary_picked if x["has_hk_options"])

    payload = _json_sanitize(
        {
            "generated_at": datetime.now(HKT).strftime("%Y-%m-%d %H:%M:%S HKT"),
            "scan_date": scan_res["scan_date"],
            "as_of_override": as_of,
            "data_mode": dataset_ctx["data_mode"],
            "exit_policy_id": EXIT_POLICY_ID,
            "source_summary": dataset_ctx.get("source_summary", {}),
            "new_bars_added": dataset_ctx["new_bars_added"],
            "logged_new_count": logged_new,
            "universe_stats": {
                "included_stocks": int(dataset_ctx["universe_df"]["included"].sum()),
                "optionable_stocks": len(opt_set),
                "total_active_rules": len([r for r in updated_reg["rules"] if r.get("lifecycle_status") != "retired"]),
                "fired_signals": len(primary_picked),
                "fired_rule_triggers": len(all_picked),
                "fired_optionable": opt_count,
                "watchlist_count": len(scan_res["watchlist_items"]),
            },
            "portfolio_defaults": {
                "capital_hkd": DEFAULT_CAPITAL_HKD,
                "alloc_pct": DEFAULT_ALLOC_PCT,
                "max_concurrent": DEFAULT_MAX_CONCURRENT,
            },
            "hsi_context": scan_res["hsi_context"],
            "signals": primary_picked,
            "watchlist": scan_res["watchlist_items"],
            "rsi_low_extremes": scan_res["rsi_low_extremes"],
            "rsi_high_extremes": scan_res["rsi_high_extremes"],
            "recent_10d_hits": deduped_recent,
            "stock_series_map": scan_res["stock_series_map"],
            "learning": {
                "summary": eval_res["summary"],
                "outcomes": eval_res["rows"],
                "weight_diagnostics": updated_reg.get("weight_diagnostics", {}),
                "lifecycle_counts": updated_reg.get("lifecycle_counts", {}),
            },
            "rule_registry": updated_reg["rules"],
            "criteria": {
                "primary_horizon_d": PRIMARY_HORIZON,
                "hit_min_pct": RULE_HIT_MIN_PCT,
                "lift_min_pp": RULE_LIFT_MIN_PP,
                "fdr_note": "歷史研究 904 個組合中，經日期聚類校正及 BH-FDR (q < 0.05) 檢驗後 0 個達統計顯著；本免費 EOD 版使用 Yahoo Finance / HKEX 收市數據及 BSM 理論期權估算（HV×1.08 代理），僅作研究輔助。",
            },
        }
    )

    LATEST_SCAN_JSON_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    html_dated, html_latest = build_dashboard(payload, write_pages_index=write_pages_index)

    print(
        f"[OK] EOD Scan complete ({payload['scan_date']} | mode={payload['data_mode']}): "
        f"trades={len(primary_picked)} (rule_triggers={len(all_picked)}, optionable={opt_count}), "
        f"watchlist={len(scan_res['watchlist_items'])}, recent10d={len(deduped_recent)}"
    )
    print(f"JSON: {LATEST_SCAN_JSON_PATH}")
    print(f"HTML: {html_latest} (archived: {html_dated})")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Free HK EOD RSI Signal & Theoretical Option Picker scan.")
    parser.add_argument("--no-refresh", action="store_true", help="Skip remote EOD fetch and use cached data/hk_ohlcv_eod.csv.gz.")
    parser.add_argument("--bootstrap-range", type=str, default="2y", choices=["1y", "2y"], help="Range used on cold bootstrap (default: 2y).")
    parser.add_argument("--as-of", type=str, default=None, help="Scan as of historical YYYY-MM-DD (defaults to latest bar).")
    parser.add_argument("--skip-log", action="store_true", help="Do not append signals to recommendations_log.csv.")
    parser.add_argument("--allow-asof-log", action="store_true", help="Allow logging even when --as-of is passed.")
    parser.add_argument("--write-pages-index", action="store_true", help="Also emit outputs/pages/index.html for GitHub Pages.")
    args = parser.parse_args()

    skip_log = args.skip_log or (args.as_of is not None and not args.allow_asof_log)
    run_scan(
        no_refresh=args.no_refresh,
        bootstrap_range=args.bootstrap_range,
        as_of=args.as_of,
        skip_log=skip_log,
        write_pages_index=args.write_pages_index,
    )


if __name__ == "__main__":
    main()
