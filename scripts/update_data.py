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
import base64
import bisect
import concurrent.futures
import csv
import datetime as dt
import email.utils
import hashlib
import html
import io
import json
import math
import os
import re
import signal
import time
import urllib.parse
import xml.etree.ElementTree as ET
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
ENC_DATA_PATH = ROOT / "data" / "dashboard_data.enc"
CONFIG_PATH = ROOT / "data" / "portfolio_config.json"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json,text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
}

PALETTE = [
    "#4a78a8", "#3d8b85", "#73829e", "#a88b5a",
    "#828d9c", "#8c6d7e", "#5f8575", "#947a63",
    "#637b8e", "#7d8c75", "#8a7f96", "#9a8a78",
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
        "color": "#4a78a8",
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
        "regions_rev": [
            {"region": "美國", "weight_pct": 51.0},
            {"region": "歐洲", "weight_pct": 18.0},
            {"region": "中國（含港澳）", "weight_pct": 13.0},
            {"region": "亞太其他（台日韓等）", "weight_pct": 11.0},
            {"region": "其他地區", "weight_pct": 7.0},
        ],
        "regions_dom": [
            {"region": "美國", "weight_pct": 97.2},
            {"region": "歐洲", "weight_pct": 1.5},
            {"region": "中國（含港澳）", "weight_pct": 0.8},
            {"region": "亞太其他（台日韓等）", "weight_pct": 0.5},
        ],
    },
    "SPMO": {
        "name": "Invesco S&P 500 Momentum",
        "zh_name": "標普 500 動能",
        "role": "持倉動能",
        "color": "#3d8b85",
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
        "regions_rev": [
            {"region": "美國", "weight_pct": 60.0},
            {"region": "歐洲", "weight_pct": 15.0},
            {"region": "中國（含港澳）", "weight_pct": 9.5},
            {"region": "亞太其他（台日韓等）", "weight_pct": 9.5},
            {"region": "其他地區", "weight_pct": 6.0},
        ],
        "regions_dom": [
            {"region": "美國", "weight_pct": 99.0},
            {"region": "歐洲", "weight_pct": 0.5},
            {"region": "其他地區", "weight_pct": 0.5},
        ],
    },
    "USD": {
        "name": "ProShares Ultra Semiconductors",
        "zh_name": "2× 槓桿美股半導體",
        "role": "持倉槓桿",
        "color": "#a88b5a",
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
        "regions_rev": [
            {"region": "美國", "weight_pct": 34.0},
            {"region": "中國（含港澳）", "weight_pct": 25.0},
            {"region": "亞太其他（台日韓等）", "weight_pct": 24.0},
            {"region": "歐洲", "weight_pct": 11.0},
            {"region": "其他地區", "weight_pct": 6.0},
        ],
        "regions_dom": [
            {"region": "美國", "weight_pct": 96.5},
            {"region": "歐洲", "weight_pct": 2.0},
            {"region": "亞太其他（台日韓等）", "weight_pct": 1.5},
        ],
    },
    "QLD": {
        "name": "ProShares Ultra QQQ (2× Nasdaq-100)",
        "zh_name": "2× 槓桿納斯達克 100",
        "role": "持倉 2× 納指",
        "color": "#73829e",
        "expense_ratio": "0.95%",
        "leverage": "2× 每日槓桿",
        "mean_10y": 24.0,
        "pe_source": "nasdaq100_2x",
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
        "regions_rev": [
            {"region": "美國", "weight_pct": 51.0},
            {"region": "歐洲", "weight_pct": 18.0},
            {"region": "中國（含港澳）", "weight_pct": 13.0},
            {"region": "亞太其他（台日韓等）", "weight_pct": 11.0},
            {"region": "其他地區", "weight_pct": 7.0},
        ],
        "regions_dom": [
            {"region": "美國", "weight_pct": 97.2},
            {"region": "歐洲", "weight_pct": 1.5},
            {"region": "中國（含港澳）", "weight_pct": 0.8},
            {"region": "亞太其他（台日韓等）", "weight_pct": 0.5},
        ],
    },
    "VOO": {
        "name": "Vanguard S&P 500 ETF",
        "zh_name": "標普 500 市場基準",
        "role": "市場基準",
        "color": "#828d9c",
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
        "regions_rev": [
            {"region": "美國", "weight_pct": 59.0},
            {"region": "歐洲", "weight_pct": 14.5},
            {"region": "亞太其他（台日韓等）", "weight_pct": 10.5},
            {"region": "中國（含港澳）", "weight_pct": 7.5},
            {"region": "其他地區", "weight_pct": 8.5},
        ],
        "regions_dom": [
            {"region": "美國", "weight_pct": 99.0},
            {"region": "歐洲", "weight_pct": 0.5},
            {"region": "其他地區", "weight_pct": 0.5},
        ],
    },
}


def infer_etf_regions(sym: str, name: str, category: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (regions_rev, regions_dom) for any ETF based on CORE_DEFAULTS or name/category heuristics."""
    core = CORE_DEFAULTS.get(sym)
    if core and core.get("regions_rev") and core.get("regions_dom"):
        return core["regions_rev"], core["regions_dom"]
    txt = f"{sym} {name} {category}".lower()
    if any(k in txt for k in ("china", "csi", "hang seng", "kweb", "fxi", "mchi", "yinn")):
        return (
            [{"region": "中國（含港澳）", "weight_pct": 86.0}, {"region": "亞太其他（台日韓等）", "weight_pct": 6.0}, {"region": "美國", "weight_pct": 4.0}, {"region": "其他地區", "weight_pct": 4.0}],
            [{"region": "中國（含港澳）", "weight_pct": 98.0}, {"region": "其他地區", "weight_pct": 2.0}],
        )
    if any(k in txt for k in ("taiwan", "ewt")):
        return (
            [{"region": "美國", "weight_pct": 45.0}, {"region": "亞太其他（台日韓等）", "weight_pct": 28.0}, {"region": "中國（含港澳）", "weight_pct": 16.0}, {"region": "歐洲", "weight_pct": 11.0}],
            [{"region": "亞太其他（台日韓等）", "weight_pct": 99.0}, {"region": "其他地區", "weight_pct": 1.0}],
        )
    if any(k in txt for k in ("japan", "ewj", "nikkei")):
        return (
            [{"region": "亞太其他（台日韓等）", "weight_pct": 58.0}, {"region": "美國", "weight_pct": 22.0}, {"region": "中國（含港澳）", "weight_pct": 10.0}, {"region": "歐洲", "weight_pct": 10.0}],
            [{"region": "亞太其他（台日韓等）", "weight_pct": 99.0}, {"region": "其他地區", "weight_pct": 1.0}],
        )
    if any(k in txt for k in ("europe", "euro", "vgk", "ezu", "fez")):
        return (
            [{"region": "歐洲", "weight_pct": 52.0}, {"region": "美國", "weight_pct": 24.0}, {"region": "中國（含港澳）", "weight_pct": 10.0}, {"region": "其他地區", "weight_pct": 14.0}],
            [{"region": "歐洲", "weight_pct": 98.0}, {"region": "其他地區", "weight_pct": 2.0}],
        )
    if any(k in txt for k in ("emerging", "vwo", "eem", "iemg")):
        return (
            [{"region": "中國（含港澳）", "weight_pct": 28.0}, {"region": "亞太其他（台日韓等）", "weight_pct": 42.0}, {"region": "其他地區", "weight_pct": 18.0}, {"region": "美國", "weight_pct": 12.0}],
            [{"region": "亞太其他（台日韓等）", "weight_pct": 52.0}, {"region": "中國（含港澳）", "weight_pct": 28.0}, {"region": "其他地區", "weight_pct": 20.0}],
        )
    if any(k in txt for k in ("international", "ex-us", "vxus", "vea", "efa", "ixus")):
        return (
            [{"region": "歐洲", "weight_pct": 38.0}, {"region": "亞太其他（台日韓等）", "weight_pct": 30.0}, {"region": "美國", "weight_pct": 14.0}, {"region": "中國（含港澳）", "weight_pct": 8.0}, {"region": "其他地區", "weight_pct": 10.0}],
            [{"region": "歐洲", "weight_pct": 42.0}, {"region": "亞太其他（台日韓等）", "weight_pct": 36.0}, {"region": "中國（含港澳）", "weight_pct": 8.0}, {"region": "其他地區", "weight_pct": 14.0}],
        )
    if any(k in txt for k in ("semiconductor", "soxx", "smh", "soxl")):
        return CORE_DEFAULTS["USD"]["regions_rev"], CORE_DEFAULTS["USD"]["regions_dom"]
    if any(k in txt for k in ("nasdaq", "qqqm", "tqqq", "xlk", "vgt")):
        return CORE_DEFAULTS["QQQ"]["regions_rev"], CORE_DEFAULTS["QQQ"]["regions_dom"]
    # Default US equity ETF
    return CORE_DEFAULTS["VOO"]["regions_rev"], CORE_DEFAULTS["VOO"]["regions_dom"]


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


def _record_deepseek_usage(
    data: dict[str, Any],
    task: str,
    model_name: str,
    usage: dict[str, Any] | None,
    ts_utc: dt.datetime | None = None,
) -> None:
    """Record exact DeepSeek token usage & USD cost (official peak/off-peak + cache-hit/miss rates) for this run."""
    if not isinstance(usage, dict) or not usage:
        return
    in_tok = int(usage.get("prompt_tokens") or 0)
    out_tok = int(usage.get("completion_tokens") or 0)
    if in_tok <= 0 and out_tok <= 0:
        return
    hit_tok = int(
        usage.get("prompt_cache_hit_tokens")
        or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        or 0
    )
    miss_tok = int(usage.get("prompt_cache_miss_tokens") or max(0, in_tok - hit_tok))
    now_u = ts_utc or dt.datetime.now(dt.timezone.utc)
    # DeepSeek official peak windows: 01:00-04:00 & 06:00-10:00 UTC, Mon-Fri (2x off-peak rates)
    is_peak = (now_u.weekday() < 5) and ((1 <= now_u.hour < 4) or (6 <= now_u.hour < 10))
    mult = 2.0 if is_peak else 1.0
    m_low = str(model_name or "deepseek-flash").lower()
    if "pro" in m_low or "reasoner" in m_low:
        r_hit, r_miss, r_out = 0.022 * mult, 0.66 * mult, 1.98 * mult
    else:
        # deepseek-flash (DeepSeek-V4.1-Flash, also served behind deepseek-chat)
        r_hit, r_miss, r_out = 0.003 * mult, 0.15 * mult, 0.60 * mult
    cost_usd = (hit_tok * r_hit + miss_tok * r_miss + out_tok * r_out) / 1_000_000.0
    acc = data.setdefault("meta", {}).setdefault("_run_ai_acc", [])
    acc.append({
        "task": task,
        "provider": "DeepSeek",
        "model": str(model_name or "deepseek-flash"),
        "input_tokens": in_tok,
        "cache_hit_tokens": hit_tok,
        "cache_miss_tokens": miss_tok,
        "output_tokens": out_tok,
        "total_tokens": in_tok + out_tok,
        "cost_usd": round(cost_usd, 6),
        "is_peak": is_peak,
    })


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


def scrape_hom_pe_and_history(url: str) -> tuple[float | None, dict[str, float]]:
    """Fetch latest daily Forward P/E and any embedded historical YYYY-MM series from HistoryOfMarket."""
    resp = safe_get(url, timeout=14)
    if not resp:
        return None, {}
    txt = resp.text
    latest: float | None = None
    patterns = [
        r"forward\s+P/E\s*\(daily\)\s*[:：]\s*(\d{1,2}\.\d{1,2})\s*[×xX]?",
        r"Latest\s+forward\s+P/E[^0-9]{0,30}(\d{1,2}\.\d{1,2})\s*[×xX]?",
        r"Current\s+Forward\s+P/E[^0-9]{0,30}(\d{1,2}\.\d{1,2})",
    ]
    for pat in patterns:
        m = re.search(pat, txt, re.I)
        if m:
            val = float(m.group(1))
            if 4 < val < 90:
                latest = round(val, 1)
                break

    # Extract any embedded historical date->P/E series (e.g. Plotly/Chart.js JSON arrays)
    hist_ym: dict[str, float] = {}
    for m in re.finditer(r'"(199\d|20[0-2]\d)-(\d{2})(?:-\d{2})?"[^0-9\[]{0,24}(\d{1,2}\.\d{1,2})', txt):
        ym = f"{m.group(1)}-{m.group(2)}"
        try:
            v = float(m.group(3))
            if 5.0 <= v <= 85.0:
                hist_ym[ym] = round(v, 1)
        except ValueError:
            continue
    return latest, hist_ym


def scrape_hom_html_pe(url: str) -> float | None:
    val, _ = scrape_hom_pe_and_history(url)
    return val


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
            skip_syms = {"CASH", "IQMM", "SGOV", "BIL", "SPAXX", "VMFXX", "NA", "N/A", "USD", "USDOLLAR"}
            for tr in soup.select("table tbody tr")[:35]:
                cols = [c.get_text(" ", strip=True) for c in tr.find_all("td")]
                if len(cols) >= 4:
                    # Typical columns: No., Symbol, Name, % Weight, Shares
                    sym_c = re.sub(r"[^A-Z0-9.\-]", "", cols[1].upper())
                    name_c = cols[2]
                    nm_l = name_c.lower()
                    if (
                        not sym_c
                        or sym_c in skip_syms
                        or "swap" in nm_l
                        or "treasury" in nm_l
                        or "money market" in nm_l
                        or "cash" in nm_l
                        or "future" in nm_l
                        or "u.s. dollar" in nm_l
                    ):
                        continue
                    w_m = re.search(r"(\d{1,2}\.\d{1,2})\s*%", " ".join(cols[3:]))
                    if w_m:
                        w_val = round(float(w_m.group(1)), 2)
                        if w_val > 0:
                            holdings.append({
                                "symbol": sym_c,
                                "name": name_c[:32],
                                "weight_pct": w_val,
                            })
                    if len(holdings) >= 25:
                        break
            if len(holdings) >= 3:
                out["holdings"] = holdings
    return out


def fetch_yfinance_etf_details(sym: str) -> dict[str, Any]:
    """Fetch quote, 52W DD, 60D vol, expense ratio, holdings, sectors, and full inception-to-today DAILY prices via yfinance."""
    res: dict[str, Any] = {}
    if yf is None:
        return res
    try:
        t = yf.Ticker(sym)
        info = getattr(t, "info", {}) or {}
        fi = getattr(t, "fast_info", None)
        hist_max_d = t.history(period="max", interval="1d", auto_adjust=False)

        daily_prices: dict[str, float] = {}
        monthly_prices: dict[str, float] = {}
        hist_close = None
        hist_prev = None
        high52 = None
        if hist_max_d is not None and len(hist_max_d) >= 1:
            closes = hist_max_d["Close"].dropna()
            for ts, val in closes.items():
                fval = float(val)
                if not math.isnan(fval) and fval > 0:
                    d_s = ts.strftime("%Y-%m-%d")
                    rv = round(fval, 2)
                    daily_prices[d_s] = rv
                    monthly_prices[d_s[:7]] = rv
            if len(closes) >= 1:
                hist_close = float(closes.iloc[-1])
                hist_prev = float(closes.iloc[-2]) if len(closes) >= 2 else hist_close
                high52 = float(closes.tail(252).max())
            # 60-trading-day annualized volatility
            if len(closes) >= 20:
                recent = closes.tail(61)
                rets = recent.pct_change().dropna()
                if len(rets) >= 10:
                    vol60 = float(rets.std()) * math.sqrt(252) * 100
                    res["vol_60d"] = round(vol60, 1)

        # Prefer real-time / official regularMarketPrice over potentially delayed daily history bar
        live_px = None
        for cand in (
            info.get("regularMarketPrice"),
            getattr(fi, "last_price", None) if fi is not None else None,
            hist_close,
        ):
            if isinstance(cand, (int, float)) and not math.isnan(float(cand)) and float(cand) > 0:
                live_px = float(cand)
                break

        prev_px = None
        for cand in (
            info.get("regularMarketPreviousClose"),
            info.get("previousClose"),
            getattr(fi, "previous_close", None) if fi is not None else None,
            hist_prev,
        ):
            if isinstance(cand, (int, float)) and not math.isnan(float(cand)) and float(cand) > 0:
                prev_px = float(cand)
                break

        if live_px is not None:
            res["price"] = round(live_px, 2)
            if prev_px and prev_px > 0:
                res["prev_close"] = round(prev_px, 2)
                res["chg_pct"] = round(((live_px - prev_px) / prev_px) * 100, 2)
            else:
                res["chg_pct"] = 0.0
            if high52 and high52 > 0:
                eff_high = max(high52, live_px)
                res["from_52w_high_pct"] = round(((live_px - eff_high) / eff_high) * 100, 1)

        if daily_prices:
            res["daily_prices"] = daily_prices
        if monthly_prices:
            res["monthly_prices"] = monthly_prices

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

        # Extract dividend history, Pay Dates (派息日), TTM yield %, YoY trend & 5Y annual after-tax trend
        try:
            today_d = dt.datetime.now(dt.timezone.utc).date()
            div_events: list[tuple[dt.date, float]] = []
            if hist_max_d is not None and "Dividends" in hist_max_d:
                divs = hist_max_d["Dividends"].dropna()
                for ts, dv in divs.items():
                    fdv = float(dv)
                    if not math.isnan(fdv) and fdv > 0:
                        d_obj = ts.date() if hasattr(ts, "date") else dt.date.fromisoformat(str(ts)[:10])
                        div_events.append((d_obj, fdv))
            div_events.sort(key=lambda x: x[0])

            def _snap_weekday_fwd(d_obj: dt.date) -> dt.date:
                if d_obj.weekday() == 5:
                    return d_obj + dt.timedelta(days=2)
                if d_obj.weekday() == 6:
                    return d_obj + dt.timedelta(days=1)
                return d_obj

            # StockAnalysis /dividend/ enrichment: parse embedded JS history array + BeautifulSoup table fallback
            sa_parsed_rows: list[tuple[dt.date, float, dt.date | None]] = []
            sa_lags: list[int] = []
            try:
                sa_resp = safe_get(f"https://stockanalysis.com/etf/{sym.lower()}/dividend/", timeout=12)
                if sa_resp and sa_resp.text:
                    stxt = sa_resp.text

                    # 1) Primary: StockAnalysis SvelteKit embedded JS objects:
                    # {dt:"2026-09-21",amt:"$0.75143",record:"2026-09-21",pay:"2026-10-08"}
                    for m_blk in re.finditer(r'\{[^{}]*dt:"(20\d{2}-\d{2}-\d{2})"[^{}]*amt:"\$?(\d+\.\d+)"[^{}]*\}', stxt):
                        try:
                            ex_d = dt.date.fromisoformat(m_blk.group(1))
                            amt_v = float(m_blk.group(2))
                            m_pay = re.search(r'pay:"(20\d{2}-\d{2}-\d{2})"', m_blk.group(0))
                            pay_d = dt.date.fromisoformat(m_pay.group(1)) if m_pay else None
                            sa_parsed_rows.append((ex_d, amt_v, pay_d))
                        except Exception:
                            continue

                    # 2) Fallback: BeautifulSoup HTML table rows (Ex-Date | Cash Amount | Record Date | Pay Date)
                    if not sa_parsed_rows:
                        sa_soup = BeautifulSoup(stxt, "html.parser")
                        for tr in sa_soup.select("table tbody tr")[:24]:
                            cols = [c.get_text(" ", strip=True) for c in tr.find_all("td")]
                            if len(cols) >= 2:
                                try:
                                    ex_d = dt.datetime.strptime(cols[0], "%b %d, %Y").date()
                                    amt_m = re.search(r"(\d+\.\d+)", cols[1])
                                    if not amt_m:
                                        continue
                                    amt_v = float(amt_m.group(1))
                                    pay_d = None
                                    if len(cols) >= 4 and re.match(r"^[A-Z][a-z]{2}\s+\d{1,2},\s+20\d{2}$", cols[3]):
                                        pay_d = dt.datetime.strptime(cols[3], "%b %d, %Y").date()
                                    sa_parsed_rows.append((ex_d, amt_v, pay_d))
                                except Exception:
                                    continue

                    for ex_d, amt_v, pay_d in sa_parsed_rows:
                        if pay_d is not None:
                            lag = (pay_d - ex_d).days
                            if 1 <= lag <= 45:
                                sa_lags.append(lag)
            except Exception:
                pass

            pay_lag_days = sorted(sa_lags[:8])[len(sa_lags[:8]) // 2] if sa_lags else 7

            # Merge yfinance (split-adjusted history) and StockAnalysis (confirmed pay dates & upcoming announcements)
            merged_divs: list[dict[str, Any]] = [
                {"ex_d": ex_d, "amt": float(amt), "pay_d": None, "pay_confirmed": False}
                for ex_d, amt in div_events
            ]
            for sa_ex, sa_amt, sa_pay in sa_parsed_rows:
                candidates = [e for e in merged_divs if abs((e["ex_d"] - sa_ex).days) <= 3]
                best = min(candidates, key=lambda e: abs((e["ex_d"] - sa_ex).days)) if candidates else None
                if best is not None:
                    if sa_pay is not None:
                        best["pay_d"] = sa_pay
                        best["pay_confirmed"] = True
                    if sa_amt > 0 and ((sa_pay is not None and sa_pay >= today_d) or sa_ex >= today_d - dt.timedelta(days=14)):
                        best["amt"] = sa_amt
                elif sa_amt > 0:
                    merged_divs.append({
                        "ex_d": sa_ex,
                        "amt": sa_amt,
                        "pay_d": sa_pay,
                        "pay_confirmed": sa_pay is not None,
                    })

            for e in merged_divs:
                if e["pay_d"] is None:
                    e["pay_d"] = _snap_weekday_fwd(e["ex_d"] + dt.timedelta(days=pay_lag_days))

            by_pay: dict[dt.date, dict[str, Any]] = {}
            for e in merged_divs:
                pd = e["pay_d"]
                prev = by_pay.get(pd)
                if prev is None or (e["pay_confirmed"], e["ex_d"]) >= (prev["pay_confirmed"], prev["ex_d"]):
                    by_pay[pd] = e
            merged_divs = sorted(by_pay.values(), key=lambda e: (e["pay_d"], e["ex_d"]))

            # Check yfinance info.exDividendDate for announced upcoming ex-date
            yf_next_ex: dt.date | None = None
            raw_ex = info.get("exDividendDate")
            if isinstance(raw_ex, (int, float)) and raw_ex > 0:
                try:
                    cand_ex = dt.datetime.fromtimestamp(float(raw_ex), tz=dt.timezone.utc).date()
                    if cand_ex >= today_d:
                        yf_next_ex = cand_ex
                except Exception:
                    pass

            tax_rate_pct = 15.0 if sym.endswith(".L") else 30.0
            keep_mult = 1.0 - (tax_rate_pct / 100.0)

            cutoff_1y = today_d - dt.timedelta(days=365)
            cutoff_2y = today_d - dt.timedelta(days=730)
            ttm_div = sum(a for d, a in div_events if cutoff_1y < d <= today_d)
            prev_ttm_div = sum(a for d, a in div_events if cutoff_2y < d <= cutoff_1y)
            yoy_pct = round(((ttm_div / prev_ttm_div) - 1.0) * 100.0, 1) if (ttm_div > 0 and prev_ttm_div > 0) else None

            # Annualized 10-year dividend trend (total $/share, after-tax $/share & after-tax yield % per calendar year)
            by_yr: dict[int, float] = {}
            for d, a in div_events:
                by_yr[d.year] = by_yr.get(d.year, 0.0) + a
            yr_px: dict[int, list[float]] = {}
            for ym_k, pv in monthly_prices.items():
                try:
                    y_int = int(ym_k[:4])
                    yr_px.setdefault(y_int, []).append(float(pv))
                except Exception:
                    pass
            cur_yr = today_d.year
            annual_trend = []
            for yr in range(cur_yr - 9, cur_yr + 1):
                if yr not in by_yr:
                    continue
                g_amt = round(by_yr[yr], 4)
                n_amt = round(g_amt * keep_mult, 4)
                px_list = yr_px.get(yr) or []
                ref_px = (sum(px_list) / len(px_list)) if px_list else (live_px or 0.0)
                n_yld = round((n_amt / ref_px) * 100.0, 2) if ref_px > 0 else None
                annual_trend.append({
                    "y": str(yr),
                    "amt": g_amt,
                    "net_amt": n_amt,
                    "net_yield_pct": n_yld,
                    "is_partial": (yr == cur_yr and (today_d.month < 12 or today_d.day < 31)),
                })

            # Infer payout frequency & median interval from last 8 payouts
            ex_sorted = sorted(merged_divs, key=lambda e: e["ex_d"])
            gaps = [
                (ex_sorted[i]["ex_d"] - ex_sorted[i - 1]["ex_d"]).days
                for i in range(max(1, len(ex_sorted) - 8), len(ex_sorted))
                if (ex_sorted[i]["ex_d"] - ex_sorted[i - 1]["ex_d"]).days > 10
            ]
            med_gap = sorted(gaps)[len(gaps) // 2] if gaps else 91
            if med_gap <= 45:
                freq_zh, cadence_days, per_yr = "月配", 30, 12
            elif med_gap <= 125:
                freq_zh, cadence_days, per_yr = "季配", 91, 4
            elif med_gap <= 220:
                freq_zh, cadence_days, per_yr = "半年配", 182, 2
            else:
                freq_zh, cadence_days, per_yr = "年配", 365, 1

            # Partition strictly by Pay Date around today_d so unpaid post-ex-date dividends never appear as last paid
            paid_divs = [e for e in merged_divs if e["pay_d"] < today_d]
            upcoming_divs = [e for e in merged_divs if e["pay_d"] >= today_d]

            last_ex_date = paid_divs[-1]["ex_d"].isoformat() if paid_divs else None
            last_pay_date = paid_divs[-1]["pay_d"].isoformat() if paid_divs else None
            last_div_amt = round(paid_divs[-1]["amt"], 4) if paid_divs else 0.0

            # Determine upcoming Pay Date (派息日) & amount (confirmed vs estimated)
            next_ex_date: str | None = None
            next_pay_date: str | None = None
            next_div_amt: float = 0.0
            is_estimated = True

            if upcoming_divs:
                nxt = upcoming_divs[0]
                next_ex_date = nxt["ex_d"].isoformat()
                next_pay_date = nxt["pay_d"].isoformat()
                next_div_amt = round(nxt["amt"], 4)
                is_estimated = not nxt["pay_confirmed"]
            elif yf_next_ex is not None:
                next_ex_date = yf_next_ex.isoformat()
                next_pay_date = _snap_weekday_fwd(yf_next_ex + dt.timedelta(days=pay_lag_days)).isoformat()
                next_div_amt = round(last_div_amt or (ttm_div / per_yr if ttm_div > 0 else 0.0), 4)
                is_estimated = True
            elif paid_divs:
                est_ex = paid_divs[-1]["ex_d"] + dt.timedelta(days=cadence_days)
                est_pay = _snap_weekday_fwd(est_ex + dt.timedelta(days=pay_lag_days))
                while est_pay < today_d:
                    est_ex = est_ex + dt.timedelta(days=cadence_days)
                    est_pay = _snap_weekday_fwd(est_ex + dt.timedelta(days=pay_lag_days))
                next_ex_date = _snap_weekday_fwd(est_ex).isoformat()
                next_pay_date = est_pay.isoformat()
                next_div_amt = round(last_div_amt or (ttm_div / per_yr if ttm_div > 0 else 0.0), 4)
                is_estimated = True

            yield_pct = None
            if ttm_div > 0 and live_px and live_px > 0:
                yield_pct = round((ttm_div / live_px) * 100.0, 2)
            else:
                raw_y = info.get("yield") or info.get("trailingAnnualDividendYield")
                if isinstance(raw_y, (int, float)) and raw_y > 0:
                    yield_pct = round(float(raw_y) * (100.0 if raw_y < 0.5 else 1.0), 2)

            net_yield_pct = round(yield_pct * keep_mult, 2) if yield_pct is not None else None

            if merged_divs or yield_pct is not None:
                res["dividend"] = {
                    "freq": freq_zh,
                    "tax_rate_pct": tax_rate_pct,
                    "pay_lag_days": pay_lag_days,
                    "ttm_div": round(ttm_div, 4),
                    "prev_ttm_div": round(prev_ttm_div, 4),
                    "yield_pct": yield_pct,
                    "net_yield_pct": net_yield_pct,
                    "yoy_pct": yoy_pct,
                    "last_ex_date": last_ex_date,
                    "last_pay_date": last_pay_date,
                    "last_div_amt": last_div_amt,
                    "next_ex_date": next_ex_date,
                    "next_pay_date": next_pay_date,
                    "next_div_amt": next_div_amt,
                    "is_estimated": is_estimated,
                    "annual_trend": annual_trend,
                }
        except Exception as exc:
            print(f"[WARN] dividend parse {sym}: {exc}")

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
            hist = t.history(period="5y" if key == "VIX" else "5d")
            if hist is not None and len(hist) >= 1:
                closes = hist["Close"].dropna()
                close = float(closes.iloc[-1])
                prev = float(closes.iloc[-2]) if len(closes) >= 2 else close
                chg = round(((close - prev) / prev) * 100, 2) if prev else 0.0
                q = data["market_quotes"].setdefault(key, {})
                q["price"] = round(close, 2)
                q["chg_pct"] = chg
                ok_idx += 1
                if key == "VIX":
                    last_idx = closes.index[-1]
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

                    # Build compact 5Y series: weekly points older than 180d + daily points for last 180d
                    cutoff_daily = (dt.date.fromisoformat(vix_date) - dt.timedelta(days=180)).isoformat()
                    compact_hist: list[dict[str, Any]] = []
                    weekly_bucket: dict[str, dict[str, Any]] = {}
                    for ts, val in closes.items():
                        d_s = ts.strftime("%Y-%m-%d")
                        v_f = round(float(val), 2)
                        if d_s < cutoff_daily:
                            iso_y, iso_w, _ = dt.date.fromisoformat(d_s).isocalendar()
                            weekly_bucket[f"{iso_y}-W{iso_w:02d}"] = {"d": d_s, "v": v_f}
                        else:
                            compact_hist.append({"d": d_s, "v": v_f})
                    full_hist = sorted(weekly_bucket.values(), key=lambda x: x["d"]) + compact_hist
                    if full_hist:
                        vix_obj["history"] = full_hist

                    # Recompute live 52W, YTD, 1Y ago, 5Y ago stats from 5Y series
                    last_252 = closes.tail(252)
                    if len(last_252) >= 20:
                        low_idx = last_252.idxmin()
                        vix_obj["low_52w"] = round(float(last_252.min()), 2)
                        vix_obj["low_52w_date"] = low_idx.strftime("%Y-%m-%d")
                        vix_obj["high_52w"] = round(float(last_252.max()), 2)
                        if "High" in hist:
                            vix_obj["high_52w_intraday"] = round(float(hist["High"].tail(252).max()), 2)
                        vix_obj["one_year_ago"] = round(float(last_252.iloc[0]), 2)
                    ytd_slice = closes[closes.index.strftime("%Y") == vix_date[:4]]
                    if len(ytd_slice) >= 5:
                        vix_obj["avg_2026"] = round(float(ytd_slice.mean()), 2)
                    if len(closes) >= 250:
                        vix_obj["five_years_ago"] = round(float(closes.iloc[0]), 2)
                    vix_status = f"ok ({round(close, 2)}, {len(full_hist)} pts 5Y, {vix_date})"
        except Exception as exc:
            print(f"[WARN] index {sym}: {exc}")

    # Fetch that day's spot USD/HKD FX rate via yfinance (HKD=X)
    fx_tag = ""
    try:
        fx_hist = yf.Ticker("HKD=X").history(period="5d")
        if fx_hist is not None and len(fx_hist) >= 1:
            fx_closes = fx_hist["Close"].dropna()
            if len(fx_closes) >= 1:
                fx_val = float(fx_closes.iloc[-1])
                if 7.5 < fx_val < 8.1:
                    fx_idx = fx_closes.index[-1]
                    fx_date = fx_idx.strftime("%Y-%m-%d") if hasattr(fx_idx, "strftime") else today_str
                    data.setdefault("meta", {})["usd_hkd"] = round(fx_val, 4)
                    data["meta"]["usd_hkd_date"] = fx_date
                    fx_tag = f", USD/HKD {fx_val:.4f}"
    except Exception as exc:
        print(f"[WARN] FX HKD=X: {exc}")

    return f"ok ({ok_idx}/4 indices{fx_tag})", vix_status


HISTORICAL_MARKET_EVENTS: dict[str, dict[str, Any]] = {
    # 1999–2005: Dot-Com Bubble, 9/11 & Post-Bubble Recovery (14 events)
    "1999-11": {"dir": "up", "title": "千禧年科網浪潮加速・納指飆升", "detail": "互聯網與晶片資本開支狂潮推動納指 100 單月急升逾 16%，進入泡沫衝頂階段。"},
    "2000-03": {"dir": "down", "title": "科網泡沫觸頂・納指 100 估值破 60×", "detail": "美聯儲連續加息疊加微軟反壟斷衝擊，納指見歷史泡沫高點後展開 2 年半熊市。"},
    "2000-06": {"dir": "up", "title": "科網首波急跌後強勢技術反彈", "detail": "美聯儲放緩加息步伐觸發超跌回補，納指 100 單月反彈逾 16%。"},
    "2000-11": {"dir": "down", "title": "科網盈利崩潰・納指單月重挫 22%", "detail": "大批互聯網企業現金耗盡且科技龍頭下修財測，成長股估值腰斬。"},
    "2001-04": {"dir": "up", "title": "美聯儲盤中突襲減息 50bps 救市", "detail": "格林斯潘意外盤中緊急減息緩解衰退恐慌，納指 100 單月暴彈逾 17%。"},
    "2001-09": {"dir": "down", "title": "911 事件衝擊美股重開急挫", "detail": "紐約證交所停市四日後重開，航空、科技與成長股遭遇恐慌性拋售。"},
    "2001-11": {"dir": "up", "title": "911 恐慌出清＋連環減息觸發反彈", "detail": "聯儲局把利率降至 40 年低位，科技與半導體板塊單月大漲逾 14%。"},
    "2002-07": {"dir": "down", "title": "WorldCom 財報造假破產重創信心", "detail": "史上最大會計醜聞引爆企業誠信危機，美股再探深底。"},
    "2002-10": {"dir": "up", "title": "科網熊市築底反彈（自高點回調 78%）", "detail": "企業盈利出清與極度悲觀後單月強彈逾 18%，開啟 2003–2007 科技復甦週期。"},
    "2003-04": {"dir": "up", "title": "伊拉克戰局明朗＋科技盈利觸底復甦", "detail": "地緣不確定性落地疊加企業 IT 支出回溫，納指 100 單月大漲逾 11%。"},
    "2003-10": {"dir": "up", "title": "寬頻普及＋科技龍頭季報大超預期", "detail": "英特爾、微軟與網路股業績強勁確認盈利復甦，納指單月升逾 8%。"},
    "2004-07": {"dir": "down", "title": "聯儲局重啟加息＋晶片庫存調整", "detail": "貨幣政策轉緊疊加半導體下修指引，納指 100 單月回調逾 7%。"},
    "2004-11": {"dir": "up", "title": "Google 財報大捷＋美國大選落幕", "detail": "Google 上市後首份亮眼業績確認搜尋引擎變現力，帶動納指與晶片股走高。"},
    "2005-11": {"dir": "up", "title": "iPod 熱賣＋年終科技消費季強勁", "detail": "消費電子換機潮與半導體出貨加速，推動納指 100 創 4 年新高。"},
    # 2006–2014: GFC, QE Era & Mobile/Cloud Inflection (18 events)
    "2006-05": {"dir": "down", "title": "聯儲局連續第 16 次加息至 5.0%", "detail": "高利率疊加通脹憂慮壓抑高成長板塊，納指 100 單月急回約 7%。"},
    "2006-10": {"dir": "up", "title": "聯儲局暫停加息・科技財報領漲", "detail": "利率見頂預期確立且蘋果與微軟業績超預期，納指 100 強勢突破。"},
    "2007-09": {"dir": "up", "title": "初代 iPhone 熱銷＋聯儲局緊急減息 50bps", "detail": "蘋果引領行動互聯網浪潮疊加聯儲局救市減息，納指創 6 年新高。"},
    "2007-11": {"dir": "down", "title": "次貸資產減記浮現・金融風險外溢", "detail": "華爾街銀行接連爆出百億次貸虧損，拖累風險資產自高點轉弱。"},
    "2008-01": {"dir": "down", "title": "次貸危機蔓延・美聯儲緊急減息 75bps", "detail": "銀行次貸巨虧擴大引發衰退恐慌，科技與半導體開年單月急挫逾 11%。"},
    "2008-09": {"dir": "down", "title": "雷曼兄弟破產・全球金融海嘯爆發", "detail": "次貸危機演變為全球信貸凍結，納指與半導體單季腰斬、NTM P/E 殺至 11×。"},
    "2008-10": {"dir": "down", "title": "全球股災蔓延・流動性極端枯竭", "detail": "TARP 救市初期市場仍高度恐慌，納指 100 單月再重挫逾 16%。"},
    "2009-03": {"dir": "up", "title": "金融海嘯築底＋聯儲局啟動 QE1", "detail": "零利率疊加首輪量化寬鬆穩住銀行體系，開啟美股史詩級長牛起點。"},
    "2009-07": {"dir": "up", "title": "科技巨頭 Q2 財報全面勝預期", "detail": "蘋果、英特爾與高通業績驗證需求觸底反彈，納指單月急漲逾 8%。"},
    "2010-05": {"dir": "down", "title": "歐債危機＋「506 美股閃崩」", "detail": "希臘債務危機疊加演算法閃崩引發盤中重挫，納指單月回調逾 7%。"},
    "2010-09": {"dir": "up", "title": "聯儲局預告 QE2・蘋果與晶片領漲", "detail": "新一輪寬鬆預期疊加 iPad／智慧機出貨爆發，納指單月急升 13%。"},
    "2011-08": {"dir": "down", "title": "美國 AAA 信評遭標普降級＋歐債危機", "detail": "美債首次失守 AAA 評級疊加歐債蔓延，科技與晶片股回調至 11× P/E 低谷。"},
    "2011-10": {"dir": "up", "title": "歐元區峰會救市＋二次衰退憂慮消退", "detail": "歐洲銀行資本重組協議落地疊加美國數據回穩，納指單月反彈逾 10%。"},
    "2012-01": {"dir": "up", "title": "蘋果破紀錄財報＋歐央 LTRO 流動性救市", "detail": "歐洲銀行危機緩解疊加蘋果單季獲利井噴，納指開年大漲逾 10%。"},
    "2012-09": {"dir": "up", "title": "聯儲局宣布 QE3 無限量化寬鬆", "detail": "每月 400–850 億美元購債壓低長債息，推動美股估值與科技巨頭重估。"},
    "2013-06": {"dir": "down", "title": "柏南克「縮減恐慌（Taper Tantrum）」", "detail": "聯儲局暗示年底縮減購債引發 10 年美債息急升，高估值板塊震盪回調。"},
    "2013-10": {"dir": "up", "title": "美國政府停擺落幕＋雲端盈利爆發", "detail": "債務上限危機解除疊加亞馬遜、Google 財報亮眼，納指創 13 年新高。"},
    "2014-10": {"dir": "up", "title": "QE3 順利退場＋雲端與 iPhone 6 爆發", "detail": "貨幣退場未傷及基本面，雲端與智慧機換機潮推動納指創 14 年新高。"},
    # 2015–2020: China Shock, Trade War & COVID V-Recovery (13 events)
    "2015-08": {"dir": "down", "title": "人民幣「811 匯改」引發全球閃崩", "detail": "中國意外讓人民幣貶值觸發全球避險情緒，美股納指單月急挫近 7%。"},
    "2015-10": {"dir": "up", "title": "科技巨頭（FAANG）財報井噴強勢反彈", "detail": "亞馬遜雲端 AWS、微軟與 Alphabet 季報大勝預期，納指單月急彈逾 11%。"},
    "2016-01": {"dir": "down", "title": "油價崩盤＋中國熔斷重創成長股", "detail": "WTI 油價跌破 $30 疊加中國股市熔斷，納指開年單月重挫近 8%。"},
    "2016-07": {"dir": "up", "title": "英國脫歐恐慌消退・科技巨頭領漲", "detail": "脫歐公投衝擊迅速消化，蘋果、亞馬遜與晶片業績亮眼帶動納指急升。"},
    "2017-01": {"dir": "up", "title": "減稅基建預期＋半導體超級週期啟動", "detail": "記憶體與資料中心需求爆發帶動費半與納指開年強勢上攻。"},
    "2017-12": {"dir": "up", "title": "美國《減稅與就業法案》正式落地", "detail": "企業所得稅率由 35% 大降至 21%，大幅推升美股 2018 年 EPS 預期。"},
    "2018-10": {"dir": "down", "title": "鮑威爾鷹派發言＋中美關稅憂慮", "detail": "聯儲局稱距中性利率「還很遠」，科技成長股單月急瀉近 9%。"},
    "2018-12": {"dir": "down", "title": "聯儲局堅持縮表・聖誕夜恐慌", "detail": "聯儲局如期加息並堅持自動縮表，納指自高點回調逾 20% 逼近熊市邊緣。"},
    "2019-01": {"dir": "up", "title": "鮑威爾「鴿派轉向」暫停加息", "detail": "聯儲局承諾保持耐心並停止加息，科技與動能板塊強勢 V 型反彈。"},
    "2019-05": {"dir": "down", "title": "中美貿易戰升級・華為禁令衝擊晶片", "detail": "美國將華為列入實體清單並加徵關稅，半導體與納指單月顯著回落。"},
    "2019-12": {"dir": "up", "title": "中美達成第一階段貿易協議", "detail": "關稅風險暫時落地疊加聯儲局三次預防性減息，科技與晶片股創高。"},
    "2020-03": {"dir": "down", "title": "新冠疫情大流行・美股四次熔斷", "detail": "全球封城引發流動性衝擊，美股急瀉；聯儲局緊急降至零利率。"},
    "2020-04": {"dir": "up", "title": "無限量 QE 與財政刺激引爆 V 彈", "detail": "史無前例寬鬆疊加雲端居家紅利，大型科技與晶片股單月暴漲逾 15%。"},
    "2020-11": {"dir": "up", "title": "輝瑞／Moderna 疫苗有效率破 90%", "detail": "新冠疫苗重大突破疊加美國大選落幕，納指單月飆升逾 11%。"},
    # 2021–2026: Rate-Hike Bear Market & AI CapEx Supercycle (15 events)
    "2021-11": {"dir": "up", "title": "雲端與晶片業績超預期・見週期高位", "detail": "超寬鬆流動性尾聲疊加科技龍頭強勁季報，納指與費半刷週期高點。"},
    "2022-01": {"dir": "down", "title": "聯儲局轉鷹預告加息與縮表", "detail": "通脹失控迫使聯儲局放棄「暫時性」說法，高估值科技股開年重挫近 9%。"},
    "2022-04": {"dir": "down", "title": "激進加息 50–75bps 預期暴力殺估值", "detail": "高通脹迫使聯儲局加速緊縮，納指單月重挫逾 13%、科技與晶片股大跌。"},
    "2022-06": {"dir": "down", "title": "CPI 衝上 9.1%・暴力加息 75bps", "detail": "聯儲局 28 年來首度單次加息 75bps，美股正式跌入深度熊市。"},
    "2022-09": {"dir": "down", "title": "傑克森霍爾鷹派重申「Higher for Longer」", "detail": "鮑威爾強調不惜代價抗通脹，科技與半導體股單月再挫逾 10% 探底。"},
    "2022-11": {"dir": "up", "title": "通脹見頂訊號＋ChatGPT 問世", "detail": "核心 CPI 低於預期且 ChatGPT 橫空出世，成為本輪 AI 長牛起點。"},
    "2023-05": {"dir": "up", "title": "NVIDIA AI 財測大超預期 50%", "detail": "輝達單季財測震撼華爾街，正式引爆全球 AI 算力與半導體主升浪。"},
    "2023-11": {"dir": "up", "title": "通脹降溫＋聯儲局加息週期見頂", "detail": "10 年美債息自 5% 急挫，科技股與動能股單月大漲逾 10%。"},
    "2024-08": {"dir": "down", "title": "日圓套息平倉＋非農轉弱閃崩", "detail": "日本央行加息疊加美國非農失色，VIX 盤中飆破 65 後急速修復。"},
    "2024-09": {"dir": "up", "title": "聯儲局一口氣減息 50bps", "detail": "軟著陸預期確立且寬鬆週期重啟，支撐納指與動能板塊續創高。"},
    "2024-11": {"dir": "up", "title": "美國大選落幕＋放鬆監管預期", "detail": "減稅延續與 AI 基建政策預期提振風險偏好，美股強勢走高。"},
    "2025-01": {"dir": "down", "title": "DeepSeek-R1 衝擊 AI 算力敘事", "detail": "低成本開源推理模型引發算力重估，NVIDIA 單日重挫 17% 拖累晶片股。"},
    "2025-04": {"dir": "down", "title": "「對等關稅」衝擊全球股市急挫", "detail": "超預期關稅引發兩日急瀉、VIX 飆破 50，隨後 90 天暫緩觸發 V 彈。"},
    "2025-05": {"dir": "up", "title": "關稅階段性降溫＋AI 財報超預期", "detail": "四大雲端巨頭維持高 CapEx，科技與半導體強勢收復失地。"},
    "2026-03": {"dir": "down", "title": "美伊衝突升溫推高油價與通脹憂慮", "detail": "地緣風險推高油價與債息，納指一度急回調近 13% 後於 4 月修復。"},
    "2026-06": {"dir": "up", "title": "AI 資本開支創高・費半刷歷史新高", "detail": "Blackwell 放量與 SpaceX IPO 提振科技情緒，費半創歷史高點。"},
    "2026-11": {"dir": "down", "title": "黃仁勳辭職醜聞風暴＋聯儲局鷹派加息", "detail": "NVIDIA CEO 黃仁勳 11/12 辭職（11/23 復職並出席國會聽證），疊加聯儲局鷹派加息預期，費半連兩月急挫、納指回調逾 18%。"},
}

# Verified multi-decade NTM Forward P/E cycle anchors (1999-2014) back to ETF inceptions:
# QQQ (Mar 1999, 27Y+), QLD (Jun 2006, 20Y+), USD (Jan 2007, 20Y), VOO (Sep 2010, 16Y+)
HISTORICAL_PE_ANCHORS_1999_2014: list[dict[str, Any]] = [
    {"d": "1999-03", "qqq": 44.0, "era": "QQQ 上市・科網浪潮初期"},
    {"d": "1999-12", "qqq": 58.0, "era": "千禧年科網泡沫加速"},
    {"d": "2000-03", "qqq": 63.0, "era": "科網泡沫估值歷史頂部"},
    {"d": "2000-12", "qqq": 42.0, "era": "科網泡沫首波殺估值"},
    {"d": "2001-09", "qqq": 28.5, "era": "911 衝擊與盈利衰退"},
    {"d": "2002-10", "qqq": 21.5, "era": "科網熊市築底"},
    {"d": "2003-12", "qqq": 28.0, "era": "2003 科技反彈修復"},
    {"d": "2004-12", "qqq": 25.0, "era": "企業盈利追上估值"},
    {"d": "2005-12", "qqq": 22.8, "era": "中段溫和擴張"},
    {"d": "2006-06", "qqq": 20.5, "era": "QLD 2× 納指 ETF 上市"},
    {"d": "2007-01", "qqq": 21.2, "usd": 19.5, "era": "USD 2× 半導體 ETF 上市"},
    {"d": "2007-10", "qqq": 22.0, "usd": 18.8, "era": "金融海嘯前週期高點"},
    {"d": "2008-06", "qqq": 17.8, "usd": 14.5, "era": "次貸危機擴散"},
    {"d": "2008-11", "qqq": 11.8, "usd": 10.2, "era": "雷曼海嘯極端估值谷底"},
    {"d": "2009-03", "qqq": 12.6, "usd": 11.0, "era": "海嘯築底＋QE1 啟動"},
    {"d": "2009-12", "qqq": 17.5, "usd": 17.2, "era": "海嘯後首年強勢反彈"},
    {"d": "2010-09", "qqq": 14.8, "usd": 12.8, "voo": 12.2, "era": "VOO 標普 500 ETF 上市"},
    {"d": "2010-12", "qqq": 15.2, "usd": 13.8, "voo": 13.0, "era": "QE2 支撐復甦"},
    {"d": "2011-09", "qqq": 11.6, "usd": 10.8, "voo": 10.9, "era": "美債降評＋歐債危機低谷"},
    {"d": "2012-06", "qqq": 13.0, "usd": 12.2, "voo": 12.1, "era": "行動網路盈利爆發"},
    {"d": "2012-12", "qqq": 13.4, "usd": 13.0, "voo": 12.7, "era": "QE3 溫和重估"},
    {"d": "2013-06", "qqq": 14.8, "usd": 14.2, "voo": 14.0, "era": "縮減恐慌後重啟上行"},
    {"d": "2013-12", "qqq": 17.0, "usd": 15.4, "voo": 15.3, "era": "美股全面估值擴張"},
    {"d": "2014-06", "qqq": 17.8, "usd": 16.0, "voo": 15.8, "era": "雲端與智慧機主升段"},
    {"d": "2014-12", "qqq": 18.5, "usd": 16.2, "voo": 16.4, "era": "QE 退場・穩健上行"},
]

ETF_INCEPTION_YM: dict[str, str] = {
    "QQQ": "1999-03",
    "QLD": "2006-06",
    "USD": "2007-01",
    "VOO": "2010-09",
    "SPMO": "2015-10",
}


def _ym_to_int(ym: str) -> int:
    return int(ym[:4]) * 12 + int(ym[5:7])


def _int_to_ym(m_idx: int) -> str:
    y, m = divmod(m_idx - 1, 12)
    return f"{y:04d}-{m + 1:02d}"


def densify_pe_history_monthly(hist_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expand sparse quarterly YYYY-MM rows into full monthly YYYY-MM continuity while preserving all anchors & daily rows."""
    if not hist_rows:
        return hist_rows
    monthly_by_d: dict[str, dict[str, Any]] = {}
    daily_rows: list[dict[str, Any]] = []
    for r in hist_rows:
        d = str(r.get("d", ""))
        if len(d) == 7:
            monthly_by_d[d] = r
        elif len(d) == 10:
            daily_rows.append(r)

    if not monthly_by_d:
        return hist_rows

    ym_keys = sorted(monthly_by_d.keys())
    start_m = _ym_to_int(ym_keys[0])
    end_m = _ym_to_int(ym_keys[-1])
    if daily_rows:
        first_daily_ym = min(r["d"][:7] for r in daily_rows)
        end_m = min(end_m, _ym_to_int(first_daily_ym) - 1)

    dense_monthly: list[dict[str, Any]] = []
    for mi in range(start_m, max(start_m, end_m) + 1):
        ym = _int_to_ym(mi)
        if ym in monthly_by_d:
            dense_monthly.append(monthly_by_d[ym])
        else:
            dense_monthly.append({"d": ym})

    daily_rows.sort(key=lambda x: x["d"])
    return dense_monthly + daily_rows


def _row_day_ordinal(d_str: str) -> int:
    if len(d_str) >= 10:
        try:
            return dt.date.fromisoformat(d_str[:10]).toordinal()
        except Exception:
            pass
    try:
        return dt.date(int(d_str[:4]), int(d_str[5:7]), 28).toordinal()
    except Exception:
        return 730000


def interpolate_missing_pe_monthly(
    hist_rows: list[dict[str, Any]],
    sk: str,
    px_key: str,
    is_lev: bool = False,
) -> None:
    """Fill intermediate monthly/weekly/daily NTM P/E between anchor points using calendar-time price-anchored EPS interpolation."""
    anchors = [i for i, r in enumerate(hist_rows) if isinstance(r.get(sk), (int, float)) and r[sk] > 0]
    if len(anchors) < 2:
        return
    ords = [_row_day_ordinal(str(r.get("d", ""))) for r in hist_rows]
    damp = 0.5 if is_lev else 1.0
    for seg in range(len(anchors) - 1):
        i0, i1 = anchors[seg], anchors[seg + 1]
        if i1 - i0 <= 1:
            continue
        r0, r1 = hist_rows[i0], hist_rows[i1]
        pe0, pe1 = float(r0[sk]), float(r1[sk])
        px0 = r0.get(px_key)
        px1 = r1.get(px_key)
        has_anchor_px = isinstance(px0, (int, float)) and px0 > 0 and isinstance(px1, (int, float)) and px1 > 0
        if has_anchor_px:
            eff_px0 = float(px0)
            eff_px1 = float(px0) * ((float(px1) / float(px0)) ** damp)
            eps0 = eff_px0 / pe0
            eps1 = eff_px1 / pe1
        day_span = max(1, ords[i1] - ords[i0])
        # Slightly wider band on short intra-month spans so intra-month flash crashes reflect cleanly in daily P/E
        lo_mult = 0.65 if day_span <= 45 else 0.72
        hi_mult = 1.35 if day_span <= 45 else 1.28
        lo_pe = min(pe0, pe1) * lo_mult
        hi_pe = max(pe0, pe1) * hi_mult

        for k in range(i0 + 1, i1):
            rk = hist_rows[k]
            if isinstance(rk.get(sk), (int, float)) and rk[sk] > 0:
                continue
            alpha = max(0.0, min(1.0, (ords[k] - ords[i0]) / float(day_span)))
            pxk = rk.get(px_key)
            if has_anchor_px and isinstance(pxk, (int, float)) and pxk > 0:
                eff_pxk = float(px0) * ((float(pxk) / float(px0)) ** damp)
                epsk = eps0 + alpha * (eps1 - eps0)
                pe_est = eff_pxk / epsk if epsk > 0 else (pe0 + alpha * (pe1 - pe0))
                pe_est = max(lo_pe, min(hi_pe, pe_est))
            else:
                pe_est = pe0 + alpha * (pe1 - pe0)
            rk[sk] = round(pe_est, 1)


def update_portfolio(data: dict[str, Any], active_etfs: list[str], benchmark: str, today_str: str) -> tuple[str, str]:
    """Fetch live quotes, holdings, sectors, and 3-tier multi-resolution (2Y daily / 2-5Y weekly / 5Y+ monthly) Price & NTM P/E."""
    hom_qqq, hom_qqq_hist = scrape_hom_pe_and_history("https://historyofmarket.com/nasdaq/ndx-forward-pe/")
    hom_voo, hom_voo_hist = scrape_hom_pe_and_history("https://historyofmarket.com/sp500/forward-pe/")
    hom_usd, hom_usd_hist = scrape_hom_pe_and_history("https://historyofmarket.com/semi/semi-fwdpe/")
    hom_pe = {
        "QQQ": hom_qqq,
        "VOO": hom_voo,
        "SPY": hom_voo,
        "IVV": hom_voo,
        "USD": hom_usd,
        "QLD": hom_qqq,
    }

    existing_catalog = data.get("etf_catalog", {})
    existing_quotes = data.get("market_quotes", {})

    # Authoritative live per-share prices from user's Google Sheet "Beta" (=GOOGLEFINANCE)
    sheet_prices: dict[str, float] = {}
    for h in (data.get("portfolio_sheet") or {}).get("holdings") or []:
        tk = str(h.get("ticker", "")).upper()
        sp = h.get("sheet_price")
        if tk and isinstance(sp, (int, float)) and sp > 0:
            sheet_prices[tk] = round(float(sp), 2)

    # 1. Fetch yfinance (2Y daily + 5Y weekly + max monthly) and StockAnalysis holdings for all active ETFs upfront
    yf_details_map: dict[str, dict[str, Any]] = {}
    sa_details_map: dict[str, dict[str, Any]] = {}
    for sym in active_etfs:
        yf_details_map[sym] = fetch_yfinance_etf_details(sym)
        sa_details_map[sym] = scrape_stockanalysis_etf(sym)

    # 2. Maintain authoritative monthly P/E anchors + real daily live P/E snapshots (idempotent across runs!)
    pe_keys_known = {"qqq", "spmo", "usd", "qld", "voo"} | {s.lower() for s in active_etfs}
    monthly_anchors: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in (data.get("etf_pe_monthly_anchors") or {}).items() if isinstance(v, dict)
    }
    live_days: dict[str, dict[str, Any]] = {
        k: dict(v) for k, v in (data.get("etf_pe_live_days") or {}).items() if isinstance(v, dict)
    }
    raw_hist = list(data.get("etf_ntm_pe_history", []))
    if not monthly_anchors:
        for r in raw_hist:
            d_k = str(r.get("d", ""))
            if len(d_k) == 7:
                keep = {k: v for k, v in r.items() if k == "era" or (k in pe_keys_known and isinstance(v, (int, float)))}
                if keep:
                    monthly_anchors[d_k] = keep
            elif len(d_k) == 10 and "每日自動追蹤" in str(r.get("era") or ""):
                keep = {k: v for k, v in r.items() if k == "era" or (k in pe_keys_known and isinstance(v, (int, float)))}
                if keep:
                    live_days[d_k] = keep

    for anc in HISTORICAL_PE_ANCHORS_1999_2014:
        ym = anc["d"]
        slot = monthly_anchors.setdefault(ym, {})
        for k, v in anc.items():
            if k != "d" and k not in slot:
                slot[k] = v
    for sk_hom, h_map in (("qqq", hom_qqq_hist), ("usd", hom_usd_hist), ("voo", hom_voo_hist)):
        inc_ym = ETF_INCEPTION_YM.get(sk_hom.upper(), "1999-03")
        for ym, val in h_map.items():
            if ym < inc_ym or ym >= today_str[:7]:
                continue
            monthly_anchors.setdefault(ym, {})[sk_hom] = val

    # 3. Resolve live quotes, live NTM P/E, holdings, sectors, and catalog metadata for each active ETF
    new_catalog: dict[str, Any] = {}
    ok_quotes = 0
    ok_pe: list[str] = []
    quote_diag: list[str] = []
    holdings_diag: list[str] = []

    for idx, sym in enumerate(active_etfs):
        sk = sym.lower()
        core = CORE_DEFAULTS.get(sym, {})
        prev_meta = existing_catalog.get(sym, {})
        prev_q = existing_quotes.get(sym, {})
        yf_d = yf_details_map[sym]
        sa_d = sa_details_map[sym]

        q = dict(prev_q)
        yf_px = yf_d.get("price")
        sh_px = sheet_prices.get(sym)
        chosen_px = None
        if sh_px and sh_px > 0:
            if not yf_px or (0.65 * yf_px <= sh_px <= 1.55 * yf_px):
                chosen_px = sh_px
            else:
                chosen_px = yf_px
        elif yf_px and yf_px > 0:
            chosen_px = yf_px

        if chosen_px is not None:
            q["price"] = round(float(chosen_px), 2)
            prev_c = yf_d.get("prev_close")
            if prev_c and prev_c > 0:
                q["chg_pct"] = round(((chosen_px - prev_c) / prev_c) * 100, 2)
            elif "chg_pct" in yf_d:
                q["chg_pct"] = yf_d["chg_pct"]
            if "from_52w_high_pct" in yf_d:
                q["from_52w_high_pct"] = yf_d["from_52w_high_pct"]
            if "vol_60d" in yf_d:
                q["vol_60d"] = yf_d["vol_60d"]
            ok_quotes += 1
        quote_diag.append(f"{sym}(yf={yf_px},sh={sh_px},use={q.get('price')})")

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

        if sym == "QLD":
            qqq_ref = new_catalog.get("QQQ") or existing_catalog.get("QQQ") or CORE_DEFAULTS["QQQ"]
            holdings = qqq_ref.get("holdings") or core.get("holdings") or []
            sectors = qqq_ref.get("sectors") or core.get("sectors") or []
            holdings_diag.append("QLD:mirror(QQQ)")
        else:
            if sa_d.get("holdings"):
                holdings = sa_d["holdings"]
                holdings_diag.append(f"{sym}:SA({len(holdings)})")
            elif yf_d.get("holdings"):
                holdings = yf_d["holdings"]
                holdings_diag.append(f"{sym}:YF({len(holdings)})")
            elif prev_meta.get("holdings"):
                holdings = prev_meta["holdings"]
                holdings_diag.append(f"{sym}:cached({len(holdings)})")
            else:
                holdings = core.get("holdings") or []
                holdings_diag.append(f"{sym}:core({len(holdings)})")
            sectors = yf_d.get("sectors") or prev_meta.get("sectors") or core.get("sectors") or []

        mean_10y = core.get("mean_10y") or prev_meta.get("mean_10y")
        pe_source = core.get("pe_source") or prev_meta.get("pe_source") or "live_pe_10y_detrended"
        if mean_10y is None and live_pe:
            mean_10y = round(float(live_pe), 1)
        if mean_10y is not None:
            q["mean_10y"] = mean_10y

        is_bench = (sym == benchmark) and (sym in BENCHMARK_SET)
        color = core.get("color") or prev_meta.get("color") or PALETTE[idx % len(PALETTE)]
        name = yf_d.get("name") or core.get("name") or prev_meta.get("name") or sym
        zh_name = core.get("zh_name") or yf_d.get("category") or prev_meta.get("zh_name") or name
        er = core.get("expense_ratio") or sa_d.get("expense_ratio") or yf_d.get("expense_ratio") or prev_meta.get("expense_ratio") or "—"
        lev = core.get("leverage") or ("2×/3× 槓桿" if any(w in name.lower() for w in ("ultra", "2x", "3x", "leveraged")) else "1×")

        top_h_str = " · ".join(f"{h['symbol']} {h['weight_pct']:.1f}%" for h in holdings[:5]) if holdings else "個股／未揭露明細"
        sec_str = "、".join(f"{s['sector']} {s['weight_pct']:.0f}%" for s in sectors[:3]) if sectors else (yf_d.get("category") or "全市場／主題")
        def_rev, def_dom = infer_etf_regions(sym, name, str(yf_d.get("category") or ""))
        regions_rev = prev_meta.get("regions_rev") if (isinstance(prev_meta.get("regions_rev"), list) and prev_meta.get("regions_rev")) else def_rev
        regions_dom = prev_meta.get("regions_dom") if (isinstance(prev_meta.get("regions_dom"), list) and prev_meta.get("regions_dom")) else def_dom

        new_catalog[sym] = {
            "symbol": sym,
            "name": name,
            "zh_name": zh_name,
            "role": "市場基準" if is_bench else (core.get("role") or "實盤持倉"),
            "is_benchmark": is_bench,
            "color": color,
            "series_key": sk,
            "expense_ratio": er,
            "leverage": lev,
            "mean_10y": mean_10y,
            "pe_source": pe_source,
            "holdings": holdings[:25],
            "sectors": sectors[:6],
            "regions_rev": regions_rev,
            "regions_dom": regions_dom,
            "top_holdings": top_h_str,
            "sector_focus": sec_str,
            "dividend": yf_d.get("dividend") or prev_meta.get("dividend"),
        }
        data["market_quotes"][sym] = q

    # Record today's real live NTM P/E into live_days (and roll any >600-day-old live snapshots into monthly_anchors)
    today_live: dict[str, Any] = dict(live_days.get(today_str) or {})
    today_live["era"] = f"{today_str} 每日自動追蹤"
    for sym in active_etfs:
        sk = sym.lower()
        q_sym = data["market_quotes"].get(sym, {})
        if q_sym.get("ntm_pe") is not None:
            today_live[sk] = q_sym["ntm_pe"]
    live_days[today_str] = today_live
    if len(live_days) > 600:
        for old_d in sorted(live_days.keys())[:-600]:
            old_v = live_days.pop(old_d)
            slot = monthly_anchors.setdefault(old_d[:7], {})
            for k, v in old_v.items():
                if k in pe_keys_known and isinstance(v, (int, float)):
                    slot[k] = v

    # 4. Build FULL inception-to-today DAILY timeline (~7,000 trading days back to 1999-03-10!)
    all_daily_dates: set[str] = set()
    for sym in active_etfs:
        yf_d = yf_details_map.get(sym) or {}
        all_daily_dates.update((yf_d.get("daily_prices") or {}).keys())
    all_daily_dates.update(d for d in live_days.keys() if len(d) == 10)
    all_daily_dates.add(today_str)

    sorted_daily = sorted(d for d in all_daily_dates if d <= today_str)
    first_daily_ym = sorted_daily[0][:7] if sorted_daily else today_str[:7]

    # Fallback monthly rows ONLY if any anchor predates the earliest daily bar
    anc_yms = sorted(monthly_anchors.keys())
    start_m = _ym_to_int(anc_yms[0]) if anc_yms else _ym_to_int("1999-03")
    end_m = _ym_to_int(first_daily_ym) - 1
    hist_rows: list[dict[str, Any]] = []
    for mi in range(start_m, max(start_m - 1, end_m) + 1):
        ym = _int_to_ym(mi)
        row: dict[str, Any] = {"d": ym}
        if ym in monthly_anchors:
            row.update(monthly_anchors[ym])
        hist_rows.append(row)

    # Attach each monthly P/E anchor onto the LAST trading day of that month, then overlay real daily live_days
    last_day_by_ym: dict[str, str] = {}
    for d in sorted_daily:
        last_day_by_ym[d[:7]] = d
    anchor_date_to_ym: dict[str, str] = {d: ym for ym, d in last_day_by_ym.items()}

    for d in sorted_daily:
        row = {"d": d}
        ym_anc = anchor_date_to_ym.get(d)
        if ym_anc and ym_anc in monthly_anchors and ym_anc < today_str[:7]:
            row.update(monthly_anchors[ym_anc])
        if d in live_days:
            row.update(live_days[d])
        hist_rows.append(row)

    hist_dates = [r["d"] for r in hist_rows]

    # 5. Inject exact daily split-adjusted prices via O(N log N) bisect + run calendar-time daily NTM P/E interpolation
    etf_first_day: dict[str, str] = {}
    for sym in active_etfs:
        sk = sym.lower()
        px_key = f"px_{sk}"
        yf_d = yf_details_map.get(sym) or {}
        daily_px = yf_d.get("daily_prices") or {}
        monthly_px = yf_d.get("monthly_prices") or {}
        avail_days = sorted(daily_px.keys())
        avail_ords = [_row_day_ordinal(d) for d in avail_days]
        if avail_days:
            etf_first_day[sym] = avail_days[0]
        live_px_today = data["market_quotes"].get(sym, {}).get("price")

        for r in hist_rows:
            d_str = r["d"]
            if d_str == today_str and live_px_today is not None:
                r[px_key] = round(float(live_px_today), 2)
                continue
            if len(d_str) == 10 and avail_days:
                if d_str in daily_px:
                    r[px_key] = daily_px[d_str]
                    continue
                if d_str >= avail_days[0]:
                    pos = bisect.bisect_right(avail_days, d_str) - 1
                    if pos >= 0 and (_row_day_ordinal(d_str) - avail_ords[pos]) <= 7:
                        r[px_key] = daily_px[avail_days[pos]]
                        continue
            elif len(d_str) == 7 and d_str in monthly_px:
                r[px_key] = monthly_px[d_str]

        live_pe_val = data["market_quotes"].get(sym, {}).get("ntm_pe")
        if sym != "QLD" and sym not in CORE_DEFAULTS and monthly_px and live_pe_val:
            series_map, calc_mean = build_detrended_pe_series(monthly_px, float(live_pe_val), hist_dates)
            new_catalog[sym]["mean_10y"] = calc_mean
            new_catalog[sym]["pe_source"] = "live_pe_10y_detrended"
            data["market_quotes"][sym]["mean_10y"] = calc_mean
            for r in hist_rows:
                if r["d"] in series_map and sk not in r:
                    r[sk] = series_map[r["d"]]

        if sym != "QLD":
            lev = new_catalog[sym].get("leverage", "1×")
            is_lev_etf = ("2" in str(lev)) or ("3" in str(lev)) or (sym == "USD")
            interpolate_missing_pe_monthly(hist_rows, sk, px_key, is_lev=is_lev_etf)

    # Ensure QLD mirrors QQQ's Nasdaq-100 NTM P/E strictly from QLD's exact launch day onward + daily holdings
    if "QLD" in active_etfs:
        qld_start = etf_first_day.get("QLD") or ETF_INCEPTION_YM["QLD"]
        for r in hist_rows:
            if str(r.get("d", "")) >= qld_start and isinstance(r.get("qqq"), (int, float)):
                r["qld"] = r["qqq"]
            elif str(r.get("d", "")) < qld_start:
                r.pop("qld", None)
                r.pop("px_qld", None)
        if "QQQ" in new_catalog and "QLD" in new_catalog:
            new_catalog["QLD"]["holdings"] = new_catalog["QQQ"]["holdings"]
            new_catalog["QLD"]["sectors"] = new_catalog["QQQ"]["sectors"]
            new_catalog["QLD"]["top_holdings"] = new_catalog["QQQ"]["top_holdings"]
            new_catalog["QLD"]["sector_focus"] = new_catalog["QQQ"]["sector_focus"]

    # Clean any pre-inception rows so every ETF begins strictly at its real launch day
    for inc_sym, inc_ym in ETF_INCEPTION_YM.items():
        sk_c = inc_sym.lower()
        cutoff_d = etf_first_day.get(inc_sym) or inc_ym
        for r in hist_rows:
            if str(r.get("d", "")) < cutoff_d:
                r.pop(sk_c, None)
                r.pop(f"px_{sk_c}", None)

    # Pack into compact offset-columnar structure (saves ~60% payload size vs array-of-objects while preserving 100% daily data!)
    col_dates = [r["d"] for r in hist_rows]
    col_series: dict[str, dict[str, Any]] = {}
    col_era: dict[str, str] = {}
    for r in hist_rows:
        if r.get("era"):
            col_era[r["d"]] = str(r["era"])

    all_col_keys: list[str] = []
    for sym in active_etfs:
        sk = sym.lower()
        all_col_keys.extend([sk, f"px_{sk}"])
    for ck in ("qqq", "px_qqq", "spmo", "px_spmo", "usd", "px_usd", "qld", "px_qld", "voo", "px_voo"):
        if ck not in all_col_keys:
            all_col_keys.append(ck)

    series_diag: list[str] = []
    for k in all_col_keys:
        first_i = -1
        last_i = -1
        for i, r in enumerate(hist_rows):
            v = r.get(k)
            if isinstance(v, (int, float)):
                if first_i == -1:
                    first_i = i
                last_i = i
        if first_i >= 0:
            vals = [hist_rows[i].get(k) for i in range(first_i, last_i + 1)]
            col_series[k] = {"off": first_i, "v": vals}
            if not k.startswith("px_"):
                series_diag.append(f"{k.upper()}:{len(vals)}")

    span_pe = f"{col_dates[0]}..{col_dates[-1]}" if col_dates else "empty"
    print(
        f"[INFO] Public ETF quotes: {' | '.join(quote_diag)} | "
        f"pe_daily_rows={len(col_dates)} ({span_pe}, {', '.join(series_diag)}) | "
        f"holdings={', '.join(holdings_diag)}",
        flush=True,
    )
    data["etf_pe_daily_cols"] = {"d": col_dates, "s": col_series, "era": col_era}
    data["etf_ntm_pe_history"] = []
    data["etf_pe_monthly_anchors"] = monthly_anchors
    data["etf_pe_live_days"] = live_days
    data["default_etfs"] = active_etfs
    data["benchmark"] = benchmark
    data["etf_catalog"] = new_catalog
    data["historical_market_events"] = dict(HISTORICAL_MARKET_EVENTS)

    # Enrich portfolio_sheet with live yfinance prices before recomputing portfolio-weighted analytics
    enrich_portfolio_sheet_live(data)

    # Recompute dynamic portfolio overlap, aggregate sectors, and executive summary
    recompute_portfolio_analysis(data, active_etfs, benchmark, today_str)

    # Fetch multi-period price sparklines & latest NTM P/E (vs 10Y average) for Top 10 underlying portfolio stocks
    fetch_top10_stock_metrics(data, today_str)

    q_st = f"ok ({ok_quotes}/{len(active_etfs)} ETFs, {today_str})"
    pe_st = f"ok ({','.join(ok_pe) if ok_pe else 'carried'}, {today_str})"
    return q_st, pe_st


# Curated 10-year historical median Forward (NTM) P/E benchmarks for major Nasdaq-100 / Semi / S&P Momentum stocks
STOCK_PE_10Y_AVG: dict[str, float] = {
    "NVDA": 32.0, "AAPL": 23.5, "MSFT": 27.5, "AMZN": 42.0, "AVGO": 20.5,
    "META": 21.5, "GOOGL": 21.5, "GOOG": 21.5, "TSLA": 65.0, "COST": 36.0,
    "NFLX": 35.0, "AMD": 31.0, "MU": 12.5, "TSM": 18.5, "QCOM": 15.0,
    "TXN": 24.0, "INTC": 15.5, "AMAT": 17.5, "LRCX": 18.0, "KLAC": 19.5,
    "ASML": 31.0, "PLTR": 65.0, "GE": 20.0, "WMT": 24.0, "JPM": 11.5,
    "LLY": 32.0, "MRVL": 28.0, "ORCL": 18.5, "CRM": 32.0, "CSCO": 14.5,
    "PEP": 22.0, "TMUS": 24.0, "LIN": 26.0, "ISRG": 48.0, "APP": 35.0,
    "ARM": 55.0, "SNPS": 34.0, "CDNS": 38.0, "ADI": 23.0, "NXPI": 16.0,
    "MPWR": 38.0, "ON": 15.0, "MCHP": 20.0, "CRWD": 65.0, "PANW": 48.0,
    "ADBE": 31.0, "INTU": 33.0, "BKNG": 22.0, "V": 27.5, "MA": 31.5,
    "UNH": 19.0, "XOM": 14.0, "CVX": 13.5, "GS": 12.0, "BAC": 11.5,
    "WFC": 11.5, "CAT": 16.0, "RTX": 17.5, "UBER": 35.0, "ANET": 32.0,
    "CEG": 24.0, "VST": 16.0, "GEV": 30.0, "HOOD": 35.0, "IBKR": 18.0,
    "RCL": 15.0, "PM": 16.5, "T": 10.5, "IBM": 14.5, "BRK.B": 20.0,
    "JNJ": 16.5, "PG": 23.0, "HD": 22.5, "ABBV": 13.5, "MRK": 14.5,
    "GILD": 12.0, "AMGN": 14.5, "SBUX": 25.0, "NKE": 26.0, "DIS": 20.0,
    "CMCSA": 13.0, "HON": 20.0, "AXP": 16.0, "MS": 13.0, "BLK": 18.5,
    "C": 9.5, "SCHW": 21.0, "KKR": 18.0, "BX": 22.0, "PH": 18.0,
}


def fetch_top10_stock_metrics(data: dict[str, Any], today_str: str) -> None:
    """Fetch multi-period (3M/6M/1Y/3Y/5Y/10Y) price sparklines + live NTM P/E vs 10Y average for Top 10 underlying stocks."""
    if yf is None:
        return
    pa = data.get("portfolio_analysis") or {}
    top_list = pa.get("top10_holdings") or pa.get("overlap_stocks") or []
    tickers: list[str] = []
    for item in top_list[:12]:
        tk = str(item.get("ticker") or "").upper().strip()
        if tk and tk not in tickers:
            tickers.append(tk)
    if not tickers:
        return

    existing = data.get("stock_metrics") or {}

    def _downsample(vals: list[float], max_pts: int) -> list[float]:
        n = len(vals)
        if n <= max_pts:
            return [round(v, 2) for v in vals]
        step = (n - 1) / float(max_pts - 1)
        out = [round(vals[int(round(k * step))], 2) for k in range(max_pts)]
        out[0] = round(vals[0], 2)
        out[-1] = round(vals[-1], 2)
        return out

    def _fetch_one(tk: str) -> tuple[str, dict[str, Any] | None]:
        yf_sym = tk.replace(".", "-")
        prev = existing.get(tk) or {}
        rec: dict[str, Any] = dict(prev)
        rec["updated"] = today_str
        sparks_out: dict[str, list[float]] = dict(prev.get("sparks") or {})
        chgs_out: dict[str, float] = dict(prev.get("chg_pcts") or {})
        since_out: dict[str, str] = dict(prev.get("spark_since") or {})
        try:
            t = yf.Ticker(yf_sym)

            # 1a. 1-year daily closes -> slice 3M, 6M, 1Y sparklines cleanly
            h1y = t.history(period="1y", interval="1d", auto_adjust=False)
            daily_pairs: list[tuple[dt.date, float]] = []
            if h1y is not None and len(h1y) >= 5:
                for ts, row in h1y.iterrows():
                    val = row.get("Close")
                    if val is not None and not math.isnan(float(val)) and float(val) > 0:
                        daily_pairs.append((ts.date(), float(val)))
            if len(daily_pairs) >= 5:
                last_d = daily_pairs[-1][0]
                rec["price"] = round(daily_pairs[-1][1], 2)
                for p_key, days_back, max_pts in (("3M", 92, 30), ("6M", 184, 32), ("1Y", 370, 36)):
                    cutoff = last_d - dt.timedelta(days=days_back)
                    sub = [v for d, v in daily_pairs if d >= cutoff]
                    if len(sub) < 5:
                        sub = [v for _, v in daily_pairs]
                    if len(sub) >= 5:
                        pts = _downsample(sub, max_pts)
                        sparks_out[p_key] = pts
                        if pts[0] > 0:
                            chgs_out[p_key] = round(((pts[-1] - pts[0]) / pts[0]) * 100.0, 1)

            # 1b. 10-year monthly closes -> slice 3Y, 5Y, 10Y sparklines (and reuse for 10Y P/E fallback)
            h10y = t.history(period="10y", interval="1mo", auto_adjust=False)
            monthly_pairs: list[tuple[str, float]] = []
            if h10y is not None and len(h10y) >= 3:
                for ts, row in h10y.iterrows():
                    val = row.get("Close")
                    if val is not None and not math.isnan(float(val)) and float(val) > 0:
                        monthly_pairs.append((ts.strftime("%Y-%m"), float(val)))
            if len(monthly_pairs) >= 3:
                latest_px = rec.get("price") or round(monthly_pairs[-1][1], 2)
                for p_key, months_back, max_pts in (("3Y", 36, 36), ("5Y", 60, 40), ("10Y", 120, 44)):
                    sl = monthly_pairs[-(months_back + 1):]
                    if len(sl) >= 3:
                        vals = [v for _, v in sl]
                        vals[-1] = float(latest_px)
                        pts = _downsample(vals, max_pts)
                        sparks_out[p_key] = pts
                        if pts[0] > 0:
                            chgs_out[p_key] = round(((pts[-1] - pts[0]) / pts[0]) * 100.0, 1)
                        # Flag if stock's available history is meaningfully shorter than requested period
                        if len(sl) < months_back - 5:
                            since_out[p_key] = sl[0][0]
                        else:
                            since_out.pop(p_key, None)

            # 2. Live Forward (NTM) P/E & current quote
            info = {}
            try:
                info = t.info or {}
            except Exception:
                info = {}
            reg_px = info.get("regularMarketPrice") or info.get("currentPrice")
            if isinstance(reg_px, (int, float)) and reg_px > 0:
                rec["price"] = round(float(reg_px), 2)
                for p_key, pts in sparks_out.items():
                    if pts and pts[0] > 0:
                        pts[-1] = rec["price"]
                        chgs_out[p_key] = round(((rec["price"] - pts[0]) / pts[0]) * 100.0, 1)

            if sparks_out:
                rec["sparks"] = sparks_out
                rec["chg_pcts"] = chgs_out
                if since_out:
                    rec["spark_since"] = since_out
                else:
                    rec.pop("spark_since", None)
                if "3M" in sparks_out:
                    rec["spark"] = sparks_out["3M"]
                if "3M" in chgs_out:
                    rec["chg_3m_pct"] = chgs_out["3M"]

            fpe = info.get("forwardPE")
            tpe = info.get("trailingPE")
            if isinstance(fpe, (int, float)) and 2 < fpe < 350:
                rec["pe"] = round(float(fpe), 1)
                rec["pe_type"] = "NTM"
            elif isinstance(tpe, (int, float)) and 2 < tpe < 350:
                rec["pe"] = round(float(tpe), 1)
                rec["pe_type"] = "TTM"

            # 3. 10Y historical average P/E (curated benchmark or dynamic 10Y detrended fallback using h10y)
            avg_10y = STOCK_PE_10Y_AVG.get(tk)
            if avg_10y is None and rec.get("pe") and len(monthly_pairs) >= 24:
                try:
                    mpx = {ym: round(v, 2) for ym, v in monthly_pairs}
                    _, calc_mean = build_detrended_pe_series(mpx, float(rec["pe"]), sorted(mpx.keys()))
                    if calc_mean and 4 < calc_mean < 250:
                        avg_10y = round(float(calc_mean), 1)
                except Exception:
                    pass
            if avg_10y is not None:
                rec["pe_10y_avg"] = round(float(avg_10y), 1)
            if rec.get("pe") and rec.get("pe_10y_avg"):
                rec["pe_vs_avg_pct"] = round(((rec["pe"] - rec["pe_10y_avg"]) / rec["pe_10y_avg"]) * 100.0, 1)

            return tk, rec
        except Exception as exc:
            print(f"[WARN] stock_metrics {tk}: {exc}", flush=True)
            return tk, (prev if prev else None)

    out_metrics: dict[str, Any] = dict(existing)
    ok_cnt = 0
    diag: list[str] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        for tk, rec in ex.map(_fetch_one, tickers):
            if rec and (rec.get("spark") or rec.get("sparks") or rec.get("pe")):
                out_metrics[tk] = rec
                ok_cnt += 1
                pe_s = f"{rec['pe']}x" if rec.get("pe") else "n/a"
                vs_s = f"({rec['pe_vs_avg_pct']:+.0f}%)" if rec.get("pe_vs_avg_pct") is not None else ""
                p_cnt = len(rec.get("sparks") or {})
                c3_s = f"{rec['chg_3m_pct']:+.1f}%" if rec.get("chg_3m_pct") is not None else ""
                diag.append(f"{tk}:{pe_s}{vs_s}/{c3_s}[{p_cnt}p]")

    # Keep metrics clean (only retain active top tickers + recent ones, max 25)
    keep_keys = set(tickers)
    trimmed = {k: out_metrics[k] for k in tickers if k in out_metrics}
    for k, v in out_metrics.items():
        if k not in keep_keys and len(trimmed) < 25:
            trimmed[k] = v
    data["stock_metrics"] = trimmed
    print(f"[INFO] Top-10 stock metrics: {ok_cnt}/{len(tickers)} ok | {' '.join(diag[:10])}", flush=True)


def _leverage_multiplier(sym: str, catalog_entry: dict[str, Any]) -> float:
    lev_s = str(catalog_entry.get("leverage", "1")).lower()
    if "3×" in lev_s or "3x" in lev_s:
        return 3.0
    if "2×" in lev_s or "2x" in lev_s or sym in ("QLD", "USD", "SSO", "TQQQ"):
        return 3.0 if sym == "TQQQ" else 2.0
    return 1.0


def recompute_portfolio_analysis(
    data: dict[str, Any], active_etfs: list[str], benchmark: str, today_str: str
) -> None:
    catalog = data["etf_catalog"]
    quotes = data["market_quotes"]

    # Check if we have real portfolio weights from the user's "Beta" Google Sheet
    ps = data.get("portfolio_sheet") or {}
    real_weights: dict[str, float] = {}
    for h in ps.get("holdings") or []:
        tk = str(h.get("ticker", "")).upper()
        w = h.get("live_weight_pct")
        if w is None:
            w = h.get("weight_pct")
        if tk in active_etfs and isinstance(w, (int, float)) and w > 0:
            real_weights[tk] = float(w) / 100.0
    use_real_weights = len(real_weights) > 0

    # 1. Constituent overlap across active ETFs (weighted by real portfolio mix + effective leverage, normalized to 100%)
    total_eff_lev = (
        sum(real_weights.get(sym, 0.0) * _leverage_multiplier(sym, catalog[sym]) for sym in active_etfs)
        if use_real_weights
        else 1.0
    )
    if total_eff_lev <= 0:
        total_eff_lev = 1.0

    DUAL_CLASS_MAP: dict[str, str] = {
        "GOOG": "GOOGL",
        "BRK.A": "BRK.B",
        "FOX": "FOXA",
        "NWS": "NWSA",
    }
    DUAL_CLASS_NAME: dict[str, str] = {
        "GOOGL": "Alphabet Inc.",
        "BRK.B": "Berkshire Hathaway",
        "FOXA": "Fox Corp.",
        "NWSA": "News Corp.",
    }

    stock_map: dict[str, dict[str, Any]] = {}
    for sym in active_etfs:
        etf_w = real_weights.get(sym, 1.0 / max(1, len(active_etfs))) if use_real_weights else (1.0 / max(1, len(active_etfs)))
        lev_m = _leverage_multiplier(sym, catalog[sym])
        for h in catalog[sym].get("holdings", []):
            raw_tk = str(h.get("symbol") or "").upper().strip()
            if not raw_tk or raw_tk in ("CASH", "USD"):
                continue
            tk = DUAL_CLASS_MAP.get(raw_tk, raw_tk)
            w_pct = float(h["weight_pct"])
            entry = stock_map.setdefault(
                tk,
                {
                    "ticker": tk,
                    "name": h["name"],
                    "etfs": [],
                    "_etf_idx": {},
                    "_classes": set(),
                    "sum_weight": 0.0,
                    "effective_weight": 0.0,
                    "norm_weight": 0.0,
                    "held_count": 0,
                },
            )
            entry["_classes"].add(raw_tk)
            is_new_etf = sym not in entry["_etf_idx"]
            if is_new_etf:
                entry["_etf_idx"][sym] = len(entry["etfs"])
                entry["etfs"].append({"etf": sym, "weight_pct": round(w_pct, 2)})
            else:
                e_slot = entry["etfs"][entry["_etf_idx"][sym]]
                e_slot["weight_pct"] = round(float(e_slot["weight_pct"]) + w_pct, 2)

            if use_real_weights:
                entry["sum_weight"] += etf_w * w_pct
                entry["effective_weight"] += etf_w * lev_m * w_pct
                entry["norm_weight"] += ((etf_w * lev_m) / total_eff_lev) * w_pct
                if is_new_etf:
                    entry["held_count"] += 1
            elif sym != benchmark:
                entry["sum_weight"] += w_pct
                entry["effective_weight"] += w_pct
                entry["norm_weight"] += w_pct
                if is_new_etf:
                    entry["held_count"] += 1

    all_stocks = list(stock_map.values())
    for st in all_stocks:
        classes = sorted(st.pop("_classes", set()))
        st.pop("_etf_idx", None)
        if len(classes) >= 2:
            others = [c for c in classes if c != st["ticker"]]
            base_nm = DUAL_CLASS_NAME.get(st["ticker"]) or st["name"]
            st["name"] = f"{base_nm} (含 {'/'.join(others)} 合併)"
            st["merged_classes"] = classes
        st["sum_weight"] = round(st["sum_weight"], 2 if use_real_weights else 1)
        st["effective_weight"] = round(st["effective_weight"], 2)
        st["norm_weight"] = round(st["norm_weight"], 2)

    all_stocks.sort(
        key=lambda x: (x["norm_weight"] if use_real_weights else x["sum_weight"], x["sum_weight"]),
        reverse=True,
    )

    overlaps = [v for v in all_stocks if len(v["etfs"]) >= 2]
    overlaps.sort(
        key=lambda x: (x["norm_weight"] if use_real_weights else x["held_count"], x["sum_weight"]),
        reverse=True,
    )

    # 2. Aggregate sector exposure (leveraged-weighted & normalized to 100% when Beta sheet is connected!)
    held_etfs = active_etfs if use_real_weights else ([s for s in active_etfs if s != benchmark] or active_etfs)
    sec_acc: dict[str, float] = {}
    sec_weight_sum = 0.0
    for sym in held_etfs:
        secs = catalog[sym].get("sectors", [])
        if secs:
            w = (real_weights.get(sym, 0.0) * _leverage_multiplier(sym, catalog[sym])) if use_real_weights else 1.0
            if w <= 0:
                continue
            sec_weight_sum += w
            for s in secs:
                sec_acc[s["sector"]] = sec_acc.get(s["sector"], 0.0) + w * float(s["weight_pct"])
    agg_sectors = [
        {"sector": k, "avg_weight_pct": round(v / max(1e-9, sec_weight_sum), 1)}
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
            "portfolio_weight_pct": round(real_weights.get(sym, 0.0) * 100, 1) if use_real_weights else None,
        })

    data["portfolio_analysis"] = {
        "active_etfs": active_etfs,
        "benchmark": benchmark,
        "is_real_weighted": use_real_weights,
        "top10_holdings": all_stocks[:10],
        "overlap_stocks": overlaps[:12],
        "aggregate_sectors": agg_sectors[:6],
        "relative_valuations": rel_vals,
    }

    # Update QQQ/VOO ratio if both present
    if quotes.get("QQQ", {}).get("ntm_pe") and quotes.get("VOO", {}).get("ntm_pe"):
        data.setdefault("sector_research", {})["qqq_vs_voo_ratio"] = round(
            quotes["QQQ"]["ntm_pe"] / quotes["VOO"]["ntm_pe"], 2
        )

    # Dynamically refresh Executive Summary ETF bullet to reflect exact active_etfs + Beta status
    ex = data.get("executive_summary")
    if ex and ex.get("bullets"):
        etf_parts = []
        for sym in active_etfs:
            pe = quotes.get(sym, {}).get("ntm_pe")
            w_tag = f"（{real_weights[sym]*100:.1f}%）" if (use_real_weights and sym in real_weights) else ""
            if pe:
                etf_parts.append(f"{sym}{w_tag} {pe:.1f}×")
            else:
                etf_parts.append(f"{sym}{w_tag}")
        top_ov = "、".join(o["ticker"] for o in all_stocks[:4]) if all_stocks else "低重疊"
        w_label = "實盤加權" if use_real_weights else "均權"
        top_sec = f"{agg_sectors[0]['sector']}（{w_label} {agg_sectors[0]['avg_weight_pct']}%）" if agg_sectors else "多元配置"
        beta_note = ""
        if ps.get("current_beta_p3y") and ps.get("target_beta"):
            beta_note = f"目前組合 Beta {ps['current_beta_p3y']:.2f} vs 目標 {ps['target_beta']:.2f}（達成率 {ps.get('beta_ratio_pct', 100):.0f}%）。"
        ex["as_of"] = f"{today_str}（Beta 試算表同步 {len(active_etfs)} 檔：{' / '.join(active_etfs)}）" if use_real_weights else f"{today_str}（追蹤 {len(active_etfs)} 檔：{' / '.join(active_etfs)}）"
        ex["bullets"][0]["text"] = (
            f"{beta_note}實盤持倉：{'、'.join(etf_parts)}。最大板塊為{top_sec}，前四大底層持股為 {top_ov}。"
        )


def update_cnn_fear_greed(data: dict[str, Any], today_str: str) -> str:
    # Request multi-year history first; fallback to standard 1Y endpoint
    start_3y = (dt.date.fromisoformat(today_str) - dt.timedelta(days=1100)).isoformat()
    resp = safe_get(f"https://production.dataviz.cnn.io/index/fearandgreed/graphdata/{start_3y}")
    if not resp:
        resp = safe_get("https://production.dataviz.cnn.io/index/fearandgreed/graphdata")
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

        # Merge full CNN historical series (1Y–3Y daily points) with existing saved history
        by_date: dict[str, int] = {
            str(x["d"]): int(x["score"])
            for x in (cnn.get("daily_history") or [])
            if isinstance(x, dict) and x.get("d") and x.get("score") is not None
        }
        for pt in (j.get("fear_and_greed_historical") or {}).get("data") or []:
            try:
                ts_ms = float(pt.get("x", 0))
                val_y = float(pt.get("y"))
                if ts_ms > 0:
                    d_s = dt.datetime.fromtimestamp(ts_ms / 1000.0, tz=dt.timezone.utc).strftime("%Y-%m-%d")
                    by_date[d_s] = round(val_y)
            except Exception:
                continue
        by_date[today_str] = score
        merged = [{"d": d, "score": s} for d, s in sorted(by_date.items())][-900:]
        cnn["daily_history"] = merged
        return f"ok ({score} {rating}, {len(merged)} pts, {today_str})"
    except Exception as exc:
        print(f"[WARN] CNN parse: {exc}")
        return f"fallback ({today_str})"


def update_aaii(data: dict[str, Any], today_str: str) -> str:
    # Official AAII Historical Averages (1987–present)
    data["sentiment"]["aaii_benchmarks"] = {
        "bull": 37.5,
        "neut": 31.5,
        "bear": 31.0,
        "spread": 6.5,
        "since": "1987",
    }
    resp = safe_get("https://www.aaii.com/sentimentsurvey/sent_results")
    if not resp:
        return f"fallback ({today_str})"
    try:
        soup = BeautifulSoup(resp.text, "html.parser")
        rows = soup.find_all("tr")
        parsed = []
        now_dt = dt.datetime.now(dt.timezone.utc)
        current_year = now_dt.year
        for tr in rows:
            cols = [c.get_text(strip=True) for c in tr.find_all(["td", "th"])]
            if len(cols) >= 4 and "%" in cols[1] and "%" in cols[2] and "%" in cols[3]:
                try:
                    d_obj = dt.datetime.strptime(f"{cols[0]} {current_year}", "%b %d %Y")
                    # Fix Dec->Jan year rollover: if parsed date is >7 days in the future, it belongs to previous year
                    if (d_obj.date() - now_dt.date()).days > 7:
                        d_obj = d_obj.replace(year=current_year - 1)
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
    resp = safe_get(url, timeout=12)
    if not resp:
        return {}
    out: dict[str, float] = {}
    txt = resp.text.replace('\\"', '"')
    patterns = [
        r"([A-Z][a-z]{2}\s+\d{1,2},\s+20\d{2})\s*</td>\s*<td[^>]*>\s*\$?(\d+\.\d{2})",
        r"([A-Z][a-z]{2}\s+\d{1,2},\s+20\d{2})[^0-9]{1,80}\$(\d+\.\d{2})",
        r'"(?:date|timestamp|day)"\s*:\s*"(20\d{2}-\d{2}-\d{2})[^"]*"[^}]{0,160}"(?:price|value|index|avg|median|rate|cost)"\s*:\s*(\d+\.\d{1,3})',
        r'"(?:price|value|index|avg|median|rate|cost)"\s*:\s*(\d+\.\d{1,3})[^}]{0,160}"(?:date|timestamp|day)"\s*:\s*"(20\d{2}-\d{2}-\d{2})',
    ]
    for p_idx, pat in enumerate(patterns):
        for m in re.finditer(pat, txt):
            raw_d, raw_p = (m.group(2), m.group(1)) if p_idx == 3 else (m.group(1), m.group(2))
            try:
                d_iso = raw_d if "-" in raw_d else dt.datetime.strptime(raw_d, "%b %d, %Y").strftime("%Y-%m-%d")
                val = float(raw_p)
                if 1.0 < val < 25.0:
                    out[d_iso] = round(val, 2)
            except ValueError:
                continue
        if out:
            break
    return out


def _fetch_vastai_gpu_medians() -> tuple[float | None, float | None]:
    """Fallback live daily cloud GPU on-demand median hourly price via Vast.ai public marketplace API (free, no key)."""
    def _med_for(gpu_names: list[str], lo: float, hi: float) -> float | None:
        try:
            q_obj = {
                "verified": {"eq": True},
                "rentable": {"eq": True},
                "num_gpus": {"eq": 1},
                "gpu_name": {"in": gpu_names},
                "type": "on-demand",
                "limit": 40,
            }
            r = requests.get(
                "https://console.vast.ai/api/v0/bundles/",
                params={"q": json.dumps(q_obj)},
                headers={"User-Agent": HEADERS["User-Agent"], "Accept": "application/json"},
                timeout=10,
            )
            if r.status_code != 200:
                return None
            offers = (r.json() or {}).get("offers") or []
            prices = sorted(
                float(o["dph_total"])
                for o in offers
                if isinstance(o.get("dph_total"), (int, float)) and lo <= float(o["dph_total"]) <= hi
            )
            if len(prices) >= 3:
                return round(prices[len(prices) // 2], 2)
        except Exception:
            return None
        return None

    h100_p = _med_for(["H100 SXM", "H100 PCIE", "H100 NVL", "H100_SXM5"], 1.0, 8.0)
    b200_p = _med_for(["B200", "B200 SXM", "NVIDIA B200"], 2.5, 16.0)
    return b200_p, h100_p


def update_social_sentiment(data: dict[str, Any], active_etfs: list[str], today_str: str) -> str:
    """
    Fetch social media discussion buzz & bullish/bearish sentiment STRICTLY for held ETFs + Top 10 underlying holdings:
    - Primary: ApeWisdom Public API (aggregates r/wallstreetbets, r/stocks, r/investing, r/options mentions, upvotes & 24h delta)
    - Bonus 1: Tradestie Reddit WSB Sentiment API (bullish/bearish sentiment score)
    - Bonus 2: StockTwits Public Symbol Stream (tagged Bullish vs Bearish ratio, circuit-broken cleanly on 403/429)
    Maintains a rolling 90-day daily snapshot history for trend charting.
    """
    pa = data.get("portfolio_analysis") or {}
    top10 = pa.get("top10_holdings") or pa.get("overlap_stocks") or []
    ps_map = {
        str(h.get("ticker", "")).upper(): float(h.get("live_weight_pct") or h.get("weight_pct") or 0.0)
        for h in ((data.get("portfolio_sheet") or {}).get("holdings") or [])
    }

    target_meta: dict[str, dict[str, Any]] = {}
    for sym in active_etfs:
        s = sym.upper().strip()
        if s:
            target_meta[s] = {"ticker": s, "role": "持倉 ETF", "share_pct": round(ps_map.get(s, 0.0), 1), "order": len(target_meta)}
    for item in top10[:10]:
        tk = str(item.get("ticker") or "").upper().strip()
        if tk and tk not in target_meta:
            target_meta[tk] = {
                "ticker": tk,
                "role": "前十大持股",
                "share_pct": round(float(item.get("norm_weight") or item.get("sum_weight") or 0.0), 1),
                "order": len(target_meta),
            }

    if not target_meta:
        return f"skipped (no tickers, {today_str})"

    active_sources: list[str] = []

    # 1. ApeWisdom Reddit All-Stocks API (pages 1..3 -> top ~300 stocks/ETFs)
    ape_map: dict[str, dict[str, Any]] = {}
    for page in (1, 2, 3):
        try:
            r = requests.get(
                f"https://apewisdom.io/api/v1.0/filter/all-stocks/page/{page}",
                headers={"User-Agent": HEADERS["User-Agent"], "Accept": "application/json"},
                timeout=10,
            )
            if r.status_code != 200:
                break
            rows = (r.json() or {}).get("results") or []
            if not rows:
                break
            _soc_alias = {"GOOG": "GOOGL", "BRK.A": "BRK.B", "FOX": "FOXA", "NWS": "NWSA"}
            for row in rows:
                raw_tk = str(row.get("ticker") or "").upper().strip()
                tk = _soc_alias.get(raw_tk, raw_tk)
                if tk not in target_meta:
                    continue
                # Guard against generic currency mentions for ticker "USD"
                nm_l = str(row.get("name") or "").lower()
                if tk == "USD" and not any(k in nm_l for k in ("proshares", "ultra", "semi")):
                    continue
                m_now = int(row.get("mentions") or 0)
                m_24h = int(row.get("mentions_24h_ago") or 0)
                upv = int(row.get("upvotes") or 0)
                rnk = int(row.get("rank") or 0)
                rnk_24h = int(row.get("rank_24h_ago") or 0)
                if tk in ape_map:
                    prev_a = ape_map[tk]
                    prev_a["mentions"] += m_now
                    prev_a["mentions_24h_ago"] += m_24h
                    prev_a["upvotes"] += upv
                    if rnk > 0 and (prev_a["rank"] == 0 or rnk < prev_a["rank"]):
                        prev_a["rank"] = rnk
                else:
                    ape_map[tk] = {
                        "mentions": m_now,
                        "mentions_24h_ago": m_24h,
                        "upvotes": upv,
                        "rank": rnk,
                        "rank_24h_ago": rnk_24h,
                        "rank_delta": (rnk_24h - rnk) if (rnk > 0 and rnk_24h > 0) else 0,
                    }
        except Exception as exc:
            print(f"[INFO] ApeWisdom page {page}: {exc}", flush=True)
            break
    if ape_map:
        active_sources.append("Reddit (ApeWisdom)")

    # 2. Tradestie Reddit WSB Sentiment API (optional bullish/bearish score)
    trad_map: dict[str, dict[str, Any]] = {}
    try:
        rt = requests.get(
            "https://tradestie.com/api/v1/apps/reddit",
            headers={"User-Agent": HEADERS["User-Agent"], "Accept": "application/json"},
            timeout=8,
        )
        if rt.status_code == 200:
            payload = rt.json()
            if isinstance(payload, list):
                for row in payload:
                    tk = str(row.get("ticker") or "").upper().strip()
                    if tk in target_meta and tk != "USD":
                        sc = row.get("sentiment_score")
                        trad_map[tk] = {
                            "sentiment": str(row.get("sentiment") or ""),
                            "score": float(sc) if isinstance(sc, (int, float)) else None,
                            "comments": int(row.get("no_of_comments") or 0),
                        }
                if trad_map:
                    active_sources.append("Reddit 情緒 (Tradestie)")
    except Exception as exc:
        print(f"[INFO] Tradestie sentiment skipped: {exc}", flush=True)

    # 3. StockTwits Public Symbol Stream (prioritize highest-buzz portfolio tickers first, up to 12)
    st_map: dict[str, dict[str, Any]] = {}
    st_candidates = sorted(
        [tk for tk in target_meta.keys() if tk != "USD"],
        key=lambda tk: ((ape_map.get(tk) or {}).get("mentions", 0), target_meta[tk]["share_pct"]),
        reverse=True,
    )[:12]
    st_blocked_streak = 0
    for tk in st_candidates:
        if st_blocked_streak >= 2:
            break
        try:
            rs = requests.get(
                f"https://api.stocktwits.com/api/2/streams/symbol/{tk}.json",
                headers={
                    "User-Agent": HEADERS["User-Agent"],
                    "Accept": "application/json",
                },
                timeout=6,
            )
            if rs.status_code in (403, 429):
                st_blocked_streak += 1
                continue
            if rs.status_code != 200:
                continue
            msgs = (rs.json() or {}).get("messages") or []
            bull = 0
            bear = 0
            for m in msgs:
                basic = (((m.get("entities") or {}).get("sentiment") or {}).get("basic") or "").lower()
                if basic == "bullish":
                    bull += 1
                elif basic == "bearish":
                    bear += 1
            tagged = bull + bear
            if tagged >= 2:
                st_map[tk] = {
                    "bull": bull,
                    "bear": bear,
                    "tagged": tagged,
                    "bull_pct": round((bull / tagged) * 100.0, 1),
                }
        except Exception:
            st_blocked_streak += 1
            continue
    if st_map:
        active_sources.append("StockTwits")

    prev_social = (data.get("sentiment") or {}).get("social") or {}
    if not ape_map and not trad_map and not st_map:
        return f"carried ({today_str})"

    # Combine strictly portfolio tickers that have any social signal
    ticker_rows: list[dict[str, Any]] = []
    total_mentions = 0
    prev_total_mentions = 0
    bull_pcts: list[float] = []

    for tk, meta in target_meta.items():
        ap = ape_map.get(tk)
        tr = trad_map.get(tk)
        st = st_map.get(tk)
        if not ap and not tr and not st:
            continue

        m_now = ap["mentions"] if ap else (tr["comments"] if tr else 0)
        m_prev = ap["mentions_24h_ago"] if ap else 0
        m_chg = round(((m_now - m_prev) / m_prev) * 100.0, 1) if m_prev > 0 else None
        total_mentions += m_now
        prev_total_mentions += m_prev

        # Derive unified bull_pct (0..100) if StockTwits or Tradestie available
        bull_pct = None
        if st:
            bull_pct = st["bull_pct"]
        elif tr and tr.get("score") is not None:
            # Tradestie score is roughly [-1, +1] -> map to [0, 100]
            bull_pct = round(max(0.0, min(100.0, (tr["score"] + 1.0) * 50.0)), 1)
        elif tr and tr.get("sentiment"):
            bull_pct = 68.0 if tr["sentiment"].lower() == "bullish" else 32.0

        if bull_pct is not None:
            bull_pcts.append(bull_pct)

        sent_lbl = None
        if bull_pct is not None:
            sent_lbl = "偏多" if bull_pct >= 58 else ("偏空" if bull_pct <= 42 else "中性")

        srcs = []
        if ap or tr:
            srcs.append("Reddit")
        if st:
            srcs.append("StockTwits")

        ticker_rows.append({
            "ticker": tk,
            "role": meta["role"],
            "share_pct": meta["share_pct"],
            "mentions": m_now,
            "mentions_24h_ago": m_prev,
            "mentions_chg_pct": m_chg,
            "wsb_comments": tr["comments"] if tr else 0,
            "upvotes": ap["upvotes"] if ap else 0,
            "rank": ap["rank"] if ap else None,
            "rank_delta": ap["rank_delta"] if ap else 0,
            "bull_pct": bull_pct,
            "sentiment_label": sent_lbl,
            "sources": srcs,
        })

    ticker_rows.sort(key=lambda x: (x["mentions"], x["share_pct"]), reverse=True)
    tot_chg_pct = (
        round(((total_mentions - prev_total_mentions) / prev_total_mentions) * 100.0, 1)
        if prev_total_mentions > 0
        else None
    )

    # Portfolio-weighted bullish % (weights by portfolio share_pct + mention activity)
    w_bull_num = 0.0
    w_bull_den = 0.0
    for r in ticker_rows:
        if r.get("bull_pct") is not None:
            wt = max(1.0, float(r.get("share_pct") or 0.0))
            w_bull_num += wt * float(r["bull_pct"])
            w_bull_den += wt
    avg_bull_pct = round(w_bull_num / w_bull_den, 1) if w_bull_den > 0 else (
        round(sum(bull_pcts) / len(bull_pcts), 1) if bull_pcts else None
    )

    # Identify key movers (buzz risers/coolers & bullish/bearish leaders)
    with_chg = [r for r in ticker_rows if r.get("mentions_chg_pct") is not None and r.get("mentions", 0) >= 8]
    top_risers = sorted([r for r in with_chg if r["mentions_chg_pct"] > 0], key=lambda x: x["mentions_chg_pct"], reverse=True)[:3]
    top_coolers = sorted([r for r in with_chg if r["mentions_chg_pct"] < 0], key=lambda x: x["mentions_chg_pct"])[:3]
    with_bull = [r for r in ticker_rows if r.get("bull_pct") is not None]
    most_bull = sorted(with_bull, key=lambda x: x["bull_pct"], reverse=True)[:2]
    most_bear = sorted(with_bull, key=lambda x: x["bull_pct"])[:2]

    # Today's Tradestie WSB comment total (apples-to-apples scale for multi-month historical trend!)
    today_wsb_comments = sum(int(v.get("comments") or 0) for v in trad_map.values())
    if trad_map:
        tr_w_num = 0.0
        tr_w_den = 0.0
        for tk, v in trad_map.items():
            sc = v.get("score")
            if sc is not None:
                bp = max(0.0, min(100.0, (float(sc) + 1.0) * 50.0))
                cw = max(1, int(v.get("comments") or 1))
                tr_w_num += bp * cw
                tr_w_den += cw
        today_tr_bull = round(tr_w_num / tr_w_den, 1) if tr_w_den > 0 else avg_bull_pct
    else:
        today_tr_bull = avg_bull_pct

    # Deep historical backfill via Tradestie (?date=YYYY-MM-DD): uniform weekday-aligned density across full horizon!
    hist_by_date: dict[str, dict[str, Any]] = {}
    for pt in (prev_social.get("history") or []):
        d_k = pt.get("d")
        if d_k:
            hist_by_date[d_k] = dict(pt)

    empty_dates: set[str] = set(prev_social.get("backfill_empty_dates") or [])
    backfilled_cnt = 0
    remaining_cnt = 0
    max_probe_days = int(prev_social.get("backfill_max_days") or 0)
    earliest_done = bool(prev_social.get("backfill_uniform_v2"))
    try:
        today_dt = dt.datetime.strptime(today_str, "%Y-%m-%d")
        oldest_existing = min(hist_by_date.keys()) if hist_by_date else today_str
        existing_span_days = (today_dt - dt.datetime.strptime(oldest_existing, "%Y-%m-%d")).days
    except Exception:
        today_dt = dt.datetime.now(dt.timezone.utc)
        existing_span_days = 0

    need_deep_backfill = (not earliest_done) or (existing_span_days < 300)
    try:
        rate_limited = {"hits": 0}

        def _fetch_trad_day(d_s: str) -> tuple[str, dict[str, Any] | None, str]:
            """Returns (date_str, point_or_None, status: 'ok'|'empty'|'err')."""
            if rate_limited["hits"] >= 4:
                return d_s, None, "err"
            for attempt in range(2):
                try:
                    time.sleep(0.05)
                    rr = requests.get(
                        f"https://tradestie.com/api/v1/apps/reddit?date={d_s}",
                        headers={"User-Agent": HEADERS["User-Agent"], "Accept": "application/json"},
                        timeout=8,
                    )
                    if rr.status_code == 429:
                        if attempt == 0:
                            time.sleep(1.0)
                            continue
                        rate_limited["hits"] += 1
                        return d_s, None, "err"
                    if rr.status_code != 200:
                        return d_s, None, "err"
                    arr = rr.json()
                    if not isinstance(arr, list) or not arr:
                        return d_s, None, "empty"
                    c_sum = 0
                    b_num = 0.0
                    b_den = 0.0
                    best_tk = ""
                    best_c = -1
                    for row in arr:
                        tk = str(row.get("ticker") or "").upper().strip()
                        if tk not in target_meta or tk == "USD":
                            continue
                        cm = int(row.get("no_of_comments") or 0)
                        c_sum += cm
                        if cm > best_c:
                            best_c = cm
                            best_tk = tk
                        sc = row.get("sentiment_score")
                        if isinstance(sc, (int, float)):
                            bp = max(0.0, min(100.0, (float(sc) + 1.0) * 50.0))
                            b_num += bp * max(1, cm)
                            b_den += max(1, cm)
                        elif row.get("sentiment"):
                            bp = 68.0 if str(row["sentiment"]).lower() == "bullish" else 32.0
                            b_num += bp * max(1, cm)
                            b_den += max(1, cm)
                    if c_sum <= 0 and b_den <= 0:
                        return d_s, None, "empty"
                    return d_s, {
                        "d": d_s,
                        "wsb_comments": c_sum,
                        "mentions": c_sum,
                        "bull_pct": round(b_num / b_den, 1) if b_den > 0 else None,
                        "top_ticker": best_tk,
                    }, "ok"
                except Exception:
                    if attempt == 0:
                        time.sleep(0.4)
                        continue
                    return d_s, None, "err"
            return d_s, None, "err"

        def _snap_weekday(d_obj: dt.datetime) -> dt.datetime:
            # Shift Sat->Fri, Sun->Fri so probes never hit empty weekend snapshots
            wd = d_obj.weekday()
            if wd == 5:
                return d_obj - dt.timedelta(days=1)
            if wd == 6:
                return d_obj - dt.timedelta(days=2)
            return d_obj

        if need_deep_backfill:
            # Step A: Probe boundary depths snapped to trading weekdays
            probe_offsets = [120, 240, 365, 540, 730]
            deepest_ok = max(existing_span_days, max_probe_days, 60)
            probe_targets = []
            for off in probe_offsets:
                if off <= deepest_ok and deepest_ok >= 360:
                    continue
                p_dt = _snap_weekday(today_dt - dt.timedelta(days=off))
                p_s = p_dt.strftime("%Y-%m-%d")
                if p_s not in hist_by_date and p_s not in empty_dates:
                    probe_targets.append((off, p_s))
            if probe_targets:
                with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
                    probe_results = list(ex.map(lambda p: (p[0], _fetch_trad_day(p[1])), probe_targets))
                for off, (d_s, res_pt, st) in probe_results:
                    if res_pt:
                        hist_by_date[d_s] = res_pt
                        backfilled_cnt += 1
                        if off > deepest_ok:
                            deepest_ok = off
                    elif st == "empty":
                        empty_dates.add(d_s)
            max_probe_days = max(max_probe_days, deepest_ok)

            # Step B: Uniform weekday-aligned cadence across [1 .. deepest_ok] (NO Sunday-only bias!)
            # - Last 30 days: every trading weekday (Mon-Fri)
            # - Days 31..365: uniform Mon / Wed / Fri (~12-13 pts/month evenly across the full year!)
            # - Beyond 365d (if available): every Wednesday
            target_dates: list[str] = []
            for off in range(deepest_ok, 0, -1):  # Oldest-first so older months ALWAYS get filled first!
                cand_dt = today_dt - dt.timedelta(days=off)
                wd = cand_dt.weekday()
                if wd >= 5:
                    continue  # skip Sat/Sun
                if off <= 30:
                    keep = True
                elif off <= 365:
                    keep = wd in (0, 2, 4)  # Mon, Wed, Fri uniformly across all 12 months
                else:
                    keep = wd == 2  # Wed
                if keep:
                    d_s = cand_dt.strftime("%Y-%m-%d")
                    if d_s not in hist_by_date and d_s not in empty_dates:
                        target_dates.append(d_s)

            # Fetch up to 90 missing dates per run with polite concurrency; any remainder completes on next run
            batch = target_dates[:90]
            remaining_cnt = max(0, len(target_dates) - len(batch))
            if batch and rate_limited["hits"] < 4:
                with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
                    for d_s, res_pt, st in ex.map(_fetch_trad_day, batch):
                        if res_pt:
                            hist_by_date[d_s] = res_pt
                            backfilled_cnt += 1
                        elif st == "empty":
                            empty_dates.add(d_s)
            if remaining_cnt == 0 and rate_limited["hits"] < 4:
                earliest_done = True
        else:
            # Even after deep backfill is complete, always fill any recent gap (up to 90d)
            # caused by infrequent manual refreshes (every few days or weeks)
            recent_targets: list[str] = []
            for off in range(90, 0, -1):
                cand_dt = today_dt - dt.timedelta(days=off)
                wd = cand_dt.weekday()
                if wd >= 5:
                    continue
                keep = True if off <= 30 else (wd in (0, 2, 4))
                if keep:
                    d_s = cand_dt.strftime("%Y-%m-%d")
                    if d_s not in hist_by_date and d_s not in empty_dates:
                        recent_targets.append(d_s)
            batch = recent_targets[:45]
            remaining_cnt = max(0, len(recent_targets) - len(batch))
            if batch and rate_limited["hits"] < 4:
                with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
                    for d_s, res_pt, st in ex.map(_fetch_trad_day, batch):
                        if res_pt:
                            hist_by_date[d_s] = res_pt
                            backfilled_cnt += 1
                        elif st == "empty":
                            empty_dates.add(d_s)
    except Exception as exc:
        print(f"[INFO] Tradestie backfill skipped: {exc}", flush=True)

    # Seed yesterday from ApeWisdom if backfill returned nothing
    if not hist_by_date and prev_total_mentions > 0:
        try:
            yest_str = (dt.datetime.strptime(today_str, "%Y-%m-%d") - dt.timedelta(days=1)).strftime("%Y-%m-%d")
            hist_by_date[yest_str] = {
                "d": yest_str,
                "mentions": prev_total_mentions,
                "wsb_comments": today_wsb_comments or prev_total_mentions,
                "bull_pct": avg_bull_pct,
                "top_ticker": ticker_rows[0]["ticker"] if ticker_rows else "",
            }
        except Exception:
            pass

    hist_by_date[today_str] = {
        "d": today_str,
        "mentions": total_mentions,
        "wsb_comments": today_wsb_comments if today_wsb_comments > 0 else total_mentions,
        "chg_pct": tot_chg_pct,
        "bull_pct": avg_bull_pct if avg_bull_pct is not None else today_tr_bull,
        "top_ticker": ticker_rows[0]["ticker"] if ticker_rows else "",
    }
    history = [hist_by_date[k] for k in sorted(hist_by_date.keys())][-600:]

    port_sent_lbl = (
        "偏多" if (avg_bull_pct is not None and avg_bull_pct >= 58)
        else ("偏空" if (avg_bull_pct is not None and avg_bull_pct <= 42) else "中性")
    )

    data.setdefault("sentiment", {})["social"] = {
        "as_of": today_str,
        "sources": active_sources,
        "backfill_complete": earliest_done,
        "backfill_uniform_v2": earliest_done,
        "backfill_max_days": max_probe_days,
        "backfill_empty_dates": sorted(empty_dates)[-400:],
        "summary": {
            "total_mentions": total_mentions,
            "prev_total_mentions": prev_total_mentions,
            "mentions_chg_pct": tot_chg_pct,
            "tracked_count": len(ticker_rows),
            "target_count": len(target_meta),
            "avg_bull_pct": avg_bull_pct,
            "sentiment_label": port_sent_lbl,
            "top_buzzed": [r["ticker"] for r in ticker_rows[:3]],
            "top_risers": [{"ticker": r["ticker"], "chg_pct": r["mentions_chg_pct"], "mentions": r["mentions"]} for r in top_risers],
            "top_coolers": [{"ticker": r["ticker"], "chg_pct": r["mentions_chg_pct"], "mentions": r["mentions"]} for r in top_coolers],
            "most_bullish": [{"ticker": r["ticker"], "bull_pct": r["bull_pct"]} for r in most_bull if r["bull_pct"] >= 55],
            "most_bearish": [{"ticker": r["ticker"], "bull_pct": r["bull_pct"]} for r in most_bear if r["bull_pct"] <= 48],
        },
        "tickers": ticker_rows,
        "history": history,
    }

    span_txt = f"{history[0]['d']}..{history[-1]['d']}" if history else today_str
    top_diag = ", ".join(f"{r['ticker']}({r['mentions']},{r['bull_pct']}%)" for r in ticker_rows[:5])
    month_counts: dict[str, int] = {}
    for pt in history:
        ym = str(pt.get("d") or "")[:7]
        if ym:
            month_counts[ym] = month_counts.get(ym, 0) + 1
    m_diag = " ".join(f"{k[2:]}:{v}" for k, v in sorted(month_counts.items()))
    print(
        f"[INFO] Portfolio social sentiment: {len(ticker_rows)}/{len(target_meta)} tickers, "
        f"mentions={total_mentions} ({tot_chg_pct}%), bull={avg_bull_pct}% ({port_sent_lbl}), "
        f"history={len(history)} pts ({span_txt}, +{backfilled_cnt} backfill, rem={remaining_cnt}, max_d={max_probe_days}, months=[{m_diag}]), "
        f"sources={'+'.join(active_sources)}, top=[{top_diag}]",
        flush=True,
    )
    return f"ok ({len(ticker_rows)} tickers, bull {avg_bull_pct}%, {len(history)} pts {span_txt})"


def _sec_country_to_region(code: str, form: str) -> str:
    c = str(code or "").upper().strip()
    if form == "10-K" and (len(c) == 2 and c.isalpha() and c not in ("CN", "HK", "TW", "JP", "KR", "NL", "IE", "GB", "UK", "CH", "DE", "FR", "CA", "IL")):
        return "美國"
    if c in ("US", "USA", "DE", "CA", "NY", "TX", "WA", "MA", "IL", "NJ", "PA", "OH", "MN", "FL", "GA", "NC", "VA", "CO", "OR", "AZ", "UT", "NV", "MI", "IN", "WI", "MO", "TN", "CT", "MD", "AR", "LA", "OK", "IA", "KS", "NE", "KY", "AL", "SC", "RI", "NH", "ME", "VT", "ID", "MT", "WY", "ND", "SD", "NM", "AK", "HI", "DC", "PR"):
        return "美國"
    if c in ("F4", "CN", "HK", "K3", "E9", "KY"):  # SEC stateOrCountry: F4=China, K3=HK
        return "中國（含港澳）"
    if c in ("F5", "TW", "M0", "JP", "M5", "KR", "U0", "SG", "C3", "AU"):  # F5=Taiwan, M0=Japan, M5=Korea, U0=Singapore
        return "亞太其他（台日韓等）"
    if c in ("P7", "NL", "L2", "IE", "X0", "GB", "UK", "V8", "CH", "2M", "I8", "FR", "N6", "SE", "G7", "DK", "E2", "BE", "L6", "IT", "U3", "ES"):
        return "歐洲"
    return "美國" if form == "10-K" else "其他地區"


def _extract_sec_geo_excerpt(cik_str: str, ticker: str, sec_headers: dict[str, str]) -> dict[str, Any] | None:
    """Fetch latest 10-K/20-F FilingSummary.xml and extract ONLY the compact (~420 char) geographic revenue table."""
    try:
        cik10 = str(cik_str).zfill(10)
        cik_int = str(int(cik_str))
        time.sleep(0.14)
        sub_r = requests.get(
            f"https://data.sec.gov/submissions/CIK{cik10}.json",
            headers=sec_headers,
            timeout=10,
        )
        if sub_r.status_code != 200:
            return {"ticker": ticker, "err": f"sub_HTTP_{sub_r.status_code}"}
        sub = sub_r.json()
        recent = (sub.get("filings") or {}).get("recent") or {}
        forms = recent.get("form") or []
        accs = recent.get("accessionNumber") or []
        fdates = recent.get("filingDate") or []

        target_idx = None
        for idx, fm in enumerate(forms):
            if fm in ("10-K", "20-F"):
                target_idx = idx
                break
        if target_idx is None:
            return {"ticker": ticker, "err": "no_10K_20F"}

        form_used = forms[target_idx]
        acc_no = accs[target_idx]
        acc_nodash = acc_no.replace("-", "")
        filed_date = fdates[target_idx] if target_idx < len(fdates) else ""
        addr_country = ((sub.get("addresses") or {}).get("business") or {}).get("stateOrCountry") or sub.get("stateOfIncorporation") or ""
        dom_region = _sec_country_to_region(addr_country, form_used)

        base_dir = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}"
        time.sleep(0.14)
        fs_r = requests.get(f"{base_dir}/FilingSummary.xml", headers=sec_headers, timeout=10)
        if fs_r.status_code != 200:
            return {"ticker": ticker, "form": form_used, "filed": filed_date, "dom": dom_region, "excerpt": "", "diag": f"{form_used}:fs_HTTP_{fs_r.status_code}"}

        candidates: list[tuple[int, str, str]] = []
        try:
            root = ET.fromstring(fs_r.content)
            for rep in root.findall(".//Report"):
                sname = (rep.findtext("ShortName") or "").strip()
                lname = (rep.findtext("LongName") or "").strip()
                hfile = (rep.findtext("HtmlFileName") or "").strip()
                if not hfile or not hfile.lower().endswith(".htm"):
                    continue
                low = f"{sname} {lname}".lower()
                score = 0
                if any(k in low for k in ("geograph", "by region", "by country", "by geography", "geographic area", "geographic information")):
                    score += 14
                if any(k in low for k in ("disaggregat", "revenue by", "net sales by", "net revenue")):
                    score += 8
                if "segment" in low:
                    score += 5
                if "(details)" in low or "(tables)" in low:
                    score += 3
                if any(bad in low for bad in ("tax", "lease", "property", "long-lived", "goodwill", "intangible", "debt", "pension", "stock", "compensation", "commitment", "contingenc", "fair value", "cash flow", "balance sheet")):
                    score -= 16
                if score >= 5:
                    candidates.append((score, hfile, sname))
        except Exception:
            pass

        candidates.sort(key=lambda x: x[0], reverse=True)
        geo_kws = (
            "united states", "u.s.", "americas", "domestic", "china", "greater china",
            "taiwan", "europe", "emea", "asia", "japan", "singapore", "international",
            "foreign", "rest of", "other countries", "other regions", "united kingdom",
        )
        best_excerpt = ""
        best_hit_score = 0

        for _, hfile, _sname in candidates[:4]:
            time.sleep(0.13)
            hr = requests.get(f"{base_dir}/{hfile}", headers=sec_headers, timeout=9)
            if hr.status_code != 200:
                continue
            soup = BeautifulSoup(hr.text, "html.parser")
            rows_out: list[str] = []
            matched_kws: set[str] = set()
            for tr in soup.find_all("tr"):
                cells = [re.sub(r"\s+", " ", c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"])]
                cells = [c for c in cells if c and c not in ("$", "%", "—", "-")]
                if not cells:
                    continue
                row_txt = " | ".join(cells[:5])
                low_row = row_txt.lower()
                has_geo = False
                for kw in geo_kws:
                    if kw in low_row:
                        has_geo = True
                        matched_kws.add(kw)
                is_total = ("total" in low_row and any(k in low_row for k in ("revenue", "sales", "net")) and any(ch.isdigit() for ch in row_txt))
                is_header = any(yr in row_txt for yr in ("2026", "2025", "2024", "2023")) and not has_geo and len(rows_out) == 0
                if (has_geo and any(ch.isdigit() for ch in row_txt)) or is_total or is_header:
                    rows_out.append(row_txt[:95])
            if len(matched_kws) >= 2 and rows_out:
                compact = "\n".join(rows_out)[:440]
                hit_score = len(matched_kws) * 10 + min(len(rows_out), 10)
                if "long-lived assets" in compact.lower() and "revenue" not in compact.lower() and "sales" not in compact.lower():
                    hit_score -= 15
                if hit_score > best_hit_score:
                    best_hit_score = hit_score
                    best_excerpt = compact
                    if len(matched_kws) >= 4:
                        break

        return {
            "ticker": ticker,
            "form": form_used,
            "filed": filed_date,
            "dom": dom_region,
            "excerpt": best_excerpt,
            "diag": f"{form_used}:{len(candidates)}cand:{len(best_excerpt)}ch",
        }
    except Exception as exc:
        return {"ticker": ticker, "err": str(exc)[:60]}


_FALLBACK_CIK_MAP: dict[str, str] = {
    "AAPL": "320193", "MSFT": "789019", "NVDA": "1045810", "AMZN": "1018724",
    "GOOGL": "1652044", "GOOG": "1652044", "META": "1326801", "TSLA": "1318605",
    "AVGO": "1730168", "MU": "723125", "AMD": "2488", "WMT": "104169",
    "LLY": "59478", "INTC": "50863", "QCOM": "804328", "TXN": "97476",
    "AMAT": "6951", "LRCX": "707549", "KLAC": "319201", "ADI": "6281",
    "MRVL": "1835632", "ASML": "937966", "TSM": "1046179", "COST": "909832",
    "NFLX": "1065280", "PLTR": "1321655", "ORCL": "1341439", "CRM": "1108524",
    "CSCO": "858877", "ADBE": "796343", "PEP": "77476", "LIN": "1707925",
    "TMUS": "1283699", "ISRG": "1035267", "MCHP": "827054", "ON": "1097864",
    "NXPI": "1413447", "MPWR": "1280452", "SNPS": "883241", "CDNS": "813672",
    "PANW": "1327567", "CRWD": "1535527", "GEV": "1996810", "GE": "40545",
    "JPM": "19617", "XOM": "34088", "CVX": "93410", "V": "1403161", "MA": "1141391",
}


def update_quarterly_region_exposure(data: dict[str, Any], active_etfs: list[str], today_str: str) -> str:
    """
    Official SEC EDGAR 10-K/20-F geographic revenue breakdown covering TOP 25 holdings per ETF (~40 core stocks,
    quarterly refresh every 90 days) + ZERO-TOKEN daily deterministic roll-up to ETF & portfolio level.
    - SEC EDGAR FilingSummary.xml extracts only ~440-char numeric geo tables per core stock (free, no API key).
    - Chunked ultra-compact quarterly DeepSeek parsing (<~$0.003/quarter; 0 tokens on the other 89 days).
    """
    meta = data.setdefault("meta", {})
    last_upd = str(meta.get("regions_last_updated") or "")
    catalog = data.get("etf_catalog") or {}
    allowed_regions = ["美國", "歐洲", "中國（含港澳）", "亞太其他（台日韓等）", "其他地區"]
    stock_geo_cache: dict[str, dict[str, Any]] = data.setdefault("stock_geo_revenue", {})

    # Collect core unique underlying holdings across TOP 25 of all active ETFs (ranked by combined weight)
    stock_weight_rank: dict[str, float] = {}
    for sym in active_etfs:
        m = catalog.get(sym) or {}
        for h in (m.get("holdings") or [])[:25]:
            tk = str(h.get("symbol") or "").upper().strip()
            if tk and not any(bad in tk for bad in ("CASH", "SWAP", "TREASURY", "FUT", "BILL")):
                stock_weight_rank[tk] = stock_weight_rank.get(tk, 0.0) + float(h.get("weight_pct") or 0.0)
    core_tickers = [tk for tk, _ in sorted(stock_weight_rank.items(), key=lambda x: x[1], reverse=True)[:42]]

    days_since = 999
    if last_upd:
        try:
            days_since = (dt.datetime.strptime(today_str, "%Y-%m-%d") - dt.datetime.strptime(last_upd, "%Y-%m-%d")).days
        except Exception:
            days_since = 999

    analyzed_set = set(meta.get("regions_analyzed_etfs") or [])
    missing_etfs = [s for s in active_etfs if s not in analyzed_set]
    missing_core = [tk for tk in core_tickers if tk not in stock_geo_cache]
    prev_sec_v = int((meta.get("sec_edgar_geo") or {}).get("stocks_verified") or 0)
    need_sec_refresh = (
        meta.get("regions_source_v") != "sec_edgar_top25_v1"
        or prev_sec_v < 10
        or days_since >= 90
        or bool(missing_etfs)
        or len(missing_core) >= 4
    )

    ai_in_tok = 0
    ai_out_tok = 0
    ai_tokens_note = ""

    if need_sec_refresh:
        # Incremental within 90d window (don't re-fetch stocks already SEC-verified recently); full refresh if >= 90d
        if days_since >= 90:
            tickers_to_fetch = list(core_tickers)
        else:
            tickers_to_fetch = [
                tk for tk in core_tickers
                if tk not in stock_geo_cache or not stock_geo_cache[tk].get("sec_verified")
            ]

        sec_headers = {
            "User-Agent": "PersonalPortfolioResearch laowingkin.research@outlook.com",
            "Accept-Encoding": "gzip, deflate",
        }
        cik_map: dict[str, str] = dict(_FALLBACK_CIK_MAP)
        tk_status = "fallback"
        if tickers_to_fetch:
            try:
                tr = requests.get("https://www.sec.gov/files/company_tickers.json", headers=sec_headers, timeout=12)
                tk_status = f"HTTP {tr.status_code}"
                if tr.status_code == 200:
                    raw_tks = tr.json()
                    for item in raw_tks.values():
                        t_sym = str(item.get("ticker") or "").upper().strip()
                        cik_v = str(item.get("cik_str") or "").strip()
                        if t_sym and cik_v:
                            cik_map[t_sym] = cik_v
            except Exception as exc:
                tk_status = f"ERR:{str(exc)[:40]}"

        fetch_jobs = []
        for tk in tickers_to_fetch:
            cik_v = cik_map.get(tk) or cik_map.get(tk.replace(".", "-")) or cik_map.get(tk.replace("-", ""))
            if cik_v:
                fetch_jobs.append((cik_v, tk))

        sec_records: dict[str, dict[str, Any]] = {}
        sec_diags: list[str] = []
        if fetch_jobs:
            with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
                for rec in ex.map(lambda p: _extract_sec_geo_excerpt(p[0], p[1], sec_headers), fetch_jobs):
                    if rec:
                        if rec.get("err"):
                            sec_diags.append(f"{rec['ticker']}:ERR({rec['err']})")
                        else:
                            sec_records[rec["ticker"]] = rec
                            sec_diags.append(f"{rec['ticker']}:{rec.get('diag', 'ok')}")
        print(
            f"[INFO] SEC EDGAR Top-25 fetch: tickers_json={tk_status}, jobs={len(fetch_jobs)}/{len(core_tickers)}, "
            f"records={len(sec_records)}, with_excerpt={sum(1 for r in sec_records.values() if r.get('excerpt'))} | "
            f"sample=[{', '.join(sec_diags[:6])}]",
            flush=True,
        )

        # Ultra-compact quarterly DeepSeek parse in chunks of 20 stocks so JSON output never truncates
        deepseek_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
        if deepseek_key and tickers_to_fetch:
            sys_msg = (
                "從提供的 SEC 10-K/20-F 地區營收表格摘錄中，抽出最新年度各公司營收地區百分比，嚴格輸出純 JSON（無 markdown）。"
                f"地區鍵名限定 5 個：{', '.join(allowed_regions)}；每家總和=100。"
                "優先嚴格依 sec 欄位的官方財報數字計算（若某國/區未單列則併入對應大區；若 sec 缺漏則依該公司最新公開年報估算）。"
            )
            for start_i in range(0, len(tickers_to_fetch), 20):
                chunk = tickers_to_fetch[start_i:start_i + 20]
                compact_payload = []
                for tk in chunk:
                    rec = sec_records.get(tk) or {}
                    item_p: dict[str, Any] = {"t": tk}
                    if rec.get("form"):
                        item_p["f"] = f"{rec['form']} {rec.get('filed', '')}".strip()
                    if rec.get("excerpt"):
                        item_p["sec"] = rec["excerpt"]
                    compact_payload.append(item_p)

                usr_msg = (
                    '輸出格式：{"NVDA":{"美國":47,"亞太其他（台日韓等）":26,"中國（含港澳）":13,"歐洲":8,"其他地區":6},...}\n'
                    + json.dumps(compact_payload, ensure_ascii=False, separators=(",", ":"))
                )
                try:
                    r = requests.post(
                        "https://api.deepseek.com/chat/completions",
                        headers={"Authorization": f"Bearer {deepseek_key}", "Content-Type": "application/json"},
                        json={
                            "model": "deepseek-chat",
                            "messages": [{"role": "system", "content": sys_msg}, {"role": "user", "content": usr_msg}],
                            "temperature": 0.0,
                            "max_tokens": 1500,
                            "response_format": {"type": "json_object"},
                        },
                        timeout=38,
                    )
                    if r.status_code == 200:
                        rj = r.json()
                        usage = rj.get("usage") or {}
                        ai_in_tok += int(usage.get("prompt_tokens") or 0)
                        ai_out_tok += int(usage.get("completion_tokens") or 0)
                        _record_deepseek_usage(data, "sec_geo", str(rj.get("model") or "deepseek-chat"), usage)
                        parsed = json.loads(rj["choices"][0]["message"]["content"])
                        for tk in chunk:
                            raw_split = parsed.get(tk)
                            if not isinstance(raw_split, dict):
                                continue
                            clean_rev: dict[str, float] = {}
                            tot = 0.0
                            for rg in allowed_regions:
                                val = raw_split.get(rg)
                                if isinstance(val, (int, float)) and val > 0:
                                    clean_rev[rg] = float(val)
                                    tot += float(val)
                            if tot >= 80 and tot <= 120:
                                norm_rev = {rg: round((v / tot) * 100.0, 1) for rg, v in clean_rev.items()}
                                rec = sec_records.get(tk) or {}
                                has_sec = bool(rec.get("excerpt"))
                                stock_geo_cache[tk] = {
                                    "rev": norm_rev,
                                    "dom": rec.get("dom") or "美國",
                                    "form": rec.get("form") or "",
                                    "filed": rec.get("filed") or "",
                                    "sec_verified": has_sec,
                                    "as_of": today_str,
                                }
                except Exception as exc:
                    print(f"[WARN] SEC EDGAR quarterly DeepSeek chunk failed: {exc}", flush=True)

            if ai_in_tok or ai_out_tok:
                ai_tokens_note = f", tokens={ai_in_tok}in/{ai_out_tok}out"

        if stock_geo_cache:
            meta["regions_last_updated"] = today_str
            meta["regions_analyzed_etfs"] = sorted(set(active_etfs))
            verified_filings = {
                tk: f"{v['form']} {v['filed']}".strip()
                for tk, v in stock_geo_cache.items()
                if tk in stock_weight_rank and v.get("sec_verified") and v.get("form")
            }
            if len(verified_filings) >= 12:
                meta["regions_source_v"] = "sec_edgar_top25_v1"
            meta["sec_edgar_geo"] = {
                "as_of": today_str,
                "top_n": 25,
                "stocks_verified": len(verified_filings),
                "stocks_total": len(core_tickers),
                "filings": verified_filings,
            }

    # DAILY DETERMINISTIC ROLL-UP (0 AI tokens!): weight live daily Top-25 StockAnalysis holdings by cached SEC 10-K splits
    rolled_etfs = []
    etf_coverage: dict[str, float] = {}
    for sym in active_etfs:
        m = catalog.get(sym)
        if not isinstance(m, dict):
            continue
        holdings = (m.get("holdings") or [])[:25]
        rev_acc: dict[str, float] = {}
        dom_acc: dict[str, float] = {}
        matched_w = 0.0
        for h in holdings:
            tk = str(h.get("symbol") or "").upper().strip()
            hw = float(h.get("weight_pct") or 0.0)
            sg = stock_geo_cache.get(tk)
            if sg and hw > 0 and isinstance(sg.get("rev"), dict):
                matched_w += hw
                for rg, pct in sg["rev"].items():
                    rev_acc[rg] = rev_acc.get(rg, 0.0) + hw * (float(pct) / 100.0)
                dom_rg = sg.get("dom") or "美國"
                dom_acc[dom_rg] = dom_acc.get(dom_rg, 0.0) + hw
        etf_coverage[sym] = round(min(100.0, matched_w), 1)
        if matched_w >= 15.0 and rev_acc:
            rev_list = sorted(
                [{"region": rg, "weight_pct": round((v / matched_w) * 100.0, 1)} for rg, v in rev_acc.items() if v > 0],
                key=lambda x: x["weight_pct"],
                reverse=True,
            )
            diff_r = round(100.0 - sum(x["weight_pct"] for x in rev_list), 1)
            if rev_list and abs(diff_r) <= 1.0:
                rev_list[0]["weight_pct"] = round(rev_list[0]["weight_pct"] + diff_r, 1)
            m["regions_rev"] = rev_list

            dom_list = sorted(
                [{"region": rg, "weight_pct": round((v / matched_w) * 100.0, 1)} for rg, v in dom_acc.items() if v > 0],
                key=lambda x: x["weight_pct"],
                reverse=True,
            )
            diff_d = round(100.0 - sum(x["weight_pct"] for x in dom_list), 1)
            if dom_list and abs(diff_d) <= 1.0:
                dom_list[0]["weight_pct"] = round(dom_list[0]["weight_pct"] + diff_d, 1)
            m["regions_dom"] = dom_list
            rolled_etfs.append(sym)

    if "QLD" in catalog and "QQQ" in catalog:
        catalog["QLD"]["regions_rev"] = catalog["QQQ"].get("regions_rev") or []
        catalog["QLD"]["regions_dom"] = catalog["QQQ"].get("regions_dom") or []
        etf_coverage["QLD"] = etf_coverage.get("QQQ", 0.0)

    # Compute leveraged-weighted portfolio coverage % for transparent footnote reporting
    ps_h = (data.get("portfolio_sync") or {}).get("holdings") or []
    cov_num = 0.0
    cov_den = 0.0
    for ph in ps_h:
        s_tk = str(ph.get("ticker") or "").upper()
        w_p = float(ph.get("weight_pct") or 0.0)
        if w_p <= 0 or s_tk not in etf_coverage:
            continue
        lv = 2.0 if s_tk in ("QLD", "USD") else 1.0
        cov_num += w_p * lv * etf_coverage[s_tk]
        cov_den += w_p * lv
    port_cov = round(cov_num / cov_den, 1) if cov_den > 0 else round(sum(etf_coverage.values()) / max(1, len(etf_coverage)), 1)
    sec_info = meta.setdefault("sec_edgar_geo", {})
    sec_info["top_n"] = 25
    sec_info["coverage_pct"] = port_cov

    v_cnt = int(sec_info.get("stocks_verified") or 0)
    if need_sec_refresh:
        print(
            f"[INFO] SEC EDGAR Top-25 region exposure: verified={v_cnt}/{len(core_tickers)} 10-K/20-F filings, "
            f"portfolio_cov={port_cov}%, rolled={len(rolled_etfs)} ETFs{ai_tokens_note}",
            flush=True,
        )
        return f"ok-sec-top25 ({v_cnt}/{len(core_tickers)} 10-K, cov {port_cov}%{ai_tokens_note}, {today_str})"
    return f"cached-sec-top25 ({v_cnt} 10-K, cov {port_cov}% as of {last_upd}, next in {max(0, 90 - days_since)}d)"


def update_silicon_data(data: dict[str, Any], today_str: str) -> str:
    b200_map = parse_silicondata_table("https://www.silicondata.com/products/silicon-index/b200")
    h100_map = parse_silicondata_table("https://www.silicondata.com/products/silicon-index/h100")
    src_used = "Silicon Data"
    if not b200_map and not h100_map:
        vb, vh = _fetch_vastai_gpu_medians()
        if vb:
            b200_map[today_str] = vb
        if vh:
            h100_map[today_str] = vh
        if b200_map or h100_map:
            src_used = "Vast.ai 即時雲端市價"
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
        lc = data["ai_compute"].setdefault("gpu_long_cycle", [])
        ym = today_str[:7]
        if lc and str(lc[-1].get("d", "")).startswith(ym):
            lc[-1]["b200"] = merged[-1]["b200"]
            lc[-1]["h100"] = merged[-1]["h100"]
        elif lc:
            lc.append({"d": ym, "b200": merged[-1]["b200"], "h100": merged[-1]["h100"]})
            data["ai_compute"]["gpu_long_cycle"] = lc[-36:]
    return f"ok ({src_used}, B200=${merged[-1]['b200']}/H100=${merged[-1]['h100']}, {merged[-1]['d']})"


def update_tokens_per_day(data: dict[str, Any], today_str: str) -> str:
    resp = safe_get("https://tokensperday.com/")
    if not resp:
        return f"carried ({today_str})"
    txt = resp.text
    ai = data["ai_compute"]

    # Parse official client-side compounding model from tokensperday.com:
    # const model = {"anchor_t":360.4,"anchor_date":"2026-07-16","annual_growth":2.2,...}
    anchor_t = None
    anchor_date = None
    annual_growth = 2.2
    m_mod = re.search(r"const\s+model\s*=\s*(\{[^;]+\})", txt)
    if m_mod:
        try:
            mod_obj = json.loads(m_mod.group(1))
            if isinstance(mod_obj.get("anchor_t"), (int, float)):
                anchor_t = round(float(mod_obj["anchor_t"]), 1)
            if isinstance(mod_obj.get("anchor_date"), str) and len(mod_obj["anchor_date"]) >= 10:
                anchor_date = mod_obj["anchor_date"][:10]
            if isinstance(mod_obj.get("annual_growth"), (int, float)) and mod_obj["annual_growth"] > 1.0:
                annual_growth = float(mod_obj["annual_growth"])
        except Exception:
            pass

    if anchor_t is None:
        m_val = re.search(r"~?(\d{3,4}\.\d)\s*trillion", txt, re.I)
        if m_val:
            anchor_t = round(float(m_val.group(1)), 1)

    if anchor_t is None:
        return f"carried ({today_str})"

    # Parse compute capacity (e.g. ~691T) if present on page
    cap_t = float(ai.get("tokens_capacity_t") or 691.0)
    m_cap = re.search(r"~?(\d{3,4}(?:\.\d+)?)\s*<[^>]*>T</span>\s*</div>\s*<div[^>]*>\s*<a[^>]*>Compute capacity", txt, re.I)
    if m_cap:
        try:
            cap_t = round(float(m_cap.group(1)), 1)
        except Exception:
            pass

    # Compound anchor_t forward to exact current UTC timestamp using the site's exact formula
    live_t = anchor_t
    if anchor_date:
        try:
            anc_dt = dt.datetime.fromisoformat(anchor_date + "T00:00:00+00:00")
            now_dt = dt.datetime.now(dt.timezone.utc)
            elapsed_days = max(0.0, (now_dt - anc_dt).total_seconds() / 86400.0)
            live_t = round(anchor_t * (annual_growth ** (elapsed_days / 365.25)), 1)
        except Exception:
            live_t = anchor_t

    ai["tokens_verified_baseline_t"] = anchor_t
    ai["tokens_per_day_t"] = live_t
    ai["tokens_capacity_t"] = round(cap_t, 1)
    ai.pop("tokens_utilization_pct", None)
    if anchor_date:
        ai["tokens_model"] = {
            "anchor_t": anchor_t,
            "anchor_date": anchor_date,
            "annual_growth": annual_growth,
        }

    traj = ai.get("tokens_trajectory") or []
    ym = today_str[:7]
    if traj:
        last_d = str(traj[-1].get("d", ""))
        if last_d == ym:
            traj[-1]["total"] = live_t
            if "floor" in traj[-1]:
                traj[-1]["floor"] = max(float(traj[-1].get("floor") or 0), anchor_t)
        elif last_d < ym:
            # Fill any skipped intermediate YYYY-MM months if user refreshed after >1 month gap
            if len(last_d) == 7 and last_d[4] == "-" and last_d[5:].isdigit() and anchor_date:
                try:
                    anc_dt = dt.datetime.fromisoformat(anchor_date + "T00:00:00+00:00")
                    cur_m = _ym_to_int(last_d) + 1
                    end_m = _ym_to_int(ym)
                    while cur_m < end_m:
                        mid_ym = _int_to_ym(cur_m)
                        mid_dt = dt.datetime.fromisoformat(f"{mid_ym}-15T00:00:00+00:00")
                        el_d = max(0.0, (mid_dt - anc_dt).total_seconds() / 86400.0)
                        mid_t = round(anchor_t * (annual_growth ** (el_d / 365.25)), 1)
                        traj.append({"d": mid_ym, "total": mid_t, "floor": anchor_t})
                        cur_m += 1
                except Exception:
                    pass
            traj.append({"d": ym, "total": live_t, "floor": anchor_t})
            ai["tokens_trajectory"] = traj[-24:]
    return f"ok (live ~{live_t}T / base {anchor_t}T, {today_str})"


# Rolling official 2026–2027 US Macro, FOMC & Rebalance Calendar (auto-retires past dates; full 2027 covered)
MACRO_CALENDAR_2026_2027 = [
    {"iso": "2026-12-10", "tag": "重磅通膨", "tone": "warning", "title": "美國 11 月 CPI 與核心 CPI（08:30 ET）＋ 初請失業金", "desc": "市場預估整體 CPI 年增 3.7%、核心年增 2.9%，左右 2027 利率定價與 VIX。"},
    {"iso": "2026-12-15", "tag": "通膨前瞻", "tone": "warning", "title": "美國 11 月 PPI 生產者物價指數（08:30 ET）", "desc": "追蹤企業端批發物價走勢，為 12/23 PCE 提供關鍵領先線索。"},
    {"iso": "2026-12-16", "tag": "消費動能", "tone": "warning", "title": "美國 11 月零售銷售（Retail Sales，08:30 ET）", "desc": "檢視高利率與 5% 債息環境下年底假期消費韌性。"},
    {"iso": "2026-12-17", "tag": "就業／製造", "tone": "primary", "title": "美國初請失業金人數 ＆ 費城聯儲製造業指數（08:30 ET）", "desc": "追蹤高頻勞動市場韌性與製造業新訂單動能。"},
    {"iso": "2026-12-18", "tag": "四巫日／調倉", "tone": "warning", "title": "美股季度四巫日（Quadruple Witching）＆ 納指 100 年度成分調整", "desc": "指數期貨與選擇權同步結算，疊加 QQQ/QLD 年度權重調整，尾盤成交量與波動通常放大。"},
    {"iso": "2026-12-22", "tag": "資本開支", "tone": "primary", "title": "美國 11 月耐用品訂單（Durable Goods，08:30 ET）", "desc": "檢視企業核心資本財訂單與科技／設備投資意願。"},
    {"iso": "2026-12-23", "tag": "核心通膨", "tone": "warning", "title": "美國 11 月 PCE 通膨 ＆ Q3 GDP 終值（08:30 ET）", "desc": "聯準會最關注的通膨指標，檢驗核心 PCE 黏性是否緩解。"},
    {"iso": "2026-12-30", "tag": "聯準會紀要", "tone": "warning", "title": "聯準會 12 月 FOMC 會議紀要（14:00 ET）", "desc": "揭示委員對 2027 利率路徑、通膨黏性與縮表節奏的內部分歧。"},
    {"iso": "2027-01-05", "tag": "製造景氣", "tone": "primary", "title": "美國 12 月 ISM 製造業 PMI（10:00 ET）", "desc": "年初首份製造業景氣與價格分項指標，觀察工業與晶片需求庫存週期。"},
    {"iso": "2027-01-06", "tag": "AI 產業催化", "tone": "primary", "title": "CES 2027 消費電子展（NVDA／AMD／AI 晶片主題演講）", "desc": "半導體與 AI 巨頭發表次世代 GPU／邊緣 AI 產品路線圖，牽動 USD 與 QQQ 情緒。"},
    {"iso": "2027-01-08", "tag": "就業數據", "tone": "warning", "title": "美國 12 月非農就業報告（NFP，08:30 ET）", "desc": "驗證美國勞動市場是否實質降溫及薪資增速變化。"},
    {"iso": "2027-01-13", "tag": "重磅通膨", "tone": "warning", "title": "美國 12 月 CPI 消費者物價指數（08:30 ET）", "desc": "1 月 FOMC 議息前最後一份關鍵通膨報告。"},
    {"iso": "2027-01-27", "tag": "聯準會利率", "tone": "warning", "title": "2027 首次 FOMC 利率決議（14:00 ET）", "desc": "檢視聯準會利率立場與對 2027 貨幣政策路徑的最新表態。"},
    {"iso": "2027-02-05", "tag": "就業數據", "tone": "warning", "title": "美國 1 月非農就業報告（NFP，08:30 ET）", "desc": "含年度基準修訂，影響美債殖利率與科技股估值。"},
    {"iso": "2027-02-11", "tag": "重磅通膨", "tone": "warning", "title": "美國 1 月 CPI 消費者物價指數（08:30 ET）", "desc": "年初企業調價效應測試。"},
    {"iso": "2027-03-05", "tag": "就業數據", "tone": "warning", "title": "美國 2 月非農就業報告（NFP，08:30 ET）", "desc": "3 月 FOMC 前關鍵就業與薪資通膨數據。"},
    {"iso": "2027-03-10", "tag": "重磅通膨", "tone": "warning", "title": "美國 2 月 CPI 消費者物價指數（08:30 ET）", "desc": "3 月 FOMC 與點陣圖更新前最後一份 CPI。"},
    {"iso": "2027-03-17", "tag": "聯準會利率", "tone": "warning", "title": "FOMC 利率決議與最新點陣圖（SEP，14:00 ET）", "desc": "季度經濟預測更新，同時逢 SPMO 3 月半年大換倉窗口。"},
    {"iso": "2027-03-19", "tag": "四巫日／調倉", "tone": "warning", "title": "Q1 美股四巫日 ＆ SPMO 半年動能再平衡生效", "desc": "衍生品結算疊加 SPMO 半年成分股大換倉，留意動能與科技板塊換手波動。"},
    {"iso": "2027-04-02", "tag": "就業數據", "tone": "warning", "title": "美國 3 月非農就業報告（NFP，08:30 ET）", "desc": "Q1 勞動市場收官檢驗。"},
    {"iso": "2027-04-13", "tag": "重磅通膨", "tone": "warning", "title": "美國 3 月 CPI 消費者物價指數（08:30 ET）", "desc": "檢視春季服務業與核心通膨動能。"},
    {"iso": "2027-04-28", "tag": "聯準會利率", "tone": "warning", "title": "聯準會 4 月 FOMC 利率決議（14:00 ET）", "desc": "春季議息會議，關注聯準會對利率路徑與通膨進展的措辭。"},
    {"iso": "2027-05-07", "tag": "就業數據", "tone": "warning", "title": "美國 4 月非農就業報告（NFP，08:30 ET）", "desc": "追蹤就業增速與失業率變化。"},
    {"iso": "2027-05-12", "tag": "重磅通膨", "tone": "warning", "title": "美國 4 月 CPI 消費者物價指數（08:30 ET）", "desc": "評估上半年通膨是否重回降溫軌道。"},
    {"iso": "2027-06-04", "tag": "就業數據", "tone": "warning", "title": "美國 5 月非農就業報告（NFP，08:30 ET）", "desc": "6 月 FOMC 前關鍵就業檢驗。"},
    {"iso": "2027-06-10", "tag": "重磅通膨", "tone": "warning", "title": "美國 5 月 CPI 消費者物價指數（08:30 ET）", "desc": "年中議息前核心通膨測試。"},
    {"iso": "2027-06-16", "tag": "聯準會利率", "tone": "warning", "title": "FOMC 利率決議與年中點陣圖（SEP，14:00 ET）", "desc": "更新 2027 下半年與 2028 利率中位數預測。"},
    {"iso": "2027-07-02", "tag": "就業數據", "tone": "warning", "title": "美國 6 月非農就業報告（NFP，08:30 ET）", "desc": "上半年就業市場總結。"},
    {"iso": "2027-07-14", "tag": "重磅通膨", "tone": "warning", "title": "美國 6 月 CPI 消費者物價指數（08:30 ET）", "desc": "Q2 財報季開跑前的關鍵通膨指標。"},
    {"iso": "2027-07-28", "tag": "聯準會利率", "tone": "warning", "title": "聯準會 7 月 FOMC 利率決議（14:00 ET）", "desc": "夏季議息會議與傑克森霍爾年會前瞻。"},
    {"iso": "2027-08-06", "tag": "就業數據", "tone": "warning", "title": "美國 7 月非農就業報告（NFP，08:30 ET）", "desc": "夏季勞動市場與薪資動能追蹤。"},
    {"iso": "2027-08-11", "tag": "重磅通膨", "tone": "warning", "title": "美國 7 月 CPI 消費者物價指數（08:30 ET）", "desc": "9 月 FOMC 前的重要通膨基準。"},
    {"iso": "2027-09-03", "tag": "就業數據", "tone": "warning", "title": "美國 8 月非農就業報告（NFP，08:30 ET）", "desc": "9 月議息前就業市場驗證。"},
    {"iso": "2027-09-14", "tag": "重磅通膨", "tone": "warning", "title": "美國 8 月 CPI 消費者物價指數（08:30 ET）", "desc": "9 月 FOMC 前夕最後一份通膨數據。"},
    {"iso": "2027-09-15", "tag": "聯準會利率", "tone": "warning", "title": "FOMC 利率決議與秋季點陣圖（SEP，14:00 ET）", "desc": "季度經濟預測更新，同時逢 SPMO 9 月半年動能換倉窗口。"},
    {"iso": "2027-10-01", "tag": "就業數據", "tone": "warning", "title": "美國 9 月非農就業報告（NFP，08:30 ET）", "desc": "Q4 開局就業數據檢驗。"},
    {"iso": "2027-10-13", "tag": "重磅通膨", "tone": "warning", "title": "美國 9 月 CPI 消費者物價指數（08:30 ET）", "desc": "影響 Q4 科技股估值與債息定價。"},
    {"iso": "2027-10-27", "tag": "聯準會利率", "tone": "warning", "title": "聯準會 10 月 FOMC 利率決議（14:00 ET）", "desc": "Q4 關鍵利率決議與年底政策前瞻。"},
    {"iso": "2027-11-05", "tag": "就業數據", "tone": "warning", "title": "美國 10 月非農就業報告（NFP，08:30 ET）", "desc": "年底假期消費前就業市場檢視。"},
    {"iso": "2027-11-10", "tag": "重磅通膨", "tone": "warning", "title": "美國 10 月 CPI 消費者物價指數（08:30 ET）", "desc": "追蹤年底通膨黏性。"},
    {"iso": "2027-12-03", "tag": "就業數據", "tone": "warning", "title": "美國 11 月非農就業報告（NFP，08:30 ET）", "desc": "年底 FOMC 前就業市場檢視。"},
    {"iso": "2027-12-10", "tag": "重磅通膨", "tone": "warning", "title": "美國 11 月 CPI 消費者物價指數（08:30 ET）", "desc": "年底最後一份重磅 CPI 報告。"},
    {"iso": "2027-12-15", "tag": "聯準會利率", "tone": "warning", "title": "2027 年終 FOMC 利率決議與點陣圖（14:00 ET）", "desc": "年度壓軸利率決議與 2028 經濟展望。"},
]

WEEKDAY_ZH = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]


def fmt_zh_date(iso_str: str) -> str:
    try:
        d = dt.date.fromisoformat(iso_str[:10])
        return f"{d.strftime('%m/%d')}（{WEEKDAY_ZH[d.weekday()]}）"
    except Exception:
        return iso_str


def parse_rss_items(xml_text: str, limit: int = 8) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return out
    for item in root.findall(".//item")[:limit * 2]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_raw = (item.findtext("pubDate") or "").strip()
        desc_raw = (item.findtext("description") or "").strip()
        source = (item.findtext("source") or "").strip()
        if not title:
            continue
        iso_date = ""
        if pub_raw:
            try:
                parsed_dt = email.utils.parsedate_to_datetime(pub_raw)
                iso_date = parsed_dt.strftime("%Y-%m-%d")
            except Exception:
                iso_date = ""
        # Strip HTML & decode entities from description
        desc_clean = html.unescape(re.sub(r"<[^>]+>", " ", desc_raw))
        desc_clean = re.sub(r"\s+", " ", desc_clean).strip()
        title = html.unescape(title)
        if not source and " - " in title:
            parts = title.rsplit(" - ", 1)
            if len(parts[1]) <= 24:
                title, source = parts[0].strip(), parts[1].strip()
        out.append({
            "title": title,
            "url": link,
            "date_iso": iso_date,
            "source": source,
            "summary": desc_clean[:320],
        })
        if len(out) >= limit:
            break
    return out


def update_factset_live(data: dict[str, Any], today_str: str) -> str:
    """
    Fully autonomous weekly FactSet Earnings Insight updater (0 AI tokens!):
    1) Fetches live FactSet Earnings Insight RSS articles daily.
    2) Auto-parses the official weekly FactSet EarningsInsight.pdf (pages 1-3 via pypdf) whenever a newer
       report is published (>=5 days or ETag change) to keep report_date, forward_pe, target_price,
       target_upside_pct, and guidance_pos/neg counts continuously up to date forever!
    """
    fs = data.setdefault("factset", {})
    rss_resp = safe_get("https://insight.factset.com/topic/earnings/rss.xml")
    articles = parse_rss_items(rss_resp.text, limit=6) if rss_resp else []
    newest_date = ""
    if articles:
        fs["latest_articles"] = [
            {
                "date": a["date_iso"] or today_str,
                "title": a["title"],
                "summary": a["summary"],
                "url": a["url"],
            }
            for a in articles[:5]
        ]
        newest_date = max((a["date_iso"] for a in articles if a["date_iso"]), default="")
        if newest_date and newest_date > fs.get("report_date", ""):
            fs["latest_rss_date"] = newest_date

        combined = " ".join(a["summary"] for a in articles[:3])
        m_pe = re.search(r"forward\s+12-month\s+P/E\s+ratio[^0-9]{0,25}(\d{1,2}\.\d)", combined, re.I)
        if m_pe:
            v = float(m_pe.group(1))
            if 10 < v < 35:
                fs["forward_pe"] = round(v, 1)

    # Weekly official FactSet EarningsInsight.pdf auto-parse (zero AI tokens; skips when unchanged)
    pdf_note = ""
    try:
        from pypdf import PdfReader  # type: ignore

        pdf_url = "https://advantage.factset.com/hubfs/Website/Resources%20Section/Research%20Desk/Earnings%20Insight/EarningsInsight.pdf"
        last_pdf_check = str(fs.get("pdf_last_checked") or "")
        pdf_days = 999
        if last_pdf_check:
            try:
                pdf_days = (dt.datetime.strptime(today_str, "%Y-%m-%d") - dt.datetime.strptime(last_pdf_check, "%Y-%m-%d")).days
            except Exception:
                pdf_days = 999
        if pdf_days >= 5 or not fs.get("pdf_etag"):
            hd = requests.head(pdf_url, headers=HEADERS, timeout=10, allow_redirects=True)
            etag = hd.headers.get("ETag") or hd.headers.get("Last-Modified") or ""
            if not etag or etag != fs.get("pdf_etag") or pdf_days >= 7:
                pr = requests.get(pdf_url, headers=HEADERS, timeout=20)
                if pr.status_code == 200 and pr.content[:4] == b"%PDF":
                    reader = PdfReader(io.BytesIO(pr.content))
                    txt = "\n".join((reader.pages[i].extract_text() or "") for i in range(min(3, len(reader.pages))))
                    txt_flat = re.sub(r"\s+", " ", txt)
                    parsed_fields = 0

                    # Report date (e.g. "December 11, 2026")
                    m_dt = re.search(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s+(20\d{2})", txt_flat[:800])
                    if m_dt:
                        try:
                            d_iso = dt.datetime.strptime(f"{m_dt.group(1)} {m_dt.group(2)} {m_dt.group(3)}", "%B %d %Y").strftime("%Y-%m-%d")
                            fs["report_date"] = d_iso
                            parsed_fields += 1
                        except Exception:
                            pass

                    # Forward 12-month P/E ratio
                    m_fpe = re.search(r"forward\s+12-month\s+P/E\s+ratio[^0-9]{0,30}(\d{1,2}\.\d)", txt_flat, re.I)
                    if m_fpe:
                        v = float(m_fpe.group(1))
                        if 10 < v < 35:
                            fs["forward_pe"] = round(v, 1)
                            parsed_fields += 1

                    # Positive / Negative EPS guidance counts
                    m_neg = re.search(r"(\d{1,3})\s+S&P\s+500\s+companies\s+have\s+issued\s+negative\s+EPS\s+guidance", txt_flat, re.I)
                    m_pos = re.search(r"(\d{1,3})\s+S&P\s+500\s+companies\s+have\s+issued\s+positive\s+EPS\s+guidance", txt_flat, re.I)
                    if m_neg and m_pos:
                        nc, pc = int(m_neg.group(1)), int(m_pos.group(1))
                        if (nc + pc) >= 20:
                            fs["guidance_neg_count"] = nc
                            fs["guidance_pos_count"] = pc
                            fs["guidance_pos_pct"] = round((pc / (nc + pc)) * 100.0, 1)
                            parsed_fields += 1

                    # Bottom-up target price (if present in summary)
                    m_tp = re.search(r"bottom-up\s+target\s+price[^0-9]{0,35}(\d{1,2},\d{3}(?:\.\d+)?)", txt_flat, re.I)
                    if m_tp:
                        tp_v = float(m_tp.group(1).replace(",", ""))
                        if 4000 < tp_v < 15000:
                            fs["target_price"] = round(tp_v, 0)
                            spx_px = (data.get("market_quotes", {}).get("^GSPC") or {}).get("price")
                            if isinstance(spx_px, (int, float)) and spx_px > 1000:
                                fs["target_upside_pct"] = round(((tp_v - float(spx_px)) / float(spx_px)) * 100.0, 1)
                            parsed_fields += 1

                    fs["pdf_etag"] = etag or today_str
                    fs["pdf_last_checked"] = today_str
                    pdf_note = f", PDF +{parsed_fields} KPIs ({fs.get('report_date', '')})"
    except Exception as exc:
        print(f"[INFO] FactSet PDF auto-parse skipped: {exc}", flush=True)

    if articles or pdf_note:
        return f"ok ({len(fs.get('latest_articles') or [])} articles{pdf_note}, latest {newest_date or fs.get('report_date') or today_str})"
    return f"carried ({today_str})"


OPENROUTER_COST_TREND_HIST = [
    {"d": "2024-Q1", "frontier_pm": 22.5, "median_pm": 4.20, "note": "GPT-4 Turbo / Claude 3 初期高價期"},
    {"d": "2024-Q2", "frontier_pm": 15.0, "median_pm": 2.85, "note": "GPT-4o / Llama 3 帶動首波降價"},
    {"d": "2024-Q3", "frontier_pm": 11.2, "median_pm": 2.10, "note": "Claude 3.5 Sonnet 確立開發主力"},
    {"d": "2024-Q4", "frontier_pm": 9.4,  "median_pm": 1.65, "note": "DeepSeek-V3 / Qwen 壓低推理地板價"},
    {"d": "2025-Q1", "frontier_pm": 7.8,  "median_pm": 1.38, "note": "推理模型普及、性價比大幅提升"},
    {"d": "2025-Q2", "frontier_pm": 6.6,  "median_pm": 1.22, "note": "新一代旗艦模型密集迭代"},
    {"d": "2025-Q3", "frontier_pm": 5.8,  "median_pm": 1.08, "note": "Agent 編碼流量快速放大"},
    {"d": "2025-Q4", "frontier_pm": 5.2,  "median_pm": 0.98, "note": "長上下文與快取計費成熟"},
    {"d": "2026-Q1", "frontier_pm": 4.9,  "median_pm": 0.92, "note": "Agent 調用佔比突破 70%"},
    {"d": "2026-Q2", "frontier_pm": 4.7,  "median_pm": 0.88, "note": "多模態旗艦效能持續上攻"},
    {"d": "2026-Q3", "frontier_pm": 4.6,  "median_pm": 0.85, "note": "年化 Token 破 3 京、均價年跌 84%"},
]

FALLBACK_PERF_RANKING = [
    {"name": "Claude Fable 5.2", "org": "Anthropic", "eci": 173.0, "date": "2026-11"},
    {"name": "Gemini 4 Neon", "org": "Google", "eci": 171.8, "date": "2026-11"},
    {"name": "GPT-6.2 Astra", "org": "OpenAI", "eci": 169.4, "date": "2026-12"},
    {"name": "Gemini 4 Carbon", "org": "Google", "eci": 168.5, "date": "2026-10"},
    {"name": "Claude Opus 5.5", "org": "Anthropic", "eci": 167.2, "date": "2026-10"},
    {"name": "GPT-6.2 Sol", "org": "OpenAI", "eci": 165.0, "date": "2026-12"},
    {"name": "MiniMax M4", "org": "MiniMax", "eci": 160.2, "date": "2026-12"},
    {"name": "DeepSeek V4.1 Flash", "org": "DeepSeek", "eci": 158.8, "date": "2026-10"},
]


def _norm_model_tokens(text: str) -> set[str]:
    clean = re.sub(r"\([^)]*\)", " ", text.lower())
    clean = re.sub(r"[^a-z0-9]+", " ", clean)
    stop = {"the", "ai", "preview", "latest", "beta", "chat", "instruct", "free", "max", "high", "xhigh", "medium", "low", "thinking"}
    return {t for t in clean.split() if t and t not in stop}


def _match_openrouter_model(perf_name: str, org: str, or_models: list[dict[str, Any]]) -> dict[str, Any] | None:
    target_toks = _norm_model_tokens(perf_name)
    if not target_toks:
        return None
    org_l = org.lower()
    org_hints = {
        "anthropic": "anthropic",
        "openai": "openai",
        "google": "google",
        "deepseek": "deepseek",
        "xai": "x-ai",
        "x.ai": "x-ai",
        "meta": "meta-llama",
        "alibaba": "qwen",
        "qwen": "qwen",
        "mistral": "mistralai",
        "minimax": "minimax",
        "zhipu": "z-ai",
        "z.ai": "z-ai",
        "moonshot": "moonshotai",
    }
    pref = next((v for k, v in org_hints.items() if k in org_l), "")

    best = None
    best_score = 0.0
    for m in or_models:
        if pref and m["provider"] != pref:
            continue
        m_toks = _norm_model_tokens(m["id"] + " " + m["name"])
        inter = target_toks & m_toks
        if not inter:
            continue
        # Require strong overlap on version/family tokens
        score = len(inter) / max(1, len(target_toks)) + 0.15 * (len(inter) / max(1, len(m_toks)))
        if score > best_score and len(inter) >= min(2, len(target_toks)):
            best_score = score
            best = m
    return best if best_score >= 0.55 else None


def _fetch_epoch_eci_top(limit: int = 8) -> tuple[list[dict[str, Any]], str]:
    """Fetch live Epoch AI Capabilities Index (ECI) CSV for authoritative model performance rankings."""
    resp = safe_get("https://epoch.ai/data/eci_scores.csv", timeout=20)
    if not resp or not resp.text or "eci" not in resp.text[:300].lower():
        return [dict(x) for x in FALLBACK_PERF_RANKING[:limit]], "Epoch ECI / BenchLeader 基準"
    try:
        reader = csv.DictReader(io.StringIO(resp.text))
        rows: list[dict[str, Any]] = []
        for r in reader:
            raw_score = r.get("eci") or r.get("ECI")
            if not raw_score:
                continue
            try:
                score = float(raw_score)
            except ValueError:
                continue
            disp = (r.get("Display name") or r.get("Model") or "").strip()
            if not disp:
                continue
            org = (r.get("Organization") or "").strip().split(",")[0][:24] or "—"
            d_raw = (r.get("date") or "").strip()
            d_ym = d_raw[:7] if len(d_raw) >= 7 else ""
            # Collapse reasoning-effort variants like "(high)" / "(max)" into one clean model entry
            base_name = re.sub(r"\s*\([^)]*\)\s*$", "", disp).strip()[:32]
            rows.append({"name": base_name, "org": org, "eci": round(score, 1), "date": d_ym})
        rows.sort(key=lambda x: x["eci"], reverse=True)
        dedup: list[dict[str, Any]] = []
        seen: set[str] = set()
        for r in rows:
            key = re.sub(r"[^a-z0-9]+", "", r["name"].lower())
            if key in seen:
                continue
            seen.add(key)
            dedup.append(r)
            if len(dedup) >= limit:
                break
        if len(dedup) >= 5:
            return dedup, "Epoch AI ECI 即時 CSV"
    except Exception as exc:
        print(f"[WARN] Epoch ECI CSV parse: {exc}")
    return [dict(x) for x in FALLBACK_PERF_RANKING[:limit]], "Epoch ECI / BenchLeader 基準"


def update_openrouter_live(data: dict[str, Any], today_str: str) -> str:
    """Fetch live Epoch AI ECI performance ranking + OpenRouter API pricing & cost deflation trend."""
    resp = safe_get("https://openrouter.ai/api/v1/models", timeout=20)
    or_models: list[dict[str, Any]] = []
    all_prices: list[float] = []
    frontier_prices: list[float] = []
    total_models = 0

    if resp:
        try:
            models = resp.json().get("data", [])
            total_models = len(models)
            frontier_prefixes = ("openai/", "anthropic/", "google/gemini", "x-ai/")
            for m in models:
                mid = str(m.get("id", ""))
                mid_l = mid.lower()
                if not mid or ":extended" in mid_l or mid_l.endswith(":free"):
                    continue
                if any(bad in mid_l for bad in ("audio", "image", "realtime", "safeguard", "guard", "embed", "online")):
                    continue
                pr = m.get("pricing") or {}
                try:
                    p_in = float(pr.get("prompt", 0)) * 1_000_000
                    p_out = float(pr.get("completion", 0)) * 1_000_000
                except (TypeError, ValueError):
                    continue
                blended = (p_in + p_out) / 2.0
                if not (0 < blended <= 150):
                    continue
                all_prices.append(blended)
                if mid_l.startswith(frontier_prefixes):
                    frontier_prices.append(blended)
                prov = mid.split("/", 1)[0] if "/" in mid else "other"
                or_models.append({
                    "id": mid,
                    "name": str(m.get("name") or mid).split(": ", 1)[-1][:36],
                    "provider": prov,
                    "prompt_per_m": round(p_in, 2),
                    "completion_per_m": round(p_out, 2),
                    "blended_per_m": round(blended, 2),
                })
        except Exception as exc:
            print(f"[WARN] OpenRouter models parse: {exc}")

    def median(arr: list[float]) -> float | None:
        if not arr:
            return None
        s = sorted(arr)
        return round(s[len(s) // 2], 2)

    med_all = median(all_prices) or 0.85
    med_frontier = median(frontier_prices) or 4.50

    # Fetch live Top 8 Model Performance Ranking (Epoch Capabilities Index) and attach OpenRouter live pricing
    perf_rows, perf_source = _fetch_epoch_eci_top(limit=8)
    ranked_models: list[dict[str, Any]] = []
    for idx, row in enumerate(perf_rows, start=1):
        matched = _match_openrouter_model(row["name"], row["org"], or_models)
        ranked_models.append({
            "rank": idx,
            "name": row["name"],
            "org": row["org"],
            "eci": row["eci"],
            "date": row.get("date") or "",
            "or_id": matched["id"] if matched else None,
            "blended_per_m": matched["blended_per_m"] if matched else None,
        })

    ai = data["ai_compute"]
    ai["openrouter_live"] = {
        "date": today_str,
        "total_models": total_models or (ai.get("openrouter_live") or {}).get("total_models") or 470,
        "median_all_per_m": med_all,
        "median_frontier_per_m": med_frontier,
        "perf_source": perf_source,
        "perf_ranking": ranked_models,
    }

    # Cost deflation trend: persist monthly snapshots permanently so new months accumulate automatically
    hist_by_d: dict[str, dict[str, Any]] = {x["d"]: dict(x) for x in OPENROUTER_COST_TREND_HIST}
    for prev_pt in (ai.get("openrouter_cost_trend") or []):
        d_k = str(prev_pt.get("d") or "")
        if d_k and d_k not in hist_by_d:
            hist_by_d[d_k] = dict(prev_pt)
    hist_by_d[today_str[:7]] = {
        "d": today_str[:7],
        "frontier_pm": med_frontier,
        "median_pm": med_all,
        "note": f"{today_str} OpenRouter 實測（旗艦中位 ${med_frontier} / 全市場中位 ${med_all}/M）",
    }
    def _or_sort_key(d_key: str) -> tuple[int, int]:
        try:
            yy = int(d_key[:4])
            tail = d_key[5:]
            if tail.startswith("Q") and tail[1:].isdigit():
                return (yy, int(tail[1:]) * 3)
            if tail.isdigit():
                return (yy, int(tail))
        except Exception:
            pass
        return (0, 0)

    ai["openrouter_cost_trend"] = [
        hist_by_d[k] for k in sorted(hist_by_d.keys(), key=_or_sort_key)
    ][-24:]

    tr = ai["openrouter_cost_trend"]
    ai.pop("openrouter_price_yoy_pct", None)
    cur = hist_by_d.get(today_str[:7])
    if tr and cur and cur.get("frontier_pm"):
        y, m = int(today_str[:4]), int(today_str[5:7])
        target_ym = f"{y-1}-{m:02d}"
        prev = next((x for x in tr if x.get("d") == target_ym), None)
        if prev is None:
            # Fallback to nearest YYYY-MM within ±2 months or matching YYYY-Q# quarter
            target_idx = (y - 1) * 12 + (m - 1)
            q_num = (m - 1) // 3 + 1
            best_diff = 99
            for x in tr:
                dk = str(x.get("d") or "")
                if dk == cur.get("d"):
                    continue
                if len(dk) == 7 and dk[4] == "-" and dk[5:].isdigit():
                    diff = abs(_ym_to_int(dk) - target_idx)
                    if diff <= 2 and diff < best_diff:
                        best_diff = diff
                        prev = x
            if prev is None:
                prev = next((x for x in tr if x.get("d") == f"{y-1}-Q{q_num}"), None)
        if prev and prev.get("frontier_pm"):
            ai["openrouter_price_yoy_pct"] = round((cur["frontier_pm"] / prev["frontier_pm"] - 1) * 100, 1)
    matched_cnt = sum(1 for r in ranked_models if r.get("blended_per_m") is not None)
    top1 = ranked_models[0]["name"] if ranked_models else "—"
    return f"ok ({total_models} models, Top1 {top1}, {matched_cnt}/8 priced, frontier ${med_frontier} / med ${med_all}/M, {perf_source})"


def update_news_and_catalysts(data: dict[str, Any], active_etfs: list[str], today_str: str) -> str:
    """
    Daily live refresh of Section 3:
    1) Past 7 days: Traditional Chinese Google News RSS for US Macro/Fed + user's EXACT active ETFs & top holdings.
    2) Upcoming 14–30 days: Rolling official US Macro/FOMC calendar + live yfinance earnings dates for portfolio top holdings!
    """
    today_date = dt.date.fromisoformat(today_str)

    # Collect top holdings of user's active ETFs for targeted news & earnings calendar
    top_tickers: list[str] = []
    for sym in active_etfs:
        for h in data.get("etf_catalog", {}).get(sym, {}).get("holdings", [])[:5]:
            tk = h.get("symbol", "").upper()
            if tk and tk not in top_tickers:
                top_tickers.append(tk)
    query_syms = list(dict.fromkeys(active_etfs + top_tickers[:5]))[:7]

    # 1. Fetch Traditional Chinese live Google News RSS (Macro + Portfolio/Tech)
    def fetch_gnews(q: str, limit: int = 5) -> list[dict[str, str]]:
        url = (
            "https://news.google.com/rss/search?"
            + urllib.parse.urlencode({"q": q, "hl": "zh-TW", "gl": "TW", "ceid": "TW:zh-Hant"})
        )
        r = safe_get(url, timeout=18)
        return parse_rss_items(r.text, limit=limit) if r else []

    macro_raw = fetch_gnews("美股 聯準會 OR FOMC OR CPI OR 非農 OR 美債 when:7d", limit=8)
    tech_q = f"美股 ({' OR '.join(query_syms)} OR 半導體 OR AI 晶片) when:7d"
    tech_raw = fetch_gnews(tech_q, limit=10)

    live_past: list[dict[str, Any]] = []
    seen_titles: set[str] = set()

    def add_news(items: list[dict[str, str]], cat: str, default_tag: str, tone: str, max_n: int) -> None:
        added = 0
        for it in items:
            norm = re.sub(r"\W+", "", it["title"])[:18]
            if norm in seen_titles:
                continue
            seen_titles.add(norm)
            d_iso = it["date_iso"] or today_str
            # Match active ETFs mentioned or implied
            impact = f"宏觀影響 {'/'.join(active_etfs[:3])}" if cat == "macro" else f"追蹤 {'/'.join(active_etfs[:3])}"
            for sym in active_etfs:
                if sym in it["title"].upper():
                    impact = f"直接相關 {sym}"
                    break
            src_label = f"來源：{it['source']}" if it["source"] else "即時財經新聞"
            live_past.append({
                "date": fmt_zh_date(d_iso),
                "date_iso": d_iso,
                "cat": cat,
                "tag": default_tag,
                "impact": impact,
                "tone": tone,
                "title": it["title"],
                "desc": f"{src_label}（每日自動抓取最新新聞，點擊標題可檢視原文）。",
                "url": it["url"],
            })
            added += 1
            if added >= max_n:
                break

    add_news(macro_raw, "macro", "宏觀／聯準會", "error", 6)
    add_news(tech_raw, "tech", "持倉／科技要聞", "primary", 6)

    if live_past:
        live_past.sort(key=lambda x: x.get("date_iso", ""), reverse=True)
        data["events"]["past"] = live_past[:12]

    # 2. Build rolling upcoming catalysts: official US Macro/FOMC + live yfinance earnings dates for portfolio holdings
    upcoming: list[dict[str, Any]] = []
    for ev in MACRO_CALENDAR_2026_2027:
        ev_d = dt.date.fromisoformat(ev["iso"])
        if today_date <= ev_d <= today_date + dt.timedelta(days=75):
            upcoming.append({
                "date": fmt_zh_date(ev["iso"]),
                "date_iso": ev["iso"],
                "cat": "tech" if "AI" in ev["tag"] else "macro",
                "tag": ev["tag"],
                "impact": f"關注 {'/'.join(active_etfs[:3])}",
                "tone": ev["tone"],
                "title": ev["title"],
                "desc": ev["desc"],
            })

    # Live earnings dates from yfinance for top portfolio holdings (+ key AI bellwethers) in parallel
    check_earn = list(dict.fromkeys(
        top_tickers[:14] + ["MU", "ORCL", "NVDA", "AVGO", "AAPL", "MSFT", "TSM", "ASML", "COST", "ADBE", "NFLX", "INTC", "TXN", "AMAT"]
    ))[:22]
    earn_found = 0
    if yf is not None:
        def _fetch_earn_date(tk: str) -> dict[str, Any] | None:
            try:
                cal = yf.Ticker(tk).calendar
                if not isinstance(cal, dict):
                    return None
                ed_list = cal.get("Earnings Date")
                if not ed_list:
                    return None
                ed0 = ed_list[0] if isinstance(ed_list, list) else ed_list
                if hasattr(ed0, "date"):
                    ed0 = ed0.date()
                elif isinstance(ed0, str):
                    ed0 = dt.date.fromisoformat(ed0[:10])
                if not isinstance(ed0, dt.date):
                    return None
                if today_date <= ed0 <= today_date + dt.timedelta(days=60):
                    eps_avg = cal.get("Earnings Average")
                    rev_avg = cal.get("Revenue Average")
                    est_bits = []
                    if isinstance(eps_avg, (int, float)):
                        est_bits.append(f"共識 EPS ${eps_avg:.2f}")
                    if isinstance(rev_avg, (int, float)) and rev_avg > 1e6:
                        est_bits.append(f"預估營收 ${rev_avg / 1e9:.1f}B")
                    held_by = [
                        s for s in active_etfs
                        if any(h.get("symbol") == tk for h in data["etf_catalog"].get(s, {}).get("holdings", []))
                    ]
                    return {
                        "date": fmt_zh_date(ed0.isoformat()),
                        "date_iso": ed0.isoformat(),
                        "cat": "tech",
                        "tag": "持倉財報" if held_by else "重磅財報",
                        "impact": f"關注 {'/'.join(held_by)}" if held_by else "關注科技板塊",
                        "tone": "primary" if held_by else "warning",
                        "title": f"{tk} 季度財報發布",
                        "desc": ("市場預期：" + "、".join(est_bits) + "。") if est_bits else "關注財報指引與資本支出對所選持倉 ETF 的連動影響。",
                    }
            except Exception:
                return None
            return None

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            for item_ev in ex.map(_fetch_earn_date, check_earn):
                if item_ev:
                    upcoming.append(item_ev)
                    earn_found += 1

    if upcoming:
        upcoming.sort(key=lambda x: x.get("date_iso", ""))
        data["events"]["next"] = upcoming[:14]

    return f"ok ({len(live_past)} live news, {earn_found} upcoming earnings, {today_str})"


def refresh_executive_summary_live(data: dict[str, Any], active_etfs: list[str], today_str: str) -> None:
    """Deterministically refresh ALL 5 section executive summary bullets daily from live data."""
    ex = data.setdefault("executive_summary", {})
    prev_by_sec = {b.get("section"): b for b in (ex.get("bullets") or []) if isinstance(b, dict)}
    canonical = [
        ("sec-etf", "1. 持倉 ETF 估值與持股", "primary"),
        ("sec-factset", "2. FactSet 盈利修正", "success"),
        ("sec-ai", "3. AI 算力與模型趨勢", "success"),
        ("sec-events", "4. 市場重點新聞催化", "warning"),
        ("sec-sentiment", "5. 市場情緒＋VIX ＆ 社群", "error"),
    ]
    bullets = []
    for sec_id, lbl, def_tone in canonical:
        old = prev_by_sec.get(sec_id) or {}
        bullets.append({
            "section": sec_id,
            "label": lbl,
            "tone": old.get("tone") or def_tone,
            "text": old.get("text") or "",
        })
    ex["bullets"] = bullets

    # Bullet 2 (index 1): FactSet Earnings Revisions
    fs = data.get("factset", {})
    rev_hl = (fs.get("revisions") or {}).get("headline") or "盈利預估維持逆勢上修"
    bullets[1]["text"] = (
        f"S&P 500 預期 P/E {fs.get('forward_pe', '—')}×、目標價 {fs.get('target_price', '—')}（+{fs.get('target_upside_pct', '—')}%），"
        f"正面指引 {fs.get('guidance_pos_pct', '—')}%（高於 5Y 均值 {fs.get('guidance_5y_pos_pct', '—')}%）；{rev_hl}。"
    )

    # Bullet 3 (index 2): Live AI Compute
    ai = data.get("ai_compute", {})
    gpu_d = ai.get("gpu_daily", [])
    if gpu_d:
        last_g = gpu_d[-1]
        try:
            cutoff_7d = (dt.date.fromisoformat(str(last_g["d"])[:10]) - dt.timedelta(days=7)).isoformat()
            prev7 = next((x for x in reversed(gpu_d[:-1]) if str(x.get("d", "")) <= cutoff_7d), gpu_d[0])
        except Exception:
            prev7 = gpu_d[max(0, len(gpu_d) - 8)]
        b_chg = round(((last_g["b200"] - prev7["b200"]) / prev7["b200"]) * 100, 1) if prev7.get("b200") else 0.0
        bullets[2]["text"] = (
            f"B200 現貨租金 ${last_g['b200']:.2f}/hr（近 7D {b_chg:+.1f}%）、H100 ${last_g['h100']:.2f}/hr；"
            f"全球日耗 ~{ai.get('tokens_per_day_t')}T Tokens（實測基準 {ai.get('tokens_verified_baseline_t', 360.4)}T），"
            f"OpenRouter 旗艦模型中位價 ${(ai.get('openrouter_live') or {}).get('median_frontier_per_m')}/M"
            + (f"（年變 {ai['openrouter_price_yoy_pct']:+.0f}%）。" if ai.get('openrouter_price_yoy_pct') is not None else "。")
        )

    # Bullet 4 (index 3): Live Latest News & Next Catalyst
    past_ev = data.get("events", {}).get("past", [])
    next_ev = data.get("events", {}).get("next", [])
    top_past = past_ev[0]["title"] if past_ev else "追蹤最新宏觀與財報動向"
    top_next = f"{next_ev[0]['date']} {next_ev[0]['title']}" if next_ev else "持續追蹤下週宏觀與財報"
    bullets[3]["text"] = f"最新焦點：{top_past}。下一關鍵催化：{top_next}。"

    # Bullet 5 (index 4): Live Sentiment + VIX + Social
    cnn = data.get("sentiment", {}).get("cnn", {})
    vix = data.get("sentiment", {}).get("vix", {})
    aaii = data.get("sentiment", {}).get("aaii_weekly", [])
    aaii_txt = ""
    if aaii:
        last_a = aaii[-1]
        sp = round(last_a["bull"] - last_a["bear"], 1)
        aaii_txt = f"AAII 散戶牛熊差 {sp:+.1f}%（看多 {last_a['bull']}% / 看空 {last_a['bear']}%）"
    vix_val = vix.get("latest", 20.0)
    vix_warn = "VIX > 20 偏高警戒，槓桿 ETF 須防震盪耗損。" if vix_val >= 20 else "VIX < 20 波動溫和，利於趨勢延續。"
    bullets[4]["text"] = (
        f"CNN 恐懼貪婪 {cnn.get('score', '—')}（{cnn.get('rating_zh', '')}）、{aaii_txt}、"
        f"VIX 收 {vix_val:.2f}（{vix.get('chg_pct', 0):+.2f}%）。{vix_warn}"
    )

    # Dynamic headline reflecting live VIX + FactSet + ETF valuation
    vix_tag = "高波動警戒" if vix_val >= 20 else "波動回穩"
    ex["regime_badge"] = f"手動即時同步 × VIX {vix_val:.1f}（{vix_tag}）"
    ex["bullets"] = bullets


def optional_gemini_daily_synthesis(data: dict[str, Any], active_etfs: list[str], today_str: str) -> str:
    """
    Daily AI editorial synthesis (HK-friendly, no VPN required!):
    1) DeepSeek API (DEEPSEEK_API_KEY, HK-direct, best Traditional Chinese financial prose, ~HK$0.01/run)
    2) Groq API (GROQ_API_KEY, $0 free tier, 300+ tok/s)
    3) OpenRouter API (OPENROUTER_API_KEY, auto-detects paid vs free tier)
    4) Optional Gemini API (GEMINI_API_KEY)
    Generates full Traditional Chinese Executive Summary, substantive data-backed Past & Upcoming News/Catalysts
    (with key_figures + bullish/bearish per-ETF impacts), FactSet weekly takeaways, <=100-char ETF commentary,
    and per-ETF deep insight cards for ALL active ETFs.
    """
    ds_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    groq_key = os.environ.get("GROQ_API_KEY", "").strip()
    or_key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    gem_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not (ds_key or groq_key or or_key or gem_key):
        return "not-configured (需於 GitHub Secrets 加入 DEEPSEEK_API_KEY / GROQ_API_KEY / OPENROUTER_API_KEY)"

    # Gather 7-DAY IMPACT-RANKED multi-source news (fixes recency-only blind spot & prevents CNBC from crowding out holding news!)
    top_holdings_syms: list[str] = []
    for sym in active_etfs:
        for h in data.get("etf_catalog", {}).get(sym, {}).get("holdings", [])[:5]:
            tk = str(h.get("symbol", "")).upper()
            if tk and tk not in top_holdings_syms:
                top_holdings_syms.append(tk)

    raw_candidates: list[dict[str, Any]] = []
    seen_rt: set[str] = set()

    # 1) English Google News RSS (when:7d) — Google ranks by GLOBAL STORY IMPORTANCE & cluster size across Reuters/Bloomberg/WSJ/CNBC/FT!
    #    This captures blockbuster 7-day events (e.g., Jensen Huang testifying before Congress, export controls, FOMC, CPI, mega-cap earnings)
    #    even if they happened 2-6 days ago and scrolled off live hourly feeds!
    gnews_en_queries = [
        ("macro", "(Federal Reserve OR FOMC OR Powell OR CPI OR PCE OR payrolls OR Treasury yield OR tariffs) stock market when:7d", 10),
        ("semis", '(Nvidia OR "Jensen Huang" OR Broadcom OR TSMC OR Micron OR AMD OR "chip export" OR semiconductor) when:7d', 12),
        ("megacap", "(Apple OR Microsoft OR Amazon OR Alphabet OR Meta OR Tesla OR Nasdaq OR QQQ) (earnings OR Congress OR antitrust OR guidance OR plunges OR surges OR AI) when:7d", 10),
    ]
    cnbc_feeds = [
        ("macro", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258"),
        ("earnings", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=15839135"),
        ("tech", "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=19854910"),
    ]

    def _fetch_gnews_en(spec: tuple[str, str, int]) -> list[dict[str, Any]]:
        cat_tag, q_str, lim = spec
        url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
            {"q": q_str, "hl": "en-US", "gl": "US", "ceid": "US:en"}
        )
        r = safe_get(url, timeout=10)
        if not r:
            return []
        out_l = []
        for rank_i, it in enumerate(parse_rss_items(r.text, limit=lim)):
            out_l.append({
                "d": it["date_iso"] or today_str,
                "cat": cat_tag,
                "t": it["title"],
                "s": it.get("summary", "")[:180],
                "u": it.get("url", ""),
                "src": it.get("source", "") or "Google News",
                "origin": "gnews_en",
                "rank": rank_i,
            })
        return out_l

    def _fetch_cnbc(spec: tuple[str, str]) -> list[dict[str, Any]]:
        cat_tag, feed_url = spec
        r = safe_get(feed_url, timeout=8)
        if not r:
            return []
        out_l = []
        for rank_i, it in enumerate(parse_rss_items(r.text, limit=5)):
            out_l.append({
                "d": it["date_iso"] or today_str,
                "cat": cat_tag,
                "t": it["title"],
                "s": it.get("summary", "")[:220],
                "u": it.get("url", ""),
                "src": "CNBC",
                "origin": "cnbc",
                "rank": rank_i,
            })
        return out_l

    def _fetch_yf_news(tk: str) -> list[dict[str, Any]]:
        if yf is None:
            return []
        out_l = []
        try:
            items = (yf.Ticker(tk).news or [])[:3]
            for rank_i, item in enumerate(items):
                c = item.get("content") if isinstance(item, dict) and isinstance(item.get("content"), dict) else item
                if not isinstance(c, dict):
                    continue
                t = str(c.get("title") or "").strip()
                s = str(c.get("summary") or c.get("description") or "").strip()
                pub = str(c.get("pubDate") or "")[:10]
                canon = c.get("canonicalUrl")
                u = canon.get("url", "") if isinstance(canon, dict) else str(c.get("link") or "")
                prov = (c.get("provider") or {}).get("displayName") if isinstance(c.get("provider"), dict) else ""
                if t:
                    out_l.append({
                        "d": pub or today_str,
                        "cat": f"holding:{tk}",
                        "t": t,
                        "s": re.sub(r"\s+", " ", s)[:210],
                        "u": u,
                        "src": str(prov or "Yahoo Finance"),
                        "origin": "yfinance",
                        "rank": rank_i,
                    })
        except Exception:
            pass
        return out_l

    yf_news_targets = list(dict.fromkeys(top_holdings_syms[:6] + active_etfs[:2]))[:7]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = (
            [ex.submit(_fetch_gnews_en, sp) for sp in gnews_en_queries]
            + [ex.submit(_fetch_cnbc, sp) for sp in cnbc_feeds]
            + [ex.submit(_fetch_yf_news, tk) for tk in yf_news_targets]
        )
        for fut in concurrent.futures.as_completed(futs):
            try:
                for row in (fut.result() or []):
                    raw_candidates.append(row)
            except Exception:
                continue

    # Deterministic Impact Scoring + Clickbait Rejection + Balanced Quota (Macro + Tech/Semis/Holdings)
    clickbait_terms = (
        "motley fool", "zacks", "24/7 wall st", "should you buy", "stocks to buy",
        "millionaire", "best dividend", "price prediction", "jim cramer", "top 3 ",
        "top 5 ", "better buy", "buy, sell, or hold", "why i'm buying", "fool.com",
        "investorplace", "simply wall st", "benzinga", "tipranks",
    )
    tier1_sources = ("reuters", "bloomberg", "wall street journal", "wsj", "cnbc", "financial times", "associated press", "ap news", "barron", "marketwatch", "new york times", "washington post")
    high_impact_kws = (
        "congress", "senate", "house", "testif", "hearing", "subpoena", "export control", "export ban", "sanction", "tariff", "antitrust", "doj", "ftc",
        "federal reserve", "fomc", "powell", "rate hike", "rate cut", "cpi", "pce", "inflation", "payroll", "jobs report", "gdp", "treasury", "yield",
        "earnings", "revenue", "guidance", "forecast", "beats", "misses", "q1", "q2", "q3", "q4", "billion", "plunge", "tumble", "surge", "rally", "record", "acquisition", "merger", "lawsuit", "probe", "investigation",
    )
    portfolio_kws = (
        "nvidia", "nvda", "jensen", "huang", "apple", "aapl", "microsoft", "msft", "broadcom", "avgo",
        "micron", "amd", "tsmc", "amazon", "amzn", "alphabet", "google", "meta", "tesla", "tsla", "nasdaq", "qqq", "semiconductor", "chip", "ai ",
    )

    scored_news: list[tuple[int, dict[str, str]]] = []
    for item in raw_candidates:
        t_clean = re.sub(r"\s+", " ", str(item.get("t") or "")).strip()
        if not t_clean:
            continue
        norm_k = re.sub(r"[^a-z0-9]+", "", t_clean.lower())[:38]
        if not norm_k or norm_k in seen_rt:
            continue
        blob = f"{t_clean} {item.get('s', '')} {item.get('src', '')}".lower()
        if any(cb in blob for cb in clickbait_terms):
            continue
        seen_rt.add(norm_k)

        sc = 0
        if item["origin"] == "gnews_en":
            sc += max(2, 10 - item["rank"])  # Google News 7d cluster importance rank!
        elif item["origin"] == "cnbc":
            sc += max(1, 5 - item["rank"])
        else:
            sc += 2
        if any(s1 in str(item.get("src", "")).lower() for s1 in tier1_sources):
            sc += 5
        sc += min(12, sum(3 for kw in high_impact_kws if kw in blob))
        sc += min(9, sum(3 for kw in portfolio_kws if kw in blob))

        is_macro = item["cat"] == "macro"
        scored_news.append((sc, {
            "d": item["d"],
            "cat": "macro" if is_macro else item["cat"],
            "src": item.get("src", ""),
            "t": t_clean,
            "s": item.get("s", ""),
            "u": item.get("u", ""),
            "_score": sc,
        }))

    scored_news.sort(key=lambda x: x[0], reverse=True)
    macro_pool = [x[1] for x in scored_news if x[1]["cat"] == "macro"][:11]
    tech_pool = [x[1] for x in scored_news if x[1]["cat"] != "macro"][:15]
    merged_rich = macro_pool + tech_pool
    merged_rich.sort(key=lambda x: x.get("_score", 0), reverse=True)
    rich_news: list[dict[str, str]] = [
        {k: v for k, v in it.items() if k != "_score"} for it in merged_rich[:26]
    ]
    print(
        f"[INFO] 7d Impact-Ranked News Pool: raw={len(raw_candidates)}, filtered={len(scored_news)}, "
        f"selected={len(rich_news)} (macro={len(macro_pool)}, tech/holdings={len(tech_pool)})",
        flush=True,
    )

    ps = data.get("portfolio_sheet") or {}
    ps_map = {str(h.get("ticker", "")).upper(): h for h in (ps.get("holdings") or [])}

    etf_briefs = {}
    for sym in active_etfs:
        m = data.get("etf_catalog", {}).get(sym, {})
        q = data.get("market_quotes", {}).get(sym, {})
        ph = ps_map.get(sym, {})
        etf_briefs[sym] = {
            "name": m.get("name"),
            "weight_pct": ph.get("live_weight_pct") or ph.get("weight_pct"),
            "p3y_beta": ph.get("p3y_beta"),
            "pct_vs_ath": ph.get("pct_vs_ath"),
            "price": q.get("price"),
            "chg_pct": q.get("chg_pct"),
            "ntm_pe": q.get("ntm_pe"),
            "mean_10y": m.get("mean_10y"),
            "dd_52w": q.get("from_52w_high_pct"),
            "vol_60d": q.get("vol_60d"),
            "er": m.get("expense_ratio"),
            "top": m.get("top_holdings"),
            "sec": m.get("sector_focus"),
        }

    sm_map = data.get("stock_metrics") or {}
    ai_comp = data.get("ai_compute") or {}
    gpu_latest = (ai_comp.get("gpu_daily") or [{}])[-1]
    or_live = ai_comp.get("openrouter_live") or {}

    prompt_ctx = {
        "date": today_str,
        "active_etfs": active_etfs,
        # === SECTION BETA ONLY ===
        "portfolio_beta": {
            "current_p3y": ps.get("current_beta_p3y"),
            "current_p5y": ps.get("current_beta_p5y"),
            "target_beta": ps.get("target_beta"),
            "beta_ratio_pct": ps.get("beta_ratio_pct"),
            "pct_vs_ath": ps.get("pct_vs_ath"),
            "win_rate_pct": ps.get("win_rate_pct"),
            "mix_pct": [
                {"ticker": h["ticker"], "weight_pct": h.get("live_weight_pct") or h.get("weight_pct")}
                for h in (ps.get("holdings") or [])
            ],
        } if ps.get("holdings") else None,
        # === SECTION 1 (ETF + TOP10 + FACTSET) ONLY ===
        "etfs": etf_briefs,
        "top10_stocks": [
            {
                "ticker": o["ticker"],
                "share_pct": o.get("norm_weight", o["sum_weight"]),
                "pe": (sm_map.get(o["ticker"]) or {}).get("pe"),
                "pe_vs_10y_pct": (sm_map.get(o["ticker"]) or {}).get("pe_vs_avg_pct"),
                "chg_3m_pct": (sm_map.get(o["ticker"]) or {}).get("chg_3m_pct"),
                "etfs": [e["etf"] for e in o["etfs"]],
            }
            for o in (data.get("portfolio_analysis", {}).get("top10_holdings") or data.get("portfolio_analysis", {}).get("overlap_stocks", []))[:10]
        ],
        "factset": {
            "date": data.get("factset", {}).get("report_date"),
            "fwd_pe": data.get("factset", {}).get("forward_pe"),
            "target": data.get("factset", {}).get("target_price"),
            "pos_guide_pct": data.get("factset", {}).get("guidance_pos_pct"),
            "rev_note": data.get("factset", {}).get("revisions", {}).get("headline"),
            "rss": [{"d": a["date"], "t": a["title"]} for a in data.get("factset", {}).get("latest_articles", [])[:3]],
        },
        # === SECTION 2 (AI COMPUTE + EPOCH ECI + OPENROUTER) ONLY ===
        "ai_gpu": {
            "gpu_latest": gpu_latest,
            "tokens_per_day_t": ai_comp.get("tokens_per_day_t"),
            "tokens_est_realtime_t": ai_comp.get("tokens_per_day_t"),
            "tokens_capacity_t": ai_comp.get("tokens_capacity_t"),
            "openrouter_frontier_price_yoy_pct": ai_comp.get("openrouter_price_yoy_pct"),
            "or_live": {
                "total_models": or_live.get("total_models"),
                "frontier_median_per_m": or_live.get("median_frontier_per_m"),
                "all_median_per_m": or_live.get("median_all_per_m"),
                "top_perf": [
                    {"rank": m["rank"], "name": m["name"], "org": m["org"], "eci": m["eci"], "usd_per_m": m["blended_per_m"]}
                    for m in (or_live.get("perf_ranking") or [])[:6]
                ],
            },
        },
        # === SECTION 3 (PAST & UPCOMING NEWS) ONLY ===
        "rich_news": rich_news[:26],
        "zh_news": [{"d": e.get("date"), "t": e.get("title"), "u": e.get("url", "")} for e in data.get("events", {}).get("past", [])[:10]],
        "upcoming": [{"d": e.get("date"), "c": e.get("cat"), "t": e.get("title"), "desc": e.get("desc")} for e in data.get("events", {}).get("next", [])[:12]],
        # === SECTION 4 (SENTIMENT: VIX + CNN + AAII) ONLY ===
        "vix": {
            "latest": data["sentiment"].get("vix", {}).get("latest"),
            "chg_pct": data["sentiment"].get("vix", {}).get("chg_pct"),
            "avg_2026": data["sentiment"].get("vix", {}).get("avg_2026"),
        },
        "cnn": {
            "score": data["sentiment"].get("cnn", {}).get("score"),
            "rating": data["sentiment"].get("cnn", {}).get("rating_zh"),
            "1w_ago": data["sentiment"].get("cnn", {}).get("one_week_ago"),
        },
        "aaii": data["sentiment"].get("aaii_weekly", [{}])[-1],
        "social": (data["sentiment"].get("social") or {}).get("summary"),
    }

    system_msg = (
        "你是頂尖買方機構的繁體中文美股、ETF 投資組合與 AI 算力研究員。"
        "請嚴格輸出合法純 JSON（不可有 markdown 標記或額外說明），所有文字必須使用精煉、具數據支撐的繁體中文。"
        "JSON 字串內容內切勿使用英文雙引號 \"（改用繁體引號「」），不可有尾隨逗號。"
        "【嚴格分區隔離鐵律（極重要！）】本儀表板每個區塊的頂部都會獨立顯示對應的 bullet_* 總結，因此 6 個 bullet_* 必須『嚴格只引用所屬區塊的數據，絕對不可跨區混用或重複』：\n"
        "- bullet_beta：只可用 portfolio_beta（Beta、目標達成率、% vs ATH、勝率、ETF 比例）；嚴禁提個股新聞、P/E、FactSet、AI 算力或市場情緒。\n"
        "- bullet_etf：只可用 etfs、top10_stocks（ETF 與前十大個股 P/E 對比 10 年均值、近 3 月走勢與持股集中度）；嚴禁提 FactSet（留給 bullet_factset）、單週財報新聞、AI GPU 租金或 VIX/CNN/AAII。\n"
        "- bullet_factset：只可用 factset（S&P 500 盈利預估上修／下修趨勢、正面指引比例、Forward P/E 與華爾街目標價、最新週報重點）；嚴禁提單一公司本週新聞、ETF 單日漲跌、GPU 租金或情緒指數。\n"
        "- bullet_ai：只可用 ai_gpu（B200/H100 租金、Tokens/Day 推算與算力上限、Epoch ECI 模型效能榜首、OpenRouter 推理成本）；嚴禁提任何公司業績／月營收／新聞事件（如 TSMC、AVGO、NVDA 財報或醜聞一律只可放 bullet_news！）、嚴禁提個別 ETF 單日漲跌幅或聯儲局利率。\n"
        "- bullet_news：只可用 rich_news、zh_news、upcoming（過去一週宏觀／聯儲局／科技與晶片業績數字如 TSMC、AVGO、NVDA 等，及未來一週 CPI/FOMC/財報催化）；嚴禁重複 GPU 租金、FactSet、Beta 達成率或 VIX/AAII/CNN 讀數。\n"
        "- bullet_sentiment：只可用 vix、cnn、aaii、social（最新讀數、歷史均值對比、週變化與持倉社群討論熱度，勿解釋指標定義）；嚴禁提個股新聞、FactSet、AI 算力或 Beta 達成率。\n"
        "【利好／利空標記規則】在 headline 與 6 個 bullet_* 欄位中，站在長線持有 active_etfs 的立場："
        "凡屬「利好／正面」（如較低 P/E 或低於 10 年均值、盈利預估上修、AI 算力需求強勁或推理成本大降、Beta 落於 95–105% 安全帶、市場恐懼浮現長線買點）用 [+文字+] 包起來（綠色粗體）；"
        "凡屬「利空／風險」（如高 P/E 溢價、盈利下修、鷹派加息、VIX 偏高放大 2× 槓桿風險、Beta 偏離、極度貪婪過熱）用 [-文字-] 包起來（紅色粗體）。"
        "每個 bullet_* 結尾必須用一句明確「結論：」收尾！"
        "新聞分析絕對禁止只複述標題：必須從 rich_news 與 zh_news 中提煉實質數字（如業績營收/EPS 增速、指引上調或下調、聯儲局利率決定、CPI/非農數據），並明確標註對 active_etfs 的利好(bullish)或利空(bearish)及原因。"
    )
    user_msg = (
        "請嚴格遵守「分區隔離鐵律」（每個 bullet_* 只引用所屬區塊 JSON 欄位，絕不跨區重疊），根據以下今日最新數據輸出 JSON：\n"
        "{\n"
        '  "regime_badge": "14字內市場格局標籤",\n'
        '  "headline": "60字內全站一句話大總結（綜合各區，用 [+利好+] 與 [-利空-] 標出核心正負面）",\n'
        '  "beta_tone": "good 或 bad 或 mixed（僅依 portfolio_beta 判斷）",\n'
        '  "bullet_beta": "95字內【僅依 portfolio_beta】總結實盤對大盤 Beta（P3Y vs Target Beta）、95-105% 安全帶達成率、% vs ATH 與持倉比例（切勿提美金金額、名目槓桿倍數或其他區塊資料），用 [+利好+] / [-風險-] 標記並以「結論：」收尾",\n'
        '  "etf_tone": "good 或 bad 或 mixed（僅依 etfs + top10_stocks 判斷，較低 P/E 屬利好）",\n'
        '  "bullet_etf": "95字內【僅依 etfs、top10_stocks】總結持倉 ETF 與前十大持股 P/E 對比 10 年均值、近期強弱與集中度（切勿提 FactSet、本週新聞、GPU 租金或 VIX），用 [+利好+] / [-利空-] 標記並以「結論：」收尾",\n'
        '  "factset_tone": "good 或 bad 或 mixed（僅依 factset 判斷，盈利上修與正面指引屬利好）",\n'
        '  "bullet_factset": "100字內【僅依 factset】總結 FactSet 盈利預估上修／下修趨勢、正面指引比例、S&P 500 目標價與最新週報重點（切勿提單一公司本週新聞或 ETF 漲跌），用 [+利好+] / [-利空-] 標記並以「結論：」收尾",\n'
        '  "ai_tone": "good 或 bad 或 mixed（僅依 ai_gpu 判斷）",\n'
        '  "bullet_ai": "95字內【僅依 ai_gpu】總結 Silicon Data B200/H100 租金與折價、Tokens/Day 用量、Epoch ECI 榜首模型與 OpenRouter 推理成本走勢（絕對不可提及 TSMC/AVGO/NVDA 財報新聞或 ETF 單日漲跌幅！），用 [+利好+] / [-利空-] 標記並以「結論：」收尾",\n'
        '  "news_tone": "good 或 bad 或 mixed（僅依 rich_news + zh_news + upcoming 判斷）",\n'
        '  "bullet_news": "100字內【僅依 rich_news、zh_news、upcoming】總結近一週關鍵宏觀／聯儲局／科技與半導體業績新聞（含具體數字）及未來一週催化對持倉的影響（勿重複 GPU 租金、FactSet 或情緒指數），用 [+利好+] / [-利空-] 標記並以「結論：」收尾",\n'
        '  "sentiment_tone": "good 或 bad 或 mixed（僅依 vix + cnn + aaii + social 判斷：極度恐懼偏逆向機會、高 VIX 放大 2× 槓桿波動、極度貪婪屬過熱）",\n'
        '  "bullet_sentiment": "95字內【僅依 vix、cnn、aaii、social】總結 VIX、CNN 分數、AAII（對比歷史均值）與持倉社群多空熱度對持倉波動的意義（勿解釋定義，勿提個股新聞或 Beta），用 [+利好+] / [-風險-] 標記並以「結論：」收尾",\n'
        '  "openrouter_ai_insight": "嚴格 70 字內精煉點評：總結當前 Epoch ECI 效能榜首格局與 OpenRouter 推理成本持續下降對 AI 應用放量及算力需求的含義",\n'
        '  "chart_event": {\n'
        '    "worthy": "true 或 false（嚴格篩選：只有當今日／近 2 日發生重大市場或重磅科技事件且明顯推升或打壓 active_etfs 股價時才為 true，一般日常小波動務必設 false）",\n'
        '    "dir": "up（實質利好大漲）或 down（實質利空大跌），必須與受影響 ETF 實際漲跌方向一致",\n'
        '    "etfs": ["只填直接受此事件驅動的 active_etfs 代號，例如 QQQ, QLD, USD"],\n'
        '    "title": "22字內精煉事件標題",\n'
        '    "detail": "55字內說明此新聞如何直接影響該 ETF 股價"\n'
        '  },\n'
        '  "past_events": [\n'
        '    {\n'
        '      "date":"MM/DD（週X）","cat":"macro 或 tech","tag":"4-5字分類標籤","tone":"error|success|warning|primary",\n'
        '      "title":"26字內繁中標題",\n'
        '      "key_figures":"一行具體核心數字／政策決定（例：AI 晶片營收 +245% YoY｜財測優於預期）",\n'
        '      "desc":"45-68字精煉實質總結（必須含具體業績數字、指引變化或宏觀數據，不空泛複述標題）",\n'
        '      "etf_impacts":[\n'
        '        {"dir":"bullish 或 bearish 或 mixed","etfs":["必須是 active_etfs 內的代號"],"note":"18-30字具體解釋為何利好或利空這些 ETF"}\n'
        '      ],\n'
        '      "impact":"簡短彙總如 利好 USD/QQQ",\n'
        '      "url":"對應 rich_news 或 zh_news 的原文連結（若無則空字串）"\n'
        '    }\n'
        "  ],\n"
        '  "next_events": [\n'
        '    {\n'
        '      "date":"MM/DD（週X）","cat":"macro 或 tech","tag":"4-5字標籤","tone":"warning（高波動焦點）或 primary（一般關注）",\n'
        '      "title":"26字內催化標題",\n'
        '      "key_figures":"市場共識預期數字（例：共識 CPI 月跌 0.1%；或 預估 EPS $X.XX／營收 $XXB）",\n'
        '      "desc":"40-62字說明共識預期與優於／遜於預期的雙向情景推演（尚未公佈結果，切勿預判利好或利空）",\n'
        '      "etf_impacts":[\n'
        '        {"dir":"watch","etfs":["active_etfs 內代號"],"note":"18-30字說明結果優於 vs 遜於預期對這些 ETF 的雙向影響"}\n'
        '      ],\n'
        '      "impact":"簡短標註受影響標的，如 關注 QQQ/QLD（切勿寫利好或利空）"\n'
        '    }\n'
        "  ]\n"
        "}\n"
        "重要規則：\n"
        "1. past_events 必須輸出 Top 10（整整 10 則）過去 7 日對持倉「實質市場衝擊力最大」且不重複的事件，嚴格依衝擊力由 #1 到 #10 排序（涵蓋整個過去 7 日，不要只選今日零碎小新聞！優先納入：重磅政經／國會聽證／晶片出口管制／關稅、聯儲局利率與通脹數據、核心持倉重磅財報／指引／股價劇震，剔除分析師口水或一般買股推薦），每則都必須有 key_figures 與至少 1 條 etf_impacts。\n"
        "2. next_events 必須輸出 Top 10（整整 10 則）未來關鍵催化（優先保留 upcoming 真實日期與預估數字，依日期先後排序）；因結果尚未公佈，next_events 絕對不可標示 bullish/bearish/利好/利空，一律用 dir=\"watch\" 說明雙向觀察重點。\n\n"
        + json.dumps(prompt_ctx, ensure_ascii=False)
    )

    raw_txt = None
    used_provider = ""
    last_routed_model = ""

    def _alarm_handler(_signum: int, _frame: Any) -> None:
        raise TimeoutError("Wall-clock AI timeout exceeded")

    # Helper for OpenAI-compatible Chat Completions with STRICT kernel wall-clock timeout
    # (prevents OpenRouter ': OPENROUTER PROCESSING' keep-alive comments from hanging requests forever!)
    def call_openai_compat(
        endpoint: str,
        bearer: str,
        model_id: str,
        extra_headers: dict[str, str] | None = None,
        use_json_mode: bool = True,
        wall_sec: int = 45,
    ) -> str | None:
        nonlocal last_routed_model
        hdrs = {
            "Authorization": f"Bearer {bearer}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if extra_headers:
            hdrs.update(extra_headers)
        body: dict[str, Any] = {
            "model": model_id,
            "messages": [
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_msg},
            ],
            "temperature": 0.25,
            "max_tokens": 6200,
        }
        if "openrouter.ai" in endpoint and (model_id.endswith(":free") or model_id == "openrouter/free"):
            # Turn off hidden reasoning tokens so Nemotron/Qwen free models respond directly into content
            body["reasoning"] = {"enabled": False}
        if use_json_mode:
            body["response_format"] = {"type": "json_object"}

        t0 = time.monotonic()
        print(f"[INFO] AI calling {model_id} (max {wall_sec}s)...", flush=True)
        old_handler = None
        has_alarm = hasattr(signal, "SIGALRM")
        if has_alarm:
            old_handler = signal.signal(signal.SIGALRM, _alarm_handler)
            signal.alarm(wall_sec)
        try:
            r = requests.post(endpoint, headers=hdrs, json=body, timeout=(8, wall_sec))
            elapsed = round(time.monotonic() - t0, 1)
            if r.status_code == 200:
                rj = r.json()
                last_routed_model = str(rj.get("model") or model_id)
                msg_obj = rj["choices"][0]["message"]
                content = msg_obj.get("content") or ""
                usage = rj.get("usage") or {}
                if "api.deepseek.com" in endpoint and usage:
                    _record_deepseek_usage(data, "daily_synthesis", last_routed_model, usage)
                u_str = f", tok={usage.get('prompt_tokens', 0)}in/{usage.get('completion_tokens', 0)}out" if usage else ""
                print(f"[INFO] AI {model_id} -> {last_routed_model} succeeded in {elapsed}s (len={len(content)}{u_str})", flush=True)
                return content
            print(f"[WARN] {endpoint} ({model_id}) HTTP {r.status_code} ({elapsed}s): {r.text[:180]}", flush=True)
            return None
        finally:
            if has_alarm:
                signal.alarm(0)
                if old_handler is not None:
                    signal.signal(signal.SIGALRM, old_handler)

    def parse_ai_json(text: str | None) -> dict[str, Any] | None:
        if not text or not isinstance(text, str):
            return None
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        # Strip <think>...</think> blocks if a model emits reasoning tags
        cleaned = re.sub(r"<think>[\s\S]*?</think>", "", cleaned).strip()
        j_start = cleaned.find("{")
        j_end = cleaned.rfind("}")
        if j_start == -1:
            return None
        snippet = cleaned[j_start:j_end + 1] if j_end > j_start else cleaned[j_start:]
        try:
            obj = json.loads(snippet)
            if isinstance(obj, dict) and (obj.get("headline") or obj.get("past_events")):
                return obj
        except Exception as exc:
            print(f"[WARN] Strict JSON parse err ({exc}); attempting json_repair...", flush=True)
            try:
                from json_repair import repair_json  # type: ignore
                repaired = repair_json(snippet, return_objects=True)
                if isinstance(repaired, dict) and (repaired.get("headline") or repaired.get("past_events")):
                    print("[INFO] json_repair recovered valid AI JSON!", flush=True)
                    return repaired
            except Exception as exc2:
                print(f"[WARN] json_repair failed: {exc2}", flush=True)
        return None

    parsed: dict[str, Any] | None = None

    # 1. DeepSeek (Primary autonomous AI engine via DEEPSEEK_API_KEY, 1 automatic retry on transient timeout)
    if ds_key and not parsed:
        for attempt in range(2):
            try:
                cand_txt = call_openai_compat(
                    "https://api.deepseek.com/chat/completions",
                    ds_key,
                    "deepseek-chat",
                    use_json_mode=True,
                    wall_sec=75,
                )
                cand_obj = parse_ai_json(cand_txt)
                if cand_obj:
                    parsed = cand_obj
                    used_provider = "DeepSeek (deepseek-chat)"
                    break
            except Exception as exc:
                print(f"[WARN] DeepSeek attempt {attempt + 1}: {exc}", flush=True)
            if attempt == 0 and not parsed:
                time.sleep(3)

    # 2. Groq (HK-direct, $0 free tier, 1,000 req/day, 300+ tok/s -> finishes in ~3s!)
    if groq_key and not parsed:
        for m_id in ("llama-3.3-70b-versatile", "llama-3.1-8b-instant"):
            try:
                cand_txt = call_openai_compat(
                    "https://api.groq.com/openai/v1/chat/completions",
                    groq_key,
                    m_id,
                    use_json_mode=True,
                    wall_sec=22,
                )
                cand_obj = parse_ai_json(cand_txt)
                if cand_obj:
                    parsed = cand_obj
                    used_provider = f"Groq ({m_id})"
                    break
            except Exception as exc:
                print(f"[WARN] Groq {m_id}: {exc}", flush=True)

    # 3. OpenRouter (HK-direct): detect key tier in 0.2s via /api/v1/key so we never waste time on wrong tier!
    if or_key and not parsed:
        or_is_free_tier = True
        try:
            kr = requests.get(
                "https://openrouter.ai/api/v1/key",
                headers={"Authorization": f"Bearer {or_key}"},
                timeout=6,
            )
            if kr.status_code == 200:
                kd = kr.json().get("data") or {}
                or_is_free_tier = bool(kd.get("is_free_tier", True))
                print(f"[INFO] OpenRouter key tier: is_free_tier={or_is_free_tier}", flush=True)
            else:
                print(f"[WARN] OpenRouter /api/v1/key HTTP {kr.status_code}", flush=True)
        except Exception as exc:
            print(f"[WARN] OpenRouter key check: {exc}", flush=True)

        or_candidates: list[str] = []
        if not or_is_free_tier:
            # Paid balance detected: use ultra-fast flagship low-cost models first (~6-15s)
            or_candidates.extend(["google/gemini-2.5-flash", "openai/gpt-4o-mini", "deepseek/deepseek-chat"])
        or_candidates.append("openrouter/free")

        slow_keywords = ("r1", "thinking", "reasoner", "qwq", "o1", "o3", "deep-research", "toolcall", "1.7b", "muse-ember", "ultra-550b", "flint-v1.1")
        m_resp = safe_get("https://openrouter.ai/api/v1/models", timeout=8)
        if m_resp:
            try:
                all_m = m_resp.json().get("data", [])
                free_ids = [
                    m["id"] for m in all_m
                    if str(m.get("id", "")).endswith(":free")
                    and not any(sk in str(m.get("id", "")).lower() for sk in slow_keywords)
                ]
                for pref in ("qwen", "llama", "mistral", "gemma", "nemotron-3.5-super"):
                    for fid in free_ids:
                        if pref in fid.lower() and fid not in or_candidates:
                            or_candidates.append(fid)
                            if len(or_candidates) >= 5:
                                break
                    if len(or_candidates) >= 5:
                        break
            except Exception as exc:
                print(f"[WARN] OpenRouter model list: {exc}", flush=True)

        t_budget = time.monotonic()
        budget_limit = 50 if not or_is_free_tier else 42
        for m_id in list(dict.fromkeys(or_candidates))[:5]:
            if time.monotonic() - t_budget > budget_limit:
                print(f"[WARN] OpenRouter AI budget ({budget_limit}s) reached", flush=True)
                break
            is_free = m_id.endswith(":free") or m_id == "openrouter/free"
            try:
                cand_txt = call_openai_compat(
                    "https://openrouter.ai/api/v1/chat/completions",
                    or_key,
                    m_id,
                    {"HTTP-Referer": "https://laowingkin.github.io/market-ai-dashboard/", "X-Title": "Market AI Dashboard"},
                    use_json_mode=not is_free,
                    wall_sec=32 if (not is_free or m_id == "openrouter/free") else 18,
                )
                cand_obj = parse_ai_json(cand_txt)
                if cand_obj:
                    parsed = cand_obj
                    used_provider = f"OpenRouter ({last_routed_model or m_id})"
                    break
            except Exception as exc:
                print(f"[WARN] OpenRouter {m_id}: {exc}", flush=True)

    # 4. Optional Gemini API fallback
    if gem_key and not parsed:
        try:
            g_url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gem_key}"
            r = requests.post(
                g_url,
                json={
                    "contents": [{"parts": [{"text": system_msg + "\n" + user_msg}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": 0.3},
                },
                timeout=(8, 25),
            )
            if r.status_code == 200:
                cand_obj = parse_ai_json(r.json()["candidates"][0]["content"]["parts"][0]["text"])
                if cand_obj:
                    parsed = cand_obj
                    used_provider = "Gemini 2.5 Flash"
        except Exception as exc:
            print(f"[WARN] Gemini fallback: {exc}", flush=True)

    if not parsed:
        return f"fallback ({today_str})"

    try:

        ex = data["executive_summary"]
        if parsed.get("regime_badge"):
            ex["regime_badge"] = parsed["regime_badge"]
        if parsed.get("headline"):
            ex["headline"] = parsed["headline"]
        if parsed.get("bullet_beta"):
            ex["beta_summary"] = parsed["bullet_beta"]
        if parsed.get("beta_tone") in ("good", "bad", "mixed"):
            ex["beta_tone"] = parsed["beta_tone"]
        tone_keys = ("etf_tone", "factset_tone", "ai_tone", "news_tone", "sentiment_tone")
        for i, k in enumerate(("bullet_etf", "bullet_factset", "bullet_ai", "bullet_news", "bullet_sentiment")):
            if i < len(ex["bullets"]):
                if parsed.get(k):
                    ex["bullets"][i]["text"] = parsed[k]
                tk = parsed.get(tone_keys[i])
                if tk in ("good", "bad", "mixed"):
                    ex["bullets"][i]["tone"] = tk

        if parsed.get("etf_commentary_100"):
            c100 = parsed["etf_commentary_100"].strip()
            if len(c100) <= 105:
                data["etf_commentary_100"] = c100

        if parsed.get("factset_ai_summary"):
            data.setdefault("factset", {})["ai_weekly_summary"] = parsed["factset_ai_summary"]

        if parsed.get("openrouter_ai_insight"):
            data.setdefault("ai_compute", {})["openrouter_ai_insight"] = parsed["openrouter_ai_insight"]

        # Autonomous daily chart catalyst capture (persisted permanently in encrypted data)
        ce = parsed.get("chart_event")
        if isinstance(ce, dict):
            worthy = ce.get("worthy") is True or str(ce.get("worthy", "")).lower() == "true"
            ev_dir = str(ce.get("dir", "")).lower()
            ev_title = str(ce.get("title") or "").strip()
            ev_detail = str(ce.get("detail") or "").strip()
            ev_etfs = [str(x).upper().strip() for x in (ce.get("etfs") or []) if str(x).upper().strip() in active_etfs]
            if worthy and ev_dir in ("up", "down") and ev_title:
                ai_evs = data.setdefault("ai_chart_events", {})
                ai_evs[today_str] = {
                    "dir": ev_dir,
                    "etfs": ev_etfs or list(active_etfs),
                    "title": ev_title[:36],
                    "detail": ev_detail[:110],
                    "source": "DeepSeek AI",
                }
                # Trim to most recent 60 AI-captured events
                if len(ai_evs) > 60:
                    for old_k in sorted(ai_evs.keys())[:-60]:
                        ai_evs.pop(old_k, None)

        # Build live URL lookup pool so past_events never lose clickable source links
        url_pool: list[tuple[set[str], str]] = []
        for src_ev in (prompt_ctx.get("rich_news") or []) + (prompt_ctx.get("zh_news") or []):
            if not isinstance(src_ev, dict):
                continue
            u_s = str(src_ev.get("u") or "").strip()
            t_s = str(src_ev.get("t") or "").strip()
            if u_s.startswith("http") and t_s:
                toks = set(re.findall(r"[A-Za-z0-9]{2,}|[\u4e00-\u9fff]{2}", t_s.lower()))
                if toks:
                    url_pool.append((toks, u_s))

        def _sanitize_ai_events(raw_list: Any, is_future: bool) -> list[dict[str, Any]]:
            if not isinstance(raw_list, list):
                return []
            cleaned: list[dict[str, Any]] = []
            for ev in raw_list[:10]:
                if not isinstance(ev, dict):
                    continue
                title_s = str(ev.get("title") or "").strip()
                if len(title_s) < 4 or title_s.lower() in ("undefined", "null", "none", "n/a"):
                    continue
                ev_c = dict(ev)
                ev_c["title"] = title_s
                ev_c["date"] = str(ev_c.get("date") or (today_str[5:].replace("-", "/"))).strip()
                ev_c["tag"] = str(ev_c.get("tag") or ("未來催化" if is_future else "市場焦點")).strip()
                desc_s = str(ev_c.get("desc") or "").strip()
                ev_c["desc"] = "" if desc_s.lower() in ("undefined", "null", "none") else desc_s
                if ev_c.get("cat") not in ("macro", "tech", "earnings"):
                    ev_c["cat"] = "macro"
                if is_future:
                    if ev_c.get("tone") not in ("warning", "primary", "muted"):
                        ev_c["tone"] = "warning" if ev_c.get("tone") == "error" else "primary"
                    if isinstance(ev_c.get("impact"), str):
                        ev_c["impact"] = re.sub(r"利好|利空", "關注", ev_c["impact"])
                    if isinstance(ev_c.get("etf_impacts"), list):
                        ev_c["etf_impacts"] = [
                            {**imp, "dir": "watch"} for imp in ev_c["etf_impacts"] if isinstance(imp, dict)
                        ]
                else:
                    if ev_c.get("tone") not in ("error", "success", "warning", "primary", "muted"):
                        ev_c["tone"] = "warning"
                    u_cur = str(ev_c.get("url") or "").strip()
                    if not u_cur.startswith("http"):
                        # Try matching best source URL from live news pool
                        q_toks = set(re.findall(r"[A-Za-z0-9]{2,}|[\u4e00-\u9fff]{2}", (title_s + " " + ev_c["desc"]).lower()))
                        best_u = ""
                        best_ov = 0
                        for p_toks, p_u in url_pool:
                            ov = len(q_toks & p_toks)
                            if ov > best_ov:
                                best_ov = ov
                                best_u = p_u
                        ev_c["url"] = best_u if best_ov >= 2 else ""
                cleaned.append(ev_c)
            return cleaned

        clean_past = _sanitize_ai_events(parsed.get("past_events"), is_future=False)
        if len(clean_past) >= 3:
            data["events"]["past"] = clean_past

        clean_next = _sanitize_ai_events(parsed.get("next_events"), is_future=True)
        if len(clean_next) >= 3:
            data["events"]["next"] = clean_next

        if isinstance(parsed.get("etf_insights"), list) and parsed["etf_insights"]:
            data.setdefault("sector_research", {})["etf_insights"] = parsed["etf_insights"]

        p_list = data.get("events", {}).get("past") or []
        n_list = data.get("events", {}).get("next") or []
        p_titles = " | ".join(f"{i+1}.{e.get('title','')[:22]}" for i, e in enumerate(p_list[:10]))
        print(f"[INFO] Top 10 past events selected: {p_titles}", flush=True)
        return f"ok ({used_provider}, past={len(p_list)}/next={len(n_list)}, {today_str})"
    except Exception as exc:
        print(f"[WARN] AI JSON parse failed: {exc}")
        return f"fallback ({today_str})"


def encrypt_dashboard_payload(data: dict[str, Any], password: str) -> dict[str, Any]:
    """Encrypt full dashboard JSON with PBKDF2-SHA256 (600k iterations) + AES-256-GCM (Web Crypto compatible)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    iterations = 600_000
    salt = os.urandom(16)
    iv = os.urandom(12)
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    plaintext = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ct = AESGCM(key).encrypt(iv, plaintext, None)
    return {
        "v": 1,
        "alg": "AES-256-GCM",
        "kdf": "PBKDF2-SHA256",
        "iter": iterations,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }


def decrypt_dashboard_payload(envelope: dict[str, Any], password: str) -> dict[str, Any]:
    """Decrypt AES-256-GCM dashboard envelope back into Python dict."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    iterations = int(envelope.get("iter", 600_000))
    salt = base64.b64decode(envelope["salt"])
    iv = base64.b64decode(envelope["iv"])
    ct = base64.b64decode(envelope["ct"])
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    plaintext = AESGCM(key).decrypt(iv, ct, None)
    return json.loads(plaintext.decode("utf-8"))


def load_existing_dashboard_data(dash_pwd: str) -> dict[str, Any]:
    """Load previous dashboard state from encrypted .enc (preferred) or plaintext .json."""
    if ENC_DATA_PATH.exists():
        if not dash_pwd:
            raise RuntimeError("Found encrypted data/dashboard_data.enc but DASHBOARD_PASSWORD secret is missing!")
        env = json.loads(ENC_DATA_PATH.read_text(encoding="utf-8"))
        try:
            data = decrypt_dashboard_payload(env, dash_pwd)
            print("[INFO] Loaded & decrypted previous state from data/dashboard_data.enc", flush=True)
            return data
        except Exception as exc:
            if DATA_PATH.exists():
                print(f"[WARN] Could not decrypt existing .enc ({exc}); falling back to plaintext .json", flush=True)
                return json.loads(DATA_PATH.read_text(encoding="utf-8"))
            raise RuntimeError(
                "Failed to decrypt data/dashboard_data.enc with DASHBOARD_PASSWORD. "
                "If you changed DASHBOARD_PASSWORD, please keep the prior password or restore baseline JSON."
            ) from exc
    return json.loads(DATA_PATH.read_text(encoding="utf-8"))


def _parse_num(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip()
    if not s or s in ("-", "—", "N/A", "#N/A", "#DIV/0!"):
        return None
    cleaned = re.sub(r"[^0-9.\-]", "", s)
    if not cleaned or cleaned in ("-", "."):
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def parse_beta_sheet_rows(rows: list[list[Any]], today_str: str) -> dict[str, Any]:
    """
    Dynamically parse the user's Google Sheet 'Beta' tab:
    - Extracts all NON-ZERO holdings (<= Existing > 0), excluding 0-share rows automatically.
    - Extracts portfolio totals, Current Beta (P3Y/P5Y/P10Y), Target Beta, Beta Ratio, % vs ATH, Win Rate, CAGR.
    - Extracts the dynamic Distribution (P) Beta Curve with +/-5% tolerance range and current marker.
    """
    header_idx = -1
    col_map: dict[str, int] = {}
    for idx, row in enumerate(rows):
        if row and str(row[0]).strip().lower() == "ticker":
            header_idx = idx
            for j, cell in enumerate(row):
                col_map[str(cell).strip().lower()] = j
            break

    if header_idx == -1:
        raise ValueError("Could not locate 'Ticker' header row in Beta sheet")

    def col_val(row: list[Any], *names: str) -> Any:
        for nm in names:
            j = col_map.get(nm.lower())
            if j is not None and j < len(row):
                return row[j]
        return None

    holdings: list[dict[str, Any]] = []
    zero_excluded: list[str] = []
    total_row: list[Any] | None = None

    for row in rows[header_idx + 1:]:
        if not row or not str(row[0]).strip():
            continue
        first = str(row[0]).strip()
        if first.lower() == "total":
            total_row = row
            break
        ticker = re.sub(r"[^A-Z0-9.\-]", "", first.upper())
        if not ticker:
            continue
        existing_sh = _parse_num(col_val(row, "<= existing", "existing", "shares"))
        proposed_sh = _parse_num(col_val(row, "proposed"))
        shares = existing_sh if existing_sh is not None else (proposed_sh or 0.0)
        if shares <= 0:
            zero_excluded.append(ticker)
            continue

        holdings.append({
            "ticker": ticker,
            "sheet_price": _parse_num(col_val(row, "price")),
            "existing_shares": round(shares, 4),
            "proposed_shares": round(proposed_sh, 4) if proposed_sh is not None else round(shares, 4),
            "beta_action": str(col_val(row, "beta action") or "Hold").strip(),
            "beta_adjusted_shares": _parse_num(col_val(row, "beta adjusted")),
            "sheet_value": _parse_num(col_val(row, "proposed value", "value")),
            "weight_pct": _parse_num(col_val(row, "%", "weight")),
            "p3y_beta": _parse_num(col_val(row, "p3y beta")),
            "p5y_beta": _parse_num(col_val(row, "p5y beta")),
            "p10y_beta": _parse_num(col_val(row, "p10y beta")),
            "p3y_sharpe": _parse_num(col_val(row, "p3y sharpe")),
            "p5y_sharpe": _parse_num(col_val(row, "p5y sharpe")),
            "p10y_sharpe": _parse_num(col_val(row, "p10y sharpe")),
            "ath": _parse_num(col_val(row, "all time high", "ath")),
            "pct_vs_ath": _parse_num(col_val(row, "% vs ath")),
            "win_rate_pct": _parse_num(col_val(row, "win rate")),
            "cagr_pct": _parse_num(col_val(row, "cagr")),
        })

    # Sort non-zero holdings by largest weight first for clean presentation
    holdings.sort(key=lambda x: x.get("weight_pct") or 0.0, reverse=True)

    summary: dict[str, Any] = {
        "source": "Google Sheet「Beta」",
        "synced_date": today_str,
        "holdings": holdings,
        "zero_excluded_count": len(zero_excluded),
        "sheet_total_value": _parse_num(col_val(total_row, "proposed value", "value")) if total_row else None,
        "current_beta_p3y": _parse_num(col_val(total_row, "p3y beta")) if total_row else None,
        "current_beta_p5y": _parse_num(col_val(total_row, "p5y beta")) if total_row else None,
        "current_beta_p10y": _parse_num(col_val(total_row, "p10y beta")) if total_row else None,
        "pct_vs_ath": _parse_num(col_val(total_row, "% vs ath")) if total_row else None,
        "win_rate_pct": _parse_num(col_val(total_row, "win rate")) if total_row else None,
        "cagr_pct": _parse_num(col_val(total_row, "cagr")) if total_row else None,
        "target_beta": None,
        "beta_ratio_pct": None,
        "earliest_date": None,
        "years_data": None,
        "beta_range_pct": 5.0,
        "beta_formula": "Beta = 1.3 + 0.2W + 0.5(1-P)^1.5",
        "beta_curve": [],
    }

    # Parse key-value metadata rows & Distribution (P) curve table below Total
    dist_idx = -1
    for idx, row in enumerate(rows):
        if not row:
            continue
        k0 = str(row[0]).strip()
        kl = k0.lower()
        v1 = row[1] if len(row) > 1 else None
        if kl == "% vs ath" and _parse_num(v1) is not None:
            summary["pct_vs_ath"] = _parse_num(v1)
        elif kl == "p3y beta" and _parse_num(v1) is not None:
            summary["current_beta_p3y"] = _parse_num(v1)
        elif kl == "target beta":
            summary["target_beta"] = _parse_num(v1)
        elif kl.startswith("beta ratio"):
            br = _parse_num(v1)
            if br is not None and 0 < br <= 2.5 and "%" not in str(v1):
                br = round(br * 100.0, 2)
            summary["beta_ratio_pct"] = br
        elif kl == "win rate" and _parse_num(v1) is not None:
            summary["win_rate_pct"] = _parse_num(v1)
        elif kl == "earliest date" and v1:
            summary["earliest_date"] = str(v1).strip()
        elif "years w/ data" in kl:
            summary["years_data"] = _parse_num(v1)
        elif kl == "beta range %":
            summary["beta_range_pct"] = _parse_num(v1) or 5.0
        elif kl.startswith("beta ="):
            summary["beta_formula"] = k0
        elif kl.startswith("distribution (p)"):
            dist_idx = idx

    if dist_idx != -1:
        curve = []
        for row in rows[dist_idx + 1:]:
            if not row or not str(row[0]).strip():
                continue
            p_val = _parse_num(row[0])
            b_val = _parse_num(row[3]) if len(row) > 3 else None
            if p_val is None or b_val is None:
                continue
            is_curr = len(row) > 4 and "<==" in str(row[4])
            rng_str = str(row[7]).strip() if len(row) > 7 else ""
            rng_nums = re.findall(r"\d+\.\d+", rng_str)
            r_low = float(rng_nums[0]) if len(rng_nums) >= 1 else round(b_val * 0.95, 2)
            r_high = float(rng_nums[1]) if len(rng_nums) >= 2 else round(b_val * 1.05, 2)
            curve.append({
                "p_pct": round(p_val, 1),
                "freq_pct": _parse_num(row[1]) if len(row) > 1 else 0.0,
                "above_w_pct": _parse_num(row[2]) if len(row) > 2 else 0.0,
                "target_beta": round(b_val, 2),
                "is_current": is_curr,
                "range_low": r_low,
                "range_high": r_high,
            })
        summary["beta_curve"] = curve

    return summary


def fetch_beta_google_sheet(data: dict[str, Any], today_str: str) -> tuple[list[str] | None, str]:
    """Fetch live portfolio holdings & Beta control data from the user's private Google Sheet via GSHEET_SYNC_URL."""
    sync_url = os.environ.get("GSHEET_SYNC_URL", "").strip()
    if not sync_url:
        # Preserve previously encrypted portfolio_sheet if present
        prev = data.get("portfolio_sheet")
        if isinstance(prev, dict) and prev.get("holdings"):
            tickers = [h["ticker"] for h in prev["holdings"] if h.get("existing_shares", 0) > 0]
            return tickers or None, f"carried ({len(tickers)} holdings)"
        return None, "not-configured (需於 GitHub Secrets 加入 GSHEET_SYNC_URL)"

    try:
        r = requests.get(sync_url, headers=HEADERS, timeout=18, allow_redirects=True)
        if r.status_code != 200:
            print(f"[WARN] Google Sheet sync HTTP {r.status_code}", flush=True)
            return None, f"http-{r.status_code}"
        payload = r.json()
        if isinstance(payload, dict) and payload.get("error"):
            print(f"[WARN] Google Sheet sync error: {payload.get('error')}", flush=True)
            return None, f"error ({payload.get('error')})"
        rows = payload.get("rows") if isinstance(payload, dict) else payload
        if not isinstance(rows, list) or len(rows) < 2:
            return None, "invalid-rows"

        parsed = parse_beta_sheet_rows(rows, today_str)
        if not parsed["holdings"]:
            return None, "no-nonzero-holdings"

        data["portfolio_sheet"] = parsed
        tickers = [h["ticker"] for h in parsed["holdings"]]
        cur_b = parsed.get("current_beta_p3y")
        tgt_b = parsed.get("target_beta")
        br_pct = parsed.get("beta_ratio_pct")
        br_str = f" ratio={br_pct}%" if br_pct is not None else ""
        b_info = f"Beta {cur_b:.2f}/{tgt_b:.2f}{br_str}" if (cur_b and tgt_b) else "Beta synced"
        # Privacy: NEVER log dollar amounts or share counts!
        print(f"[INFO] Google Sheet 'Beta' synced: {len(tickers)} non-zero holdings ({b_info})", flush=True)
        return tickers, f"ok ({len(tickers)} holdings, {b_info}, {today_str})"
    except Exception as exc:
        print(f"[WARN] Google Sheet sync failed: {exc}", flush=True)
        prev = data.get("portfolio_sheet")
        if isinstance(prev, dict) and prev.get("holdings"):
            tickers = [h["ticker"] for h in prev["holdings"] if h.get("existing_shares", 0) > 0]
            return tickers or None, f"carried ({len(tickers)} holdings)"
        return None, "error"


def enrich_portfolio_sheet_live(data: dict[str, Any]) -> None:
    """Recalculate live market values, actual weights, daily P&L, and effective leverage using fresh yfinance quotes."""
    ps = data.get("portfolio_sheet")
    if not isinstance(ps, dict) or not ps.get("holdings"):
        return
    quotes = data.get("market_quotes", {})
    catalog = data.get("etf_catalog", {})

    live_total = 0.0
    day_pnl_usd = 0.0
    for h in ps["holdings"]:
        tk = h["ticker"]
        sh = float(h.get("existing_shares") or 0.0)
        q = quotes.get(tk, {})
        px = q.get("price") or h.get("sheet_price")
        chg_pct = q.get("chg_pct")
        if px and sh > 0:
            val = sh * float(px)
            h["live_price"] = round(float(px), 2)
            h["live_value"] = round(val, 2)
            live_total += val
            if isinstance(chg_pct, (int, float)):
                h["chg_pct"] = round(float(chg_pct), 2)
                prev_val = val / (1.0 + float(chg_pct) / 100.0) if (1.0 + float(chg_pct) / 100.0) > 0 else val
                day_pnl_usd += (val - prev_val)
        elif h.get("sheet_value"):
            h["live_value"] = round(float(h["sheet_value"]), 2)
            live_total += h["live_value"]

    if live_total > 0:
        eff_lev = 0.0
        weighted_p3y = 0.0
        weighted_p5y = 0.0
        weighted_p10y = 0.0
        for h in ps["holdings"]:
            w_frac = (h.get("live_value") or 0.0) / live_total
            h["live_weight_pct"] = round(w_frac * 100.0, 1)
            lev_m = _leverage_multiplier(h["ticker"], catalog.get(h["ticker"], {}))
            h["leverage_mult"] = lev_m
            eff_lev += w_frac * lev_m
            if h.get("p3y_beta") is not None:
                weighted_p3y += w_frac * float(h["p3y_beta"])
            if h.get("p5y_beta") is not None:
                weighted_p5y += w_frac * float(h["p5y_beta"])
            if h.get("p10y_beta") is not None:
                weighted_p10y += w_frac * float(h["p10y_beta"])

        ps["live_total_value"] = round(live_total, 2)
        ps["day_pnl_usd"] = round(day_pnl_usd, 2)
        prev_tot = live_total - day_pnl_usd
        ps["day_pnl_pct"] = round((day_pnl_usd / prev_tot) * 100.0, 2) if prev_tot > 0 else 0.0
        ps["effective_leverage"] = round(eff_lev, 2)
        # Keep live-weighted betas updated alongside sheet betas
        if weighted_p3y > 0:
            ps["live_beta_p3y"] = round(weighted_p3y, 2)
        if weighted_p5y > 0:
            ps["live_beta_p5y"] = round(weighted_p5y, 2)
        if weighted_p10y > 0:
            ps["live_beta_p10y"] = round(weighted_p10y, 2)

        # Compute per-holding & portfolio-wide last/upcoming/annual dividends after US withholding tax (30% for HK)
        tot_last_gross = 0.0
        tot_last_net = 0.0
        tot_next_gross = 0.0
        tot_next_net = 0.0
        tot_ann_gross = 0.0
        tot_ann_net = 0.0
        tot_prev_ann_net = 0.0
        w_gross_yield = 0.0
        w_net_yield = 0.0
        div_diag: list[str] = []
        next_upcoming = None
        yr_acc: dict[str, dict[str, Any]] = {}

        for h in ps["holdings"]:
            tk = h["ticker"]
            sh = float(h.get("existing_shares") or 0.0)
            w_frac = (h.get("live_value") or 0.0) / live_total
            d_meta = (catalog.get(tk) or {}).get("dividend")
            if isinstance(d_meta, dict):
                tax_pct = float(d_meta.get("tax_rate_pct") or 30.0)
                keep_mult = 1.0 - (tax_pct / 100.0)
                last_ps = float(d_meta.get("last_div_amt") or 0.0)
                next_ps = float(d_meta.get("next_div_amt") or 0.0)
                ttm_ps = float(d_meta.get("ttm_div") or 0.0)
                prev_ttm_ps = float(d_meta.get("prev_ttm_div") or 0.0)

                last_g = round(sh * last_ps, 2) if sh > 0 else 0.0
                last_t = round(last_g * (tax_pct / 100.0), 2)
                last_n = round(last_g - last_t, 2)
                next_g = round(sh * next_ps, 2) if sh > 0 else 0.0
                next_t = round(next_g * (tax_pct / 100.0), 2)
                next_n = round(next_g - next_t, 2)
                ann_g = round(sh * ttm_ps, 2) if sh > 0 else 0.0
                ann_n = round(ann_g * keep_mult, 2)
                prev_ann_n = round(sh * prev_ttm_ps * keep_mult, 2) if sh > 0 else 0.0

                h["dividend"] = {
                    **d_meta,
                    "last_gross_usd": last_g,
                    "last_tax_usd": last_t,
                    "last_net_usd": last_n,
                    "next_gross_usd": next_g,
                    "next_tax_usd": next_t,
                    "next_net_usd": next_n,
                    "annual_gross_usd": ann_g,
                    "annual_net_usd": ann_n,
                }
                tot_last_gross += last_g
                tot_last_net += last_n
                tot_next_gross += next_g
                tot_next_net += next_n
                tot_ann_gross += ann_g
                tot_ann_net += ann_n
                tot_prev_ann_net += prev_ann_n
                if isinstance(d_meta.get("yield_pct"), (int, float)):
                    w_gross_yield += w_frac * float(d_meta["yield_pct"])
                if isinstance(d_meta.get("net_yield_pct"), (int, float)):
                    w_net_yield += w_frac * float(d_meta["net_yield_pct"])

                # Accumulate 5Y annual after-tax portfolio & per-ETF trend
                for pt in (d_meta.get("annual_trend") or []):
                    yk = str(pt.get("y") or "")
                    if not yk:
                        continue
                    n_amt_ps = float(pt.get("net_amt") if pt.get("net_amt") is not None else float(pt.get("amt") or 0.0) * keep_mult)
                    etf_net_usd = round(sh * n_amt_ps, 2) if sh > 0 else 0.0
                    etf_net_yld = pt.get("net_yield_pct")
                    row_y = yr_acc.setdefault(yk, {"y": yk, "total_net_usd": 0.0, "w_net_yield_num": 0.0, "w_net_yield_den": 0.0, "is_partial": False, "by_etf": {}})
                    row_y["total_net_usd"] = round(row_y["total_net_usd"] + etf_net_usd, 2)
                    if pt.get("is_partial"):
                        row_y["is_partial"] = True
                    if isinstance(etf_net_yld, (int, float)):
                        row_y["w_net_yield_num"] += w_frac * float(etf_net_yld)
                        row_y["w_net_yield_den"] += w_frac
                    row_y["by_etf"][tk] = {
                        "net_usd": etf_net_usd,
                        "net_yield_pct": round(float(etf_net_yld), 2) if isinstance(etf_net_yld, (int, float)) else None,
                    }

                pay_s = d_meta.get("next_pay_date") or d_meta.get("next_ex_date")
                if pay_s:
                    if next_upcoming is None or pay_s < next_upcoming["pay_date"]:
                        next_upcoming = {
                            "ticker": tk,
                            "pay_date": pay_s,
                            "is_estimated": bool(d_meta.get("is_estimated", True)),
                            "net_usd": next_n,
                        }
                div_diag.append(
                    f"{tk}:{d_meta.get('net_yield_pct')}%net/last={d_meta.get('last_pay_date') or '—'}/next={pay_s or '—'}{'(est)' if d_meta.get('is_estimated') else ''}"
                )

        annual_portfolio_trend = []
        for yk in sorted(yr_acc.keys()):
            r = yr_acc[yk]
            tot_yld = round(r["w_net_yield_num"] / r["w_net_yield_den"], 2) if r["w_net_yield_den"] > 0 else None
            annual_portfolio_trend.append({
                "y": yk,
                "total_net_usd": r["total_net_usd"],
                "total_net_yield_pct": tot_yld,
                "is_partial": bool(r.get("is_partial")),
                "by_etf": r["by_etf"],
            })

        port_yoy = round(((tot_ann_net / tot_prev_ann_net) - 1.0) * 100.0, 1) if (tot_ann_net > 0 and tot_prev_ann_net > 0) else None
        ps["dividend_summary"] = {
            "tax_rate_pct": 30,
            "last_total_gross_usd": round(tot_last_gross, 2),
            "last_total_net_usd": round(tot_last_net, 2),
            "next_total_gross_usd": round(tot_next_gross, 2),
            "next_total_net_usd": round(tot_next_net, 2),
            "annual_total_gross_usd": round(tot_ann_gross, 2),
            "annual_total_net_usd": round(tot_ann_net, 2),
            "weighted_gross_yield_pct": round(w_gross_yield, 2),
            "weighted_net_yield_pct": round(w_net_yield, 2),
            "portfolio_yoy_pct": port_yoy,
            "next_upcoming": next_upcoming,
            "annual_portfolio_trend": annual_portfolio_trend,
        }
        if div_diag:
            # Privacy: log yields & dates only, NEVER personal dollar amounts or share counts!
            print(f"[INFO] Portfolio ETF dividends: {' | '.join(div_diag)} | port_yield={w_gross_yield:.2f}% (net {w_net_yield:.2f}%, YoY {port_yoy}%)", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tickers", type=str, default=None, help="Comma-separated ETF tickers")
    args = parser.parse_args()

    now_utc = dt.datetime.now(dt.timezone.utc)
    today_str = now_utc.strftime("%Y-%m-%d")
    dash_pwd = os.environ.get("DASHBOARD_PASSWORD", "").strip()

    data = load_existing_dashboard_data(dash_pwd)
    data["meta"]["_run_ai_acc"] = []
    status = data["meta"].setdefault("feed_status", {})

    # 1. Sync user's private Google Sheet "Beta" first — non-zero holdings become the authoritative ETF list!
    sheet_tickers, gsheet_st = fetch_beta_google_sheet(data, today_str)
    status["google_sheet_beta"] = gsheet_st
    if sheet_tickers:
        active_etfs = sheet_tickers
        benchmark = next((t for t in active_etfs if t in BENCHMARK_SET), "VOO")
    else:
        active_etfs, benchmark = load_active_etfs(args.tickers)

    idx_st, vix_st = update_indices_and_vix(data, today_str)
    q_st, pe_st = update_portfolio(data, active_etfs, benchmark, today_str)
    status["yfinance_prices"] = f"{q_st} | {idx_st}"
    status["historyofmarket_pe"] = pe_st
    status["vix_volatility"] = vix_st
    status["region_exposure"] = update_quarterly_region_exposure(data, active_etfs, today_str)
    status["factset_rss"] = update_factset_live(data, today_str)
    status["openrouter_api"] = update_openrouter_live(data, today_str)
    status["cnn_fear_greed"] = update_cnn_fear_greed(data, today_str)
    status["aaii_sentiment"] = update_aaii(data, today_str)
    status["social_sentiment"] = update_social_sentiment(data, active_etfs, today_str)
    status["silicon_data_gpu"] = update_silicon_data(data, today_str)
    status["tokens_per_day"] = update_tokens_per_day(data, today_str)
    status["live_news_calendar"] = update_news_and_catalysts(data, active_etfs, today_str)

    # Refresh all 4 Executive Summary bullets deterministically, then polish with AI
    refresh_executive_summary_live(data, active_etfs, today_str)
    status["ai_synthesis"] = optional_gemini_daily_synthesis(data, active_etfs, today_str)

    done_utc = dt.datetime.now(dt.timezone.utc)
    run_dur = round(max(1.0, (done_utc - now_utc).total_seconds()), 1)
    run_calls = data["meta"].pop("_run_ai_acc", [])
    if run_calls:
        tot_in = sum(int(c["input_tokens"]) for c in run_calls)
        tot_hit = sum(int(c["cache_hit_tokens"]) for c in run_calls)
        tot_miss = sum(int(c["cache_miss_tokens"]) for c in run_calls)
        tot_out = sum(int(c["output_tokens"]) for c in run_calls)
        tot_cost = round(sum(float(c["cost_usd"]) for c in run_calls), 5)
        models_used = list(dict.fromkeys(str(c["model"]) for c in run_calls if c.get("model")))
        tasks_used = list(dict.fromkeys(str(c["task"]) for c in run_calls if c.get("task")))
        any_peak = any(bool(c.get("is_peak")) for c in run_calls)
        data["meta"]["last_run_ai"] = {
            "provider": "DeepSeek",
            "model": models_used[0] if models_used else "deepseek-flash",
            "calls": len(run_calls),
            "input_tokens": tot_in,
            "cache_hit_tokens": tot_hit,
            "cache_miss_tokens": tot_miss,
            "output_tokens": tot_out,
            "total_tokens": tot_in + tot_out,
            "cost_usd": tot_cost,
            "rate_tier": "peak" if any_peak else "off-peak",
            "tasks": tasks_used,
            "run_at_utc": done_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        print(
            f"[INFO] Last run AI cost: DeepSeek ({models_used[0] if models_used else 'deepseek-flash'}, "
            f"{'peak' if any_peak else 'off-peak'}) | {tot_in:,} in (hit {tot_hit:,}) + {tot_out:,} out = "
            f"{tot_in + tot_out:,} tok | ${tot_cost:.4f} (~HK${tot_cost * float(data['meta'].get('usd_hkd') or 7.78):.2f})",
            flush=True,
        )

    data["meta"]["last_updated_utc"] = done_utc.strftime("%Y-%m-%dT%H:%M:%SZ")
    data["meta"]["last_updated_date"] = today_str
    data["meta"]["run_duration_sec"] = run_dur
    data["meta"]["active_etfs"] = active_etfs
    data["meta"]["encrypted"] = bool(dash_pwd)

    trig_tok = os.environ.get("DASHBOARD_TRIGGER_TOKEN", "").strip()
    if dash_pwd:
        if trig_tok:
            data["_trigger_token"] = trig_tok
        else:
            data.pop("_trigger_token", None)
        envelope = encrypt_dashboard_payload(data, dash_pwd)
        ENC_DATA_PATH.write_text(json.dumps(envelope, separators=(",", ":")) + "\n", encoding="utf-8")
        if DATA_PATH.exists():
            DATA_PATH.unlink()
        print("[INFO] Encrypted dashboard payload (AES-256-GCM / PBKDF2-600k) -> data/dashboard_data.enc (plaintext removed)", flush=True)
    else:
        data.pop("_trigger_token", None)
        DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("[WARN] DASHBOARD_PASSWORD not set; wrote plaintext data/dashboard_data.json", flush=True)

    print("Dashboard v3.3 Beta-Sheet update complete:", json.dumps(status, ensure_ascii=False))


if __name__ == "__main__":
    main()
