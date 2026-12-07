# HKEX RSI Signals — Standalone Free EOD Dashboard

**港股 RSI 極值信號與理論期權儀表板（完全獨立免費 EOD 版 · 零 Futu OpenD 依賴）**

This standalone repository powers a free end-of-day (EOD) quantitative Hong Kong equity RSI monitor and theoretical Black-Scholes-Merton (BSM) option evaluator covering **109 HSI / HSCEI / HSTECH constituents** plus the Hang Seng Index benchmark.

---

## Key Features

- **100% Free Open Data (Zero Futu OpenD):**
  - Primary EOD OHLCV source: **Yahoo Finance v8 Chart JSON** with automatic per-bar `adjclose / close` QFQ adjustment (`0700.HK`, `^HSI`, etc.).
  - Automatic fallback: **HKEX Official Equities Widget API** (`getchartdata2` / `getequityquote`), zero Stooq dependency.
  - Strict HKEX EOD gate: excludes partial intraday bars between `09:00–16:10 HKT` on trading days so signals only fire on confirmed closing prices.
- **Validated Quantitative Rules & Option B Confidence Scoring:**
  - Tracks **71 historical rules** (`5` core, `41` candidate, `25` small-sample) across Wilder RSI (`3 / 6 / 9 / 14`) and persistence/exit structures.
  - Ranks active setups using Bayesian posterior win rate and 10-day excess return; keeps the historical screening metric (`正股>2%反彈率`) strictly in **Tab 4**.
- **Theoretical BSM Options & `OptTP50_SL40_H10` Exit Discipline:**
  - Prices ~135 DTE `Deep_ITM` (0.70Δ), `Debit_Spread` (0.65Δ/0.30Δ), and `ATM` (0.50Δ) cards via BSM using 20-day realized historical volatility (`iv_proxy = hv_20d × 1.08`).
  - Recommendation-vs-Reality evaluator settles trades under **`OptTP50_SL40_H10`** (`+50%` option TP / `-40%` hard SL / `10` trading-day time stop) with gap-aware fills and pessimistic SL-first intra-bar tie-breaking.
- **Dual Hosting:**
  - **Local Server (`127.0.0.1:8767`)** with one-click Yahoo/HKEX refresh (`start_eod_dashboard.bat`).
  - **GitHub Actions + GitHub Pages** auto-updating every HK weekday at **`16:45 HKT` (`08:45 UTC`)** and committing daily learning-loop logs back to `main` (`[skip ci]`).

---

## Quick Start (Local Windows / Python)

```bash
pip install -r requirements.txt

# Option A: Double-click start_eod_dashboard.bat (starts http://127.0.0.1:8767/)
# Option B: CLI scan & backfill
python -m src.app.scan --bootstrap-range 2y --skip-log
python -m src.app.backfill_eod --days 60 --reset
python -m src.app.scan --write-pages-index
python -m src.app.server --port 8767
```

## GitHub Pages Setup

1. Push this repository to GitHub (`nicokara/hkex-rsi-signals`).
2. Open **Settings → Pages → Build and deployment → Source** and select **GitHub Actions**.
3. Run the **Daily HK EOD RSI Dashboard (GitHub Pages)** workflow manually once via **Actions → Run workflow** to publish immediately; subsequent runs execute automatically Mon–Fri at **16:45 HKT (`08:45 UTC`)**.

---

## Disclaimer / 免責聲明

本工具及所生成之儀表板僅供個人量化研究、回測驗證與交易日誌學習之用，不構成任何證券、期權或衍生工具之買賣要約或投資建議，亦不會執行任何自動下單。歷史研究 904 個組合經日期聚類校正及 BH-FDR (`q < 0.05`) 檢驗後 0 個達統計顯著；免費 EOD 版之期權價格及隱含波幅僅為 Black-Scholes-Merton 理論推算（無即時交易所盤口報價），過去表現不代表未來回報。
