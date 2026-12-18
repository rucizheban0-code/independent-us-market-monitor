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

def analyze_document(market: dict) -> dict:
    quotes = market.get("quotes", [])
    core_requested = sum(1 for q in quotes if q.get("quote_eligible") is True)
    core = [q for q in quotes if q.get("quote_eligible") is True and q.get("status") == "OK"
            and isinstance(q.get("change_pct"), (int, float))]
    special_count = sum(1 for q in quotes if q.get("quote_eligible") is False)
    up = [q for q in core if q["change_pct"] > 0]
    down = [q for q in core if q["change_pct"] < 0]
    flat = [q for q in core if q["change_pct"] == 0]
    coverage = round(len(core) / core_requested * 100, 2) if core_requested else 0
    changes = [q["change_pct"] for q in core]
    quote_ages = []
    future_timestamps = 0
    try:
        snapshot_dt = datetime.fromisoformat(str(market.get("generated_at", "")).replace("Z", "+00:00"))
    except ValueError:
        snapshot_dt = None
    if snapshot_dt:
        for q in core:
            raw_ts = q.get("provider_timestamp")
            if not raw_ts:
                continue
            try:
                quote_dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                age = (snapshot_dt - quote_dt).total_seconds()
                if age < -60:
                    future_timestamps += 1
                else:
                    quote_ages.append(max(0, age))
            except ValueError:
                continue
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
    return {
        "schema_version": 1,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "market_snapshot_at": market.get("generated_at"),
        "analysis_type": "single_snapshot_cross_section",
        "quality": {
            "core_requested": core_requested, "core_successful": len(core),
            "core_success_pct": coverage, "special_instruments": special_count,
            "gate": "PASS" if coverage >= 95 else "PARTIAL"
        },
        "time_quality": {
            "median_quote_age_seconds": round(statistics.median(quote_ages), 1) if quote_ages else None,
            "p90_quote_age_seconds": round(sorted(quote_ages)[min(len(quote_ages)-1, int(0.90*len(quote_ages)))], 1) if quote_ages else None,
            "fresh_under_10m_pct": round(sum(age <= 600 for age in quote_ages) / len(quote_ages) * 100, 2) if quote_ages else None,
            "fresh_under_30m_pct": round(sum(age <= 1800 for age in quote_ages) / len(quote_ages) * 100, 2) if quote_ages else None,
            "future_timestamp_count": future_timestamps,
            "timestamp_integrity": "PASS" if future_timestamps == 0 and quote_ages else "CHECK"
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
        "interpretation": (
            "广度偏强：上涨家数明显占优。" if coverage >= 95 and core and len(up) / len(core) >= 0.60 else
            "广度偏弱：下跌家数占优。" if coverage >= 95 and core and len(down) / len(core) >= 0.60 else
            "广度分化或样本质量不足，暂不作方向判断。"
        ) if coverage >= 95 else "核心证券覆盖不足，暂不作方向判断。",
        "limitations": [
            "这是单次横截面快照，不是未来收益预测。",
            "涨跌广度只统计普通股与ETF，特殊证券单独计数。",
            "领涨领跌榜要求价格至少1美元且成交量至少10万股，仍需结合流动性与事件核验。",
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
          f"up={b['up']} down={b['down']} flat={b['flat']} up_pct={b['up_pct']} median={b['median_change_pct']}")
    return 0 if q["core_successful"] else 1

if __name__ == "__main__":
    raise SystemExit(main())
