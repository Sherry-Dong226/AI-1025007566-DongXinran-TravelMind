# -*- coding: utf-8 -*-
"""实时天气：接 Open-Meteo（免费、无需 Key）。

设计原则与票价、票价一致：**在线数据带来源与抓取时间，抓不到就退回离线快照**，
绝不凭空生成天气。调用方拿到的是 (rows, source) —— source 为 "live" 时才能在界面标"实时"。
"""
from __future__ import annotations

import json
import ssl
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

API = "https://api.open-meteo.com/v1/forecast"
TZ = "Asia/Shanghai"
CACHE_FILE = Path(__file__).resolve().parent / "data" / "weather_live_cache.json"
TTL_MINUTES = 60

# WMO weather code -> 中文描述（Open-Meteo 文档里的对照表）
WMO = {
    0: "晴", 1: "晴间多云", 2: "多云", 3: "阴",
    45: "有雾", 48: "雾凇",
    51: "毛毛雨", 53: "小雨", 55: "中雨", 56: "冻毛毛雨", 57: "冻雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "冻雨", 67: "强冻雨",
    71: "小雪", 73: "中雪", 75: "大雪", 77: "雪粒",
    80: "阵雨", 81: "强阵雨", 82: "暴雨",
    85: "阵雪", 86: "强阵雪",
    95: "雷阵雨", 96: "雷阵雨伴冰雹", 99: "强雷暴伴冰雹",
}


def _ctx():
    c = ssl.create_default_context()
    c.check_hostname = False
    c.verify_mode = ssl.CERT_NONE
    return c


def _load_cache() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(data: dict) -> None:
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CACHE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _http_get(url: str, timeout: int = 12) -> Optional[str]:
    req = urllib.request.Request(url, headers={"User-Agent": "TravelMind-coursework/1.0"})
    try:
        with urllib.request.urlopen(req, context=_ctx(), timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")
    except Exception:
        return None


def fetch(city_name: str, lat: float, lon: float, start: str, days: int) -> tuple[list[dict], str]:
    """取某城从 start 起 days 天的天气。返回 (rows, source)，source ∈ {live, snapshot, none}。

    rows 每项：{date, cond, t_low, t_high, rain_prob, source, fetched_at}
    """
    key = f"{lat:.3f},{lon:.3f}"
    cache = _load_cache()
    hit = cache.get(key)
    now = datetime.now()
    if hit and hit.get("fetched_at"):
        try:
            ts = datetime.fromisoformat(hit["fetched_at"])
            if now - ts < timedelta(minutes=TTL_MINUTES):
                return _slice(hit["rows"], start, days), "live"
        except ValueError:
            pass

    q = urllib.parse.urlencode({
        "latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": TZ, "forecast_days": 7,
    })
    raw = _http_get(f"{API}?{q}")
    if not raw:
        return [], "none"
    try:
        d = json.loads(raw).get("daily") or {}
        dates = d.get("time") or []
        codes = d.get("weather_code") or []
        tmax = d.get("temperature_2m_max") or []
        tmin = d.get("temperature_2m_min") or []
        pprob = d.get("precipitation_probability_max") or []
        rows = []
        for i, day in enumerate(dates):
            code = int(codes[i]) if i < len(codes) and codes[i] is not None else 2
            rows.append({
                "date": day,
                "cond": WMO.get(code, "多云"),
                "t_low": round(float(tmin[i]), 1) if i < len(tmin) and tmin[i] is not None else None,
                "t_high": round(float(tmax[i]), 1) if i < len(tmax) and tmax[i] is not None else None,
                "rain_prob": (round(float(pprob[i]) / 100, 2)
                              if i < len(pprob) and pprob[i] is not None else 0.0),
                "source": "live",
                "fetched_at": now.isoformat(timespec="seconds"),
            })
    except Exception:
        return [], "none"

    cache[key] = {"city": city_name, "rows": rows, "fetched_at": now.isoformat(timespec="seconds")}
    _save_cache(cache)
    return _slice(rows, start, days), "live"


def _slice(rows: list[dict], start: str, days: int) -> list[dict]:
    """把 7 天预报按出发日切出需要的几天；超出预报范围的日期返回空，由调用方回退快照。"""
    if not rows:
        return []
    by_date = {r["date"]: r for r in rows}
    start = start.isoformat() if hasattr(start, "isoformat") else str(start)
    try:
        d0 = datetime.strptime(start, "%Y-%m-%d").date()
    except ValueError:
        return rows[:days]
    out = []
    for i in range(days):
        day = (d0 + timedelta(days=i)).isoformat()
        r = by_date.get(day)
        if not r:
            return []          # 有缺口就整体放弃，避免半截数据混进方案
        out.append(r)
    return out
