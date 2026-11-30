"""市内接驳时间与费用估算（地铁 / 步行 / 打车）。

这是"仿真工具"而不是导航服务：用球面距离 × 路网绕行系数 ÷ 分模式平均速度，再加固定
缓冲（进站、等车、找路）。所有结果都带 estimated 来源标记，行程单里显示"≈"。
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .models import POI, Provenance, haversine_km

ROAD_FACTOR = 1.35          # 直线距离 → 实际路网距离
SPEED_KMH = {"步行": 4.8, "地铁": 26.0, "打车": 24.0, "公交": 18.0}
FIXED_MIN = {"步行": 0, "地铁": 10, "打车": 4, "公交": 8}      # 进出站/等车/找车
COST_FIXED = {"步行": 0.0, "地铁": 3.0, "打车": 12.0, "公交": 2.0}

PROV = Provenance(
    source_name="接驳估算模型（球面距离×1.35÷分模式均速）",
    tier="estimate", url="", fetched_at="2026-11-30", status="estimated", confidence=0.45,
    note="不含实时路况与拥堵；跨海/跨江通道未单独建模，误差约±20%",
)


@dataclass
class Leg:
    minutes: int
    mode: str
    cost: float
    km: float
    prov: Provenance = field(default_factory=lambda: PROV)

    def to_dict(self) -> dict:
        return {"minutes": self.minutes, "mode": self.mode, "cost": round(self.cost, 1),
                "km": round(self.km, 2), "prov": self.prov.to_dict()}


def _coords(x) -> tuple[float, float]:
    if isinstance(x, POI):
        return x.lat, x.lon
    return float(x[0]), float(x[1])


def estimate(a, b, prefer: str = "balanced") -> Leg:
    """估算两点间最优接驳方式。

    prefer: balanced（时间+费用折中）/ time（赶时间）/ cheap（省钱）
    """
    lat1, lon1 = _coords(a)
    lat2, lon2 = _coords(b)
    straight = haversine_km(lat1, lon1, lat2, lon2)
    km = straight * ROAD_FACTOR

    if km <= 1.2:
        minutes = max(4, int(km / SPEED_KMH["步行"] * 60 + 2))
        return Leg(minutes, "步行", 0.0, km)

    cands = []
    for mode in ("地铁", "打车", "公交"):
        minutes = FIXED_MIN[mode] + km / SPEED_KMH[mode] * 60
        if mode == "地铁":
            cost = min(12.0, COST_FIXED["地铁"] + 0.32 * km)
        elif mode == "打车":
            cost = COST_FIXED["打车"] + 2.6 * max(0.0, km - 2.5)
        else:
            cost = COST_FIXED["公交"] + 0.15 * km
        cands.append((mode, minutes, cost))

    if prefer == "time":
        mode, minutes, cost = min(cands, key=lambda x: x[1])
    elif prefer == "cheap":
        mode, minutes, cost = min(cands, key=lambda x: (x[2], x[1]))
    else:
        # 折中：每分钟时间价值按 0.6 元折算
        mode, minutes, cost = min(cands, key=lambda x: x[1] + 0.6 * x[2])
    return Leg(int(round(minutes)), mode, round(cost, 1), km)


def day_transfer_total(order: list[POI], start_xy: tuple[float, float]) -> tuple[int, float, float]:
    """一条路线（起点→各POI）的总接驳时间/费用/里程。"""
    total_min, total_cost, total_km = 0, 0.0, 0.0
    prev = start_xy
    for p in order:
        leg = estimate(prev, p)
        total_min += leg.minutes
        total_cost += leg.cost
        total_km += leg.km
        prev = (p.lat, p.lon)
    return total_min, round(total_cost, 1), round(total_km, 1)
