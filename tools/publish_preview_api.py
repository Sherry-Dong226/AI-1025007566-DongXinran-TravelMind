"""用 GitHub REST API 更新 gh-pages（在线预览页），并核对 master 内容。

git 直连 github.com 时常被重置，API 却稳定可用，所以预览页走这条路发布。
"""
from __future__ import annotations

import base64
import json
import os
import ssl
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN = os.environ.get("GH_TOK", "").strip()
OWNER, REPO = "Sherry-Dong226", "AI-1025007566-DongXinran-TravelMind"
API = f"https://api.github.com/repos/{OWNER}/{REPO}"

if not TOKEN:
    print("NO_TOKEN")
    sys.exit(2)

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE
HDR = {"Authorization": f"token {TOKEN}", "User-Agent": "dsh", "Accept": "application/vnd.github+json"}


def call(path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data,
                                 headers={**HDR, "Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=60) as r:
            body = r.read()
            return r.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        return e.code, {"message": e.read().decode("utf-8", "replace")[:200]}


def main() -> None:
    # 1) 核对 master 上的样式确实更新了
    st, ref = call("/git/ref/heads/master")
    head = ref["object"]["sha"]
    st, tree = call(f"/git/trees/{head}?recursive=1")
    blobs = {t["path"]: t["sha"] for t in tree.get("tree", []) if t["type"] == "blob"} if st == 200 else {}
    css_sha = blobs.get("web/style.css", "")
    print("master", head[:7], "| style.css", css_sha[:8], "| jade marker:", end=" ")
    if css_sha:
        st2, blob = call(f"/git/blobs/{css_sha}")
        raw = base64.b64decode(blob.get("content", "")).decode("utf-8", "ignore")
        print("--jade" in raw)
    else:
        print("MISSING")

    # 2) 更新 gh-pages：仅替换 index.html
    st, gref = call("/git/ref/heads/gh-pages")
    if st != 200:
        print("gh-pages ref missing", st, gref)
        sys.exit(3)
    ghead = gref["object"]["sha"]
    st, gcommit = call(f"/git/commits/{ghead}")
    gbase = gcommit["tree"]["sha"]

    html = (ROOT / "preview" / "index.html").read_bytes()
    st, blob = call("/git/blobs", "POST",
                    {"content": base64.b64encode(html).decode(), "encoding": "base64"})
    if st not in (200, 201):
        print("blob fail", st, blob)
        sys.exit(4)
    st, ntree = call("/git/trees", "POST", {"base_tree": gbase, "tree": [
        {"path": "index.html", "mode": "100644", "type": "blob", "sha": blob["sha"]}]})
    if st not in (200, 201):
        print("tree fail", st, ntree)
        sys.exit(5)
    st, ncommit = call("/git/commits", "POST",
                       {"message": "pages: 界面重做 v2", "tree": ntree["sha"], "parents": [ghead]})
    if st not in (200, 201):
        print("commit fail", st, ncommit)
        sys.exit(6)
    st, upd = call("/git/refs/heads/gh-pages", "PATCH", {"sha": ncommit["sha"], "force": False})
    print("gh-pages", st, ncommit["sha"][:7], "bytes", len(html))


if __name__ == "__main__":
    main()
