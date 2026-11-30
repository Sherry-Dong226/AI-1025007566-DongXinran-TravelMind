# -*- coding: utf-8 -*-
"""用运行截图合成一段"无解说演示动画"（GIF），并作为录屏视频的素材。

没有 ffmpeg 的环境下，GIF 是最稳的交付形态；配合《演示视频脚本.md》逐镜解说词，
可以直接用 Windows 自带的 Xbox Game Bar（Win+G）录一段 3 分钟讲解视频。
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT.parent / "shots"
OUT = ROOT / "docs" / "demo.gif"
FONT_B = "C:/Windows/Fonts/msyhbd.ttc"
FONT_R = "C:/Windows/Fonts/msyh.ttc"

FRAMES = [
    ("ui_family.png", "① 自然语言输入 → 3 天亲子行程：8 个景点，¥3,955 / 预算 ¥8,000"),
    ("ui_family_budget.png", "② 预算与风险：蒙特卡洛给出区间与超支概率，不是假装精确的数字"),
    ("ui_family_prov.png", "③ 来源核验：每个票价都带出处与核验状态，未核实一律标 ⚠"),
    ("ui_rain_diff.png", "④ 雨天重规划：冻结未受影响的天，旧新方案并列 + 改动理由"),
    ("ui_trace.png", "⑤ 执行轨迹：候选数、CSP 节点、排序算法、反思轮次全部可回放"),
]

W = 1180
BAR = 70


def load(path: Path) -> Image.Image:
    im = Image.open(path).convert("RGB")
    ratio = W / im.width
    return im.resize((W, int(im.height * ratio)), Image.LANCZOS)


def main() -> None:
    frames = []
    for name, cap in FRAMES:
        im = load(SHOTS / name)
        canvas = Image.new("RGB", (W, im.height + BAR), "white")
        canvas.paste(im, (0, BAR))
        d = ImageDraw.Draw(canvas)
        d.rectangle([0, 0, W, BAR], fill=(15, 118, 110))
        font = ImageFont.truetype(FONT_B, 26)
        tw = d.textlength(cap, font=font)
        d.text(((W - tw) / 2, (BAR - 26) / 2 - 2), cap, font=font, fill="white")
        frames.append(canvas)

    h = max(f.height for f in frames)
    padded = []
    for f in frames:
        c = Image.new("RGB", (W, h), "white")
        c.paste(f, (0, 0))
        padded.append(c.convert("P", palette=Image.ADAPTIVE, colors=128))

    padded[0].save(OUT, save_all=True, append_images=padded[1:], duration=2600, loop=0, optimize=True)
    print("demo.gif ->", OUT, f"{OUT.stat().st_size / 1024:.0f} KB, {len(padded)} frames")


if __name__ == "__main__":
    main()
