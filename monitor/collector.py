#!/usr/bin/env python3
"""Public Yahoo chart endpoint collector. Quotes may be delayed and are not exchange-direct."""
from __future__ import annotations
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "monitor" / "config.json"
OUTPUT = ROOT / "docs" / "data" / "market.json"
BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

def fetch_quote(symbol: str) -> dict:
    url = BASE + urllib.parse.quote(symbol, safe="") + "?range=1d&interval=1m"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 independent-us-market-monitor/0.1"})
    observed_at = utc_now()
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
        result = (payload.get("chart", {}).get("result") or [None])[0]
        if not result:
            raise ValueError(payload.get("chart", {}).get("error") or "empty chart result")
        meta = result.get("meta", {})
        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []
        valid = [(i, value) for i, value in enumerate(closes) if value is not None]
        if not valid:
            raise ValueError("no valid close")
        idx, price = valid[-1]
        timestamps = result.get("timestamp") or []
        provider_ts = timestamps[idx] if idx < len(timestamps) else meta.get("regularMarketTime")
        provider_time = datetime.fromtimestamp(provider_ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if provider_ts else None
        previous = meta.get("chartPreviousClose") or meta.get("previousClose")
        change_pct = ((float(price) / float(previous)) - 1) * 100 if previous else None
        return {
            "symbol": symbol,
            "price": round(float(price), 6),
            "change_pct": round(change_pct, 4) if change_pct is not None else None,
            "volume": volumes[idx] if idx < len(volumes) else None,
            "provider": "Yahoo Finance chart",
            "provider_timestamp": provider_time,
            "observed_at": observed_at,
            "currency": meta.get("currency"),
            "market_state": meta.get("marketState"),
            "status": "OK"
        }
    except Exception as exc:
        return {
            "symbol": symbol, "price": None, "change_pct": None, "volume": None,
            "provider": "Yahoo Finance chart", "provider_timestamp": None,
            "observed_at": observed_at, "status": "ERROR",
            "error": f"{type(exc).__name__}: {str(exc)[:180]}"
        }

def main() -> int:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    symbols = list(dict.fromkeys(str(s).strip().upper() for s in config.get("symbols", []) if str(s).strip()))
    quotes = [fetch_quote(symbol) for symbol in symbols]
    ok = sum(q["status"] == "OK" for q in quotes)
    document = {
        "schema_version": 1,
        "generated_at": utc_now(),
        "source": "Yahoo Finance chart public endpoint",
        "coverage": {"requested": len(symbols), "successful": ok, "failed": len(symbols) - ok},
        "execution_authorized": False,
        "quotes": quotes
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"quotes requested={len(symbols)} successful={ok} failed={len(symbols)-ok}")
    return 0 if symbols and ok else 1

if __name__ == "__main__":
    raise SystemExit(main())
