#!/usr/bin/env python3
"""Build a broad US-listed universe from Nasdaq Trader's public symbol directories.

The directories are flat text files, avoiding the slower paginated Nasdaq screener API.
The screener is retained as a best-effort supplement when reachable.
"""
from __future__ import annotations
import csv
import io
import json
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "monitor" / "config.json"
OUTPUT = ROOT / "docs" / "data" / "universe.json"
NASDAQ_TRADED_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt"
OTHER_LISTED_URL = "https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt"
SCREENER_BASE = "https://api.nasdaq.com/api/screener/stocks"
HEADERS = {"User-Agent": "Mozilla/5.0 independent-us-market-monitor/0.3", "Accept": "text/plain,application/json,*/*"}
SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.^=-]{0,19}$")
EXCHANGE_NAMES = {"Q": "NASDAQ", "G": "NASDAQ GLOBAL", "S": "NASDAQ CAPITAL", "N": "NYSE", "A": "NYSE AMERICAN", "P": "NYSE ARCA", "Z": "CBOE BZX", "V": "IEX"}

def fetch_text(url: str, timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.read().decode("utf-8-sig", errors="replace")

def _rows(text: str):
    lines = [line for line in text.splitlines() if line and not line.startswith("File Creation Time")]
    return csv.DictReader(lines, delimiter="|")

def parse_nasdaq_traded(text: str) -> list[dict]:
    out = []
    for row in _rows(text):
        symbol = (row.get("Symbol") or "").strip().upper()
        if not SYMBOL_RE.fullmatch(symbol) or row.get("Test Issue", "N").strip().upper() == "Y":
            continue
        if row.get("Nasdaq Traded", "Y").strip().upper() != "Y":
            continue
        exchange = (row.get("Listing Exchange") or row.get("Market Category") or "Q").strip().upper()
        out.append({"symbol": symbol, "name": (row.get("Security Name") or "").strip(),
                    "exchange": EXCHANGE_NAMES.get(exchange, exchange), "source": "Nasdaq Trader symbol directory",
                    "etf": (row.get("ETF") or "N").strip().upper() == "Y"})
    return out

def parse_other_listed(text: str) -> list[dict]:
    out = []
    for row in _rows(text):
        symbol = (row.get("CQS Symbol") or row.get("ACT Symbol") or "").strip().upper()
        if not SYMBOL_RE.fullmatch(symbol) or row.get("Test Issue", "N").strip().upper() == "Y":
            continue
        exchange = (row.get("Exchange") or "").strip().upper()
        if exchange not in {"N", "A", "P", "Z", "V"}:
            continue
        out.append({"symbol": symbol, "name": (row.get("Security Name") or "").strip(),
                    "exchange": EXCHANGE_NAMES.get(exchange, exchange), "source": "Nasdaq Trader other-listed directory",
                    "etf": (row.get("ETF") or "N").strip().upper() == "Y"})
    return out

def fetch_screener_supplement() -> list[dict]:
    records = []
    for exchange in ("nasdaq", "nyse", "amex"):
        query = urllib.parse.urlencode({"tableonly":"true","limit":"500","offset":"0","exchange":exchange,"download":"true"})
        req = urllib.request.Request(SCREENER_BASE + "?" + query, headers={
            **HEADERS, "Origin":"https://www.nasdaq.com",
            "Referer":"https://www.nasdaq.com/market-activity/stocks/screener"})
        try:
            with urllib.request.urlopen(req, timeout=12) as response:
                payload = json.loads(response.read().decode("utf-8"))
            data = payload.get("data") or {}
            rows = data.get("rows") or (data.get("table") or {}).get("rows") or []
            for row in rows:
                symbol = str(row.get("symbol") or "").strip().upper()
                if SYMBOL_RE.fullmatch(symbol):
                    records.append({"symbol":symbol,"name":row.get("name"),"exchange":exchange.upper(),
                                    "source":"Nasdaq public screener","etf":None})
        except Exception:
            continue
    return records

def main() -> int:
    records: dict[str, dict] = {}
    errors: dict[str, str] = {}
    source_counts = {}
    for label, url, parser in (
        ("nasdaq_traded", NASDAQ_TRADED_URL, parse_nasdaq_traded),
        ("other_listed", OTHER_LISTED_URL, parse_other_listed),
    ):
        try:
            parsed = parser(fetch_text(url))
            for item in parsed:
                records[item["symbol"]] = item
            source_counts[label] = len(parsed)
        except Exception as exc:
            errors[label] = f"{type(exc).__name__}: {str(exc)[:160]}"

    # Best-effort enrichment only; the directory files above are the primary universe.
    supplement = fetch_screener_supplement()
    for item in supplement:
        records.setdefault(item["symbol"], item)
    source_counts["nasdaq_screener_supplement"] = len(supplement)

    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    for raw in cfg.get("priority_symbols", []):
        symbol = str(raw).strip().upper()
        if SYMBOL_RE.fullmatch(symbol) and symbol not in records:
            records[symbol] = {"symbol":symbol,"name":None,"exchange":"PRIORITY",
                               "source":"Curated priority list","etf":None}

    exchange_counts = {}
    for item in records.values():
        exchange_counts[item["exchange"]] = exchange_counts.get(item["exchange"], 0) + 1
    primary_ok = "nasdaq_traded" in source_counts and "other_listed" in source_counts
    document = {
        "schema_version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z"),
        "source": "Nasdaq Trader symbol directories + optional Nasdaq screener supplement + priority list",
        "count": len(records), "exchange_counts": exchange_counts, "source_counts": source_counts,
        "errors": errors, "complete": primary_ok,
        "symbols": sorted(records.values(), key=lambda x:x["symbol"])
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"universe symbols={len(records)} exchanges={exchange_counts} sources={source_counts} errors={errors} complete={primary_ok}")
    return 0 if len(records) >= len(cfg.get("priority_symbols", [])) else 1

if __name__ == "__main__":
    raise SystemExit(main())
