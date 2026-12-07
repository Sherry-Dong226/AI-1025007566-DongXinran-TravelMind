"""在 git 直连不通时，用 GitHub REST API 把本地提交推上去。

原理：先读远端 HEAD 的 tree，再把本地改动的文件逐个传成 blob，拼一棵新 tree，
基于远端 HEAD 建 commit，最后把 master 指针挪过去。
这样远端历史和本地提交内容一致（哈希会不同，因为提交时间/作者元数据不同，
所以脚本最后会把本地分支指到远端新提交上，避免出现分叉）。
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN = os.environ.get("GH_TOK", "").strip()
OWNER, REPO = "Sherry-Dong226", "AI-1025007566-DongXinran-TravelMind"
API = f"https://api.github.com/repos/{OWNER}/{REPO}"
GIT = r"C:\Users\ASUS\AppData\Local\GitHubDesktop\app-3.6.11\resources\app\git\cmd\git.exe"

if not TOKEN:
    print("NO_TOKEN")
    sys.exit(2)

import ssl
ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE
HDR = {"Authorization": f"token {TOKEN}", "User-Agent": "dsh", "Accept": "application/vnd.github+json"}


def call(path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API + path, data=data, headers={**HDR, "Content-Type": "application/json"},
                                 method=method)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=60) as r:
            body = r.read()
            return r.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        return e.code, {"message": e.read().decode("utf-8", "replace")[:200]}


def git(*args: str) -> str:
    return subprocess.run([GIT, *args], cwd=str(ROOT), capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout.strip()


def main() -> None:
    msg_file = Path(r"C:\Users\ASUS\Documents\deepseek-harness\default-workspace\_commit_msg.txt")
    message = msg_file.read_text(encoding="utf-8").strip() if msg_file.exists() else "chore: sync"

    st, ref = call("/git/ref/heads/master")
    if st != 200:
        print("READ_REF_FAIL", st, ref)
        sys.exit(3)
    remote_head = ref["object"]["sha"]
    st, commit = call(f"/git/commits/{remote_head}")
    base_tree = commit["tree"]["sha"]
    print("remote head", remote_head[:7])

    # 不能拿远端提交做 git diff（本地可能没有这个对象），
    # 改成"逐个文件比 blob 哈希"：git hash-object 的 sha 与 GitHub 的 blob sha 同一套算法。
    st, rtree = call(f"/git/trees/{base_tree}?recursive=1")
    remote_blobs = {t["path"]: t["sha"] for t in rtree.get("tree", []) if t["type"] == "blob"}
    local_files = [p for p in git("ls-files").splitlines() if p.strip()]
    changed = []
    for rel in local_files:
        f = ROOT / rel
        if not f.exists():
            continue
        local_sha = git("hash-object", str(f))
        if remote_blobs.get(rel.replace("\\", "/")) != local_sha:
            changed.append(rel)
    if not changed:
        print("no changes")
        return
    print("changed:", len(changed))

    entries = []
    for rel in changed:
        f = ROOT / rel
        if not f.exists():
            print("skip missing", rel)
            continue
        blob = call("/git/blobs", "POST",
                    {"content": base64.b64encode(f.read_bytes()).decode(), "encoding": "base64"})
        if blob[0] not in (200, 201):
            print("blob fail", rel, blob)
            sys.exit(4)
        entries.append({"path": rel.replace("\\", "/"), "mode": "100644",
                        "type": "blob", "sha": blob[1]["sha"]})

    st, tree = call("/git/trees", "POST", {"base_tree": base_tree, "tree": entries})
    if st not in (200, 201):
        print("tree fail", st, tree)
        sys.exit(5)

    st, new_commit = call("/git/commits", "POST",
                          {"message": message, "tree": tree["sha"], "parents": [remote_head]})
    if st not in (200, 201):
        print("commit fail", st, new_commit)
        sys.exit(6)

    st, upd = call("/git/refs/heads/master", "PATCH", {"sha": new_commit["sha"], "force": False})
    print("ref update", st, new_commit["sha"][:7])
    if st != 200:
        print(upd)
        sys.exit(7)

    # 本地指到远端新提交，避免分叉（tree 完全一致，不会丢内容）
    subprocess.run([GIT, "update-ref", "refs/heads/master", new_commit["sha"]], cwd=str(ROOT))
    print("local master ->", new_commit["sha"][:7])
    print("REMOTE_HEAD", new_commit["sha"])


if __name__ == "__main__":
    main()
