#!/usr/bin/env python3
"""Best-effort public news context for shortlisted US market symbols."""
from __future__ import annotations
import json, re, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
ANALYSIS=ROOT/"docs"/"data"/"analysis.json"
MARKET=ROOT/"docs"/"data"/"market.json"
OUTPUT=ROOT/"docs"/"data"/"events.json"
API="https://api.gdeltproject.org/api/v2/doc/doc"
UA="Mozilla/5.0 independent-us-market-monitor/0.5"
MACRO_TERMS=("federal reserve","fed rate","inflation","cpi","pce","jobs report","payroll",
 "treasury yield","government shutdown","tariff","recession","geopolitical","oil supply")
EVENT_TERMS=("earnings","quarterly results","guidance","forecast","sec investigation","sec probe",
 "offering","dilution","merger","acquisition","downgrade","upgrade","recall","lawsuit",
 "layoffs","bankruptcy","dividend","contract win","data breach")

def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")

def fetch(query):
    params=urllib.parse.urlencode({"query":query,"mode":"ArtList","format":"json","maxrecords":30,"sort":"HybridRel"})
    req=urllib.request.Request(API+"?"+params,headers={"User-Agent":UA})
    with urllib.request.urlopen(req,timeout=18) as response:
        data=json.loads(response.read().decode("utf-8"))
    return data.get("articles",[])

def classify(text):
    low=text.lower()
    return sorted({term for term in EVENT_TERMS+MACRO_TERMS if term in low})

def main():
    if not ANALYSIS.exists():
        raise FileNotFoundError("analysis.json not found; run market analysis first")
    analysis=json.loads(ANALYSIS.read_text(encoding="utf-8"))
    market=json.loads(MARKET.read_text(encoding="utf-8")) if MARKET.exists() else {"quotes": []}
    quotes={q.get("symbol"):q for q in market.get("quotes",[]) if q.get("symbol")}
    candidates=analysis.get("trade_decisions",{}).get("candidates",[])
    symbols=[]
    for row in candidates:
        symbol=row.get("symbol")
        if symbol and symbol not in symbols: symbols.append(symbol)
    if not symbols:
        symbols=[x.get("symbol") for x in analysis.get("benchmarks",[]) if x.get("symbol")][:8]
    symbols=symbols[:18]
    results={}; errors={}
    def one(symbol):
        query='"'+symbol+'"'
        return symbol,fetch(query)
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures={pool.submit(one,s):s for s in symbols}
        for future in as_completed(futures):
            symbol=futures[future]
            try:
                _,docs=future.result(); matched=[]
                for doc in docs:
                    title=doc.get("title") or ""; domain=doc.get("domain") or ""
                    tags=classify(title)
                    matched.append({"title":title,"url":doc.get("url"),"domain":domain,
                        "published_at":doc.get("seendate"),"tags":tags})
                results[symbol]=matched[:15]
            except Exception as exc: errors[symbol]=f"{type(exc).__name__}: {str(exc)[:140]}"
    try:
        macro=fetch('"Federal Reserve" OR inflation OR CPI OR PCE OR "Treasury yield" OR tariff')
        macro_docs=[{"title":d.get("title"),"url":d.get("url"),"domain":d.get("domain"),
            "published_at":d.get("seendate"),"tags":classify(d.get("title") or "")} for d in macro]
    except Exception as exc:
        macro_docs=[]; errors["MACRO"]=f"{type(exc).__name__}: {str(exc)[:140]}"
    report={"schema_version":1,"generated_at":utc_now(),"source":"GDELT public news index; best-effort headlines",
        "coverage":{"requested_symbols":len(symbols),"successful_symbols":len(results),"failed_symbols":len(errors)},
        "symbols":results,"macro_headlines":macro_docs[:30],"errors":errors,
        "limitations":["新闻搜索按证券代码匹配，代码可能有歧义或漏报；标题标签仅用于提示，不代表情绪或事实核验。",
        "GDELT索引存在延迟、重复、地区和语言覆盖偏差；无新闻不代表无事件。",
        "财报日期和公司公告尚未与官方SEC filing/IR日历逐项核验；事件模块不得单独触发买卖。"]}
    OUTPUT.parent.mkdir(parents=True,exist_ok=True)
    OUTPUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"news_symbols":len(results),"failed":len(errors),"macro_headlines":len(macro_docs)},ensure_ascii=False))
    return 0

if __name__=="__main__": raise SystemExit(main())
