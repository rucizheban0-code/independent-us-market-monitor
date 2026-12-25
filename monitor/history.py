#!/usr/bin/env python3
"""Maintain a compact, auditable daily OHLCV history and historical analog report.

Yahoo chart is a best-effort public source, not an exchange-direct feed. This
module stores split/dividend-adjusted close alongside raw OHLCV and timestamps.
"""
from __future__ import annotations
import base64, gzip, json, math, os, statistics, time, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "monitor" / "config.json"
UNIVERSE = ROOT / "docs" / "data" / "universe.json"
STORE = ROOT / "docs" / "data" / "history_daily.json.gz"
REPORT = ROOT / "docs" / "data" / "history_analysis.json"
API = "https://query1.finance.yahoo.com/v8/finance/chart/"
GITHUB_API = "https://api.github.com"
USER_AGENT = "Mozilla/5.0 independent-us-market-monitor/0.4"
HORIZONS = (1, 5, 20)

def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")

def ny_session_date(timestamp):
    """Return the New York calendar date associated with a Yahoo daily bar."""
    return datetime.fromtimestamp(int(timestamp), ZoneInfo("America/New_York")).date()

def completed_session_rows(rows, now=None):
    """Exclude today's daily candle until a conservative 17:00 ET finalization cutoff."""
    now = now or datetime.now(ZoneInfo("America/New_York"))
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    now_et = now.astimezone(ZoneInfo("America/New_York"))
    today = now_et.date()
    include_today = now_et.hour >= 17
    completed = []
    for row in rows:
        ts = row.get("timestamp")
        if not ts:
            continue
        session_date = ny_session_date(ts)
        if session_date < today or (include_today and session_date == today):
            normalized = dict(row)
            normalized["date"] = session_date.isoformat()
            completed.append(normalized)
    return sorted(completed, key=lambda r: int(r["timestamp"]))

def load_symbols():
    cfg=json.loads(CONFIG.read_text(encoding="utf-8"))
    priority=[str(x).upper() for x in cfg.get("priority_symbols", [])]
    selected=[]
    try:
        market=json.loads((ROOT / "docs" / "data" / "market.json").read_text(encoding="utf-8"))
        asof=datetime.fromisoformat(str(market.get("generated_at","")).replace("Z","+00:00"))
        liquid=[]; movers=[]
        for q in market.get("quotes",[]):
            if q.get("quote_eligible") is not True or q.get("status")!="OK": continue
            symbol=str(q.get("symbol") or "").upper()
            price=q.get("price"); volume=q.get("volume"); change=q.get("change_pct")
            if not symbol or not isinstance(price,(int,float)) or price<5 or not isinstance(volume,(int,float)) or volume<250000: continue
            try:
                event=datetime.fromisoformat(str(q.get("provider_timestamp")).replace("Z","+00:00"))
                age=(asof-event).total_seconds()
            except Exception: continue
            if age<0 or age>900: continue
            row=(symbol,price*volume,abs(change) if isinstance(change,(int,float)) else 0)
            liquid.append(row); movers.append(row)
        liquid.sort(key=lambda x:x[1],reverse=True)
        movers.sort(key=lambda x:x[2],reverse=True)
        selected=[x[0] for x in liquid[:100]]+[x[0] for x in movers[:40]]
    except Exception:
        selected=[]
    return list(dict.fromkeys(priority+selected))

def load_store():
    if not STORE.exists():
        return {"schema_version":1,"updated_at":None,"symbols":{}}
    with gzip.open(STORE,"rt",encoding="utf-8") as f:
        obj=json.load(f)
    if obj.get("schema_version") != 1 or not isinstance(obj.get("symbols"),dict):
        raise ValueError("unsupported or corrupt historical store")
    return obj

def fetch_daily(symbol, existing):
    rows=existing or []
    last_ts=max((int(r.get("timestamp",0)) for r in rows),default=0)
    now=int(time.time())
    start=last_ts-7*86400 if last_ts else now-int(10*365.25*86400)
    query=f"?period1={max(0,start)}&period2={now}&interval=1d&events=div%2Csplits&includeAdjustedClose=true"
    req=urllib.request.Request(API+urllib.parse.quote(symbol,safe="")+query,headers={"User-Agent":USER_AGENT})
    with urllib.request.urlopen(req,timeout=20) as response:
        payload=json.loads(response.read().decode("utf-8"))
    result=(payload.get("chart",{}).get("result") or [None])[0]
    if not result:
        err=payload.get("chart",{}).get("error")
        raise ValueError(str(err or "empty chart result"))
    timestamps=result.get("timestamp") or []
    quote=(result.get("indicators",{}).get("quote") or [{}])[0]
    adj=(result.get("indicators",{}).get("adjclose") or [{}])[0].get("adjclose") or []
    events=result.get("events",{})
    splits=events.get("splits",{})
    dividends=events.get("dividends",{})
    merged={int(r["timestamp"]):r for r in rows if r.get("timestamp")}
    now_et=datetime.now(ZoneInfo("America/New_York"))
    for i,ts in enumerate(timestamps):
        # Do not persist an in-progress daily candle; wait until after the regular session.
        if ny_session_date(ts) == now_et.date() and now_et.hour < 17:
            continue
        def at(key):
            values=quote.get(key) or []
            return values[i] if i<len(values) else None
        close=at("close")
        if close is None: continue
        dt=datetime.fromtimestamp(int(ts),timezone.utc)
        merged[int(ts)]={
            "timestamp":int(ts),"date":ny_session_date(ts).isoformat(),
            "open":at("open"),"high":at("high"),"low":at("low"),
            "close":close,"adjclose":adj[i] if i<len(adj) else close,
            "volume":at("volume"),
            "split":splits.get(str(ts)),
            "dividend":dividends.get(str(ts))
        }
    return [merged[k] for k in sorted(merged)]

def write_store(obj):
    STORE.parent.mkdir(parents=True,exist_ok=True)
    with gzip.open(STORE,"wt",encoding="utf-8",compresslevel=8) as f:
        json.dump(obj,f,separators=(",",":"),ensure_ascii=False)

def features(rows,i):
    if i<20: return None
    closes=[r.get("adjclose") or r.get("close") for r in rows]
    vols=[r.get("volume") for r in rows]
    c=closes[i]
    if not c or any(x is None or x<=0 for x in closes[i-20:i+1]): return None
    r5=(c/closes[i-5]-1)*100
    r20=(c/closes[i-20]-1)*100
    daily=[(closes[j]/closes[j-1]-1) for j in range(i-19,i+1) if closes[j-1]]
    vol20=statistics.pstdev(daily)*math.sqrt(252)*100 if len(daily)>1 else None
    vwindow=[v for v in vols[i-20:i] if isinstance(v,(int,float)) and v>0]
    rvol=(vols[i]/statistics.mean(vwindow)) if vols[i] and vwindow else None
    peak=max(closes[i-19:i+1])
    dd=(c/peak-1)*100 if peak else None
    return [r5,r20,vol20,rvol,dd]

def technical_setup(rows):
    """Daily trend, momentum and volatility context from finalized OHLCV bars."""
    if len(rows)<60: return None
    closes=[(r.get("adjclose") or r.get("close")) for r in rows]
    highs=[r.get("high") for r in rows]; lows=[r.get("low") for r in rows]
    volumes=[r.get("volume") for r in rows]
    if any(not isinstance(x,(int,float)) or x<=0 for x in closes[-60:]): return None
    def ema(values,period):
        alpha=2/(period+1); value=values[0]
        for item in values[1:]: value=alpha*item+(1-alpha)*value
        return value
    ema20=ema(closes[-60:],20); ema50=ema(closes[-60:],50)
    changes=[closes[i]-closes[i-1] for i in range(len(closes)-14,len(closes))]
    avg_gain=statistics.mean(max(x,0) for x in changes)
    avg_loss=statistics.mean(max(-x,0) for x in changes)
    rsi=100 if avg_loss==0 else 100-(100/(1+avg_gain/avg_loss))
    true_ranges=[]
    for i in range(max(1,len(rows)-14),len(rows)):
        hi=highs[i]; lo=lows[i]; prev=closes[i-1]
        if all(isinstance(x,(int,float)) for x in (hi,lo,prev)):
            true_ranges.append(max(hi-lo,abs(hi-prev),abs(lo-prev)))
    atr=statistics.mean(true_ranges) if true_ranges else None
    prior_highs=[x for x in highs[-21:-1] if isinstance(x,(int,float))]
    high20=max(prior_highs) if prior_highs else None
    prior_vol=[x for x in volumes[-21:-1] if isinstance(x,(int,float)) and x>0]
    avg_vol=statistics.mean(prior_vol) if prior_vol else None
    latest_vol=volumes[-1]
    rvol=latest_vol/avg_vol if avg_vol and isinstance(latest_vol,(int,float)) else None
    close=closes[-1]
    return {
        "close":round(close,4),"ema20":round(ema20,4),"ema50":round(ema50,4),
        "rsi14":round(rsi,2),"atr14":round(atr,4) if atr is not None else None,
        "high20":round(high20,4) if high20 is not None else None,
        "avg_volume20":round(avg_vol,0) if avg_vol is not None else None,
        "relative_volume":round(rvol,3) if rvol is not None else None,
        "return_5d_pct":round((close/closes[-6]-1)*100,3),
        "return_20d_pct":round((close/closes[-21]-1)*100,3),
        "trend_up":bool(close>ema20>ema50)
    }


def backtest_trend_strategy(rows, max_hold=10):
    """Chronological, bar-based research backtest; never a probability forecast."""
    rows = sorted(rows, key=lambda r: int(r.get("timestamp", 0)))
    trades = []
    for i in range(60, len(rows) - 2):
        window = rows[:i + 1]
        tech = technical_setup(window)
        if not tech or not (tech.get("ema20", 0) > tech.get("ema50", 0)) or not (45 <= tech["rsi14"] <= 75):
            continue
        if not isinstance(tech.get("atr14"), (int, float)) or tech["atr14"] <= 0:
            continue
        entry_row = rows[i + 1]
        entry = entry_row.get("open") or entry_row.get("close")
        if not isinstance(entry, (int, float)) or entry <= 0:
            continue
        stop, target = entry - 1.5 * tech["atr14"], entry + 3.0 * tech["atr14"]
        exit_price, exit_date, reason = None, None, "TIME_EXIT"
        end = min(len(rows), i + 1 + max_hold + 1)
        for j in range(i + 1, end):
            bar = rows[j]
            low, high = bar.get("low"), bar.get("high")
            if isinstance(low, (int, float)) and low <= stop:
                exit_price, exit_date, reason = stop, bar.get("date"), "STOP"
                break
            if isinstance(high, (int, float)) and high >= target:
                exit_price, exit_date, reason = target, bar.get("date"), "TARGET"
                break
            if j == end - 1:
                exit_price = bar.get("close")
                exit_date = bar.get("date")
        if not isinstance(exit_price, (int, float)) or exit_price <= 0:
            continue
        trades.append({"signal_date": rows[i].get("date"), "entry_date": entry_row.get("date"),
            "exit_date": exit_date, "entry": round(entry, 4), "exit": round(exit_price, 4),
            "return_pct": round((exit_price / entry - 1) * 100, 3), "exit_reason": reason})
    if not trades:
        return {"status": "INSUFFICIENT_SAMPLE", "trade_count": 0, "limitations": ["没有足够的历史交易样本"]}
    split = max(1, int(len(trades) * 0.7))
    def summarize(items):
        vals = [x["return_pct"] for x in items]
        if not vals:
            return {"status": "INSUFFICIENT_SAMPLE", "trade_count": 0,
                "win_rate_pct": None, "mean_return_pct": None, "median_return_pct": None,
                "profit_factor": None, "max_drawdown_pct_points": None}
        wins = [x for x in vals if x > 0]
        losses = [x for x in vals if x <= 0]
        gross_profit, gross_loss = sum(wins), abs(sum(losses))
        equity = peak = max_drawdown = 0.0
        for value in vals:
            equity += value
            peak = max(peak, equity)
            max_drawdown = min(max_drawdown, equity - peak)
        return {"trade_count": len(vals), "win_rate_pct": round(len(wins) / len(vals) * 100, 2),
            "mean_return_pct": round(statistics.mean(vals), 3), "median_return_pct": round(statistics.median(vals), 3),
            "profit_factor": round(gross_profit / gross_loss, 3) if gross_loss else None,
            "max_drawdown_pct_points": round(max_drawdown, 3)}
    return {"status": "RESEARCH_ONLY", "method": "EMA20_EMA50_RSI14_ATR_1.5R_STOP_3R_TARGET_10_SESSION_MAX",
        "train_chronological": summarize(trades[:split]), "test_chronological": summarize(trades[split:]),
        "trades": trades[-100:], "limitations": [
            "按时间顺序70/30切分，测试段不是独立市场或跨标的验证。",
            "使用日线OHLC近似成交；同一根K线同时触及止损和目标时按止损优先，仍无法模拟滑点、跳空、点差、费用和盘中路径。",
            "样本存在幸存者偏差、历史覆盖偏差；结果不是未来胜率，不得作为已校准概率。"]}

def analog_report(store, now=None):
    per_symbol={}
    for symbol,raw_rows in store["symbols"].items():
        # Research only finalized daily bars; the raw store may contain an in-progress candle.
        rows=completed_session_rows(raw_rows, now=now)
        if len(rows)<60: continue
        current=features(rows,len(rows)-1)
        if current is None: continue
        candidates=[]
        # Historical analogs must have all forward horizons observed before the current as-of date.
        for i in range(20,len(rows)-20):
            f=features(rows,i)
            if f is None: continue
            distances=[]
            for a,b,scale in zip(current,f,[8,15,25,1.5,12]):
                if a is None or b is None: continue
                distances.append(((a-b)/scale)**2)
            if len(distances)<4: continue
            d=math.sqrt(sum(distances)/len(distances))
            if d>2.5: continue
            base=rows[i].get("adjclose") or rows[i].get("close")
            future={}
            for h in HORIZONS:
                target=rows[i+h].get("adjclose") or rows[i+h].get("close")
                future[str(h)]=round((target/base-1)*100,3) if base and target else None
            candidates.append((d,rows[i]["date"],future))
        candidates.sort(key=lambda x:x[0])
        selected=candidates[:30]
        horizons={}
        for h in HORIZONS:
            vals=[x[2][str(h)] for x in selected if x[2].get(str(h)) is not None]
            horizons[str(h)]={
                "n":len(vals),
                "mean_return_pct":round(statistics.mean(vals),3) if vals else None,
                "median_return_pct":round(statistics.median(vals),3) if vals else None,
                "positive_pct":round(sum(v>0 for v in vals)/len(vals)*100,1) if vals else None
            }
        per_symbol[symbol]={
            "backtest":backtest_trend_strategy(rows),
            "as_of_date":rows[-1]["date"],"history_rows":len(rows),
            "current_features":{"return_5d_pct":round(current[0],3),"return_20d_pct":round(current[1],3),
                "annualized_volatility_20d_pct":round(current[2],3),"volume_ratio_20d":round(current[3],3) if current[3] is not None else None,
                "drawdown_from_20d_high_pct":round(current[4],3)},
            "analog_count":len(selected),"analogs": [{"date":x[1],"distance":round(x[0],3),"forward_returns_pct":x[2]} for x in selected[:10]],
            "forward_outcomes":horizons,
            "technical":technical_setup(rows)
        }
    return {
        "schema_version":1,"generated_at":utc_now(),"analysis_type":"historical_analog_research",
        "source":"Yahoo Finance chart public endpoint; best-effort, not exchange-direct",
        "symbol_count":len(per_symbol),"symbols":per_symbol,
        "limitations":[
            "历史相似样本是研究参照，不是预测概率或买卖信号。",
            "当前先覆盖配置中的核心观察标的，不代表全市场历史覆盖。",
            "未到纽约时间17:00的当日K线不参与相似样本和收益统计，以避免未收盘数据污染。",
            "调整收盘价用于收益比较；原始OHLCV另行保留。公司行动事件字段按源返回。",
            "样本受数据源可用性、退市证券缺失和幸存者偏差影响；后续必须补充退市证券与独立样本外检验。",
            "相似度阈值和特征尺度是初始研究参数，必须通过滚动样本外测试校准。"
        ]
    }

def persist_to_github():
    token=os.environ.get("GITHUB_TOKEN")
    repo=os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo: return "SKIPPED_NO_GITHUB_TOKEN"
    raw=STORE.read_bytes()
    if len(raw)>80_000_000: raise ValueError("history store exceeds safe GitHub Contents API limit")
    path="docs/data/history_daily.json.gz"
    url=f"{GITHUB_API}/repos/{repo}/contents/{path}"
    headers={"Authorization":f"Bearer {token}","Accept":"application/vnd.github+json","X-GitHub-Api-Version":"2022-11-28","User-Agent":USER_AGENT}
    req=urllib.request.Request(url,headers=headers)
    sha=None
    try:
        with urllib.request.urlopen(req,timeout=20) as response:
            current=json.loads(response.read().decode("utf-8"))
            sha=current.get("sha")
    except urllib.error.HTTPError as exc:
        if exc.code!=404: raise
    body={"message":"Update rolling daily OHLCV history","content":base64.b64encode(raw).decode("ascii")}
    if sha: body["sha"]=sha
    request=urllib.request.Request(url,data=json.dumps(body).encode(),headers={**headers,"Content-Type":"application/json"},method="PUT")
    with urllib.request.urlopen(request,timeout=60) as response:
        result=json.loads(response.read().decode("utf-8"))
    return result.get("commit",{}).get("sha","COMMITTED")

def main():
    store=load_store()
    symbols=load_symbols()
    ok=[]; errors={}; changed_symbols=0
    def fetch_one(symbol):
        previous_rows=store["symbols"].get(symbol,[])
        rows=fetch_daily(symbol,previous_rows)
        return symbol, previous_rows, rows
    # Bound concurrency to keep Yahoo public endpoints stable while expanding coverage.
    with ThreadPoolExecutor(max_workers=6) as pool:
        futures={pool.submit(fetch_one,symbol):symbol for symbol in symbols}
        for future in as_completed(futures):
            symbol=futures[future]
            try:
                _, previous_rows, rows=future.result()
                if rows != previous_rows:
                    changed_symbols += 1
                store["symbols"][symbol]=rows
                ok.append({"symbol":symbol,"rows":len(rows),"new_rows":max(0,len(rows)-len(previous_rows))})
            except Exception as exc:
                errors[symbol]=f"{type(exc).__name__}: {str(exc)[:160]}"
    # Avoid a repository commit every 30 minutes when daily OHLCV has not changed.
    if changed_symbols:
        store["updated_at"]=utc_now()
        write_store(store)
        commit=persist_to_github()
    else:
        commit="SKIPPED_NO_DATA_CHANGE"
    report=analog_report(store)
    report["collection"]={"requested":len(symbols),"successful":len(ok),"failed":len(errors),
                          "changed_symbols":changed_symbols,"symbols":ok,"errors":errors}
    REPORT.parent.mkdir(parents=True,exist_ok=True)
    REPORT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"history_symbols":len(ok),"failed":len(errors),"rows":sum(x["rows"] for x in ok),
        "new_rows":sum(x["new_rows"] for x in ok),"changed_symbols":changed_symbols,
        "analog_symbols":report["symbol_count"],"persistence":commit,"errors":errors},ensure_ascii=False))
    return 0 if ok else 1

if __name__=="__main__":
    raise SystemExit(main())
