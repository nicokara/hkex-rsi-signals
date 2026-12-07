#!/usr/bin/env python3
"""Backfill the Recommendation-vs-Reality ledger over the last N trading days using Free EOD OHLCV (zero look-ahead)."""

import argparse
import sys
from typing import Any

import numpy as np
import pandas as pd

from .config import (
    BENCHMARK_CODE,
    EVALUATION_OUTCOMES_PATH,
    OHLCV_PATH,
    OPTIONABLE_UNIVERSE_PATH,
    RECOMMENDATIONS_LOG_PATH,
    RULE_REGISTRY_PATH,
    UNIVERSE_PATH,
)
from .eod_data_refresh import load_eod_datasets
from .evaluate import append_recommendations_log, evaluate_recommendations
from .evidence import score_fired_signals
from .option_picker import pick_options_for_signals
from .revisit_rules import revisit_rules
from .rules_registry import build_rule_registry
from .signals import compute_stock_features, compute_zone_masks_and_streaks, parse_threshold_pair

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def backfill_recent_days(days: int = 60, optionable_only: bool = True, reset: bool = False) -> dict[str, Any]:
    if reset:
        for p in (RECOMMENDATIONS_LOG_PATH, EVALUATION_OUTCOMES_PATH, RULE_REGISTRY_PATH):
            if p.exists():
                p.unlink()

    if not OHLCV_PATH.exists():
        ds = load_eod_datasets(no_refresh=False, bootstrap_range="2y")
        ohlcv = ds["ohlcv_df"].copy()
    else:
        ohlcv = pd.read_csv(OHLCV_PATH, compression="gzip")

    ohlcv["code"] = ohlcv["code"].astype(str).str.strip()
    ohlcv["date"] = ohlcv["date"].astype(str).str.slice(0, 10)

    uni = pd.read_csv(UNIVERSE_PATH)
    inc = uni[uni["included"]].copy()
    uni_map = inc.set_index("code").to_dict(orient="index")

    opt_uni = pd.read_csv(OPTIONABLE_UNIVERSE_PATH) if OPTIONABLE_UNIVERSE_PATH.exists() else pd.DataFrame()
    opt_set = set(opt_uni["code"].astype(str).tolist()) if not opt_uni.empty else set()

    registry = build_rule_registry(force_rebuild=reset)
    active_rules = [r for r in registry["rules"] if r.get("lifecycle_status") != "retired"]

    bench_dates = sorted(ohlcv.loc[ohlcv["code"] == BENCHMARK_CODE, "date"].unique().tolist())
    target_dates = set(bench_dates[-days:]) if len(bench_dates) >= days else set(bench_dates)
    print(f"Backfilling Free EOD ledger across {len(target_dates)} HK trading days ({min(target_dates)} .. {max(target_dates)}) ...")

    rules_by_combo: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for r in active_rules:
        rules_by_combo.setdefault((int(r["rsi_n"]), str(r["threshold_pair"])), []).append(r)

    fired_by_date: dict[str, list[dict[str, Any]]] = {}
    for code in sorted(inc["code"].astype(str).tolist()):
        if optionable_only and opt_set and code not in opt_set:
            continue
        dfs = ohlcv[ohlcv["code"] == code].sort_values("date").reset_index(drop=True)
        if len(dfs) < 30:
            continue
        feat = compute_stock_features(dfs, None)
        meta = uni_map[code]
        dates_arr = feat["date"].to_numpy()
        target_idx = [i for i, d in enumerate(dates_arr) if str(d) in target_dates]
        if not target_idx:
            continue

        for (rsi_n, thr_pair), combo_rules in rules_by_combo.items():
            rsi_arr = feat[f"rsi_{rsi_n}"].to_numpy(dtype=np.float64)
            hi, lo = parse_threshold_pair(thr_pair)
            states = compute_zone_masks_and_streaks(rsi_arr, hi, lo)
            for rule in combo_rules:
                direction = str(rule["direction"])
                pers = str(rule["persistence"])
                trig = str(rule["trigger"])
                st = states[direction]
                mask = st["strict"][pers][trig] if pers.startswith("strict_") else st["relaxed"][pers][trig]

                for t_idx in target_idx:
                    if bool(mask[t_idx]):
                        dt_str = str(dates_arr[t_idx])
                        row_t = feat.iloc[t_idx]
                        fired_by_date.setdefault(dt_str, []).append(
                            {
                                "code": code,
                                "stock_name": str(meta["stock_name"]),
                                "date": dt_str,
                                "close": float(row_t["close"]),
                                "sma_200": float(row_t["sma_200"]) if np.isfinite(row_t["sma_200"]) else None,
                                "hv_20d_ann": float(row_t["hv_20d_ann"]) if np.isfinite(row_t["hv_20d_ann"]) else None,
                                "trend_regime": str(row_t["trend_regime"]),
                                "segment": str(meta["segment"]),
                                "in_hsi": bool(meta["in_hsi"]),
                                "in_hscei": bool(meta["in_hscei"]),
                                "in_hstech": bool(meta["in_hstech"]),
                                "rsi_value": float(rsi_arr[t_idx]) if np.isfinite(rsi_arr[t_idx]) else None,
                                "streak_days": int(st["streak"][t_idx]),
                                "rule": rule,
                            }
                        )

    total_added = 0
    for dt_str in sorted(fired_by_date.keys()):
        day_items = fired_by_date[dt_str]
        scored = score_fired_signals(day_items)
        picked = pick_options_for_signals(scored, {"optionable_df": opt_uni})
        added = append_recommendations_log(picked, log_path=RECOMMENDATIONS_LOG_PATH)
        total_added += added

    ev_res = evaluate_recommendations(ohlcv_df=ohlcv)
    rev_res = revisit_rules(registry=registry, write_registry=True, write_report=True, full_recompute=False)
    return {
        "days_scanned": len(target_dates),
        "active_dates": len(fired_by_date),
        "total_added": total_added,
        "summary": ev_res["summary"],
        "lifecycle_counts": rev_res["registry"].get("lifecycle_counts"),
        "weight_diagnostics": rev_res["registry"].get("weight_diagnostics"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Backfill Free EOD historical recommendations and cross-validate 10d outcomes.")
    parser.add_argument("--days", type=int, default=60, help="Number of trailing HK trading days to backfill (default: 60).")
    parser.add_argument("--reset", action="store_true", help="Reset existing logs and rule registry before backfilling.")
    args = parser.parse_args()
    res = backfill_recent_days(days=args.days, reset=args.reset)
    print("EOD Backfill complete:", res)


if __name__ == "__main__":
    main()
