"""规则校验器：行程能否"真正执行"由规则判定，而不是让大模型自我感觉良好。

每条规则都有编号（R1–R12），报告与前端直接引用编号，便于审计与复现。
"""
from __future__ import annotations

from datetime import date
from typing import Optional

from .data_loader import DataStore
from .models import Issue, Plan, mm2str, str2mm
from .transport import estimate as leg_estimate


def validate(plan: Plan, store: DataStore, budget_limit: Optional[float] = None) -> list[Issue]:
    issues: list[Issue] = []
    req = plan.request
    limit = budget_limit if budget_limit is not None else req.budget

    # R5 必去点
    planned_ids = {a.poi_id for d in plan.days for a in d.activities if a.kind == "sight"}
    planned_names = {a.title for d in plan.days for a in d.activities if a.kind == "sight"}
    for name in req.must_go:
        hit = None
        for p in store.pois_of(req.city):
            if name == p.name or name in p.name or p.name in name:
                hit = p
                break
        if hit and hit.id not in planned_ids and hit.name not in planned_names:
            issues.append(Issue("R5", "error", f"必去点「{hit.name}」未出现在行程中", fix="调整预算或天数后重排"))

    seen: dict[str, int] = {}
    for d in plan.days:
        sights = [a for a in d.activities if a.kind == "sight"]
        # R6 重复
        for a in sights:
            if a.poi_id in seen:
                issues.append(Issue("R6", "warn", f"「{a.title}」在第{seen[a.poi_id] + 1}天与第{d.index + 1}天重复",
                                    day=d.index))
            seen[a.poi_id] = d.index
        # R1 开放时间 / R2 闭馆
        for a in sights:
            p = store.by_id(a.poi_id)
            if not p:
                issues.append(Issue("R1", "error", f"行程引用了不存在的 POI：{a.poi_id}", day=d.index))
                continue
            win = p.open_window(d.day.weekday())
            if win is None:
                issues.append(Issue("R2", "error", f"「{p.name}」在{d.weekday_cn}闭馆，行程不可执行", day=d.index))
                continue
            if a.start < win[0] - 1 or a.end > win[1] + 1:
                issues.append(Issue("R1", "error",
                                    f"「{p.name}」安排 {mm2str(a.start)}–{mm2str(a.end)} 超出开放时间 "
                                    f"{mm2str(win[0])}–{mm2str(win[1])}", day=d.index))
        # R3 单日容量
        day_min = (sights[-1].end - sights[0].start) if sights else 0
        if day_min > req.max_daily_hours * 60:
            issues.append(Issue("R3", "warn",
                                f"第{d.index + 1}天在途 {day_min / 60:.1f} 小时，超过日容量 {req.max_daily_hours:.0f} 小时",
                                day=d.index))
        # R7 接驳时长
        prev = None
        for a in d.activities:
            if a.kind == "sight":
                if prev is not None:
                    p1, p2 = store.by_id(prev.poi_id), store.by_id(a.poi_id)
                    if p1 and p2:
                        need = leg_estimate((p1.lat, p1.lon), (p2.lat, p2.lon)).minutes
                        if a.start - prev.end < need * 0.7:
                            issues.append(Issue("R7", "warn",
                                                f"「{prev.title}」→「{a.title}」仅间隔 {a.start - prev.end} 分钟，"
                                                f"估算需 {need} 分钟", day=d.index))
                prev = a
        # R9 体力
        if (req.children and req.child_age is not None and req.child_age <= 8) or req.elders:
            hard = [a for a in sights if store.by_id(a.poi_id) and store.by_id(a.poi_id).stamina >= 4]
            if hard:
                names = "、".join(a.title for a in hard)
                issues.append(Issue("R9", "warn",
                                    f"第{d.index + 1}天「{names}」体力强度高，同行有低龄儿童/老人，"
                                    f"建议压缩时长、备好补给或替换为低强度点位",
                                    fix="替换为公园/博物馆类点位", day=d.index))
        # R10 雨天户外
        if d.weather.get("rain_prob", 0) >= 0.6 and sights:
            outdoor = [a for a in sights if store.by_id(a.poi_id) and not store.by_id(a.poi_id).indoor]
            if len(outdoor) / max(1, len(sights)) > 0.5:
                issues.append(Issue("R10", "warn",
                                    f"第{d.index + 1}天降水概率 {d.weather['rain_prob']:.0%}，户外点位占比过半",
                                    fix="替换为博物馆/美术馆等室内点位", day=d.index))
        # R11 用餐
        if sights and (sights[0].start < str2mm("12:00") < sights[-1].end) and not any(a.kind == "meal" for a in d.activities):
            issues.append(Issue("R11", "info", f"第{d.index + 1}天跨过午餐时段但未安排用餐", day=d.index))
        # R12 预约
        for a in sights:
            p = store.by_id(a.poi_id)
            if p and p.reservation not in ("none", "", None):
                issues.append(Issue("R12", "info", f"「{p.name}」{p.reservation}，请提前办理", day=d.index))
            if p:
                prov = p.sources.get("ticket")
                if prov and prov.status in ("unverified", "estimated"):
                    issues.append(Issue("R8", "warn", f"「{p.name}」票价未核实（{prov.source_name}）",
                                        fix="出行前以景区官方渠道复核", day=d.index))

    # R4 预算
    total = plan.total_cost
    if total > limit:
        issues.append(Issue("R4", "error", f"预算超支 {total - limit:.0f} 元（{total:.0f}/{limit:.0f}）",
                            fix="降级住宿、减少付费景点或改用二等座"))
    else:
        issues.append(Issue("R4", "info", f"预算占用 {total / limit:.0%}，结余 {limit - total:.0f} 元"))
    return issues


def summarize(issues: list[Issue]) -> dict:
    return {
        "error": sum(1 for i in issues if i.severity == "error"),
        "warn": sum(1 for i in issues if i.severity == "warn"),
        "info": sum(1 for i in issues if i.severity == "info"),
        "rules": sorted({i.rule for i in issues}),
    }
