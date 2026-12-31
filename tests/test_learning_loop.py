#!/usr/bin/env python3
"""Integration tests for Free EOD learning loop, realized-HV BSM evaluator, and Bayesian rule revisit."""

import copy
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from src.app.config import DIV_YIELD_Q, RISK_FREE_R  # noqa: E402
from src.app.evaluate import LOG_COLUMNS, append_recommendations_log, evaluate_recommendations  # noqa: E402
from src.app.evidence import score_fired_signals  # noqa: E402
from src.app.option_picker import bsm_price, pick_options_for_signals  # noqa: E402
from src.app.revisit_rules import revisit_rules  # noqa: E402
from src.app.rules_registry import build_rule_registry  # noqa: E402
from src.app.scan import catchup_missed_dates  # noqa: E402
from src.app.signals import scan_as_of_date  # noqa: E402


class TestLearningLoop(unittest.TestCase):
    def test_opt_tp50_sl40_evaluator_and_sl_first(self) -> None:
        p0 = bsm_price(100.0, 95.0, 135.0 / 365.0, RISK_FREE_R, DIV_YIELD_Q, 0.30, True)

        def _base_rec(code: str) -> dict:
            row = {c: 0 for c in LOG_COLUMNS}
            row.update(
                {
                    "rec_id": f"2026-10-01|{code}|Low_RSI6_80_20_strict_3d_in_streak|Deep_ITM",
                    "scan_date": "2026-10-01",
                    "code": code,
                    "stock_name": code,
                    "rule_id": "Low_RSI6_80_20_strict_3d_in_streak",
                    "rule_label_tc": "RSI-6 連跌3日超賣",
                    "direction": "Low",
                    "tier": "core",
                    "entry_close": 100.0,
                    "iv_pct": 30.0,
                    "hv_pct": 28.0,
                    "iv_hv_ratio": 1.07,
                    "signal_confidence": 85.0,
                    "option_worth_score": 80.0,
                    "final_rank_score": 82.5,
                    "pred_opt_win_prob_pct": 65.0,
                    "pred_opt_med_ret_pct": 12.0,
                    "pred_opt_p10_ret_pct": -40.0,
                    "pred_opt_p90_ret_pct": 80.0,
                    "has_hk_options": True,
                    "primary_structure": "Deep_ITM",
                    "contract_code": f"理論 {code} CALL 95.00",
                    "long_code": None,
                    "short_code": None,
                    "dte": 135,
                    "strike_long": 95.0,
                    "strike_short": float("nan"),
                    "entry_opt_price": p0,
                    "is_theoretical": True,
                    "is_primary_trade": True,
                    "matched_rule_count": 1,
                    "matched_rule_ids": "Low_RSI6_80_20_strict_3d_in_streak",
                }
            )
            return row

        ohlcv_syn = pd.DataFrame(
            [
                {"code": "HK.00001", "date": "2026-10-01", "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0},
                {"code": "HK.00001", "date": "2026-10-02", "open": 100.5, "high": 115.0, "low": 99.5, "close": 114.0},
                {"code": "HK.00002", "date": "2026-10-01", "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0},
                {"code": "HK.00002", "date": "2026-10-02", "open": 99.5, "high": 100.0, "low": 82.0, "close": 83.0},
                {"code": "HK.00003", "date": "2026-10-01", "open": 100.0, "high": 100.5, "low": 99.5, "close": 100.0},
                {"code": "HK.00003", "date": "2026-10-02", "open": 100.0, "high": 115.0, "low": 82.0, "close": 101.0},
            ]
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            log_p = tmp / "rec.csv"
            eval_p = tmp / "eval.csv"
            pd.DataFrame([_base_rec("HK.00001"), _base_rec("HK.00002"), _base_rec("HK.00003")]).to_csv(log_p, index=False)

            res = evaluate_recommendations(log_path=log_p, out_path=eval_p, ohlcv_df=ohlcv_syn)
            by_code = {r["code"]: r for r in res["rows"]}
            self.assertEqual(by_code["HK.00001"]["exit_reason"], "期權+50%止賺")
            self.assertEqual(by_code["HK.00001"]["actual_opt_ret_gross_pct"], 50.0)
            self.assertEqual(by_code["HK.00002"]["exit_reason"], "期權-40%硬止損")
            self.assertEqual(by_code["HK.00002"]["actual_opt_ret_gross_pct"], -40.0)
            # Same-day dual breach assumes SL hits first
            self.assertEqual(by_code["HK.00003"]["exit_reason"], "期權-40%硬止損")
            self.assertEqual(by_code["HK.00003"]["actual_opt_ret_gross_pct"], -40.0)

    def test_synthetic_end_to_end_pipeline(self) -> None:
        # Construct 260 trading days with an exact 3-day oversold drop at index 241 and rebound afterward
        dates = pd.bdate_range("2025-11-01", periods=260).strftime("%Y-%m-%d").tolist()
        hsi_close = np.full(len(dates), 21000.0)
        hsi_close[239:242] = np.array([20500.0, 20100.0, 19800.0], dtype=float)
        hsi_close[242:] = 21200.0

        stk_close = np.full(len(dates), 100.0)
        for i in range(1, 239):
            stk_close[i] = 100.0 + (0.2 if i % 2 == 0 else -0.2)
        stk_close[239] = 90.0
        stk_close[240] = 81.0
        stk_close[241] = 72.0
        stk_close[242:] = np.linspace(76.0, 96.0, len(dates) - 242)

        def _mk(code: str, cl: np.ndarray) -> pd.DataFrame:
            return pd.DataFrame(
                {
                    "code": code,
                    "date": dates,
                    "open": cl,
                    "high": cl * 1.01,
                    "low": cl * 0.99,
                    "close": cl,
                    "volume": 1_000_000.0,
                    "turnover": cl * 1_000_000.0,
                }
            )

        ohlcv = pd.concat([_mk("HK.800000", hsi_close), _mk("HK.00700", stk_close)], ignore_index=True)
        uni = pd.DataFrame(
            [{"code": "HK.00700", "stock_name": "騰訊控股", "segment": "HSTECH", "in_hsi": True, "in_hscei": True, "in_hstech": True, "included": True}]
        )
        reg = copy.deepcopy(build_rule_registry(force_rebuild=False))
        scan_date = dates[241]
        res = scan_as_of_date(ohlcv, uni, reg["rules"], as_of_date=scan_date)
        self.assertGreater(len(res["fired_items"]), 0)

        scored = score_fired_signals(res["fired_items"])
        picked = pick_options_for_signals(
            scored,
            {"optionable_df": pd.DataFrame([{"code": "HK.00700", "option_vol_rank": 1}])},
        )
        self.assertTrue(picked[0]["option_cards"][0]["is_theoretical"])
        self.assertIn("BSM 收市估算", picked[0]["option_cards"][0]["quote_status"])
        self.assertNotIn("免費", picked[0]["option_cards"][0]["quote_status"])

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            log_p = tmp / "rec.csv"
            eval_p = tmp / "eval.csv"
            added = append_recommendations_log(picked, log_path=log_p)
            self.assertEqual(added, len(picked))
            ev = evaluate_recommendations(log_path=log_p, out_path=eval_p, ohlcv_df=ohlcv)
            self.assertGreaterEqual(ev["summary"]["closed_count"], 1)
            rev = revisit_rules(registry=reg, eval_path=eval_p, write_registry=False, write_report=False)
            self.assertTrue(any(r.get("live_n", 0) > 0 for r in rev["registry"]["rules"]))

    def test_catchup_missed_dates_logs_skipped_days_without_duplicates(self) -> None:
        # Construct 260 trading days where index 241 triggers oversold rules,
        # index 238 is the last logged date, and index 244 is latest_date (skipping 239..243).
        dates = pd.bdate_range("2025-11-01", periods=260).strftime("%Y-%m-%d").tolist()
        hsi_close = np.full(len(dates), 21000.0)
        hsi_close[239:242] = np.array([20500.0, 20100.0, 19800.0], dtype=float)
        hsi_close[242:] = 21200.0

        stk_close = np.full(len(dates), 100.0)
        for i in range(1, 239):
            stk_close[i] = 100.0 + (0.2 if i % 2 == 0 else -0.2)
        stk_close[239] = 90.0
        stk_close[240] = 81.0
        stk_close[241] = 72.0
        stk_close[242:] = np.linspace(76.0, 96.0, len(dates) - 242)

        def _mk(code: str, cl: np.ndarray) -> pd.DataFrame:
            return pd.DataFrame(
                {
                    "code": code,
                    "date": dates,
                    "open": cl,
                    "high": cl * 1.01,
                    "low": cl * 0.99,
                    "close": cl,
                    "volume": 1_000_000.0,
                    "turnover": cl * 1_000_000.0,
                }
            )

        ohlcv = pd.concat([_mk("HK.800000", hsi_close), _mk("HK.00700", stk_close)], ignore_index=True)
        uni = pd.DataFrame(
            [{"code": "HK.00700", "stock_name": "騰訊控股", "segment": "HSTECH", "in_hsi": True, "in_hscei": True, "in_hstech": True, "included": True}]
        )
        opt_ctx = {"optionable_df": pd.DataFrame([{"code": "HK.00700", "option_vol_rank": 1}])}
        reg = copy.deepcopy(build_rule_registry(force_rebuild=False))

        with tempfile.TemporaryDirectory() as tmpdir:
            log_p = Path(tmpdir) / "recommendations_log.csv"

            # Empty/missing log should NOT backfill automatically
            empty_dates, empty_added = catchup_missed_dates(
                ohlcv_df=ohlcv,
                universe_df=uni,
                rules=reg["rules"],
                dataset_ctx=opt_ctx,
                latest_date=dates[244],
                log_path=log_p,
            )
            self.assertEqual(empty_dates, [])
            self.assertEqual(empty_added, 0)

            # Seed an existing log entry on dates[238] so dates[239..243] are missed before latest_date=dates[244]
            seed_row = {c: 0 for c in LOG_COLUMNS}
            seed_row.update(
                {
                    "rec_id": f"{dates[238]}|HK.00700|Low_RSI6_80_20_strict_3d_in_streak|Deep_ITM",
                    "scan_date": dates[238],
                    "code": "HK.00700",
                    "stock_name": "騰訊控股",
                    "rule_id": "Low_RSI6_80_20_strict_3d_in_streak",
                    "direction": "Low",
                    "tier": "core",
                }
            )
            pd.DataFrame([seed_row], columns=LOG_COLUMNS).to_csv(log_p, index=False)

            missed, added = catchup_missed_dates(
                ohlcv_df=ohlcv,
                universe_df=uni,
                rules=reg["rules"],
                dataset_ctx=opt_ctx,
                latest_date=dates[244],
                log_path=log_p,
            )
            self.assertEqual(missed, dates[239:244])
            self.assertGreater(added, 0)

            logged_df = pd.read_csv(log_p)
            self.assertIn(dates[241], set(logged_df["scan_date"].astype(str)))

            # Second call with same latest_date must be idempotent (0 duplicates)
            _, added_again = catchup_missed_dates(
                ohlcv_df=ohlcv,
                universe_df=uni,
                rules=reg["rules"],
                dataset_ctx=opt_ctx,
                latest_date=dates[244],
                log_path=log_p,
            )
            self.assertEqual(added_again, 0)
            self.assertEqual(len(pd.read_csv(log_p)), len(logged_df))


if __name__ == "__main__":
    unittest.main()
