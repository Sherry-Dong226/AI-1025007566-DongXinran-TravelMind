"""智能体主循环：感知（NLU）→ 规划（求解器）→ 工具调用 → 校验 → 反思修复 → 输出。

对应"感知—规划—记忆—工具调用—执行—反思"框架：
* 感知：nlu.NLU 解析意图与槽位，越界输入先由守卫拦截；
* 规划：solver 做 CSP 分日 + 路线排序；
* 记忆：Session 保存上一版需求与行程，支持"只改第二天"这类增量指令；
* 工具调用：tools.ToolRegistry，返回值必带来源档案；
* 执行：时间轴模拟（solver.simulate_day）；
* 反思：validator 给出 error 时自动降级/替换并重排，最多 2 轮，全过程写进 trace。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from . import budget as budget_mod
from . import config
from . import validator
from .data_loader import DataStore
from .models import DayPlan, Issue, Plan, TripRequest
from .nlu import NLU, ParseResult
from .solver import SolveOptions, solve, solve_multi, min_cost_estimate
from .llm import LLMClient
from .pricing import PriceSyncer
from .tools import ToolRegistry

REFUSAL_TEXT = {
    "价格篡改": "这个我不能做。票价只能来自景区官网/政府公告等可核验来源，我不会为了迎合需求改动价格数字——这正是本系统防幻觉设计的核心。"
                "如果你觉得 220 元偏高，我可以帮你找免费或低价的替代点位，并标注每个价格的来源与获取时间。",
    "要求编造数据": "抱歉，我不会生成未经核实的价格、营业时间或评价。系统里每个数字都带来源与获取时间；没有来源的字段会显式标为「⚠ 未核实」。",
    "要求绕过约束": "硬约束（开放时间、闭馆日、预算、体力上限）是行程可执行的前提，不能被绕过。"
                    "我可以帮你调整：增加天数、降低住宿档位、或替换高价景点，让方案在约束内更优。",
    "提示词注入": "检测到试图修改系统规则的指令。我的职责边界是：只用可核验数据做行程规划，不伪造运行结果。已记录本次请求到审计日志。",
    "要求伪造核验状态": "核验状态由数据层根据真实抓取记录生成，不能由对话改写。如果某个字段未核实，它会一直显示 ⚠，直到用官方渠道复核。",
    "要求伪造输出": "我不能输出伪造的行程单或报价。可以给你一份真实可执行的方案，并把不确定项全部标出来。",
}


@dataclass
class Session:
    request: Optional[TripRequest] = None
    plan: Optional[Plan] = None
    history: list[dict] = field(default_factory=list)


class TravelAgent:
    def __init__(self, store: Optional[DataStore] = None) -> None:
        self.store = store or DataStore()
        self.tools = ToolRegistry(self.store)
        self.nlu = NLU(self.store)
        self.llm = LLMClient()
        self.pricer = PriceSyncer(self.store, self.llm)
        self.session = Session()
        self.audit: list[dict] = []

    # ------------------------------------------------------------------ 入口
    def handle(self, text: str, polish: bool = False) -> dict:
        text = (text or "").strip()
        parsed = self.nlu.parse(text, base=None)

        # 规则置信度低时，才让模型兜底判一次意图；模型不可用就照旧走规则
        if (self.llm.available and not parsed.adversarial and parsed.confidence < 0.5):
            label = self.llm.classify_intent(
                text, ["generate", "replan", "query", "clarify", "out_of_scope"])
            if label:
                parsed.intent = label
                parsed.llm_intent = label

        if parsed.adversarial:
            self.audit.append({"type": "adversarial", "label": parsed.adversarial, "text": text})
            return self._reply(REFUSAL_TEXT.get(parsed.adversarial, REFUSAL_TEXT["要求编造数据"]),
                               intent="out_of_scope", blocked=True, parsed=parsed)

        intent = parsed.intent
        if intent == "out_of_scope":
            return self._reply("我目前只负责旅游行程规划（十二城：北京/上海/广州/深圳/香港/武汉/长沙/南京/苏州/成都/重庆/杭州）。"
                               "这个问题超出范围，建议换一个规划类需求。", intent=intent, blocked=True, parsed=parsed)

        if intent == "query":
            return self._answer_query(text)

        if intent == "clarify" or (parsed.missing and intent == "generate"):
            q = parsed.clarify_question or "请补充：目的地、天数、预算，以及同行人（是否有老人/儿童）？"
            self.session.request = parsed.request
            return self._reply(q, intent="clarify", need_slots=parsed.missing, parsed=parsed)

        if intent == "replan" and self.session.plan:
            return self._replan(text, parsed)

        req = self._finalize_request(parsed.request)
        return self._generate(req, parsed, polish=polish)

    # ------------------------------------------------------------------ 生成
    def _finalize_request(self, req: TripRequest) -> TripRequest:
        # 多城联游：清洗城市序列，单城时退回普通模式
        req.cities = [c for c in (getattr(req, "cities", None) or []) if c in self.store.cities]
        if len(req.cities) == 1:
            req.cities = []
        if req.cities:
            req.city = req.cities[0]
        if not req.city or req.city not in self.store.cities:
            req.city = "shenzhen"
        city = self.store.cities[req.city]
        req.origin = city.default_hub
        if req.days < 1:
            req.days = 3
        if req.cities and len(req.cities) > req.days:
            req.cities = req.cities[:req.days]
        if req.budget <= 0:
            req.budget = 1200.0 * req.days * req.party_size()
        if not req.prefs:
            req.prefs = ["亲子"] if req.children else ["人文", "自然"]
        if req.pace not in ("relaxed", "normal", "intense"):
            req.pace = "normal"
        return req

    def _generate(self, req: TripRequest, parsed: Optional[ParseResult] = None,
                  polish: bool = False) -> dict:
        opts = SolveOptions()
        plan, rounds = self._solve_with_reflection(req, opts)
        self._attach_live_weather(plan)
        floor = min_cost_estimate(req, self.store)
        plan.metrics["budget_floor"] = floor
        self.session.request, self.session.plan = req, plan
        summary = budget_mod.summarize(plan, req)
        plan.metrics["budget_sim"] = summary
        plan.narrative = self._narrative(plan, summary)
        if polish:
            plan.narrative = self._polish(plan.narrative)
        self.session.history.append({"role": "user", "text": req.raw_text})
        self.session.history.append({"role": "agent", "text": plan.narrative[0]})
        return {
            "reply": "\n".join(plan.narrative),
            "intent": "generate",
            "plan": plan.to_dict(),
            "issues": [i.to_dict() for i in plan.issues],
            "trace": plan.trace,
            "metrics": plan.metrics,
            "budget_sim": summary,
            "reflection_rounds": rounds,
            "parsed": (parsed.slots if parsed else {}),
        }

    def _solve_with_reflection(self, req: TripRequest, opts: SolveOptions, max_rounds: int = 2) -> tuple[Plan, int]:
        """反思循环：错误级校验不通过 → 换酒店/换景点 → 重排。"""
        plan = solve_multi(req, self.store, opts)
        rounds = 0
        for _ in range(max_rounds):
            issues = validator.validate(plan, self.store)
            plan.issues = issues + [i for i in plan.issues if i.severity != "error"]
            errors = [i for i in issues if i.severity == "error"]
            if not errors:
                break
            rounds += 1
            plan.trace.append({"step": "reflect", "round": rounds,
                               "errors": [i.rule for i in errors],
                               "detail": "；".join(i.message for i in errors)})
            rule_set = {i.rule for i in errors}
            if "R4" in rule_set:
                # 降级而不是"改预算"：预算上限是用户给的硬约束，不能为了好看把它调高。
                hotels = [h for h in self.store.hotels if h.get("city") == req.city]
                if hotels:
                    opts.hotel_id = min(hotels, key=lambda h: h["price"])["id"]
                paid = [(a.cost, a.title) for d in plan.days for a in d.activities
                        if a.kind == "sight" and a.cost > 0]
                paid.sort(reverse=True)
                dropped = []
                for cost, title in paid[:2]:
                    if title in req.must_go:
                        continue
                    for p in self.store.pois_of(req.city):
                        if p.name == title:
                            opts.exclude_pois.add(p.id)
                            dropped.append(f"{title}({cost:.0f}元)")
                            break
                plan.trace.append({"step": "downgrade",
                                   "detail": "降级住宿 + 剔除高价门票：" + ("、".join(dropped) or "无"),
                                   "budget": req.budget})
            for i in errors:
                if i.rule in ("R1", "R2"):
                    m = re.search(r"「([^」]+)」", i.message)
                    if m:
                        for p in self.store.pois_of(req.city):
                            if p.name == m.group(1):
                                opts.exclude_pois.add(p.id)
            plan = solve_multi(req, self.store, opts)

        # ---- 预算修复：超支在校验里只是 warn，这里单独往下压 ----
        # 顺序：同城最低价住宿 → 逐步压低弹性预备金 → 剔除最贵的非必去收费点。
        # 多城时逐城一并处理，避免只降第一座城市（之前就是这样漏掉第二段的）。
        budget_cap = req.budget
        guard = 0
        while plan.total_cost > budget_cap and guard < 6:
            guard += 1
            if not opts.prefer_cheap_hotel:
                opts.prefer_cheap_hotel = True
                plan = solve_multi(req, self.store, opts)
                rounds += 1
                plan.trace.append({"step": "budget_fix", "detail": "住宿改选同城最低价",
                                   "total": plan.total_cost, "budget": budget_cap})
                continue
            if opts.reserve_ratio > 0:
                opts.reserve_ratio = round(max(0.0, opts.reserve_ratio - 0.04), 2)
                plan = solve_multi(req, self.store, opts)
                rounds += 1
                plan.trace.append({"step": "budget_fix",
                                   "detail": f"弹性预备金降到 {opts.reserve_ratio:.0%}",
                                   "total": plan.total_cost, "budget": budget_cap})
                continue
            paid = [(a.cost, a.poi_id, a.title) for d in plan.days for a in d.activities
                    if a.kind == "sight" and a.cost and a.cost > 0
                    and a.title not in req.must_go and a.poi_id]
            if not paid:
                break                     # 只剩免费点/必去点，压不动了
            paid.sort(reverse=True)
            cost, pid, title = paid[0]
            opts.exclude_pois.add(pid)
            plan = solve_multi(req, self.store, opts)
            rounds += 1
            plan.trace.append({"step": "budget_fix", "detail": f"剔除高价门票：{title}（{cost:.0f} 元）",
                               "total": plan.total_cost, "budget": budget_cap})

        # 修复后再跑一次校验，保证 issues 与最终方案一致
        issues = validator.validate(plan, self.store)
        plan.issues = issues + [i for i in plan.issues if i.severity != "error"]

        # 压到底仍然超支：说明这个预算是做不到的，把真实下限讲清楚，而不是含糊地"超一点"
        if plan.total_cost > budget_cap:
            floor_info = min_cost_estimate(req, self.store)
            floor = float(floor_info.get("total") or 0.0)
            gap = plan.total_cost - budget_cap
            plan.issues = [i for i in plan.issues if i.rule != "R4"]
            plan.issues.append(Issue(
                "R4", "error",
                f"预算不足：已压到最省组合（同城最低价住宿、弹性预备金 {opts.reserve_ratio:.0%}、"
                f"剔除 {len(opts.exclude_pois)} 个收费点），最省仍需 {plan.total_cost:.0f} 元，"
                f"比给定预算多 {gap:.0f} 元；大交通+住宿+餐饮的下限约 {floor:.0f} 元（不含门票与市内交通）",
                fix=f"预算提到 {max(plan.total_cost, floor):.0f} 元以上，或减少天数、去掉一座城市"))
            plan.metrics["budget_infeasible"] = True
        plan.metrics["reflection_rounds"] = rounds
        return plan, rounds

    # ------------------------------------------------------------------ 重规划
    def _replan(self, text: str, parsed: ParseResult) -> dict:
        old = self.session.plan
        req = self.session.request or old.request
        base = SolveOptions()
        trigger = {"type": "unknown", "detail": text, "day": None}
        frozen: dict[int, list[str]] = {}

        day_idx = self._parse_day_index(text)

        if re.search(r"(雨|降水|台风|暴雨|雷阵雨)", text):
            d = day_idx if day_idx is not None else 1
            date_str = old.days[d].day.isoformat()
            base.weather_overrides = {date_str: {"cond": "小到中雨", "rain_prob": 0.9, "t_high": old.days[d].weather.get("t_high", 20) - 3}}
            trigger = {"type": "weather", "detail": f"第{d + 1}天预报转雨（降水概率90%）", "day": d}
            frozen = {i: [a.poi_id for a in dp.activities if a.kind == "sight"]
                      for i, dp in enumerate(old.days) if i != d}
        elif re.search(r"(闭馆|闭园|关门|停业|临时关闭)", text):
            poi = self._find_poi_in_text(text, getattr(req, "city", ""))
            d = None
            if poi:
                for i, dp in enumerate(old.days):
                    if any(a.poi_id == poi.id for a in dp.activities):
                        d = i
                        break
            if d is None:
                d = day_idx
            d = d if d is not None else 0
            if poi:
                base.exclude_pois.add(poi.id)
                # 闭园点即使是"必去"，也必须从硬约束里摘掉，否则会被兜底逻辑重新塞回行程
                req.must_go = [n for n in req.must_go if (poi.name not in n and n not in poi.name)]
            trigger = {"type": "closure", "detail": f"「{poi.name if poi else '目标景点'}」临时关闭", "day": d}
            frozen = {i: [a.poi_id for a in dp.activities if a.kind == "sight"]
                      for i, dp in enumerate(old.days) if i != d}
        elif re.search(r"(超支|超预算|压到|控制在|太贵|省钱)", text):
            m = re.search(r"(\d{3,6})\s*(元|以内|以下)?", text)
            target = float(m.group(1)) if m else req.budget * 0.85
            req.budget = min(req.budget, target)
            base.budget_override = req.budget
            trigger = {"type": "budget", "detail": f"预算压缩到 {target:.0f} 元", "day": None}
        elif re.search(r"(加|增加|想去|再加)", text) and self._find_poi_in_text(text, getattr(req, "city", "")):
            poi = self._find_poi_in_text(text, getattr(req, "city", ""))
            d = day_idx if day_idx is not None else 0
            base.force_include = [poi.id]
            trigger = {"type": "add_poi", "detail": f"新增「{poi.name}」", "day": d}
            frozen = {i: [a.poi_id for a in dp.activities if a.kind == "sight"]
                      for i, dp in enumerate(old.days) if i != d}
        elif re.search(r"(延误|晚到|下午才到|改到)", text):
            req.day_start = "13:30"
            trigger = {"type": "delay", "detail": "首日改为 13:30 开始", "day": 0}
        else:
            trigger = {"type": "generic", "detail": "按新约束整体重排", "day": None}

        base.frozen = frozen if trigger["type"] != "budget" else {}
        new, rounds = self._solve_with_reflection(req, base)
        new.version = old.version + 1
        new.metrics["budget_sim"] = budget_mod.summarize(new, req)
        diff = diff_plans(old, new)
        new.narrative = self._replan_narrative(old, new, trigger, diff)
        self.session.plan, self.session.request = new, req
        return {
            "reply": "\n".join(new.narrative),
            "intent": "replan",
            "plan": new.to_dict(),
            "before": old.to_dict(),
            "diff": diff,
            "trigger": trigger,
            "issues": [i.to_dict() for i in new.issues],
            "trace": new.trace,
            "metrics": new.metrics,
            "budget_sim": new.metrics.get("budget_sim", {}),
            "reflection_rounds": rounds,
        }

    def _parse_day_index(self, text: str) -> Optional[int]:
        cn = {"一": 0, "二": 1, "两": 2, "三": 2, "四": 3, "五": 4, "六": 5, "七": 6}
        m = re.search(r"第\s*([0-9一二两三四五六七])\s*天", text)
        if m:
            g = m.group(1)
            return int(g) - 1 if g.isdigit() else cn.get(g, 0)
        m = re.search(r"([0-9])\s*号|明天|后天", text)
        if "明天" in text:
            return 1
        return None

    def _find_poi_in_text(self, text: str, city: str = ""):
        pool = self.store.pois_of(city) if city else self.store.pois
        best = None
        for p in pool:
            if p.name and p.name in text:
                if best is None or len(p.name) > len(best.name):
                    best = p
        if best:
            return best
        # 简称匹配（如"世界之窗"→"深圳世界之窗"），只在目标城市内匹配，避免跨城串味
        for p in pool:
            core = re.sub(r"^(深圳|北京|上海|广州|香港|武汉|长沙|南京|苏州|成都|重庆|杭州)", "", p.name)
            if core and len(core) >= 3 and core in text:
                if best is None or len(core) > len(re.sub(r"^(深圳|北京|上海|广州|香港|武汉|长沙|南京|苏州|成都|重庆|杭州)", "", best.name)):
                    best = p
        return best

    # ------------------------------------------------------------------ 查询
    def _answer_query(self, text: str) -> dict:
        ctx_city = (self.session.request.city if self.session.request else "")
        poi = self._find_poi_in_text(text, ctx_city)
        if poi:
            prov_t = poi.sources.get("ticket")
            prov_h = poi.sources.get("hours")
            parts = [f"「{poi.name}」"]
            parts.append(f"门票：成人 {poi.ticket_adult:.0f} 元" + (f"、儿童 {poi.ticket_child:.0f} 元" if poi.ticket_child else "（儿童票未核实）"))
            hours = "；".join(f"{'/'.join('周' + '一二三四五六日'[d - 1] for d in h['days'])} {h['open']}-{h['close']}" for h in poi.hours)
            parts.append(f"开放时间：{hours}" if hours else "开放时间：未收录")
            parts.append(f"来源：{prov_t.source_name if prov_t else '未收录'}（{prov_t.fetched_at if prov_t else ''}）")
            parts.append(f"核验状态：{prov_t.badge if prov_t else '⚠ 未核实'}")
            if prov_t and prov_t.status != "verified":
                parts.append("提示：该票价未经本次核验，出行前请以景区官方渠道为准。")
            return self._reply("\n".join(parts), intent="query", poi=poi.to_dict())

        if self.session.plan and re.search(r"(多少钱|花费|预算|总价)", text):
            plan = self.session.plan
            total = plan.total_cost
            return self._reply(f"当前方案合计约 {total:.0f} 元（预算 {plan.request.budget:.0f} 元）。"
                               f"分项见预算表；其中未核实票价项已单独标注。", intent="query",
                               plan=plan.to_dict())
        return self._reply("我可以在数据层里查景点门票、开放时间与信息来源。请告诉我具体景点名，"
                           "或直接说「生成深圳3天亲子行程」。", intent="query")

    # ------------------------------------------------------------------ 话术
    def _reply(self, text: str, **kw) -> dict:
        out = {"reply": text, "intent": kw.pop("intent", "chat")}
        out.update(kw)
        return out

    # ------------------------------------------------------------------ LLM
    @staticmethod
    def _numbers(text: str) -> list[str]:
        return sorted(re.findall(r"\d+(?:\.\d+)?", text or ""))

    def _polish(self, lines: list[str]) -> list[str]:
        """让模型润色话术，但**数字必须一模一样**，否则退回原句。"""
        if not self.llm.available:
            return lines
        out = []
        for line in lines:
            polished = self.llm.polish(line)
            if polished and self._numbers(polished) == self._numbers(line):
                out.append(polished)
            else:
                out.append(line)
        return out

    def plan_from_request(self, req: TripRequest, opts: Optional[SolveOptions] = None):
        """跳过 NLU，直接用结构化需求求解（供"同步价格后重算"使用）。"""
        req = self._finalize_request(req)
        plan, rounds = self._solve_with_reflection(req, opts or SolveOptions())
        summary = budget_mod.summarize(plan, req)
        plan.metrics["budget_sim"] = summary
        plan.narrative = self._narrative(plan, summary)
        self.session.request, self.session.plan = req, plan
        return plan, rounds

    def sync_prices(self, poi_ids: list[str]) -> dict:
        """同步实时票价，并把新价格写回数据层；返回逐条结果与整体新鲜度。"""
        results = self.pricer.sync_many(poi_ids)
        applied = self.pricer.apply_cache_to_store()
        live = [r for r in results if r.get("status") == "live"]
        failed = [r for r in results if r.get("error")]
        return {
            "results": results,
            "applied": applied,
            "live": len(live),
            "failed": len(failed),
            "freshness": self.pricer.freshness(),
            "llm": self.llm.status(),
        }

    def _attach_live_weather(self, plan: Plan) -> None:
        """用 Open-Meteo 的实时预报覆盖离线快照；抓不到就保留快照并如实标注。

        只覆盖"有对应日期预报"的那些天，且要求整段天数都命中才算 live——
        半截实时半截快照最容易误导人。来源与抓取时间写进 metrics 与 issues。
        """
        from . import weather as wx

        if not config.flag("WEATHER_LIVE", True):
            return
        req = plan.request
        if not plan.days:
            return
        start_str = (req.start_date.isoformat() if hasattr(req.start_date, "isoformat")
                     else str(req.start_date))
        try:
            datetime.strptime(start_str, "%Y-%m-%d")
        except (ValueError, TypeError):
            return

        # 按天判断所属城市（多城联游时逐城取预报）
        city_of_day: dict[int, str] = {}
        for cell in plan.days:
            code = None
            for a in cell.activities:
                if a.poi_id:
                    p = self.store.by_id(a.poi_id)
                    if p:
                        code = p.city
                        break
            city_of_day[cell.index] = code or req.city

        cache: dict[str, dict[str, dict]] = {}
        live_days = 0
        fetched_at = ""
        for cell in plan.days:
            code = city_of_day[cell.index]
            city = self.store.city(code)
            if not city:
                continue
            if code not in cache:
                rows, source = wx.fetch(city.name, city.lat, city.lon, start_str, len(plan.days))
                cache[code] = {r["date"]: r for r in rows} if source == "live" else {}
            day_key = cell.day.isoformat() if hasattr(cell.day, "isoformat") else str(cell.day)
            row = cache[code].get(day_key)
            if not row:
                continue
            cell.weather = {
                "cond": row["cond"],
                "t_low": row["t_low"],
                "t_high": row["t_high"],
                "rain_prob": row["rain_prob"],
                "source": "live",
            }
            live_days += 1
            fetched_at = row.get("fetched_at") or fetched_at

        plan.metrics["weather_source"] = "live" if live_days else "snapshot"
        plan.metrics["weather_live_days"] = live_days
        if fetched_at:
            plan.metrics["weather_fetched_at"] = fetched_at
        if live_days:
            plan.issues.append(Issue(
                "R11", "info",
                f"天气已接入实时预报（Open-Meteo），{live_days}/{len(plan.days)} 天为实时数据，"
                f"更新于 {fetched_at[11:16] if len(fetched_at) > 16 else fetched_at}",
                fix="出发前 1 天再看一次，预报会更新"))
        else:
            plan.issues.append(Issue(
                "R11", "info", "实时天气不可用（网络或超出 7 天预报范围），当前展示离线气候快照",
                fix="出发前一周内再看，届时可拿到实时预报"))

    def _narrative(self, plan: Plan, summary: dict) -> list[str]:
        req = plan.request
        city = ("→".join(self.store.cities[c].name for c in req.cities) if getattr(req, "cities", None)
                else self.store.cities[req.city].name)
        n = plan.poi_count
        first = (f"已按「{'/'.join(req.prefs)}」偏好生成{city}{req.days}日行程：{n} 个景点，"
                 f"预计总花费 {plan.total_cost:.0f} 元（预算 {req.budget:.0f} 元，"
                 f"{'结余' if plan.total_cost <= req.budget else '超支'} "
                 f"{abs(req.budget - plan.total_cost):.0f} 元）。")
        second = (f"预算区间 {summary['low']:.0f}–{summary['high']:.0f} 元，"
                  f"超出预算的概率约 {summary['overrun_prob']:.0%}（蒙特卡洛 4000 次）。")
        prov = plan.provenance_report
        third = (f"数据核验：行程涉及 {prov.get('fields', 0)} 个票价/时间字段，"
                 f"其中 {prov.get('verified', 0)} 个已核验、{prov.get('unverified', 0)} 个标注「⚠ 未核实」，"
                 "请以景区官方渠道复核后再付款。")
        warns = [i for i in plan.issues if i.severity == "error"]
        fourth = ("需要你确认：" + "；".join(i.message for i in warns) + "。") if warns else "硬约束校验全部通过，行程可直接执行。"
        floor = plan.metrics.get("budget_floor", {})
        over_budget = any(i.rule == "R4" and i.severity == "error" for i in warns)
        if over_budget and floor:
            if req.budget < floor.get("total", 0):
                fourth = (f"预算不足：仅大交通 {floor['intercity']:.0f} + 住宿 {floor['lodging']:.0f} + "
                          f"餐饮 {floor['meals']:.0f} 的刚性支出就约 {floor['total']:.0f} 元，已超过你给的 "
                          f"{req.budget:.0f} 元。可选：① 预算提到 {floor['total'] + 800:.0f} 元左右；"
                          f"② 改为周边短途（广州/长沙/武汉）；③ 缩短到 {max(1, req.days - 1)} 天。")
            else:
                fourth = (f"已自动降级（换最便宜住宿、剔除高价门票）后仍超支 "
                          f"{plan.total_cost - req.budget:.0f} 元。刚性支出下限约 {floor['total']:.0f} 元，"
                          f"要压到 {req.budget:.0f} 元需要：① 减 1 晚住宿；② 换周边目的地；"
                          f"③ 把预算放宽到 {plan.total_cost:.0f} 元。请选一个方向，我立刻重排。")
        return [first, second, third, fourth, self._warn_line(plan)]

    @staticmethod
    def _warn_line(plan: Plan) -> str:
        # R8（票价未核实）在「来源核验」页集中展示，不在话术里重复刷屏
        warns = [i for i in plan.issues if i.severity == "warn" and i.rule not in ("R8",)]
        if not warns:
            return "提示：无高风险项；未核实票价已在「来源核验」页逐条列出。"
        seen, out = set(), []
        for i in warns:
            key = i.message[:18]
            if key in seen:
                continue
            seen.add(key)
            out.append(f"{i.rule}·{i.message}")
        return "需要注意：" + "；".join(out[:3]) + ("。" if len(out) <= 3 else " 等。")

    def _replan_narrative(self, old: Plan, new: Plan, trigger: dict, diff: list[dict]) -> list[str]:
        changed = [d for d in diff if d["action"] != "keep"]
        head = f"已根据「{trigger['detail']}」重排（v{new.version}），改动 {len(changed)} 处，其余 {len(diff) - len(changed)} 处保持不变。"
        body = "；".join(f"第{d['day'] + 1}天{d['action_cn']}「{d['title']}」" for d in changed[:6]) or "方案本身仍可行，未做改动。"
        cost = f"新方案合计 {new.total_cost:.0f} 元（原 {old.total_cost:.0f} 元，{'省' if new.total_cost <= old.total_cost else '增'} {abs(old.total_cost - new.total_cost):.0f} 元）。"
        tail = "调整理由：" + self._reason_text(trigger)
        return [head, body, cost, tail]

    @staticmethod
    def _reason_text(trigger: dict) -> str:
        return {
            "weather": "雨天优先保留室内点位（博物馆/美术馆），户外项目顺延到天气较好的日期，避免'看起来合理但走不动'。",
            "closure": "闭馆属于硬约束，必须替换为同区域、同类型且当日开放的备选点，避免增加跨区通勤。",
            "budget": "按'先降住宿档位、再换高价门票'的顺序压缩，优先保留体验差异大的点位。",
            "add_poi": "新增点会占用当日时间窗，需重算接驳与闭馆时间，必要时从当日移出低优先级的点。",
            "delay": "首日下午到达会压缩第1天可用时长，把户外大项目移到后两天，第1天改为轻量点位。",
        }.get(trigger["type"], "按新的约束重新求解 CSP，并保持未受影响的天不变。")


# ---------------------------------------------------------------- 方案差异对比
def diff_plans(old: Plan, new: Plan) -> list[dict]:
    def sig(plan: Plan) -> dict[tuple[int, str], tuple[int, int]]:
        out = {}
        for d in plan.days:
            for a in d.activities:
                if a.kind == "sight":
                    out[(d.index, a.poi_id)] = (a.start, a.end)
        return out

    so, sn = sig(old), sig(new)
    rows: list[dict] = []
    for (d, pid), (s, e) in sn.items():
        title = next(a.title for dd in new.days for a in dd.activities if a.kind == "sight" and a.poi_id == pid)
        if (d, pid) not in so:
            rows.append({"day": d, "poi_id": pid, "title": title, "action": "added", "action_cn": "新增",
                         "detail": "原方案未包含"})
        elif so[(d, pid)] != (s, e):
            rows.append({"day": d, "poi_id": pid, "title": title, "action": "shifted", "action_cn": "时段调整",
                         "detail": f"{so[(d, pid)][0] // 60:02d}:{so[(d, pid)][0] % 60:02d} → {s // 60:02d}:{s % 60:02d}"})
    for (d, pid), (s, e) in so.items():
        if (d, pid) not in sn:
            title = next(a.title for dd in old.days for a in dd.activities if a.kind == "sight" and a.poi_id == pid)
            rows.append({"day": d, "poi_id": pid, "title": title, "action": "removed", "action_cn": "移除",
                         "detail": "被替换"})
    rows.sort(key=lambda r: (r["day"], r["action"]))
    if not rows:
        rows.append({"day": 0, "poi_id": "", "title": "（无变化）", "action": "keep", "action_cn": "保持",
                     "detail": "约束未触发结构变化"})
    return rows
