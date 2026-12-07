#!/usr/bin/env python3
"""Recommendation-vs-Reality Evaluator: EOD QFQ OHLCV + realized-HV BSM settlement under OptTP50_SL40_H10."""

import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import (
    APP_DATA_DIR,
    DIV_YIELD_Q,
    EST_SPREAD_DEBIT_SPREAD,
    EST_SPREAD_SINGLE_LEG,
    EST_SPREAD_STOCK_ONLY,
    EVALUATION_OUTCOMES_PATH,
    IV_HV_PROXY_MULT,
    IV_PROXY_MAX_PCT,
    IV_PROXY_MIN_PCT,
    MAX_HOLD_DAYS,
    OHLCV_PATH,
    OPTION_FLOOR_SL_PCT,
    OPTION_TP_PCT,
    RECOMMENDATIONS_LOG_PATH,
    RISK_FREE_R,
    TARGET_DTE,
    UNDERLYING_TP_PCT,
)
from .option_picker import bsm_price

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

LOG_COLUMNS = [
    "rec_id",
    "scan_date",
    "code",
    "stock_name",
    "rule_id",
    "rule_label_tc",
    "direction",
    "tier",
    "entry_close",
    "iv_pct",
    "hv_pct",
    "iv_hv_ratio",
    "signal_confidence",
    "option_worth_score",
    "final_rank_score",
    "sub_hit_lift",
    "sub_sample_size",
    "sub_oos",
    "sub_regime",
    "sub_clustering",
    "pred_opt_win_prob_pct",
    "pred_opt_med_ret_pct",
    "pred_opt_p10_ret_pct",
    "pred_opt_p90_ret_pct",
    "has_hk_options",
    "primary_structure",
    "contract_code",
    "long_code",
    "short_code",
    "dte",
    "strike_long",
    "strike_short",
    "entry_opt_price",
    "is_theoretical",
    "is_primary_trade",
    "matched_rule_count",
    "matched_rule_ids",
]


def annotate_trade_groups(picked_signals: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Group same-day (date, code, direction) triggers and select one primary trade per group."""
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for item in picked_signals:
        key = (str(item["date"]), str(item["code"]), str(item["rule"]["direction"]))
        groups.setdefault(key, []).append(item)

    primary_trades: list[dict[str, Any]] = []
    all_annotated: list[dict[str, Any]] = []

    for grp in groups.values():
        sorted_grp = sorted(
            grp,
            key=lambda x: (
                -float(x.get("final_rank_score", 0.0)),
                -float(x.get("signal_confidence", 0.0)),
                str(x["rule"]["rule_id"]),
            ),
        )
        matched_ids = [str(g["rule"]["rule_id"]) for g in sorted_grp]
        matched_rsi_periods = sorted({int(g["rule"]["rsi_n"]) for g in sorted_grp})
        matched_detail = [
            {
                "rule_id": str(g["rule"]["rule_id"]),
                "label_tc": str(g["rule"]["label_tc"]),
                "tier": str(g["rule"]["tier"]),
                "rsi_n": int(g["rule"]["rsi_n"]),
                "hit_2pct_rate_pct": float(g["rule"]["hit_2pct_rate_pct"]),
                "lift_pp": float(g["rule"]["lift_pp"]),
                "posterior_win_pct": float(g["rule"].get("posterior_win_pct", g["rule"].get("hist_opt_win_rate_pct", 55.0))),
                "mean_excess_c2c_10d_pct": round(float(g["rule"].get("mean_excess_c2c_10d", 0.0) or 0.0) * 100.0, 2),
                "signal_confidence": float(g.get("signal_confidence", 0.0)),
                "final_rank_score": float(g.get("final_rank_score", 0.0)),
            }
            for g in sorted_grp
        ]
        m_count = len(sorted_grp)
        for idx, orig in enumerate(sorted_grp):
            copy_item = dict(orig)
            copy_item["is_primary_trade"] = (idx == 0)
            copy_item["matched_rule_count"] = m_count
            copy_item["matched_rule_ids"] = matched_ids
            copy_item["matched_rsi_periods"] = matched_rsi_periods
            copy_item["matched_rules_detail"] = matched_detail
            all_annotated.append(copy_item)
            if idx == 0:
                primary_trades.append(copy_item)

    primary_trades.sort(
        key=lambda x: (
            -int(bool(x.get("has_hk_options", False))),
            -float(x.get("final_rank_score", 0.0)),
            -float(x.get("signal_confidence", 0.0)),
        )
    )
    return primary_trades, all_annotated


def _est_spread_pct(primary_struct: str, has_hk_options: bool) -> float:
    if not has_hk_options or primary_struct == "Stock_Only":
        return EST_SPREAD_STOCK_ONLY * 100.0
    if primary_struct == "Debit_Spread":
        return EST_SPREAD_DEBIT_SPREAD * 100.0
    return EST_SPREAD_SINGLE_LEG * 100.0


def _opt_val(s_px: float, k_l: float, k_s: float | None, T_rem: float, sig: float, is_call: bool) -> float:
    val = bsm_price(s_px, k_l, T_rem, RISK_FREE_R, DIV_YIELD_Q, sig, is_call)
    if k_s is not None:
        val = max(0.0, val - bsm_price(s_px, k_s, T_rem, RISK_FREE_R, DIV_YIELD_Q, sig, is_call))
    return float(val)


def _build_realized_iv_proxy_lookup(px_by_code: dict[str, pd.DataFrame]) -> dict[tuple[str, str], float]:
    """Compute per-(code, date) realized 20d HV * IV_HV_PROXY_MULT (clamped) from EOD closes."""
    lookup: dict[tuple[str, str], float] = {}
    for code, cdf in px_by_code.items():
        if len(cdf) < 25:
            continue
        closes = cdf["close"].to_numpy(dtype=np.float64)
        log_ret = np.full(len(closes), np.nan, dtype=np.float64)
        valid = (closes[:-1] > 0.0) & (closes[1:] > 0.0)
        log_ret[1:] = np.where(valid, np.log(closes[1:] / np.where(valid, closes[:-1], 1.0)), np.nan)
        hv20 = pd.Series(log_ret).rolling(20, min_periods=15).std().to_numpy(dtype=np.float64) * math.sqrt(252.0) * 100.0
        dates = cdf["date"].astype(str).tolist()
        for dt_str, hv_v in zip(dates, hv20):
            if np.isfinite(hv_v) and hv_v > 1.0:
                iv_p = min(IV_PROXY_MAX_PCT, max(IV_PROXY_MIN_PCT, float(hv_v) * IV_HV_PROXY_MULT))
                lookup[(code, dt_str)] = iv_p
    return lookup


def append_recommendations_log(picked_signals: list[dict[str, Any]], log_path: Path = RECOMMENDATIONS_LOG_PATH) -> int:
    """Append today's option-picked signals to recommendations_log.csv (deduplicated by rec_id)."""
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    if log_path.exists() and log_path.stat().st_size > 0:
        try:
            existing = pd.read_csv(log_path)
        except pd.errors.EmptyDataError:
            existing = pd.DataFrame(columns=LOG_COLUMNS)
    else:
        existing = pd.DataFrame(columns=LOG_COLUMNS)
    existing_ids = set(existing["rec_id"].astype(str).tolist()) if not existing.empty else set()
    _, annotated_signals = annotate_trade_groups(picked_signals)

    new_rows = []
    for item in annotated_signals:
        rule = item["rule"]
        cards = item.get("option_cards", [])
        primary = cards[0] if cards else None
        struct_key = primary["structure"] if primary else "Stock_Only"
        rec_id = f"{item['date']}|{item['code']}|{rule['rule_id']}|{struct_key}"
        if rec_id in existing_ids:
            continue

        cb = item.get("confidence_breakdown", {})
        scens = primary.get("scenarios_day10", []) if primary else []
        p10_opt = scens[0]["opt_return_pct"] if len(scens) >= 3 else 0.0
        med_opt = scens[1]["opt_return_pct"] if len(scens) >= 3 else 0.0
        p90_opt = scens[2]["opt_return_pct"] if len(scens) >= 3 else 0.0
        est_sp = _est_spread_pct(struct_key, bool(item.get("has_hk_options", False)))

        new_rows.append(
            {
                "rec_id": rec_id,
                "scan_date": item["date"],
                "code": item["code"],
                "stock_name": item["stock_name"],
                "rule_id": rule["rule_id"],
                "rule_label_tc": rule["label_tc"],
                "direction": rule["direction"],
                "tier": rule["tier"],
                "entry_close": float(item["close"]),
                "iv_pct": float(item.get("iv_pct", 35.0)),
                "hv_pct": float(item.get("hv_pct", 35.0)),
                "iv_hv_ratio": float(item.get("iv_hv_ratio", 1.0)),
                "signal_confidence": float(item["signal_confidence"]),
                "option_worth_score": float(item.get("best_option_worth_score", 0.0)),
                "final_rank_score": float(item.get("final_rank_score", 0.0)),
                "sub_hit_lift": float(cb.get("hit_lift", 0.0)),
                "sub_sample_size": float(cb.get("sample_size", 0.0)),
                "sub_oos": float(cb.get("oos_consistency", 0.0)),
                "sub_regime": float(cb.get("regime_match", 0.0)),
                "sub_clustering": float(cb.get("clustering", 0.0)),
                "pred_opt_win_prob_pct": float(rule.get("posterior_win_pct", rule.get("hist_opt_win_rate_pct", 60.0))),
                "pred_opt_med_ret_pct": round(float(med_opt) - est_sp, 2),
                "pred_opt_p10_ret_pct": round(float(p10_opt) - est_sp, 2),
                "pred_opt_p90_ret_pct": round(float(p90_opt) - est_sp, 2),
                "has_hk_options": bool(item.get("has_hk_options", False)),
                "primary_structure": struct_key,
                "contract_code": primary["contract_code"] if primary else "無期權",
                "long_code": primary.get("long_code") if primary else None,
                "short_code": primary.get("short_code") if primary else None,
                "dte": int(primary["dte"]) if primary else TARGET_DTE,
                "strike_long": float(primary["strike_long"]) if primary else float(item["close"]),
                "strike_short": float(primary["strike_short"]) if (primary and primary.get("strike_short")) else np.nan,
                "entry_opt_price": float(primary["mid_or_theo"]) if primary else float(item["close"]),
                "is_theoretical": bool(primary["is_theoretical"]) if primary else True,
                "is_primary_trade": bool(item.get("is_primary_trade", True)),
                "matched_rule_count": int(item.get("matched_rule_count", 1)),
                "matched_rule_ids": "|".join(item.get("matched_rule_ids", [rule["rule_id"]])),
            }
        )

    if new_rows:
        add_df = pd.DataFrame(new_rows, columns=LOG_COLUMNS)
        if not existing.empty:
            for col in LOG_COLUMNS:
                if col not in existing.columns:
                    existing[col] = np.nan
            out_df = pd.concat([existing[LOG_COLUMNS], add_df], ignore_index=True)
        else:
            out_df = add_df
        out_df.to_csv(log_path, index=False, encoding="utf-8-sig")
    elif not log_path.exists():
        pd.DataFrame(columns=LOG_COLUMNS).to_csv(log_path, index=False, encoding="utf-8-sig")

    return len(new_rows)


def evaluate_recommendations(
    log_path: Path = RECOMMENDATIONS_LOG_PATH,
    out_path: Path = EVALUATION_OUTCOMES_PATH,
    ohlcv_df: pd.DataFrame | None = None,
) -> dict[str, Any]:
    """Compare every logged recommendation against subsequent EOD OHLCV + realized-HV BSM reality."""
    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    empty_cols = LOG_COLUMNS + [
        "days_elapsed",
        "status",
        "exit_date",
        "exit_reason",
        "pricing_source",
        "actual_stk_ret_pct",
        "actual_opt_ret_gross_pct",
        "actual_opt_ret_net_pct",
        "actual_opt_win",
        "actual_mfe_pct",
        "actual_mae_pct",
        "brier_score",
        "opt_ret_error_pct",
    ]

    def _bucket_stats(df_sub: pd.DataFrame) -> dict[str, Any]:
        if df_sub.empty:
            return {
                "count": 0,
                "win_rate_pct": None,
                "mean_opt_net_ret_pct": None,
                "mean_brier_score": None,
            }
        return {
            "count": int(len(df_sub)),
            "win_rate_pct": round(float(df_sub["actual_opt_win"].mean() * 100.0), 1),
            "mean_opt_net_ret_pct": round(float(df_sub["actual_opt_ret_net_pct"].mean()), 2),
            "mean_brier_score": round(float(df_sub["brier_score"].mean()), 4),
        }

    empty_summary = {
        "total_logged": 0,
        "total_rule_triggers": 0,
        "open_count": 0,
        "closed_count": 0,
        "closed_rule_triggers": 0,
        "actual_win_rate_pct": None,
        "pred_win_rate_avg_pct": None,
        "actual_mean_opt_net_ret_pct": None,
        "pred_mean_opt_net_ret_pct": None,
        "mean_brier_score": None,
        "confluence_comparison": {
            "single_rule": _bucket_stats(pd.DataFrame()),
            "multi_rule": _bucket_stats(pd.DataFrame()),
        },
    }

    if not log_path.exists() or log_path.stat().st_size == 0:
        pd.DataFrame(columns=empty_cols).to_csv(out_path, index=False, encoding="utf-8-sig")
        return {"summary": empty_summary, "rows": []}

    try:
        rec_df = pd.read_csv(log_path)
    except pd.errors.EmptyDataError:
        rec_df = pd.DataFrame(columns=LOG_COLUMNS)

    if rec_df.empty:
        pd.DataFrame(columns=empty_cols).to_csv(out_path, index=False, encoding="utf-8-sig")
        return {"summary": empty_summary, "rows": []}

    # Reconcile same-day (scan_date, code, direction) trade groups across full log
    rec_df = rec_df.copy()
    rec_df["scan_date"] = rec_df["scan_date"].astype(str).str.slice(0, 10)
    rec_df["code"] = rec_df["code"].astype(str).str.strip()
    rec_df["direction"] = rec_df["direction"].astype(str).str.strip()
    rec_df["rule_id"] = rec_df["rule_id"].astype(str).str.strip()
    rec_df["_sort_rank"] = pd.to_numeric(rec_df.get("final_rank_score"), errors="coerce").fillna(0.0)
    rec_df["_sort_conf"] = pd.to_numeric(rec_df.get("signal_confidence"), errors="coerce").fillna(0.0)
    rec_df = rec_df.sort_values(
        ["scan_date", "code", "direction", "_sort_rank", "_sort_conf", "rule_id"],
        ascending=[True, True, True, False, False, True],
    ).reset_index(drop=True)

    grp_keys = ["scan_date", "code", "direction"]
    rec_df["is_primary_trade"] = ~rec_df.duplicated(subset=grp_keys, keep="first")
    grp_counts = rec_df.groupby(grp_keys)["rule_id"].transform("count").astype(int)
    grp_ids = rec_df.groupby(grp_keys)["rule_id"].transform(lambda s: "|".join(s.astype(str).tolist()))
    rec_df["matched_rule_count"] = grp_counts
    rec_df["matched_rule_ids"] = grp_ids
    rec_df = rec_df.drop(columns=["_sort_rank", "_sort_conf"])

    if ohlcv_df is None:
        ohlcv_df = pd.read_csv(OHLCV_PATH, compression="gzip")

    px = ohlcv_df.copy()
    px["code"] = px["code"].astype(str).str.strip()
    px["date"] = px["date"].astype(str).str.slice(0, 10)
    px_by_code = {c: g.sort_values("date").reset_index(drop=True) for c, g in px.groupby("code")}
    iv_lookup = _build_realized_iv_proxy_lookup(px_by_code)

    out_rows = []
    for _, rec in rec_df.iterrows():
        code = str(rec["code"])
        scan_dt = str(rec["scan_date"])
        is_call = (str(rec["direction"]) == "Low")
        s0 = float(rec["entry_close"])
        iv0 = float(rec["iv_pct"]) if pd.notna(rec["iv_pct"]) else 35.0
        dte0 = int(rec["dte"]) if pd.notna(rec["dte"]) else TARGET_DTE
        k_l = float(rec["strike_long"]) if pd.notna(rec["strike_long"]) else s0
        k_s = float(rec["strike_short"]) if pd.notna(rec["strike_short"]) else None
        p0 = float(rec["entry_opt_price"]) if pd.notna(rec["entry_opt_price"]) and float(rec["entry_opt_price"]) > 0 else 1.0
        has_opt = bool(rec["has_hk_options"])
        struct_key = str(rec.get("primary_structure", "Deep_ITM"))
        est_sp_pct = _est_spread_pct(struct_key, has_opt)
        pred_win_prob = float(rec.get("pred_opt_win_prob_pct", rec.get("pred_hit_prob_pct", 60.0)))

        cdf = px_by_code.get(code)
        if cdf is None:
            continue
        fwd = cdf[cdf["date"] > scan_dt].head(MAX_HOLD_DAYS).reset_index(drop=True)
        days_elapsed = len(fwd)

        if days_elapsed == 0:
            row_dict = rec.to_dict()
            row_dict.update(
                {
                    "days_elapsed": 0,
                    "status": "進行中 (Open)",
                    "exit_date": None,
                    "exit_reason": "尚無後續交易日",
                    "pricing_source": "未計價",
                    "actual_stk_ret_pct": 0.0,
                    "actual_opt_ret_gross_pct": 0.0,
                    "actual_opt_ret_net_pct": 0.0,
                    "actual_opt_win": np.nan,
                    "actual_mfe_pct": 0.0,
                    "actual_mae_pct": 0.0,
                    "brier_score": np.nan,
                    "opt_ret_error_pct": np.nan,
                }
            )
            out_rows.append(row_dict)
            continue

        best_fav = -999.0
        worst_adv = 999.0
        exit_idx = None
        exit_reason = None
        exit_stk_px = None
        exit_opt_gross = None

        last_iv = iv0
        t0_dt = pd.to_datetime(scan_dt)

        for k in range(days_elapsed):
            bar = fwd.iloc[k]
            b_dt = str(bar["date"])
            o_k = float(bar["open"])
            h_k = float(bar["high"])
            l_k = float(bar["low"])
            c_k = float(bar["close"])
            iv_k = iv_lookup.get((code, b_dt), last_iv)
            last_iv = iv_k

            fav_k = (h_k / s0 - 1.0) if is_call else (1.0 - l_k / s0)
            adv_k = (l_k / s0 - 1.0) if is_call else (1.0 - h_k / s0)
            best_fav = max(best_fav, fav_k)
            worst_adv = min(worst_adv, adv_k)

            cal_d = max(1, int((pd.to_datetime(b_dt) - t0_dt).days))
            T_k = max((dte0 - cal_d) / 365.0, 1.0 / 365.0)
            sig_k = max(iv_k, 5.0) / 100.0

            if has_opt:
                opt_open_ret = _opt_val(o_k, k_l, k_s, T_k, sig_k, is_call) / p0 - 1.0
                s_adv = l_k if is_call else h_k
                s_fav = h_k if is_call else l_k
                opt_adv_ret = _opt_val(s_adv, k_l, k_s, T_k, sig_k, is_call) / p0 - 1.0
                opt_fav_ret = _opt_val(s_fav, k_l, k_s, T_k, sig_k, is_call) / p0 - 1.0
                opt_close_ret = _opt_val(c_k, k_l, k_s, T_k, sig_k, is_call) / p0 - 1.0

                # 1. Gap-aware open check (SL before TP)
                if opt_open_ret <= OPTION_FLOOR_SL_PCT:
                    exit_idx = k
                    exit_reason = "期權-40%止損(跳空)"
                    exit_stk_px = o_k
                    exit_opt_gross = opt_open_ret * 100.0
                    break
                if opt_open_ret >= OPTION_TP_PCT:
                    exit_idx = k
                    exit_reason = "期權+50%止賺(跳空)"
                    exit_stk_px = o_k
                    exit_opt_gross = opt_open_ret * 100.0
                    break

                # 2. Pessimistic intra-bar check (SL before TP)
                if opt_adv_ret <= OPTION_FLOOR_SL_PCT:
                    exit_idx = k
                    exit_reason = "期權-40%硬止損"
                    exit_stk_px = s_adv
                    exit_opt_gross = OPTION_FLOOR_SL_PCT * 100.0
                    break
                if opt_fav_ret >= OPTION_TP_PCT:
                    exit_idx = k
                    exit_reason = "期權+50%止賺"
                    exit_stk_px = s_fav
                    exit_opt_gross = OPTION_TP_PCT * 100.0
                    break

                if k + 1 == MAX_HOLD_DAYS:
                    exit_idx = k
                    exit_reason = "10日時間止損"
                    exit_stk_px = c_k
                    exit_opt_gross = opt_close_ret * 100.0
                    break
            else:
                op_stk_ret = (o_k / s0 - 1.0) if is_call else (1.0 - o_k / s0)
                adv_stk_ret = (l_k / s0 - 1.0) if is_call else (1.0 - h_k / s0)
                fav_stk_ret = (h_k / s0 - 1.0) if is_call else (1.0 - l_k / s0)
                close_stk_ret = (c_k / s0 - 1.0) if is_call else (1.0 - c_k / s0)

                if op_stk_ret <= OPTION_FLOOR_SL_PCT:
                    exit_idx = k
                    exit_reason = "正股-40%硬止損"
                    exit_stk_px = o_k
                    exit_opt_gross = op_stk_ret * 100.0
                    break
                if op_stk_ret >= UNDERLYING_TP_PCT:
                    exit_idx = k
                    exit_reason = "正股+5%止賺"
                    exit_stk_px = o_k
                    exit_opt_gross = op_stk_ret * 100.0
                    break

                if adv_stk_ret <= OPTION_FLOOR_SL_PCT:
                    exit_idx = k
                    exit_reason = "正股-40%硬止損"
                    exit_stk_px = s0 * (1.0 + OPTION_FLOOR_SL_PCT) if is_call else s0 * (1.0 - OPTION_FLOOR_SL_PCT)
                    exit_opt_gross = OPTION_FLOOR_SL_PCT * 100.0
                    break
                if fav_stk_ret >= UNDERLYING_TP_PCT:
                    exit_idx = k
                    exit_reason = "正股+5%止賺"
                    exit_stk_px = s0 * (1.0 + UNDERLYING_TP_PCT) if is_call else s0 * (1.0 - UNDERLYING_TP_PCT)
                    exit_opt_gross = UNDERLYING_TP_PCT * 100.0
                    break

                if k + 1 == MAX_HOLD_DAYS:
                    exit_idx = k
                    exit_reason = "10日時間止損"
                    exit_stk_px = c_k
                    exit_opt_gross = close_stk_ret * 100.0
                    break

        if exit_idx is not None:
            status = "已結算 (Closed)"
            ex_dt = str(fwd.iloc[exit_idx]["date"])
            stk_ret = ((exit_stk_px / s0 - 1.0) if is_call else (1.0 - exit_stk_px / s0)) * 100.0
            gross_ret = float(exit_opt_gross)
            net_ret = gross_ret - est_sp_pct
            pricing_src = "EOD BSM扣價差" if has_opt else "正股扣印花稅"
            opt_win = 1 if net_ret > 0.0 else 0
            brier = ((pred_win_prob / 100.0) - float(opt_win)) ** 2
            ret_err = net_ret - float(rec["pred_opt_med_ret_pct"])
            hold_used = exit_idx + 1
        else:
            status = "進行中 (Open)"
            last_bar = fwd.iloc[-1]
            ex_dt = str(last_bar["date"])
            exit_reason = f"持有第 {days_elapsed}/{MAX_HOLD_DAYS} 日"
            c_last = float(last_bar["close"])
            cal_d = max(1, int((pd.to_datetime(ex_dt) - t0_dt).days))
            T_last = max((dte0 - cal_d) / 365.0, 1.0 / 365.0)
            sig_last = max(last_iv, 5.0) / 100.0
            stk_ret = ((c_last / s0 - 1.0) if is_call else (1.0 - c_last / s0)) * 100.0
            if has_opt:
                v_l = bsm_price(c_last, k_l, T_last, RISK_FREE_R, DIV_YIELD_Q, sig_last, is_call)
                if k_s is not None:
                    v_l = max(0.0, v_l - bsm_price(c_last, k_s, T_last, RISK_FREE_R, DIV_YIELD_Q, sig_last, is_call))
                gross_ret = (v_l / p0 - 1.0) * 100.0
                net_ret = gross_ret - est_sp_pct
                pricing_src = "EOD BSM扣價差"
            else:
                gross_ret = stk_ret
                net_ret = gross_ret - est_sp_pct
                pricing_src = "正股扣印花稅"
            opt_win = np.nan
            brier = np.nan
            ret_err = np.nan
            hold_used = days_elapsed

        row_dict = rec.to_dict()
        row_dict["pred_opt_win_prob_pct"] = pred_win_prob
        row_dict.update(
            {
                "days_elapsed": int(hold_used),
                "status": status,
                "exit_date": ex_dt,
                "exit_reason": exit_reason,
                "pricing_source": pricing_src,
                "actual_stk_ret_pct": round(stk_ret, 2),
                "actual_opt_ret_gross_pct": round(gross_ret, 2),
                "actual_opt_ret_net_pct": round(net_ret, 2),
                "actual_opt_win": opt_win,
                "actual_mfe_pct": round(best_fav * 100.0, 2),
                "actual_mae_pct": round(worst_adv * 100.0, 2),
                "brier_score": round(brier, 4) if pd.notna(brier) else np.nan,
                "opt_ret_error_pct": round(ret_err, 2) if pd.notna(ret_err) else np.nan,
            }
        )
        out_rows.append(row_dict)

    out_df = pd.DataFrame(out_rows)
    out_df.to_csv(out_path, index=False, encoding="utf-8-sig")

    trade_df = out_df[out_df["is_primary_trade"].astype(bool)].copy()
    closed_trades = trade_df[trade_df["status"] == "已結算 (Closed)"]
    closed_all_rules = out_df[out_df["status"] == "已結算 (Closed)"]
    single_closed = closed_trades[closed_trades["matched_rule_count"].astype(int) == 1]
    multi_closed = closed_trades[closed_trades["matched_rule_count"].astype(int) > 1]

    summary = {
        "total_logged": int(len(trade_df)),
        "total_rule_triggers": int(len(out_df)),
        "open_count": int((trade_df["status"] == "進行中 (Open)").sum()),
        "closed_count": int(len(closed_trades)),
        "closed_rule_triggers": int(len(closed_all_rules)),
        "actual_win_rate_pct": round(float(closed_trades["actual_opt_win"].mean() * 100.0), 1) if len(closed_trades) > 0 else None,
        "pred_win_rate_avg_pct": round(float(closed_trades["pred_opt_win_prob_pct"].mean()), 1) if len(closed_trades) > 0 else None,
        "actual_mean_opt_net_ret_pct": round(float(closed_trades["actual_opt_ret_net_pct"].mean()), 2) if len(closed_trades) > 0 else None,
        "pred_mean_opt_net_ret_pct": round(float(closed_trades["pred_opt_med_ret_pct"].mean()), 2) if len(closed_trades) > 0 else None,
        "mean_brier_score": round(float(closed_trades["brier_score"].mean()), 4) if len(closed_trades) > 0 else None,
        "confluence_comparison": {
            "single_rule": _bucket_stats(single_closed),
            "multi_rule": _bucket_stats(multi_closed),
        },
    }

    records = (
        trade_df.sort_values(["scan_date", "final_rank_score"], ascending=[False, False])
        .replace({np.nan: None})
        .to_dict(orient="records")
    )
    return {"summary": summary, "rows": records}
