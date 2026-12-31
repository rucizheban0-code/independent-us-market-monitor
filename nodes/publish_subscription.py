#!/usr/bin/env python3
"""把本地生成的订阅文件经 GitHub REST API 提交到 main 的固定路径。

为什么不用 git push：本仓库使用 SHA-256 Git 对象格式，GitHub 托管 runner
的 git 客户端按 SHA-1 工作，actions/checkout / git push 不可用（现有
monitor.yml 因此改走 tarball 下载源码、从不回写仓库）。Contents API 不受
对象格式影响，Muse 连接器此前正是用同一 API 写 nodes/subscription.txt。

凭据只用 workflow 注入的 GITHUB_TOKEN（permissions: contents: write），
不落盘、不打印。内容与远端一致时跳过提交；409 冲突时重取 sha 再试一次。

环境变量: GITHUB_TOKEN（必填）, GITHUB_REPOSITORY（owner/repo，必填）
用法: python3 nodes/publish_subscription.py [--file nodes/subscription.txt]
      [--path nodes/subscription.txt] [--branch main]
"""

import argparse
import base64
import datetime
import json
import os
import sys
import urllib.error
import urllib.request

API_BASE = "https://api.github.com"


def api(method, path, token, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        f"{API_BASE}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "nodes-subscription-workflow",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(body)
        except json.JSONDecodeError:
            return exc.code, {"message": body[:300]}


def hkt_today():
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz).strftime("%Y-%m-%d")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", default="nodes/subscription.txt")
    parser.add_argument("--path", default="nodes/subscription.txt")
    parser.add_argument("--branch", default="main")
    args = parser.parse_args()

    token = os.environ.get("GITHUB_TOKEN", "")
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not token or not repo:
        print("ERROR 缺 GITHUB_TOKEN / GITHUB_REPOSITORY 环境变量",
              file=sys.stderr)
        return 1

    local = open(args.file, "rb").read()
    if not local.strip():
        print(f"ERROR {args.file} 为空，拒绝提交", file=sys.stderr)
        return 1
    content_b64 = base64.b64encode(local).decode("ascii")
    contents_path = f"/repos/{repo}/contents/{args.path}"

    for attempt in (1, 2):
        status, existing = api(
            "GET", f"{contents_path}?ref={args.branch}", token)
        sha = None
        if status == 200:
            sha = existing.get("sha")
            remote = base64.b64decode(existing.get("content") or "")
            if remote == local:
                print(f"OK {args.path} 与远端一致（{len(local)} 字节），跳过提交")
                return 0
        elif status != 404:
            print(f"ERROR 读取远端 {args.path} 失败 HTTP {status}: "
                  f"{existing.get('message')}", file=sys.stderr)
            return 1

        payload = {
            "message": f"update node subscription {hkt_today()}",
            "content": content_b64,
            "branch": args.branch,
        }
        if sha:
            payload["sha"] = sha
        status, result = api("PUT", contents_path, token, payload)
        if status in (200, 201):
            commit = (result.get("commit") or {}).get("sha", "")[:12]
            print(f"OK 已提交 {args.path}（{len(local)} 字节，"
                  f"commit {commit}，branch {args.branch}）")
            return 0
        if status == 409 and attempt == 1:
            print("远端刚被更新（409），重取 sha 后重试")
            continue
        print(f"ERROR 提交 {args.path} 失败 HTTP {status}: "
              f"{result.get('message')}", file=sys.stderr)
        return 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
