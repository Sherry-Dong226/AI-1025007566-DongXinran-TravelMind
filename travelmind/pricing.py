"""实时票价同步：抓页面 → 抽取 → 原文校验 → 缓存 → 回写数据层。

为什么不能"直接让模型报价"
--------------------------
票价是会变的（迪士尼按日历浮动、上博特展期间收费）。所以这里做的是**同步**而不是**生成**：
1. 抓景区/政府/OTA 的页面正文；
2. 先用正则找"成人票 475 元"这类模式，正则找不到才让模型当抽取器；
3. **无论谁抽的，都必须过"原文校验"**：抽出来的数字要能在引用片段里找到，
   引用片段要是页面正文的子串。过不了就丢弃，绝不落库；
4. 落库时带 url / fetched_at / quote，TTL 到期自动降级为"缓存过期"，不会假装是实时价。
"""
from __future__ import annotations

import gzip
import io
import json
import re
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable, Optional

from . import config
from .data_loader import DataStore
from .llm import LLMClient
from .models import POI, Provenance

CACHE_PATH = Path(__file__).resolve().parent / "data" / "price_cache.json"
SOURCES_PATH = Path(__file__).resolve().parent / "data" / "price_sources.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

ADULT_PAT = [r"(?:成人票|全价票|标准票|成人票价格|大门票|门票)[^0-9￥¥]{0,12}[￥¥]?\s*(\d{2,4})\s*元",
             r"[￥¥]\s*(\d{2,4})\s*(?:元)?\s*(?:/人|每人)?"]
CHILD_PAT = [r"(?:儿童票|儿童票价格|儿童)[^0-9￥¥]{0,12}[￥¥]?\s*(\d{2,4})\s*元"]


@dataclass
class PriceQuote:
    poi_id: str
    name: str
    price_adult: float
    price_child: float
    status: str            # live / cached / expired / snapshot
    source_name: str
    url: str
    fetched_at: str
    quote: str = ""
    method: str = ""       # regex / llm / snapshot
    error: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _now() -> datetime:
    return datetime.now().astimezone()


def _parse_ts(ts: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return None


def strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    text = (html.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<")
                .replace("&gt;", ">").replace("&quot;", '"'))
    return re.sub(r"\s+", " ", text).strip()


class PriceSyncer:
    def __init__(self, store: DataStore, llm: Optional[LLMClient] = None,
                 cache_path: Path | None = None, http_get: Optional[Callable[[str], str]] = None):
        self.store = store
        self.llm = llm if llm is not None else LLMClient()
        self.cache_path = Path(cache_path or CACHE_PATH)
        self.http_get = http_get or self._http_get
        self.cache: dict[str, dict] = self._load_cache()

    # ------------------------------------------------------------------ 缓存
    def _load_cache(self) -> dict:
        if self.cache_path.is_file():
            try:
                return json.loads(self.cache_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                return {}
        return {}

    def _save_cache(self) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(self.cache, ensure_ascii=False, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------ 抓取
    def _http_get(self, url: str) -> str:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        with urllib.request.urlopen(req, context=ctx, timeout=config.PRICE["timeout"]) as resp:
            raw = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
        for enc in ("utf-8", "gb18030", "gbk"):
            try:
                return raw.decode(enc)
            except UnicodeDecodeError:
                continue
        return raw.decode("utf-8", "ignore")

    # ------------------------------------------------------------------ 抽取
    def _regex(self, text: str) -> tuple[Optional[float], Optional[float], str]:
        adult = child = None
        quote = ""
        for pat in ADULT_PAT:
            m = re.search(pat, text)
            if m:
                adult = float(m.group(1))
                quote = text[max(0, m.start() - 20): m.end() + 20]
                break
        for pat in CHILD_PAT:
            m = re.search(pat, text)
            if m:
                child = float(m.group(1))
                break
        return adult, child, quote.strip()

    def _llm_extract(self, text: str, poi: POI) -> tuple[Optional[float], Optional[float], str, str]:
        """让模型当抽取器，但结果必须通过原文校验，否则一律丢弃。"""
        data = self.llm.extract_ticket(text, poi.name)
        if not data:
            return None, None, "", self.llm.last_error or "模型未返回"
        quote = str(data.get("quote") or "").strip()
        if not quote or quote not in text:
            return None, None, "", "抽取片段无法在原文中定位"
        adult = data.get("adult")
        child = data.get("child")
        # 数字必须真的出现在 quote 里，防止"模型自己算的"
        if adult is not None and str(int(float(adult))) not in quote:
            return None, None, "", "成人价与原文片段不一致"
        if child is not None and str(int(float(child))) not in quote:
            return None, None, "", "儿童价与原文片段不一致"
        return (float(adult) if adult is not None else None,
                float(child) if child is not None else None, quote, "llm")

    # ------------------------------------------------------------------ 对外
    def quote(self, poi: POI, ttl_hours: int | None = None) -> PriceQuote:
        """优先返回缓存里的实时价；过期就降级，没有缓存就退回快照。"""
        ttl = int(ttl_hours or config.PRICE["ttl_hours"])
        row = self.cache.get(poi.id)
        if row:
            ts = _parse_ts(row.get("fetched_at", ""))
            fresh = bool(ts and _now() - ts <= timedelta(hours=ttl))
            return PriceQuote(poi_id=poi.id, name=poi.name,
                              price_adult=float(row.get("price_adult", poi.ticket_adult)),
                              price_child=float(row.get("price_child", poi.ticket_child)),
                              status="live" if fresh else "expired",
                              source_name=row.get("source_name", "实时同步"),
                              url=row.get("url", ""), fetched_at=row.get("fetched_at", ""),
                              quote=row.get("quote", ""), method=row.get("method", "regex"))
        prov = poi.sources.get("ticket")
        return PriceQuote(poi_id=poi.id, name=poi.name,
                          price_adult=poi.ticket_adult, price_child=poi.ticket_child,
                          status="snapshot", source_name=prov.source_name if prov else "离线快照",
                          url=prov.url if prov else "", fetched_at=prov.fetched_at if prov else "",
                          quote=(prov.note[:80] if prov and prov.note else ""), method="snapshot")

    def sync_one(self, poi: POI) -> PriceQuote:
        src = self._source_for(poi.id)
        if not src:
            return PriceQuote(poi_id=poi.id, name=poi.name, price_adult=poi.ticket_adult,
                              price_child=poi.ticket_child, status="snapshot",
                              source_name="未配置实时来源", url="", fetched_at="",
                              error="该点位没有配置可抓取的票价页")
        try:
            html = self.http_get(src["url"])
        except Exception as exc:
            return PriceQuote(poi_id=poi.id, name=poi.name, price_adult=poi.ticket_adult,
                              price_child=poi.ticket_child, status="snapshot",
                              source_name=src.get("name", "实时来源"), url=src["url"], fetched_at="",
                              error=config.redact(f"抓取失败：{type(exc).__name__}"))
        text = strip_html(html) if "<" in html else html
        adult, child, quote = self._regex(text)
        method = "regex"
        if adult is None:
            adult, child, quote, method = self._llm_extract(text, poi)
            if adult is None and method != "llm":
                return PriceQuote(poi_id=poi.id, name=poi.name, price_adult=poi.ticket_adult,
                                  price_child=poi.ticket_child, status="snapshot",
                                  source_name=src.get("name", ""), url=src["url"], fetched_at="",
                                  error=method or "页面上没找到票价")
        now = _now().isoformat(timespec="seconds")
        # 成人价是主字段：没抽到就当这次同步失败，不写缓存（半条数据比没有更危险）
        if adult is None:
            return PriceQuote(poi_id=poi.id, name=poi.name, price_adult=poi.ticket_adult,
                              price_child=poi.ticket_child, status="snapshot",
                              source_name=src.get("name", ""), url=src["url"], fetched_at="",
                              error="成人价未取到（只匹配到部分字段）")
        # 儿童价没抽到就沿用原值，绝不默认写 0——"没找到"和"免费"是两回事
        child_final = child if child is not None else poi.ticket_child
        row = {
            "price_adult": adult,
            "price_child": child_final,
            "source_name": src.get("name", "实时同步"),
            "url": src["url"],
            "fetched_at": now,
            "quote": quote[:120],
            "method": method,
        }
        self.cache[poi.id] = row
        self._save_cache()
        return PriceQuote(poi_id=poi.id, name=poi.name, price_adult=adult,
                          price_child=row["price_child"], status="live",
                          source_name=row["source_name"], url=row["url"], fetched_at=now,
                          quote=row["quote"], method=method)

    def sync_many(self, poi_ids: list[str]) -> list[dict]:
        out = []
        for pid in poi_ids:
            poi = self.store.by_id(pid)
            if not poi:
                continue
            out.append(self.sync_one(poi).to_dict())
        return out

    # ------------------------------------------------------------------ 来源
    def _source_for(self, poi_id: str) -> Optional[dict]:
        if not SOURCES_PATH.is_file():
            return None
        try:
            cfg = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return None
        for s in cfg.get("sources", []):
            if s.get("poi_id") == poi_id and s.get("enabled", True) and s.get("url"):
                return s
        return None

    # ------------------------------------------------------------------ 回写
    def apply_cache_to_store(self) -> int:
        """把缓存里的实时价写回 POI（内存态），让求解器用上新价格。"""
        n = 0
        for pid, row in self.cache.items():
            poi = self.store.by_id(pid)
            if not poi or row.get("price_adult") is None:
                continue
            poi.ticket_adult = float(row.get("price_adult", poi.ticket_adult))
            poi.ticket_child = float(row.get("price_child", poi.ticket_child))
            poi.sources["ticket"] = Provenance(
                source_name=row.get("source_name", "实时同步"),
                tier="live", url=row.get("url", ""), fetched_at=row.get("fetched_at", ""),
                status="live", confidence=0.9,
                note=f"实时同步（{row.get('method', 'regex')}）；原文：“{row.get('quote', '')[:80]}”",
            )
            n += 1
        return n

    def freshness(self) -> dict:
        ttl = int(config.PRICE["ttl_hours"])
        live = expired = 0
        oldest = None
        for row in self.cache.values():
            ts = _parse_ts(row.get("fetched_at", ""))
            if not ts:
                continue
            if _now() - ts <= timedelta(hours=ttl):
                live += 1
            else:
                expired += 1
            if oldest is None or ts > oldest:
                oldest = ts
        return {"cached_pois": len(self.cache), "live": live, "expired": expired,
                "ttl_hours": ttl, "last_sync": oldest.isoformat(timespec="seconds") if oldest else ""}
