"""用 Render API 创建并部署本项目的公网服务。

用法（Key 只通过环境变量传入，不落盘、不进仓库）：
    set RENDER_API_KEY=rnd_xxxxxxxx
    python tools/deploy_render.py

做的事：
1. 取 ownerId（账号下第一个 workspace）
2. 创建 web service（Python、免费档、autoDeploy 开启）
3. 触发部署并轮询状态，直到 live
4. 打印最终公网地址

只读 Key 会失败并明确报错；创建失败会把 Render 的原始错误打出来，便于定位。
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
KEY = os.environ.get("RENDER_API_KEY", "").strip()
REPO = "https://github.com/Sherry-Dong226/AI-1025007566-DongXinran-TravelMind"
NAME = "travelmind"
BRANCH = "master"
REGION = os.environ.get("RENDER_REGION", "singapore")
PY = "3.12.6"

if not KEY:
    print("NO_KEY: 请先设置环境变量 RENDER_API_KEY")
    sys.exit(2)

ctx = ssl.create_default_context()
HDR = {"Authorization": f"Bearer {KEY}", "User-Agent": "travelmind-deploy", "Accept": "application/json"}


def call(path: str, method: str = "GET", payload: dict | None = None):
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
            return e.code, {"message": raw[:400]}


def main() -> None:
    st, owners = call("/owners?limit=1")
    if st != 200 or not owners:
        print("OWNERS_FAIL", st, owners)
        sys.exit(3)
    owner = owners[0].get("owner", owners[0])
    owner_id = owner.get("id")
    print("owner:", owner_id, owner.get("name", ""))

    st, services = call("/services?limit=50")
    existing = []
    if st == 200:
        existing = [s.get("service", s) for s in services]
    same = [s for s in existing if s.get("name") == NAME and s.get("repo") == REPO]

    if same:
        svc = same[0]
        svc_id = svc["id"]
        print("service exists:", svc_id)
    else:
        payload = {
            "type": "web_service",
            "name": NAME,
            "ownerId": owner_id,
            "repo": REPO,
            "branch": BRANCH,
            "autoDeploy": "yes",
            "serviceDetails": {
                "env": "python",
                "plan": "free",
                "region": REGION,
                "healthCheckPath": "/api/meta",
                "envSpecificDetails": {
                    "buildCommand": "python tools/build_data.py",
                    "startCommand": "python -m travelmind.server --host 0.0.0.0 --port $PORT",
                },
                "envVars": [
                    {"key": "PYTHON_VERSION", "value": PY},
                    {"key": "LLM_ENABLED", "value": "0"},
                    {"key": "PRICE_TTL_HOURS", "value": "24"},
                ],
            },
        }
        st, svc = call("/services", "POST", payload)
        if st not in (200, 201):
            print("CREATE_FAIL", st, svc)
            sys.exit(4)
        svc = svc.get("service", svc)
        svc_id = svc["id"]
        print("service created:", svc_id)

    st, dep = call(f"/services/{svc_id}/deploys", "POST", {"clearCache": "do_not_clear"})
    if st not in (200, 201):
        print("DEPLOY_TRIGGER_FAIL", st, dep)
    else:
        dep = dep.get("deploy", dep) if isinstance(dep, dict) else dep
        print("deploy triggered:", dep.get("id", "?"))

    url = ""
    for i in range(40):
        st, d = call(f"/services/{svc_id}")
        if st == 200:
            s = d.get("service", d)
            url = (s.get("serviceDetails") or {}).get("url", "") or ""
            status = (s.get("serviceDetails") or {}).get("suspended", "")
        st2, deps = call(f"/services/{svc_id}/deploys?limit=1")
        state = "?"
        if st2 == 200 and deps:
            first = deps[0].get("deploy", deps[0])
            state = first.get("status", "?")
        print(f"  poll {i + 1}: deploy={state} url={url}")
        if state in ("live", "deactivated"):
            break
        time.sleep(15)

    print("SERVICE_URL", url or "(待 Render 分配)")


if __name__ == "__main__":
    main()
