"""行程导出：iCalendar（.ics）与 Markdown（.md）。

导出是"规划完成"之后的最后一公里：用户真正需要的往往不是一张网页，而是能塞进手机日历的
日程、或者能发给同行人的文字版。两种格式都只依赖标准库。
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterable

from . import amap
from .models import Activity, BudgetLine, DayPlan, Issue, Plan, TripRequest, mm2str

TZ = "Asia/Shanghai"

_STORE = None


def _poi(poi_id: str):
    """懒加载数据层，只为了取坐标拼导航链接。"""
    global _STORE
    if _STORE is None:
        from .data_loader import DataStore
        _STORE = DataStore()
    return _STORE.by_id(poi_id)


def _dt(day: date, minutes: int) -> str:
    """把"日期 + 当日分钟"转成 iCal 的本地时间格式。"""
    base = datetime(day.year, day.month, day.day) + timedelta(minutes=int(minutes))
    return base.strftime("%Y%m%dT%H%M%S")


def _esc(text: str) -> str:
    return (text or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def to_ics(plan: Plan) -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//TravelMind//Itinerary//CN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_esc(plan.title)}",
        f"X-WR-TIMEZONE:{TZ}",
    ]
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    for day in plan.days:
        for act in day.activities:
            if act.kind not in ("sight", "meal", "transfer"):
                continue
            desc_parts = []
            if act.cost:
                desc_parts.append(f"费用约 {act.cost:.0f} 元")
            if act.travel_min:
                desc_parts.append(f"接驳约 {act.travel_min} 分钟（{act.travel_mode}）")
            if act.flag:
                desc_parts.append(act.flag)
            if act.note:
                desc_parts.append(act.note)
            desc_parts.append("由行知 TravelMind 生成，价格与时间请以官方渠道复核")
            lines += [
                "BEGIN:VEVENT",
                f"UID:{plan.created_at}-{day.index}-{act.start}-{abs(hash(act.title)) % 100000}@travelmind",
                f"DTSTAMP:{stamp}",
                f"DTSTART;TZID={TZ}:{_dt(day.day, act.start)}",
                f"DTEND;TZID={TZ}:{_dt(day.day, act.end)}",
                f"SUMMARY:{_esc(act.title)}",
                f"LOCATION:{_esc(act.title if act.kind == 'sight' else '')}",
                f"DESCRIPTION:{_esc('；'.join(desc_parts))}",
                "END:VEVENT",
            ]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)


def to_markdown(plan: Plan) -> str:
    req = plan.request
    out = [f"# {plan.title}", ""]
    out.append(f"- 出行日期：{req.start_date.isoformat()} 起 {req.days} 天")
    out.append(f"- 同行：{req.adults} 成人"
               + (f" / {req.children} 儿童" if req.children else "")
               + (f" / {req.elders} 老人" if req.elders else ""))
    out.append(f"- 预算：{req.budget:.0f} 元；计划花费：{plan.total_cost:.0f} 元")
    out.append(f"- 偏好：{'、'.join(req.prefs) or '综合'}")
    out.append("")
    for day in plan.days:
        w = day.weather or {}
        out.append(f"## Day {day.index + 1}　{day.day.isoformat()}　{day.weekday_cn}")
        if w:
            out.append(f"天气：{w.get('cond', '')} {w.get('t_low', '')}~{w.get('t_high', '')}℃，"
                       f"降水概率 {w.get('rain_prob', 0):.0%}")
        out.append("")
        out.append("| 时间 | 安排 | 接驳 | 费用 | 备注 | 导航 |")
        out.append("|---|---|---|---|---|---|")
        prev = None
        for a in day.activities:
            nav = ""
            poi = _poi(a.poi_id) if a.kind == "sight" and a.poi_id else None
            if poi:
                if prev:
                    nav = f"[导航]({amap.navigation(prev.lat, prev.lon, prev.name, poi.lat, poi.lon, poi.name)})"
                else:
                    nav = f"[地图]({amap.marker(poi.lat, poi.lon, poi.name)})"
                prev = poi
            out.append(f"| {mm2str(a.start)}–{mm2str(a.end)} | {a.title} | "
                       f"{a.travel_min} 分·{a.travel_mode} | {a.cost:.0f} | {a.flag or ''} {a.note or ''} | {nav} |".strip())
        # 当天整条路线（高德多点导航）
        day_pois = [_poi(a.poi_id) for a in day.activities if a.kind == "sight" and a.poi_id]
        day_pois = [p for p in day_pois if p]
        if len(day_pois) >= 2:
            link = amap.route([(p.lat, p.lon, p.name) for p in day_pois])
            out.append("")
            out.append(f"当天路线：[在高德地图中打开]({link})")
        out.append("")
    out.append("## 预算")
    out.append("")
    out.append("| 类别 | 明细 | 金额 | 依据 | 来源 |")
    out.append("|---|---|---|---|---|")
    for b in plan.budget:
        out.append(f"| {b.category} | {b.item} | {b.amount:.0f} | {b.basis} | {b.prov} |")
    out.append(f"| **合计** | | **{plan.total_cost:.0f}** | 预算 {req.budget:.0f} | |")
    out.append("")
    out.append("> 由「行知 TravelMind」生成。带 ⚠ 的票价与营业时间未经核验，出行前请以官方渠道复核。")
    return "\n".join(out)


def to_checklist(plan: Plan) -> str:
    """行前清单：把行程里的风险项抽成可勾选的条目。"""
    items: list[str] = []
    seen: set[str] = set()
    for day in plan.days:
        for act in day.activities:
            if act.kind != "sight":
                continue
            if act.flag and act.flag not in seen:
                seen.add(act.flag)
                items.append(f"- [ ] 复核「{act.title}」的{act.flag.replace('⚠ ', '')}")
            if act.note and "预约" in act.note and "预约" not in seen:
                seen.add("预约")
                items.append(f"- [ ] 预约「{act.title}」")
    for b in plan.budget:
        if "⚠" in (b.prov or ""):
            items.append(f"- [ ] 核对{b.category}实际价格（原计划 {b.amount:.0f} 元，未核实）")
            break
    items.append("- [ ] 出发前 24 小时查看官方天气预报，必要时让智能体重排")
    return "\n".join(dict.fromkeys(items))


def plan_from_dict(d: dict) -> Plan:
    """把前端传回来的 plan JSON 还原成对象，供导出使用。"""
    rq = d.get("request", {})
    req = TripRequest(
        city=rq.get("city", "shenzhen"),
        cities=list(rq.get("cities") or []),
        origin_city=rq.get("origin_city", rq.get("city", "shenzhen")),
        start_date=date.fromisoformat(rq.get("start_date", date.today().isoformat())),
        days=int(rq.get("days", 3)),
        budget=float(rq.get("budget", 0)),
        adults=int(rq.get("adults", 2)),
        children=int(rq.get("children", 0)),
        elders=int(rq.get("elders", 0)),
        prefs=list(rq.get("prefs") or []),
        must_go=list(rq.get("must_go") or []),
        avoid=list(rq.get("avoid") or []),
        pace=rq.get("pace", "normal"),
    )
    days: list[DayPlan] = []
    for dd in d.get("days", []):
        acts = [Activity(kind=a.get("kind", "sight"), title=a.get("title", ""),
                         start=int(a.get("start", 0)), end=int(a.get("end", 0)),
                         poi_id=a.get("poi_id", ""), travel_min=int(a.get("travel_min", 0)),
                         travel_mode=a.get("travel_mode", ""), cost=float(a.get("cost", 0) or 0),
                         flag=a.get("flag", ""), note=a.get("note", ""))
                for a in dd.get("activities", [])]
        days.append(DayPlan(index=int(dd.get("index", len(days))),
                            day=date.fromisoformat(dd.get("day", date.today().isoformat())),
                            weather=dd.get("weather") or {}, activities=acts,
                            cost=float(dd.get("cost", 0) or 0),
                            active_min=int(dd.get("active_min", 0) or 0),
                            travel_min=int(dd.get("travel_min", 0) or 0)))
    budget = [BudgetLine(category=b.get("category", ""), item=b.get("item", ""),
                         amount=float(b.get("amount", 0) or 0), basis=b.get("basis", ""),
                         prov=b.get("prov", "")) for b in d.get("budget", [])]
    plan = Plan(request=req, days=days, budget=budget,
                title=d.get("title", "行程单"), version=int(d.get("version", 1)),
                created_at=d.get("created_at", "now"))
    return plan
