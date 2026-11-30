"""在用户自己的 GitHub 账号下创建一个**新**仓库（不触碰任何已有仓库）。

- 令牌只从环境变量 GH_TOK 读取，任何情况下都不打印；
- 仓库已存在则直接复用，不会删除或改写别的仓库；
- 默认 private（报告含姓名学号，公开需本人确认）。
"""
from __future__ import annotations

import json
import os
import ssl
import sys
import urllib.error
import urllib.request

NAME = "AI-1025007566-DongXinran-TravelMind"
DESC = ("行知 TravelMind：多约束旅游规划智能体（人工智能原理与应用课程大作业，"
        "董馨然 1025007566）")
TOKEN = os.environ.get("GH_TOK", "").strip()

if not TOKEN:
    print("NO_TOKEN")
    sys.exit(2)

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE
HDR = {"Authorization": f"token {TOKEN}", "User-Agent": "dsh-agent",
       "Accept": "application/vnd.github+json", "Content-Type": "application/json"}


def call(url: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode() if payload else None
    req = urllib.request.Request(url, data=data, headers=HDR, method=method)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, {"message": body[:300]}


status, me = call("https://api.github.com/user")
if status != 200:
    print("AUTH_FAIL", status, me.get("message", "")[:120])
    sys.exit(3)
login = me["login"]
print("account:", login, "| scope:", me.get("plan", {}).get("name", ""))

# 1) 是否已存在同名仓库（只读检查）
status, repo = call(f"https://api.github.com/repos/{login}/{NAME}")
if status == 200:
    print("EXISTS", repo["html_url"], "private=", repo["private"])
    sys.exit(0)

# 2) 创建新仓库（私有）
status, repo = call("https://api.github.com/user/repos", "POST", {
    "name": NAME,
    "description": DESC,
    "private": True,
    "has_issues": True,
    "has_wiki": False,
    "auto_init": False,
})
if status not in (200, 201):
    print("CREATE_FAIL", status, str(repo.get("message", ""))[:200])
    sys.exit(4)
print("CREATED", repo["html_url"], "private=", repo["private"], "ssh=", repo["ssh_url"])
