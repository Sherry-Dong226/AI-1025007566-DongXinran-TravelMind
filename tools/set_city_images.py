# -*- coding: utf-8 -*-
"""用用户提供的 12 张地标图替换城市墙图片。

顺序严格按用户给的清单：北京 上海 广州 深圳 香港 苏州 杭州 南京 成都 武汉 长沙 重庆。
竖图统一按"锚点"裁成 16:9：anchor 越小越靠上（塔尖类靠上，街景类居中）。
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image

OUT = Path(__file__).resolve().parent.parent / "web" / "img" / "cities"
ATT = Path(r"C:\Users\ASUS\.dsh\attachments\v1\objects")

# (城市代码, 中文名, 附件文件, 垂直锚点, 一句话说明)
PLAN = [
    ("beijing",   "北京", "e1/e19634ba8cd370085820e2285809505d4976c9297cdc2c948ffb755d5cca3316", 0.16, "中国尊 · 国贸 CBD 夜景", 0.86),
    ("shanghai",  "上海", "2e/2ec106fd504aad0116ad61251a69cb788061608f2c53b583f23bc3796fc8641f", 0.50, "外滩望陆家嘴夜景"),
    ("guangzhou", "广州", "91/91949516eda1508ad8f19be9b6dce8adbab3a0eed9ab5a273a2eb7526162e9e5", 0.36, "广州塔", 1.0, True),
    ("shenzhen",  "深圳", "80/802c099c8a51c88a2be90185ab38ef6ab4ce21a03fa0be55cdd3a22a45e99a87", 0.42, "福田 CBD · 平安金融中心夜景"),
    ("hongkong",  "香港", "69/6989bb3d2a4be5441c34ee2c02efee47cd71e6fea7a6024f3726f03cb8f624a8", 0.45, "维多利亚港夜景"),
    ("suzhou",    "苏州", "85/85a248d3300041acebbe5222ba90dbcee5faaf5bebbc23a992fe786eceacc7d1", 0.50, "东方之门夜景"),
    ("hangzhou",  "杭州", "d3/d3a2f8fc36bc07f838a256ae835317c6219e8e493cb04ab3b181c9a8ffe41e04", 0.45, "钱江新城 · 日月同辉夜景"),
    ("nanjing",   "南京", "9a/9a90e65b0779f37d983f8eea145c4e9dbc9b4696ff1b34820a7ec2b78f9f2e6c", 0.45, "新街口夜景"),
    ("chengdu",   "成都", "f3/f352dad466d19c428fea4bbb2b96622a32f0715604e059f396738fe9e22101b9", 0.45, "IFS · 春熙路夜景"),
    ("wuhan",     "武汉", "9e/9e39641fca319132f874ba78bdc36fb3b402378ef6921b18b6e1b6a1be997587", 0.42, "江汉关大楼夜景"),
    ("changsha",  "长沙", "fe/fe86017c2c28933d26b460bb7e6c535134b8c91cd911e76f55ca83041aeee7b6", 0.56, "五一广场 · IFS 夜景"),
    ("chongqing", "重庆", "c5/c5be788ca0ceaf87466365b99d3152f85d98f5cc2c1ccdc4dc78b576f626ea1e", 0.50, "洪崖洞 · 千厮门大桥夜景"),
]

W, H = 1280, 720


def composite(im: Image.Image) -> Image.Image:
    """竖构图（如单塔）专用：模糊底图铺满 + 清晰原图居中，避免强行放大发糊。"""
    from PIL import ImageFilter
    bg = im.resize((W, H), Image.LANCZOS).filter(ImageFilter.GaussianBlur(22))
    bg = Image.blend(bg, Image.new("RGB", (W, H), (8, 13, 11)), 0.45)
    scale = H / im.size[1]
    fw = max(1, int(im.size[0] * scale))
    fg = im.resize((fw, H), Image.LANCZOS)
    canvas = bg.copy()
    canvas.paste(fg, ((W - fw) // 2, 0))
    return canvas


def crop(im: Image.Image, anchor: float, zoom: float = 1.0) -> Image.Image:
    """按 16:9 裁切。zoom<1 表示先框一个更小的窗口再放大，用来"推近"远处的塔。"""
    w, h = im.size
    target = W / H
    cw = max(64, int(w * zoom))
    ch = int(cw / target)
    if ch > h:
        ch = h
        cw = int(ch * target)
    left = (w - cw) // 2
    top = int((h - ch) * anchor)
    top = max(0, min(top, h - ch))
    im = im.crop((left, top, left + cw, top + ch))
    return im.resize((W, H), Image.LANCZOS)


def main() -> None:
    credits = {}
    for row in PLAN:
        code, name, rel, anchor, desc = row[:5]
        zoom = row[5] if len(row) > 5 else 1.0
        composite_mode = bool(row[6]) if len(row) > 6 else False
        src = ATT / rel
        if not src.exists():
            print("missing", code, src)
            continue
        im = Image.open(src)
        im = im.convert("RGB")
        out = crop(im, anchor)
        dst = OUT / f"{code}.jpg"
        out.save(dst, "JPEG", quality=84, optimize=True, progressive=True)
        credits[code] = {
            "city": name, "file": f"{code}.jpg", "desc": desc,
            "artist": "项目作者提供", "license": "由提供者确认可用",
            "source": "用户提供的图片文件", "title": desc,
        }
        print(f"{code:10s} {im.size} -> {out.size}  {dst.stat().st_size//1024} KB")

    (OUT / "CREDITS.json").write_text(json.dumps(credits, ensure_ascii=False, indent=2), encoding="utf-8")

    order = [c for c, *_ in PLAN]
    lines = [
        "# 城市图片说明", "",
        "这 12 张城市地标图由**项目作者本人提供**，用于课程作业的界面展示；",
        "作者已确认这些图片可用于本项目（非再分发用途）。", "",
        "| 城市 | 文件 | 画面 |", "|---|---|---|",
    ]
    for code in order:
        c = credits.get(code)
        if c:
            lines.append(f"| {c['city']} | `{c['file']}` | {c['desc']} |")
    lines += [
        "", "处理方式：统一裁成 16:9（1280×720）并压缩为 JPEG（quality 84），未做其他修改。", "",
        "> 早期版本曾使用 Wikimedia Commons 的 CC 授权图片，现已按作者要求全部替换；",
        "> 若后续要公开发布这个项目，请自行确认这批图片的对外授权。",
    ]
    (OUT / "CREDITS.md").write_text("\n".join(lines), encoding="utf-8")
    print("credits updated")


if __name__ == "__main__":
    main()
