# -*- coding: utf-8 -*-
"""从维基共享资源抓 12 座城市的地标夜景图，统一裁成 16:9 并压缩。

为什么用 Commons：授权明确（CC BY-SA / CC0 / Public Domain），作者与许可证都能查到，
报告和仓库里可以如实署名。每张图的来源、作者、许可证会写进 CREDITS.md。

用法：
    python tools/fetch_city_images.py            # 全部抓一遍（已存在的跳过）
    python tools/fetch_city_images.py --force     # 强制重抓
"""
from __future__ import annotations

import argparse
import io
import json
import re
import ssl
import sys
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "img" / "cities"
RAW = OUT / "raw"
OUT.mkdir(parents=True, exist_ok=True)
RAW.mkdir(parents=True, exist_ok=True)

UA = {"User-Agent": "TravelMind-coursework/1.0 (student project; contact: sherry-dong226@users.noreply.github.com)"}
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

# 每座城市：主查询 + 备用查询（英/中混着试，Commons 对英文更友好）
CITIES: dict[str, dict] = {
    "shenzhen": {"name": "深圳", "queries": ["Shenzhen skyline night", "Ping An Finance Center night",
                                            "Shenzhen CBD night", "Shenzhen Futian"]},
    "beijing": {"name": "北京", "queries": ["Beijing CBD night", "CITIC Tower Beijing",
                                           "Temple of Heaven night", "Beijing skyline night"]},
    "shanghai": {"name": "上海", "queries": ["The Bund night Shanghai", "Shanghai skyline night Bund",
                                            "Lujiazui night"]},
    "guangzhou": {"name": "广州", "queries": ["Canton Tower night", "Guangzhou skyline night",
                                             "Zhujiang New Town night"]},
    "hongkong": {"name": "香港", "queries": ["Victoria Harbour night", "Hong Kong skyline night",
                                            "Victoria Harbour Hong Kong"]},
    "wuhan": {"name": "武汉", "queries": ["Wuhan Yangtze River Bridge night", "Jianghan Custom House",
                                         "Wuhan skyline night"]},
    "changsha": {"name": "长沙", "queries": ["Changsha night skyline", "Wuyi Square Changsha",
                                            "Changsha IFS"]},
    "nanjing": {"name": "南京", "queries": ["Nanjing Xinjiekou night", "Nanjing skyline night",
                                           "Nanjing city night"]},
    "suzhou": {"name": "苏州", "queries": ["Gate of the Orient night", "Suzhou skyline night",
                                          "Suzhou CBD night"]},
    "chengdu": {"name": "成都", "queries": ["Chengdu IFS night", "Chunxi Road Chengdu night",
                                           "Chengdu skyline night"]},
    "chongqing": {"name": "重庆", "queries": ["Hongyadong night", "Chongqing skyline night",
                                             "Chongqing night view"]},
    "hangzhou": {"name": "杭州", "queries": ["West Lake night Hangzhou", "Hangzhou CBD night",
                                            "Hangzhou skyline night"]},
}

W, H = 1600, 900


def api(params: dict) -> dict:
    q = urllib.parse.urlencode(params)
    req = urllib.request.Request(f"https://commons.wikimedia.org/w/api.php?{q}", headers=UA)
    with urllib.request.urlopen(req, context=CTX, timeout=40) as r:
        return json.loads(r.read())


def search(query: str, limit: int = 8) -> list[dict]:
    data = api({
        "action": "query", "format": "json", "generator": "search",
        "gsrsearch": f"filetype:bitmap {query}", "gsrnamespace": "6", "gsrlimit": str(limit),
        "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": "1600",
    })
    pages = (data.get("query") or {}).get("pages") or {}
    out = []
    for p in pages.values():
        info = (p.get("imageinfo") or [{}])[0]
        if not info.get("thumburl"):
            continue
        meta = info.get("extmetadata") or {}
        out.append({
            "title": p.get("title", ""),
            "url": info["thumburl"],
            "w": info.get("width", 0), "h": info.get("height", 0),
            "artist": re.sub(r"<[^>]+>", "", (meta.get("Artist", {}) or {}).get("value", "")).strip(),
            "license": (meta.get("LicenseShortName", {}) or {}).get("value", "?"),
            "license_url": (meta.get("LicenseUrl", {}) or {}).get("value", ""),
            "page": f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(p.get('title', '').replace(' ', '_'))}",
            "index": p.get("index", 99),
        })
    out.sort(key=lambda x: x["index"])
    return out


def download(url: str) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, context=CTX, timeout=60) as r:
        return r.read()


def crop_169(data: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(data)).convert("RGB")
    w, h = im.size
    target = W / H
    if w / h > target:                      # 太宽：裁左右
        nw = int(h * target)
        left = (w - nw) // 2
        im = im.crop((left, 0, left + nw, h))
    else:                                   # 太高：裁上下（偏上留一点天空）
        nh = int(w / target)
        top = max(0, int((h - nh) * 0.42))
        im = im.crop((0, top, w, top + nh))
    return im.resize((W, H), Image.LANCZOS)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--only", default="")
    args = ap.parse_args()

    credits = {}
    credit_file = OUT / "CREDITS.json"
    if credit_file.exists():
        credits = json.loads(credit_file.read_text(encoding="utf-8"))

    for code, cfg in CITIES.items():
        if args.only and code not in args.only.split(","):
            continue
        target = OUT / f"{code}.jpg"
        if target.exists() and not args.force:
            print(f"{code:10s} skip (exists)")
            continue
        picked = None
        for q in cfg["queries"]:
            try:
                cands = search(q)
            except Exception as exc:
                print(f"{code:10s} search fail: {exc}")
                continue
            for c in cands:
                if c["w"] < 1200 or c["h"] < 700:
                    continue
                if not c["license"] or c["license"] == "?":
                    continue
                try:
                    data = download(c["url"])
                    im = crop_169(data)
                    im.save(target, "JPEG", quality=84, optimize=True, progressive=True)
                    picked = {**c, "query": q}
                    break
                except Exception as exc:
                    print(f"{code:10s} download fail: {str(exc)[:60]}")
                    continue
            if picked:
                break
        if not picked:
            print(f"{code:10s} FAILED")
            continue
        credits[code] = {
            "city": cfg["name"], "file": f"{code}.jpg", "title": picked["title"],
            "artist": picked["artist"] or "（Commons 未署名）", "license": picked["license"],
            "license_url": picked["license_url"], "source": picked["page"], "query": picked["query"],
        }
        print(f"{code:10s} OK  {picked['license']:14s} {picked['title'][:60]}")

    credit_file.write_text(json.dumps(credits, ensure_ascii=False, indent=2), encoding="utf-8")
    print("credits ->", credit_file)


if __name__ == "__main__":
    main()
