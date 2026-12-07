# Implementation Plan — Standalone Free HK EOD RSI Dashboard (Track 3)

**Created:** 2026-12-07 HKT  
**Status:** Approved & In Implementation  
**Scope:** Completely standalone, zero-Futu-OpenD edition inside `hkex-rsi-signals/` (corresponding public repo: `nicokara/hkex-rsi-signals`), with both **Local Server** (`start_eod_dashboard.bat` on `127.0.0.1:8767`) and automated **GitHub Actions + GitHub Pages** daily builds (Mon–Fri `16:45 HKT` / `08:45 UTC`), using **Yahoo Finance v8 primary + HKEX Official Widget API fallback** (no Stooq).

---

## 1. Executive Summary & Separation Guarantee

This project creates a clean, self-contained **Free Open-Data EOD Edition** of the HK RSI Signal & Option Picker dashboard by copying only the needed runtime modules from `trading_insight` into a dedicated subfolder (`hk-rsi-eod-dashboard/`) and refactoring them for pure free EOD operation:

- **Zero Futu OpenD / `futu-api` dependency:** No OpenD socket checks, no `OpenQuoteContext`, no `futu-api` package in `requirements.txt`.
- **No `--provider` flag:** Dedicated standalone codebase without pluggable Futu/EOD branching.
- **Zero Futu-only assets:** No HKEX Warrant / CBBC live screener (`warrant_picker.py` omitted), no offline research scripts, and no large historical CSV archives (`events.csv.gz`, `baseline_daily.csv.gz`, `hk_ohlcv.csv.gz`, `option_his_vol.csv.gz` stay in the parent repo only).
- **Validated core logic preserved:**
  - Exact Wilder RSI (`3 / 6 / 9 / 14`), persistence/trigger rules (`71` validated rules: `5` core, `41` candidate, `25` small_sample) seeded via a lightweight `data/seed_rule_registry.json`.
  - Option B confidence scoring (`posterior_win_pct` + `mean_excess_c2c_10d`), keeping `正股>2%反彈率` strictly inside Tab 4 (`規則庫總覽 (原篩選標準)`).
  - Validated `OptTP50_SL40_H10` exit policy (`+50%` option profit target / `-40%` option hard stop-loss / `10` trading-day time stop) across option cards and the evaluation loop.
- **Completely isolated state:** Independent `data/hk_ohlcv_eod.csv.gz`, `data/app/*`, `outputs/app/*`, and `outputs/pages/index.html`.

---

## 2. Suggested Public Repository & Subfolder Names

| # | Suggested Repo Name | GitHub Pages URL Preview | Rationale |
|---|---|---|---|
| **1** | **`hk-rsi-eod-dashboard`** *(Recommended — current subfolder name)* | `https://<username>.github.io/hk-rsi-eod-dashboard/` | Clear, descriptive, and signals HK equity + RSI + EOD + standalone dashboard immediately. |
| 2 | `hk-rsi-radar` | `https://<username>.github.io/hk-rsi-radar/` | Short, punchy public-facing brand name; clean URL. |
| 3 | `hkex-rsi-signals-eod` | `https://<username>.github.io/hkex-rsi-signals-eod/` | Explicitly highlights HKEX exchange and end-of-day cadence. |
| 4 | `trading-insight-eod` | `https://<username>.github.io/trading-insight-eod/` | Mirrors the parent `trading_insight` repository naming convention. |

> *Note:* The subfolder can be renamed before copying code if you prefer option 2, 3, or 4.

---

## 3. Architecture & Data Flow

```mermaid
flowchart TD
    subgraph Data["1. Free EOD Data Fetcher (Stdlib urllib only)"]
        YF["Yahoo Finance v8 Chart JSON<br/>(^HSI, 0700.HK, ... · 109 included + HSI)"]
        ST["Stooq CSV Fallback<br/>(https://stooq.com/q/d/l/?s=num.hk&i=d)"]
        NORM["QFQ Scaling (adjclose / close clamped [0.05, 20.0])<br/>Strict HKT EOD Gate (drop intraday 09:30-16:10 HKT)<br/>_bar_changed same-day overwrite + 20d/30d Realized HV"]
        YF --> NORM
        ST -.->|"Fallback on failure"| NORM
    end

    NORM -->|"data/hk_ohlcv_eod.csv.gz"| SCAN

    subgraph Core["2. Pure-Python Quantitative Engine (src/app/scan.py)"]
        SCAN["signals.py (Wilder RSI 3/6/9/14 · 71 rules)<br/>→ evidence.py (Option B Confidence)"]
        OPT["option_picker.py (Theoretical BSM Cards)<br/>iv_proxy = hv_20d × 1.08 [15%..120%]<br/>Exit: OptTP50_SL40_H10 (+50% / -40% / 10d)"]
        EVAL["evaluate.py + revisit_rules.py<br/>(EOD QFQ + HV BSM Settlement · Bayesian Posteriors)"]
        BUILD["build_dashboard.py<br/>(Self-contained HTML + CSS + JS + JSON)"]
        SCAN --> OPT --> EVAL --> BUILD
    end

    BUILD -->|"Local HTTP Server"| LOCAL["start_eod_dashboard.bat<br/>127.0.0.1:8767 (GET /api/status · POST /api/refresh)"]
    BUILD -->|"Mon-Fri 16:45 HKT (08:45 UTC)"| GHP["GitHub Actions + GitHub Pages<br/>outputs/pages/index.html + [skip ci] learning state"]
```

### Runtime Modes
1. **Local On-Demand Mode (`start_eod_dashboard.bat` → `src/app/server.py` on `127.0.0.1:8767`):**
   - Serves `outputs/app/dashboard_latest.html` and archived `dashboard_YYYYMMDD.html`.
   - Exposes `GET /api/status` (`{ok: true, mode: "free_eod", busy, last_scan_date}`) and `POST /api/refresh` (locks `_SCAN_LOCK`, runs Yahoo/Stooq EOD scan, returns updated JSON payload).
   - Header displays `免費 EOD 模式 (Yahoo Finance)` and an active `立即刷新收市數據 (Yahoo EOD)` button.
2. **GitHub Actions + GitHub Pages Mode (`.github/workflows/daily_eod_dashboard.yml`):**
   - Scheduled Mon–Fri at `08:45 UTC` (`16:45 HKT` year-round; HKT has no DST), plus `workflow_dispatch` for manual triggers.
   - Restores `data/hk_ohlcv_eod.csv.gz` via `actions/cache@v4` (automatically bootstraps `range=2y` on cache miss or cold start).
   - Runs `python -m src.app.scan --write-pages-index` to generate `outputs/pages/index.html` and `.nojekyll`.
   - Optionally commits updated lightweight learning-loop state (`data/app/recommendations_log.csv`, `data/app/evaluation_outcomes.csv`, `data/app/rule_registry.json`) back to `main` with `[skip ci]` when changed.
   - Publishes `outputs/pages/` via `actions/configure-pages@v5`, `actions/upload-pages-artifact@v3`, and `actions/deploy-pages@v4`.
   - When served from static hosting (GitHub Pages or `file://`), `web/app.js` detects non-API hosting cleanly without `/api/status` 404 console noise, hides the local refresh button, and displays `GitHub Pages 自動收市報告 (每日 16:45 HKT 更新)`.

---

## 4. Complete File Inventory (Copied vs. Adapted vs. New vs. Omitted)

| Category | File Path (inside `hk-rsi-eod-dashboard/`) | Action & Technical Changes |
|---|---|---|
| **Copied (Unchanged / Minimal)** | `src/app/__init__.py` | Copy as-is. |
| | `src/app/signals.py` | Copy Wilder RSI (`3/6/9/14`), persistence, triggers, watchlist, HSI context, and stock series generator (verify pure `numpy`/`pandas` + `config.py` imports). |
| | `src/app/evidence.py` | Copy Option B Signal Confidence scoring (`posterior_win_pct` + `mean_excess_c2c_10d` alignment). |
| | `data/hk_universe.csv` | Copy 112-row HK universe (`109` included HSI/HSCEI/HSTECH stocks). |
| | `data/optionable_universe.csv` | Copy 94 HKEX stock-option underlyings list. |
| **Copied & Adapted (Futu-Free)** | `src/app/config.py` | Remove Futu/OpenD/Warrant/large-study-CSV constants; keep `EXIT_POLICY_ID = "OptTP50_SL40_H10"`, `OPTION_TP_PCT = 0.50`, `OPTION_FLOOR_SL_PCT = -0.40`, `MAX_HOLD_DAYS = 10`, `UNDERLYING_TP_PCT = 0.05`; add `IV_HV_PROXY_MULT = 1.08`, `EOD_SERVER_PORT = 8767`, `SEED_RULE_REGISTRY_PATH = DATA_DIR / "seed_rule_registry.json"`, `OHLCV_PATH = DATA_DIR / "hk_ohlcv_eod.csv.gz"`, `PAGES_OUT_DIR = OUTPUTS_DIR / "pages"`. |
| | `src/app/rules_registry.py` | Initialize `data/app/rule_registry.json` from `data/seed_rule_registry.json` (`71` rules: `5` core, `41` candidate, `25` small_sample; all `live_*` counters reset to `0`, `lifecycle_status = tier`), removing dependency on `events.csv.gz` and research CSVs. |
| | `src/app/option_picker.py` | Strip all `futu` imports and live chain calls; compute theoretical BSM `Deep_ITM` (0.70Δ), `Debit_Spread` (0.65Δ/0.30Δ), and `ATM` (0.50Δ) cards using realized 20d HV and `iv_proxy = clamp(hv_20d * 1.08, 15.0, 120.0)`, adaptive IV/HV banner, `OptTP50_SL40_H10` exit copy, and explicit `免費 EOD 理論估算 (HV×1.08 代理・無即時盤口)` status. |
| | `src/app/evaluate.py` | Remove `_fetch_live_exit_bids()` and `futu` imports; settle open recommendations strictly from EOD QFQ OHLCV + realized-HV BSM under `OptTP50_SL40_H10` with gap-aware fills and pessimistic SL-first tie-breaking. |
| | `src/app/revisit_rules.py` | Copy Bayesian posterior win-rate calibration, lifecycle governance (`core` / `candidate` / `watchlist` / `retired`), and report generation; remove any unused Futu/study references. |
| | `src/app/scan.py` | Wire directly to `eod_data_refresh.load_eod_datasets()`; remove `warrant_picker`, `opend_connected`, `--offline`, and `--refresh-universe`; add `--no-refresh`, `--bootstrap-range` (`1y`/`2y`), `--as-of`, `--skip-log`, and `--write-pages-index`. |
| | `src/app/build_dashboard.py` | Inline `styles.css`, `app.js`, and `latest_scan.json` into `outputs/app/dashboard_latest.html` and `dashboard_YYYYMMDD.html`, plus `outputs/pages/index.html` and `.nojekyll` when `write_pages_index=True`. |
| | `src/app/server.py` | Default port `8767`, zero OpenD checks; `GET /api/status` returns `{ok: true, mode: "free_eod", busy, last_scan_date}`; `POST /api/refresh` runs Yahoo/Stooq EOD scan under `_SCAN_LOCK`. |
| | `web/template.html`, `web/styles.css`, `web/app.js` | Remove OpenD status indicator and Warrant/CBBC sub-tabs; show single clean `理論股票期權策略 (BSM 估算)` panel with prominent EOD theoretical disclaimer; dual-mode Local (`127.0.0.1:8767`) vs. GitHub Pages static header/refresh UX; keep Tab 4 (`規則庫總覽 (原篩選標準)`) unchanged with `正股>2%反彈率`. |
| | `tests/test_signal_parity.py`, `tests/test_learning_loop.py` | Adapt imports and paths to standalone EOD pipeline and zero-OpenD behavior. |
| **New Files** | `src/app/eod_data_refresh.py` | Stdlib `urllib.request` fetcher: `HK.800000` → `^HSI`, `HK.00700` → `0700.HK`; QFQ scaling (`adjclose / close` clamped `[0.05, 20.0]`); Stooq CSV fallback (`https://stooq.com/q/d/l/?s=<num>.hk&i=d`); strict `09:30–16:10 HKT` incomplete-bar exclusion; incremental `range=1mo` vs. bootstrap `range=2y`; `_bar_changed` same-day guard; 20d/30d annualized realized HV. |
| | `data/seed_rule_registry.json` | Clean seed copy of the `71` validated rules with zeroed `live_*` fields and clean prior baselines. |
| | `start_eod_dashboard.bat` | Windows launcher starting `python -m src.app.server --port 8767` (auto-detecting local `.venv` or system Python). |
| | `.github/workflows/daily_eod_dashboard.yml` | Mon–Fri `08:45 UTC` (`16:45 HKT`) + `workflow_dispatch`, Python setup, `actions/cache@v4` for `data/hk_ohlcv_eod.csv.gz`, scan + build, `[skip ci]` state commit (if enabled), and Pages deployment. |
| | `tests/test_eod_data_refresh.py` | Tests covering 109-stock ticker mapping, QFQ scaling, `09:30–16:10 HKT` intraday bar exclusion, Stooq fallback, and 5-stock RSI cross-check vs. parent Futu QFQ (`\|ΔRSI\| < 0.5 pts`). |
| | `requirements.txt` | Minimal pure-Python dependencies: `pandas>=2.2`, `numpy>=2.0` (zero `futu-api` / `matplotlib`). |
| | `.gitignore` | Ignores `data/hk_ohlcv_eod.csv.gz`, `data/app/latest_scan.json`, `outputs/`, `.venv/`, `__pycache__/`; keeps universe CSVs, `data/seed_rule_registry.json`, and learning-loop CSV/JSON trackable. |
| | `README.md` | Traditional Chinese + English overview, local Quick Start (`start_eod_dashboard.bat`), GitHub Pages setup steps, and non-investment disclaimer. |
| **Intentionally Omitted** | `warrant_picker.py`, `test_warrant_picker.py`, `data_refresh.py`, `study_exit_strategies.py`, `backfill_log.py`, research scripts, `.csv.gz` archives | Stay strictly in the parent `trading_insight` Futu OpenD repository. |
| **Parent Isolation** | `../.gitignore` (in `trading_insight`) | Add `hk-rsi-eod-dashboard/` to the parent repo's `.gitignore` once approved so parent pushes stay untouched. |

---

## 5. Target Directory Layout

```text
hk-rsi-eod-dashboard/
├── .github/
│   └── workflows/
│       └── daily_eod_dashboard.yml
├── data/
│   ├── app/
│   │   ├── evaluation_outcomes.csv      (auto-generated / optional CI-persisted)
│   │   ├── latest_scan.json             (gitignored runtime artifact)
│   │   ├── recommendations_log.csv      (auto-generated / optional CI-persisted)
│   │   └── rule_registry.json           (initialized from seed_rule_registry.json)
│   ├── hk_universe.csv
│   ├── optionable_universe.csv
│   └── seed_rule_registry.json
├── outputs/                             (gitignored)
│   ├── app/
│   │   ├── dashboard_YYYYMMDD.html
│   │   ├── dashboard_latest.html
│   │   └── rule_revisit_report_YYYYMMDD.md
│   └── pages/
│       ├── .nojekyll
│       └── index.html
├── src/
│   └── app/
│       ├── __init__.py
│       ├── build_dashboard.py
│       ├── config.py
│       ├── eod_data_refresh.py
│       ├── evaluate.py
│       ├── evidence.py
│       ├── option_picker.py
│       ├── revisit_rules.py
│       ├── rules_registry.py
│       ├── scan.py
│       ├── server.py
│       └── signals.py
├── tests/
│   ├── test_eod_data_refresh.py
│   ├── test_learning_loop.py
│   └── test_signal_parity.py
├── web/
│   ├── app.js
│   ├── styles.css
│   └── template.html
├── .gitignore
├── IMPLEMENTATION_PLAN.md
├── README.md
├── requirements.txt
└── start_eod_dashboard.bat
```

---

## 6. Implementation Phases (After Plan Approval)

1. **Phase 1 — Scaffold, Dependencies & Seed Data:** Create subfolder layout, `.gitignore`, minimal `requirements.txt`, clean `data/seed_rule_registry.json`, copy `hk_universe.csv` & `optionable_universe.csv`, and add `hk-rsi-eod-dashboard/` to parent `.gitignore`.
2. **Phase 2 — Free EOD Data Provider:** Implement `src/app/eod_data_refresh.py` (Yahoo v8 JSON + Stooq fallback, QFQ scaling, strict `09:30–16:10 HKT` bar gate, incremental `1mo` / bootstrap `2y`, `_bar_changed`, realized 20d/30d HV) and `tests/test_eod_data_refresh.py`.
3. **Phase 3 — Futu-Free Core Pipeline:** Copy & adapt `config.py`, `signals.py`, `evidence.py`, `rules_registry.py`, `option_picker.py`, `evaluate.py`, `revisit_rules.py`, `build_dashboard.py`, `scan.py`, and `server.py`.
4. **Phase 4 — Futu-Free Dual-Mode Web UI:** Copy & adapt `web/template.html`, `web/styles.css`, and `web/app.js` (remove OpenD/Warrants/CBBC UI, add clear EOD BSM disclaimer, Local `:8767` refresh UX + clean static GitHub Pages mode).
5. **Phase 5 — Launchers, Automation & Docs:** Write `start_eod_dashboard.bat`, `.github/workflows/daily_eod_dashboard.yml`, and `README.md` (with GitHub Pages enablement checklist).
6. **Phase 6 — End-to-End Verification:** Run unit tests, live Yahoo EOD bootstrap + 5-stock RSI parity check against parent `data/hk_ohlcv.csv.gz`, JS syntax check, local `:8767` browser check (desktop & mobile) with OpenD closed, and static `outputs/pages/index.html` verification.

---

## 7. Verification Checklist

- `python -m unittest discover -s tests` passes with zero failures or skipped assertions.
- 5-stock RSI parity check (`HK.00700`, `HK.09988`, `HK.00005`, `HK.01211`, `HK.00388`) against parent `data/hk_ohlcv.csv.gz` shows `|ΔRSI| < 0.5 pts` (excluding any freshly adjusted ex-dividend date).
- `node --check web/app.js` passes cleanly.
- Local server via `127.0.0.1:8767` works end-to-end with Futu OpenD completely closed; real browser inspection on desktop (`1280×800`) and mobile (`390×844`) confirms zero console errors, theoretical EOD badges (`免費 EOD 模式 (Yahoo Finance)` / `OptTP50_SL40_H10`), working refresh button, and no OpenD/Warrant UI leftovers.
- Opening `outputs/pages/index.html` directly confirms clean static GitHub Pages mode (`GitHub Pages 自動收市報告 (每日 16:45 HKT 更新)` with no broken `/api/status` errors or refresh button).

---

## 8. Confirmed Decisions

1. **Repository & Subfolder Name:** **`hkex-rsi-signals`** (approved & renamed)
2. **Data Source Priority:** **Yahoo Finance v8 JSON** primary + **HKEX Official Widget API (`getchartdata2` / `getequityquote`)** fallback (Stooq omitted per preference)
3. **Learning Loop Initial State (Tab 3):** One-time **60-trading-day Yahoo EOD backfill** on setup (`backfill_eod.py --days 60 --reset`)
4. **GitHub Actions Learning-State Persistence:** **Auto-commit** updated `data/app/recommendations_log.csv`, `data/app/evaluation_outcomes.csv`, and `data/app/rule_registry.json` back to `main` (`[skip ci]`) daily after HKEX close
