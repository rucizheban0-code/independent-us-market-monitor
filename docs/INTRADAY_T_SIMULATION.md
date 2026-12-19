# Intraday T Strategy Research & Paper Simulation

## Purpose and scope
A separate research-only module for testing intraday range-trading ideas when a user already holds a base position. It must never be mixed into the live ranking score, issue a live buy/sell recommendation, or submit orders.

## Eligibility
- Explicit base_shares > 0 is mandatory. A flat account is ineligible; any opportunity then belongs to the ordinary short-term strategy, not T trading.
- float_shares must be > 0 and <= base_shares.
- Input must contain at least 30 valid, timestamped intraday OHLCV bars from one New York trading date. Invalid, duplicate, mixed-session, or timezone-naive bars are rejected.
- No current intraday archive means no simulation and no signal. Do not synthesize data from daily candles or current snapshots.

## Prototype rule
The initial range-only prototype uses the preceding 20 bars to estimate support/resistance. It excludes wide or directional ranges, buys only a small floating lot near the lower quartile and below VWAP, and exits near the upper quartile and above VWAP. The base lot is immutable. Transaction fees are configurable. Unclosed floating inventory is reported, never force-restored by a blind market order.

This is a hypothesis for testing, not a validated strategy. The thresholds must be calibrated only on training windows and evaluated on later untouched windows.

## Required metrics
Closed trade count, win rate, gross profit/loss, profit factor, net P&L after costs, max drawdown, exposure time, unclosed floating shares, and base-position invariance. Report per-symbol and aggregate results; include zero-trade and rejected-symbol counts.

## Validation plan
1. Unit tests for flat-account rejection, invalid bars, duplicate timestamps, base-lot immutability, fees, incomplete cycles, and no-execution guarantees.
2. Synthetic fixtures test mechanics only; they are not evidence of profitability.
3. Acquire and persist licensed/accessible intraday bars before any historical performance claim. Record source, event timestamp, observation timestamp, granularity, missing intervals, and corporate-action handling.
4. Use chronological walk-forward splits, a holdout period, and a benchmark of doing nothing with the same base position.
5. Include spread/slippage stress, fees, partial fills, halts, gaps, trend days, and volatility regime segmentation.
6. Publish no win probability until sufficient independent out-of-sample evidence and calibration are approved.

## Integration
The research module is isolated from monitor/analyze.py and the live candidate ranking. It produces a research artifact only. Any future UI must label it “模拟研究”，show base/float lots separately, and display data freshness and sample size.

## Safety boundaries
No broker API, credentials, order submission, automated position restoration, or live execution. No paid source or new infrastructure without explicit user approval. Formal probability publication and execution remain NO-GO.
