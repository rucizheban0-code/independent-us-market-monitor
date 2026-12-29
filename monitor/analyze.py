#!/usr/bin/env python3
"""Deterministic cross-sectional analysis of the latest validated quote snapshot."""
from __future__ import annotations
import json
import statistics
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKET = ROOT / "docs" / "data" / "market.json"
OUTPUT = ROOT / "docs" / "data" / "analysis.json"
BENCHMARKS = ["SPY", "QQQ", "DIA", "IWM", "AAPL", "MSFT", "NVDA", "AMD", "AAOI", "AAOX",
              "TQQQ", "SQQQ", "SOXL", "SOXS", "UPRO", "SPXU", "BITX", "BITI"]

def parse_dt(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else None
    except (TypeError, ValueError):
        return None

def deduplicate_quotes(quotes: list[dict]) -> tuple[list[dict], int, list[str]]:
    """Keep one deterministic row per symbol; prefer valid, newest provider timestamp."""
    selected = {}
    duplicate_symbols = set()
    for quote in quotes:
        if not isinstance(quote, dict):
            continue
        symbol = str(quote.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        candidate = dict(quote)
        candidate["symbol"] = symbol
        if symbol in selected:
            duplicate_symbols.add(symbol)
            current = selected[symbol]
            def rank(row):
                stamp = parse_dt(row.get("provider_timestamp"))
                return (row.get("status") == "OK",
                        isinstance(row.get("price"), (int, float)) and row.get("price", 0) > 0,
                        stamp.timestamp() if stamp else float("-inf"))
            if rank(candidate) > rank(current):
                selected[symbol] = candidate
        else:
            selected[symbol] = candidate
    return list(selected.values()), sum(1 for q in quotes if isinstance(q, dict) and str(q.get("symbol") or "").strip()) - len(selected), sorted(duplicate_symbols)


LEVERAGED_SYMBOLS = {
    "AAOX", "TQQQ", "SQQQ", "SOXL", "SOXS", "UPRO", "SPXU", "QLD", "QID",
    "SSO", "SDS", "USD", "SSG", "FNGU", "FNGD", "LABU", "LABD",
    "NVDL", "NVDQ", "MSTU", "MSTZ", "BITX"
}
INVERSE_LEVERAGED = {"SQQQ", "SOXS", "SPXU", "QID", "SDS", "SSG", "FNGD", "LABD", "NVDQ", "MSTZ"}

def build_watch_candidates(market: dict, quotes: list[dict]) -> dict:
    """Separate stock and leveraged-ETF watchlists; never emits buy signals."""
    reference = parse_dt(market.get("generated_at"))
    unique_quotes, _, _ = deduplicate_quotes(quotes)
    valid_core = [q for q in unique_quotes if q.get("quote_eligible") is True and q.get("status") == "OK"]
    stocks, leveraged = [], []
    for q in valid_core:
        symbol = str(q.get("symbol") or "").upper()
        kind = q.get("instrument_type")
        is_leveraged = symbol in LEVERAGED_SYMBOLS
        if kind != "EQUITY" and not (kind == "ETF" and is_leveraged):
            continue
        price, change, volume = q.get("price"), q.get("change_pct"), q.get("volume")
        if not all(isinstance(v, (int, float)) for v in (price, change, volume)):
            continue
        if is_leveraged:
            if price < 2 or volume < 50000 or not (0.5 <= change <= 8.0):
                continue
        else:
            if price < 5 or volume < 100000 or not (0.5 <= change <= 4.0):
                continue
        quote_time = parse_dt(q.get("provider_timestamp"))
        if reference is None or quote_time is None:
            continue
        age = (reference - quote_time).total_seconds()
        # Candidate ranking requires near-synchronous quotes. A 4-7 minute
        # stale quote can materially distort momentum/volume comparisons.
        # Keep older quotes in the market-wide dashboard, but never rank them
        # as actionable watch candidates.
        if age < 0 or age > 60:
            continue
        row = {
            "symbol": symbol, "name": q.get("name"), "price": price,
            "change_pct": change, "volume": volume, "provider": q.get("provider"),
            "provider_timestamp": q.get("provider_timestamp"),
            "quote_age_seconds": round(age, 1), "freshness_gate_seconds": 60,
            "status": "WAIT_CONFIRMATION",
            "asset_group": "LEVERAGED_ETF" if is_leveraged else "STOCK",
            "exposure": "反向/做空工具" if symbol in INVERSE_LEVERAGED else "杠杆做多工具" if is_leveraged else "普通股",
            "risk_label": "高风险：杠杆/反向ETF" if is_leveraged else "普通股风险",
            "reason": "仅通过单次快照初筛；仍需趋势、相对成交量、波动率、事件与风险验证。"
        }
        (leveraged if is_leveraged else stocks).append(row)
    # Freshness is the primary ordering key; volume and momentum only break
    # ties among quotes captured within the same narrow freshness window.
    key = lambda x: (x["quote_age_seconds"], -x["volume"], -x["change_pct"])
    stocks.sort(key=key)
    leveraged.sort(key=key)
    stock_top, leveraged_top = stocks[:10], leveraged[:10]
    combined = stock_top + leveraged_top
    return {
        "ready_count": 0,
        "wait_count": len(combined),
        "stock_count": len(stock_top),
        "leveraged_count": len(leveraged_top),
        "screened_out_count": max(0, len(valid_core) - len(combined)),
        "gate": "NOT_VALIDATED",
        "method": "snapshot_prefilter_only",
        "candidates": combined,
        "stock_candidates": stock_top,
        "leveraged_candidates": leveraged_top,
        "limitations": [
            "观察候选不是买入信号，不提供买入价、止损价或上涨概率。",
            "只按单次快照、流动性和报价新鲜度初筛；未验证日K趋势、相对成交量、波动率、基本面、新闻和板块共振。",
            "杠杆/反向ETF单独列示并标记高风险；普通非杠杆ETF不混入本名单。",
            "候选区报价必须有可解析时间戳且不超过60秒；超过阈值仅保留在全市场行情展示，不参与候选排名。"
        ]
    }

def build_trade_candidates(market: dict, history_report: dict | None = None) -> dict:
    """Rank rule-based daily trend setups; never present them as validated probabilities."""
    history_report = history_report or {}
    historical = history_report.get("symbols", {}) if isinstance(history_report, dict) else {}
    quotes = {}
    asof = parse_dt(market.get("generated_at"))
    for q in market.get("quotes", []):
        if q.get("quote_eligible") is not True or q.get("status") != "OK":
            continue
        symbol = str(q.get("symbol") or "").upper()
        stamp = parse_dt(q.get("provider_timestamp"))
        price = q.get("price")
        if not symbol or stamp is None or asof is None or not isinstance(price, (int, float)) or price <= 0:
            continue
        age = (asof - stamp).total_seconds()
        if 0 <= age <= 300:
            quotes[symbol] = {**q, "quote_age_seconds": round(age, 1)}
    spy = (historical.get("SPY") or {}).get("technical") or {}
    spy_r5 = spy.get("return_5d_pct")
    ranked = []
    for symbol, item in historical.items():
        tech = item.get("technical") or {}
        q = quotes.get(symbol)
        if not q or not tech or tech.get("trend_up") is not True:
            continue
        price = q.get("price")
        ema20, ema50, atr, high20 = (tech.get(k) for k in ("ema20", "ema50", "atr14", "high20"))
        rsi, r5, r20, rvol = (tech.get(k) for k in ("rsi14", "return_5d_pct", "return_20d_pct", "relative_volume"))
        if not all(isinstance(x, (int, float)) for x in (price, ema20, ema50, atr, high20, rsi, r5, r20)) or atr <= 0:
            continue
        if price < ema20 or price > ema20 * 1.08:
            continue
        score = 30
        reasons = ["收盘趋势结构：价格高于EMA20，EMA20高于EMA50"]
        if r5 > 0: score += 10; reasons.append("近5个交易日动量为正")
        if r20 > 0: score += 10; reasons.append("近20个交易日动量为正")
        if 50 <= rsi <= 68: score += 10; reasons.append("RSI处于偏强但未明显过热区间")
        if isinstance(rvol, (int, float)) and rvol >= 1.2: score += 10; reasons.append("最近完整交易日相对成交量放大")
        if price >= high20 * 0.985: score += 15; reasons.append("价格接近近20日高点")
        if isinstance(spy_r5, (int, float)) and r5 > spy_r5: score += 5; reasons.append("近5日表现强于SPY")
        if price <= ema20 + 0.5 * atr: score += 10; reasons.append("价格仍靠近20日均线，追高距离较小")
        if q["quote_age_seconds"] <= 60: score += 10; reasons.append("最新报价不超过60秒")
        if score < 55:
            continue
        breakout = price >= high20 * 0.985
        entry_low = high20 if breakout else ema20
        entry_high = entry_low + 0.25 * atr
        stop = entry_low - 1.5 * atr
        target = entry_low + 3.0 * atr
        in_zone = entry_low <= price <= entry_high
        kind = q.get("instrument_type")
        leveraged = symbol in LEVERAGED_SYMBOLS
        ranked.append({
            "symbol": symbol, "name": q.get("name"), "price": price,
            "change_pct": q.get("change_pct"), "volume": q.get("volume"),
            "quote_age_seconds": q["quote_age_seconds"],
            "asset_group": "LEVERAGED_ETF" if leveraged else ("ETF" if kind == "ETF" else "STOCK"),
            "risk_label": "高风险：杠杆/反向ETF" if leveraged else ("ETF风险" if kind == "ETF" else "普通股风险"),
            "score": min(100, score),
            "setup_status": "买入观察区" if in_zone and score >= 75 else "等待价格确认",
            "entry_zone": [round(entry_low, 4), round(entry_high, 4)],
            "stop_reference": round(stop, 4), "target_reference": round(target, 4),
            "risk_reward_reference": 2.0,
            "trigger_type": "20日高点突破/回踩确认" if breakout else "EMA20附近回踩企稳",
            "trend": "日线多头排列",
            "rsi14": rsi, "relative_volume": rvol,
            "reasons": reasons,
            "buy_authorized": False
        })
    ranked.sort(key=lambda x: (x["score"], -x["quote_age_seconds"]), reverse=True)
    candidates = ranked[:20]
    for candidate in candidates:
        technical = historical.get(candidate["symbol"], {}).get("technical") or {}
        candidate["exit_plan"] = build_exit_plan(candidate, quotes.get(candidate["symbol"]) or {}, technical)
    return {
        "gate": "RULE_BASED_UNVALIDATED",
        "history_symbols": len(historical),
        "candidate_count": len(candidates),
        "entry_watch_count": sum(1 for x in candidates if x["setup_status"] == "买入观察区"),
        "candidates": candidates,
        "limitations": [
            "这是日线趋势规则初筛，不是经过样本外验证的预测模型，不输出上涨概率。",
            "买入区间、止损和目标位是ATR规则参考，必须等待盘中确认；buy_authorized始终为false。",
            "历史覆盖取决于最近流动性筛选与Yahoo日线可用性，未覆盖标的不会被误判为看空。"
        ]
    }


def build_exit_plan(candidate: dict, quote: dict, technical: dict | None = None) -> dict:
    """Produce a conservative, non-executable position-management reference."""
    technical = technical or {}
    price, stop, target = quote.get("price"), candidate.get("stop_reference"), candidate.get("target_reference")
    entry = (candidate.get("entry_zone") or [None])[0]
    if not all(isinstance(x, (int, float)) and x > 0 for x in (price, stop, target, entry)):
        return {"status": "INSUFFICIENT_DATA", "action": "不生成退出参考", "execution_authorized": False}
    status, action, reasons = "HOLD_REFERENCE", "持有条件未触发；继续观察", []
    if price <= stop:
        status, action = "STOP_REFERENCE_BREACHED", "触及/跌破初始止损参考；按预设纪律评估退出"
        reasons.append("最新价不高于初始止损参考")
    elif price >= target:
        status, action = "TARGET_REFERENCE_REACHED", "达到目标价参考；评估分批止盈并上移保护止损"
        reasons.append("最新价达到目标价参考")
    elif technical.get("trend_up") is False:
        status, action = "TREND_INVALIDATED", "日线多头结构失效；停止新增并评估减仓/退出"
        reasons.append("价格与EMA20/EMA50多头结构失效")
    elif isinstance(technical.get("rsi14"), (int, float)) and technical["rsi14"] < 40:
        status, action = "MOMENTUM_WEAK", "动量明显转弱；评估减仓并等待结构修复"
        reasons.append("RSI14低于40")
    risk, reward = entry - stop, target - entry
    atr = technical.get("atr14")
    trailing = max(stop, price - 2 * atr) if isinstance(atr, (int, float)) and atr > 0 else None
    return {"status": status, "action": action, "reasons": reasons,
        "initial_stop_reference": round(stop, 4), "target_reference": round(target, 4),
        "entry_reference": round(entry, 4),
        "unrealized_move_from_entry_pct": round((price / entry - 1) * 100, 2),
        "initial_risk_reward": round(reward / risk, 2) if risk > 0 else None,
        "trailing_stop_reference": round(trailing, 4) if trailing is not None else None,
        "execution_authorized": False,
        "limitations": ["仅为规则化退出参考；未结合持仓成本、仓位、税费和盘中成交验证，不构成自动卖出指令。"]}


def analyze_document(market: dict) -> dict:
    raw_quotes = market.get("quotes", [])
    quotes, duplicate_quote_rows, duplicate_symbols = deduplicate_quotes(raw_quotes)
    core_requested = sum(1 for q in quotes if q.get("quote_eligible") is True)
    core_received = [q for q in quotes if q.get("quote_eligible") is True and q.get("status") == "OK"
                     and isinstance(q.get("change_pct"), (int, float))]
    as_of = parse_dt(market.get("generated_at"))
    # Market-wide breadth and rankings must not mix stale snapshots with current quotes.
    # Quotes older than five minutes are retained in raw data but excluded from live analysis.
    core = []
    for q in core_received:
        event_time = parse_dt(q.get("provider_timestamp"))
        if as_of is None or event_time is None:
            continue
        age = (as_of - event_time).total_seconds()
        if 0 <= age <= 300:
            core.append(q)
    special_count = sum(1 for q in quotes if q.get("quote_eligible") is False)
    watchlist = build_watch_candidates(market, quotes)
    history_report = {}
    try:
        if (ROOT / "docs" / "data" / "history_analysis.json").exists():
            history_report = json.loads((ROOT / "docs" / "data" / "history_analysis.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        history_report = {}
    trade_decisions = build_trade_candidates(market, history_report)
    events_path = ROOT / "docs" / "data" / "events.json"
    event_report = {}
    try:
        if events_path.exists(): event_report = json.loads(events_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError): event_report = {}
    event_symbols = event_report.get("symbols", {}) if isinstance(event_report, dict) else {}
    for candidate in trade_decisions.get("candidates", []):
        headlines = event_symbols.get(candidate["symbol"], [])
        tags = sorted({tag for item in headlines for tag in item.get("tags", [])})
        candidate["event_context"] = {"headline_count": len(headlines), "risk_tags": tags,
            "sources": sorted({item.get("source") or item.get("domain") or "unknown" for item in headlines}),
            "review_required": bool(tags), "source": "multi_source_public_news" if headlines else "NO_MATCHING_HEADLINES",
            "warning": "新闻标题需人工核验；无新闻不代表无风险。"}

    # Pass 1: analyze bounded chunks independently. Pass 2: aggregate chunk
    # statistics and reconcile them against the full-universe calculation.
    analysis_chunk_size = 500
    analysis_chunks = [core[i:i + analysis_chunk_size] for i in range(0, len(core), analysis_chunk_size)]
    chunk_summaries = []
    for index, chunk in enumerate(analysis_chunks):
        chunk_summaries.append({
            "chunk": index,
            "symbols": len(chunk),
            "up": sum(1 for q in chunk if q["change_pct"] > 0),
            "down": sum(1 for q in chunk if q["change_pct"] < 0),
            "flat": sum(1 for q in chunk if q["change_pct"] == 0)
        })
    up = [q for q in core if q["change_pct"] > 0]
    down = [q for q in core if q["change_pct"] < 0]
    flat = [q for q in core if q["change_pct"] == 0]
    chunk_totals = {key: sum(row[key] for row in chunk_summaries) for key in ("symbols", "up", "down", "flat")}
    aggregation_integrity = (
        chunk_totals["symbols"] == len(core) and chunk_totals["up"] == len(up)
        and chunk_totals["down"] == len(down) and chunk_totals["flat"] == len(flat)
    )
    coverage = round(len(core) / core_requested * 100, 2) if core_requested else 0
    changes = [q["change_pct"] for q in core]
    quote_ages = []
    missing_timestamps = invalid_timestamps = future_timestamps = 0
    provider_counts = {}
    for q in core_received:
        provider = q.get("provider") or "unknown"
        provider_counts[provider] = provider_counts.get(provider, 0) + 1
        raw_ts = q.get("provider_timestamp")
        if not raw_ts:
            missing_timestamps += 1
            continue
        quote_dt = parse_dt(raw_ts)
        observed_dt = parse_dt(q.get("observed_at")) or parse_dt(market.get("generated_at"))
        if quote_dt is None or observed_dt is None:
            invalid_timestamps += 1
            continue
        age = (observed_dt - quote_dt).total_seconds()
        if age < -60:
            future_timestamps += 1
        else:
            quote_ages.append(max(0, age))
    timestamped = len(quote_ages)
    timestamp_coverage = round(timestamped / len(core_received) * 100, 2) if core_received else 0
    liquid = [q for q in core if (q.get("price") or 0) >= 1 and (q.get("volume") or 0) >= 100000]
    leaders = sorted(liquid, key=lambda q: q["change_pct"], reverse=True)[:10]
    laggards = sorted(liquid, key=lambda q: q["change_pct"])[:10]
    by_symbol = {q.get("symbol"): q for q in core}
    benchmarks = []
    for symbol in BENCHMARKS:
        q = by_symbol.get(symbol)
        if q:
            benchmarks.append({"symbol": symbol, "price": q.get("price"),
                               "change_pct": q.get("change_pct"), "provider": q.get("provider")})
    integrity = "PASS" if core and missing_timestamps == 0 and invalid_timestamps == 0 and future_timestamps == 0 else "CHECK"
    return {
        "schema_version": 2,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "market_snapshot_at": market.get("generated_at"),
        "analysis_type": "single_snapshot_cross_section",
        "quality": {
            "core_requested": core_requested, "core_received": len(core_received), "core_successful": len(core),
            "duplicate_quote_rows": duplicate_quote_rows, "duplicate_symbols": duplicate_symbols,
            "core_success_pct": coverage, "stale_or_untimestamped_excluded": len(core_received) - len(core),
            "live_analysis_max_quote_age_seconds": 300, "special_instruments": special_count,
            "timestamp_coverage_pct": timestamp_coverage,
            "missing_timestamps": missing_timestamps,
            "invalid_timestamps": invalid_timestamps,
            "provider_counts": provider_counts,
            "aggregation_integrity": "PASS" if aggregation_integrity else "FAIL",
            "analysis_chunks": len(analysis_chunks), "analysis_chunk_size": analysis_chunk_size,
            "chunk_summaries": chunk_summaries,
            "gate": ("NO_FRESH_QUOTES" if not core and core_received and missing_timestamps == 0 and invalid_timestamps == 0 and future_timestamps == 0 else "PASS" if coverage >= 95 and timestamp_coverage >= 95 and integrity == "PASS" and aggregation_integrity and duplicate_quote_rows == 0 else "PARTIAL")
        },
        "time_quality": {
            "age_reference": "provider_timestamp_vs_observed_at",
            "median_quote_age_seconds": round(statistics.median(quote_ages), 1) if quote_ages else None,
            "p90_quote_age_seconds": round(sorted(quote_ages)[min(len(quote_ages)-1, int(0.90*len(quote_ages)))], 1) if quote_ages else None,
            "p95_quote_age_seconds": round(sorted(quote_ages)[min(len(quote_ages)-1, int(0.95*len(quote_ages)))], 1) if quote_ages else None,
            "max_quote_age_seconds": round(max(quote_ages), 1) if quote_ages else None,
            "fresh_under_1m_pct": round(sum(age <= 60 for age in quote_ages) / len(quote_ages) * 100, 2) if quote_ages else None,
            "fresh_under_5m_pct": round(sum(age <= 300 for age in quote_ages) / len(quote_ages) * 100, 2) if quote_ages else None,
            "future_timestamp_count": future_timestamps,
            "invalid_timestamp_count": invalid_timestamps,
            "missing_timestamp_count": missing_timestamps,
            "timestamp_integrity": integrity
        },
        "breadth": {
            "up": len(up), "down": len(down), "flat": len(flat),
            "up_pct": round(len(up) / len(core) * 100, 2) if core else None,
            "down_pct": round(len(down) / len(core) * 100, 2) if core else None,
            "flat_pct": round(len(flat) / len(core) * 100, 2) if core else None,
            "median_change_pct": round(statistics.median(changes), 4) if changes else None,
            "mean_change_pct": round(statistics.mean(changes), 4) if changes else None
        },
        "leaders": [{"symbol":q["symbol"],"name":q.get("name"),"price":q.get("price"),
                     "change_pct":q.get("change_pct"),"volume":q.get("volume")} for q in leaders],
        "laggards": [{"symbol":q["symbol"],"name":q.get("name"),"price":q.get("price"),
                      "change_pct":q.get("change_pct"),"volume":q.get("volume")} for q in laggards],
        "benchmarks": benchmarks,
        "buy_watchlist": watchlist,
        "trade_decisions": trade_decisions,
        "interpretation": (
            "广度偏强：上涨家数明显占优。" if coverage >= 95 and core and len(up) / len(core) >= 0.60 else
            "广度偏弱：下跌家数占优。" if coverage >= 95 and core and len(down) / len(core) >= 0.60 else
            "广度分化或样本质量不足，暂不作方向判断。"
        ) if coverage >= 95 else "核心证券覆盖不足，暂不作方向判断。",
        "limitations": [
            "这是单次横截面快照，不是未来收益预测。",
            "涨跌广度只统计普通股与ETF，特殊证券单独计数。",
            "领涨领跌榜要求价格至少1美元且成交量至少10万股，仍需结合流动性与事件核验。",
            "全市场涨跌广度与领涨领跌仅使用快照生成时不超过300秒的报价；旧报价保留原始展示但不参与实时分析。",
            "未经样本外验证，不输出上涨概率或买卖信号。"
        ]
    }

def main() -> int:
    if not MARKET.exists():
        raise FileNotFoundError(f"missing market snapshot: {MARKET}")
    market = json.loads(MARKET.read_text(encoding="utf-8"))
    report = analyze_document(market)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    b = report["breadth"]
    q = report["quality"]
    print(f"analysis core={q['core_successful']}/{q['core_requested']} ({q['core_success_pct']}%) "
          f"timestamps={q['timestamp_coverage_pct']}% missing_ts={q['missing_timestamps']} "
          f"invalid_ts={q['invalid_timestamps']} up={b['up']} down={b['down']} flat={b['flat']} "
          f"up_pct={b['up_pct']} median={b['median_change_pct']}")
    # No fresh quotes is a valid fail-closed state; publish its diagnostic instead of blocking Pages.
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
