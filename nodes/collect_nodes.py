#!/usr/bin/env python3
"""每日免费节点合集采集（自包含，仅标准库）。

逻辑与节点合集看板（jie-dian-he-ji-kan-ban 的 refreshCollection）保持一致：
  1. 抓 Telegram 频道 t.me/s/jiedian678 最新一页，提取消息里的「订阅链接：」，
     取最新 17 条订阅，用 v2rayN UA 拉取（面板对 v2ray 系 UA 返回 base64
     分享链接列表，对 Clash UA 返回 YAML；统一链接格式便于解析）。
     TG 订阅 tier=50、每源上限 20，只合并入口数最多的 3 个 TG 源。
  2. 合并 4 个 GitHub 聚合源（Pawdroid / ermaozi / free18 / mahdibland，
     tier 与上限见 GITHUB_SOURCES）。
  3. 剔除信息条目（流量/到期/公告等占位名、127.0.0.1/0.0.0.0 服务器），
     按 server:port 去重（保留分数最高者），
     分数 = 来源 tier + 协议分 + 地区分（+3 专线/IPLC/IEPL/中转/倍率），
     按分数贪心选取：总量上限 80、单地区上限 20、单源上限见各源 cap。
  4. 节点统一改名为「国旗地区·协议-序号」，一行一个标准链接，
     base64 编码后写入订阅文件（默认 nodes/subscription.txt）。

安全阀：入选节点少于 MIN_NODES 时报错退出且不写文件，避免源站集体故障时
把上一份可用订阅覆盖成空包；workflow 因此失败、旧订阅保持不变。

用法: python3 nodes/collect_nodes.py [--out nodes/subscription.txt]
"""

import argparse
import base64
import collections
import html
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

MAX_NODES = 80
PER_REGION_CAP = 20
MIN_NODES = 40
TG_CHANNEL_URL = "https://t.me/s/jiedian678"
TG_KEEP_LATEST = 17
TG_MERGE_TOP = 3
TG_TIER = 50
TG_CAP = 20

UA_BROWSER = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
    "Mobile/15E148 Safari/604.1"
)
UA_V2RAY = "v2rayN/6.45"

GITHUB_SOURCES = [
    {
        "id": "pawdroid",
        "name": "Pawdroid/Free-servers",
        "url": "https://raw.githubusercontent.com/Pawdroid/Free-servers/main/sub",
        "tier": 45,
        "cap": 15,
    },
    {
        "id": "ermaozi",
        "name": "ermaozi/get_subscribe",
        "url": "https://raw.githubusercontent.com/ermaozi/get_subscribe/main/subscribe/v2ray.txt",
        "tier": 35,
        "cap": 30,
    },
    {
        "id": "free18",
        "name": "free18/v2ray",
        "url": "https://raw.githubusercontent.com/free18/v2ray/main/v.txt",
        "tier": 33,
        "cap": 25,
    },
    {
        "id": "mahdibland",
        "name": "mahdibland/V2RayAggregator",
        "url": "https://raw.githubusercontent.com/mahdibland/V2RayAggregator/master/Eternity.txt",
        "tier": 20,
        "cap": 12,
    },
]

# 地区识别：国旗 + 中英文关键词，顺序即优先级（与看板一致）。
REGIONS = [
    ("香港", "🇭🇰", 30, r"香港|hong\s?kong|🇭🇰|\bhk\b"),
    ("日本", "🇯🇵", 28, r"日本|japan|tokyo|osaka|东京|大阪|🇯🇵|\bjp\b"),
    ("新加坡", "🇸🇬", 26, r"新加坡|singapore|🇸🇬|\bsg\b"),
    ("台湾", "🇹🇼", 24, r"台湾|台灣|taiwan|台北|🇹🇼|\btw\b"),
    ("韩国", "🇰🇷", 18, r"韩国|韓國|korea|seoul|首尔|🇰🇷|\bkr\b"),
    ("美国", "🇺🇸", 20, r"美国|美國|united states|los angeles|san jose|seattle|new york|洛杉矶|🇺🇸|\busa?\b"),
    ("英国", "🇬🇧", 12, r"英国|英國|united kingdom|london|伦敦|🇬🇧|\buk\b"),
    ("德国", "🇩🇪", 12, r"德国|德國|germany|frankfurt|法兰克福|🇩🇪|\bde\b"),
    ("法国", "🇫🇷", 10, r"法国|法國|france|paris|巴黎|🇫🇷|\bfr\b"),
    ("荷兰", "🇳🇱", 10, r"荷兰|荷蘭|netherlands|amsterdam|🇳🇱|\bnl\b"),
    ("加拿大", "🇨🇦", 10, r"加拿大|canada|toronto|vancouver|🇨🇦|\bca\b"),
    ("澳大利亚", "🇦🇺", 10, r"澳大利亚|澳洲|australia|sydney|悉尼|🇦🇺|\bau\b"),
    ("印度", "🇮🇳", 8, r"印度|india|mumbai|🇮🇳"),
    ("越南", "🇻🇳", 8, r"越南|vietnam|🇻🇳"),
    ("泰国", "🇹🇭", 8, r"泰国|泰國|thailand|bangkok|曼谷|🇹🇭"),
    ("马来西亚", "🇲🇾", 8, r"马来西亚|馬來西亞|malaysia|🇲🇾"),
    ("菲律宾", "🇵🇭", 8, r"菲律宾|菲律賓|philippines|🇵🇭"),
    ("印度尼西亚", "🇮🇩", 8, r"印尼|印度尼西亚|indonesia|jakarta|🇮🇩"),
    ("俄罗斯", "🇷🇺", 8, r"俄罗斯|俄羅斯|russia|moscow|🇷🇺"),
    ("土耳其", "🇹🇷", 8, r"土耳其|turkey|istanbul|🇹🇷"),
    ("巴西", "🇧🇷", 8, r"巴西|brazil|🇧🇷"),
    ("西班牙", "🇪🇸", 8, r"西班牙|spain|madrid|🇪🇸"),
    ("意大利", "🇮🇹", 8, r"意大利|italy|milan|🇮🇹"),
    ("瑞士", "🇨🇭", 8, r"瑞士|switzerland|zurich|🇨🇭"),
    ("瑞典", "🇸🇪", 8, r"瑞典|sweden|stockholm|🇸🇪"),
    ("波兰", "🇵🇱", 8, r"波兰|波蘭|poland|warsaw|🇵🇱"),
    ("芬兰", "🇫🇮", 8, r"芬兰|芬蘭|finland|helsinki|🇫🇮"),
    ("爱尔兰", "🇮🇪", 8, r"爱尔兰|愛爾蘭|ireland|dublin|🇮🇪"),
    ("乌克兰", "🇺🇦", 8, r"乌克兰|烏克蘭|ukraine|kyiv|🇺🇦"),
    ("阿联酋", "🇦🇪", 8, r"阿联酋|迪拜|dubai|🇦🇪"),
    ("南非", "🇿🇦", 8, r"南非|south africa|🇿🇦"),
    ("新西兰", "🇳🇿", 8, r"新西兰|新西蘭|new zealand|🇳🇿"),
    ("智利", "🇨🇱", 8, r"智利|chile|🇨🇱"),
    ("墨西哥", "🇲🇽", 8, r"墨西哥|mexico|🇲🇽"),
    ("阿根廷", "🇦🇷", 8, r"阿根廷|argentina|🇦🇷"),
]
REGIONS_COMPILED = [
    (region, flag, points, re.compile(pattern, re.I))
    for region, flag, points, pattern in REGIONS
]

INFO_NAME_RE = re.compile(
    r"流量|到期|公告|订阅|失效|剩余|官网|频道|群组|客服|续费|购买|"
    r"expire|traffic|剩余流量|已用|重置|套餐|距离下次",
    re.I,
)
LINK_RE = re.compile(r"^(vless|vmess|trojan|ss|hysteria2|hy2|tuic|anytls)://", re.I)
BONUS_RE = re.compile(r"专线|iplc|iepl|中转|倍率", re.I)


def fetch_text(url, user_agent, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        charset = resp.headers.get_content_charset() or "utf-8"
        return resp.status, resp.read().decode(charset, errors="replace")


def b64_decode_text(text):
    clean = re.sub(r"\s+", "", text).replace("-", "+").replace("_", "/")
    clean += "=" * ((4 - len(clean) % 4) % 4)
    return base64.b64decode(clean).decode("utf-8", errors="replace")


def extract_links(subscription_text):
    body = subscription_text.strip()
    if "://" not in body:
        try:
            decoded = b64_decode_text(body)
            if "://" in decoded:
                body = decoded
        except Exception:
            pass
    return [
        line.strip()
        for line in body.splitlines()
        if LINK_RE.match(line.strip())
    ]


def detect_region(name):
    for region, flag, points, pattern in REGIONS_COMPILED:
        if pattern.search(name):
            return region, flag, points
    return "其他", "🌐", 5


def is_info_entry(name, server):
    if not server or server in ("0.0.0.0", "127.0.0.1", "::1"):
        return True
    return bool(INFO_NAME_RE.search(name))


def parse_node(link, source_id, source_name, tier):
    """解析一条分享链接，返回节点 dict；不可用/信息条目返回 None。

    只保留能转成 Clash 配置的节点（凭据齐全、ss 插件为已知类型），
    与看板「统一 YAML 交付、只选可转换节点」的口径一致。
    """
    try:
        if link.lower().startswith("vmess://"):
            payload = link[len("vmess://"):].split("#")[0]
            conf = json.loads(b64_decode_text(payload))
            server = str(conf.get("add") or "")
            port = int(conf.get("port") or 0)
            uuid = str(conf.get("id") or "")
            if not server or not port or not uuid:
                return None
            name = str(conf.get("ps") or "")
            protocol = "VMess"
            proto_points = 16 if str(conf.get("tls") or "") == "tls" else 12
        else:
            url = urllib.parse.urlparse(link)
            scheme = url.scheme.lower()
            server = (url.hostname or "").strip("[]")
            port = url.port or (443 if scheme in ("hysteria2", "hy2") else 0)
            if not server or not port:
                return None
            name = urllib.parse.unquote(url.fragment or "")
            user = urllib.parse.unquote(url.username or "")
            password = urllib.parse.unquote(url.password or "")
            query = dict(urllib.parse.parse_qsl(url.query))
            if scheme == "vless":
                security = (query.get("security") or "").lower()
                reality = security == "reality"
                protocol = "VLESS-Reality" if reality else "VLESS"
                proto_points = 30 if reality else 22 if security == "tls" else 18
                if not user:
                    return None
            elif scheme == "trojan":
                protocol, proto_points = "Trojan", 20
                if not user:
                    return None
            elif scheme == "ss":
                method, ss_password = user, password
                if not ss_password and user:
                    try:
                        decoded = b64_decode_text(user)
                        if ":" in decoded:
                            method, ss_password = decoded.split(":", 1)
                    except Exception:
                        pass
                plugin = query.get("plugin") or ""
                plugin_name = plugin.split(";")[0] if plugin else ""
                if plugin and plugin_name not in (
                    "obfs-local", "simple-obfs", "v2ray-plugin",
                ):
                    return None
                if not method or not ss_password:
                    return None
                protocol, proto_points = "Shadowsocks", 10
            elif scheme in ("hysteria2", "hy2"):
                protocol, proto_points = "Hysteria2", 28
                if not user:
                    return None
            elif scheme == "tuic":
                protocol, proto_points = "TUIC", 24
                if not user:
                    return None
            elif scheme == "anytls":
                protocol, proto_points = "AnyTLS", 26
                if not user:
                    return None
            else:
                return None
    except Exception:
        return None

    if is_info_entry(name, server):
        return None
    region, flag, region_points = detect_region(name)
    score = tier + proto_points + region_points
    if BONUS_RE.search(name):
        score += 3
    return {
        "link": link,
        "protocol": protocol,
        "orig_name": name or f"{server}:{port}",
        "server": server,
        "port": port,
        "source_id": source_id,
        "source_name": source_name,
        "region": region,
        "flag": flag,
        "score": score,
    }


def rename_link(link, new_name):
    if link.lower().startswith("vmess://"):
        try:
            payload = link[len("vmess://"):].split("#")[0]
            conf = json.loads(b64_decode_text(payload))
            conf["ps"] = new_name
            encoded = base64.b64encode(
                json.dumps(conf, ensure_ascii=False).encode("utf-8")
            ).decode("ascii")
            return f"vmess://{encoded}"
        except Exception:
            return link
    base = link.split("#")[0]
    return f"{base}#{urllib.parse.quote(new_name, safe='')}"


def fetch_telegram_subs():
    """频道最新一页里的订阅链接，取最新 TG_KEEP_LATEST 条。"""
    status, text = fetch_text(TG_CHANNEL_URL, UA_BROWSER)
    if status != 200:
        raise RuntimeError(f"Telegram 频道页 HTTP {status}")
    blocks = re.findall(
        r"tgme_widget_message_text[^>]*>([\s\S]*?)</div>", text
    )
    subs, seen = [], set()
    for block in blocks:
        plain = html.unescape(re.sub(r"<[^>]+>", " ", block))
        plain = re.sub(r"\s+", " ", plain)
        match = re.search(r"订阅链接：\s*(https?://\S+)", plain)
        if not match:
            continue
        url = match.group(1).split("#")[0]
        if url in seen:
            continue
        seen.add(url)
        host = urllib.parse.urlparse(url).netloc or url
        subs.append({"url": url, "host": host})
    # 页面顺序旧 -> 新，只保留最新若干条。
    return subs[-TG_KEEP_LATEST:]


def fetch_pool(source_id, source_name, url, tier, cap, timeout=20):
    pool = {
        "id": source_id, "name": source_name, "cap": cap,
        "nodes": [], "status": "failed", "detail": "",
    }
    try:
        status, text = fetch_text(url, UA_V2RAY, timeout=timeout)
        if status != 200:
            raise RuntimeError(f"HTTP {status}")
        nodes = [
            node
            for node in (
                parse_node(link, source_id, source_name, tier)
                for link in extract_links(text)
            )
            if node is not None
        ]
        entrances = len({f"{n['server']}:{n['port']}" for n in nodes})
        pool["nodes"] = nodes
        pool["entrances"] = entrances
        pool["status"] = "ok" if nodes else "empty"
        pool["detail"] = (
            f"{len(nodes)} 节点 / {entrances} 入口"
            if nodes else "只剩失效占位条目，已剔除"
        )
    except Exception as exc:  # 单源失败不拖垮整批
        pool["entrances"] = 0
        pool["detail"] = f"拉取失败：{exc}"
    return pool


def collect():
    pools = []
    reports = []

    # Telegram 订阅：并行拉取，只合并入口数最多的 TG_MERGE_TOP 个源。
    try:
        tg_subs = fetch_telegram_subs()
    except Exception as exc:
        tg_subs = []
        reports.append(f"[tg] 频道页拉取失败：{exc}")
    with ThreadPoolExecutor(max_workers=8) as executor:
        tg_pools = list(executor.map(
            lambda pair: fetch_pool(
                f"tg-{pair[0]}-{pair[1]['host']}",
                f"TG·{pair[1]['host']}",
                pair[1]["url"], TG_TIER, TG_CAP, timeout=15,
            ),
            enumerate(tg_subs),
        ))
    tg_ranked = sorted(
        (p for p in tg_pools if p["nodes"]),
        key=lambda p: (p["entrances"], len(p["nodes"])),
        reverse=True,
    )
    tg_merged_ids = {p["id"] for p in tg_ranked[:TG_MERGE_TOP]}
    for pool in tg_pools:
        merged = pool["id"] in tg_merged_ids
        suffix = "，已合并" if merged else (
            "，未合并（入口较少）" if pool["status"] == "ok" else ""
        )
        reports.append(f"[tg] {pool['name']}: {pool['detail']}{suffix}")
        if merged:
            pools.append(pool)

    # GitHub 聚合源。
    with ThreadPoolExecutor(max_workers=4) as executor:
        github_pools = list(executor.map(
            lambda src: fetch_pool(
                src["id"], src["name"], src["url"], src["tier"], src["cap"]
            ),
            GITHUB_SOURCES,
        ))
    for pool in github_pools:
        reports.append(
            f"[github] {pool['name']}: {pool['detail']}（上限 {pool['cap']}）"
        )
        if pool["nodes"]:
            pools.append(pool)

    # 按 server:port 去重保留最高分，再按分数贪心选取（源/地区上限）。
    by_entrance = {}
    for pool in pools:
        for node in pool["nodes"]:
            key = f"{node['server']}:{node['port']}"
            prev = by_entrance.get(key)
            if prev is None or node["score"] > prev["score"]:
                by_entrance[key] = node
    cap_by_source = {p["id"]: p["cap"] for p in pools}
    used_by_source = collections.Counter()
    used_by_region = collections.Counter()
    selected = []
    for node in sorted(by_entrance.values(), key=lambda n: -n["score"]):
        if len(selected) >= MAX_NODES:
            break
        if used_by_source[node["source_id"]] >= cap_by_source[node["source_id"]]:
            continue
        if used_by_region[node["region"]] >= PER_REGION_CAP:
            continue
        selected.append(node)
        used_by_source[node["source_id"]] += 1
        used_by_region[node["region"]] += 1
    return selected, reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out", default="nodes/subscription.txt",
        help="base64 订阅输出路径（默认 nodes/subscription.txt）",
    )
    args = parser.parse_args()

    selected, reports = collect()
    for line in reports:
        print(line)

    if len(selected) < MIN_NODES:
        print(
            f"ERROR 入选节点仅 {len(selected)} 个（< {MIN_NODES}），"
            "疑似源站集体故障，不写文件、保留上一份订阅",
            file=sys.stderr,
        )
        return 1

    links = []
    for index, node in enumerate(selected, start=1):
        name = f"{node['flag']}{node['region']}·{node['protocol']}-{index:02d}"
        links.append(rename_link(node["link"], name))

    payload = base64.b64encode(("\n".join(links) + "\n").encode("utf-8"))
    with open(args.out, "wb") as fh:
        fh.write(payload + b"\n")

    # 回读校验：解码行数必须与入选数一致，入口去重数等于节点数。
    decoded = base64.b64decode(open(args.out, "rb").read()).decode("utf-8")
    decoded_lines = [line for line in decoded.splitlines() if line.strip()]
    entrances = {f"{n['server']}:{n['port']}" for n in selected}
    assert len(decoded_lines) == len(selected), (
        len(decoded_lines), len(selected))
    assert len(entrances) == len(selected)

    by_source = collections.Counter(n["source_name"] for n in selected)
    by_protocol = collections.Counter(n["protocol"] for n in selected)
    by_region = collections.Counter(n["region"] for n in selected)
    print(f"OK {args.out}: {len(selected)} 节点 / {len(entrances)} 去重入口，"
          f"解码回读 {len(decoded_lines)} 行一致")
    print("来源:", dict(by_source))
    print("协议:", dict(by_protocol))
    print("地区:", dict(by_region))
    return 0


if __name__ == "__main__":
    sys.exit(main())
