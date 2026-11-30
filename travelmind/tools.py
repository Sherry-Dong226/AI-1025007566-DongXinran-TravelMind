"""工具层（Tool Registry）：智能体唯一允许"接触外部世界"的通道。

设计要点
--------
* 每个工具都有显式签名、返回结构里必带 ``prov``（来源档案），模型/智能体只能消费
  工具返回的事实，不允许自己"补一个价格"；
* 所有调用被记录到 trace，报告中"工具调用链路"的截图即来自这里；
* 工具是纯函数，便于单测与离线复现（数据源 = 本地快照库）。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from .data_loader import DataStore
from .intercity import lookup as intercity_lookup
from .models import POI, TripRequest
from .transport import estimate as leg_estimate


@dataclass
class ToolResult:
    ok: bool
    data: Any
    prov: Optional[dict] = None
    note: str = ""

    def to_dict(self) -> dict:
        return {"ok": self.ok, "data": self.data, "prov": self.prov, "note": self.note}


class ToolRegistry:
    def __init__(self, store: DataStore) -> None:
        self.store = store
        self.tools: dict[str, dict] = {}
        self._register()

    def _register(self) -> None:
        self._add("search_poi", "按城市/标签/关键词/票价上限检索 POI",
                  {"city": "str", "tags": "list[str]?", "keyword": "str?", "max_ticket": "float?",
                   "indoor": "bool?"}, self.search_poi)
        self._add("poi_detail", "读取单个 POI 的门票、开放时间与来源档案",
                  {"poi_id": "str"}, self.poi_detail)
        self._add("ticket_quote", "按同行人结构计算门票报价（含核验状态）",
                  {"poi_ids": "list[str]", "adults": "int", "children": "int", "elders": "int"}, self.ticket_quote)
        self._add("weather_forecast", "获取逐日天气（预报快照或气候先验）",
                  {"city": "str", "dates": "list[str]", "snapshot_id": "str?"}, self.weather_forecast)
        self._add("route_estimate", "估算两点间接驳时间、方式与费用",
                  {"from_id": "str", "to_id": "str"}, self.route_estimate)
        self._add("hotel_lookup", "查询目的地酒店示例价", {"city": "str"}, self.hotel_lookup)
        self._add("intercity_options", "查询跨城高铁/航班区间", {"from_city": "str", "to_city": "str"},
                  self.intercity_options)
        self._add("provenance_audit", "汇总本次行程所用数据的核验覆盖率", {"request": "TripRequest?",
                                                                  "poi_ids": "list[str]?"}, self.provenance_audit)

    def _add(self, name: str, desc: str, schema: dict, fn: Callable) -> None:
        self.tools[name] = {"name": name, "desc": desc, "schema": schema, "fn": fn}

    def call(self, name: str, **kwargs) -> ToolResult:
        if name not in self.tools:
            return ToolResult(False, None, note=f"未注册的工具 {name}")
        return self.tools[name]["fn"](**kwargs)

    # ------------------------------------------------------------------ 实现
    def search_poi(self, city: str, tags: Optional[list[str]] = None, keyword: str = "",
                   max_ticket: Optional[float] = None, indoor: Optional[bool] = None) -> ToolResult:
        hits = self.store.search(city, tags=tags, keyword=keyword, max_ticket=max_ticket, indoor=indoor)
        data = [{"id": p.id, "name": p.name, "ticket": p.ticket_adult, "tags": p.tags,
                 "rating": p.rating, "district": p.district} for p in hits[:20]]
        return ToolResult(True, data, note=f"命中 {len(hits)} 条")

    def poi_detail(self, poi_id: str) -> ToolResult:
        p = self.store.by_id(poi_id)
        if not p:
            return ToolResult(False, None, note="POI 不存在")
        return ToolResult(True, {
            "id": p.id, "name": p.name, "category": p.category, "duration_min": p.duration_min,
            "ticket_adult": p.ticket_adult, "ticket_child": p.ticket_child,
            "hours": p.hours, "closed_days": p.closed_days, "reservation": p.reservation,
            "sources": {k: v.to_dict() for k, v in p.sources.items()},
        }, prov=p.sources.get("ticket").to_dict() if p.sources.get("ticket") else None)

    def ticket_quote(self, poi_ids: list[str], adults: int = 1, children: int = 0, elders: int = 0) -> ToolResult:
        lines, total, unknown = [], 0.0, 0
        for pid in poi_ids:
            p = self.store.by_id(pid)
            if not p:
                continue
            amt = p.ticket_adult * adults + p.ticket_child * children + p.ticket_adult * elders
            prov = p.sources.get("ticket")
            if prov and prov.status in ("unverified", "estimated"):
                unknown += 1
            total += amt
            lines.append({"poi_id": pid, "name": p.name, "amount": amt,
                          "status": prov.status if prov else "unverified"})
        return ToolResult(True, {"lines": lines, "total": round(total, 1), "unverified": unknown},
                          note="票价来自数据层快照，未核实项须复核")

    def weather_forecast(self, city: str, dates: list[str], snapshot_id: Optional[str] = None) -> ToolResult:
        from datetime import date as _date
        ds = [_date.fromisoformat(d) for d in dates]
        w = self.store.weather(city, ds, snapshot_id)
        return ToolResult(True, w, prov=w[0]["prov"] if w else None)

    def route_estimate(self, from_id: str, to_id: str) -> ToolResult:
        a, b = self.store.by_id(from_id), self.store.by_id(to_id)
        if not a or not b:
            return ToolResult(False, None, note="POI 不存在")
        leg = leg_estimate((a.lat, a.lon), (b.lat, b.lon))
        return ToolResult(True, leg.to_dict(), prov=leg.prov.to_dict())

    def hotel_lookup(self, city: str) -> ToolResult:
        hs = [h for h in self.store.hotels if h.get("city") == city]
        return ToolResult(True, hs, note="示例价，未核实")

    def intercity_options(self, from_city: str, to_city: str) -> ToolResult:
        opts = intercity_lookup(from_city, to_city)
        return ToolResult(True, [o.to_dict() for o in opts], prov=opts[0].prov.to_dict() if opts else None)

    def provenance_audit(self, request: Optional[TripRequest] = None, poi_ids: Optional[list[str]] = None) -> ToolResult:
        ids = poi_ids or []
        rows = []
        for pid in ids:
            p = self.store.by_id(pid)
            if not p:
                continue
            rows.append({"id": pid, "name": p.name,
                         "ticket": p.sources.get("ticket").badge if p.sources.get("ticket") else "⚠",
                         "hours": p.sources.get("hours").badge if p.sources.get("hours") else "⚠",
                         "coordinate": p.sources.get("coord").badge if p.sources.get("coord") else "⚠"})
        verified = sum(1 for r in rows if "已核验" in r["ticket"] and "已核验" in r["hours"])
        return ToolResult(True, {"rows": rows, "verified_pois": verified, "total": len(rows)},
                          note="只有同时核验票价与开放时间才计入已核验")

    def describe(self) -> list[dict]:
        return [{"name": t["name"], "desc": t["desc"], "schema": t["schema"]} for t in self.tools.values()]
