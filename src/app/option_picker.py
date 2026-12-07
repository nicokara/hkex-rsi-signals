#!/usr/bin/env python3
"""Theoretical BSM HK option picker powered by Free EOD OHLCV & realized-HV IV proxy (zero Futu OpenD)."""

import math
import sys
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd

from .config import (
    DEFAULT_ALLOC_PCT,
    DEFAULT_CAPITAL_HKD,
    DEFAULT_IV_CRUSH_PTS,
    DELTA_ATM,
    DELTA_DEEP_ITM,
    DELTA_SPREAD_LONG,
    DELTA_SPREAD_SHORT,
    DIV_YIELD_Q,
    IV_HV_ADAPTIVE_THRESHOLD,
    IV_HV_PROXY_MULT,
    IV_PROXY_MAX_PCT,
    IV_PROXY_MIN_PCT,
    MAX_HOLD_DAYS,
    OPTION_FLOOR_SL_PCT,
    OPTION_TP_PCT,
    RISK_FREE_R,
    TARGET_DTE,
)

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

HKT = timezone(timedelta(hours=8))
INV_SQRT2 = 1.0 / math.sqrt(2.0)


def _format_exit_plan_tc(entry_opt_px: float) -> str:
    tp_px = entry_opt_px * (1.0 + OPTION_TP_PCT)
    sl_px = max(0.0, entry_opt_px * (1.0 + OPTION_FLOOR_SL_PCT))
    return (
        f"期權 +{int(round(OPTION_TP_PCT * 100))}% 止賺（目標 HK${tp_px:.3f}）、"
        f"-{int(round(abs(OPTION_FLOOR_SL_PCT) * 100))}% 止蝕（止蝕 HK${sl_px:.3f}），"
        f"或滿 {MAX_HOLD_DAYS} 個交易日平倉"
    )


def norm_cdf(x: float) -> float:
    return 0.5 * (1.0 + math.erf(x * INV_SQRT2))


def bsm_price(S: float, K: float, T: float, r: float, q: float, sigma: float, is_call: bool) -> float:
    if T <= 1e-6 or sigma <= 1e-6:
        return max(S - K, 0.0) if is_call else max(K - S, 0.0)
    sqT = math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * sqT)
    d2 = d1 - sigma * sqT
    disc_q = math.exp(-q * T)
    disc_r = math.exp(-r * T)
    if is_call:
        return S * disc_q * norm_cdf(d1) - K * disc_r * norm_cdf(d2)
    return K * disc_r * norm_cdf(-d2) - S * disc_q * norm_cdf(-d1)


def bsm_delta(S: float, K: float, T: float, r: float, q: float, sigma: float, is_call: bool) -> float:
    if T <= 1e-6 or sigma <= 1e-6:
        if is_call:
            return 1.0 if S > K else 0.0
        return -1.0 if S < K else 0.0
    sqT = math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * sqT)
    disc_q = math.exp(-q * T)
    if is_call:
        return disc_q * norm_cdf(d1)
    return disc_q * (norm_cdf(d1) - 1.0)


def bsm_theta_per_day(S: float, K: float, T: float, r: float, q: float, sigma: float, is_call: bool) -> float:
    if T <= 1e-6 or sigma <= 1e-6:
        return 0.0
    sqT = math.sqrt(T)
    d1 = (math.log(S / K) + (r - q + 0.5 * sigma * sigma) * T) / (sigma * sqT)
    d2 = d1 - sigma * sqT
    pdf_d1 = math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    disc_q = math.exp(-q * T)
    disc_r = math.exp(-r * T)
    term1 = -(S * disc_q * pdf_d1 * sigma) / (2.0 * sqT)
    if is_call:
        annual = term1 - r * K * disc_r * norm_cdf(d2) + q * S * disc_q * norm_cdf(d1)
    else:
        annual = term1 + r * K * disc_r * norm_cdf(-d2) - q * S * disc_q * norm_cdf(-d1)
    return annual / 365.0


def find_strike_for_delta(S: float, T: float, r: float, q: float, sigma: float, target_abs_delta: float, is_call: bool) -> float:
    lo = 0.30 * S
    hi = 2.50 * S
    for _ in range(45):
        mid = 0.5 * (lo + hi)
        ad = abs(bsm_delta(S, mid, T, r, q, sigma, is_call))
        if is_call:
            if ad > target_abs_delta:
                lo = mid
            else:
                hi = mid
        else:
            if ad < target_abs_delta:
                lo = mid
            else:
                hi = mid
    return 0.5 * (lo + hi)


def _compute_scenarios(
    S: float,
    T0: float,
    iv0: float,
    rule: dict[str, Any],
    is_call: bool,
    k_long: float,
    k_short: float | None,
    entry_price: float,
) -> list[dict[str, Any]]:
    """Compute Day-10 BSM scenario P&L under historical P10 / Median / P90 moves + expected IV crush."""
    iv_crush = float(rule.get("expected_iv_crush_pts", DEFAULT_IV_CRUSH_PTS))
    sig_end = max(0.05, (iv0 + iv_crush) / 100.0)
    T_end = max(T0 - (14.0 / 365.0), 1.0 / 365.0)

    q10 = float(rule.get("p10_c2c_10d", -0.06))
    q50 = float(rule.get("p50_c2c_10d", 0.0))
    q90 = float(rule.get("p90_c2c_10d", 0.06))

    if is_call:
        scen_defs = [
            ("悲觀 (P10)", q10),
            ("中位 (P50)", q50),
            ("樂觀 (P90)", q90),
        ]
    else:
        scen_defs = [
            ("悲觀 (P90升)", q90),
            ("中位 (P50)", q50),
            ("樂觀 (P10跌)", q10),
        ]

    out = []
    for label, stk_ret in scen_defs:
        s_end = S * (1.0 + stk_ret)
        val_end = bsm_price(s_end, k_long, T_end, RISK_FREE_R, DIV_YIELD_Q, sig_end, is_call)
        if k_short is not None:
            val_end -= bsm_price(s_end, k_short, T_end, RISK_FREE_R, DIV_YIELD_Q, sig_end, is_call)
            val_end = max(0.0, val_end)
        opt_ret = (val_end / entry_price - 1.0) if entry_price > 1e-6 else 0.0
        out.append(
            {
                "label": label,
                "stock_move_pct": round(stk_ret * 100.0, 2),
                "opt_price_day10": round(val_end, 3),
                "opt_return_pct": round(opt_ret * 100.0, 1),
            }
        )
    return out


def _score_option_card(
    typical_ret_pct: float,
    iv_hv: float,
    eff_lev: float,
    theta_pct_day: float,
    is_primary_adaptive: bool,
) -> float:
    # 1. Expected scenario return after estimated 2% spread (40 pts)
    net_typical = typical_ret_pct - 2.0
    ret_sub = max(0.0, min(1.0, (net_typical + 5.0) / 25.0))
    sc_ret = 40.0 * ret_sub

    # 2. IV/HV cheapness (25 pts)
    iv_sub = max(0.0, min(1.0, (1.45 - iv_hv) / 0.45))
    sc_iv = 25.0 * iv_sub

    # 3. Theoretical EOD placeholder liquidity score (20 pts max -> 8 pts baseline)
    sc_liq = 8.0

    # 4. Leverage & Theta efficiency (15 pts)
    lev_sub = 1.0 if 2.8 <= eff_lev <= 6.5 else (0.7 if eff_lev >= 2.0 else 0.4)
    theta_sub = max(0.0, min(1.0, 1.0 - abs(theta_pct_day) / 2.0))
    sc_eff = 15.0 * (0.65 * lev_sub + 0.35 * theta_sub)

    bonus = 3.0 if is_primary_adaptive else 0.0
    return round(min(100.0, sc_ret + sc_iv + sc_liq + sc_eff + bonus), 1)


def _build_eod_cards(
    signal_item: dict[str, Any],
    iv0: float,
    hv0: float,
    iv_hv: float,
    is_call: bool,
    quote_status: str,
) -> list[dict[str, Any]]:
    """Build theoretical BSM option cards from EOD spot + realized-HV proxy."""
    S = float(signal_item["close"])
    T0 = TARGET_DTE / 365.0
    sig0 = iv0 / 100.0
    rule = signal_item["rule"]
    opt_side = "CALL" if is_call else "PUT"

    k_itm = find_strike_for_delta(S, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, DELTA_DEEP_ITM, is_call)
    k_atm = find_strike_for_delta(S, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, DELTA_ATM, is_call)
    k_sp_l = find_strike_for_delta(S, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, DELTA_SPREAD_LONG, is_call)
    k_sp_s = find_strike_for_delta(S, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, DELTA_SPREAD_SHORT, is_call)

    primary_struct = "Deep_ITM" if iv_hv <= IV_HV_ADAPTIVE_THRESHOLD else "Debit_Spread"
    spread_lbl = "牛市跨價組合" if is_call else "熊市跨價組合"
    specs = [
        ("Deep_ITM", f"深度價內長倉 ({opt_side} ~0.70Δ)", k_itm, None),
        ("Debit_Spread", f"{spread_lbl} ({opt_side} 0.65Δ/0.30Δ)", k_sp_l, k_sp_s),
        ("ATM_Option", f"等價進取長倉 ({opt_side} ~0.50Δ)", k_atm, None),
    ]

    cards = []
    lot_size = 500
    for struct_key, struct_tc, k_l, k_s in specs:
        p_theo = bsm_price(S, k_l, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, is_call)
        th_day = bsm_theta_per_day(S, k_l, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, is_call)
        if k_s is not None:
            p_theo = max(0.01, p_theo - bsm_price(S, k_s, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, is_call))
            th_day -= bsm_theta_per_day(S, k_s, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, is_call)
            d_eff = abs(
                bsm_delta(S, k_l, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, is_call)
                - bsm_delta(S, k_s, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, is_call)
            )
            be = (k_l + p_theo) if is_call else (k_l - p_theo)
        else:
            d_eff = abs(bsm_delta(S, k_l, T0, RISK_FREE_R, DIV_YIELD_Q, sig0, is_call))
            be = (k_l + p_theo) if is_call else (k_l - p_theo)

        eff_lev = (d_eff * S / p_theo) if p_theo > 1e-6 else 0.0
        theta_pct = (th_day / p_theo * 100.0) if p_theo > 1e-6 else 0.0
        scenarios = _compute_scenarios(S, T0, iv0, rule, is_call, k_l, k_s, p_theo)
        med_ret = scenarios[1]["opt_return_pct"]
        is_primary = (struct_key == primary_struct)
        worth = _score_option_card(med_ret, iv_hv, eff_lev, theta_pct, is_primary)
        prem_lot = p_theo * lot_size
        budget = DEFAULT_CAPITAL_HKD * (DEFAULT_ALLOC_PCT / 100.0)
        rec_lots = max(1, int(budget // max(prem_lot, 1.0))) if prem_lot > 0 else 1

        cards.append(
            {
                "structure": struct_key,
                "structure_tc": struct_tc,
                "is_adaptive_primary": is_primary,
                "contract_code": f"理論 {signal_item['code']} {opt_side} {k_l:.2f}" + (f" / -{k_s:.2f}" if k_s else ""),
                "long_code": None,
                "short_code": None,
                "expiry": f"~{TARGET_DTE}日 (理論)",
                "dte": TARGET_DTE,
                "strike_long": round(k_l, 2),
                "strike_short": round(k_s, 2) if k_s else None,
                "delta": round(d_eff, 3),
                "iv_pct": round(iv0, 2),
                "hv_pct": round(hv0, 2),
                "iv_hv_ratio": round(iv_hv, 3),
                "bid": None,
                "ask": None,
                "mid_or_theo": round(p_theo, 3),
                "is_theoretical": True,
                "spread_pct": None,
                "open_interest": None,
                "volume": None,
                "lot_size": lot_size,
                "premium_per_lot_hkd": round(prem_lot, 0),
                "suggested_lots": rec_lots,
                "eff_leverage": round(eff_lev, 2),
                "breakeven": round(be, 2),
                "theta_per_day_pct": round(theta_pct, 3),
                "tradeable": False,
                "quote_status": quote_status,
                "scenarios_day10": scenarios,
                "option_worth_score": worth,
                "exit_plan_tc": _format_exit_plan_tc(p_theo),
            }
        )
    return cards


def pick_options_for_signals(
    scored_signals: list[dict[str, Any]],
    dataset_ctx: dict[str, Any],
) -> list[dict[str, Any]]:
    """Attach HKEX optionability, realized-HV IV proxy, theoretical BSM option cards, and Final Rank."""
    if not scored_signals:
        return []

    opt_uni_df = dataset_ctx.get("optionable_df", pd.DataFrame())
    opt_rank_map: dict[str, int] = {}
    if not opt_uni_df.empty:
        for _, r in opt_uni_df.iterrows():
            opt_rank_map[str(r["code"])] = int(r["option_vol_rank"])

    quote_ts = datetime.now(HKT).strftime("%Y-%m-%d %H:%M HKT")
    enriched_list: list[dict[str, Any]] = []

    for item in scored_signals:
        code = item["code"]
        has_opt = code in opt_rank_map
        opt_rank = opt_rank_map.get(code)
        rule = item["rule"]
        is_call = (rule["direction"] == "Low")

        hv_raw = float(item["hv_20d_ann"]) if item.get("hv_20d_ann") else 35.0
        hv0 = max(5.0, hv_raw)
        iv0 = min(IV_PROXY_MAX_PCT, max(IV_PROXY_MIN_PCT, hv0 * IV_HV_PROXY_MULT))
        iv_hv = iv0 / hv0

        out_item = dict(item)
        out_item["has_hk_options"] = has_opt
        out_item["option_vol_rank"] = opt_rank
        out_item["iv_pct"] = round(iv0, 2)
        out_item["hv_pct"] = round(hv0, 2)
        out_item["iv_hv_ratio"] = round(iv_hv, 3)

        if not has_opt:
            out_item["adaptive_recommendation_tc"] = "無上市股票期權（僅作正股觀察）"
            out_item["option_cards"] = []
            out_item["best_option_worth_score"] = 0.0
            out_item["final_rank_score"] = round(0.55 * item["signal_confidence"], 1)
            enriched_list.append(out_item)
            continue

        spread_lbl = "牛市跨價組合" if is_call else "熊市跨價組合"
        adaptive_tc = (
            f"估算 IV = 20日 HV × {IV_HV_PROXY_MULT:.2f}（IV/HV={iv_hv:.2f} ≤ {IV_HV_ADAPTIVE_THRESHOLD}）→ 建議「深度價內長倉 (~0.70Δ)」"
            if iv_hv <= IV_HV_ADAPTIVE_THRESHOLD
            else f"估算 IV = 20日 HV × {IV_HV_PROXY_MULT:.2f}（IV/HV={iv_hv:.2f} > {IV_HV_ADAPTIVE_THRESHOLD}）→ 建議「{spread_lbl} (0.65Δ/0.30Δ)」"
        )
        out_item["adaptive_recommendation_tc"] = adaptive_tc

        q_msg = f"BSM 收市估算 (HV×{IV_HV_PROXY_MULT:.2f}・無即時盤口) [{quote_ts}]"
        cards = _build_eod_cards(item, iv0, hv0, iv_hv, is_call, q_msg)
        cards.sort(key=lambda c: (not c["is_adaptive_primary"], -c["option_worth_score"]))
        best_worth = max(c["option_worth_score"] for c in cards)
        final_rank = round(0.55 * item["signal_confidence"] + 0.45 * best_worth, 1)

        out_item["option_cards"] = cards
        out_item["best_option_worth_score"] = best_worth
        out_item["final_rank_score"] = final_rank
        enriched_list.append(out_item)

    enriched_list.sort(key=lambda x: (-int(x["has_hk_options"]), -x["final_rank_score"], -x["signal_confidence"]))
    return enriched_list
