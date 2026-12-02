"""数据访问层：加载城市、POI、酒店、天气先验、意图标注集与测试用例。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, Optional

from .models import POI, Provenance, haversine_km

DATA_DIR = Path(__file__).resolve().parent / "data"


@dataclass
class City:
    code: str
    name: str
    short: str
    province: str
    lat: float
    lon: float
    tier: str = ""
    hubs: list[str] = field(default_factory=list)
    default_hub: str = ""
    themes: list[str] = field(default_factory=list)
    climate: list[list[float]] = field(default_factory=list)   # 12 × [high, low, rain_days]
    note: str = ""

    def climate_of(self, month: int) -> dict:
        """month: 1-12。返回常年气候先验。"""
        if not self.climate:
            return {"t_high": 22, "t_low": 15, "rain_prob": 0.2}
        hi, lo, rd = self.climate[month - 1]
        return {"t_high": hi, "t_low": lo, "rain_days": rd, "rain_prob": round(min(0.95, rd / 22.0), 2)}

    def to_dict(self) -> dict:
        return {
            "code": self.code, "name": self.name, "short": self.short, "province": self.province,
            "lat": self.lat, "lon": self.lon, "tier": self.tier, "hubs": self.hubs,
            "default_hub": self.default_hub, "themes": self.themes, "note": self.note,
        }


CLIMATE_PROV = Provenance(
    source_name="城市气候常年值（1991-2020 常年平均，估算整理）",
    tier="estimate", url="", fetched_at="2026-11-30", status="estimated", confidence=0.45,
    note="常年气候先验，不是天气预报；出行前须以中央气象台/和风天气等官方预报替换",
)


class DataStore:
    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self.dir = Path(data_dir or DATA_DIR)
        meta = self._load("cities.json")
        self.cities: dict[str, City] = {}
        for c in meta["cities"]:
            self.cities[c["code"]] = City(**{k: v for k, v in c.items() if k in City.__dataclass_fields__})
        self.aliases: dict[str, str] = meta.get("aliases", {})

        pois_payload = self._load("pois.json")
        self.pois: list[POI] = [POI.from_dict(d) for d in pois_payload["pois"]]
        self.poi_meta = pois_payload.get("meta", {})
        self.by_id_map = {p.id: p for p in self.pois}

        self.hotels = self._load("hotels.json")["hotels"]
        self.weather_snapshots = self._load("weather.json")["snapshots"]
        self.intents: dict[str, list[str]] = self._load("intents.json")
        self.testcases: list[dict] = self._load("testcases.json")
        self.price_cache_hits = self.apply_price_cache()

    # ---------------------------------------------------------------- 实时价
    def apply_price_cache(self) -> int:
        """把实时票价缓存写回内存态，让求解器与预算用上新价格。

        缓存由 pricing.PriceSyncer 维护，这里只负责读，不抓网络——数据层不依赖外网。
        """
        path = self.dir / "price_cache.json"
        if not path.is_file():
            return 0
        try:
            cache = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return 0
        hits = 0
        for pid, row in cache.items():
            poi = self.by_id_map.get(pid)
            if not poi:
                continue
            try:
                poi.ticket_adult = float(row.get("price_adult", poi.ticket_adult))
                poi.ticket_child = float(row.get("price_child", poi.ticket_child))
            except (TypeError, ValueError):
                continue
            quote = str(row.get("quote", ""))[:80]
            poi.sources["ticket"] = Provenance(
                source_name=row.get("source_name", "实时同步"), tier="live",
                url=row.get("url", ""), fetched_at=row.get("fetched_at", ""),
                status="live", confidence=0.9,
                note="实时同步（" + str(row.get("method", "regex")) + "）；原文：" + quote,
            )
            hits += 1
        return hits

    # ---------------------------------------------------------------- 基础访问
    def _load(self, name: str) -> dict:
        with open(self.dir / name, encoding="utf-8") as f:
            return json.load(f)

    def city(self, code_or_name: str) -> Optional[City]:
        code = self.resolve_city(code_or_name)
        return self.cities.get(code) if code else None

    def resolve_city(self, text: str) -> Optional[str]:
        if text in self.cities:
            return text
        if text in self.aliases:
            return self.aliases[text]
        for name, code in self.aliases.items():
            if name and name in text:
                return code
        for code, c in self.cities.items():
            if c.name in text:
                return code
        return None

    def pois_of(self, city_code: str) -> list[POI]:
        return [p for p in self.pois if getattr(p, "city", "") == city_code]

    def by_id(self, poi_id: str) -> Optional[POI]:
        return self.by_id_map.get(poi_id)

    # ---------------------------------------------------------------- 检索
    def search(
        self,
        city_code: str,
        tags: Optional[Iterable[str]] = None,
        keyword: str = "",
        max_ticket: Optional[float] = None,
        indoor: Optional[bool] = None,
        kid_friendly_min: float = 0.0,
    ) -> list[POI]:
        tags = set(tags or [])
        out = []
        for p in self.pois_of(city_code):
            if tags and not (set(p.tags) & tags):
                continue
            if keyword and keyword not in p.name and keyword not in p.desc and keyword not in p.category:
                continue
            if max_ticket is not None and p.ticket_adult > max_ticket:
                continue
            if indoor is not None and p.indoor != indoor:
                continue
            if p.kid_friendly < kid_friendly_min:
                continue
            out.append(p)
        return out

    def nearest(self, city_code: str, lat: float, lon: float, k: int = 3) -> list[POI]:
        ps = sorted(self.pois_of(city_code), key=lambda p: haversine_km(lat, lon, p.lat, p.lon))
        return ps[:k]

    # ---------------------------------------------------------------- 天气
    def weather(
        self,
        city_code: str,
        dates: list[date],
        snapshot_id: Optional[str] = None,
        overrides: Optional[dict] = None,
    ) -> list[dict]:
        """取天气：优先用快照（预报），否则退回气候常年值；允许按日期覆盖（用于重规划沙盘）。"""
        city = self.cities[city_code]
        snap = None
        for s in self.weather_snapshots:
            if snapshot_id and s["id"] == snapshot_id:
                snap = s
        by_date = {}
        if snap:
            for d in snap["days"]:
                by_date[d["date"]] = d

        out = []
        for d in dates:
            iso = d.isoformat()
            if iso in by_date:
                w = dict(by_date[iso])
                w["source"] = f"预报快照·{snap['label']}"
                w["prov"] = Provenance(
                    source_name=f"天气快照 {snap['label']}",
                    tier="estimate", url="", fetched_at=snap["fetched_at"],
                    status="estimated", confidence=0.60, note=snap["note"],
                ).to_dict()
            else:
                cl = city.climate_of(d.month)
                cond = "多云" if cl["rain_prob"] < 0.35 else ("阵雨" if cl["rain_prob"] < 0.6 else "多雨")
                w = {
                    "date": iso, "cond": cond, "t_high": cl["t_high"], "t_low": cl["t_low"],
                    "rain_prob": cl["rain_prob"], "wind": "常年主导风向",
                    "source": "气候常年值（先验）",
                    "prov": CLIMATE_PROV.to_dict(),
                }
            if overrides and iso in overrides:
                w.update(overrides[iso])
                w["source"] = "情景注入（重规划沙盘）"
                w["prov"] = Provenance(
                    source_name="用户/系统注入的天气情景", tier="user", url="", fetched_at=iso,
                    status="estimated", confidence=0.30, note="用于重规划演示的情景假设",
                ).to_dict()
            out.append(w)
        return out

    # ---------------------------------------------------------------- 便利
    def city_center(self, code: str) -> tuple[float, float]:
        c = self.cities[code]
        return c.lat, c.lon

    def stats(self) -> dict:
        counts: dict[str, int] = {}
        for p in self.pois:
            counts[getattr(p, "city", "?")] = counts.get(getattr(p, "city", "?"), 0) + 1
        verified = sum(1 for p in self.pois if any(s.status == "verified" for s in p.sources.values()))
        return {"pois": len(self.pois), "by_city": counts, "pois_with_verified_field": verified,
                "cities": len(self.cities)}
