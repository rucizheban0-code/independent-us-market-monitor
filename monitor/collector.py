#!/usr/bin/env python3
"""Concurrent public Yahoo chart collector; quotes may be delayed and are not exchange-direct."""
from __future__ import annotations
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "monitor" / "config.json"
UNIVERSE = ROOT / "docs" / "data" / "universe.json"
OUTPUT = ROOT / "docs" / "data" / "market.json"
BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
MAX_WORKERS = max(1, min(40, int(os.environ.get("QUOTE_WORKERS", "24"))))

def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

def load_symbols() -> tuple[list[str], dict[str, dict]]:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    metadata: dict[str, dict] = {}
    symbols: list[str] = []
    if UNIVERSE.exists():
        try:
            universe = json.loads(UNIVERSE.read_text(encoding="utf-8"))
            for item in universe.get("symbols", []):
                symbol = str(item.get("symbol") or "").strip().upper()
                if symbol:
                    metadata[symbol] = item
                    symbols.append(symbol)
        except (OSError, ValueError, TypeError):
            pass
    for raw in config.get("priority_symbols", config.get("symbols", [])):
        symbol = str(raw).strip().upper()
        if symbol and symbol not in metadata:
            metadata[symbol] = {"symbol": symbol, "exchange": "PRIORITY"}
            symbols.append(symbol)
    return list(dict.fromkeys(symbols)), metadata

def fetch_quote(symbol: str, meta: dict | None = None) -> dict:
    url = BASE + urllib.parse.quote(symbol, safe="") + "?range=1d&interval=1m"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 independent-us-market-monitor/0.2"})
    observed_at = utc_now()
    try:
        with urllib.request.urlopen(req, timeout=12) as response:
            payload = json.loads(response.read().decode("utf-8"))
        result = (payload.get("chart", {}).get("result") or [None])[0]
        if not result:
            raise ValueError(payload.get("chart", {}).get("error") or "empty chart result")
        meta_data = result.get("meta", {})
        quote = (result.get("indicators", {}).get("quote") or [{}])[0]
        closes = quote.get("close") or []
        volumes = quote.get("volume") or []
        valid = [(i, value) for i, value in enumerate(closes) if value is not None]
        if not valid:
            raise ValueError("no valid close")
        idx, price = valid[-1]
        timestamps = result.get("timestamp") or []
        provider_ts = timestamps[idx] if idx < len(timestamps) else meta_data.get("regularMarketTime")
        provider_time = datetime.fromtimestamp(provider_ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if provider_ts else None
        previous = meta_data.get("chartPreviousClose") or meta_data.get("previousClose")
        change_pct = ((float(price) / float(previous)) - 1) * 100 if previous else None
        def at(key):
            values = quote.get(key) or []
            return values[idx] if idx < len(values) else None
        return {
            "symbol": symbol, "name": (meta or {}).get("name"),
            "exchange": (meta or {}).get("exchange"),
            "price": round(float(price), 6),
            "change_pct": round(change_pct, 4) if change_pct is not None else None,
            "open": at("open"), "high": at("high"), "low": at("low"),
            "volume": volumes[idx] if idx < len(volumes) else None,
            "provider": "Yahoo Finance chart", "provider_timestamp": provider_time,
            "observed_at": observed_at, "currency": meta_data.get("currency"),
            "market_state": meta_data.get("marketState"), "status": "OK"
        }
    except Exception as exc:
        return {
            "symbol": symbol, "name": (meta or {}).get("name"),
            "exchange": (meta or {}).get("exchange"),
            "price": None, "change_pct": None, "volume": None,
            "provider": "Yahoo Finance chart", "provider_timestamp": None,
            "observed_at": observed_at, "status": "ERROR",
            "error": f"{type(exc).__name__}: {str(exc)[:180]}"
        }

def main() -> int:
    symbols, metadata = load_symbols()
    started = time.monotonic()
    quotes: list[dict] = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        futures = {pool.submit(fetch_quote, symbol, metadata.get(symbol)): symbol for symbol in symbols}
        for future in as_completed(futures):
            symbol = futures[future]
            try:
                quotes.append(future.result())
            except Exception as exc:
                quotes.append({"symbol": symbol, "price": None, "change_pct": None,
                    "volume": None, "status": "ERROR", "provider": "Yahoo Finance chart",
                    "observed_at": utc_now(), "error": f"{type(exc).__name__}: {str(exc)[:180]}"})
    quotes.sort(key=lambda x: x["symbol"])
    ok = sum(q.get("status") == "OK" for q in quotes)
    failed = len(quotes) - ok
    document = {
        "schema_version": 2, "generated_at": utc_now(),
        "source": "Yahoo Finance public chart endpoint (delayed/availability varies)",
        "universe_source": "Nasdaq public screener + curated priority symbols",
        "coverage": {"requested": len(symbols), "successful": ok, "failed": failed,
                     "success_pct": round(ok / len(symbols) * 100, 2) if symbols else 0,
                     "workers": MAX_WORKERS, "elapsed_seconds": round(time.monotonic() - started, 2)},
        "execution_authorized": False, "quotes": quotes
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"quotes requested={len(symbols)} successful={ok} failed={failed} workers={MAX_WORKERS} elapsed={document['coverage']['elapsed_seconds']}s")
    return 0 if symbols and ok else 1

if __name__ == "__main__":
    raise SystemExit(main())
