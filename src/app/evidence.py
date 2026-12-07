#!/usr/bin/env python3
"""Historical evidence lookup and Signal Confidence Score (0-100) calculator."""

import json
import sys
from typing import Any

import pandas as pd

from .config import (
    CONFIDENCE_WEIGHTS,
    MIN_SAMPLE_ADEQUATE_DATES,
    MIN_SAMPLE_ADEQUATE_N,
    SEED_REGIME_BREAKDOWN_PATH,
    UNIVERSE_PATH,
)

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def load_regime_slice_map() -> dict[tuple[str, int, str, str, str, str], dict[str, Any]]:
    """Load 10-day Above/Below 200-DMA slice evidence from seed_regime_breakdown.json."""
    if not SEED_REGIME_BREAKDOWN_PATH.exists():
        return {}
    raw = json.loads(SEED_REGIME_BREAKDOWN_PATH.read_text(encoding="utf-8"))
    out: dict[tuple[str, int, str, str, str, str], dict[str, Any]] = {}
    for k_str, val in raw.items():
        parts = k_str.split("|")
        if len(parts) != 6:
            continue
        key = (parts[0], int(parts[1]), parts[2], parts[3], parts[4], parts[5])
        out[key] = {
            "n_events": int(val.get("n_events", 0)),
            "mean_excess_c2c": float(val.get("mean_excess_c2c", 0.0)),
            "win_rate_lift_pp": float(val.get("win_rate_lift_pp", 0.0)),
        }
    return out


def _clip01(val: float) -> float:
    return max(0.0, min(1.0, val))


def score_fired_signals(fired_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach historical regime slice + 0-100 Signal Confidence Score to every fired signal."""
    if not fired_items:
        return []

    regime_map = load_regime_slice_map()
    total_uni = 109
    if UNIVERSE_PATH.exists():
        uni_df = pd.read_csv(UNIVERSE_PATH)
        total_uni = max(1, int(uni_df["included"].sum()))

    # Count distinct stocks firing per direction today for market-clustering penalty
    stocks_by_dir: dict[str, set[str]] = {"High": set(), "Low": set()}
    for item in fired_items:
        stocks_by_dir.setdefault(item["rule"]["direction"], set()).add(item["code"])

    scored: list[dict[str, Any]] = []
    w = CONFIDENCE_WEIGHTS

    for item in fired_items:
        rule = item["rule"]
        direction = str(rule["direction"])
        trend_regime = str(item.get("trend_regime", "Unknown"))

        # 1. Posterior Net Option Win% & 10d Directional Excess Return (35%)
        post_win = float(rule.get("posterior_win_pct", rule.get("hist_opt_win_rate_pct", 55.0)))
        raw_exc = float(rule.get("mean_excess_c2c_10d", 0.0) or 0.0)
        dir_exc_pct = (raw_exc if direction == "Low" else -raw_exc) * 100.0
        win_sub = _clip01((post_win - 45.0) / 30.0)     # 45% -> 0.0, 75%+ -> 1.0
        exc_sub = _clip01((dir_exc_pct + 0.5) / 3.0)    # -0.5% -> 0.0, +2.5%+ -> 1.0
        comp_hit_lift = 100.0 * w["hit_lift"] * (0.65 * win_sub + 0.35 * exc_sub)

        # 2. Sample Size (20%)
        n_ev = int(rule["n_events"])
        n_dt = int(rule["n_unique_dates"])
        n_sub = _clip01(n_ev / float(MIN_SAMPLE_ADEQUATE_N))
        d_sub = _clip01(n_dt / float(MIN_SAMPLE_ADEQUATE_DATES))
        comp_sample = 100.0 * w["sample_size"] * min(n_sub, d_sub)

        # 3. OOS Consistency (20%)
        oos_n = int(rule.get("oos_n_events", 0))
        same_sign = bool(rule.get("is_oos_same_sign", False))
        if same_sign and oos_n >= 10:
            oos_sub = 1.0
            oos_note = f"樣本外同向 (n={oos_n})"
        elif same_sign and oos_n >= 3:
            oos_sub = 0.75
            oos_note = f"樣本外同向偏少 (n={oos_n})"
        elif oos_n == 0:
            oos_sub = 0.40
            oos_note = "無樣本外數據"
        else:
            oos_sub = 0.20
            oos_note = f"樣本外轉弱 (n={oos_n})"
        comp_oos = 100.0 * w["oos_consistency"] * oos_sub

        # 4. Regime Match (15%)
        regime_label = (
            "高於200天線"
            if trend_regime == "Above_200DMA"
            else ("低於200天線" if trend_regime == "Below_200DMA" else "趨勢未知")
        )
        rkey = (direction, int(rule["rsi_n"]), str(rule["threshold_pair"]), str(rule["persistence"]), str(rule["trigger"]), trend_regime)
        reg_slice = regime_map.get(rkey)
        if reg_slice and reg_slice["n_events"] >= 10:
            favorable_dir = (reg_slice["mean_excess_c2c"] > 0) if direction == "Low" else (reg_slice["mean_excess_c2c"] < 0)
            if favorable_dir and reg_slice["win_rate_lift_pp"] > 0:
                reg_sub = 1.0
                reg_note = f"{regime_label} 順歷史優勢 (n={reg_slice['n_events']})"
            elif favorable_dir or reg_slice["win_rate_lift_pp"] > 0:
                reg_sub = 0.70
                reg_note = f"{regime_label} 歷史偏正 (n={reg_slice['n_events']})"
            else:
                reg_sub = 0.30
                reg_note = f"{regime_label} 歷史偏弱 (n={reg_slice['n_events']})"
        else:
            reg_sub = 0.60
            reg_note = f"{regime_label} 分層樣本不足"
        comp_regime = 100.0 * w["regime_match"] * reg_sub

        # 5. Market Clustering Penalty (10%)
        dir_count = len(stocks_by_dir.get(direction, set()))
        cluster_pct = dir_count / float(total_uni) * 100.0
        if cluster_pct <= 5.0:
            clus_sub = 1.0
            clus_note = f"個別股份異動 ({dir_count}隻/{cluster_pct:.1f}%)"
        elif cluster_pct <= 15.0:
            clus_sub = 0.70
            clus_note = f"輕微板塊集中 ({dir_count}隻/{cluster_pct:.1f}%)"
        elif cluster_pct <= 30.0:
            clus_sub = 0.40
            clus_note = f"大市共振警報 ({dir_count}隻/{cluster_pct:.1f}%)"
        else:
            clus_sub = 0.10
            clus_note = f"全市場共振 ({dir_count}隻/{cluster_pct:.1f}%，等同單一押注)"
        comp_cluster = 100.0 * w["clustering"] * clus_sub

        total_score = round(comp_hit_lift + comp_sample + comp_oos + comp_regime + comp_cluster, 1)

        enriched = dict(item)
        enriched["signal_confidence"] = total_score
        enriched["confidence_breakdown"] = {
            "hit_lift": round(comp_hit_lift, 1),
            "sample_size": round(comp_sample, 1),
            "oos_consistency": round(comp_oos, 1),
            "regime_match": round(comp_regime, 1),
            "clustering": round(comp_cluster, 1),
            "oos_note": oos_note,
            "regime_note": reg_note,
            "clustering_note": clus_note,
            "same_dir_stock_count": dir_count,
        }
        enriched["regime_slice_stats"] = reg_slice
        scored.append(enriched)

    scored.sort(key=lambda x: (-x["signal_confidence"], -float(x["rule"].get("posterior_win_pct", 0.0))))
    return scored
