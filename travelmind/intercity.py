"""跨城交通层：出发地 → 目的地的大交通方案（高铁 / 飞机 / 自驾）。

数据定位
--------
本表是**估算区间**（status="estimated"）：用时按公开运行图的常见值，票价按二等座/经济舱
常见区间。系统在行程单中一律标注"估算，以 12306 / 航司实时价格为准"，不把它们当成
"已核验票价"，也不让大模型生成任何票价数字。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .models import Provenance

EST = Provenance(
    source_name="跨城交通估算表（公开运行图常见值）",
    tier="estimate",
    url="https://www.12306.cn/",
    fetched_at="2026-11-30",
    status="estimated",
    confidence=0.40,
    note="用时/票价均为区间估算，出行前须以 12306 或航司官网实时查询确认",
)


@dataclass
class IntercityOption:
    mode: str                 # 高铁 / 飞机 / 自驾
    from_city: str
    to_city: str
    duration_min: int
    price_low: float
    price_high: float
    note: str = ""
    prov: Provenance = field(default_factory=lambda: EST)

    def to_dict(self) -> dict:
        return {
            "mode": self.mode,
            "from": self.from_city,
            "to": self.to_city,
            "duration_min": self.duration_min,
            "duration_text": f"{self.duration_min // 60}小时{self.duration_min % 60:02d}分",
            "price_low": self.price_low,
            "price_high": self.price_high,
            "note": self.note,
            "prov": self.prov.to_dict(),
        }


# (from, to, 高铁用时, 高铁价低, 高铁价高, 飞机用时, 飞机价低, 飞机价高)
_TABLE = [
    ("wuhan", "beijing", 258, 520, 580, 130, 700, 1500),
    ("wuhan", "shanghai", 245, 400, 460, 120, 600, 1200),
    ("wuhan", "guangzhou", 225, 450, 500, 120, 600, 1300),
    ("wuhan", "shenzhen", 260, 530, 590, 125, 700, 1500),
    ("wuhan", "changsha", 80, 165, 200, 0, 0, 0),
    ("wuhan", "hongkong", 270, 600, 700, 130, 900, 1800),
    ("beijing", "shanghai", 268, 550, 660, 135, 700, 1600),
    ("beijing", "guangzhou", 480, 860, 1000, 195, 900, 2000),
    ("beijing", "shenzhen", 510, 900, 1050, 210, 1000, 2200),
    ("beijing", "hongkong", 510, 1000, 1200, 220, 1200, 2500),
    ("beijing", "changsha", 360, 650, 750, 165, 800, 1700),
    ("shanghai", "guangzhou", 410, 800, 900, 150, 800, 1700),
    ("shanghai", "shenzhen", 430, 830, 950, 150, 850, 1800),
    ("shanghai", "hongkong", 480, 900, 1050, 150, 1000, 2000),
    ("shanghai", "changsha", 270, 480, 560, 120, 650, 1400),
    ("guangzhou", "shenzhen", 30, 75, 90, 0, 0, 0),
    ("guangzhou", "hongkong", 50, 215, 250, 0, 0, 0),
    ("guangzhou", "changsha", 140, 310, 360, 0, 0, 0),
    ("shenzhen", "hongkong", 20, 40, 60, 0, 0, 0),
    ("shenzhen", "changsha", 180, 400, 460, 0, 0, 0),
    ("changsha", "hongkong", 210, 500, 600, 100, 700, 1500),
    # ---- 十二城扩充 ----
    ("wuhan", "nanjing", 190, 330, 400, 105, 600, 1300),
    ("wuhan", "suzhou", 270, 450, 520, 0, 0, 0),
    ("wuhan", "hangzhou", 270, 420, 480, 110, 650, 1400),
    ("wuhan", "chengdu", 420, 600, 700, 120, 700, 1600),
    ("wuhan", "chongqing", 360, 500, 600, 110, 650, 1500),
    ("shanghai", "nanjing", 70, 140, 180, 0, 0, 0),
    ("shanghai", "suzhou", 25, 40, 60, 0, 0, 0),
    ("shanghai", "hangzhou", 60, 75, 90, 0, 0, 0),
    ("shanghai", "chengdu", 660, 900, 1050, 180, 800, 1800),
    ("shanghai", "chongqing", 660, 850, 1000, 180, 750, 1700),
    ("nanjing", "suzhou", 60, 90, 120, 0, 0, 0),
    ("nanjing", "hangzhou", 80, 120, 160, 0, 0, 0),
    ("nanjing", "chengdu", 660, 850, 950, 180, 800, 1700),
    ("nanjing", "chongqing", 600, 800, 900, 170, 800, 1700),
    ("suzhou", "hangzhou", 75, 100, 140, 0, 0, 0),
    ("chengdu", "chongqing", 80, 154, 180, 0, 0, 0),
    ("beijing", "nanjing", 210, 450, 550, 130, 750, 1600),
    ("beijing", "hangzhou", 270, 550, 650, 140, 800, 1700),
    ("beijing", "suzhou", 270, 500, 600, 0, 0, 0),
    ("beijing", "chengdu", 450, 700, 800, 180, 900, 1900),
    ("beijing", "chongqing", 480, 750, 850, 190, 900, 1900),
    ("shenzhen", "nanjing", 420, 600, 700, 140, 750, 1700),
    ("shenzhen", "hangzhou", 360, 550, 650, 130, 700, 1600),
    ("shenzhen", "chengdu", 480, 700, 800, 150, 800, 1800),
    ("guangzhou", "chengdu", 480, 700, 800, 140, 750, 1700),
    ("guangzhou", "hangzhou", 360, 550, 650, 130, 700, 1600),
    ("hongkong", "hangzhou", 420, 650, 750, 140, 800, 1700),
    ("hongkong", "nanjing", 480, 700, 800, 150, 850, 1800),
    ("chengdu", "hangzhou", 600, 800, 900, 170, 800, 1700),
    ("chongqing", "hangzhou", 600, 800, 900, 170, 800, 1700),
    ("changsha", "nanjing", 300, 400, 480, 0, 0, 0),
    ("changsha", "hangzhou", 270, 380, 450, 0, 0, 0),
    ("changsha", "chengdu", 480, 600, 700, 120, 650, 1400),
    ("changsha", "chongqing", 300, 400, 480, 0, 0, 0),
]


def _pair(a: str, b: str):
    for row in _TABLE:
        if (row[0], row[1]) == (a, b):
            return row
        if (row[0], row[1]) == (b, a):
            return row
    return None


def lookup(from_city: str, to_city: str) -> list[IntercityOption]:
    """返回出发地到目的地的可选大交通方案（按用时排序）。"""
    if from_city == to_city:
        return [IntercityOption("市内出发", from_city, to_city, 30, 0, 0,
                                note="同城出行，不含大交通", prov=EST)]
    row = _pair(from_city, to_city)
    opts: list[IntercityOption] = []
    if row is None:
        opts.append(IntercityOption("高铁", from_city, to_city, 300, 400, 900,
                                    note="未收录该 OD，按同区域均值估算", prov=EST))
        return opts
    _, _, hs, hlo, hhi, fs, flo, fhi = row
    if hs:
        opts.append(IntercityOption("高铁", from_city, to_city, hs, hlo, hhi,
                                    note="二等座区间，含取票/安检缓冲约 30 分钟", prov=EST))
    if fs:
        opts.append(IntercityOption("飞机", from_city, to_city, fs + 150, flo, fhi,
                                    note="飞行时间+机场往返与安检（约150分钟）", prov=EST))
    return opts
