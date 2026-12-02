"""高德地图集成：不需要 Key 的深度链接 + 可选 JS 地图。

两种能力，按"有没有 Key"分层：

1. **深度链接（零配置）**：高德官方的 URI API，形如
   ``https://uri.amap.com/marker?position=经度,纬度&name=...``
   点开就会唤起高德 App（手机）或高德网页地图（电脑），可以直接看位置、规划路线、开始导航。
   这类链接**不需要任何 Key**，所以默认就能用。

2. **内嵌 JS 地图（可选）**：配置了 ``AMAP_KEY``（Web 端 Key）之后，页面上会把示意图换成
   真正的高德底图 + 标记 + 连线。没有 Key 时自动退回示意图，不影响任何功能。

注意坐标系：高德用 GCJ-02。数据层里的坐标是人工整理的 WGS-84 近似值，
在城市尺度上偏差通常几十米到几百米，够用但不适合精确导航到最后一百米，
所以链接里统一标 ``coordinate=gaode``，并在界面上提示"坐标为人工整理"。
"""
from __future__ import annotations

from urllib.parse import quote

from . import config

SRC = "travelmind"
BASE = "https://uri.amap.com"


def _pos(lat: float, lon: float) -> str:
    """高德要求"经度,纬度"，顺序别写反。"""
    return f"{lon:.6f},{lat:.6f}"


def marker(lat: float, lon: float, name: str = "") -> str:
    """在地图上标一个点。"""
    return (f"{BASE}/marker?position={_pos(lat, lon)}&name={quote(name)}"
            f"&coordinate=gaode&callnative=1&src={SRC}")


def navigation(from_lat: float, from_lon: float, from_name: str,
               to_lat: float, to_lon: float, to_name: str, mode: str = "car") -> str:
    """从 A 到 B 的导航链接。mode: car / bus / walk / ride。"""
    return (f"{BASE}/navigation?from={_pos(from_lat, from_lon)},{quote(from_name)}"
            f"&to={_pos(to_lat, to_lon)},{quote(to_name)}"
            f"&mode={mode}&policy=1&coordinate=gaode&callnative=1&src={SRC}")


def route(points: list[tuple[float, float, str]], mode: str = "car") -> str:
    """一条多点的路线（当天所有景点），中间的用 via 串起来。"""
    if not points:
        return f"{BASE}/marker?coordinate=gaode&src={SRC}"
    if len(points) == 1:
        lat, lon, name = points[0]
        return marker(lat, lon, name)
    f_lat, f_lon, f_name = points[0]
    t_lat, t_lon, t_name = points[-1]
    vias = ";".join(_pos(p[0], p[1]) for p in points[1:-1])
    tail = f"&via={vias}" if vias else ""
    return (f"{BASE}/navigation?from={_pos(f_lat, f_lon)},{quote(f_name)}"
            f"&to={_pos(t_lat, t_lon)},{quote(t_name)}{tail}"
            f"&mode={mode}&policy=1&coordinate=gaode&callnative=1&src={SRC}")


def js_config() -> dict:
    """给前端的 JS 地图配置：没有 Key 就返回 enabled=False，前端退回示意图。"""
    key = config.get("AMAP_KEY")
    return {
        "enabled": bool(key),
        "key": key,                       # 前端 Key 本来就要写在页面里，不算密钥
        "security_code": config.get("AMAP_SECURITY_CODE"),
        "version": "2.0",
    }
