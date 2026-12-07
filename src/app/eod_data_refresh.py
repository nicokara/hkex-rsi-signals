#!/usr/bin/env python3
"""Free open-data EOD OHLCV provider: Yahoo Finance v8 JSON primary + HKEX Widget API fallback (no Futu OpenD)."""

from __future__ import annotations

import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time as dtime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import (
    BENCHMARK_CODE,
    DATA_DIR,
    OHLCV_PATH,
    OPTIONABLE_UNIVERSE_PATH,
    UNIVERSE_PATH,
)

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

HKT = timezone(timedelta(hours=8))
OHLCV_COLUMNS = ["code", "date", "open", "high", "low", "close", "volume", "turnover"]
DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
YAHOO_HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")
HKEX_QUOTE_PAGE_URL = "https://www.hkex.com.hk/Market-Data/Securities-Prices/Equities/Equities-Quote?sym=700&sc_lang=en"
MARKET_OPEN_HKT = dtime(9, 0)
EOD_READY_HKT = dtime(16, 10)
QFQ_FACTOR_MIN = 0.05
QFQ_FACTOR_MAX = 20.0


def to_yahoo_symbol(code: str) -> str:
    """Convert internal code (HK.00700 / HK.800000) into Yahoo Finance symbol (0700.HK / ^HSI)."""
    c = str(code).strip().upper()
    if c == BENCHMARK_CODE:
        return "^HSI"
    num_part = c.split(".", 1)[1] if "." in c else c
    return f"{int(num_part):04d}.HK"


def to_hkex_ric(code: str) -> str:
    """Convert internal code into HKEX widget RIC (0700.HK / .HSI)."""
    c = str(code).strip().upper()
    if c == BENCHMARK_CODE:
        return ".HSI"
    num_part = c.split(".", 1)[1] if "." in c else c
    return f"{int(num_part):04d}.HK"


def to_hkex_sym(code: str) -> str:
    """Convert internal equity code (HK.00700) into unpadded HKEX sym ('700')."""
    c = str(code).strip().upper()
    num_part = c.split(".", 1)[1] if "." in c else c
    return str(int(num_part))


def _http_get_text(url: str, timeout: float = 15.0) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": DEFAULT_UA,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "en-US,en;q=0.9",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_yahoo_chart_payload(code: str, payload: dict[str, Any]) -> pd.DataFrame:
    """Parse Yahoo v8 chart JSON into QFQ-scaled OHLCV rows."""
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise ValueError(f"Yahoo chart error for {code}: {chart['error']}")
    results = chart.get("result") or []
    if not results:
        raise ValueError(f"Empty Yahoo chart result for {code}")

    res0 = results[0]
    timestamps = res0.get("timestamp") or []
    indicators = res0.get("indicators") or {}
    quotes = (indicators.get("quote") or [{}])[0]
    adj_list = ((indicators.get("adjclose") or [{}])[0]).get("adjclose") or []

    opens = quotes.get("open") or []
    highs = quotes.get("high") or []
    lows = quotes.get("low") or []
    closes = quotes.get("close") or []
    volumes = quotes.get("volume") or []

    is_bench = (str(code).strip().upper() == BENCHMARK_CODE)
    rows: list[dict[str, Any]] = []
    for idx, ts in enumerate(timestamps):
        if ts is None:
            continue
        c_raw = closes[idx] if idx < len(closes) else None
        if c_raw is None:
            continue
        try:
            c_val = float(c_raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(c_val) or c_val <= 0.0:
            continue

        o_raw = opens[idx] if idx < len(opens) else None
        h_raw = highs[idx] if idx < len(highs) else None
        l_raw = lows[idx] if idx < len(lows) else None
        v_raw = volumes[idx] if idx < len(volumes) else None

        o_val = float(o_raw) if (o_raw is not None and math.isfinite(float(o_raw)) and float(o_raw) > 0) else c_val
        h_val = float(h_raw) if (h_raw is not None and math.isfinite(float(h_raw)) and float(h_raw) > 0) else max(o_val, c_val)
        l_val = float(l_raw) if (l_raw is not None and math.isfinite(float(l_raw)) and float(l_raw) > 0) else min(o_val, c_val)
        v_val = float(v_raw) if (v_raw is not None and math.isfinite(float(v_raw)) and float(v_raw) >= 0) else 0.0

        # Skip zero-volume suspension artifacts on individual stocks when unpopulated
        if (not is_bench) and v_val <= 0.0 and o_val == c_val and h_val == c_val and l_val == c_val:
            continue

        factor = 1.0
        if not is_bench and idx < len(adj_list) and adj_list[idx] is not None:
            try:
                adj_v = float(adj_list[idx])
                if math.isfinite(adj_v) and adj_v > 0.0:
                    cand_factor = adj_v / c_val
                    if QFQ_FACTOR_MIN <= cand_factor <= QFQ_FACTOR_MAX:
                        factor = cand_factor
            except (TypeError, ValueError):
                factor = 1.0

        o_qfq = round(o_val * factor, 4)
        h_qfq = round(max(h_val, o_val, c_val) * factor, 4)
        l_qfq = round(min(l_val, o_val, c_val) * factor, 4)
        c_qfq = round(c_val * factor, 4)
        dt_str = datetime.fromtimestamp(float(ts), HKT).strftime("%Y-%m-%d")

        rows.append(
            {
                "code": str(code).strip(),
                "date": dt_str,
                "open": o_qfq,
                "high": h_qfq,
                "low": l_qfq,
                "close": c_qfq,
                "volume": v_val,
                "turnover": round(c_qfq * v_val, 2),
            }
        )

    if not rows:
        return pd.DataFrame(columns=OHLCV_COLUMNS)

    df = (
        pd.DataFrame(rows, columns=OHLCV_COLUMNS)
        .sort_values("date")
        .drop_duplicates(subset=["code", "date"], keep="last")
        .reset_index(drop=True)
    )
    return df


def fetch_yahoo_ohlcv(code: str, range_str: str = "1mo", http_get=_http_get_text) -> pd.DataFrame:
    """Fetch daily OHLCV (with QFQ adjclose scaling) from Yahoo Finance v8 JSON."""
    sym = urllib.parse.quote(to_yahoo_symbol(code), safe="")
    last_err: Exception | None = None
    for attempt in range(3):
        host = YAHOO_HOSTS[attempt % len(YAHOO_HOSTS)]
        url = f"https://{host}/v8/finance/chart/{sym}?range={urllib.parse.quote(range_str)}&interval=1d"
        try:
            raw = http_get(url, timeout=15.0)
            payload = json.loads(raw)
            df = parse_yahoo_chart_payload(code, payload)
            if df.empty:
                raise ValueError(f"Zero valid bars in Yahoo payload for {code}")
            return df
        except Exception as exc:
            last_err = exc
            if attempt < 2:
                time.sleep(0.4 * (attempt + 1))
    raise RuntimeError(f"Yahoo fetch failed for {code}: {last_err}")


def extract_hkex_token_from_html(html: str) -> str | None:
    """Extract active non-commented LabCI.getToken string from HKEX Equities Quote HTML."""
    m = re.search(
        r'LabCI\.getToken\s*=\s*function\s*\(\)\s*\{[\s\S]*?(?<!//)\breturn\s+"([^"]+)"',
        html,
    )
    if m:
        return m.group(1)
    # Fallback regex scanning return statement after skipping comment block
    block = re.search(r'LabCI\.getToken\s*=\s*function\s*\(\)\s*\{([\s\S]{1,800}?)\};', html)
    if block:
        for line in block.group(1).splitlines():
            stripped = line.strip()
            if stripped.startswith("//"):
                continue
            rm = re.search(r'return\s+"([^"]+)"', stripped)
            if rm and "Base64" not in rm.group(1):
                return rm.group(1)
    return None


def fetch_hkex_token(http_get=_http_get_text) -> str:
    """Fetch live HKEX widget session token from the official HKEX Equities Quote page."""
    html = http_get(HKEX_QUOTE_PAGE_URL, timeout=15.0)
    tok = extract_hkex_token_from_html(html)
    if not tok:
        raise RuntimeError("Could not extract LabCI.getToken from HKEX Equities Quote page")
    return tok


def _strip_jsonp(raw_text: str) -> dict[str, Any]:
    cleaned = re.sub(r"^[^(]+\((.*)\)\s*$", r"\1", raw_text.strip(), flags=re.S)
    return json.loads(cleaned)


def parse_hkex_chart_payload(code: str, obj: dict[str, Any]) -> pd.DataFrame:
    """Parse HKEX getchartdata2 JSON object into standardized OHLCV DataFrame."""
    data_node = obj.get("data") or {}
    datalist = data_node.get("datalist") or []
    rows: list[dict[str, Any]] = []
    for entry in datalist:
        if not isinstance(entry, (list, tuple)) or len(entry) < 5:
            continue
        ts_ms, op, hi, lo, cl = entry[0], entry[1], entry[2], entry[3], entry[4]
        vol = entry[5] if len(entry) > 5 else 0.0
        turn = entry[6] if len(entry) > 6 else None
        if ts_ms is None or cl is None:
            continue
        try:
            c_val = float(cl)
            o_val = float(op) if op is not None else c_val
            h_val = float(hi) if hi is not None else max(o_val, c_val)
            l_val = float(lo) if lo is not None else min(o_val, c_val)
            v_val = float(vol) if vol is not None else 0.0
            t_val = float(turn) if turn is not None else round(c_val * v_val, 2)
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(c_val) and c_val > 0.0):
            continue
        dt_str = datetime.fromtimestamp(float(ts_ms) / 1000.0, HKT).strftime("%Y-%m-%d")
        rows.append(
            {
                "code": str(code).strip(),
                "date": dt_str,
                "open": round(o_val, 4),
                "high": round(max(h_val, o_val, c_val), 4),
                "low": round(min(l_val, o_val, c_val), 4),
                "close": round(c_val, 4),
                "volume": v_val,
                "turnover": round(t_val, 2),
            }
        )

    if not rows:
        return pd.DataFrame(columns=OHLCV_COLUMNS)
    return (
        pd.DataFrame(rows, columns=OHLCV_COLUMNS)
        .sort_values("date")
        .drop_duplicates(subset=["code", "date"], keep="last")
        .reset_index(drop=True)
    )


def _parse_hkex_numeric(val: Any) -> float | None:
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(float(val)) else None
    s = str(val).replace(",", "").strip()
    if not s or s == "-":
        return None
    try:
        v = float(s)
        return v if math.isfinite(v) else None
    except ValueError:
        return None


def fetch_hkex_ohlcv(
    code: str,
    token: str,
    range_str: str = "1mo",
    now_hkt: datetime | None = None,
    http_get=_http_get_text,
) -> pd.DataFrame:
    """Fallback daily OHLCV fetcher using HKEX official widget endpoints (getchartdata2 + getequityquote)."""
    int_code = 2 if range_str == "1mo" else 5
    ric = urllib.parse.quote(to_hkex_ric(code), safe="")
    qid = int(time.time() * 1000)
    chart_url = (
        f"https://www1.hkex.com.hk/hkexwidget/data/getchartdata2"
        f"?hchart=1&span=6&int={int_code}&ric={ric}&token={token}&qid={qid}&callback=cb"
    )
    obj = _strip_jsonp(http_get(chart_url, timeout=15.0))
    df = parse_hkex_chart_payload(code, obj)

    # Check whether confirmed today closing bar can be supplemented via getequityquote after 16:10 HKT
    now_dt = now_hkt or datetime.now(HKT)
    if (
        str(code).strip().upper() != BENCHMARK_CODE
        and now_dt.weekday() < 5
        and now_dt.time() >= EOD_READY_HKT
    ):
        today_str = now_dt.strftime("%Y-%m-%d")
        latest_dt = str(df["date"].max()) if not df.empty else ""
        if latest_dt < today_str:
            try:
                q_url = (
                    f"https://www1.hkex.com.hk/hkexwidget/data/getequityquote"
                    f"?sym={to_hkex_sym(code)}&token={token}&lang=eng&qid={qid + 1}&callback=cb"
                )
                q_obj = _strip_jsonp(http_get(q_url, timeout=12.0))
                quote = (q_obj.get("data") or {}).get("quote") or {}
                upd_raw = str(quote.get("db_updatetime") or "")
                today_fmt = now_dt.strftime("%d %b %Y")
                ls = _parse_hkex_numeric(quote.get("ls"))
                op = _parse_hkex_numeric(quote.get("op"))
                hi = _parse_hkex_numeric(quote.get("hi"))
                lo = _parse_hkex_numeric(quote.get("lo"))
                vol = _parse_hkex_numeric(quote.get("vo")) or 0.0
                turn = _parse_hkex_numeric(quote.get("am"))
                if today_fmt.lower() in upd_raw.lower() and ls and ls > 0.0:
                    o_v = op if (op and op > 0) else ls
                    h_v = hi if (hi and hi > 0) else max(o_v, ls)
                    l_v = lo if (lo and lo > 0) else min(o_v, ls)
                    extra = pd.DataFrame(
                        [
                            {
                                "code": str(code).strip(),
                                "date": today_str,
                                "open": round(o_v, 4),
                                "high": round(max(h_v, o_v, ls), 4),
                                "low": round(min(l_v, o_v, ls), 4),
                                "close": round(ls, 4),
                                "volume": vol,
                                "turnover": round(turn if turn is not None else ls * vol, 2),
                            }
                        ],
                        columns=OHLCV_COLUMNS,
                    )
                    df = (
                        pd.concat([df, extra], ignore_index=True)
                        .sort_values("date")
                        .drop_duplicates(subset=["code", "date"], keep="last")
                        .reset_index(drop=True)
                    )
            except Exception:
                pass

    if df.empty:
        raise RuntimeError(f"HKEX fallback returned zero bars for {code}")
    return df


def filter_incomplete_intraday_bars(df: pd.DataFrame, now_hkt: datetime | None = None) -> pd.DataFrame:
    """Drop today's partial intraday bar if queried during HKEX trading hours (09:00-16:10 HKT)."""
    if df.empty:
        return df
    now_dt = now_hkt or datetime.now(HKT)
    if now_dt.weekday() < 5 and MARKET_OPEN_HKT <= now_dt.time() < EOD_READY_HKT:
        today_str = now_dt.strftime("%Y-%m-%d")
        return df[df["date"].astype(str).str.slice(0, 10) != today_str].reset_index(drop=True)
    return df.reset_index(drop=True)


def _bar_changed(cached_row: pd.Series, new_row: pd.Series) -> bool:
    """Return True if any shared OHLCV numeric field differs beyond tolerance."""
    for col in ("open", "high", "low", "close", "volume", "turnover"):
        if col not in cached_row.index or col not in new_row.index:
            continue
        try:
            a = float(cached_row[col])
            b = float(new_row[col])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(a) and math.isfinite(b)):
            continue
        if not math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6):
            return True
    return False


def refresh_eod_ohlcv(
    universe_df: pd.DataFrame,
    ohlcv_path: Path = OHLCV_PATH,
    bootstrap_range: str = "2y",
    now_hkt: datetime | None = None,
) -> tuple[pd.DataFrame, int, dict[str, Any]]:
    """Fetch Yahoo Finance v8 EOD OHLCV (with HKEX widget fallback) and merge incrementally."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    existing_df = (
        pd.read_csv(ohlcv_path, compression="gzip")
        if ohlcv_path.exists() and ohlcv_path.stat().st_size > 0
        else pd.DataFrame(columns=OHLCV_COLUMNS)
    )
    if not existing_df.empty:
        existing_df["code"] = existing_df["code"].astype(str).str.strip()
        existing_df["date"] = existing_df["date"].astype(str).str.slice(0, 10)

    bench_count = int((existing_df["code"] == BENCHMARK_CODE).sum()) if not existing_df.empty else 0
    is_bootstrap = existing_df.empty or bench_count < 220
    range_str = bootstrap_range if is_bootstrap else "1mo"

    codes = [BENCHMARK_CODE] + sorted(universe_df.loc[universe_df["included"], "code"].astype(str).tolist())
    # Deduplicate preserving order
    codes = list(dict.fromkeys(codes))
    now_dt = now_hkt or datetime.now(HKT)

    print(
        f"Refreshing EOD OHLCV ({'bootstrap ' + range_str if is_bootstrap else 'incremental ' + range_str}) "
        f"for {len(codes)} tickers via Yahoo Finance (HKEX fallback enabled) ..."
    )

    token_lock = threading.Lock()
    hkex_token_box: dict[str, str | None] = {"token": None}

    def get_hkex_token_cached() -> str:
        with token_lock:
            if not hkex_token_box["token"]:
                hkex_token_box["token"] = fetch_hkex_token()
            return str(hkex_token_box["token"])

    def fetch_one(code: str) -> tuple[str, pd.DataFrame | None, str, str | None]:
        try:
            df = fetch_yahoo_ohlcv(code, range_str=range_str)
            df = filter_incomplete_intraday_bars(df, now_hkt=now_dt)
            if not df.empty:
                return code, df, "yahoo", None
        except Exception as y_exc:
            y_err = str(y_exc)
        else:
            y_err = "Yahoo empty after EOD intraday filter"

        # Fallback to HKEX official widget endpoint (no Stooq)
        try:
            tok = get_hkex_token_cached()
            df_hk = fetch_hkex_ohlcv(code, token=tok, range_str=range_str, now_hkt=now_dt)
            df_hk = filter_incomplete_intraday_bars(df_hk, now_hkt=now_dt)
            if not df_hk.empty:
                return code, df_hk, "hkex", None
        except Exception as h_exc:
            return code, None, "failed", f"Yahoo={y_err}; HKEX={h_exc}"
        return code, None, "failed", f"Yahoo={y_err}; HKEX empty"

    frames: list[pd.DataFrame] = []
    yahoo_ok = 0
    hkex_ok = 0
    failed: list[dict[str, str]] = []

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(fetch_one, c): c for c in codes}
        for idx, fut in enumerate(as_completed(futs), start=1):
            c, df_part, src, err_msg = fut.result()
            if df_part is not None and not df_part.empty:
                frames.append(df_part)
                if src == "yahoo":
                    yahoo_ok += 1
                elif src == "hkex":
                    hkex_ok += 1
            else:
                failed.append({"code": c, "error": err_msg or "unknown"})
            if idx % 30 == 0 or idx == len(codes):
                print(f"  EOD progress: {idx}/{len(codes)} (Yahoo={yahoo_ok}, HKEX={hkex_ok}, Failed={len(failed)})")

    if not frames:
        if not existing_df.empty:
            print("[WARN] All live EOD fetches failed; keeping existing cached EOD file.", file=sys.stderr)
            return existing_df, 0, {
                "range": range_str,
                "yahoo_ok": 0,
                "hkex_ok": 0,
                "failed_count": len(failed),
                "failed_codes": [f["code"] for f in failed[:15]],
            }
        raise RuntimeError(f"Failed to fetch any EOD OHLCV data (sample errors: {failed[:3]})")

    fetched_df = pd.concat(frames, ignore_index=True)

    # Compare against existing_df for accurate change detection & QFQ dividend continuity
    existing_map: dict[tuple[str, str], pd.Series] = {}
    if not existing_df.empty:
        for _, r in existing_df.iterrows():
            existing_map[(str(r["code"]), str(r["date"]))] = r

    new_count = 0
    changed_count = 0
    for _, nr in fetched_df.iterrows():
        key = (str(nr["code"]), str(nr["date"]))
        if key not in existing_map:
            new_count += 1
        elif _bar_changed(existing_map[key], nr):
            changed_count += 1

    # Always merge cleanly; on bootstrap overwrite full dataset cleanly, on incremental keep history and overwrite updated bars
    if existing_df.empty or is_bootstrap:
        combined = fetched_df
    else:
        combined = pd.concat([existing_df, fetched_df], ignore_index=True)

    combined = (
        combined.sort_values(["code", "date"])
        .drop_duplicates(subset=["code", "date"], keep="last")
        .reset_index(drop=True)
    )

    if new_count > 0 or changed_count > 0 or not ohlcv_path.exists():
        combined.to_csv(ohlcv_path, index=False, compression="gzip")
        print(
            f"Saved EOD OHLCV to {ohlcv_path}: +{new_count} new bars, "
            f"{changed_count} adjusted/updated bars (total={len(combined):,})."
        )
    else:
        print(f"EOD OHLCV already up to date ({ohlcv_path}, total={len(combined):,}).")

    summary = {
        "range": range_str,
        "yahoo_ok": yahoo_ok,
        "hkex_ok": hkex_ok,
        "failed_count": len(failed),
        "failed_codes": [f["code"] for f in failed[:15]],
        "new_bars": new_count,
        "updated_bars": changed_count,
    }
    return combined, new_count + changed_count, summary


def load_eod_datasets(
    no_refresh: bool = False,
    bootstrap_range: str = "2y",
) -> dict[str, Any]:
    """Load HK universe + optionable list and optionally refresh EOD OHLCV from Yahoo/HKEX."""
    universe_df = pd.read_csv(UNIVERSE_PATH)
    optionable_df = pd.read_csv(OPTIONABLE_UNIVERSE_PATH) if OPTIONABLE_UNIVERSE_PATH.exists() else pd.DataFrame()

    if no_refresh:
        if not OHLCV_PATH.exists():
            raise FileNotFoundError(
                f"Cached EOD OHLCV file not found at {OHLCV_PATH}. Run without --no-refresh first to bootstrap."
            )
        ohlcv_df = pd.read_csv(OHLCV_PATH, compression="gzip")
        ohlcv_df["code"] = ohlcv_df["code"].astype(str).str.strip()
        ohlcv_df["date"] = ohlcv_df["date"].astype(str).str.slice(0, 10)
        return {
            "universe_df": universe_df,
            "optionable_df": optionable_df,
            "ohlcv_df": ohlcv_df,
            "data_mode": "free_eod_cached",
            "new_bars_added": 0,
            "source_summary": {"range": "cached", "yahoo_ok": 0, "hkex_ok": 0, "failed_count": 0},
        }

    ohlcv_df, changed_n, src_summary = refresh_eod_ohlcv(
        universe_df=universe_df,
        ohlcv_path=OHLCV_PATH,
        bootstrap_range=bootstrap_range,
    )
    mode = "free_eod_yahoo_hkex" if src_summary.get("hkex_ok", 0) > 0 else "free_eod_yahoo"
    return {
        "universe_df": universe_df,
        "optionable_df": optionable_df,
        "ohlcv_df": ohlcv_df,
        "data_mode": mode,
        "new_bars_added": changed_n,
        "source_summary": src_summary,
    }
