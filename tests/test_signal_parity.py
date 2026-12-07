#!/usr/bin/env python3
"""Unit tests for Wilder RSI, persistence, and rule matching in standalone EOD codebase."""

import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from src.app.signals import compute_stock_features, compute_wilder_rsi, compute_zone_masks_and_streaks  # noqa: E402


class TestSignalParity(unittest.TestCase):
    def test_wilder_rsi_monotonic_bounds(self) -> None:
        up = np.linspace(10.0, 40.0, 40)
        rsi_up = compute_wilder_rsi(up, 14)
        self.assertTrue(np.isnan(rsi_up[:14]).all())
        self.assertAlmostEqual(float(rsi_up[-1]), 100.0, places=6)

        down = np.linspace(40.0, 10.0, 40)
        rsi_dn = compute_wilder_rsi(down, 14)
        self.assertAlmostEqual(float(rsi_dn[-1]), 0.0, places=6)

    def test_strict_and_exit_triggers(self) -> None:
        rsi = np.array([50.0, 18.0, 17.0, 16.0, 25.0, 19.0, 22.0], dtype=np.float64)
        st = compute_zone_masks_and_streaks(rsi, hi=80.0, lo=20.0)
        self.assertEqual(list(st["Low"]["streak"]), [0, 1, 2, 3, 0, 1, 0])
        self.assertTrue(bool(st["Low"]["strict"]["strict_3d"]["in_streak"][3]))
        self.assertFalse(bool(st["Low"]["strict"]["strict_3d"]["in_streak"][4]))
        self.assertTrue(bool(st["Low"]["strict"]["strict_3d"]["exit"][4]))

    def test_compute_stock_features_columns(self) -> None:
        dates = pd.bdate_range("2025-01-01", periods=230).strftime("%Y-%m-%d").tolist()
        close = np.linspace(100.0, 120.0, len(dates))
        df = pd.DataFrame(
            {
                "code": ["HK.00700"] * len(dates),
                "date": dates,
                "open": close - 0.5,
                "high": close + 1.0,
                "low": close - 1.0,
                "close": close,
                "volume": np.full(len(dates), 1_000_000.0),
                "turnover": close * 1_000_000.0,
            }
        )
        feat = compute_stock_features(df, None)
        for col in ("rsi_3", "rsi_6", "rsi_9", "rsi_14", "sma_200", "hv_20d_ann", "trend_regime"):
            self.assertIn(col, feat.columns)
        self.assertEqual(feat["trend_regime"].iloc[-1], "Above_200DMA")


if __name__ == "__main__":
    unittest.main()
