"""把仓库转公开，并用 gh-pages 分支发布离线预览页。

做的事：
1. PATCH /repos/{owner}/{repo}  -> private=false
2. 用 Git Data API 建一个**独立提交**（无父提交）的 gh-pages 分支，
   里面只有 index.html（内容 = preview/index.html）；
3. POST /repos/{owner}/{repo}/pages -> 用 gh-pages 分支发布；
4. 轮询 pages 状态，打印最终网址。

只读 GH_TOK 环境变量，全程不打印 token。
"""
from __future__ import annotations

import base64
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN = os.environ.get("GH_TOK", "").strip()
OWNER = "Sherry-Dong226"
REPO = "AI-1025007566-DongXinran-TravelMind"
API = "https://api.github.com"

if not TOKEN:
    print("NO_TOKEN")
    sys.exit(2)

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE
HDR = {"Authorization": f"token {TOKEN}", "User-Agent": "dsh-agent",
       "Accept": "application/vnd.github+json", "Content-Type": "application/json"}


def call(path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(f"{API}{path}", data=data, headers=HDR, method=method)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=60) as r:
            body = r.read()
            return r.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(body)
        except Exception:
            return e.code, {"message": body[:300]}


def main() -> None:
    # 1) 转公开
    st, repo = call(f"/repos/{OWNER}/{REPO}")
    if st != 200:
        print("REPO_READ_FAIL", st, repo.get("message"))
        sys.exit(3)
    if repo.get("private"):
        st, r2 = call(f"/repos/{OWNER}/{REPO}", "PATCH", {"private": False})
        print("visibility ->", "public" if st == 200 else f"FAIL {st} {r2.get('message')}")
    else:
        print("visibility -> already public")

    # 2) gh-pages：独立提交，只放 index.html
    html = (ROOT / "preview" / "index.html").read_bytes()
    st, blob = call(f"/repos/{OWNER}/{REPO}/git/blobs", "POST",
                    {"content": base64.b64encode(html).decode(), "encoding": "base64"})
    if st not in (200, 201):
        print("BLOB_FAIL", st, blob.get("message"))
        sys.exit(4)
    st, tree = call(f"/repos/{OWNER}/{REPO}/git/trees", "POST",
                    {"tree": [{"path": "index.html", "mode": "100644",
                               "type": "blob", "sha": blob["sha"]}]})
    if st not in (200, 201):
        print("TREE_FAIL", st, tree.get("message"))
        sys.exit(5)
    st, commit = call(f"/repos/{OWNER}/{REPO}/git/commits", "POST",
                      {"message": "pages: 发布离线预览页", "tree": tree["sha"], "parents": []})
    if st not in (200, 201):
        print("COMMIT_FAIL", st, commit.get("message"))
        sys.exit(6)

    # 分支已存在则强制更新，否则新建
    st, ref = call(f"/repos/{OWNER}/{REPO}/git/ref/heads/gh-pages")
    if st == 200:
        st, r3 = call(f"/repos/{OWNER}/{REPO}/git/refs/heads/gh-pages", "PATCH",
                      {"sha": commit["sha"], "force": True})
        print("branch -> updated", st)
    else:
        st, r3 = call(f"/repos/{OWNER}/{REPO}/git/refs", "POST",
                      {"ref": "refs/heads/gh-pages", "sha": commit["sha"]})
        print("branch -> created", st)

    # 3) 开 Pages
    st, pages = call(f"/repos/{OWNER}/{REPO}/pages")
    if st == 404:
        st, pages = call(f"/repos/{OWNER}/{REPO}/pages", "POST",
                         {"source": {"branch": "gh-pages", "path": "/"}})
        print("pages -> created", st, pages.get("html_url", ""))
    elif st == 200:
        st, pages = call(f"/repos/{OWNER}/{REPO}/pages", "PUT",
                         {"source": {"branch": "gh-pages", "path": "/"}})
        print("pages -> updated", st, pages.get("html_url", ""))
    else:
        print("pages -> FAIL", st, pages.get("message"))

    # 4) 等构建
    url = f"https://{OWNER.lower()}.github.io/{REPO}/"
    for i in range(12):
        st, info = call(f"/repos/{OWNER}/{REPO}/pages")
        status = info.get("status") if isinstance(info, dict) else "?"
        print(f"  poll {i + 1}: status={status} url={info.get('html_url', url)}")
        if status == "built":
            break
        time.sleep(10)
    print("PAGES_URL", url)


if __name__ == "__main__":
    main()
