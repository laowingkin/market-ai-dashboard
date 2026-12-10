#!/usr/bin/env python3
"""
Daily automated data updater for Market & AI Compute Dashboard.
Fetches live market quotes, 10Y+ consensus NTM P/E series, CNN Fear & Greed,
AAII Weekly Sentiment, Silicon Data GPU Rental Indices, and Tokens Per Day,
appending new observations cleanly while preserving full historical series.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

try:
    import yfinance as yf
except ImportError:
    yf = None

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "dashboard_data.json"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
}


def safe_get(url: str, timeout: int = 20) -> requests.Response | None:
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        if resp.status_code == 200:
            return resp
    except Exception as exc:
        print(f"[WARN] GET {url} failed: {exc}")
    return None


def rating_to_zh(rating: str) -> str:
    r = (rating or "").strip().lower()
    mapping = {
        "extreme fear": "極度恐懼",
        "fear": "恐懼",
        "neutral": "中性",
        "greed": "貪婪",
        "extreme greed": "極度貪婪",
    }
    return mapping.get(r, rating or "未知")


def update_yfinance(data: dict[str, Any], today_str: str) -> str:
    if yf is None:
        return "skipped (yfinance not installed)"
    tickers = {
        "SPX": "^GSPC",
        "IXIC": "^IXIC",
        "SOX": "^SOX",
        "QQQ": "QQQ",
        "SPMO": "SPMO",
        "USD": "USD",
    }
    ok_count = 0
    for key, sym in tickers.items():
        try:
            t = yf.Ticker(sym)
            hist = t.history(period="5d")
            if hist is not None and len(hist) >= 1:
                close = float(hist["Close"].iloc[-1])
                prev = float(hist["Close"].iloc[-2]) if len(hist) >= 2 else close
                chg = round(((close - prev) / prev) * 100, 2) if prev else 0.0
                q = data["market_quotes"].setdefault(key, {})
                q["price"] = round(close, 2)
                q["chg_pct"] = chg
                ok_count += 1
            info = getattr(t, "info", {}) or {}
            if key in ("QQQ", "SPMO", "USD"):
                fpe = info.get("forwardPE")
                if isinstance(fpe, (int, float)) and 3 < fpe < 80:
                    data["market_quotes"][key]["ntm_pe"] = round(float(fpe), 1)
                high52 = info.get("fiftyTwoWeekHigh")
                if isinstance(high52, (int, float)) and high52 > 0 and "price" in data["market_quotes"][key]:
                    dd = round(((data["market_quotes"][key]["price"] - high52) / high52) * 100, 1)
                    data["market_quotes"][key]["from_52w_high_pct"] = dd
        except Exception as exc:
            print(f"[WARN] yfinance {sym}: {exc}")
    return f"ok ({ok_count}/6 tickers, {today_str})" if ok_count else f"fallback ({today_str})"


def extract_latest_pe_from_hom(payload: Any) -> float | None:
    """Extract the most recent daily/forward P/E from historyofmarket.com JSON."""
    if isinstance(payload, dict):
        for k in ("latest_daily", "daily_forward_pe", "forward_pe", "latest"):
            v = payload.get(k)
            if isinstance(v, (int, float)) and 3 < v < 80:
                return round(float(v), 1)
        for series_key in ("daily", "series", "data", "observations", "points"):
            arr = payload.get(series_key)
            if isinstance(arr, list) and arr:
                for row in reversed(arr):
                    if isinstance(row, dict):
                        for fk in ("forward_pe_daily", "forward_pe", "ntm_pe", "pe", "value"):
                            val = row.get(fk)
                            if isinstance(val, (int, float)) and 3 < val < 80:
                                return round(float(val), 1)
    elif isinstance(payload, list) and payload:
        for row in reversed(payload):
            if isinstance(row, dict):
                for fk in ("forward_pe_daily", "forward_pe", "ntm_pe", "pe", "value"):
                    val = row.get(fk)
                    if isinstance(val, (int, float)) and 3 < val < 80:
                        return round(float(val), 1)
    return None


def scrape_stockanalysis_forward_pe(symbol: str) -> float | None:
    resp = safe_get(f"https://stockanalysis.com/etf/{symbol.lower()}/")
    if not resp:
        return None
    m = re.search(r"Forward PE[^0-9]{0,40}(\d{1,2}\.\d{1,2})", resp.text, re.I)
    if m:
        val = float(m.group(1))
        if 3 < val < 80:
            return round(val, 1)
    return None


def update_ntm_pe_series(data: dict[str, Any], today_str: str) -> str:
    updated_any = False
    latest_vals = {
        "qqq": data["market_quotes"]["QQQ"]["ntm_pe"],
        "spmo": data["market_quotes"]["SPMO"]["ntm_pe"],
        "usd": data["market_quotes"]["USD"]["ntm_pe"],
        "spx": data["factset"]["forward_pe"],
    }

    endpoints = {
        "qqq": "https://historyofmarket.com/api/ndx/forward-pe.json",
        "spx": "https://historyofmarket.com/api/sp500/forward-pe.json",
        "usd": "https://historyofmarket.com/api/sectors/forward-pe.json",
    }
    for k, url in endpoints.items():
        resp = safe_get(url)
        if resp:
            try:
                val = extract_latest_pe_from_hom(resp.json())
                if val is not None:
                    latest_vals[k] = val
                    updated_any = True
            except Exception as exc:
                print(f"[WARN] parse {url}: {exc}")

    # StockAnalysis fallback / SPMO forward PE refresh
    for k, sym in (("qqq", "qqq"), ("spmo", "spmo")):
        sa_pe = scrape_stockanalysis_forward_pe(sym)
        if sa_pe is not None:
            if k == "spmo" or not updated_any:
                latest_vals[k] = sa_pe
                updated_any = True

    data["market_quotes"]["QQQ"]["ntm_pe"] = latest_vals["qqq"]
    data["market_quotes"]["SPMO"]["ntm_pe"] = latest_vals["spmo"]
    data["market_quotes"]["USD"]["ntm_pe"] = latest_vals["usd"]

    # Append or update today's observation in etf_ntm_pe_history
    hist = data["etf_ntm_pe_history"]
    new_row = {
        "d": today_str,
        "qqq": latest_vals["qqq"],
        "spmo": latest_vals["spmo"],
        "usd": latest_vals["usd"],
        "spx": latest_vals["spx"],
        "era": f"{today_str} 每日自動追蹤",
    }
    if hist and hist[-1]["d"] == today_str:
        hist[-1] = new_row
    else:
        hist.append(new_row)

    return f"ok ({today_str})" if updated_any else f"carried ({today_str})"


def update_cnn_fear_greed(data: dict[str, Any], today_str: str) -> str:
    url = "https://production.dataviz.cnn.io/index/fearandgreed/graphdata"
    resp = safe_get(url)
    if not resp:
        return f"fallback ({today_str})"
    try:
        j = resp.json()
        fg = j.get("fear_and_greed", {})
        score = round(float(fg["score"]))
        rating = fg.get("rating", "Fear").title()
        cnn = data["sentiment"]["cnn"]
        cnn["score"] = score
        cnn["rating"] = rating
        cnn["rating_zh"] = rating_to_zh(rating)
        for src_k, dst_k in (
            ("previous_close", "prev_close"),
            ("previous_1_week", "one_week_ago"),
            ("previous_1_month", "one_month_ago"),
            ("previous_1_year", "one_year_ago"),
        ):
            if src_k in fg and fg[src_k] is not None:
                cnn[dst_k] = round(float(fg[src_k]))

        # Append to daily history
        daily = cnn.setdefault("daily_history", [])
        if daily and daily[-1]["d"] == today_str:
            daily[-1]["score"] = score
        else:
            daily.append({"d": today_str, "score": score})
        cnn["daily_history"] = daily[-90:]
        return f"ok ({score} {rating}, {today_str})"
    except Exception as exc:
        print(f"[WARN] CNN parse: {exc}")
        return f"fallback ({today_str})"


def update_aaii(data: dict[str, Any], today_str: str) -> str:
    resp = safe_get("https://www.aaii.com/sentimentsurvey/sent_results")
    if not resp:
        return f"fallback ({today_str})"
    try:
        soup = BeautifulSoup(resp.text, "html.parser")
        rows = soup.find_all("tr")
        parsed = []
        current_year = dt.datetime.now(dt.timezone.utc).year
        for tr in rows:
            cols = [c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
            if len(cols) >= 4 and "%" in cols[1] and "%" in cols[2] and "%" in cols[3]:
                raw_date = cols[0]
                try:
                    d_obj = dt.datetime.strptime(f"{raw_date} {current_year}", "%b %d %Y")
                    iso = d_obj.strftime("%Y-%m-%d")
                    bull = float(cols[1].replace("%", ""))
                    neut = float(cols[2].replace("%", ""))
                    bear = float(cols[3].replace("%", ""))
                    parsed.append({"date": iso, "bull": bull, "neut": neut, "bear": bear})
                except ValueError:
                    continue
        if not parsed:
            return f"no-rows ({today_str})"
        existing = {x["date"]: x for x in data["sentiment"]["aaii_weekly"]}
        for row in parsed:
            existing[row["date"]] = row
        merged = sorted(existing.values(), key=lambda x: x["date"])[-52:]
        data["sentiment"]["aaii_weekly"] = merged
        return f"ok ({len(merged)} weeks, latest {merged[-1]['date']})"
    except Exception as exc:
        print(f"[WARN] AAII parse: {exc}")
        return f"fallback ({today_str})"


def parse_silicondata_table(url: str) -> dict[str, float]:
    resp = safe_get(url)
    if not resp:
        return {}
    out: dict[str, float] = {}
    for m in re.finditer(r"([A-Z][a-z]{2}\s+\d{1,2},\s+20\d{2})\s*</td>\s*<td[^>]*>\s*\$?(\d+\.\d{2})", resp.text):
        try:
            d_iso = dt.datetime.strptime(m.group(1), "%b %d, %Y").strftime("%Y-%m-%d")
            out[d_iso] = float(m.group(2))
        except ValueError:
            continue
    return out


def update_silicon_data(data: dict[str, Any], today_str: str) -> str:
    b200_map = parse_silicondata_table("https://www.silicondata.com/products/silicon-index/b200")
    h100_map = parse_silicondata_table("https://www.silicondata.com/products/silicon-index/h100")
    if not b200_map and not h100_map:
        return f"fallback ({today_str})"

    existing = {x["d"]: dict(x) for x in data["ai_compute"]["gpu_daily"]}
    all_dates = sorted(set(existing.keys()) | set(b200_map.keys()) | set(h100_map.keys()))
    last_b = data["ai_compute"]["gpu_daily"][-1]["b200"]
    last_h = data["ai_compute"]["gpu_daily"][-1]["h100"]

    merged = []
    for d in all_dates:
        row = existing.get(d, {"d": d, "b200": last_b, "h100": last_h})
        if d in b200_map:
            row["b200"] = b200_map[d]
        if d in h100_map:
            row["h100"] = h100_map[d]
        last_b, last_h = row["b200"], row["h100"]
        merged.append(row)

    data["ai_compute"]["gpu_daily"] = merged[-90:]
    # Also update last point in long cycle
    if merged:
        data["ai_compute"]["gpu_long_cycle"][-1]["b200"] = merged[-1]["b200"]
        data["ai_compute"]["gpu_long_cycle"][-1]["h100"] = merged[-1]["h100"]
    return f"ok ({len(merged)} days, latest {merged[-1]['d']})"


def update_tokens_per_day(data: dict[str, Any], today_str: str) -> str:
    resp = safe_get("https://tokensperday.com/")
    if not resp:
        return f"fallback ({today_str})"
    m = re.search(r"~?(\d{3,4}\.\d)\s*trillion", resp.text, re.I)
    if m:
        val = round(float(m.group(1)), 1)
        data["ai_compute"]["tokens_per_day_t"] = val
        data["ai_compute"]["tokens_trajectory"][-1]["total"] = val
        return f"ok ({val}T/day, {today_str})"
    return f"carried ({today_str})"


def main() -> None:
    now_utc = dt.datetime.now(dt.timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))

    status = data["meta"].setdefault("feed_status", {})
    status["yfinance_prices"] = update_yfinance(data, today_str)
    status["historyofmarket_pe"] = update_ntm_pe_series(data, today_str)
    status["cnn_fear_greed"] = update_cnn_fear_greed(data, today_str)
    status["aaii_sentiment"] = update_aaii(data, today_str)
    status["silicon_data_gpu"] = update_silicon_data(data, today_str)
    status["tokens_per_day"] = update_tokens_per_day(data, today_str)

    data["meta"]["last_updated_utc"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    data["meta"]["last_updated_date"] = today_str

    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Dashboard data updated:", json.dumps(status, ensure_ascii=False))


if __name__ == "__main__":
    main()
