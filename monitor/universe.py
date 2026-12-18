#!/usr/bin/env python3
"""Build a broad US listed-equity universe from Nasdaq's public screener."""
from __future__ import annotations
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
BASE = "https://api.nasdaq.com/api/screener/stocks"
EXCHANGES = ("nasdaq", "nyse", "amex")
HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/market-activity/stocks/screener",
}
SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-^=]{0,19}$")

def request_page(exchange: str, offset: int, limit: int = 1000) -> dict:
    query = urllib.parse.urlencode({
        "tableonly": "true", "limit": str(limit), "offset": str(offset),
        "exchange": exchange, "download": "true"
    })
    req = urllib.request.Request(BASE + "?" + query, headers=HEADERS)
    last_error = None
    for attempt, delay in enumerate((0, 2, 5), start=1):
        if delay:
            time.sleep(delay)
        try:
            with urllib.request.urlopen(req, timeout=60) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:
            last_error = exc
            if attempt == 3:
                raise
    raise last_error

def extract_rows(payload: dict) -> list[dict]:
    data = payload.get("data") or {}
    rows = data.get("rows")
    if rows is None:
        rows = (data.get("table") or {}).get("rows")
    return rows if isinstance(rows, list) else []

def main() -> int:
    records: dict[str, dict] = {}
    exchange_counts: dict[str, int] = {}
    errors: dict[str, str] = {}
    for exchange in EXCHANGES:
        try:
            payload = request_page(exchange, 0)
            rows = extract_rows(payload)
            total = int((payload.get("data") or {}).get("totalrecords") or len(rows))
            for row in rows:
                symbol = str(row.get("symbol") or "").strip().upper()
                if SYMBOL_RE.fullmatch(symbol):
                    records[symbol] = {
                        "symbol": symbol, "name": row.get("name"),
                        "exchange": exchange.upper(), "source": "Nasdaq public screener"
                    }
            # Defensive pagination if a market ever exceeds one page.
            offset = len(rows)
            while rows and offset < total:
                payload = request_page(exchange, offset)
                rows = extract_rows(payload)
                if not rows:
                    break
                for row in rows:
                    symbol = str(row.get("symbol") or "").strip().upper()
                    if SYMBOL_RE.fullmatch(symbol):
                        records[symbol] = {
                            "symbol": symbol, "name": row.get("name"),
                            "exchange": exchange.upper(), "source": "Nasdaq public screener"
                        }
                offset += len(rows)
            exchange_counts[exchange.upper()] = sum(1 for x in records.values() if x["exchange"] == exchange.upper())
        except Exception as exc:
            errors[exchange.upper()] = f"{type(exc).__name__}: {str(exc)[:160]}"

    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    for symbol in cfg.get("priority_symbols", []):
        symbol = str(symbol).strip().upper()
        if SYMBOL_RE.fullmatch(symbol) and symbol not in records:
            records[symbol] = {"symbol": symbol, "name": None, "exchange": "PRIORITY", "source": "Curated priority list"}

    document = {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "source": "Nasdaq public stock screener (NASDAQ/NYSE/NYSE American) plus curated priority list",
        "count": len(records), "exchange_counts": exchange_counts, "errors": errors,
        "complete": not errors and len(exchange_counts) == len(EXCHANGES),
        "symbols": sorted(records.values(), key=lambda x: x["symbol"])
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"universe symbols={len(records)} exchanges={exchange_counts} errors={errors}")
    # A partial source outage must not destroy the previous published universe.
    return 0 if records else 1

if __name__ == "__main__":
    raise SystemExit(main())
