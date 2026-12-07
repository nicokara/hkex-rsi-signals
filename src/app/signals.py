#!/usr/bin/env python3
"""Shared Wilder RSI, persistence, trigger, and near-trigger detection engine."""

import math
import sys
from typing import Any

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from .config import BENCHMARK_CODE, HORIZONS, RELAXED_RULES, RSI_PERIODS, STRICT_P, THRESHOLDS

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass


def parse_threshold_pair(thr_pair: str) -> tuple[float, float]:
    hi_s, lo_s = str(thr_pair).split("/")
    return float(hi_s), float(lo_s)


def compute_wilder_rsi(close: np.ndarray, period: int) -> np.ndarray:
    """Exact Wilder's RSI with recursive smoothing (alpha = 1 / period)."""
    n = len(close)
    rsi = np.full(n, np.nan, dtype=np.float64)
    if n <= period:
        return rsi

    deltas = np.diff(close)
    gains = np.where(deltas > 0.0, deltas, 0.0)
    losses = np.where(deltas < 0.0, -deltas, 0.0)

    avg_gain = float(np.mean(gains[:period]))
    avg_loss = float(np.mean(losses[:period]))

    def calc_rsi(ag: float, al: float) -> float:
        if al == 0.0 and ag == 0.0:
            return 50.0
        if al == 0.0:
            return 100.0
        rs = ag / al
        return 100.0 - (100.0 / (1.0 + rs))

    rsi[period] = calc_rsi(avg_gain, avg_loss)

    for t in range(period + 1, n):
        d_idx = t - 1
        avg_gain = (avg_gain * (period - 1) + float(gains[d_idx])) / period
        avg_loss = (avg_loss * (period - 1) + float(losses[d_idx])) / period
        rsi[t] = calc_rsi(avg_gain, avg_loss)

    return rsi


def compute_benchmark_returns(bench_df: pd.DataFrame) -> pd.DataFrame:
    """Compute HSI benchmark forward close-to-close returns indexed by date."""
    bdf = bench_df.sort_values("date").reset_index(drop=True).copy()
    close = bdf["close"].to_numpy(dtype=np.float64)
    dates_dt = pd.to_datetime(bdf["date"])
    n = len(bdf)

    out = pd.DataFrame({"date": bdf["date"]})
    for h in HORIZONS:
        ret = np.full(n, np.nan, dtype=np.float64)
        if n > h:
            gap_days = (dates_dt.iloc[h:].to_numpy() - dates_dt.iloc[:-h].to_numpy()).astype("timedelta64[D]").astype(int)
            raw = close[h:] / close[:-h] - 1.0
            valid = (close[:-h] > 0) & (gap_days <= h * 4 + 15)
            ret[:-h] = np.where(valid, raw, np.nan)
        out[f"hsi_ret_c2c_{h}d"] = ret
    return out


def compute_stock_features(df_stock: pd.DataFrame, hsi_df: pd.DataFrame | None = None) -> pd.DataFrame:
    """Compute RSI(3,6,9,14), 200-DMA, 20d vol, forward returns, MAE/MFE for one stock."""
    df = df_stock.sort_values("date").reset_index(drop=True).copy()
    close = df["close"].to_numpy(dtype=np.float64)
    open_p = df["open"].to_numpy(dtype=np.float64)
    high = df["high"].to_numpy(dtype=np.float64)
    low = df["low"].to_numpy(dtype=np.float64)
    dates_dt = pd.to_datetime(df["date"])
    n = len(df)

    for p in RSI_PERIODS:
        df[f"rsi_{p}"] = compute_wilder_rsi(close, p)

    close_s = pd.Series(close, dtype="float64")
    sma_200 = close_s.rolling(window=200, min_periods=200).mean().to_numpy(dtype=np.float64)
    daily_ret = close_s.pct_change()
    vol_20d = daily_ret.rolling(window=20, min_periods=20).std(ddof=1).to_numpy(dtype=np.float64)

    regime = np.where(
        np.isnan(sma_200),
        "Unknown",
        np.where(close > sma_200, "Above_200DMA", "Below_200DMA"),
    )
    df["sma_200"] = sma_200
    df["vol_20d"] = vol_20d
    df["hv_20d_ann"] = vol_20d * math.sqrt(252.0) * 100.0
    df["trend_regime"] = regime

    if hsi_df is not None and not hsi_df.empty:
        df = df.merge(hsi_df, on="date", how="left")
    else:
        for h in HORIZONS:
            df[f"hsi_ret_c2c_{h}d"] = np.nan

    for h in HORIZONS:
        ret_c2c = np.full(n, np.nan, dtype=np.float64)
        ret_o2c = np.full(n, np.nan, dtype=np.float64)
        mae = np.full(n, np.nan, dtype=np.float64)
        mfe = np.full(n, np.nan, dtype=np.float64)

        if n > h:
            gap_days = (dates_dt.iloc[h:].to_numpy() - dates_dt.iloc[:-h].to_numpy()).astype("timedelta64[D]").astype(int)
            valid_c2c = (close[:-h] > 0) & (gap_days <= h * 4 + 15)
            raw_c2c = close[h:] / close[:-h] - 1.0
            ret_c2c[:-h] = np.where(valid_c2c, raw_c2c, np.nan)

            if h >= 1:
                next_open = open_p[1 : n - h + 1]
                valid_o2c = valid_c2c & (next_open > 0)
                with np.errstate(divide="ignore", invalid="ignore"):
                    raw_o2c = np.where(next_open > 0, close[h:] / next_open - 1.0, np.nan)
                ret_o2c[:-h] = np.where(valid_o2c, raw_o2c, np.nan)

                win_low = sliding_window_view(low[1:], h).min(axis=1)
                win_high = sliding_window_view(high[1:], h).max(axis=1)
                mae[:-h] = np.where(valid_c2c, win_low / close[:-h] - 1.0, np.nan)
                mfe[:-h] = np.where(valid_c2c, win_high / close[:-h] - 1.0, np.nan)

        hsi_col = df[f"hsi_ret_c2c_{h}d"].to_numpy(dtype=np.float64)
        ex_hsi = ret_c2c - hsi_col
        scale = vol_20d * math.sqrt(h)
        with np.errstate(divide="ignore", invalid="ignore"):
            z_c2c = np.where((vol_20d > 0) & np.isfinite(vol_20d), ret_c2c / scale, np.nan)

        df[f"ret_c2c_{h}d"] = ret_c2c
        df[f"ret_o2c_{h}d"] = ret_o2c
        df[f"ex_hsi_c2c_{h}d"] = ex_hsi
        df[f"z_c2c_{h}d"] = z_c2c
        df[f"mae_{h}d"] = mae
        df[f"mfe_{h}d"] = mfe

    return df


def compute_zone_masks_and_streaks(rsi: np.ndarray, hi: float, lo: float) -> dict[str, dict[str, Any]]:
    """Compute zone masks, strict streaks, and relaxed episodes for both High and Low."""
    n = len(rsi)
    rsi_valid = np.isfinite(rsi)
    out: dict[str, dict[str, Any]] = {}

    for direction, zone_mask in (
        ("High", rsi_valid & (rsi >= hi)),
        ("Low", rsi_valid & (rsi <= lo)),
    ):
        streak = np.zeros(n, dtype=np.int32)
        cnt = 0
        for t in range(n):
            if zone_mask[t]:
                cnt += 1
            else:
                cnt = 0
            streak[t] = cnt

        prev_streak = np.empty(n, dtype=np.int32)
        prev_streak[0] = 0
        prev_streak[1:] = streak[:-1]

        strict_info = {}
        for p in STRICT_P:
            p_label = f"strict_{p}d"
            strict_info[p_label] = {
                "in_streak": streak == p,
                "exit": (~zone_mask) & (prev_streak >= p),
            }

        relaxed_info = {}
        zone_int = zone_mask.astype(np.int32)
        for r_label, k_req, m_win in RELAXED_RULES:
            roll_cnt = pd.Series(zone_int).rolling(window=m_win, min_periods=m_win).sum().fillna(0).to_numpy(dtype=np.int32)
            relaxed_active = roll_cnt >= k_req
            prev_relaxed = np.empty(n, dtype=bool)
            prev_relaxed[0] = False
            prev_relaxed[1:] = relaxed_active[:-1]

            in_streak_mask = zone_mask & relaxed_active & (~prev_relaxed)
            exit_mask = np.zeros(n, dtype=bool)
            in_episode_arr = np.zeros(n, dtype=bool)

            in_episode = False
            exit_fired = False
            for t in range(n):
                prev_in_zone = zone_mask[t - 1] if t > 0 else False
                if not relaxed_active[t]:
                    if in_episode and (not exit_fired) and (not zone_mask[t]) and prev_in_zone:
                        exit_mask[t] = True
                    in_episode = False
                    exit_fired = False
                else:
                    if zone_mask[t]:
                        if not in_episode:
                            in_episode = True
                            exit_fired = False
                    else:
                        if in_episode and (not exit_fired) and prev_in_zone:
                            exit_mask[t] = True
                            exit_fired = True
                in_episode_arr[t] = in_episode

            relaxed_info[r_label] = {
                "in_streak": in_streak_mask,
                "exit": exit_mask,
                "relaxed_active": relaxed_active,
                "in_episode": in_episode_arr,
                "k_req": k_req,
                "m_win": m_win,
            }

        out[direction] = {
            "zone_mask": zone_mask,
            "streak": streak,
            "prev_streak": prev_streak,
            "strict": strict_info,
            "relaxed": relaxed_info,
        }
    return out


def extract_events_for_stock(df: pd.DataFrame, study_start: str, oos_start: str, meta_info: dict) -> list[pd.DataFrame]:
    """Extract all strict & relaxed, in_streak & exit events for one stock (parity with src/run_study.py)."""
    dates = df["date"].to_numpy()
    valid_window = (dates >= study_start) & np.isfinite(df["ret_c2c_1d"].to_numpy(dtype=np.float64))
    if not np.any(valid_window):
        return []

    ret_cols = []
    for h in HORIZONS:
        ret_cols.extend(
            [
                f"ret_c2c_{h}d",
                f"ret_o2c_{h}d",
                f"ex_hsi_c2c_{h}d",
                f"z_c2c_{h}d",
                f"mae_{h}d",
                f"mfe_{h}d",
            ]
        )

    base_cols = ["code", "date", "close", "trend_regime"] + ret_cols
    event_frames: list[pd.DataFrame] = []

    def emit(idx_arr: np.ndarray, rsi_n: int, direction: str, thr_pair: str, persistence: str, trigger: str, rsi_vals: np.ndarray) -> None:
        if len(idx_arr) == 0:
            return
        sub = df.iloc[idx_arr][base_cols].copy()
        sub["rsi_n"] = rsi_n
        sub["direction"] = direction
        sub["threshold_pair"] = thr_pair
        sub["persistence"] = persistence
        sub["trigger"] = trigger
        sub["rsi_value"] = rsi_vals[idx_arr]
        sub["in_hsi"] = bool(meta_info["in_hsi"])
        sub["in_hscei"] = bool(meta_info["in_hscei"])
        sub["in_hstech"] = bool(meta_info["in_hstech"])
        sub["segment"] = meta_info["segment"]
        sub["is_oos"] = sub["date"] >= oos_start
        event_frames.append(sub)

    for rsi_n in RSI_PERIODS:
        rsi = df[f"rsi_{rsi_n}"].to_numpy(dtype=np.float64)
        for hi, lo in THRESHOLDS:
            thr_pair = f"{hi}/{lo}"
            states = compute_zone_masks_and_streaks(rsi, float(hi), float(lo))
            for direction in ("High", "Low"):
                st = states[direction]
                for p in STRICT_P:
                    p_label = f"strict_{p}d"
                    emit(np.flatnonzero(valid_window & st["strict"][p_label]["in_streak"]), rsi_n, direction, thr_pair, p_label, "in_streak", rsi)
                    emit(np.flatnonzero(valid_window & st["strict"][p_label]["exit"]), rsi_n, direction, thr_pair, p_label, "exit", rsi)
                for r_label, _, _ in RELAXED_RULES:
                    emit(np.flatnonzero(valid_window & st["relaxed"][r_label]["in_streak"]), rsi_n, direction, thr_pair, r_label, "in_streak", rsi)
                    emit(np.flatnonzero(valid_window & st["relaxed"][r_label]["exit"]), rsi_n, direction, thr_pair, r_label, "exit", rsi)

    return event_frames


def scan_as_of_date(
    ohlcv_df: pd.DataFrame,
    universe_df: pd.DataFrame,
    rules: list[dict[str, Any]],
    as_of_date: str | None = None,
    chart_bars: int = 120,
) -> dict[str, Any]:
    """Compute indicators up to `as_of_date` and detect fired rules + near-trigger watchlist."""
    df_all = ohlcv_df.copy()
    df_all["code"] = df_all["code"].astype(str).str.strip()
    df_all["date"] = df_all["date"].astype(str).str.slice(0, 10)
    if as_of_date:
        df_all = df_all[df_all["date"] <= as_of_date].copy()

    bench_df = df_all[df_all["code"] == BENCHMARK_CODE].sort_values("date").reset_index(drop=True)
    if bench_df.empty:
        raise RuntimeError(f"Benchmark {BENCHMARK_CODE} missing in OHLCV data")
    latest_date = str(bench_df["date"].iloc[-1])

    bench_feat = compute_stock_features(bench_df, None)
    bench_row = bench_feat.iloc[-1]
    hsi_context = {
        "date": latest_date,
        "close": float(bench_row["close"]),
        "sma_200": float(bench_row["sma_200"]) if np.isfinite(bench_row["sma_200"]) else None,
        "trend_regime": str(bench_row["trend_regime"]),
        "rsi_14": float(bench_row["rsi_14"]) if np.isfinite(bench_row["rsi_14"]) else None,
    }

    # Index active rules by (rsi_n, threshold_pair) so we only compute states once per stock
    rules_by_combo: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for r in rules:
        if r.get("lifecycle_status") == "retired":
            continue
        key = (int(r["rsi_n"]), str(r["threshold_pair"]))
        rules_by_combo.setdefault(key, []).append(r)

    uni_inc = universe_df[universe_df["included"]].copy()
    uni_map = uni_inc.set_index("code").to_dict(orient="index")

    fired_items: list[dict[str, Any]] = []
    watchlist_items: list[dict[str, Any]] = []
    stock_series_map: dict[str, list[dict[str, Any]]] = {}
    recent_10d_hits: list[dict[str, Any]] = []
    latest_rsi_snapshot: list[dict[str, Any]] = []

    stock_codes = sorted(uni_inc["code"].astype(str).tolist())
    for code in stock_codes:
        df_s = df_all[df_all["code"] == code].sort_values("date").reset_index(drop=True)
        if df_s.empty or len(df_s) < 30:
            continue
        stock_last_date = str(df_s["date"].iloc[-1])
        # Only scan stocks that actually traded on latest_date (not suspended)
        is_latest_bar = (stock_last_date == latest_date)
        feat = compute_stock_features(df_s, None)
        t_idx = len(feat) - 1
        last_row = feat.iloc[t_idx]
        meta = uni_map[code]

        # Precompute zone/streak state per (rsi_n, threshold_pair)
        state_cache: dict[tuple[int, str], dict[str, Any]] = {}
        for (rsi_n, thr_pair) in rules_by_combo:
            rsi_arr = feat[f"rsi_{rsi_n}"].to_numpy(dtype=np.float64)
            hi, lo = parse_threshold_pair(thr_pair)
            state_cache[(rsi_n, thr_pair)] = compute_zone_masks_and_streaks(rsi_arr, hi, lo)

        stock_fired = False
        stock_watched = False

        if is_latest_bar:
            latest_rsi_snapshot.append(
                {
                    "code": code,
                    "stock_name": str(meta["stock_name"]),
                    "segment": str(meta["segment"]),
                    "close": float(last_row["close"]),
                    "rsi_6": round(float(last_row["rsi_6"]), 2) if np.isfinite(last_row["rsi_6"]) else None,
                    "rsi_9": round(float(last_row["rsi_9"]), 2) if np.isfinite(last_row["rsi_9"]) else None,
                    "rsi_14": round(float(last_row["rsi_14"]), 2) if np.isfinite(last_row["rsi_14"]) else None,
                    "trend_regime": str(last_row["trend_regime"]),
                }
            )

        for (rsi_n, thr_pair), combo_rules in rules_by_combo.items():
            states = state_cache[(rsi_n, thr_pair)]
            rsi_arr = feat[f"rsi_{rsi_n}"].to_numpy(dtype=np.float64)
            rsi_t = float(rsi_arr[t_idx]) if np.isfinite(rsi_arr[t_idx]) else None
            hi, lo = parse_threshold_pair(thr_pair)

            for rule in combo_rules:
                direction = str(rule["direction"])
                pers = str(rule["persistence"])
                trig = str(rule["trigger"])
                st = states[direction]

                if pers.startswith("strict_"):
                    mask = st["strict"][pers][trig]
                else:
                    mask = st["relaxed"][pers][trig]

                if is_latest_bar and bool(mask[t_idx]):
                    stock_fired = True
                    fired_items.append(
                        {
                            "code": code,
                            "stock_name": str(meta["stock_name"]),
                            "date": latest_date,
                            "close": float(last_row["close"]),
                            "sma_200": float(last_row["sma_200"]) if np.isfinite(last_row["sma_200"]) else None,
                            "hv_20d_ann": float(last_row["hv_20d_ann"]) if np.isfinite(last_row["hv_20d_ann"]) else None,
                            "trend_regime": str(last_row["trend_regime"]),
                            "segment": str(meta["segment"]),
                            "in_hsi": bool(meta["in_hsi"]),
                            "in_hscei": bool(meta["in_hscei"]),
                            "in_hstech": bool(meta["in_hstech"]),
                            "rsi_value": rsi_t,
                            "streak_days": int(st["streak"][t_idx]),
                            "rule": rule,
                        }
                    )
                elif is_latest_bar:
                    # Near-trigger check (1 step away)
                    near_reason = None
                    if trig == "in_streak":
                        if pers.startswith("strict_"):
                            p_req = int(pers.replace("strict_", "").replace("d", ""))
                            if p_req >= 2 and int(st["streak"][t_idx]) == (p_req - 1):
                                thr_target = hi if direction == "High" else lo
                                cmp_txt = f"≥{int(thr_target)}" if direction == "High" else f"≤{int(thr_target)}"
                                near_reason = f"已連續 {p_req - 1}/{p_req} 日在區內，明日 RSI-{rsi_n} 維持 {cmp_txt} 即觸發"
                        else:
                            k_req = st["relaxed"][pers]["k_req"]
                            m_win = st["relaxed"][pers]["m_win"]
                            zone_arr = st["zone_mask"]
                            recent_hits = int(np.sum(zone_arr[max(0, t_idx - (m_win - 2)) : t_idx + 1]))
                            if (not bool(st["relaxed"][pers]["relaxed_active"][t_idx])) and recent_hits == (k_req - 1):
                                thr_target = hi if direction == "High" else lo
                                cmp_txt = f"≥{int(thr_target)}" if direction == "High" else f"≤{int(thr_target)}"
                                near_reason = f"近 {m_win - 1} 日已有 {k_req - 1} 日達標，明日 RSI-{rsi_n} {cmp_txt} 即觸發 ({k_req}/{m_win})"
                    else:
                        # exit trigger: currently in zone with streak >= p_req (strict) or in_episode (relaxed)
                        if pers.startswith("strict_"):
                            p_req = int(pers.replace("strict_", "").replace("d", ""))
                            if bool(st["zone_mask"][t_idx]) and int(st["streak"][t_idx]) >= p_req:
                                thr_target = hi if direction == "High" else lo
                                cmp_txt = f"<{int(thr_target)}" if direction == "High" else f">{int(thr_target)}"
                                near_reason = f"已在區內 {int(st['streak'][t_idx])} 日（達 {p_req} 日），明日 RSI-{rsi_n} 離區 {cmp_txt} 即觸發離區訊號"
                        else:
                            if bool(st["zone_mask"][t_idx]) and bool(st["relaxed"][pers]["in_episode"][t_idx]):
                                thr_target = hi if direction == "High" else lo
                                cmp_txt = f"<{int(thr_target)}" if direction == "High" else f">{int(thr_target)}"
                                near_reason = f"已在寬鬆區內，明日 RSI-{rsi_n} 離區 {cmp_txt} 即觸發離區訊號"

                    if near_reason:
                        stock_watched = True
                        watchlist_items.append(
                            {
                                "code": code,
                                "stock_name": str(meta["stock_name"]),
                                "date": latest_date,
                                "close": float(last_row["close"]),
                                "trend_regime": str(last_row["trend_regime"]),
                                "segment": str(meta["segment"]),
                                "rsi_value": rsi_t,
                                "streak_days": int(st["streak"][t_idx]),
                                "near_reason": near_reason,
                                "rule": rule,
                            }
                        )

                # Also collect recent 10 trading days of historical triggers (for context when today is quiet)
                lookback_start = max(0, len(feat) - 10)
                for prev_i in range(lookback_start, len(feat)):
                    if bool(mask[prev_i]):
                        recent_10d_hits.append(
                            {
                                "date": str(feat.iloc[prev_i]["date"]),
                                "code": code,
                                "stock_name": str(meta["stock_name"]),
                                "rule_id": str(rule["rule_id"]),
                                "rule_label_tc": str(rule["label_tc"]),
                                "direction": direction,
                                "tier": str(rule["tier"]),
                                "close": float(feat.iloc[prev_i]["close"]),
                                "rsi_value": round(float(rsi_arr[prev_i]), 2) if np.isfinite(rsi_arr[prev_i]) else None,
                                "posterior_win_pct": float(rule.get("posterior_win_pct", rule.get("hist_opt_win_rate_pct", 55.0))),
                                "mean_excess_c2c_10d_pct": round(float(rule.get("mean_excess_c2c_10d", 0.0) or 0.0) * 100.0, 2),
                                "hist_hit_pct": float(rule["hit_2pct_rate_pct"]),
                                "hist_lift_pp": float(rule["lift_pp"]),
                            }
                        )

        if stock_fired or stock_watched:
            tail_df = feat.tail(chart_bars)
            series = []
            for _, sr in tail_df.iterrows():
                series.append(
                    {
                        "date": str(sr["date"]),
                        "close": round(float(sr["close"]), 3),
                        "sma_200": round(float(sr["sma_200"]), 3) if np.isfinite(sr["sma_200"]) else None,
                        "rsi_6": round(float(sr["rsi_6"]), 2) if np.isfinite(sr["rsi_6"]) else None,
                        "rsi_9": round(float(sr["rsi_9"]), 2) if np.isfinite(sr["rsi_9"]) else None,
                        "rsi_14": round(float(sr["rsi_14"]), 2) if np.isfinite(sr["rsi_14"]) else None,
                    }
                )
            stock_series_map[code] = series

    rsi_low_extremes = sorted([x for x in latest_rsi_snapshot if x["rsi_9"] is not None], key=lambda x: x["rsi_9"])[:8]
    rsi_high_extremes = sorted([x for x in latest_rsi_snapshot if x["rsi_14"] is not None], key=lambda x: -x["rsi_14"])[:8]

    return {
        "scan_date": latest_date,
        "hsi_context": hsi_context,
        "fired_items": fired_items,
        "watchlist_items": watchlist_items,
        "rsi_low_extremes": rsi_low_extremes,
        "rsi_high_extremes": rsi_high_extremes,
        "stock_series_map": stock_series_map,
        "recent_10d_hits": sorted(recent_10d_hits, key=lambda x: (x["date"], x["posterior_win_pct"]), reverse=True),
    }
