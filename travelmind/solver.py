"""求解器：候选打分 → CSP 分日 → 路线排序（贪心/2-opt/Held-Karp）→ 时间轴模拟 → 预算。

算法与课程知识单元的对应
------------------------
* 搜索求解：日路线排序是带时间窗的开放 TSP，提供三种解法并保留对比数据；
* 约束满足（CSP）：POI→日期的分配用回溯搜索 + 前向检查 + 分支限界，约束包括
  开放日、日容量、体力上限、必去点、避雷标签；
* 逻辑推理：可执行性由规则校验器（validator.py）逐条判定，而不是由模型"感觉"；
* 不确定性：预算与天气分别用区间/蒙特卡洛与概率阈值处理（budget.py）。
"""
from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from itertools import permutations
from typing import Optional

from .data_loader import DataStore
from .intercity import IntercityOption, lookup as intercity_lookup
from .models import (
    Activity, BudgetLine, DayPlan, Issue, POI, Plan, TripRequest, haversine_km, mm2str, str2mm,
)
from .transport import estimate as leg_estimate

PACE_MAX_POI = {"relaxed": 3, "normal": 4, "intense": 5}
PACE_SLACK = {"relaxed": 60, "normal": 30, "intense": 0}

PREF_RULES = {
    "亲子": lambda p: p.kid_friendly,
    "摄影": lambda p: p.photo,
    "美食": lambda p: 1.0 if "美食" in p.tags else 0.25,
    "自然": lambda p: 1.0 if ({"自然", "海滨", "爬山", "观鸟"} & set(p.tags)) else 0.25,
    "人文": lambda p: 1.0 if ({"人文", "博物馆", "古城", "文创"} & set(p.tags)) else 0.2,
    "购物": lambda p: 1.0 if "购物" in p.tags else 0.2,
    "夜景": lambda p: 1.0 if "夜景" in p.tags else 0.2,
    "演出": lambda p: 1.0 if "演出" in p.tags else 0.2,
    "刺激": lambda p: 1.0 if "刺激" in p.tags else 0.2,
    "动物": lambda p: 1.0 if ({"动物"} & set(p.tags)) else 0.2,
}


@dataclass
class SolveOptions:
    weather_snapshot: Optional[str] = None
    weather_overrides: dict = field(default_factory=dict)
    exclude_pois: set[str] = field(default_factory=set)
    force_include: list[str] = field(default_factory=list)
    budget_override: Optional[float] = None
    must_go_override: Optional[list[str]] = None
    frozen: dict = field(default_factory=dict)   # {day_index: [poi_id, ...]} 重规划时冻结的天
    hotel_id: Optional[str] = None
    prefer_cheap_hotel: bool = False      # 预算吃紧时强制选同城最便宜的住宿
    reserve_ratio: float = 0.08           # 弹性预备金比例，预算修复时可以调低
    seed: int = 7
    compare_routes: bool = True


def _score(p: POI, req: TripRequest) -> float:
    """候选打分：偏好匹配 + 质量 + 新鲜度 - 拥挤/体力惩罚。"""
    pref = 0.0
    if req.prefs:
        vals = [PREF_RULES.get(t, lambda x: 0.3)(p) for t in req.prefs]
        pref = sum(vals) / len(vals)
    else:
        pref = 0.5
    rating_norm = max(0.0, min(1.0, (p.rating - 3.8) / 1.1))
    kid = p.kid_friendly if (req.children or req.elders) else p.kid_friendly * 0.6
    free_bonus = 1.0 if p.ticket_adult == 0 else 0.35
    stamina_pen = 0.0
    if req.children and p.stamina >= 4:
        stamina_pen += 0.25
    if req.elders and p.stamina >= 3:
        stamina_pen += 0.25
    crowd_pen = 0.12 * p.crowd
    w_pref, w_rating, w_photo, w_kid = 0.40, 0.22, 0.14, 0.10
    if "摄影" in req.prefs:
        w_photo, w_rating = 0.26, 0.18
    if "夜景" in req.prefs and "夜景" in p.tags:
        crowd_pen *= 0.6
    return (w_pref * pref + w_rating * rating_norm + w_photo * p.photo + w_kid * kid
            + 0.08 * free_bonus - crowd_pen - stamina_pen)


def _budget_ceiling_per_poi(req: TripRequest) -> float:
    """单个门票的软上限：门票总预算约占 22%。"""
    return max(80.0, req.budget * 0.22 / max(1, req.party_size()))


def candidate_pool(store: DataStore, req: TripRequest, opts: SolveOptions) -> tuple[list[POI], list[Issue]]:
    issues: list[Issue] = []
    city_pois = store.pois_of(req.city)
    avoid = set(req.avoid)
    ceiling = _budget_ceiling_per_poi(req)
    out: list[POI] = []
    must_ids = set()
    for name in (opts.must_go_override if opts.must_go_override is not None else req.must_go):
        hit = _match_poi(city_pois, name)
        if hit:
            must_ids.add(hit.id)
            req.must_go = [n for n in req.must_go if _match_poi(city_pois, n) is not hit] + [hit.name]
        else:
            issues.append(Issue("R5", "warn", f"必去点「{name}」在{city_pois[0].city if city_pois else ''}数据中未找到",
                                fix="请确认名称，或从候选库中选择"))
    for p in city_pois:
        if p.id in opts.exclude_pois:
            continue
        if avoid & set(p.tags):
            continue
        if p.ticket_adult > ceiling and p.id not in must_ids:
            continue
        if not any(p.open_on(req.weekday_of(d)) for d in range(req.days)):
            issues.append(Issue("R2", "info", f"「{p.name}」在行程期内均不开放，已排除"))
            continue
        out.append(p)
    for mid in must_ids:
        p = store.by_id(mid)
        if p and p not in out:
            out.append(p)
    out.sort(key=lambda p: _score(p, req), reverse=True)
    return out, issues


def _match_poi(pool: list[POI], name: str) -> Optional[POI]:
    if not name:
        return None
    for p in pool:
        if name == p.id or name == p.name:
            return p
    for p in pool:
        if name and (name in p.name or p.name in name):
            return p
    return None


# --------------------------------------------------------------------------- CSP
class _DayCSP:
    """POI → 日期的约束满足分配（回溯 + 前向检查 + 分支限界）。"""

    def __init__(self, cands: list[POI], req: TripRequest, weather: list[dict], cap_min: int):
        self.cands = cands
        self.req = req
        self.weather = weather
        self.cap = cap_min
        self.max_n = PACE_MAX_POI.get(req.pace, 4)
        self.used_min = [0] * req.days
        self.count = [0] * req.days
        self.sum_lat = [0.0] * req.days
        self.sum_lon = [0.0] * req.days
        self.assigned: dict[str, int] = {}
        self.best: Optional[dict[str, int]] = None
        self.best_score = -1e9
        self.nodes = 0
        self.node_cap = 30000

    def domain(self, p: POI) -> list[int]:
        return [d for d in range(self.req.days) if p.open_on(self.req.weekday_of(d))]

    def _fits(self, p: POI, d: int) -> bool:
        if self.count[d] >= self.max_n:
            return False
        need = p.duration_min + (25 * self.count[d])      # 粗略接驳留白
        if self.used_min[d] + need > self.cap:
            return False
        # 地理硬约束：当日已有点位时，不允许再塞一个"横穿全城"的点
        if self.count[d] > 0:
            clat = self.sum_lat[d] / self.count[d]
            clon = self.sum_lon[d] / self.count[d]
            if haversine_km(clat, clon, p.lat, p.lon) > 38:
                return False
        return True

    def _local_score(self, p: POI, d: int) -> float:
        s = _score(p, self.req)
        w = self.weather[d] if d < len(self.weather) else {}
        if w.get("rain_prob", 0) >= 0.6:
            s += 0.45 if p.indoor else -0.55
        if p.ticket_adult == 0:
            s += 0.05
        # 地理聚合：与当日已有景点的重心越远，扣分越多（避免"一天横穿全城"）
        if self.count[d] > 0:
            clat = self.sum_lat[d] / self.count[d]
            clon = self.sum_lon[d] / self.count[d]
            dist = haversine_km(clat, clon, p.lat, p.lon)
            s -= min(1.3, dist / 22.0 * 0.9)
        return s

    def solve(self) -> dict[str, int]:
        order = sorted(self.cands, key=lambda p: len(self.domain(p)))
        total = sum(max(0.0, _score(p, self.req)) for p in self.cands)
        self._dfs(0, order, 0.0, total)
        return self.best or {}

    def _dfs(self, i: int, order: list[POI], cur: float, remain_ub: float) -> None:
        self.nodes += 1
        if self.nodes > self.node_cap:
            return
        if i == len(order):
            if cur > self.best_score:
                self.best_score = cur
                self.best = dict(self.assigned)
            return
        if cur + remain_ub <= self.best_score:
            return
        p = order[i]
        rest = remain_ub - max(0.0, _score(p, self.req))
        dom = [d for d in self.domain(p) if self._fits(p, d)]
        if not dom:
            self._dfs(i + 1, order, cur, rest)      # 放弃该点
            return
        # 值排序：局部分数高者优先（LCV 的启发式变体）
        scores = {d: self._local_score(p, d) for d in dom}
        for d in sorted(dom, key=lambda d: scores[d], reverse=True):
            self.assigned[p.id] = d
            self.used_min[d] += p.duration_min + 25 * self.count[d]
            self.count[d] += 1
            self.sum_lat[d] += p.lat
            self.sum_lon[d] += p.lon
            self._dfs(i + 1, order, cur + scores[d], rest)
            self.sum_lon[d] -= p.lon
            self.sum_lat[d] -= p.lat
            self.count[d] -= 1
            self.used_min[d] -= p.duration_min + 25 * self.count[d]
            del self.assigned[p.id]
        self._dfs(i + 1, order, cur, rest)          # 也允许放弃


# --------------------------------------------------------------- 路线排序（TSP）
def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return haversine_km(a[0], a[1], b[0], b[1])


def route_greedy(points: list[POI], start: tuple[float, float]) -> list[POI]:
    left = list(points)
    cur = start
    out = []
    while left:
        nxt = min(left, key=lambda p: _dist(cur, (p.lat, p.lon)))
        out.append(nxt)
        left.remove(nxt)
        cur = (nxt.lat, nxt.lon)
    return out


def route_two_opt(points: list[POI], start: tuple[float, float]) -> list[POI]:
    best = route_greedy(points, start)
    improved = True
    while improved:
        improved = False
        for i in range(len(best) - 1):
            for j in range(i + 1, len(best)):
                cand = best[:i] + best[i:j + 1][::-1] + best[j + 1:]
                if _route_len(cand, start) + 1e-6 < _route_len(best, start):
                    best = cand
                    improved = True
    return best


def _route_len(order: list[POI], start: tuple[float, float]) -> float:
    total = 0.0
    cur = start
    for p in order:
        total += _dist(cur, (p.lat, p.lon))
        cur = (p.lat, p.lon)
    return total


def route_dp(points: list[POI], start: tuple[float, float]) -> list[POI]:
    """Held-Karp 动态规划：n≤10 时给最优解。"""
    n = len(points)
    if n == 0:
        return []
    if n > 10:
        return route_two_opt(points, start)
    d0 = [_dist(start, (p.lat, p.lon)) for p in points]
    d = [[_dist((points[i].lat, points[i].lon), (points[j].lat, points[j].lon)) for j in range(n)] for i in range(n)]
    INF = 1e18
    dp = [[INF] * n for _ in range(1 << n)]
    parent = [[-1] * n for _ in range(1 << n)]
    for i in range(n):
        dp[1 << i][i] = d0[i]
    for mask in range(1 << n):
        for last in range(n):
            if dp[mask][last] >= INF:
                continue
            for nxt in range(n):
                if mask >> nxt & 1:
                    continue
                nm = mask | (1 << nxt)
                val = dp[mask][last] + d[last][nxt]
                if val < dp[nm][nxt]:
                    dp[nm][nxt] = val
                    parent[nm][nxt] = last
    full = (1 << n) - 1
    last = min(range(n), key=lambda i: dp[full][i])
    order_idx = []
    mask = full
    while last != -1:
        order_idx.append(last)
        prev = parent[mask][last]
        mask ^= (1 << last)
        last = prev
    order_idx.reverse()
    return [points[i] for i in order_idx]


# ------------------------------------------------------------- 时间轴与单日计划
MEAL_MIN = 50
LUNCH_WINDOW = (11 * 60, 13 * 60 + 30)
DINNER_WINDOW = (17 * 60, 19 * 60 + 30)


def simulate_day(
    index: int,
    day: date,
    ordered: list[POI],
    req: TripRequest,
    weather: dict,
    start_xy: tuple[float, float],
    start_label: str,
    hotel: Optional[dict] = None,
) -> tuple[DayPlan, list[Issue]]:
    issues: list[Issue] = []
    dp = DayPlan(index=index, day=day, weather=weather)
    t = str2mm(req.day_start)
    end_limit = str2mm(req.day_end)
    prev_xy = start_xy
    eaten_lunch = eaten_dinner = False
    total_ticket = 0.0
    active = travel = 0

    def add_meal(which: str, at: int) -> int:
        title = "午餐" if which == "lunch" else "晚餐"
        cost = (90 if which == "lunch" else 110) * req.party_size()
        act = Activity("meal", title, at, at + MEAL_MIN, cost=cost,
                       cost_items=[{"item": f"{title}（人均{'90' if which == 'lunch' else '110'}元·估算）", "amount": cost}],
                       flag="≈ 餐饮为估算值")
        dp.activities.append(act)
        return at + MEAL_MIN

    for k, p in enumerate(ordered):
        leg = leg_estimate(prev_xy, p)
        arrive = t + leg.minutes
        win = p.open_window(day.weekday())
        if win is None:
            issues.append(Issue("R2", "error", f"「{p.name}」在{dp.weekday_cn}闭馆却被排入", day=index))
            continue
        start = max(arrive, win[0])
        limit = min(win[1], end_limit)
        # 夜景类点位：摄影/夜景偏好下推到 17:30 之后。空档超过 1 小时就补一段
        # “自由活动（回酒店休息/提前吃晚饭）”，避免出现下午三点干等到六点的时间轴。
        if (("夜景" in req.prefs or "摄影" in req.prefs) and "夜景" in p.tags
                and k == len(ordered) - 1
                and start < 17 * 60 + 30
                and 17 * 60 + 30 + p.duration_min <= limit
                and (17 * 60 + 30 - start) <= 300):
            if 17 * 60 + 30 - start > 60:
                rest = Activity("rest", "自由活动（回酒店休息 / 提前吃晚饭）", start, 17 * 60 + 30,
                                note="为夜景留出时间，也可以就近找地方吃饭")
                dp.activities.append(rest)
            start = 17 * 60 + 30
        if start + p.duration_min > limit:
            slack = limit - start
            issues.append(Issue("R1", "warn",
                                f"「{p.name}」当日可用时间不足（需{p.duration_min}分钟，仅剩{max(0, slack)}分钟），已跳过",
                                fix="压缩游玩时长或改到其他日期", day=index))
            continue
        # 用餐插入：只在"加了饭点后仍然来得及"时才插，避免出现"吃了饭却逛不了"的空转
        if (not eaten_lunch and LUNCH_WINDOW[0] <= start <= LUNCH_WINDOW[1]
                and start + MEAL_MIN + p.duration_min <= limit):
            start = add_meal("lunch", start)
            eaten_lunch = True
            t = start
        elif (not eaten_dinner and DINNER_WINDOW[0] <= start <= DINNER_WINDOW[1]
              and start + MEAL_MIN + p.duration_min <= limit):
            start = add_meal("dinner", start)
            eaten_dinner = True
            t = start
        end = start + p.duration_min
        ticket = p.ticket_adult * req.adults + p.ticket_child * req.children + p.ticket_adult * req.elders
        total_ticket += ticket
        flag = ""
        ps = p.sources.get("ticket")
        if ticket > 0 and ps and ps.status in ("unverified", "estimated"):
            flag = "⚠ 票价未核实"
        act = Activity(
            kind="sight", title=p.name, start=start, end=end, poi_id=p.id,
            travel_min=leg.minutes, travel_mode=leg.mode, cost=ticket,
            cost_items=[{"item": f"门票 {int(ticket)} 元", "amount": ticket}] if ticket else [],
            flag=flag,
            note=(f"{p.desc}" if p.desc else "") + (f"（接驳≈{leg.minutes}分钟·{leg.mode}）" if leg.minutes else ""),
        )
        dp.activities.append(act)
        active += p.duration_min
        travel += leg.minutes
        t = end
        prev_xy = (p.lat, p.lon)

    if not eaten_lunch and any(a.kind == "sight" for a in dp.activities):
        # 午餐补位：某景点跨过 12:00，就在它结束后接一顿饭（只在时间够时才插）
        for a in dp.activities:
            if a.kind == "sight" and a.start <= 12 * 60 <= a.end:
                nxt = [x.start for x in dp.activities if x.start >= a.end]
                if (not nxt or nxt[0] - a.end >= 30) and a.end + 35 <= end_limit:
                    cost = 90 * req.party_size()
                    meal = Activity("meal", "午餐（晚）", a.end, a.end + 35, cost=cost,
                                    cost_items=[{"item": "午餐（人均90元·估算）", "amount": cost}],
                                    flag="≈ 餐饮为估算值")
                    dp.activities.append(meal)
                    dp.activities.sort(key=lambda x: x.start)
                break
    if hotel and index < req.days - 1:
        dp.lodging = dict(hotel)
        dp.cost = round(total_ticket, 1)
    dp.cost = round(total_ticket, 1)
    dp.active_min = active
    dp.travel_min = travel
    if weather.get("rain_prob", 0) >= 0.6:
        dp.notes.append("当日降水概率高，已优先安排室内点位")
    if t > end_limit:
        issues.append(Issue("R3", "warn", f"第{index + 1}天超出日终时间 {mm2str(t)}", day=index))
    return dp, issues


# --------------------------------------------------------------------- 预算核算
def build_budget(
    req: TripRequest,
    days: list[DayPlan],
    hotel: Optional[dict],
    inter: Optional[IntercityOption],
    store: DataStore,
    reserve_ratio: float = 0.08,
) -> list[BudgetLine]:
    lines: list[BudgetLine] = []
    party = req.party_size()

    if inter and inter.price_high > 0:
        lo, hi = inter.price_low * party, inter.price_high * party
        lines.append(BudgetLine("大交通", f"{inter.mode} 往返（{party}人）", round((lo + hi) / 2 * 2, 0),
                                f"单程 {lo:.0f}–{hi:.0f} 元/人 × 2 程", "≈ 估算"))
    nights = max(0, req.days - 1) + int(getattr(req, "extra_nights", 0) or 0)
    if hotel and nights:
        rooms = math.ceil(party / 2)
        amt = hotel["price"] * nights * rooms
        lines.append(BudgetLine("住宿", f"{hotel['name']} {nights}晚×{rooms}间", amt,
                                f"{hotel['price']}元/间夜（示例价，未核实）", "⚠ 未核实"))

    ticket_total = sum(a.cost for d in days for a in d.activities if a.kind == "sight")
    lines.append(BudgetLine("门票", "景点门票合计", round(ticket_total, 0),
                            "按行程单逐项累加，未核实项按标价计", "⚠/≈ 混合"))

    meal_per_day = (150 if "美食" in req.prefs else 120)
    meal = meal_per_day * party * req.days
    lines.append(BudgetLine("餐饮", f"{req.days}天×{party}人×{meal_per_day}元", meal,
                            "正餐+小吃人均估算", "≈ 估算"))

    inner = 0.0
    for d in days:
        for a in d.activities:
            if a.kind == "sight":
                inner += 4 * party + 12
    lines.append(BudgetLine("市内交通", "地铁/打车分摊", round(inner, 0), "按每日接驳次数估算", "≈ 估算"))

    subtotal = sum(l.amount for l in lines)
    reserve = round(subtotal * (0.0 if reserve_ratio is None else reserve_ratio), 0)
    lines.append(BudgetLine("弹性预备金", "突发/浮动 8%", reserve, "门票与住宿价格波动、临时打车", "≈ 估算"))
    return lines


# ------------------------------------------------------------------------ 主求解
def solve(
    req: TripRequest,
    store: DataStore,
    opts: Optional[SolveOptions] = None,
    prev_plan: Optional[Plan] = None,
) -> Plan:
    t0 = time.perf_counter()
    opts = opts or SolveOptions()
    random.seed(opts.seed)
    trace: list[dict] = []
    issues: list[Issue] = []

    city = store.cities[req.city]
    dates = [req.start_date + timedelta(days=i) for i in range(req.days)]
    weather = store.weather(req.city, dates, opts.weather_snapshot, opts.weather_overrides)

    cands, pool_issues = candidate_pool(store, req, opts)
    issues.extend(pool_issues)
    trace.append({"step": "candidate_pool", "detail": f"{len(cands)} 个候选（已剔除避雷/闭馆/超预算）",
                  "count": len(cands)})

    key = 15          # 每个候选点进入 CSP 的规模
    shortlist = cands[: max(key, req.days * 5)]
    cap = int((req.max_daily_hours * 60) - 90 - PACE_SLACK.get(req.pace, 30))
    csp = _DayCSP(shortlist, req, weather, cap)
    assign = csp.solve()
    trace.append({"step": "csp_assign", "detail": f"回溯节点 {csp.nodes}，分配 {len(assign)} 个点",
                  "nodes": csp.nodes, "assigned": len(assign)})

    hotel = None
    if opts.hotel_id:
        hotel = next((h for h in store.hotels if h.get("id") == opts.hotel_id), None)
    if hotel is None:
        hotel = pick_hotel(store, req, shortlist)
    # 预算偏紧时默认降到最便宜的一档住宿（"先降住宿、再减门票"的降级顺序）
    if hotel and (opts.prefer_cheap_hotel or req.budget <= 4500) and not opts.hotel_id:
        same_city = [h for h in store.hotels if h.get("city") == req.city]
        if same_city:
            hotel = min(same_city, key=lambda h: h["price"])
    hub_xy = (city.lat, city.lon)
    start_label = city.default_hub or "市中心"

    by_day: dict[int, list[POI]] = {d: [] for d in range(req.days)}
    for pid, d in assign.items():
        p = store.by_id(pid)
        if p:
            by_day[d].append(p)

    # 重规划：冻结未受影响的天，保证"只改该改的地方"
    if opts.frozen:
        frozen_ids: set[str] = set()
        for d, ids in opts.frozen.items():
            if d >= req.days:
                continue
            keep = []
            for pid in ids:
                p = store.by_id(pid)
                if p and pid not in opts.exclude_pois and p.open_on(req.weekday_of(d)):
                    keep.append(p)
                    frozen_ids.add(pid)
            by_day[d] = keep
        for d in range(req.days):
            if d in opts.frozen:
                continue
            by_day[d] = [p for p in by_day[d] if p.id not in frozen_ids]
        trace.append({"step": "frozen_days", "detail": f"冻结 {sorted(opts.frozen)} 天，仅重排其余天"})

    # 必去兜底
    for name in req.must_go:
        p = _match_poi(store.pois_of(req.city), name)
        if not p:
            continue
        if any(a.poi_id == p.id for d in by_day.values() for a in []):
            continue
        if not any(p in v for v in by_day.values()):
            target = min(range(req.days), key=lambda d: len(by_day[d]))
            by_day[target].append(p)
            issues.append(Issue("R5", "info", f"必去点「{p.name}」已兜底排入第{target + 1}天"))

    route_stats = {"greedy": 0.0, "two_opt": 0.0, "dp": 0.0}
    day_plans: list[DayPlan] = []
    used_ids = {p.id for lst in by_day.values() for p in lst}

    def fill_gap(order: list[POI], d: int) -> list[POI]:
        """早上出现 1.5 小时以上空档（例如首站 12:00 才开门）时，补一个顺路的早开点位。

        含必去点的那一天不补：必去点是硬约束，宁可留空档也不能把它挤出时间窗。
        """
        if not order:
            return order
        if any(p.name in req.must_go or p.id in {q.id for q in shortlist if q.name in req.must_go} for p in order):
            return order
        first = order[0]
        win = first.open_window(dates[d].weekday())
        if not win:
            return order
        arrive = str2mm(req.day_start) + leg_estimate(hub_xy, first).minutes
        idle = win[0] - arrive
        if idle < 75:
            return order
        best, best_s = None, 0.0
        for p in store.pois_of(req.city):
            if p.id in used_ids or p.id in opts.exclude_pois:
                continue
            w = p.open_window(dates[d].weekday())
            if not w or w[0] > str2mm(req.day_start) + 30:
                continue
            if p.duration_min + 25 > idle:
                continue
            if haversine_km(p.lat, p.lon, first.lat, first.lon) > 26:
                continue
            s = _score(p, req)
            if s > best_s:
                best, best_s = p, s
        if best:
            used_ids.add(best.id)
            trace.append({"step": "fill_gap", "day": d + 1,
                          "detail": f"首站 {mm2str(win[0])} 开门，补入「{best.name}」填早间空档"})
            return [best] + order
        return order

    for d in range(req.days):
        pts = by_day[d]
        if not pts:
            # 空天兜底：从候选里挑 1 个当日开放、评分最高的点
            pool = [p for p in cands if p.id not in used_ids and p.open_on(req.weekday_of(d))]
            if pool:
                pts = [pool[0]]
                by_day[d] = pts
                used_ids.add(pool[0].id)
                issues.append(Issue("R3", "info", f"第{d + 1}天空档，已补入「{pool[0].name}」"))
            else:
                issues.append(Issue("R3", "warn", f"第{d + 1}天没有可用景点", fix="放宽预算/增加天数"))
                day_plans.append(DayPlan(index=d, day=dates[d], weather=weather[d]))
                continue
        start_xy = hub_xy
        methods = {"greedy": route_greedy, "two_opt": route_two_opt, "dp": route_dp}
        best_order, best_len, best_name = None, 1e18, ""
        for name, fn in methods.items():
            order = fn(pts, start_xy)
            length = _route_len(order, start_xy)
            route_stats[name] += length
            if length < best_len:
                best_order, best_len, best_name = order, length, name
        trace.append({"step": "route_order", "day": d + 1, "method": best_name,
                      "km": round(best_len, 1), "order": [p.name for p in best_order]})

        # 时间轴不可行时：剔除最差点，再尝试补位
        order = list(best_order)
        # 夜景点（观景台/夜景）排到最后，符合"白天逛、傍晚拍"的常识
        if any("夜景" in p.tags for p in order):
            order = ([p for p in order if "夜景" not in p.tags]
                     + [p for p in order if "夜景" in p.tags])
        order = fill_gap(order, d)
        final_issues: list[Issue] = []
        for _attempt in range(4):
            dp, dissues = simulate_day(d, dates[d], order, req, weather[d], start_xy,
                                       start_label, hotel)
            # 只保留"最后成功那一次"的提示：前面试错轮次的警告不再往外抛，
            # 否则会出现"某个点既在行程里、又被提示已跳过"的自相矛盾。
            final_issues = dissues
            hard = [i for i in dissues if i.severity == "error"]
            dropped = {i.message.split("「")[1].split("」")[0] for i in hard if "「" in i.message}
            if not dropped:
                break
            order = [p for p in order if p.name not in dropped]
            if not order:
                break
        issues.extend(final_issues)
        if order and not any(a.kind == "sight" for a in dp.activities):
            issues.append(Issue("R1", "warn", f"第{d + 1}天无可执行景点", day=d))
        day_plans.append(dp)

    # 必去点兜底二：若模拟阶段把它挤掉了，单独为它找一天重建时间轴
    for name in req.must_go:
        p = _match_poi(store.pois_of(req.city), name)
        if not p:
            continue
        present = any(a.poi_id == p.id for dp in day_plans for a in dp.activities)
        if present:
            continue
        placed = False
        for d in range(req.days):
            others = [a.poi_id for a in day_plans[d].activities if a.kind == "sight" and a.poi_id != p.id]
            order = [p] + [store.by_id(x) for x in others if store.by_id(x)]
            dp2, _ = simulate_day(d, dates[d], order, req, weather[d], hub_xy, start_label, hotel)
            if any(a.poi_id == p.id for a in dp2.activities):
                day_plans[d] = dp2
                # 之前某天尝试时留下的"已跳过"提示要清掉，否则会出现
                # "既在行程里、又被提示已跳过"的自相矛盾
                issues[:] = [i for i in issues
                             if not (p.name in i.message and ("已跳过" in i.message or "移出" in i.message))]
                issues.append(Issue("R5", "info", f"必去点「{p.name}」调整到第{d + 1}天重新排入"))
                placed = True
                break
        if not placed:
            issues.append(Issue("R5", "error", f"必去点「{p.name}」在 {req.days} 天内无法排入",
                                fix="增加天数或压缩其他点位"))

    budget = build_budget(req, day_plans, hotel, _pick_intercity(req, store), store,
                       reserve_ratio=opts.reserve_ratio)

    total = sum(b.amount for b in budget)
    if total > req.budget:
        issues.append(Issue("R4", "error", f"预算超支 {total - req.budget:.0f} 元（合计 {total:.0f} / 上限 {req.budget:.0f}）",
                            fix="替换高价门票、减少1晚住宿或改用高铁二等座"))
    else:
        issues.append(Issue("R4", "info", f"预算结余 {req.budget - total:.0f} 元"))

    metrics = {
        "poi_count": sum(1 for d in day_plans for a in d.activities if a.kind == "sight"),
        "active_minutes": sum(d.active_min for d in day_plans),
        "travel_minutes": sum(d.travel_min for d in day_plans),
        "total_cost": round(total, 1),
        "budget": req.budget,
        "budget_use": round(total / req.budget, 3) if req.budget else 0,
        "route_km": {k: round(v, 1) for k, v in route_stats.items()},
        "solver_ms": round((time.perf_counter() - t0) * 1000, 1),
        "csp_nodes": csp.nodes,
        "provenance": provenance_summary(day_plans, store),
    }

    plan = Plan(
        request=req, days=day_plans, budget=budget, issues=issues, trace=trace,
        metrics=metrics, title=f"{city.name}{req.days}日行程（{'/'.join(req.prefs) or '综合'}）",
        version=1,
    )
    plan.provenance_report = metrics["provenance"]
    return plan


def solve_multi(req: TripRequest, store: DataStore, opts: Optional[SolveOptions] = None) -> Plan:
    """多城联游：按天数切段，每段单独求解，再拼成一张联程行程单。

    跨城日的大交通由第二段的 origin_city 自动带出（A→B 的高铁/航班区间），
    第一天与最后一天仍按出发地往返计算。
    """
    cities = [c for c in (getattr(req, "cities", None) or []) if c in store.cities]
    if len(cities) <= 1:
        return solve(req, store, opts)

    n = min(len(cities), max(1, req.days))
    cities = cities[:n]
    cd = list(getattr(req, "city_days", None) or [])
    if len(cd) >= n and sum(cd[:n]) == req.days:
        alloc = cd[:n]
    else:
        base, extra = divmod(req.days, n)
        alloc = [base + (1 if i < extra else 0) for i in range(n)]
    opts = opts or SolveOptions()

    plans: list[Plan] = []
    offset = 0
    prev_city = req.origin_city or cities[0]
    for i, (code, dcount) in enumerate(zip(cities, alloc)):
        sub = replace(req, city=code, cities=[], days=dcount,
                      start_date=req.start_date + timedelta(days=offset),
                      origin_city=prev_city, extra_nights=1 if i < n - 1 else 0)
        sub.must_go = [m for m in req.must_go if _match_poi(store.pois_of(code), m)]
        sub_opts = SolveOptions(weather_snapshot=opts.weather_snapshot,
                                weather_overrides=dict(opts.weather_overrides or {}),
                                exclude_pois=set(opts.exclude_pois or set()),
                                force_include=list(opts.force_include or []),
                                budget_override=opts.budget_override,
                                # 预算修复的两个开关必须传下去，否则多城时只有第一段生效
                                prefer_cheap_hotel=opts.prefer_cheap_hotel,
                                reserve_ratio=opts.reserve_ratio,
                                frozen={}, seed=opts.seed)
        plans.append(solve(sub, store, sub_opts))
        offset += dcount
        prev_city = code

    days: list[DayPlan] = []
    budget: list[BudgetLine] = []
    issues: list[Issue] = []
    trace: list[dict] = []
    for idx, p in enumerate(plans):
        seg_offset = sum(len(q.days) for q in plans[:idx])
        for dp in p.days:
            dp.index = len(days)
            days.append(dp)
        budget.extend(p.budget)
        for it in p.issues:
            if it.rule == "R4":
                continue          # 分段预算不参与全局判定
            if it.day is not None:
                it.day += seg_offset
            issues.append(it)
        trace.append({"step": "segment", "detail":
                      f"第 {idx + 1} 段：{store.cities[p.request.city].name} {p.request.days} 天"})
        trace.extend(p.trace)

    total = sum(b.amount for b in budget)
    if total > req.budget:
        issues.append(Issue("R4", "error",
                            f"预算超支 {total - req.budget:.0f} 元（合计 {total:.0f} / 上限 {req.budget:.0f}）",
                            fix="替换高价门票、减少 1 晚住宿或改用高铁二等座"))
    else:
        issues.append(Issue("R4", "info", f"预算结余 {req.budget - total:.0f} 元"))

    prov = provenance_summary(days, store)
    metrics = {
        "poi_count": sum(1 for d in days for a in d.activities if a.kind == "sight"),
        "active_minutes": sum(d.active_min for d in days),
        "travel_minutes": sum(d.travel_min for d in days),
        "total_cost": round(total, 1),
        "budget": req.budget,
        "budget_use": round(total / req.budget, 3) if req.budget else 0,
        "route_km": {},
        "solver_ms": round(sum(p.metrics.get("solver_ms", 0) for p in plans), 1),
        "csp_nodes": sum(p.metrics.get("csp_nodes", 0) for p in plans),
        "provenance": prov,
        "segments": [{"city": p.request.city, "days": p.request.days} for p in plans],
    }
    name = "→".join(store.cities[c].name for c in cities)
    plan = Plan(request=req, days=days, budget=budget, issues=issues, trace=trace,
                metrics=metrics, title=f"{name} {req.days}日联游（{'/'.join(req.prefs) or '综合'}）",
                version=1)
    plan.provenance_report = prov
    return plan


def _pick_intercity(req: TripRequest, store: DataStore) -> Optional[IntercityOption]:
    opts = intercity_lookup(req.origin_city, req.city) if getattr(req, "origin_city", "") else []
    if not opts:
        return None
    # 默认取高铁（若有），否则取第一项
    for o in opts:
        if o.mode == "高铁":
            return o
    return opts[0]


def pick_hotel(store: DataStore, req: TripRequest, shortlist: list[POI]) -> Optional[dict]:
    hotels = [h for h in store.hotels if h.get("city") == req.city]
    if not hotels:
        hotels = store.hotels
    if not hotels:
        return None
    city = store.cities[req.city]
    if not shortlist:
        return hotels[0]
    # 以候选点重心为参照，选距离最近的酒店区域
    lat = sum(p.lat for p in shortlist) / len(shortlist)
    lon = sum(p.lon for p in shortlist) / len(shortlist)
    area_xy = {
        "福田CBD": (22.5410, 114.0570), "南山海岸城": (22.5170, 113.9330),
        "大鹏较场尾": (22.5900, 114.4980), "市中心": (city.lat, city.lon),
    }
    best, best_d = None, 1e9
    for h in hotels:
        xy = area_xy.get(h["area"], (city.lat, city.lon))
        d = haversine_km(lat, lon, xy[0], xy[1])
        # 预算越紧，越偏向低价
        price_pen = h["price"] / max(1.0, req.budget) * 200
        if d + price_pen < best_d:
            best, best_d = h, d + price_pen
    return best


def min_cost_estimate(req: TripRequest, store: DataStore) -> dict:
    """刚性支出下界：最便宜大交通 + 最便宜住宿 + 餐饮 + 门票下限。

    用途：当用户预算低于这个下界时，说明"不是行程没排好，而是预算本身不够"，
    系统要如实告知并给出可执行选项，而不是硬排一个超支方案。
    """
    party = req.party_size()
    inter = intercity_lookup(req.origin_city, req.city)
    inter_min = min((o.price_low for o in inter), default=0) * party * 2
    hotels = [h for h in store.hotels if h.get("city") == req.city] or store.hotels
    hotel_min = min((h["price"] for h in hotels), default=0) * max(0, req.days - 1) * max(1, math.ceil(party / 2))
    meal_min = 80 * party * req.days
    ticket_min = 0.0
    fixed = inter_min + hotel_min + meal_min
    return {
        "intercity": round(inter_min, 0),
        "lodging": round(hotel_min, 0),
        "meals": round(meal_min, 0),
        "tickets": ticket_min,
        "total": round(fixed + ticket_min, 0),
        "note": "仅含大交通+住宿+餐饮的下界，不含门票与市内交通",
    }


def provenance_summary(days: list[DayPlan], store: DataStore) -> dict:
    total = verified = unverified = 0
    for d in days:
        for a in d.activities:
            if a.kind != "sight":
                continue
            p = store.by_id(a.poi_id)
            if not p:
                continue
            for key in ("ticket", "hours"):
                total += 1
                prov = p.sources.get(key)
                if prov and prov.status == "verified":
                    verified += 1
                else:
                    unverified += 1
    return {
        "fields": total,
        "verified": verified,
        "unverified": unverified,
        "coverage": round(verified / total, 3) if total else 0.0,
        "disclaimer": "行程单中带 ⚠ 的票价/时间未经核验，出行前须以官方渠道复核",
    }
