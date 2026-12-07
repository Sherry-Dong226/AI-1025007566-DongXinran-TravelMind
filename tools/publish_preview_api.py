"""把预览页（含 12 张城市图）发布到 gh-pages，走 GitHub REST API。

git 直连 github.com 这几个小时一直不稳，API 反而稳定；
所以预览页用「建 blob → 拼 tree → 建 commit → 挪引用」的方式发布。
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
        with urllib.request.urlopen(req, context=ctx, timeout=90) as r:
            body = r.read()
            return r.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        return e.code, {"message": e.read().decode("utf-8", "replace")[:300]}


def main() -> None:
    # 整个 preview/ 目录都发布：index.html + img/ + app/（浏览器版）
    base = ROOT / "preview"
    files: list[tuple[str, Path]] = []
    for p in sorted(base.rglob("*")):
        if p.is_file():
            files.append((p.relative_to(base).as_posix(), p))
    print("files:", len(files))

    entries = []
    for rel, path in files:
        st, blob = call("/git/blobs", "POST",
                        {"content": base64.b64encode(path.read_bytes()).decode(), "encoding": "base64"})
        if st not in (200, 201):
            print("blob fail", rel, st, blob)
            sys.exit(3)
        entries.append({"path": rel, "mode": "100644", "type": "blob", "sha": blob["sha"]})

    st, ref = call("/git/ref/heads/gh-pages")
    if st != 200:
        print("gh-pages missing", st, ref)
        sys.exit(4)
    head = ref["object"]["sha"]
    st, commit = call(f"/git/commits/{head}")
    base = commit["tree"]["sha"]

    # 不基于旧 tree：整棵替换，这样删掉的文件（例如早期的 /app/）会真正从分支上消失
    st, tree = call("/git/trees", "POST", {"tree": entries})
    if st not in (200, 201):
        print("tree fail", st, tree)
        sys.exit(5)
    st, new = call("/git/commits", "POST",
                   {"message": "pages: 深色主题 + 12 城城市墙", "tree": tree["sha"], "parents": [head]})
    if st not in (200, 201):
        print("commit fail", st, new)
        sys.exit(6)
    st, upd = call("/git/refs/heads/gh-pages", "PATCH", {"sha": new["sha"], "force": False})
    print("gh-pages", st, new["sha"][:7])


if __name__ == "__main__":
    main()
