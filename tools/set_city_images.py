# -*- coding: utf-8 -*-
"""用作者提供的 12 张地标图生成城市墙图片（竖屏 3:4）。

顺序严格按清单：北京 上海 广州 深圳 香港 苏州 杭州 南京 成都 武汉 长沙 重庆。
竖屏卡片的画幅是 3:4，而作者这批原图大多接近 3:4，所以裁切损耗很小；
广州塔那张是白天竖图，额外做一次蓝调压暗，和其余夜景统一。
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "web" / "img" / "cities"
ATT = Path(r"C:\Users\ASUS\.dsh\attachments\v1\objects")

# (代码, 中文名, 附件, 垂直锚点, 说明)
PLAN = [
    ("beijing",   "北京", "e1/e19634ba8cd370085820e2285809505d4976c9297cdc2c948ffb755d5cca3316", 0.42, "中国尊 · 国贸 CBD 夜景"),
    ("shanghai",  "上海", "2e/2ec106fd504aad0116ad61251a69cb788061608f2c53b583f23bc3796fc8641f", 0.50, "外滩望陆家嘴夜景"),
    ("guangzhou", "广州", "8f/8f187b8fb34515245bab1598c23782fc39842b8ea2b1c5f90f3f656f5270e665", 0.50, "广州塔 · 珠江新城夜景"),
    ("shenzhen",  "深圳", "80/802c099c8a51c88a2be90185ab38ef6ab4ce21a03fa0be55cdd3a22a45e99a87", 0.45, "福田 CBD · 平安金融中心夜景"),
    ("hongkong",  "香港", "69/6989bb3d2a4be5441c34ee2c02efee47cd71e6fea7a6024f3726f03cb8f624a8", 0.45, "维多利亚港夜景"),
    ("suzhou",    "苏州", "85/85a248d3300041acebbe5222ba90dbcee5faaf5bebbc23a992fe786eceacc7d1", 0.50, "东方之门夜景"),
    ("hangzhou",  "杭州", "d3/d3a2f8fc36bc07f838a256ae835317c6219e8e493cb04ab3b181c9a8ffe41e04", 0.45, "钱江新城 · 日月同辉夜景"),
    ("nanjing",   "南京", "9a/9a90e65b0779f37d983f8eea145c4e9dbc9b4696ff1b34820a7ec2b78f9f2e6c", 0.45, "新街口夜景"),
    ("chengdu",   "成都", "f3/f352dad466d19c428fea4bbb2b96622a32f0715604e059f396738fe9e22101b9", 0.48, "IFS · 春熙路夜景"),
    ("wuhan",     "武汉", "9e/9e39641fca319132f874ba78bdc36fb3b402378ef6921b18b6e1b6a1be997587", 0.42, "江汉关大楼夜景"),
    ("changsha",  "长沙", "fe/fe86017c2c28933d26b460bb7e6c535134b8c91cd911e76f55ca83041aeee7b6", 0.52, "五一广场 · IFS 夜景"),
    ("chongqing", "重庆", "c5/c5be788ca0ceaf87466365b99d3152f85d98f5cc2c1ccdc4dc78b576f626ea1e", 0.50, "洪崖洞 · 千厮门大桥夜景"),
]

W, H = 720, 960           # 3:4 竖屏，720 宽足够 2x 屏上的小卡片，也省带宽
DUSK: set[str] = set()    # 需要压成"蓝调时刻"的城市（当前全部是夜景，无需调色）


def crop(im: Image.Image, anchor: float) -> Image.Image:
    """按 3:4 裁切；anchor 控制纵向取景位置（0=顶，1=底）。"""
    w, h = im.size
    target = W / H
    if w / h > target:                     # 太宽：左右裁
        nw = int(h * target)
        left = (w - nw) // 2
        im = im.crop((left, 0, left + nw, h))
    else:                                  # 太高：按锚点上下裁
        nh = int(w / target)
        top = int((h - nh) * anchor)
        top = max(0, min(top, h - nh))
        im = im.crop((0, top, w, top + nh))
    return im.resize((W, H), Image.LANCZOS)


def dusk(im: Image.Image) -> Image.Image:
    """把白天图压成蓝调，和夜景统一（只调色，不改构图）。"""
    grad = Image.new("RGB", (1, H))
    d = ImageDraw.Draw(grad)
    for y in range(H):
        t = y / (H - 1)
        d.point((0, y), fill=(int(10 + 6 * t), int(26 + 18 * t), int(44 + 28 * t)))
    grad = grad.resize((W, H))
    return Image.blend(im, grad, 0.56)


def main() -> None:
    credits = {}
    for code, name, rel, anchor, desc in PLAN:
        src = ATT / rel
        if not src.exists():
            print("missing", code, src)
            continue
        im = Image.open(src).convert("RGB")
        out = crop(im, anchor)
        if code in DUSK:
            out = dusk(out)
        dst = OUT / f"{code}.jpg"
        out.save(dst, "JPEG", quality=84, optimize=True, progressive=True)
        credits[code] = {"city": name, "file": f"{code}.jpg", "desc": desc}
        print(f"{code:10s} {im.size} -> {out.size}  {dst.stat().st_size // 1024} KB")

    (OUT / "CREDITS.json").write_text(json.dumps(credits, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [
        "# 城市图片说明", "",
        "这 12 张城市地标图由**项目作者本人提供**，用于课程作业的界面展示；",
        "作者已确认这些图片可用于本项目（非再分发用途）。", "",
        "| 城市 | 文件 | 画面 |", "|---|---|---|",
    ]
    for code, *_ in PLAN:
        c = credits.get(code)
        if c:
            lines.append(f"| {c['city']} | `{c['file']}` | {c['desc']} |")
    lines += [
        "", "处理方式：按城市墙的竖屏卡片（3:4，720×960）裁切并压缩为 JPEG（quality 78）。",
        "全部照片均为夜景实拍，仅做 3:4 裁切与压缩。", "",
        "> 早期版本曾使用 Wikimedia Commons 的 CC 授权图片，现已全部替换；",
        "> 若后续公开发布，请自行确认这批图片的对外授权。",
    ]
    (OUT / "CREDITS.md").write_text("\n".join(lines), encoding="utf-8")
    print("credits updated")


if __name__ == "__main__":
    main()
