#!/usr/bin/env python3
"""Rule Revisit & Bayesian Learning Engine (Futu-free): calibrates priors/posteriors to Net Exit Option Win%."""

import argparse
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import (
    APP_OUT_DIR,
    BAYES_PRIOR_STRENGTH,
    BENCHMARK_CODE,
    DEMOTE_MAX_CAL_DRIFT_PP,
    DEMOTE_MAX_LIVE_OPT_RET,
    DEMOTE_MAX_POSTERIOR_WIN,
    DEMOTE_MIN_LIVE_N,
    EVALUATION_OUTCOMES_PATH,
    OHLCV_PATH,
    PROMOTE_MIN_LIVE_DATES,
    PROMOTE_MIN_LIVE_N,
    PROMOTE_MIN_LIVE_OPT_RET,
    PROMOTE_MIN_POSTERIOR_WIN,
    RETIRE_MAX_LIVE_OPT_RET,
    RETIRE_MAX_POSTERIOR_WIN,
    RETIRE_MIN_LIVE_N,
    RULE_HIT_MIN_PCT,
    RULE_LIFT_MIN_PP,
    UNIVERSE_PATH,
    WEIGHT_CALIBRATION_MIN_N,
)
from .rules_registry import build_rule_registry, make_rule_id, save_rule_registry
from .signals import compute_benchmark_returns, compute_stock_features, extract_events_for_stock

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

HKT = timezone(timedelta(hours=8))


def revisit_rules(
    registry: dict[str, Any] | None = None,
    eval_path: Path = EVALUATION_OUTCOMES_PATH,
    write_registry: bool = True,
    write_report: bool = True,
    full_recompute: bool = False,
) -> dict[str, Any]:
    """Update Bayesian posteriors & lifecycle status from settled EOD net-return outcomes."""
    if registry is None:
        registry = build_rule_registry(force_rebuild=False)

    if eval_path.exists() and eval_path.stat().st_size > 0:
        try:
            eval_df = pd.read_csv(eval_path)
        except pd.errors.EmptyDataError:
            eval_df = pd.DataFrame()
    else:
        eval_df = pd.DataFrame()

    rules = registry["rules"]
    by_id = {r["rule_id"]: r for r in rules}

    if not eval_df.empty:
        for r in rules:
            r_id = r["rule_id"]
            sub = eval_df[eval_df["rule_id"] == r_id]
            if sub.empty:
                continue

            closed = sub[sub["status"] == "已結算 (Closed)"]
            live_n = int(len(sub))
            live_closed_n = int(len(closed))
            live_dates = int(sub["scan_date"].nunique())
            live_wins = int(closed["actual_opt_win"].sum()) if live_closed_n > 0 else 0

            hist_win = float(r.get("hist_opt_win_rate_pct", 60.0))
            prior_a = float(r.get("prior_alpha", (hist_win / 100.0) * BAYES_PRIOR_STRENGTH))
            prior_b = float(r.get("prior_beta", (1.0 - hist_win / 100.0) * BAYES_PRIOR_STRENGTH))
            post_win = (prior_a + live_wins) / (prior_a + prior_b + live_closed_n) * 100.0

            live_win_rate = (live_wins / live_closed_n * 100.0) if live_closed_n > 0 else None
            live_opt_ret = float(closed["actual_opt_ret_net_pct"].mean()) / 100.0 if live_closed_n > 0 else None
            cal_drift = (live_win_rate - hist_win) if live_win_rate is not None else 0.0

            r["live_n"] = live_n
            r["live_closed_n"] = live_closed_n
            r["live_unique_dates"] = live_dates
            r["live_wins"] = live_wins
            r["live_win_rate_pct"] = round(live_win_rate, 1) if live_win_rate is not None else None
            r["posterior_win_pct"] = round(post_win, 2)
            r["live_mean_opt_ret"] = round(live_opt_ret, 4) if live_opt_ret is not None else None
            r["calibration_drift_pp"] = round(cal_drift, 1)

            cur_status = r.get("lifecycle_status", r["tier"])
            if live_closed_n >= RETIRE_MIN_LIVE_N and (
                post_win < RETIRE_MAX_POSTERIOR_WIN or (live_opt_ret is not None and live_opt_ret < RETIRE_MAX_LIVE_OPT_RET)
            ):
                r["lifecycle_status"] = "retired"
                r["governance_note"] = (
                    f"免費 EOD 追蹤結算 {live_closed_n} 筆未達門檻"
                    f"（後驗勝率 {post_win:.1f}%，淨回報 {live_opt_ret*100:.1f}%），已自動淘汰"
                )
            elif live_closed_n >= DEMOTE_MIN_LIVE_N and (
                post_win < DEMOTE_MAX_POSTERIOR_WIN
                or (live_opt_ret is not None and live_opt_ret < DEMOTE_MAX_LIVE_OPT_RET)
                or cal_drift < DEMOTE_MAX_CAL_DRIFT_PP
            ):
                r["lifecycle_status"] = "watchlist"
                r["governance_note"] = f"推薦追蹤出現衰退/偏差 ({cal_drift:+.1f}pp)，降級至觀察期"
            elif (
                cur_status in ("candidate", "small_sample", "watchlist")
                and live_closed_n >= PROMOTE_MIN_LIVE_N
                and live_dates >= PROMOTE_MIN_LIVE_DATES
                and post_win >= PROMOTE_MIN_POSTERIOR_WIN
                and (live_opt_ret is not None and live_opt_ret > PROMOTE_MIN_LIVE_OPT_RET)
            ):
                r["lifecycle_status"] = "core"
                r["governance_note"] = (
                    f"推薦追蹤驗證達標（{live_closed_n} 筆 / {live_dates} 日，"
                    f"後驗勝率 {post_win:.1f}%，淨回報 {live_opt_ret*100:+.1f}%），晉升核心規則"
                )
            else:
                r["governance_note"] = f"推薦追蹤累積中（已結算 {live_closed_n} 筆 / 進行中 {live_n - live_closed_n} 筆）"

    weight_diag: dict[str, Any] = {"ready": False, "closed_n": 0, "correlations": {}}
    if not eval_df.empty:
        closed_all = eval_df[eval_df["status"] == "已結算 (Closed)"].copy()
        if "is_primary_trade" in closed_all.columns:
            closed_all = closed_all[closed_all["is_primary_trade"].astype(str).str.lower().isin(["true", "1"])].copy()
        weight_diag["closed_n"] = int(len(closed_all))
        if len(closed_all) >= WEIGHT_CALIBRATION_MIN_N:
            weight_diag["ready"] = True
            sub_cols = ["sub_hit_lift", "sub_sample_size", "sub_oos", "sub_regime", "sub_clustering"]
            corrs = {}
            for sc in sub_cols:
                if sc in closed_all.columns and closed_all[sc].std() > 0:
                    r1 = closed_all[sc].rank(method="average")
                    r2 = closed_all["actual_opt_ret_net_pct"].rank(method="average")
                    cval = float(r1.corr(r2, method="pearson"))
                    corrs[sc] = round(cval, 3) if np.isfinite(cval) else 0.0
                else:
                    corrs[sc] = 0.0
            weight_diag["correlations"] = corrs

    rolling_notes: list[str] = []
    if full_recompute and OHLCV_PATH.exists() and UNIVERSE_PATH.exists():
        ohlcv = pd.read_csv(OHLCV_PATH, compression="gzip")
        ohlcv["code"] = ohlcv["code"].astype(str).str.strip()
        ohlcv["date"] = ohlcv["date"].astype(str).str.slice(0, 10)
        uni = pd.read_csv(UNIVERSE_PATH)
        inc = uni[uni["included"]].copy()
        uni_map = inc.set_index("code").to_dict(orient="index")

        max_dt = str(ohlcv["date"].max())
        start_cut = (pd.to_datetime(max_dt) - pd.DateOffset(years=2)).strftime("%Y-%m-%d")
        oos_cut = (pd.to_datetime(max_dt) - pd.DateOffset(months=12)).strftime("%Y-%m-%d")
        bench_df = ohlcv[ohlcv["code"] == BENCHMARK_CODE].copy()
        hsi_df = compute_benchmark_returns(bench_df)

        frames = []
        base_mfe = []
        for c in sorted(inc["code"].astype(str).tolist()):
            dfs = ohlcv[ohlcv["code"] == c]
            if dfs.empty:
                continue
            feat = compute_stock_features(dfs, hsi_df)
            evs = extract_events_for_stock(feat, start_cut, oos_cut, uni_map[c])
            frames.extend(evs)
            bm = feat[(feat["date"] >= start_cut) & np.isfinite(feat["ret_c2c_10d"])]
            if not bm.empty:
                base_mfe.append(bm[["close", "mfe_10d", "mae_10d"]])
        if frames and base_mfe:
            ev_all = pd.concat(frames, ignore_index=True)
            bm_all = pd.concat(base_mfe, ignore_index=True)
            base_high_hit = float((bm_all["mae_10d"] < -0.02).mean() * 100.0)
            base_low_hit = float((bm_all["mfe_10d"] > 0.02).mean() * 100.0)
            for key, grp in ev_all.groupby(["direction", "rsi_n", "threshold_pair", "persistence", "trigger"]):
                sub_g = grp.dropna(subset=["mfe_10d", "mae_10d"])
                if len(sub_g) < 5:
                    continue
                d_str = str(key[0])
                if d_str == "High":
                    hr = float((sub_g["mae_10d"] < -0.02).mean() * 100.0)
                    lift = hr - base_high_hit
                else:
                    hr = float((sub_g["mfe_10d"] > 0.02).mean() * 100.0)
                    lift = hr - base_low_hit
                rid = make_rule_id(d_str, int(key[1]), str(key[2]), str(key[3]), str(key[4]))
                if rid in by_id:
                    by_id[rid]["rolling_5y_hit_pct"] = round(hr, 2)
                    by_id[rid]["rolling_5y_lift_pp"] = round(lift, 2)
                elif hr >= RULE_HIT_MIN_PCT and lift >= RULE_LIFT_MIN_PP and len(sub_g) >= 20:
                    rolling_notes.append(f"新晉候選規則 `{rid}`（EOD 樣本命中 {hr:.1f}%，提升 {lift:+.1f}pp，n={len(sub_g)}）")

    status_counts = {}
    for r in rules:
        st = r.get("lifecycle_status", r["tier"])
        status_counts[st] = status_counts.get(st, 0) + 1
    registry["lifecycle_counts"] = status_counts
    registry["weight_diagnostics"] = weight_diag
    registry["rolling_discoveries"] = rolling_notes

    if write_registry:
        save_rule_registry(registry)

    if write_report:
        APP_OUT_DIR.mkdir(parents=True, exist_ok=True)
        now_hkt = datetime.now(HKT)
        today_tag = now_hkt.strftime("%Y%m%d")
        rep_path = APP_OUT_DIR / f"rule_revisit_report_{today_tag}.md"
        lines = [
            f"# 港股 RSI 規則覆盤與貝葉斯學習報告 - 免費 EOD 版 ({now_hkt.strftime('%Y-%m-%d')})",
            "",
            "> **研究用途聲明**：本報告僅作免費 EOD 收市數據追蹤與理論 BSM 期權模擬（以出場扣價差淨回報 > 0% 為準），不構成任何投資建議。",
            "",
            f"- 規則庫總數：**{len(rules)}** 條（狀態分佈：`{status_counts}`）",
            f"- 累計已結算獨立交易（去重後）：**{weight_diag['closed_n']}** 筆",
            "",
            "## 1. 權重校準診斷 (Spearman 相關性)",
        ]
        if weight_diag["ready"]:
            lines.append("已達 ≥30 筆去重交易結算門檻，各信心分數維度與追蹤淨期權回報之 Spearman 相關系數：")
            for k, v in weight_diag["correlations"].items():
                lines.append(f"- `{k}`: `{v:+.3f}`")
        else:
            lines.append(f"目前僅累積 `{weight_diag['closed_n']}` 筆已結算追蹤，尚需至少 `{WEIGHT_CALIBRATION_MIN_N}` 筆方啟動子分數權重重估，避免過擬合噪音。")

        lines.extend(["", "## 2. 推薦追蹤規則表現（已有推薦紀錄者）"])
        tracked = [r for r in rules if r.get("live_n", 0) > 0]
        if tracked:
            lines.append("| 規則 ID | 狀態 | 歷史策略勝率 | 追蹤樣本 (已結算) | 實測勝率 | 貝葉斯後驗勝率 | 追蹤淨期權均回報 | 治理備註 |")
            lines.append("|---|---|---:|---:|---:|---:|---:|---|")
            for r in tracked:
                opt_str = f"{r['live_mean_opt_ret']*100:+.1f}%" if r.get("live_mean_opt_ret") is not None else "進行中"
                lwin_str = f"{r['live_win_rate_pct']:.1f}%" if r.get("live_win_rate_pct") is not None else "進行中"
                lines.append(
                    f"| `{r['rule_id']}` | {r['lifecycle_status']} | {r['hist_opt_win_rate_pct']:.1f}% | {r['live_n']} ({r['live_closed_n']}) | {lwin_str} | {r['posterior_win_pct']:.1f}% | {opt_str} | {r['governance_note']} |"
                )
        else:
            lines.append("暫無已記錄的推薦追蹤樣本，執行每日掃描並保存推薦後將自動累積紀錄。")

        if rolling_notes:
            lines.extend(["", "## 3. 近期 EOD 滾動發現規則"])
            for note in rolling_notes:
                lines.append(f"- {note}")

        rep_path.write_text("\n".join(lines), encoding="utf-8")

    return {"registry": registry, "weight_diagnostics": weight_diag, "rolling_notes": rolling_notes}


def main() -> None:
    parser = argparse.ArgumentParser(description="Revisit HK RSI rule registry and learning metrics (EOD).")
    parser.add_argument("--full-recompute", action="store_true", help="Re-run rolling rule check across cached EOD OHLCV.")
    args = parser.parse_args()
    res = revisit_rules(full_recompute=args.full_recompute)
    print("Revisit completed. Lifecycle counts:", res["registry"].get("lifecycle_counts"))


if __name__ == "__main__":
    main()
