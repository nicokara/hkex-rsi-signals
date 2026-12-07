#!/usr/bin/env python3
"""Central configuration for Standalone Free HK EOD RSI Signal & Theoretical Option Picker."""

from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT_DIR / "data"
APP_DATA_DIR = DATA_DIR / "app"
OUTPUTS_DIR = ROOT_DIR / "outputs"
APP_OUT_DIR = OUTPUTS_DIR / "app"
PAGES_OUT_DIR = OUTPUTS_DIR / "pages"
WEB_DIR = ROOT_DIR / "web"

# Universe & Cached Free EOD OHLCV
UNIVERSE_PATH = DATA_DIR / "hk_universe.csv"
OPTIONABLE_UNIVERSE_PATH = DATA_DIR / "optionable_universe.csv"
OHLCV_PATH = DATA_DIR / "hk_ohlcv_eod.csv.gz"
SEED_RULE_REGISTRY_PATH = DATA_DIR / "seed_rule_registry.json"
SEED_REGIME_BREAKDOWN_PATH = DATA_DIR / "seed_regime_breakdown.json"

# App & Learning Loop persistent files
RULE_REGISTRY_PATH = APP_DATA_DIR / "rule_registry.json"
RECOMMENDATIONS_LOG_PATH = APP_DATA_DIR / "recommendations_log.csv"
EVALUATION_OUTCOMES_PATH = APP_DATA_DIR / "evaluation_outcomes.csv"
LATEST_SCAN_JSON_PATH = APP_DATA_DIR / "latest_scan.json"

BENCHMARK_CODE = "HK.800000"
BENCHMARK_NAME = "恒生指數"

# Local Free EOD server port
EOD_SERVER_PORT = 8767

# Realized-HV BSM Option Proxy Parameters (zero Futu live IV / option chain)
IV_HV_PROXY_MULT = 1.08
IV_PROXY_MIN_PCT = 15.0
IV_PROXY_MAX_PCT = 120.0

# RSI & persistence grid (exact parity with research study)
RSI_PERIODS = [3, 6, 9, 14]
THRESHOLDS = [(80, 20), (85, 15), (90, 10)]
STRICT_P = [1, 2, 3, 5]
RELAXED_RULES = [("relaxed_3of4", 3, 4), ("relaxed_4of5", 4, 5)]
HORIZONS = [1, 3, 5, 10]

# Rule discovery threshold (historical screening criterion kept for Tab 4 display)
RULE_HIT_MIN_PCT = 80.0
RULE_LIFT_MIN_PP = 10.0
PRIMARY_HORIZON = 10

# Core validated rules from the 2021-2026 equity + option backtests
CORE_RULE_SPECS = {
    ("Low", 6, "80/20", "strict_3d", "in_streak"): {
        "alias": "Low_RSI6_3d",
        "label_tc": "RSI-6 連跌3日超賣 (≤20)",
        "option_backtest_name": "Low_RSI6_3d",
    },
    ("Low", 9, "80/20", "strict_2d", "in_streak"): {
        "alias": "Low_RSI9_2d",
        "label_tc": "RSI-9 連跌2日超賣 (≤20)",
        "option_backtest_name": "Low_RSI9_2d",
    },
    ("Low", 14, "80/20", "strict_3d", "in_streak"): {
        "alias": "Low_RSI14_3d",
        "label_tc": "RSI-14 連跌3日超賣 (≤20)",
        "option_backtest_name": None,
    },
    ("High", 14, "80/20", "strict_3d", "exit"): {
        "alias": "High_RSI14_3d_exit",
        "label_tc": "RSI-14 超買3日後回落離區 (≥80)",
        "option_backtest_name": "High_RSI14_3d_exit",
    },
    ("High", 14, "80/20", "strict_3d", "in_streak"): {
        "alias": "High_RSI14_3d_in",
        "label_tc": "RSI-14 連升3日超買 (≥80)",
        "option_backtest_name": "High_RSI14_3d_in",
    },
}

# BSM & Option Picker Parameters + Validated OptTP50_SL40_H10 Exit Policy
RISK_FREE_R = 0.035
DIV_YIELD_Q = 0.020
TARGET_DTE = 135
DTE_BAND = (90, 180)
DTE_FALLBACK_MIN = 45
IV_HV_ADAPTIVE_THRESHOLD = 1.15
DEFAULT_IV_CRUSH_PTS = -1.80
EXIT_POLICY_ID = "OptTP50_SL40_H10"
MAX_HOLD_DAYS = 10
OPTION_TP_PCT = 0.50          # +50% option profit target (open gap / intraday)
OPTION_FLOOR_SL_PCT = -0.40   # -40% option hard stop-loss (open gap / intraday)
UNDERLYING_TP_PCT = 0.05      # Fallback TP for non-optionable Stock_Only signals

# Target deltas
DELTA_DEEP_ITM = 0.70
DELTA_SPREAD_LONG = 0.65
DELTA_SPREAD_SHORT = 0.30
DELTA_ATM = 0.50

# Theoretical spread fallback (used for scenario & BSM spread adjustments)
MAX_SPREAD_PCT = 3.0
WARN_SPREAD_PCT = 2.0

# Signal Confidence Weights (sum = 1.00)
CONFIDENCE_WEIGHTS = {
    "hit_lift": 0.35,
    "sample_size": 0.20,
    "oos_consistency": 0.20,
    "regime_match": 0.15,
    "clustering": 0.10,
}

# Final Rank Blend
FINAL_RANK_SIGNAL_WEIGHT = 0.55
FINAL_RANK_OPTION_WEIGHT = 0.45

# Portfolio Defaults
DEFAULT_CAPITAL_HKD = 1_000_000.0
DEFAULT_ALLOC_PCT = 2.0
DEFAULT_MAX_CONCURRENT = 4

# Estimated round-trip option spreads when pricing via BSM
EST_SPREAD_SINGLE_LEG = 0.02
EST_SPREAD_DEBIT_SPREAD = 0.03
EST_SPREAD_STOCK_ONLY = 0.0028

# Learning & Governance Parameters (calibrated to Net Exit Option Win > 0%)
BAYES_PRIOR_STRENGTH = 20.0
MIN_SAMPLE_ADEQUATE_N = 30
MIN_SAMPLE_ADEQUATE_DATES = 15

PROMOTE_MIN_LIVE_N = 15
PROMOTE_MIN_LIVE_DATES = 8
PROMOTE_MIN_POSTERIOR_WIN = 60.0
PROMOTE_MIN_LIVE_OPT_RET = 0.0

DEMOTE_MIN_LIVE_N = 10
DEMOTE_MAX_POSTERIOR_WIN = 45.0
DEMOTE_MAX_LIVE_OPT_RET = -0.05
DEMOTE_MAX_CAL_DRIFT_PP = -15.0

RETIRE_MIN_LIVE_N = 20
RETIRE_MAX_POSTERIOR_WIN = 40.0
RETIRE_MAX_LIVE_OPT_RET = -0.10

WEIGHT_CALIBRATION_MIN_N = 30
