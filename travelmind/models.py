"""核心数据模型：来源可信度(Provenance)、POI、需求(TripRequest)、行程(Plan)。

设计要点
--------
1. 每一个"事实型字段"(门票、开放时间、坐标、评分)都必须携带 ``Provenance``，
   记录来源名称、URL、抓取时间、核验状态与置信度。这样"模型不得生成价格与
   营业时间"这条硬性要求才能被代码强制，而不是靠提示词自觉。
2. 时间统一用"当日分钟数"(int) 表示，避免 datetime/timedelta 混算带来的时区问题。
3. 所有对象可 JSON 序列化，便于 Web 前端、测试集与报告复用同一份结果。
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, time, timedelta
from typing import Any, Optional

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

# 来源分级：官方 > 政府/景区公告 > OTA/媒体 > 估算
SOURCE_TIERS = {
    "official": 0.95,
    "government": 0.95,
    "scenic": 0.90,
    "ota": 0.75,
    "media": 0.60,
    "user": 0.50,
    "live": 0.90,
    "estimate": 0.35,
    "model": 0.00,
}

STATUS_CN = {
    "verified": "已核验",
    "stale": "已过期待复核",
    "unverified": "未核实",
    "estimated": "估算",
    "conflict": "来源冲突",
    "live": "实时同步",
}


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class Provenance:
    """一条事实字段的"出处档案"。"""

    source_name: str
    tier: str = "unverified"          # official/government/scenic/ota/media/user/estimate
    url: str = ""
    fetched_at: str = ""
    status: str = "unverified"        # verified/stale/unverified/estimated/conflict
    confidence: float = 0.3
    note: str = ""

    def __post_init__(self) -> None:
        if not self.confidence:
            self.confidence = SOURCE_TIERS.get(self.tier, 0.3)

    @property
    def badge(self) -> str:
        icon = {"verified": "✔", "live": "◉", "stale": "◐", "unverified": "⚠", "estimated": "≈", "conflict": "✖"}.get(self.status, "⚠")
        return f"{icon} {STATUS_CN.get(self.status, '未核实')}"

    def age_days(self, ref: Optional[date] = None) -> Optional[int]:
        if not self.fetched_at:
            return None
        try:
            d = datetime.fromisoformat(self.fetched_at).date()
        except ValueError:
            return None
        return ((ref or date.today()) - d).days

    def is_usable(self, max_age_days: int = 400) -> bool:
        """能否直接用于行程单（过期数据要降级为"待复核"）。"""
        if self.status not in ("verified", "stale"):
            return False
        age = self.age_days()
        return age is not None and age <= max_age_days

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Provenance":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class POI:
    """兴趣点。价格/营业时间一律来自数据层，禁止大模型生成。"""

    id: str
    name: str
    district: str
    category: str
    lat: float
    lon: float
    duration_min: int
    ticket_adult: float
    ticket_child: float
    hours: list[dict]                 # [{"days": [1,2,3,4,5], "open": "12:00", "close": "21:00"}]
    closed_days: list[int] = field(default_factory=list)
    city: str = ""
    indoor: bool = False
    kid_friendly: float = 0.5
    photo: float = 0.5
    crowd: float = 0.5
    stamina: int = 2
    rating: float = 4.3
    tags: list[str] = field(default_factory=list)
    reservation: str = "none"          # none / required / 需身份证
    desc: str = ""
    sources: dict[str, Provenance] = field(default_factory=dict)

    # ---------- 时间窗 ----------
    def open_window(self, weekday: int) -> Optional[tuple[int, int]]:
        """weekday: 0=周一 ... 6=周日。返回 (开门分钟, 关门分钟)。"""
        wd = weekday + 1
        if wd in self.closed_days:
            return None
        best: Optional[tuple[int, int]] = None
        for spec in self.hours:
            if wd in spec.get("days", []):
                o = _hhmm(spec["open"])
                c = _hhmm(spec["close"])
                if c <= o:      # 跨夜
                    c = 24 * 60
                if best is None:
                    best = (o, c)
                else:
                    best = (min(best[0], o), max(best[1], c))
        if best is None:
            return None
        return best

    def open_on(self, weekday: int) -> bool:
        return self.open_window(weekday) is not None

    # ---------- 来源 ----------
    def source_of(self, key: str) -> Optional[Provenance]:
        return self.sources.get(key)

    def field_flag(self, key: str) -> str:
        p = self.sources.get(key)
        return p.badge if p else "⚠ 未核实"

    def has_unverified(self) -> bool:
        return any(p.status in ("unverified", "estimated") for p in self.sources.values())

    def min_confidence(self) -> float:
        return min((p.confidence for p in self.sources.values()), default=0.0)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["sources"] = {k: v.to_dict() for k, v in self.sources.items()}
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "POI":
        d = dict(d)
        d["sources"] = {k: Provenance.from_dict(v) for k, v in d.get("sources", {}).items()}
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class TripRequest:
    """结构化后的用户需求（NLU 的输出，求解器的输入）。"""

    origin: str = "深圳北站"
    origin_city: str = "wuhan"
    city: str = "shenzhen"
    cities: list[str] = field(default_factory=list)   # 多城联游的城市序列；空表示单城
    city_days: list[int] = field(default_factory=list)  # 与 cities 对齐的每城天数
    extra_nights: int = 0                             # 跨城当天多住一晚
    start_date: date = field(default_factory=date.today)
    days: int = 3
    budget: float = 6000.0
    adults: int = 2
    children: int = 0
    child_age: Optional[int] = None
    elders: int = 0
    prefs: list[str] = field(default_factory=list)     # 亲子/摄影/美食/自然/人文/购物
    must_go: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)
    pace: str = "normal"                              # relaxed / normal / intense
    day_start: str = "09:00"
    day_end: str = "21:30"
    max_daily_hours: float = 10.0
    hotel_area: str = "auto"
    raw_text: str = ""
    missing_slots: list[str] = field(default_factory=list)

    def party_size(self) -> int:
        return self.adults + self.children + self.elders

    def weekday_of(self, i: int) -> int:
        return (self.start_date + timedelta(days=i)).weekday()

    def to_dict(self) -> dict:
        d = asdict(self)
        d["start_date"] = self.start_date.isoformat()
        return d


@dataclass
class Activity:
    """时间轴上的一个活动（景区/用餐/交通/住宿）。"""

    kind: str                      # sight / meal / transfer / checkin / hotel
    title: str
    start: int                     # 当日分钟
    end: int
    poi_id: str = ""
    travel_min: int = 0            # 从上一站到本站的通勤
    travel_mode: str = ""
    cost: float = 0.0
    cost_items: list[dict] = field(default_factory=list)
    flag: str = ""                 # 来源提示，如"⚠ 未核实"
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class BudgetLine:
    category: str
    item: str
    amount: float
    basis: str = ""                # 计算依据
    prov: str = ""                 # 来源徽标

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class DayPlan:
    index: int
    day: date
    weather: dict = field(default_factory=dict)
    activities: list[Activity] = field(default_factory=list)
    lodging: Optional[dict] = None
    cost: float = 0.0
    active_min: int = 0
    travel_min: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def weekday_cn(self) -> str:
        return WEEKDAY_CN[self.day.weekday()]

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "day": self.day.isoformat(),
            "weekday": self.weekday_cn,
            "weather": self.weather,
            "activities": [a.to_dict() for a in self.activities],
            "lodging": self.lodging,
            "cost": round(self.cost, 2),
            "active_min": self.active_min,
            "travel_min": self.travel_min,
            "notes": self.notes,
        }


@dataclass
class Issue:
    """校验器输出的一条问题。severity: error 阻断 / warn 提醒 / info 说明。"""

    rule: str
    severity: str
    message: str
    fix: str = ""
    day: Optional[int] = None

    @property
    def icon(self) -> str:
        return {"error": "✖", "warn": "▲", "info": "ℹ"}[self.severity]

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Plan:
    request: TripRequest
    days: list[DayPlan]
    budget: list[BudgetLine] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    trace: list[dict] = field(default_factory=list)     # 工具调用与推理轨迹
    metrics: dict = field(default_factory=dict)
    title: str = ""
    version: int = 1
    created_at: str = field(default_factory=_now_iso)
    provenance_report: dict = field(default_factory=dict)
    narrative: list[str] = field(default_factory=list)  # 智能体给用户的话术

    @property
    def total_cost(self) -> float:
        return sum(b.amount for b in self.budget)

    @property
    def poi_count(self) -> int:
        return sum(1 for d in self.days for a in d.activities if a.kind == "sight")

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "version": self.version,
            "created_at": self.created_at,
            "request": self.request.to_dict(),
            "days": [d.to_dict() for d in self.days],
            "budget": [b.to_dict() for b in self.budget],
            "issues": [i.to_dict() for i in self.issues],
            "trace": self.trace,
            "metrics": self.metrics,
            "provenance_report": self.provenance_report,
            "narrative": self.narrative,
            "total_cost": round(self.total_cost, 2),
            "poi_count": self.poi_count,
        }


# --------------------------------------------------------------------------
def _hhmm(s: str) -> int:
    h, m = s.split(":")
    return int(h) * 60 + int(m)


def mm2str(mm: int) -> str:
    mm = int(round(mm))
    return f"{mm // 60:02d}:{mm % 60:02d}"


def str2mm(s: str) -> int:
    return _hhmm(s)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))
