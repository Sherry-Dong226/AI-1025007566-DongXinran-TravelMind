"""把 LLM / 高德 的配置写进 Render 服务并触发重新部署。

只从环境变量读密钥，不落盘、不打印明文：
    set RENDER_API_KEY=rnd_xxx
    set DEEPSEEK_API_KEY=sk-xxx
    set AMAP_KEY=xxx
    set AMAP_SECURITY_CODE=xxx
    python tools/set_render_env.py [服务名]

做的事：按名字找到 web service → PUT 环境变量（合并而非覆盖其它变量）→ 触发部署 → 轮询状态。
"""
from __future__ import annotations

import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

API = "https://api.render.com/v1"
TOKEN = os.environ.get("RENDER_API_KEY", "").strip()
SERVICE_NAME = (sys.argv[1] if len(sys.argv) > 1 else "travelmind").strip()

WANT = {
    "DEEPSEEK_API_KEY": os.environ.get("DEEPSEEK_API_KEY", "").strip(),
    "LLM_ENABLED": "1",
    "AMAP_KEY": os.environ.get("AMAP_KEY", "").strip(),
    "AMAP_SECURITY_CODE": os.environ.get("AMAP_SECURITY_CODE", "").strip(),
}

if not TOKEN:
    print("NO_RENDER_KEY: 需要 RENDER_API_KEY")
    sys.exit(2)
missing = [k for k, v in WANT.items() if not v and k != "LLM_ENABLED"]
if missing:
    print("MISSING:", ", ".join(missing))
    sys.exit(2)

ctx = ssl.create_default_context()
HDR = {"Authorization": f"Bearer {TOKEN}", "User-Agent": "travelmind-deploy", "Accept": "application/json"}


def call(path: str, method: str = "GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(f"{API}{path}", data=data,
                                 headers={**HDR, "Content-Type": "application/json"}, method=method)
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=90) as r:
            body = r.read()
            return r.status, (json.loads(body) if body else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"message": raw[:300]}


def mask(v: str) -> str:
    return (v[:6] + "***") if len(v) > 6 else "***"


def main() -> None:
    st, services = call("/services?limit=100")
    if st != 200:
        print("LIST_FAIL", st, services)
        sys.exit(3)
    items = [s.get("service", s) for s in services]
    target = next((s for s in items if s.get("name") == SERVICE_NAME), None)
    if not target:
        print("NOT_FOUND, 现有服务:", [s.get("name") for s in items])
        sys.exit(4)
    sid = target["id"]
    print("service:", SERVICE_NAME, sid)

    # 拉取现有变量，避免把 LLM 等其它配置冲掉
    st, cur = call(f"/services/{sid}/env-vars?limit=100")
    existing = []
    if st == 200:
        for it in cur:
            ev = it.get("envVar", it)
            existing.append({"key": ev.get("key"), "value": ev.get("value", "")})
    merged = {e["key"]: e["value"] for e in existing if e.get("key")}
    for k, v in WANT.items():
        merged[k] = v
    payload = [{"key": k, "value": v} for k, v in merged.items()]

    st, res = call(f"/services/{sid}/env-vars", "PUT", payload)
    if st not in (200, 201):
        print("ENV_FAIL", st, res)
        sys.exit(5)
    for k in WANT:
        print(f"  set {k} = {mask(WANT[k]) if k not in ('LLM_ENABLED',) else '1'}")

    st, dep = call(f"/services/{sid}/deploys", "POST", {"clearCache": "do_not_clear"})
    dep = dep.get("deploy", dep) if isinstance(dep, dict) else dep
    print("deploy triggered:", (dep or {}).get("id", "?"))

    for i in range(40):
        st, deps = call(f"/services/{sid}/deploys?limit=1")
        state = "?"
        if st == 200 and deps:
            first = deps[0].get("deploy", deps[0])
            state = first.get("status", "?")
        print(f"  poll {i + 1}: {state}")
        if state in ("live", "build_failed", "update_failed", "canceled"):
            break
        time.sleep(10)

    st, svc = call(f"/services/{sid}")
    url = ((svc.get("service", svc) or {}).get("serviceDetails") or {}).get("url", "")
    print("SERVICE_URL", url)


if __name__ == "__main__":
    main()
