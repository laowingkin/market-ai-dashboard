#!/usr/bin/env python3
"""
Daily & On-Demand Portfolio-Driven Updater for Market & AI Compute Dashboard (v3).
- Dynamically fetches ANY user-chosen ETFs (price, 1D%, 52W DD, 60D vol, expense ratio,
  actual Top Holdings, Sector Weightings, live NTM/Forward P/E, and 10Y+ valuation series).
- Dynamically recomputes portfolio overlap, aggregate sector weights, relative P/E,
  and the Top 30-Second Executive Summary based on the exact active ETF list.
- Fetches live ^VIX (+ 2026 history), CNN Fear & Greed, AAII Weekly Sentiment,
  Silicon Data GPU Rental Indices, and Tokens Per Day.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

try:
    import yfinance as yf
except ImportError:
    yf = None

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data" / "dashboard_data.json"
CONFIG_PATH = ROOT / "data" / "portfolio_config.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
}

PALETTE = [
    "#3b82f6", "#10b981", "#f43f5e", "#94a3b8",
    "#f59e0b", "#a855f7", "#06b6d4", "#ec4899",
    "#84cc16", "#f97316", "#14b8a6", "#eab308",
]

BENCHMARK_SET = {"VOO", "SPY", "IVV", "VTI"}

SECTOR_ZH = {
    "technology": "資訊科技",
    "information technology": "資訊科技",
    "communication_services": "通訊服務",
    "communication services": "通訊服務",
    "consumer_cyclical": "非必需消費",
    "consumer discretionary": "非必需消費",
    "financial_services": "金融",
    "financials": "金融",
    "healthcare": "醫療保健",
    "health care": "醫療保健",
    "industrials": "工業",
    "consumer_defensive": "必需消費",
    "consumer staples": "必需消費",
    "energy": "能源",
    "utilities": "公用事業",
    "real_estate": "房地產",
    "real estate": "房地產",
    "basic_materials": "原物料",
    "materials": "原物料",
}

# Verified baseline metadata & holdings fallback for default 4 ETFs
CORE_DEFAULTS: dict[str, dict[str, Any]] = {
    "QQQ": {
        "name": "Invesco QQQ Trust",
        "zh_name": "納斯達克 100",
        "role": "持倉核心",
        "color": "#3b82f6",
        "expense_ratio": "0.20%",
        "leverage": "1×",
        "mean_10y": 24.0,
        "pe_source": "consensus_10y",
        "holdings": [
            {"symbol": "AAPL", "name": "Apple", "weight_pct": 8.9},
            {"symbol": "NVDA", "name": "NVIDIA", "weight_pct": 8.6},
            {"symbol": "MSFT", "name": "Microsoft", "weight_pct": 7.9},
            {"symbol": "AVGO", "name": "Broadcom", "weight_pct": 5.2},
            {"symbol": "AMZN", "name": "Amazon", "weight_pct": 5.1},
            {"symbol": "META", "name": "Meta Platforms", "weight_pct": 4.5},
            {"symbol": "TSLA", "name": "Tesla", "weight_pct": 3.4},
            {"symbol": "GOOGL", "name": "Alphabet A", "weight_pct": 2.9},
            {"symbol": "COST", "name": "Costco", "weight_pct": 2.7},
            {"symbol": "MU", "name": "Micron Technology", "weight_pct": 2.4},
        ],
        "sectors": [
            {"sector": "資訊科技", "weight_pct": 51.2},
            {"sector": "通訊服務", "weight_pct": 16.0},
            {"sector": "非必需消費", "weight_pct": 13.1},
            {"sector": "醫療保健", "weight_pct": 6.1},
            {"sector": "必需消費", "weight_pct": 5.8},
        ],
    },
    "SPMO": {
        "name": "Invesco S&P 500 Momentum",
        "zh_name": "標普 500 動能",
        "role": "持倉動能",
        "color": "#10b981",
        "expense_ratio": "0.13%",
        "leverage": "1×",
        "mean_10y": 20.5,
        "pe_source": "consensus_10y",
        "holdings": [
            {"symbol": "AAPL", "name": "Apple", "weight_pct": 11.9},
            {"symbol": "MU", "name": "Micron Technology", "weight_pct": 7.9},
            {"symbol": "JNJ", "name": "Johnson & Johnson", "weight_pct": 5.9},
            {"symbol": "AMD", "name": "AMD", "weight_pct": 5.4},
            {"symbol": "GOOGL", "name": "Alphabet A", "weight_pct": 4.9},
            {"symbol": "XOM", "name": "Exxon Mobil", "weight_pct": 3.7},
            {"symbol": "INTC", "name": "Intel", "weight_pct": 3.1},
            {"symbol": "LRCX", "name": "Lam Research", "weight_pct": 2.8},
            {"symbol": "AMAT", "name": "Applied Materials", "weight_pct": 2.5},
            {"symbol": "KLAC", "name": "KLA Corp", "weight_pct": 2.3},
        ],
        "sectors": [
            {"sector": "資訊科技", "weight_pct": 38.5},
            {"sector": "醫療保健", "weight_pct": 14.2},
            {"sector": "能源", "weight_pct": 10.4},
            {"sector": "工業", "weight_pct": 10.1},
            {"sector": "通訊服務", "weight_pct": 9.8},
        ],
    },
    "USD": {
        "name": "ProShares Ultra Semiconductors",
        "zh_name": "2× 槓桿美股半導體",
        "role": "持倉槓桿",
        "color": "#f43f5e",
        "expense_ratio": "0.95%",
        "leverage": "2× 每日槓桿",
        "mean_10y": 17.5,
        "pe_source": "consensus_10y",
        "holdings": [
            {"symbol": "NVDA", "name": "NVIDIA", "weight_pct": 24.5},
            {"symbol": "AVGO", "name": "Broadcom", "weight_pct": 18.2},
            {"symbol": "AMD", "name": "AMD", "weight_pct": 8.8},
            {"symbol": "MU", "name": "Micron Technology", "weight_pct": 7.6},
            {"symbol": "TXN", "name": "Texas Instruments", "weight_pct": 5.4},
            {"symbol": "QCOM", "name": "Qualcomm", "weight_pct": 5.2},
            {"symbol": "LRCX", "name": "Lam Research", "weight_pct": 4.9},
            {"symbol": "AMAT", "name": "Applied Materials", "weight_pct": 4.8},
            {"symbol": "KLAC", "name": "KLA Corp", "weight_pct": 4.4},
            {"symbol": "INTC", "name": "Intel", "weight_pct": 3.8},
        ],
        "sectors": [
            {"sector": "資訊科技", "weight_pct": 100.0},
        ],
    },
    "VOO": {
        "name": "Vanguard S&P 500 ETF",
        "zh_name": "標普 500 市場基準",
        "role": "市場基準",
        "color": "#94a3b8",
        "expense_ratio": "0.03%",
        "leverage": "1×",
        "mean_10y": 19.1,
        "pe_source": "consensus_10y",
        "holdings": [
            {"symbol": "AAPL", "name": "Apple", "weight_pct": 7.7},
            {"symbol": "NVDA", "name": "NVIDIA", "weight_pct": 7.6},
            {"symbol": "MSFT", "name": "Microsoft", "weight_pct": 5.9},
            {"symbol": "AMZN", "name": "Amazon", "weight_pct": 3.6},
            {"symbol": "AVGO", "name": "Broadcom", "weight_pct": 2.4},
            {"symbol": "META", "name": "Meta Platforms", "weight_pct": 2.3},
            {"symbol": "GOOGL", "name": "Alphabet A", "weight_pct": 2.2},
            {"symbol": "TSLA", "name": "Tesla", "weight_pct": 1.9},
            {"symbol": "BRK.B", "name": "Berkshire Hathaway", "weight_pct": 1.7},
            {"symbol": "JPM", "name": "JPMorgan Chase", "weight_pct": 1.6},
        ],
        "sectors": [
            {"sector": "資訊科技", "weight_pct": 32.4},
            {"sector": "金融", "weight_pct": 13.4},
            {"sector": "醫療保健", "weight_pct": 11.2},
            {"sector": "非必需消費", "weight_pct": 10.6},
            {"sector": "通訊服務", "weight_pct": 9.3},
        ],
    },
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


def vix_status_zh(vix_val: float) -> str:
    if vix_val >= 30:
        return "高壓恐慌"
    if vix_val >= 20:
        return "偏高警戒"
    if vix_val >= 15:
        return "常態溫和"
    return "低波平靜"


def load_active_etfs(cli_tickers: str | None) -> tuple[list[str], str]:
    if cli_tickers:
        raw = [re.sub(r"[^A-Z0-9.\-]", "", s.strip().upper()) for s in cli_tickers.split(",")]
        tickers = []
        for s in raw:
            if s and s not in tickers:
                tickers.append(s)
        if tickers:
            bench = next((t for t in tickers if t in BENCHMARK_SET), tickers[-1])
            CONFIG_PATH.write_text(
                json.dumps({"active_etfs": tickers, "benchmark": bench}, indent=2) + "\n",
                encoding="utf-8",
            )
            return tickers, bench

    if CONFIG_PATH.exists():
        cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        tickers = [s.upper() for s in cfg.get("active_etfs", ["QQQ", "SPMO", "USD", "VOO"]) if s]
        bench = cfg.get("benchmark") or next((t for t in tickers if t in BENCHMARK_SET), tickers[-1])
        return tickers, bench

    return ["QQQ", "SPMO", "USD", "VOO"], "VOO"


def scrape_hom_html_pe(url: str) -> float | None:
    resp = safe_get(url)
    if not resp:
        return None
    patterns = [
        r"forward\s+P/E\s*\(daily\)\s*[:：]\s*(\d{1,2}\.\d{1,2})\s*[×xX]?",
        r"Latest\s+forward\s+P/E[^0-9]{0,30}(\d{1,2}\.\d{1,2})\s*[×xX]?",
        r"Current\s+Forward\s+P/E[^0-9]{0,30}(\d{1,2}\.\d{1,2})",
    ]
    for pat in patterns:
        m = re.search(pat, resp.text, re.I)
        if m:
            val = float(m.group(1))
            if 4 < val < 80:
                return round(val, 1)
    return None


def scrape_stockanalysis_etf(symbol: str) -> dict[str, Any]:
    """Fetch live Forward PE, PE Ratio, Expense Ratio & Holdings from StockAnalysis for ANY ETF/Stock."""
    out: dict[str, Any] = {}
    sym_l = symbol.lower()
    resp = safe_get(f"https://stockanalysis.com/etf/{sym_l}/")
    is_stock = False
    if not resp:
        resp = safe_get(f"https://stockanalysis.com/stocks/{sym_l}/")
        is_stock = True
    if not resp:
        return out

    txt = resp.text
    for pat, key in (
        (r"Forward\s+PE[^0-9]{0,40}(\d{1,3}\.\d{1,2})", "forward_pe"),
        (r"PE\s+Ratio[^0-9]{0,40}(\d{1,3}\.\d{1,2})", "trailing_pe"),
        (r"Expense\s+Ratio[^0-9]{0,40}(\d+\.\d{2}%)", "expense_ratio"),
    ):
        m = re.search(pat, txt, re.I)
        if m:
            if key == "expense_ratio":
                out[key] = m.group(1)
            else:
                v = float(m.group(1))
                if 2 < v < 150:
                    out[key] = round(v, 1)

    if not is_stock:
        h_resp = safe_get(f"https://stockanalysis.com/etf/{sym_l}/holdings/")
        if h_resp:
            soup = BeautifulSoup(h_resp.text, "html.parser")
            holdings = []
            for tr in soup.select("table tbody tr")[:10]:
                cols = [c.get_text(" ", strip=True) for c in tr.find_all("td")]
                if len(cols) >= 4:
                    # Typical columns: No., Symbol, Name, % Weight, Shares
                    sym_c = re.sub(r"[^A-Z0-9.\-]", "", cols[1].upper())
                    name_c = cols[2]
                    w_m = re.search(r"(\d{1,2}\.\d{1,2})\s*%", " ".join(cols[3:]))
                    if sym_c and w_m:
                        holdings.append({
                            "symbol": sym_c,
                            "name": name_c[:32],
                            "weight_pct": round(float(w_m.group(1)), 2),
                        })
            if holdings:
                out["holdings"] = holdings
    return out


def fetch_yfinance_etf_details(sym: str) -> dict[str, Any]:
    """Fetch quote, 52W DD, 60D vol, expense ratio, holdings, sectors & 10Y monthly prices via yfinance."""
    res: dict[str, Any] = {}
    if yf is None:
        return res
    try:
        t = yf.Ticker(sym)
        hist_1y = t.history(period="1y")
        if hist_1y is not None and len(hist_1y) >= 1:
            closes = hist_1y["Close"].dropna()
            close = float(closes.iloc[-1])
            prev = float(closes.iloc[-2]) if len(closes) >= 2 else close
            chg = round(((close - prev) / prev) * 100, 2) if prev else 0.0
            high52 = float(closes.max())
            dd52 = round(((close - high52) / high52) * 100, 1) if high52 > 0 else 0.0
            res["price"] = round(close, 2)
            res["chg_pct"] = chg
            res["from_52w_high_pct"] = dd52

            # 60-trading-day annualized volatility
            if len(closes) >= 20:
                recent = closes.tail(61)
                rets = recent.pct_change().dropna()
                if len(rets) >= 10:
                    vol60 = float(rets.std()) * math.sqrt(252) * 100
                    res["vol_60d"] = round(vol60, 1)

        info = getattr(t, "info", {}) or {}
        if info.get("longName") or info.get("shortName"):
            res["name"] = info.get("longName") or info.get("shortName")
        if info.get("category"):
            res["category"] = info.get("category")
        er = info.get("netExpenseRatio") or info.get("annualReportExpenseRatio")
        if isinstance(er, (int, float)) and er > 0:
            # yfinance netExpenseRatio may be 0.20 (percent) or 0.0020 (decimal)
            pct_val = er if er >= 0.015 and er < 5 else er * 100
            res["expense_ratio"] = f"{pct_val:.2f}%"
        for k_pe in ("forwardPE", "trailingPE"):
            v = info.get(k_pe)
            if isinstance(v, (int, float)) and 2 < v < 150:
                res[k_pe] = round(float(v), 1)

        # Fetch holdings & sector weights from yfinance funds_data
        try:
            fd = getattr(t, "funds_data", None)
            if fd is not None:
                th = getattr(fd, "top_holdings", None)
                if th is not None and len(th) > 0:
                    holdings = []
                    for idx_sym, row in th.head(15).iterrows():
                        w = row.get("Holding Percent") or row.get("holdingPercent") or 0
                        nm = str(row.get("Name") or row.get("holdingName") or idx_sym)
                        sym_clean = str(idx_sym).upper().strip()
                        if sym_clean in ("IQMM", "SGOV", "BIL", "SPAXX", "VMFXX", "CASH") or "money market" in nm.lower() or "treasury" in nm.lower():
                            continue
                        if isinstance(w, (int, float)) and w > 0:
                            holdings.append({
                                "symbol": sym_clean,
                                "name": nm[:32],
                                "weight_pct": round(float(w) * (100 if w <= 1 else 1), 2),
                            })
                    if holdings:
                        res["holdings"] = holdings[:10]

                sw = getattr(fd, "sector_weightings", None)
                if isinstance(sw, dict) and sw:
                    sectors = []
                    for sec_k, w in sw.items():
                        if isinstance(w, (int, float)) and w > 0.005:
                            zh = SECTOR_ZH.get(sec_k.lower(), sec_k.replace("_", " ").title())
                            sectors.append({
                                "sector": zh,
                                "weight_pct": round(float(w) * (100 if w <= 1 else 1), 1),
                            })
                    sectors.sort(key=lambda x: x["weight_pct"], reverse=True)
                    if sectors:
                        res["sectors"] = sectors[:6]
        except Exception as exc:
            print(f"[INFO] funds_data {sym}: {exc}")

        # 11-year monthly prices for building 10Y valuation series on arbitrary newly added ETFs
        if sym not in CORE_DEFAULTS:
            hist_11y = t.history(period="11y", interval="1mo")
            if hist_11y is not None and len(hist_11y) >= 6:
                monthly: dict[str, float] = {}
                for ts, row in hist_11y.iterrows():
                    val = row.get("Close")
                    if val is not None and not math.isnan(float(val)) and float(val) > 0:
                        monthly[ts.strftime("%Y-%m")] = float(val)
                res["monthly_prices"] = monthly
    except Exception as exc:
        print(f"[WARN] yfinance details {sym}: {exc}")
    return res


def build_detrended_pe_series(
    monthly_prices: dict[str, float],
    live_pe: float,
    dates: list[str],
) -> tuple[dict[str, float], float]:
    """
    Build a transparent 10Y valuation trajectory for any newly added ETF that lacks
    a free 10Y consensus Forward P/E feed: fits a log-linear price growth trend over
    its 10Y history and anchors the latest point exactly to its live Forward/Trailing P/E.
    """
    if not monthly_prices or not live_pe:
        return {}, live_pe or 20.0
    sorted_m = sorted(monthly_prices.items())
    xs = list(range(len(sorted_m)))
    ys = [math.log(p) for _, p in sorted_m]
    n = len(xs)
    if n >= 6:
        mx = sum(xs) / n
        my = sum(ys) / n
        denom = sum((x - mx) ** 2 for x in xs) or 1.0
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
        intercept = my - slope * mx
    else:
        slope, intercept = 0.0, ys[-1]

    # Detrended ratio at each month, normalized so latest month == live_pe
    ratios: dict[str, float] = {}
    raw_last = math.exp(ys[-1] - (intercept + slope * xs[-1]))
    for i, (ym, _) in enumerate(sorted_m):
        raw = math.exp(ys[i] - (intercept + slope * i))
        est_pe = live_pe * (raw / raw_last)
        ratios[ym] = round(max(4.0, min(95.0, est_pe)), 1)

    mapped: dict[str, float] = {}
    avail_keys = sorted(ratios.keys())
    for d in dates:
        ym = d[:7]
        if ym in ratios:
            mapped[d] = ratios[ym]
        else:
            # Find nearest prior month if available
            prior = [k for k in avail_keys if k <= ym]
            if prior:
                mapped[d] = ratios[prior[-1]]
    if dates:
        mapped[dates[-1]] = round(live_pe, 1)

    vals = list(mapped.values())
    mean_val = round(sum(vals) / len(vals), 1) if vals else round(live_pe, 1)
    return mapped, mean_val


def update_indices_and_vix(data: dict[str, Any], today_str: str) -> tuple[str, str]:
    if yf is None:
        return "skipped", "skipped"
    ok_idx = 0
    vix_status = f"carried ({today_str})"
    for key, sym in (("SPX", "^GSPC"), ("IXIC", "^IXIC"), ("SOX", "^SOX"), ("VIX", "^VIX")):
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
                ok_idx += 1
                if key == "VIX":
                    last_idx = hist.index[-1]
                    vix_date = last_idx.strftime("%Y-%m-%d") if hasattr(last_idx, "strftime") else today_str
                    vix_obj = data["sentiment"].setdefault("vix", {})
                    vix_obj["latest"] = round(close, 2)
                    vix_obj["date"] = vix_date
                    vix_obj["prev_close"] = round(prev, 2)
                    vix_obj["chg_pts"] = round(close - prev, 2)
                    vix_obj["chg_pct"] = chg
                    vix_obj["status_zh"] = vix_status_zh(close)
                    if "High" in hist and "Low" in hist:
                        vix_obj["intraday_high"] = round(float(hist["High"].iloc[-1]), 2)
                        vix_obj["intraday_low"] = round(float(hist["Low"].iloc[-1]), 2)
                    vix_hist = vix_obj.setdefault("history", [])
                    if vix_hist and vix_hist[-1]["d"] == vix_date:
                        vix_hist[-1]["v"] = round(close, 2)
                    elif not vix_hist or vix_date > vix_hist[-1]["d"]:
                        vix_hist.append({"d": vix_date, "v": round(close, 2)})
                    vix_obj["history"] = vix_hist[-120:]
                    vix_status = f"ok ({round(close, 2)}, {vix_date})"
        except Exception as exc:
            print(f"[WARN] index {sym}: {exc}")
    return f"ok ({ok_idx}/4 indices)", vix_status


def update_portfolio(data: dict[str, Any], active_etfs: list[str], benchmark: str, today_str: str) -> tuple[str, str]:
    """Fetch live quotes, holdings, sectors, and NTM P/E curves for the EXACT active_etfs list."""
    hom_pe = {
        "QQQ": scrape_hom_html_pe("https://historyofmarket.com/nasdaq/ndx-forward-pe/"),
        "VOO": scrape_hom_html_pe("https://historyofmarket.com/sp500/forward-pe/"),
        "SPY": None,
        "USD": scrape_hom_html_pe("https://historyofmarket.com/semi/semi-fwdpe/"),
    }
    hom_pe["SPY"] = hom_pe["VOO"]
    hom_pe["IVV"] = hom_pe["VOO"]

    existing_catalog = data.get("etf_catalog", {})
    existing_quotes = data.get("market_quotes", {})
    hist_rows = data.get("etf_ntm_pe_history", [])
    hist_dates = [r["d"] for r in hist_rows]

    new_catalog: dict[str, Any] = {}
    ok_quotes = 0
    ok_pe: list[str] = []

    for idx, sym in enumerate(active_etfs):
        sk = sym.lower()
        core = CORE_DEFAULTS.get(sym, {})
        prev_meta = existing_catalog.get(sym, {})
        prev_q = existing_quotes.get(sym, {})

        yf_d = fetch_yfinance_etf_details(sym)
        sa_d = scrape_stockanalysis_etf(sym)

        # Resolve live quote
        q = dict(prev_q)
        if "price" in yf_d:
            q["price"] = yf_d["price"]
            q["chg_pct"] = yf_d["chg_pct"]
            q["from_52w_high_pct"] = yf_d["from_52w_high_pct"]
            if "vol_60d" in yf_d:
                q["vol_60d"] = yf_d["vol_60d"]
            ok_quotes += 1

        # Resolve live NTM / Forward P/E (never let trailingPE overwrite an existing Forward NTM P/E)
        live_pe = (
            hom_pe.get(sym)
            or sa_d.get("forward_pe")
            or yf_d.get("forwardPE")
            or q.get("ntm_pe")
            or sa_d.get("trailing_pe")
            or yf_d.get("trailingPE")
        )
        if live_pe is not None:
            q["ntm_pe"] = round(float(live_pe), 1)
            if hom_pe.get(sym) or sa_d.get("forward_pe") or yf_d.get("forwardPE"):
                ok_pe.append(sym)

        # Resolve holdings & sectors (prefer fresh live data; fallback to verified core)
        holdings = yf_d.get("holdings") or sa_d.get("holdings") or prev_meta.get("holdings") or core.get("holdings") or []
        sectors = yf_d.get("sectors") or prev_meta.get("sectors") or core.get("sectors") or []

        # Resolve 10Y mean & series injection for non-core newly added ETFs
        mean_10y = core.get("mean_10y") or prev_meta.get("mean_10y")
        pe_source = core.get("pe_source") or prev_meta.get("pe_source") or "live_pe_10y_detrended"

        if sym not in CORE_DEFAULTS and yf_d.get("monthly_prices") and live_pe:
            series_map, calc_mean = build_detrended_pe_series(yf_d["monthly_prices"], float(live_pe), hist_dates)
            mean_10y = calc_mean
            pe_source = "live_pe_10y_detrended"
            for r in hist_rows:
                if r["d"] in series_map:
                    r[sk] = series_map[r["d"]]
        elif mean_10y is None and live_pe:
            mean_10y = round(float(live_pe), 1)

        if mean_10y is not None:
            q["mean_10y"] = mean_10y

        is_bench = (sym == benchmark) or (sym in BENCHMARK_SET)
        color = core.get("color") or prev_meta.get("color") or PALETTE[idx % len(PALETTE)]
        name = yf_d.get("name") or core.get("name") or prev_meta.get("name") or sym
        zh_name = core.get("zh_name") or yf_d.get("category") or prev_meta.get("zh_name") or name
        er = core.get("expense_ratio") or sa_d.get("expense_ratio") or yf_d.get("expense_ratio") or prev_meta.get("expense_ratio") or "—"
        lev = core.get("leverage") or ("2×/3× 槓桿" if any(w in name.lower() for w in ("ultra", "2x", "3x", "leveraged")) else "1×")

        top_h_str = " · ".join(f"{h['symbol']} {h['weight_pct']:.1f}%" for h in holdings[:5]) if holdings else "個股／未揭露明細"
        sec_str = "、".join(f"{s['sector']} {s['weight_pct']:.0f}%" for s in sectors[:3]) if sectors else (yf_d.get("category") or "全市場／主題")

        new_catalog[sym] = {
            "symbol": sym,
            "name": name,
            "zh_name": zh_name,
            "role": "市場基準" if is_bench else (core.get("role") or "自選持倉"),
            "is_benchmark": is_bench,
            "color": color,
            "series_key": sk,
            "expense_ratio": er,
            "leverage": lev,
            "mean_10y": mean_10y,
            "pe_source": pe_source,
            "holdings": holdings[:10],
            "sectors": sectors[:6],
            "top_holdings": top_h_str,
            "sector_focus": sec_str,
        }
        data["market_quotes"][sym] = q

    data["default_etfs"] = active_etfs
    data["benchmark"] = benchmark
    data["etf_catalog"] = new_catalog

    # Append/update today's row in etf_ntm_pe_history
    today_row: dict[str, Any] = {"d": today_str, "era": f"{today_str} 每日自動追蹤"}
    for sym in active_etfs:
        sk = sym.lower()
        pe_val = data["market_quotes"].get(sym, {}).get("ntm_pe")
        if pe_val is not None:
            today_row[sk] = pe_val
    # Keep core keys populated so switching back never drops history
    for core_sym in ("QQQ", "SPMO", "USD", "VOO"):
        sk = core_sym.lower()
        if sk not in today_row and hist_rows and sk in hist_rows[-1]:
            today_row[sk] = hist_rows[-1][sk]

    if hist_rows and hist_rows[-1]["d"] == today_str:
        hist_rows[-1].update(today_row)
    else:
        hist_rows.append(today_row)

    # Recompute dynamic portfolio overlap, aggregate sectors, and executive summary
    recompute_portfolio_analysis(data, active_etfs, benchmark, today_str)

    q_st = f"ok ({ok_quotes}/{len(active_etfs)} ETFs, {today_str})"
    pe_st = f"ok ({','.join(ok_pe) if ok_pe else 'carried'}, {today_str})"
    return q_st, pe_st


def recompute_portfolio_analysis(
    data: dict[str, Any], active_etfs: list[str], benchmark: str, today_str: str
) -> None:
    catalog = data["etf_catalog"]
    quotes = data["market_quotes"]

    # 1. Constituent overlap across active ETFs (excluding benchmark in held count, but showing benchmark presence too)
    stock_map: dict[str, dict[str, Any]] = {}
    for sym in active_etfs:
        for h in catalog[sym].get("holdings", []):
            tk = h["symbol"]
            if not tk or tk in ("CASH", "USD"):
                continue
            entry = stock_map.setdefault(tk, {"ticker": tk, "name": h["name"], "etfs": [], "sum_weight": 0.0, "held_count": 0})
            entry["etfs"].append({"etf": sym, "weight_pct": h["weight_pct"]})
            if sym != benchmark:
                entry["sum_weight"] += float(h["weight_pct"])
                entry["held_count"] += 1

    overlaps = [v for v in stock_map.values() if len(v["etfs"]) >= 2]
    overlaps.sort(key=lambda x: (x["held_count"], len(x["etfs"]), x["sum_weight"]), reverse=True)
    for ov in overlaps:
        ov["sum_weight"] = round(ov["sum_weight"], 1)

    # 2. Aggregate sector exposure (equal-weighted average across non-benchmark held ETFs)
    held_etfs = [s for s in active_etfs if s != benchmark] or active_etfs
    sec_acc: dict[str, float] = {}
    sec_count = 0
    for sym in held_etfs:
        secs = catalog[sym].get("sectors", [])
        if secs:
            sec_count += 1
            for s in secs:
                sec_acc[s["sector"]] = sec_acc.get(s["sector"], 0.0) + float(s["weight_pct"])
    agg_sectors = [
        {"sector": k, "avg_weight_pct": round(v / max(1, sec_count), 1)}
        for k, v in sec_acc.items()
    ]
    agg_sectors.sort(key=lambda x: x["avg_weight_pct"], reverse=True)

    # 3. Relative valuation vs benchmark
    bench_pe = quotes.get(benchmark, {}).get("ntm_pe")
    rel_vals = []
    for sym in active_etfs:
        pe = quotes.get(sym, {}).get("ntm_pe")
        mean = catalog[sym].get("mean_10y")
        vs_mean = round(((pe - mean) / mean) * 100, 1) if (pe and mean) else None
        vs_bench = round(pe / bench_pe, 2) if (pe and bench_pe and sym != benchmark) else None
        rel_vals.append({
            "symbol": sym,
            "ntm_pe": pe,
            "mean_10y": mean,
            "vs_mean_pct": vs_mean,
            "vs_benchmark_ratio": vs_bench,
        })

    data["portfolio_analysis"] = {
        "active_etfs": active_etfs,
        "benchmark": benchmark,
        "overlap_stocks": overlaps[:12],
        "aggregate_sectors": agg_sectors[:6],
        "relative_valuations": rel_vals,
    }

    # Update QQQ/VOO ratio if both present
    if quotes.get("QQQ", {}).get("ntm_pe") and quotes.get("VOO", {}).get("ntm_pe"):
        data.setdefault("sector_research", {})["qqq_vs_voo_ratio"] = round(
            quotes["QQQ"]["ntm_pe"] / quotes["VOO"]["ntm_pe"], 2
        )

    # Dynamically refresh Executive Summary ETF bullet to reflect exact active_etfs
    ex = data.get("executive_summary")
    if ex and ex.get("bullets"):
        etf_parts = []
        for sym in active_etfs:
            pe = quotes.get(sym, {}).get("ntm_pe")
            mean = catalog[sym].get("mean_10y")
            if pe and mean:
                disc = round(((pe - mean) / mean) * 100)
                tag = f"{disc:+}%"
                etf_parts.append(f"{sym} {pe:.1f}×（對均值 {tag}）")
            elif pe:
                etf_parts.append(f"{sym} {pe:.1f}×")
            else:
                etf_parts.append(sym)
        top_ov = "、".join(o["ticker"] for o in overlaps[:4]) if overlaps else "低重疊"
        top_sec = f"{agg_sectors[0]['sector']}（均權約 {agg_sectors[0]['avg_weight_pct']}%）" if agg_sectors else "多元配置"
        ex["as_of"] = f"{today_str}（追蹤 {len(active_etfs)} 檔：{' / '.join(active_etfs)}）"
        ex["bullets"][0]["text"] = (
            f"目前分析範圍：{'、'.join(etf_parts)}。組合最大板塊為{top_sec}，跨 ETF 重疊核心股為 {top_ov}。"
        )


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
                try:
                    d_obj = dt.datetime.strptime(f"{cols[0]} {current_year}", "%b %d %Y")
                    parsed.append({
                        "date": d_obj.strftime("%Y-%m-%d"),
                        "bull": float(cols[1].replace("%", "")),
                        "neut": float(cols[2].replace("%", "")),
                        "bear": float(cols[3].replace("%", "")),
                    })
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
    patterns = [
        r"([A-Z][a-z]{2}\s+\d{1,2},\s+20\d{2})\s*</td>\s*<td[^>]*>\s*\$?(\d+\.\d{2})",
        r"([A-Z][a-z]{2}\s+\d{1,2},\s+20\d{2})[^0-9]{1,80}\$(\d+\.\d{2})",
        r'"date"\s*:\s*"(20\d{2}-\d{2}-\d{2})"[^}]{0,120}"(?:price|value|index)"\s*:\s*(\d+\.\d{2})',
    ]
    for pat in patterns:
        for m in re.finditer(pat, resp.text):
            raw_d, raw_p = m.group(1), m.group(2)
            try:
                d_iso = raw_d if "-" in raw_d else dt.datetime.strptime(raw_d, "%b %d, %Y").strftime("%Y-%m-%d")
                val = float(raw_p)
                if 1.0 < val < 25.0:
                    out[d_iso] = val
            except ValueError:
                continue
        if out:
            break
    return out


def update_silicon_data(data: dict[str, Any], today_str: str) -> str:
    b200_map = parse_silicondata_table("https://www.silicondata.com/products/silicon-index/b200")
    h100_map = parse_silicondata_table("https://www.silicondata.com/products/silicon-index/h100")
    if not b200_map and not h100_map:
        return f"carried ({today_str})"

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
    if merged:
        data["ai_compute"]["gpu_long_cycle"][-1]["b200"] = merged[-1]["b200"]
        data["ai_compute"]["gpu_long_cycle"][-1]["h100"] = merged[-1]["h100"]
    return f"ok ({len(merged)} days, latest {merged[-1]['d']})"


def update_tokens_per_day(data: dict[str, Any], today_str: str) -> str:
    resp = safe_get("https://tokensperday.com/")
    if not resp:
        return f"carried ({today_str})"
    m = re.search(r"~?(\d{3,4}\.\d)\s*trillion", resp.text, re.I)
    if m:
        val = round(float(m.group(1)), 1)
        data["ai_compute"]["tokens_verified_baseline_t"] = val
        if val > data["ai_compute"].get("tokens_per_day_t", 0):
            data["ai_compute"]["tokens_per_day_t"] = val
            data["ai_compute"]["tokens_trajectory"][-1]["total"] = val
        return f"ok ({val}T baseline, {today_str})"
    return f"carried ({today_str})"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tickers", type=str, default=None, help="Comma-separated ETF tickers")
    args = parser.parse_args()

    now_utc = dt.datetime.now(dt.timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")

    active_etfs, benchmark = load_active_etfs(args.tickers)
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))

    status = data["meta"].setdefault("feed_status", {})
    idx_st, vix_st = update_indices_and_vix(data, today_str)
    q_st, pe_st = update_portfolio(data, active_etfs, benchmark, today_str)
    status["yfinance_prices"] = f"{q_st} | {idx_st}"
    status["historyofmarket_pe"] = pe_st
    status["vix_volatility"] = vix_st
    status["cnn_fear_greed"] = update_cnn_fear_greed(data, today_str)
    status["aaii_sentiment"] = update_aaii(data, today_str)
    status["silicon_data_gpu"] = update_silicon_data(data, today_str)
    status["tokens_per_day"] = update_tokens_per_day(data, today_str)

    data["meta"]["last_updated_utc"] = now_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    data["meta"]["last_updated_date"] = today_str
    data["meta"]["active_etfs"] = active_etfs

    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Dashboard v3 updated for", active_etfs, ":", json.dumps(status, ensure_ascii=False))


if __name__ == "__main__":
    main()
