"""本地 Web 服务（仅标准库）：提供 API 与静态前端。

运行：python -m travelmind.server --port 8765
浏览器打开 http://127.0.0.1:8765
"""
from __future__ import annotations

import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .agent import TravelAgent
from .amap import js_config as amap_config
from .data_loader import DataStore
from .export import plan_from_dict, to_checklist, to_ics, to_markdown
from .tools import ToolRegistry

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
_STORE = DataStore()
_META_CACHE: dict = {}

DEMOS = {
    # 近期日期，用来演示"实时天气"（Open-Meteo 只提供未来 7 天）
    "weather": [
        "12月8日到10日带6岁孩子去深圳玩3天，预算8000，想看海和动物，别太赶，必去世界之窗",
    ],
    "family": [
        "12月5日到7日带6岁孩子去深圳玩3天，预算8000，想看海和动物，别太赶，必去世界之窗",
    ],
    "rain": [
        "12月5日到7日带6岁孩子去深圳玩3天，预算8000，想看海和动物，别太赶，必去世界之窗",
        "第二天预报小到中雨，把行程改一下",
    ],
    "photo": [
        "两个人去深圳3天，预算4500，喜欢摄影，要拍日落和城市夜景，节奏正常",
    ],
    "budget": [
        "两个人去深圳3天，预算4500，喜欢摄影，要拍日落和城市夜景",
        "预算超了，压到3800以内",
    ],
    "multi": [
        "12月12日到14日带爸妈去杭州玩3天，预算9000，喜欢人文和自然，节奏慢一点",
    ],
    "multi2": [
        "先去广州玩两天再去深圳玩两天，两个人，预算6000，喜欢美食和摄影",
    ],
    "beijing": [
        "1月10日到12日两个人去北京玩3天，预算7000，想看历史古迹和博物馆，必去故宫",
    ],
}


def _meta() -> dict:
    if _META_CACHE:
        return _META_CACHE
    tools = ToolRegistry(_STORE).describe()
    cities = [c.to_dict() for c in _STORE.cities.values()]
    stats = _STORE.stats()
    verified_fields = sum(1 for p in _STORE.pois for s in p.sources.values() if s.status == "verified")
    total_fields = sum(len(p.sources) for p in _STORE.pois)
    _META_CACHE.update({
        "cities": cities,
        "tools": tools,
        "stats": stats,
        "provenance": {"verified_fields": verified_fields, "total_fields": total_fields,
                       "coverage": round(verified_fields / max(1, total_fields), 4)},
        "amap": amap_config(),
        "rules": ["R1 开放时间", "R2 闭馆日", "R3 日容量", "R4 预算", "R5 必去点", "R6 重复",
                  "R7 接驳", "R8 未核实", "R9 体力", "R10 雨天户外", "R11 用餐", "R12 预约"],
    })
    return _META_CACHE


# 会话记忆：重规划必须知道"上一版行程"，所以整个进程复用一个 Agent。
# 演示场景是单用户，够用；多人用时可以按 Cookie 分桶。
_AGENT = None


def _agent() -> TravelAgent:
    global _AGENT
    if _AGENT is None:
        _AGENT = TravelAgent(store=_STORE)
    return _AGENT


class Handler(BaseHTTPRequestHandler):
    server_version = "TravelMind/1.0"

    def log_message(self, fmt, *args):
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False, default=str).encode("utf-8"),
                   "application/json; charset=utf-8")

    def _static(self, rel: str) -> None:
        path = (WEB_DIR / rel).resolve()
        if not str(path).startswith(str(WEB_DIR.resolve())) or not path.is_file():
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        ctype = {"html": "text/html; charset=utf-8", "js": "application/javascript; charset=utf-8",
                 "css": "text/css; charset=utf-8", "svg": "image/svg+xml"}.get(
                     path.suffix.lstrip("."), "application/octet-stream")
        self._send(200, path.read_bytes(), ctype)

    def do_GET(self) -> None:
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            self._static("index.html")
        elif u.path.startswith("/api/meta"):
            self._json(_meta())
        elif u.path.startswith("/api/weather"):
            q = parse_qs(u.query)
            code = (q.get("city") or ["shenzhen"])[0]
            start = (q.get("start") or [""])[0]
            try:
                days = int((q.get("days") or ["3"])[0])
            except ValueError:
                days = 3
            city = _STORE.city(code)
            if not city:
                self._json({"error": "unknown city", "city": code}, 400)
                return
            from . import weather as wx
            rows, source = wx.fetch(city.name, city.lat, city.lon, start, days)
            self._json({"city": code, "city_name": city.name, "source": source,
                        "rows": rows, "fetched_at": rows[0].get("fetched_at") if rows else ""})
        elif u.path.startswith("/api/llm/status"):
            agent = TravelAgent(store=_STORE)
            self._json({"llm": agent.llm.status(), "price": agent.pricer.freshness()})
        elif u.path.startswith("/api/demo"):
            q = parse_qs(u.query)
            name = (q.get("name") or ["family"])[0]
            steps = DEMOS.get(name, DEMOS["family"])
            self._json(self._run(steps))
        else:
            self._static(u.path.lstrip("/"))

    def do_POST(self) -> None:
        u = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            payload = {}
        if u.path.startswith("/api/export"):
            self._export(payload)
            return
        if u.path.startswith("/api/price/sync"):
            self._price_sync(payload)
            return
        if u.path.startswith("/api/chat") or u.path.startswith("/api/replan"):
            text = (payload.get("text") or "").strip()
            if not text:
                self._json({"reply": "请输入需求，例如：深圳3天亲子行程，预算8000", "intent": "chat"})
                return
            self._json(self._run([text], polish=bool(payload.get("polish"))))
        else:
            self._json({"error": "unknown endpoint"}, 404)

    def _price_sync(self, payload: dict) -> None:
        """同步方案里所有收费景点的实时票价，然后用新价格重算一遍行程。"""
        try:
            plan_obj = plan_from_dict(payload.get("plan") or {})
        except Exception as exc:
            self._json({"error": f"plan 解析失败：{exc}"}, 400)
            return
        ids = sorted({a.poi_id for d in plan_obj.days for a in d.activities
                      if a.kind == "sight" and a.poi_id})
        agent = TravelAgent(store=_STORE)
        report = agent.sync_prices(ids)
        try:
            new_plan, rounds = agent.plan_from_request(plan_obj.request)
        except Exception as exc:
            self._json({"error": f"重算失败：{exc}", "sync": report}, 500)
            return
        out = {"sync": report, "plan": new_plan.to_dict(), "intent": "sync",
               "metrics": new_plan.metrics, "reflection_rounds": rounds}
        out.update(_geo_for(new_plan.to_dict()))
        self._json(out)

    def _export(self, payload: dict) -> None:
        fmt = (payload.get("fmt") or "ics").lower()
        try:
            plan = plan_from_dict(payload.get("plan") or {})
        except Exception as exc:                       # 前端传坏数据时不崩服务
            self._json({"error": f"plan 解析失败：{exc}"}, 400)
            return
        fn = {"ics": to_ics, "md": to_markdown, "checklist": to_checklist}.get(fmt, to_ics)
        body = fn(plan).encode("utf-8")
        ext = "ics" if fmt == "ics" else "md"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Disposition", f"attachment; filename=itinerary.{ext}")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _run(steps: list[str], polish: bool = False) -> dict:
        agent = _agent()
        results = []
        for s in steps:
            results.append(agent.handle(s, polish=polish))
        last = results[-1]
        out = dict(last)
        out["steps"] = [{"input": s, "reply": r.get("reply", ""), "intent": r.get("intent")}
                        for s, r in zip(steps, results)]
        if len(results) > 1 and "before" not in out:
            out["before"] = results[-2].get("plan")
        out.update(_geo_for(out.get("plan") or {}))
        out["llm"] = agent.llm.status()
        return out


def _geo_for(plan: dict) -> dict:
    """把行程里用到的 POI 坐标、城市中心打包给前端画图。"""
    geo: dict = {}
    if not plan:
        return {"geo": geo}
    for d in plan.get("days", []):
        for a in d.get("activities", []):
            pid = a.get("poi_id")
            if pid and pid not in geo:
                p = _STORE.by_id(pid)
                if p:
                    geo[p.id] = {"lat": p.lat, "lon": p.lon, "name": p.name,
                                 "district": p.district, "ticket": p.ticket_adult,
                                 "city": p.city}
    city = _STORE.city(plan.get("request", {}).get("city", ""))
    if city:
        geo["__center__"] = {"lat": city.lat, "lon": city.lon, "name": city.name}
    centers = []
    for seg in (plan.get("metrics", {}).get("segments") or []):
        c = _STORE.city(seg.get("city", ""))
        if c:
            centers.append({"name": c.name, "lat": c.lat, "lon": c.lon})
    if len(centers) >= 2:
        geo["__centers__"] = centers
    return {"geo": geo}


def serve(port: int = 8765, host: str = "127.0.0.1") -> None:
    httpd = ThreadingHTTPServer((host, port), Handler)
    shown = f"http://127.0.0.1:{port}" if host in ("127.0.0.1", "localhost") else f"http://{host}:{port}"
    print(f"TravelMind running at {shown}")
    httpd.serve_forever()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8765)))
    # 云平台（Render / Railway / 容器）需要监听 0.0.0.0，本地默认仍是 127.0.0.1
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    args = ap.parse_args()
    serve(args.port, args.host)
