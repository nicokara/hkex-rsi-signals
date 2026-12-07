#!/usr/bin/env python3
"""Unit tests for Free EOD OHLCV provider (Yahoo Finance primary + HKEX fallback, zero Stooq)."""

import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from src.app.eod_data_refresh import (  # noqa: E402
    _bar_changed,
    extract_hkex_token_from_html,
    fetch_hkex_ohlcv,
    filter_incomplete_intraday_bars,
    parse_yahoo_chart_payload,
    refresh_eod_ohlcv,
    to_hkex_ric,
    to_hkex_sym,
    to_yahoo_symbol,
)

HKT = timezone(timedelta(hours=8))


class TestEodDataRefresh(unittest.TestCase):
    def test_symbol_mapping_full_universe(self) -> None:
        self.assertEqual(to_yahoo_symbol("HK.800000"), "^HSI")
        self.assertEqual(to_yahoo_symbol("HK.00005"), "0005.HK")
        self.assertEqual(to_yahoo_symbol("HK.00700"), "0700.HK")
        self.assertEqual(to_yahoo_symbol("HK.09988"), "9988.HK")

        self.assertEqual(to_hkex_ric("HK.800000"), ".HSI")
        self.assertEqual(to_hkex_ric("HK.00700"), "0700.HK")
        self.assertEqual(to_hkex_sym("HK.00700"), "700")

        uni = pd.read_csv(ROOT_DIR / "data" / "hk_universe.csv")
        inc = uni[uni["included"]]
        self.assertEqual(len(inc), 109)
        mapped = {to_yahoo_symbol(c) for c in inc["code"]}
        self.assertEqual(len(mapped), 109)
        self.assertTrue(all(m.endswith(".HK") for m in mapped))

    def test_yahoo_qfq_scaling_and_clamp(self) -> None:
        ts1 = int(datetime(2026, 12, 3, 9, 30, tzinfo=HKT).timestamp())
        ts2 = int(datetime(2026, 12, 4, 9, 30, tzinfo=HKT).timestamp())
        payload = {
            "chart": {
                "result": [
                    {
                        "timestamp": [ts1, ts2],
                        "indicators": {
                            "quote": [
                                {
                                    "open": [100.0, 102.0],
                                    "high": [104.0, 105.0],
                                    "low": [98.0, 100.0],
                                    "close": [100.0, 104.0],
                                    "volume": [1000000, 1200000],
                                }
                            ],
                            "adjclose": [{"adjclose": [95.0, 2600.0]}],  # 2nd factor=25 > 20 clamp -> ignored
                        },
                    }
                ],
                "error": None,
            }
        }
        df = parse_yahoo_chart_payload("HK.00700", payload)
        self.assertEqual(len(df), 2)
        self.assertEqual(df.loc[0, "date"], "2026-12-03")
        self.assertAlmostEqual(float(df.loc[0, "close"]), 95.0, places=4)
        self.assertAlmostEqual(float(df.loc[0, "open"]), 95.0, places=4)
        self.assertAlmostEqual(float(df.loc[0, "high"]), 98.8, places=4)
        # Second row factor 25.0 exceeds clamp QFQ_FACTOR_MAX=20.0, so remains unscaled 104.0
        self.assertAlmostEqual(float(df.loc[1, "close"]), 104.0, places=4)

    def test_intraday_bar_excluded_before_1610_hkt(self) -> None:
        df = pd.DataFrame(
            [
                {"code": "HK.00700", "date": "2026-12-04", "open": 339.0, "high": 346.0, "low": 334.2, "close": 334.4, "volume": 100, "turnover": 33440},
                {"code": "HK.00700", "date": "2026-12-07", "open": 336.0, "high": 341.0, "low": 335.0, "close": 339.2, "volume": 50, "turnover": 16960},
            ]
        )
        # Monday 14:30 HKT -> 2026-12-07 must be dropped
        midday = datetime(2026, 12, 7, 14, 30, tzinfo=HKT)
        out_mid = filter_incomplete_intraday_bars(df, now_hkt=midday)
        self.assertEqual(list(out_mid["date"]), ["2026-12-04"])

        # Monday 16:45 HKT -> 2026-12-07 is confirmed EOD and kept
        after_close = datetime(2026, 12, 7, 16, 45, tzinfo=HKT)
        out_close = filter_incomplete_intraday_bars(df, now_hkt=after_close)
        self.assertEqual(list(out_close["date"]), ["2026-12-04", "2026-12-07"])

    def test_hkex_token_extraction_and_jsonp_fallback(self) -> None:
        sample_html = """
        <script>
        (function () {
          LabCI.getToken = function () {
            //return "Base64-AES-Encrypted-Token";
            return "evLtsLsBNAUVTPxtGqVeG3Pzd0qzjXVAFGbUA0SwzXFRfNUYy%2fdI3iA3D%2fE4RFdz";
          };
        })();
        </script>
        """
        tok = extract_hkex_token_from_html(sample_html)
        self.assertEqual(tok, "evLtsLsBNAUVTPxtGqVeG3Pzd0qzjXVAFGbUA0SwzXFRfNUYy%2fdI3iA3D%2fE4RFdz")

        ts_ms = int(datetime(2026, 12, 4, 0, 0, tzinfo=HKT).timestamp() * 1000)
        called_urls: list[str] = []

        def fake_get(url: str, timeout: float = 15.0) -> str:
            called_urls.append(url)
            self.assertNotIn("stooq", url.lower())
            if "getchartdata2" in url:
                payload = {"data": {"datalist": [[ts_ms, 339.0, 346.0, 334.2, 334.4, 24833868, 8369057535], [ts_ms + 86400000, None, None, None, None, None, None]]}}
                return f"cb({json.dumps(payload)})"
            if "getequityquote" in url:
                payload = {"data": {"quote": {"db_updatetime": "07 Dec 2026 16:08", "op": "336.0", "hi": "341.0", "lo": "335.0", "ls": "339.2", "vo": "18000000", "am": "6100000000"}}}
                return f"cb({json.dumps(payload)})"
            raise AssertionError(f"Unexpected URL: {url}")

        df = fetch_hkex_ohlcv(
            "HK.00700",
            token=tok,
            range_str="1mo",
            now_hkt=datetime(2026, 12, 7, 16, 45, tzinfo=HKT),
            http_get=fake_get,
        )
        self.assertEqual(list(df["date"]), ["2026-12-04", "2026-12-07"])
        self.assertAlmostEqual(float(df.loc[1, "close"]), 339.2, places=3)
        self.assertTrue(any("hkexwidget/data/getchartdata2" in u for u in called_urls))

    def test_bar_changed_guard(self) -> None:
        r1 = pd.Series({"open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 1000.0, "turnover": 101000.0})
        r2 = pd.Series({"open": 100.0, "high": 102.0, "low": 99.0, "close": 101.0, "volume": 1000.0, "turnover": 101000.0})
        r3 = pd.Series({"open": 100.0, "high": 103.0, "low": 99.0, "close": 102.5, "volume": 1500.0, "turnover": 153750.0})
        self.assertFalse(_bar_changed(r1, r2))
        self.assertTrue(_bar_changed(r1, r3))


if __name__ == "__main__":
    unittest.main()
