#!/usr/bin/env python3
"""Sina batch-first US quotes with Yahoo chart fallback.

Sina's legacy public endpoint is best-effort and not an SLA-backed feed. Each
record carries its actual provider and provider timestamp; Yahoo is used only
for symbols not returned by Sina.
"""
from __future__ import annotations
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "monitor" / "config.json"
UNIVERSE = ROOT / "docs" / "data" / "universe.json"
OUTPUT = ROOT / "docs" / "data" / "market.json"
YAHOO_BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
SINA_BASE = "https://hq.sinajs.cn/list="
MAX_WORKERS = max(1, min(8, int(os.environ.get("QUOTE_WORKERS", "4"))))
SINA_BATCH_SIZE = 300
SINA_SYMBOL_RE = re.compile(r"^[A-Z][A-Z0-9]{0,7}$")
SPECIAL_SECURITY_RE = re.compile(r"\b(warrant|warrants|unit|units|right|rights|preferred|preference|pfd|depositary shares?|non-cumulative|fixed[- ]to[- ]floating|debenture|debentures|subordinated|notes due|capital obligation notes|income capital obligation|trust preference|trust preferred)\b", re.I)

def classify_instrument(name: str | None, etf: bool | None = None) -> str:
    if etf is True:
        return "ETF"
    text = name or ""
    if re.search(r"\b(warrant|warrants)\b", text, re.I):
        return "WARRANT"
    if re.search(r"\b(unit|units)\b", text, re.I):
        return "UNIT"
    if re.search(r"\b(right|rights)\b", text, re.I):
        return "RIGHT"
    if re.search(r"\b(preferred|preference|pfd|depositary shares?|depository shares?|dep shs|dep shares|non-cumulative|fixed[- ]to[- ]floating|prd ser|trust\s+(?:i|ii|iii|iv|v|vi|vii|viii)|\d+(?:\.\d+)?%\s+series\s+[A-Z]\b)\b", text, re.I):
        return "PREFERRED"
    if re.search(r"\b(debenture|debentures|subordinated|notes due|capital obligation notes|income capital obligation|trust preference|trust preferred)\b", text, re.I):
        return "DEBT"
    return "EQUITY" if text else "UNKNOWN"

def instrument_fields(meta: dict, name: str | None = None) -> dict:
    resolved_name = name or meta.get("name")
    kind = classify_instrument(resolved_name, meta.get("etf"))
    return {"instrument_type": kind, "quote_eligible": kind in {"EQUITY", "ETF"}, "etf": meta.get("etf")}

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
    priority = []
    for raw in config.get("priority_symbols", config.get("symbols", [])):
        symbol = str(raw).strip().upper()
        if not symbol:
            continue
        if symbol not in metadata:
            metadata[symbol] = {"symbol": symbol, "exchange": "PRIORITY"}
        priority.append(symbol)
    # Always fetch curated index/mega-cap/leveraged symbols before the long tail.
    ordered = list(dict.fromkeys(priority + symbols))
    return ordered, metadata

def _num(value):
    try:
        value = str(value).strip().replace(",", "")
        if not value or value in {"--", "-", "N/A"}:
            return None
        result = float(value)
        return result if result == result and abs(result) != float("inf") else None
    except (TypeError, ValueError):
        return None

def _sina_timestamp(value):
    try:
        dt = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")
        return dt.replace(tzinfo=ZoneInfo("Asia/Shanghai")).astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    except Exception:
        return None

def is_us_extended_session(now: datetime | None = None) -> bool:
    """Return whether a Nasdaq 23/5 trading session is active (Eastern Time).

    Nasdaq's Global Trading Session runs 21:00–04:00 ET Sunday night through
    Friday morning, alongside the existing 04:00–20:00 ET weekday sessions.
    The daily 20:00–21:00 ET maintenance pause is excluded.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    local = now.astimezone(ZoneInfo("America/New_York"))
    weekday, hour = local.weekday(), local.hour
    daytime_session = weekday < 5 and 4 <= hour < 20
    overnight_session = (weekday < 5 and 0 <= hour < 4) or ((weekday == 6 or weekday < 4) and hour >= 21)
    return daytime_session or overnight_session


def select_stale_sample(symbols: list[str], now: datetime | None = None, limit: int = 60) -> list[str]:
    """Rotate a small stale-Sina sample every half hour; avoid unbounded Yahoo requests."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(ZoneInfo("America/New_York"))
    if local.minute not in range(0, 5) and local.minute not in range(30, 35):
        return []
    if not symbols:
        return []
    bucket = int(now.timestamp() // 1800)
    ordered = sorted(set(symbols))
    start = (bucket * limit) % len(ordered)
    return [ordered[(start + i) % len(ordered)] for i in range(min(limit, len(ordered)))]


def _timestamp_epoch(value: str | None):
    """Parse provider event time; never substitute local fetch time for market time."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return None
        return dt.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def select_freshest_quote(candidates: list[dict], now_epoch: float | None = None) -> dict | None:
    """Select the newest valid provider event timestamp, checked against system UTC."""
    now_epoch = now_epoch if now_epoch is not None else datetime.now(timezone.utc).timestamp()
    valid = []
    audit = []
    for item in candidates:
        if not item or item.get("status") != "OK" or not isinstance(item.get("price"), (int, float)) or item["price"] <= 0:
            continue
        epoch = _timestamp_epoch(item.get("provider_timestamp"))
        if epoch is None or epoch > now_epoch + 30:
            audit.append({"provider": item.get("provider"), "provider_timestamp": item.get("provider_timestamp"),
                          "eligible": False, "reason": "missing_or_future_timestamp"})
            continue
        age = max(0, round(now_epoch - epoch))
        audit.append({"provider": item.get("provider"), "provider_timestamp": item.get("provider_timestamp"),
                      "age_seconds": age, "eligible": True})
        valid.append((epoch, item, age))
    if not valid:
        # Do not silently promote a timestamp-less response as the newest quote.
        return None
    _, selected, age = max(valid, key=lambda row: row[0])
    result = dict(selected)
    result["freshness_seconds"] = age
    result["freshness_status"] = "FRESH" if age <= 120 else ("AGING" if age <= 900 else "STALE")
    result["source_candidates"] = audit
    result["selection_rule"] = "newest_valid_provider_timestamp_vs_system_utc"
    return result


def parse_sina_response(text: str, symbols: list[str], metadata: dict[str, dict] | None = None) -> dict[str, dict]:
    """Parse hq_str_gb_SYMBOL assignments; return only validated positive prices."""
    metadata = metadata or {}
    wanted = {s.lower(): s for s in symbols}
    parsed: dict[str, dict] = {}
    pattern = re.compile(r'var\s+hq_str_gb_([A-Za-z0-9]+)\s*=\s*"([^"]*)"')
    for match in pattern.finditer(text):
        key, raw = match.group(1).lower(), match.group(2)
        symbol = wanted.get(key)
        if not symbol:
            continue
        fields = raw.split(",")
        if len(fields) < 11:
            continue
        price = _num(fields[1])
        if price is None or price <= 0:
            continue
        meta = metadata.get(symbol, {})
        parsed[symbol] = {
            "symbol": symbol, "name": meta.get("name") or fields[0],
            "exchange": meta.get("exchange"), **instrument_fields(meta, meta.get("name") or fields[0]), "price": price,
            "change_pct": _num(fields[2]), "provider_timestamp": _sina_timestamp(fields[3]),
            "sina_update_time_beijing": fields[3],
            "extended_session_time_et": fields[24] if len(fields) > 24 else None,
            "regular_session_time_et": fields[25] if len(fields) > 25 else None,
            "open": _num(fields[5]), "high": _num(fields[6]), "low": _num(fields[7]),
            "volume": _num(fields[10]), "provider": "Sina hq.sinajs.cn",
            "observed_at": utc_now(), "currency": "USD", "market_state": None, "status": "OK"
        }
    return parsed

def fetch_sina_batch(symbols: list[str], metadata: dict[str, dict]) -> tuple[dict[str, dict], str | None]:
    codes = [f"gb_{s.lower()}" for s in symbols]
    url = SINA_BASE + urllib.parse.quote(",".join(codes), safe=",")
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 independent-us-market-monitor/0.3",
        "Referer": "https://finance.sina.com.cn/",
        "Accept": "*/*"
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            raw = response.read()
        text = raw.decode("gbk", errors="replace")
        return parse_sina_response(text, symbols, metadata), None
    except Exception as exc:
        return {}, f"{type(exc).__name__}: {str(exc)[:160]}"

def yahoo_symbol_candidates(symbol: str) -> list[str]:
    """Return provider aliases while preserving the exchange-directory symbol."""
    candidates = [symbol]
    # Yahoo Finance uses hyphens for many US share-class tickers (BRK.B -> BRK-B).
    if "." in symbol:
        alias = symbol.replace(".", "-")
        if alias not in candidates:
            candidates.append(alias)
    return candidates


ALPACA_DATA_BASE = "https://data.alpaca.markets/v2/stocks/snapshots"
ALPACA_BATCH_SIZE = 100

def fetch_alpaca_snapshot_batch(symbols: list[str], metadata: dict[str, dict], api_key: str, api_secret: str, feed: str = "iex") -> tuple[dict[str, dict], str | None]:
    """Fetch a bounded batch of Alpaca stock snapshots; never uses trading endpoints."""
    if not symbols:
        return {}, None
    params = urllib.parse.urlencode({"symbols": ",".join(symbols), "feed": feed})
    req = urllib.request.Request(ALPACA_DATA_BASE + "?" + params, headers={
        "APCA-API-KEY-ID": api_key,
        "APCA-API-SECRET-KEY": api_secret,
        "User-Agent": "independent-us-market-monitor/0.4",
        "Accept": "application/json"
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as response:
            payload = json.loads(response.read().decode("utf-8"))
        # Alpaca's multi-symbol snapshots endpoint returns a symbol-keyed
        # object directly (not always wrapped in a "snapshots" member).
        snapshots = payload.get("snapshots") if isinstance(payload, dict) else None
        if not isinstance(snapshots, dict):
            snapshots = payload if isinstance(payload, dict) else {}
        found = {}
        for symbol, snap in snapshots.items():
            meta = metadata.get(symbol, {})
            trade = snap.get("latestTrade") or {}
            minute = snap.get("minuteBar") or {}
            daily = snap.get("dailyBar") or {}
            previous = snap.get("prevDailyBar") or {}
            price = _num(trade.get("p"))
            stamp = trade.get("t")
            basis = "latest_trade"
            if price is None:
                price = _num(minute.get("c"))
                stamp = minute.get("t")
                basis = "minute_bar"
            if price is None or not stamp:
                continue
            try:
                dt = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    continue
                provider_timestamp = dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            except (TypeError, ValueError):
                continue
            prev_close = _num(previous.get("c"))
            change_pct = ((price / prev_close) - 1) * 100 if prev_close and prev_close > 0 else None
            found[symbol] = {
                "symbol": symbol, "name": meta.get("name"), "exchange": meta.get("exchange"),
                **instrument_fields(meta), "price": price,
                "change_pct": round(change_pct, 4) if change_pct is not None else None,
                "open": _num(daily.get("o")), "high": _num(daily.get("h")),
                "low": _num(daily.get("l")), "volume": _num(daily.get("v")),
                "provider": "Alpaca Market Data (" + feed.upper() + ")",
                "provider_timestamp": provider_timestamp, "quote_basis": basis,
                "observed_at": utc_now(), "currency": "USD", "status": "OK"
            }
        return found, None
    except urllib.error.HTTPError as exc:
        detail = ""
        try: detail = exc.read().decode("utf-8", errors="replace")[:180]
        except Exception: pass
        return {}, f"HTTP {exc.code}: {detail}"
    except Exception as exc:
        return {}, f"{type(exc).__name__}: {str(exc)[:160]}"


def fetch_yahoo_quote(symbol: str, meta: dict | None = None) -> dict:
    observed_at = utc_now()
    last_error = None
    candidates = yahoo_symbol_candidates(symbol)
    try:
        for yahoo_symbol in candidates:
            url = YAHOO_BASE + urllib.parse.quote(yahoo_symbol, safe="") + "?range=1d&interval=1m"
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 independent-us-market-monitor/0.3"})
            try:
                with urllib.request.urlopen(req, timeout=12) as response:
                    payload = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code == 404 and yahoo_symbol != candidates[-1]:
                    continue
                raise
            result = (payload.get("chart", {}).get("result") or [None])[0]
            if not result:
                raise ValueError(payload.get("chart", {}).get("error") or "empty chart result")
            meta_data = result.get("meta", {})
            quote = (result.get("indicators", {}).get("quote") or [{}])[0]
            closes = quote.get("close") or []
            volumes = quote.get("volume") or []
            valid = [(i, value) for i, value in enumerate(closes) if value is not None]
            if valid:
                idx, price = valid[-1]
                timestamps = result.get("timestamp") or []
                provider_ts = timestamps[idx] if idx < len(timestamps) else meta_data.get("regularMarketTime")
                quote_basis = "intraday_bar"
            else:
                # Some thinly traded share classes have no 1-minute bars.
                # Use Yahoo's explicit regular-market metadata if available,
                # and retain its own timestamp so staleness remains measurable.
                price = meta_data.get("regularMarketPrice")
                if price is None:
                    raise ValueError("no intraday close or regularMarketPrice")
                idx = None
                provider_ts = meta_data.get("regularMarketTime")
                quote_basis = "regular_market_meta"
            provider_time = datetime.fromtimestamp(provider_ts, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if provider_ts else None
            previous = meta_data.get("chartPreviousClose") or meta_data.get("previousClose")
            change_pct = ((float(price) / float(previous)) - 1) * 100 if previous else None
            def at(key):
                values = quote.get(key) or []
                return values[idx] if idx is not None and idx < len(values) else None
            return {
                "symbol": symbol, "provider_symbol": yahoo_symbol, "quote_basis": quote_basis,
                "name": (meta or {}).get("name"), "exchange": (meta or {}).get("exchange"),
                **instrument_fields(meta or {}), "price": round(float(price), 6),
                "change_pct": round(change_pct, 4) if change_pct is not None else None,
                "open": at("open"), "high": at("high"), "low": at("low"),
                "volume": (volumes[idx] if idx < len(volumes) else None) if idx is not None else meta_data.get("regularMarketVolume"),
                "provider": "Yahoo Finance chart", "provider_timestamp": provider_time,
                "observed_at": observed_at, "currency": meta_data.get("currency"),
                "market_state": meta_data.get("marketState"), "status": "OK"
            }
        raise last_error or ValueError("no Yahoo symbol candidate succeeded")
    except Exception as exc:
        return {
            "symbol": symbol, "name": (meta or {}).get("name"),
            "exchange": (meta or {}).get("exchange"), **instrument_fields(meta or {}), "price": None,
            "change_pct": None, "volume": None, "provider": "Yahoo Finance chart",
            "provider_timestamp": None, "observed_at": observed_at,
            "http_status": exc.code if isinstance(exc, urllib.error.HTTPError) else None,
            "status": "ERROR", "error": f"{type(exc).__name__}: {str(exc)[:180]}"
        }

def main() -> int:
    symbols, metadata = load_symbols()
    started = time.monotonic()
    quotes_by_symbol: dict[str, dict] = {}
    sina_errors = []
    sina_batches_attempted = 0
    sina_batches_success = 0
    sina_symbols = [s for s in symbols if SINA_SYMBOL_RE.fullmatch(s)]
    sina_batches = [sina_symbols[i:i + SINA_BATCH_SIZE] for i in range(0, len(sina_symbols), SINA_BATCH_SIZE)]
    sina_batches_attempted = len(sina_batches)
    # Fetch independent universe chunks concurrently, then merge by symbol before
    # any ranking/analysis. Keep concurrency bounded to avoid hammering the public endpoint.
    sina_chunk_audit = []
    with ThreadPoolExecutor(max_workers=min(4, MAX_WORKERS)) as pool:
        futures = {pool.submit(fetch_sina_batch, batch, metadata): index
                   for index, batch in enumerate(sina_batches)}
        chunk_results = []
        for future in as_completed(futures):
            index = futures[future]
            try:
                found, error = future.result()
            except Exception as exc:
                found, error = {}, f"{type(exc).__name__}: {str(exc)[:160]}"
            chunk_results.append((index, found, error))
    for index, found, error in sorted(chunk_results, key=lambda item: item[0]):
        if error:
            sina_errors.append(f"chunk_{index}: {error}")
            sina_chunk_audit.append({"chunk": index, "requested": len(sina_batches[index]),
                                     "received": 0, "status": "ERROR"})
            continue
        quotes_by_symbol.update(found)
        sina_batches_success += 1
        sina_chunk_audit.append({"chunk": index, "requested": len(sina_batches[index]),
                                 "received": len(found), "status": "OK" if found else "EMPTY"})

    # Optional Alpaca Market Data REST cross-check. Credentials are read only
    # from runner environment secrets; the paper trading endpoint is never called.
    alpaca_key = os.environ.get("APCA_API_KEY_ID", "").strip()
    alpaca_secret = os.environ.get("APCA_API_SECRET_KEY", "").strip()
    alpaca_feed = os.environ.get("ALPACA_DATA_FEED", "iex").strip().lower()
    alpaca_requested = 0
    alpaca_batches_success = 0
    alpaca_errors = []
    alpaca_received = 0
    if alpaca_key and alpaca_secret:
        alpaca_targets = [s for s in symbols if instrument_fields(metadata.get(s, {}))["quote_eligible"]]
        alpaca_batches = [alpaca_targets[i:i + ALPACA_BATCH_SIZE] for i in range(0, len(alpaca_targets), ALPACA_BATCH_SIZE)]
        alpaca_requested = len(alpaca_batches)
        with ThreadPoolExecutor(max_workers=min(4, MAX_WORKERS)) as pool:
            futures = {pool.submit(fetch_alpaca_snapshot_batch, batch, metadata, alpaca_key, alpaca_secret, alpaca_feed): i
                       for i, batch in enumerate(alpaca_batches)}
            results = []
            for future in as_completed(futures):
                i = futures[future]
                try: found, error = future.result()
                except Exception as exc: found, error = {}, f"{type(exc).__name__}: {str(exc)[:160]}"
                results.append((i, found, error))
        for i, found, error in sorted(results, key=lambda x: x[0]):
            if error:
                alpaca_errors.append({"batch": i, "requested": len(alpaca_batches[i]), "error": error})
                continue
            alpaca_batches_success += 1
            alpaca_received += len(found)
            for symbol, candidate in found.items():
                chosen = select_freshest_quote([quotes_by_symbol.get(symbol), candidate])
                if chosen:
                    quotes_by_symbol[symbol] = chosen

    # Yahoo is a bounded secondary source, not a 24/7 polling dependency.
    # Outside the US extended session its chart endpoint mostly returns old bars,
    # so skip requests rather than repeatedly downloading stale data.
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    priority = [str(s).strip().upper() for s in config.get("priority_symbols", []) if str(s).strip()]
    priority = [s for s in priority if s in symbols]
    yahoo_session_active = is_us_extended_session()
    timestamp_arbitrated = 0
    if yahoo_session_active:
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, 8)) as pool:
            futures = {pool.submit(fetch_yahoo_quote, s, metadata.get(s)): s for s in priority}
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    yahoo_candidate = future.result()
                except Exception as exc:
                    yahoo_candidate = {"symbol": symbol, "status": "ERROR", "price": None,
                                       "provider": "Yahoo Finance chart", "provider_timestamp": None,
                                       "error": f"{type(exc).__name__}: {str(exc)[:160]}"}
                current_candidate = quotes_by_symbol.get(symbol)
                chosen = select_freshest_quote([current_candidate, yahoo_candidate])
                if chosen:
                    quotes_by_symbol[symbol] = chosen
                    timestamp_arbitrated += 1

    missing_all = [s for s in symbols if s not in quotes_by_symbol]
    missing = [s for s in missing_all if instrument_fields(metadata.get(s, {}))["quote_eligible"]]
    noncore_skipped = [s for s in missing_all if not instrument_fields(metadata.get(s, {}))["quote_eligible"]]
    # Preserve every directory symbol, but do not spend fallback requests on
    # warrants, units, rights, preferred shares or debt instruments.
    for symbol in noncore_skipped:
        meta = metadata.get(symbol, {})
        quotes_by_symbol[symbol] = {
            "symbol": symbol, "name": meta.get("name"), "exchange": meta.get("exchange"),
            **instrument_fields(meta), "price": None, "change_pct": None, "volume": None,
            "provider": None, "provider_timestamp": None, "observed_at": utc_now(),
            "status": "SKIPPED_NON_CORE", "skip_reason": "non-core instrument excluded from Yahoo fallback"
        }
    yahoo_results = []
    yahoo_attempted = 0
    rate_limited = False
    # During the US extended session, sample at most 60 stale Sina quotes
    # every 30 minutes. This diagnoses/repairs a stale subset without turning
    # the entire 13k-symbol universe into thousands of Yahoo single-symbol calls.
    stale_core = []
    if yahoo_session_active:
        now_epoch = datetime.now(timezone.utc).timestamp()
        for symbol, quote in quotes_by_symbol.items():
            if symbol in priority or quote.get("quote_eligible") is not True or quote.get("status") != "OK":
                continue
            stamp = _timestamp_epoch(quote.get("provider_timestamp"))
            if stamp is None or now_epoch - stamp > 300:
                stale_core.append(symbol)
    stale_sample = select_stale_sample(stale_core)
    fallback_targets = list(dict.fromkeys(missing + stale_sample)) if yahoo_session_active else []
    # Process bounded chunks. If Yahoo starts returning 429s, open a circuit
    # instead of hammering it with thousands of doomed requests.
    for offset in range(0, len(fallback_targets), 120):
        batch = fallback_targets[offset:offset + 120]
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures = {pool.submit(fetch_yahoo_quote, s, metadata.get(s)): s for s in batch}
            batch_results = []
            for future in as_completed(futures):
                symbol = futures[future]
                try:
                    batch_results.append(future.result())
                except Exception as exc:
                    batch_results.append({"symbol":symbol,"price":None,"change_pct":None,"volume":None,
                        "status":"ERROR","provider":"Yahoo Finance chart","observed_at":utc_now(),
                        "error":f"{type(exc).__name__}: {str(exc)[:180]}"})
        yahoo_attempted += len(batch_results)
        yahoo_results.extend(batch_results)
        rate_429 = sum("429" in (r.get("error") or "") for r in batch_results)
        if len(batch_results) >= 12 and rate_429 / len(batch_results) >= 0.30:
            rate_limited = True
            break
    for record in yahoo_results:
        symbol = record["symbol"]
        current_candidate = quotes_by_symbol.get(symbol)
        # A Yahoo response replaces a Sina row only when its provider timestamp
        # is demonstrably newer; fetch time alone never wins.
        chosen = select_freshest_quote([current_candidate, record])
        if chosen:
            quotes_by_symbol[symbol] = chosen
        elif current_candidate is None:
            quotes_by_symbol[symbol] = record
    if rate_limited:
        attempted_symbols = {r["symbol"] for r in yahoo_results}
        for symbol in missing:
            if symbol not in attempted_symbols:
                yahoo_results.append({"symbol":symbol,"name":metadata.get(symbol,{}).get("name"),
                    "exchange":metadata.get(symbol,{}).get("exchange"),**instrument_fields(metadata.get(symbol,{})),"price":None,"change_pct":None,
                    "volume":None,"provider":"Yahoo Finance chart","provider_timestamp":None,
                    "observed_at":utc_now(),"status":"SKIPPED_RATE_LIMIT_CIRCUIT",
                    "error":"Yahoo HTTP 429 circuit breaker opened"})
                quotes_by_symbol[symbol] = yahoo_results[-1]

    quotes = [quotes_by_symbol[s] for s in symbols if s in quotes_by_symbol]
    quotes.sort(key=lambda x: x["symbol"])
    ok = sum(q.get("status") == "OK" for q in quotes)
    core_requested = sum(1 for q in quotes if q.get("quote_eligible") is True)
    core_successful = sum(1 for q in quotes if q.get("quote_eligible") is True and q.get("status") == "OK")
    core_failed = core_requested - core_successful
    noncore_successful = sum(1 for q in quotes if q.get("quote_eligible") is False and q.get("status") == "OK")
    special_instruments = sum(1 for q in quotes if q.get("quote_eligible") is False)
    noncore_skipped_count = sum(1 for q in quotes if q.get("status") == "SKIPPED_NON_CORE")
    provider_counts = {}
    for q in quotes:
        provider_counts[q.get("provider", "unknown")] = provider_counts.get(q.get("provider", "unknown"), 0) + 1
    error_counts = {}
    error_http_status_counts = {}
    error_instrument_counts = {}
    for q in quotes:
        if q.get("status") == "ERROR":
            key = (q.get("error") or "unknown").split(":")[0]
            error_counts[key] = error_counts.get(key, 0) + 1
            if q.get("http_status") is not None:
                code = str(q["http_status"])
                error_http_status_counts[code] = error_http_status_counts.get(code, 0) + 1
            kind = q.get("instrument_type", "UNKNOWN")
            error_instrument_counts[kind] = error_instrument_counts.get(kind, 0) + 1
    document = {
        "schema_version": 3, "generated_at": utc_now(),
        "source": "Sina full-universe best-effort + optional Alpaca Market Data snapshots + Yahoo priority cross-check; newest valid provider timestamp wins",
        "source_priority": ["Alpaca Market Data snapshots (optional authenticated IEX feed)", "Sina hq.sinajs.cn (full-universe best-effort)", "Yahoo Finance chart (priority cross-check + bounded stale-sample/missing fallback during US extended hours)"],
        "universe_source": "Nasdaq Trader directories + optional Nasdaq screener supplement + curated priority symbols",
        "coverage": {"universe_count": len(symbols),
                     "requested": core_requested, "successful": core_successful, "failed": core_failed,
                     "success_pct": round(core_successful / core_requested * 100, 2) if core_requested else 0,
                     "core_requested": core_requested, "core_successful": core_successful,
                     "core_failed": core_failed,
                     "core_success_pct": round(core_successful / core_requested * 100, 2) if core_requested else 0,
                     "all_instrument_quotes_ok": ok, "noncore_successful": noncore_successful,
                     "noncore_skipped": noncore_skipped_count, "special_instruments": special_instruments,
                     "sina_eligible": len(sina_symbols), "sina_success": sum(1 for q in quotes if q.get("provider") == "Sina hq.sinajs.cn"),
                     "yahoo_fallback_requested": len(fallback_targets), "yahoo_fallback_attempted": yahoo_attempted,
                     "yahoo_session_active": yahoo_session_active, "yahoo_stale_sample_requested": len(stale_sample),
                     "sina_batches_attempted": sina_batches_attempted, "sina_batches_success": sina_batches_success,
                     "sina_parallel_workers": min(4, MAX_WORKERS), "sina_chunk_audit": sina_chunk_audit,
                     "yahoo_rate_limit_circuit_open": rate_limited, "priority_timestamp_arbitrated": timestamp_arbitrated,
                     "alpaca_enabled": bool(alpaca_key and alpaca_secret),
                     "alpaca_status": (
                         "DISABLED_MISSING_CREDENTIALS" if not (alpaca_key and alpaca_secret)
                         else "ERROR" if alpaca_errors and alpaca_batches_success == 0
                         else "PARTIAL" if alpaca_errors
                         else "CONNECTED_NO_SNAPSHOTS" if alpaca_requested and alpaca_received == 0
                         else "CONNECTED"
                     ),
                     "alpaca_feed": alpaca_feed if alpaca_key and alpaca_secret else None,
                     "alpaca_batches_requested": alpaca_requested, "alpaca_batches_success": alpaca_batches_success,
                     "alpaca_snapshots_received": alpaca_received,
                     "alpaca_errors": alpaca_errors[:10],
                     "provider_counts": provider_counts, "error_counts": error_counts, "error_http_status_counts": error_http_status_counts, "error_instrument_counts": error_instrument_counts,
                     "workers": MAX_WORKERS, "elapsed_seconds": round(time.monotonic() - started, 2)},
        "sina_batch_errors": sina_errors[:10], "alpaca_batch_errors": alpaca_errors[:10],
        "execution_authorized": False, "quotes": quotes
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"alpaca status={document['coverage']['alpaca_status']} feed={document['coverage']['alpaca_feed']} batches={alpaca_batches_success}/{alpaca_requested} snapshots={alpaca_received} errors={len(alpaca_errors)}")
    for item in alpaca_errors[:10]:
        # Include failed batch/provider response in runner logs; never print credentials.
        print(f"alpaca_batch_error batch={item.get('batch')} requested={item.get('requested')} detail={item.get('error')}")
    print(f"quotes universe={len(symbols)} core={core_successful}/{core_requested} ({document['coverage']['success_pct']}%) core_failed={core_failed} noncore_ok={noncore_successful} noncore_skipped={noncore_skipped_count} providers={provider_counts} timestamp_arbitrated={timestamp_arbitrated} errors={error_counts} http={error_http_status_counts} workers={MAX_WORKERS} elapsed={document['coverage']['elapsed_seconds']}s")
    return 0 if symbols and ok else 1

if __name__ == "__main__":
    raise SystemExit(main())
