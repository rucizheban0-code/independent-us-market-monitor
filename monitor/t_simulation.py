#!/usr/bin/env python3
"""Research-only intraday T simulation. Never submits orders or changes live rankings."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from statistics import mean
from datetime import datetime
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def _valid_bar(bar):
    try:
        stamp = datetime.fromisoformat(str(bar["timestamp"]).replace("Z", "+00:00"))
        values = [float(bar[k]) for k in ("open", "high", "low", "close", "volume")]
    except (KeyError, TypeError, ValueError):
        return False
    o, h, l, c, v = values
    return stamp.tzinfo is not None and all(math.isfinite(x) for x in values) and min(o, h, l, c) > 0 and v >= 0 and h >= max(o, l, c) and l <= min(o, h, c)


def validate_input(document):
    if not isinstance(document, dict) or not isinstance(document.get("symbols"), dict):
        raise ValueError("input must contain a symbols object")
    clean = {}
    for symbol, payload in document["symbols"].items():
        if not isinstance(payload, dict):
            continue
        base = payload.get("base_shares", 0)
        float_shares = payload.get("float_shares", 0)
        bars = payload.get("bars", [])
        if not isinstance(base, int) or base <= 0:
            # No base position: this is not a T strategy; do not simulate it.
            continue
        if not isinstance(float_shares, int) or float_shares <= 0 or float_shares > base:
            continue
        if not isinstance(bars, list) or len(bars) < 30 or not all(_valid_bar(b) for b in bars):
            continue
        ordered = sorted(bars, key=lambda b: b["timestamp"])
        if len({b["timestamp"] for b in ordered}) != len(ordered):
            continue
        dates = {datetime.fromisoformat(b["timestamp"].replace("Z", "+00:00")).astimezone(NY).date().isoformat() for b in ordered}
        if len(dates) != 1:
            continue
        clean[str(symbol).upper()] = {"base_shares": base, "float_shares": float_shares, "bars": ordered}
    return clean


def _vwap(bar):
    explicit = bar.get("vwap")
    if isinstance(explicit, (int, float)) and math.isfinite(explicit) and explicit > 0:
        return float(explicit)
    return (float(bar["high"]) + float(bar["low"]) + float(bar["close"])) / 3


def simulate_symbol(symbol, payload, fee_bps=5.0, max_trades=2):
    """Range-only prototype: buy near rolling support, sell near rolling resistance.
    The base position is never touched. A failed/unfinished T is reported, not forced closed.
    """
    bars = payload["bars"]
    base = payload["base_shares"]
    clip = payload["float_shares"]
    cash = 0.0
    floating = 0
    entry_cost = 0.0
    trades = []
    equity = []
    for i, bar in enumerate(bars):
        price = float(bar["close"])
        prior = bars[max(0, i - 20):i]
        if len(prior) < 20:
            equity.append(cash + floating * price)
            continue
        highs = [float(x["high"]) for x in prior]
        lows = [float(x["low"]) for x in prior]
        upper, lower = max(highs), min(lows)
        width = (upper - lower) / max(lower, 1e-9)
        # Exclude directional/expanding sessions: range must remain bounded and
        # current price must be inside the prior range.
        recent_closes = [float(x["close"]) for x in prior[-10:]]
        drift = abs(recent_closes[-1] / recent_closes[0] - 1) if recent_closes[0] else 1
        range_ok = 0.003 <= width <= 0.035 and drift <= 0.012 and lower <= price <= upper
        if len(trades) >= max_trades:
            range_ok = False
        vwap = _vwap(bar)
        fee = fee_bps / 10000.0
        if floating == 0 and range_ok and price <= lower + (upper - lower) * 0.25 and price <= vwap:
            floating = clip
            entry_cost = price * clip * (1 + fee)
            cash -= entry_cost
        elif floating > 0 and price >= lower + (upper - lower) * 0.75 and price >= vwap:
            proceeds = price * floating * (1 - fee)
            pnl = proceeds - entry_cost
            cash += proceeds
            trades.append({"entry_cost": round(entry_cost, 4), "exit_proceeds": round(proceeds, 4),
                           "pnl": round(pnl, 4), "return_pct": round(pnl / entry_cost * 100, 4)})
            floating = 0
            entry_cost = 0.0
            if len(trades) >= max_trades:
                # Continue marking equity but do not initiate more cycles.
                pass
        if len(trades) >= max_trades and floating == 0:
            range_ok = False
        equity.append(cash + floating * price)
    closed_pnls = [t["pnl"] for t in trades]
    wins = [x for x in closed_pnls if x > 0]
    losses = [x for x in closed_pnls if x < 0]
    gross_profit, gross_loss = sum(wins), abs(sum(losses))
    peak, max_dd = 0.0, 0.0
    for value in equity:
        peak = max(peak, value)
        if peak > 0:
            max_dd = min(max_dd, (value / peak - 1) * 100)
    return {
        "symbol": symbol, "base_shares_untouched": base, "float_shares": clip,
        "closed_trades": len(trades), "trades": trades,
        "win_rate_pct": round(len(wins) / len(trades) * 100, 2) if trades else None,
        "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss else (None if not wins else "NO_LOSSES"),
        "net_pnl": round(sum(closed_pnls), 4), "max_drawdown_pct": round(max_dd, 3),
        "unclosed_float_shares": floating,
        "status": "CLOSED_CYCLES_ONLY" if trades else "NO_VALID_TRADE",
        "limitations": ["研究模拟，不是买卖建议或真实成交。",
                        "未完成的浮动仓位不会被强制平仓；须单独检查。",
                        "OHLCV无法还原真实盘口、成交顺序、滑点和队列位置。",
                        "当前规则仅为待验证的区间策略原型，不代表已证明有效。"]
    }


def run(document, fee_bps=5.0):
    symbols = validate_input(document)
    results = {s: simulate_symbol(s, p, fee_bps=fee_bps) for s, p in symbols.items()}
    return {"schema_version": 1, "analysis_type": "intraday_t_paper_research",
            "generated_at": document.get("generated_at"), "execution_authorized": False,
            "formal_probability_authorized": False, "fee_bps_each_side": fee_bps,
            "eligible_symbols": len(results), "symbols": results,
            "status": "RESEARCH_ONLY",
            "input_limitations": ["只接受带时区时间戳的同一交易日盘中OHLCV。",
                                  "必须显式提供正数底仓和小于等于底仓的浮动仓位。",
                                  "当前项目尚无可确认的全市场历史分钟级归档；没有输入数据时不会生成信号。"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", help="JSON file with generated_at and symbols.{ticker}.{base_shares,float_shares,bars}")
    parser.add_argument("--output", default="t_research_output.json")
    parser.add_argument("--fee-bps", type=float, default=5.0)
    args = parser.parse_args()
    if args.fee_bps < 0 or args.fee_bps > 100:
        raise SystemExit("--fee-bps must be between 0 and 100")
    document = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = run(document, fee_bps=args.fee_bps)
    Path(args.output).write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "eligible_symbols": result["eligible_symbols"],
                      "execution_authorized": False, "output": args.output}, ensure_ascii=False))


if __name__ == "__main__":
    main()
