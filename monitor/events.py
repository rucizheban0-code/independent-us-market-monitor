#!/usr/bin/env python3
"""Multi-source public news, SEC filing and macro event collector."""
from __future__ import annotations
import json, re, time, urllib.parse, urllib.request, urllib.error, xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
ANALYSIS=ROOT/"docs"/"data"/"analysis.json"
MARKET=ROOT/"docs"/"data"/"market.json"
OUTPUT=ROOT/"docs"/"data"/"events.json"
UA="independent-us-market-monitor/1.0 contact=public-data-monitor"
GDELT="https://api.gdeltproject.org/api/v2/doc/doc"
SEC_TICKERS="https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS="https://data.sec.gov/submissions/CIK{cik}.json"
GOOGLE_RSS="https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
PUBLISHER_FEEDS={
 "CNBC":"https://www.cnbc.com/id/100003114/device/rss/rss.html",
 "MarketWatch":"https://feeds.marketwatch.com/marketwatch/topstories/",
}
OFFICIAL_FEEDS={
 "Federal Reserve":"https://www.federalreserve.gov/feeds/press_all.xml",
 "BLS CPI":"https://www.bls.gov/feed/cpi.rss",
 "BLS Employment":"https://www.bls.gov/feed/empsit.rss",
 "BLS PPI":"https://www.bls.gov/feed/ppi.rss",
 "BEA":"https://apps.bea.gov/rss/rss.xml",
 "SEC Press Releases":"https://www.sec.gov/news/pressreleases.rss",
 "EIA":"https://www.eia.gov/rss/todayinenergy.xml",
}
MACRO_QUERY='("Federal Reserve" OR inflation OR CPI OR PCE OR "Treasury yield" OR tariff OR payroll OR "jobs report")'
EVENT_TERMS=("earnings","quarterly results","guidance","forecast","sec investigation","sec probe","offering","dilution","merger","acquisition","downgrade","upgrade","recall","lawsuit","layoffs","bankruptcy","dividend","contract win","data breach","8-k","10-q","10-k")
MACRO_TERMS=("federal reserve","fed rate","inflation","cpi","pce","jobs report","payroll","treasury yield","government shutdown","tariff","recession","geopolitical","oil supply")

def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")

def request_bytes(url, timeout=18, retries=2):
    last=None
    for attempt in range(retries+1):
        try:
            req=urllib.request.Request(url,headers={"User-Agent":UA,"Accept":"application/json, application/rss+xml, application/xml, text/xml, */*"})
            with urllib.request.urlopen(req,timeout=timeout) as response:
                return response.read()
        except Exception as exc:
            last=exc
            if attempt<retries: time.sleep(0.8*(attempt+1))
    raise last

def fetch_gdelt(query):
    params=urllib.parse.urlencode({"query":query,"mode":"ArtList","format":"json","maxrecords":30,"sort":"HybridRel"})
    data=json.loads(request_bytes(GDELT+"?"+params).decode("utf-8"))
    return [normalize_doc(x,"GDELT") for x in data.get("articles",[])]

def parse_rss(payload, source):
    root=ET.fromstring(payload)
    rows=[]
    for item in root.findall(".//item"):
        title=(item.findtext("title") or "").strip()
        link=(item.findtext("link") or "").strip()
        pub=(item.findtext("pubDate") or "").strip()
        if title and link:
            rows.append(normalize_doc({"title":title,"url":link,"published_at":pub},source))
    # Atom feeds
    ns={"a":"http://www.w3.org/2005/Atom"}
    for item in root.findall(".//a:entry",ns):
        title=(item.findtext("a:title",default="",namespaces=ns) or "").strip()
        link_node=item.find("a:link",ns)
        link=link_node.get("href","") if link_node is not None else ""
        pub=item.findtext("a:published",default="",namespaces=ns) or item.findtext("a:updated",default="",namespaces=ns)
        if title and link: rows.append(normalize_doc({"title":title,"url":link,"published_at":pub},source))
    return rows

def normalize_date(value):
    if not value: return None
    try:
        dt=datetime.fromisoformat(str(value).replace("Z","+00:00"))
    except ValueError:
        try: dt=parsedate_to_datetime(str(value))
        except Exception: return str(value)
    if dt.tzinfo is None: dt=dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00","Z")

def classify(text):
    low=text.lower()
    return sorted({term for term in EVENT_TERMS+MACRO_TERMS if term in low})

def normalize_doc(doc, source):
    title=str(doc.get("title") or "").strip()
    url=str(doc.get("url") or doc.get("link") or "").strip()
    domain=str(doc.get("domain") or (urllib.parse.urlparse(url).netloc if url else source)).lower()
    published=doc.get("published_at") or doc.get("seendate") or doc.get("pubDate")
    return {"title":title,"url":url,"domain":domain,"published_at":normalize_date(published),
            "source":source,"tags":classify(title)}

def load_sec_tickers():
    raw=json.loads(request_bytes(SEC_TICKERS,timeout=25).decode("utf-8"))
    return {str(row.get("ticker","")).upper():str(row.get("cik_str","")).zfill(10)
            for row in raw.values() if row.get("ticker") and row.get("cik_str")}

def fetch_sec_filings(symbol,cik):
    data=json.loads(request_bytes(SEC_SUBMISSIONS.format(cik=cik),timeout=20).decode("utf-8"))
    recent=(data.get("filings",{}).get("recent") or {})
    forms=recent.get("form",[]); dates=recent.get("filingDate",[]); accession=recent.get("accessionNumber",[]); primary=recent.get("primaryDocument",[])
    company=data.get("name") or symbol
    rows=[]
    for i,form in enumerate(forms[:30]):
        if form not in {"8-K","10-Q","10-K","S-1","S-3","424B2","424B5","4","13D","13G"}: continue
        if i>=len(dates) or i>=len(accession): continue
        acc=accession[i].replace("-","")
        doc=primary[i] if i<len(primary) else ""
        url=f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/{doc}" if doc else f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc}/"
        rows.append(normalize_doc({"title":f"{company}: SEC filing {form} ({dates[i]})","url":url,"published_at":dates[i]}, "SEC EDGAR"))
    return rows

def main():
    if not ANALYSIS.exists(): raise FileNotFoundError("analysis.json not found; run market analysis first")
    analysis=json.loads(ANALYSIS.read_text(encoding="utf-8"))
    candidates=analysis.get("trade_decisions",{}).get("candidates",[])
    symbols=list(dict.fromkeys(str(x.get("symbol","")).upper() for x in candidates if x.get("symbol")))[:18]
    if not symbols:
        symbols=[str(x.get("symbol","")).upper() for x in analysis.get("benchmarks",[]) if x.get("symbol")][:8]
    results={s:[] for s in symbols}; source_status={}; errors={}; macro_docs=[]
    # Publisher feeds: only explicit ticker mentions are associated with a symbol.
    for source,url in PUBLISHER_FEEDS.items():
        try:
            docs=parse_rss(request_bytes(url,timeout=20),source)
            source_status[source]={"status":"OK","items":len(docs)}
            for symbol in symbols:
                results[symbol].extend([d for d in docs if re.search(r"(?<![A-Z0-9])"+re.escape(symbol)+r"(?![A-Z0-9])",d["title"],re.I)])
        except Exception as exc:
            source_status[source]={"status":"ERROR","items":0}; errors[source]=f"{type(exc).__name__}: {str(exc)[:160]}"
    # Official macro/regulatory feeds run independently from the candidate ticker list.
    for source,url in OFFICIAL_FEEDS.items():
        try:
            docs=parse_rss(request_bytes(url,timeout=20),source)
            source_status[source]={"status":"OK","items":len(docs)}
            macro_docs.extend(docs)
            for symbol in symbols:
                results[symbol].extend([d for d in docs if re.search(r"(?<![A-Z0-9])"+re.escape(symbol)+r"(?![A-Z0-9])",d["title"],re.I)])
        except Exception as exc:
            source_status[source]={"status":"ERROR","items":0}; errors[source]=f"{type(exc).__name__}: {str(exc)[:160]}"
    # Google News RSS: symbol-specific searches plus a macro query.
    def google_one(symbol):
        query=urllib.parse.quote(f'"{symbol}" stock')
        return symbol,parse_rss(request_bytes(GOOGLE_RSS.format(query=query),timeout=20),"Google News")
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures={pool.submit(google_one,s):s for s in symbols}
        for future in as_completed(futures):
            symbol=futures[future]
            try:
                _,docs=future.result(); results[symbol].extend(docs)
            except Exception as exc: errors["Google News:"+symbol]=f"{type(exc).__name__}: {str(exc)[:140]}"
    try:
        google_macro_docs=parse_rss(request_bytes(GOOGLE_RSS.format(query=urllib.parse.quote(MACRO_QUERY)),timeout=20),"Google News")
        macro_docs.extend(google_macro_docs)
        source_status["Google News"]={"status":"OK","items":sum(len(v) for v in results.values())+len(google_macro_docs)}
    except Exception as exc:
        # Keep official Fed/BLS/BEA/SEC/EIA headlines already collected above.
        # A failed Google macro query must not erase successful independent feeds.
        errors["Google News:MACRO"]=f"{type(exc).__name__}: {str(exc)[:140]}"
        source_status["Google News"]={"status":"PARTIAL" if any(results.values()) or macro_docs else "ERROR",
            "items":sum(len(v) for v in results.values())+len(macro_docs)}
    # GDELT remains a secondary discovery source, with bounded concurrency and retries.
    def gdelt_one(symbol): return symbol,fetch_gdelt('"'+symbol+'"')
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures={pool.submit(gdelt_one,s):s for s in symbols}
        for future in as_completed(futures):
            symbol=futures[future]
            try: _,docs=future.result(); results[symbol].extend(docs)
            except Exception as exc: errors["GDELT:"+symbol]=f"{type(exc).__name__}: {str(exc)[:140]}"
    try:
        gdelt_macro=fetch_gdelt(MACRO_QUERY); macro_docs.extend(gdelt_macro)
        source_status["GDELT"]={"status":"OK","items":sum(1 for v in results.values() for d in v if d["source"]=="GDELT")+len(gdelt_macro)}
    except Exception as exc:
        errors["GDELT:MACRO"]=f"{type(exc).__name__}: {str(exc)[:140]}"; source_status["GDELT"]={"status":"ERROR","items":0}
    # SEC official filings are independently collected from the SEC company ticker map.
    sec_count=0
    try:
        ticker_map=load_sec_tickers()
        def sec_one(symbol):
            cik=ticker_map.get(symbol)
            return symbol,fetch_sec_filings(symbol,cik) if cik else []
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures={pool.submit(sec_one,s):s for s in symbols}
            for future in as_completed(futures):
                symbol=futures[future]
                try: _,docs=future.result(); results[symbol].extend(docs); sec_count+=len(docs)
                except Exception as exc: errors["SEC:"+symbol]=f"{type(exc).__name__}: {str(exc)[:140]}"
        source_status["SEC EDGAR"]={"status":"OK","items":sec_count,"symbols_mapped":sum(1 for s in symbols if s in ticker_map)}
    except Exception as exc:
        source_status["SEC EDGAR"]={"status":"ERROR","items":0}; errors["SEC EDGAR"]=f"{type(exc).__name__}: {str(exc)[:160]}"
    # Stable deduplication by canonical URL, retaining source attribution.
    for symbol,docs in results.items():
        unique={}
        for doc in docs:
            key=doc["url"] or (doc["source"]+"|"+doc["title"])
            if key and key not in unique: unique[key]=doc
        results[symbol]=sorted(unique.values(),key=lambda x:x.get("published_at") or "",reverse=True)[:20]
    macro_unique={d["url"] or d["title"]:d for d in macro_docs if d.get("title")}
    macro_docs=sorted(macro_unique.values(),key=lambda x:x.get("published_at") or "",reverse=True)[:40]
    successful=sum(1 for docs in results.values() if docs)
    source_status["CNBC/MarketWatch"]={"status":"OK" if any(source_status.get(x,{}).get("status")=="OK" for x in PUBLISHER_FEEDS) else "ERROR",
        "items":sum(1 for docs in results.values() for d in docs if d["source"] in PUBLISHER_FEEDS)}
    report={"schema_version":2,"generated_at":utc_now(),
        "source":"SEC EDGAR + Fed/BLS/BEA/SEC/EIA official RSS + Google News RSS + CNBC/MarketWatch RSS + GDELT",
        "coverage":{"requested_symbols":len(symbols),"successful_symbols":successful,"failed_symbols":max(0,len(symbols)-successful),
                    "symbol_headlines":sum(len(v) for v in results.values()),"macro_headlines":len(macro_docs)},
        "source_status":source_status,"symbols":results,"macro_headlines":macro_docs,"errors":errors,
        "limitations":["新闻搜索只覆盖当轮最多18只交易候选；不是全市场逐证券新闻扫描。",
        "Google News、媒体RSS与GDELT为发现渠道；标题和关联代码可能有歧义，需核验原文。",
        "SEC EDGAR为官方申报记录；官方机构RSS覆盖宏观与监管公告，公司IR仍需逐家公司补充。",
        "媒体RSS是否持续可用取决于发布方公开端点，错误会单独记录；无新闻不代表无事件。",
        "新闻事件只作为风险与背景上下文，不单独触发买卖；本报告不输出未经验证的情绪概率。"]}
    OUTPUT.parent.mkdir(parents=True,exist_ok=True)
    OUTPUT.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print(json.dumps({"requested_symbols":len(symbols),"successful_symbols":successful,
        "symbol_headlines":report["coverage"]["symbol_headlines"],"macro_headlines":len(macro_docs),
        "sources":source_status,"errors":len(errors)},ensure_ascii=False))
    return 0

if __name__=="__main__": raise SystemExit(main())
