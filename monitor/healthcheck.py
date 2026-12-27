#!/usr/bin/env python3
"""Independent read-only health audit for the published market dashboard.

This audit never edits production data or places orders. It validates the public
deployment and reports hard failures separately from freshness warnings.
"""
from __future__ import annotations
import json
import sys
import urllib.request
from datetime import datetime, timezone
from urllib.error import URLError

BASE = "https://rucizheban0-code.github.io/independent-us-market-monitor/data/"
REQUIRED_FILES = ("market.json", "analysis.json")
OPTIONAL_FILES = ("universe.json", "history_analysis.json", "events.json")

def fetch_json(name: str):
    request = urllib.request.Request(BASE + name, headers={"User-Agent": "market-monitor-health-audit/1.0", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(request, timeout=25) as response:
        if response.status != 200:
            raise RuntimeError(f"{name}: HTTP {response.status}")
        return json.loads(response.read().decode("utf-8"))

def parse_time(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None

def main():
    errors, warnings = [], []
    docs = {}
    for name in REQUIRED_FILES:
        try:
            docs[name] = fetch_json(name)
            print(f"PASS deployed {name}: JSON parsed")
        except Exception as exc:
            errors.append(f"{name}: fetch/parse failed: {exc}")
    # These datasets are generated on the six-hour maintenance cadence.
    # Their absence between maintenance deployments is not a live-pipeline failure.
    for name in OPTIONAL_FILES:
        try:
            docs[name] = fetch_json(name)
            print(f"PASS optional deployed {name}: JSON parsed")
        except Exception as exc:
            warnings.append(f"optional {name} not currently published: {exc}")

    market = docs.get("market.json")
    analysis = docs.get("analysis.json")
    universe = docs.get("universe.json")
    if isinstance(market, dict):
        coverage = market.get("coverage") or {}
        alpaca_status = coverage.get("alpaca_status")
        if alpaca_status:
            print(f"INFO Alpaca status={alpaca_status} feed={coverage.get('alpaca_feed')} batches={coverage.get('alpaca_batches_success')}/{coverage.get('alpaca_batches_requested')} snapshots={coverage.get('alpaca_snapshots_received')}")
            if alpaca_status in {"ERROR", "PARTIAL", "DISABLED_MISSING_CREDENTIALS"}:
                warnings.append(f"Alpaca market-data source status is {alpaca_status}")
        quotes = market.get("quotes")
        if not isinstance(quotes, list) or not quotes:
            errors.append("market.json: quotes missing or empty")
        else:
            symbols = [str(q.get("symbol") or "").upper() for q in quotes if isinstance(q, dict)]
            if len(symbols) != len(quotes):
                errors.append("market.json: malformed quote row")
            if len(set(symbols)) != len(symbols):
                errors.append("market.json: duplicate symbols")
            bad = [q for q in quotes if not isinstance(q, dict) or
                   (q.get("status") == "OK" and (not isinstance(q.get("price"), (int, float)) or q.get("price", 0) <= 0))]
            if bad:
                errors.append(f"market.json: {len(bad)} invalid successful quote rows")
            print(f"INFO market quotes={len(quotes)} unique_symbols={len(set(symbols))}")
        generated = parse_time(market.get("generated_at"))
        if generated is None:
            errors.append("market.json: generated_at missing/invalid")
        else:
            age = (datetime.now(timezone.utc) - generated).total_seconds()
            print(f"INFO market snapshot age_seconds={int(age)}")
            if age < -60:
                errors.append("market.json: generated_at is in the future")
            elif age > 7200:
                warnings.append(f"market snapshot is {int(age/60)} minutes old (may be outside market hours)")
    if isinstance(universe, dict):
        rows = universe.get("symbols")
        if not isinstance(rows, list) or not rows:
            errors.append("universe.json: symbols missing or empty")
        else:
            syms = [str(x.get("symbol") or "").upper() for x in rows if isinstance(x, dict)]
            if len(syms) != len(rows) or len(set(syms)) != len(syms):
                errors.append("universe.json: malformed or duplicate symbols")
            print(f"INFO universe symbols={len(rows)}")
    events = docs.get("events.json")
    if isinstance(events, dict):
        coverage = events.get("coverage") or {}
        requested = coverage.get("requested_symbols", 0)
        successful = coverage.get("successful_symbols", 0)
        failed = coverage.get("failed_symbols", 0)
        macro_count = len(events.get("macro_headlines") or [])
        print(f"INFO events requested={requested} successful={successful} failed={failed} macro_headlines={macro_count}")
        if requested and not successful:
            warnings.append("news event feed has zero successful symbol lookups")
        if failed:
            warnings.append(f"news event feed has {failed} failed symbol lookups")
        if requested and not macro_count:
            warnings.append("news event feed has no macro headlines")
        if events.get("errors"):
            warnings.append("news event feed reports source errors")

    if isinstance(analysis, dict):
        quality = analysis.get("quality")
        if not isinstance(quality, dict):
            errors.append("analysis.json: quality block missing")
        else:
            print("INFO analysis quality=" + json.dumps(quality, ensure_ascii=False, separators=(",", ":"))[:1200])
            if quality.get("gate") == "FAIL":
                errors.append("analysis.json: quality gate FAIL")
            elif quality.get("gate") == "NO_FRESH_QUOTES":
                warnings.append("no quote is fresh within five minutes; live breadth is intentionally withheld")
            elif quality.get("gate") != "PASS":
                warnings.append(f"analysis quality gate is {quality.get('gate')}; rankings/probabilities must remain withheld")
    for item in warnings:
        print("WARNING " + item)
    for item in errors:
        print("FAIL " + item)
    print(f"HEALTH_RESULT errors={len(errors)} warnings={len(warnings)}")
    return 1 if errors else 0

if __name__ == "__main__":
    sys.exit(main())
