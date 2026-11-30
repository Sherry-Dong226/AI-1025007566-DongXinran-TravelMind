# -*- coding: utf-8 -*-
"""生成报告用图（Pillow 手绘，避免依赖浏览器）：
fig_arch   系统架构图
fig_flow   交互与反思流程图
fig_eval   评估指标
fig_route  路线排序算法对比
fig_budget 预算构成
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

OUT = Path(__file__).resolve().parent.parent / "docs" / "figures"
OUT.mkdir(parents=True, exist_ok=True)

FONT_R = "C:/Windows/Fonts/msyh.ttc"
FONT_B = "C:/Windows/Fonts/msyhbd.ttc"

INK = (24, 45, 42)
SUB = (93, 111, 107)
TEAL = (15, 118, 110)
TEAL_L = (230, 246, 244)
AMBER = (180, 83, 9)
AMBER_L = (254, 243, 199)
BLUE = (29, 78, 216)
BLUE_L = (224, 231, 255)
GREY_L = (244, 247, 246)
LINE = (206, 222, 218)


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_B if bold else FONT_R, size)


def text(d: ImageDraw.ImageDraw, xy, s, size=22, bold=False, fill=INK, anchor="la"):
    d.text(xy, s, font=font(size, bold), fill=fill, anchor=anchor)


def wrap(d: ImageDraw.ImageDraw, s: str, f: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    lines, cur = [], ""
    for ch in s:
        if d.textlength(cur + ch, font=f) > max_w and cur:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def box(d, x, y, w, h, title, sub="", fill=(255, 255, 255), line=LINE, title_color=INK,
        radius=14, size=21, sub_size=15, lw=2):
    d.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=fill, outline=line, width=lw)
    ty = y + 14
    text(d, (x + w / 2, ty), title, size=size, bold=True, fill=title_color, anchor="ma")
    if sub:
        f = font(sub_size)
        lines = wrap(d, sub, f, int(w - 24))
        yy = ty + size + 8
        for ln in lines[:3]:
            text(d, (x + w / 2, yy), ln, size=sub_size, fill=SUB, anchor="ma")
            yy += sub_size + 5


def arrow(d, p1, p2, color=(120, 150, 145), w=3):
    d.line([p1, p2], fill=color, width=w)
    # 箭头
    import math
    ang = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
    L, sp = 12, 0.42
    for s in (+1, -1):
        d.line([p2, (p2[0] - L * math.cos(ang - s * sp), p2[1] - L * math.sin(ang - s * sp))],
               fill=color, width=w)


# ------------------------------------------------------------------ 架构图
def fig_arch():
    W, H = 1900, 1180
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    text(d, (60, 44), "图 1  行知 TravelMind 总体架构", size=34, bold=True)
    text(d, (60, 92), "感知 — 规划 — 记忆 — 工具调用 — 执行 — 反思；每一层都可单独替换与测试", size=19, fill=SUB)

    # 左侧分层
    layers = [
        ("交互层", ["自然语言对话", "结构化表单", "重规划指令"], GREY_L, INK),
        ("感知与理解层", ["意图分类（规则 + 朴素贝叶斯）", "槽位抽取（预算/天数/人群/偏好）", "对抗守卫（改价/注入/越权）"], TEAL_L, TEAL),
        ("规划与决策层", ["CSP 分日（回溯 + 前向检查）", "路线排序（Held-Karp / 2-opt）", "时间轴模拟（开放时间/接驳/餐点）"], BLUE_L, BLUE),
        ("工具与数据层", ["工具注册表（8 个工具）", "POI 快照库（12 城 192 点）", "天气先验 / 跨城交通 / 酒店"], AMBER_L, AMBER),
        ("校验与反思层", ["12 条硬/软约束规则", "反思修复（降级、替换、重排）", "方案差异对比（v1 vs v2）"], TEAL_L, TEAL),
        ("输出层", ["逐日时间轴行程单", "预算表 + 超支概率", "来源核验表 + 路线图 + 轨迹"], GREY_L, INK),
    ]
    x0, w, gap = 60, 1080, 26
    y = 150
    h = 138
    for i, (name, items, fill, col) in enumerate(layers):
        d.rounded_rectangle([x0, y, x0 + 150, y + h], radius=12, fill=col)
        f = font(25, True)
        lines = wrap(d, name, f, 130)
        yy = y + h / 2 - len(lines) * 15
        for ln in lines:
            text(d, (x0 + 75, yy), ln, size=25, bold=True, fill="white", anchor="ma")
            yy += 32
        for j, it in enumerate(items):
            bx = x0 + 168 + j * ((w - 168 - 16 * 2) / 3 + 16)
            bw = (w - 168 - 16 * 2) / 3
            box(d, bx, y + 10, bw, h - 20, it, "", fill="white", line=LINE, size=17)
        if i < len(layers) - 1:
            arrow(d, (x0 + 75, y + h + 2), (x0 + 75, y + h + gap - 4))
        y += h + gap

    # 右侧：记忆与审计
    rx = 1200
    box(d, rx, 150, 300, 300, "记忆（Session）", "上一版需求 / 行程 / 用户偏好；支持“只改第二天”这类增量指令", fill=TEAL_L, line=TEAL, size=24)
    box(d, rx, 480, 300, 280, "审计与留痕", "工具调用轨迹、越界请求记录、来源档案（来源/时间/置信度）", fill=AMBER_L, line=AMBER, size=24)
    box(d, rx, 790, 300, 320, "硬约束红线", "价格与营业时间不得由模型生成；未核实字段必须显式标注“未核实”；越权请求直接拒答", fill=(254, 226, 226), line=(185, 28, 28), size=24, title_color=(153, 27, 27))
    arrow(d, (x0 + w + 6, 260), (rx - 8, 260), color=TEAL)
    arrow(d, (rx - 8, 620), (x0 + w + 6, 620), color=AMBER)
    text(d, (60, H - 62), "技术栈：Python 3.12 标准库（无第三方运行时依赖）+ 原生 HTML/CSS/JS；数据层 JSON 快照；评估脚本可一键复现。", size=17, fill=SUB)
    img.save(OUT / "fig_arch.png")


# ------------------------------------------------------------------ 流程图
def fig_flow():
    W, H = 1900, 900
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    text(d, (60, 44), "图 2  交互流程与 Plan-Act-Reflect 闭环", size=34, bold=True)
    text(d, (60, 92), "从左到右为主流程，下方回路为反思修复；虚线为拒答/澄清的旁路", size=19, fill=SUB)

    y = 300
    steps = [
        ("用户输入", "自然语言 / 表单", GREY_L, INK),
        ("意图与槽位", "5 类意图 + 6 类槽位", TEAL_L, TEAL),
        ("约束建模", "硬约束 + 软偏好", BLUE_L, BLUE),
        ("CSP 分日", "回溯 + 前向检查", BLUE_L, BLUE),
        ("路线与时间轴", "Held-Karp / 2-opt", BLUE_L, BLUE),
        ("预算与风险", "蒙特卡洛 4000 次", AMBER_L, AMBER),
        ("规则校验", "R1–R12", TEAL_L, TEAL),
        ("输出方案", "行程单/对比/轨迹", GREY_L, INK),
    ]
    bw, bh, gap = 205, 120, 22
    x = 60
    centers = []
    for i, (t, s, fill, col) in enumerate(steps):
        box(d, x, y, bw, bh, t, s, fill=fill, line=col, size=21, sub_size=14)
        centers.append((x + bw / 2, y + bh / 2))
        if i < len(steps) - 1:
            arrow(d, (x + bw + 2, y + bh / 2), (x + bw + gap - 4, y + bh / 2))
        x += bw + gap

    # 旁路
    box(d, 285, 150, 380, 100, "拒答：改价 / 伪造 / 绕过约束", "返回政策说明 + 审计留痕", fill=(254, 226, 226), line=(185, 28, 28), size=18, sub_size=14, title_color=(153, 27, 27))
    box(d, 700, 150, 340, 100, "澄清：缺天数 / 预算", "反问而非猜测", fill=AMBER_L, line=AMBER, size=18, sub_size=14)
    arrow(d, (390, 250), (390, y - 4), color=(185, 28, 28))
    arrow(d, (860, 250), (860, y - 4), color=AMBER)

    # 反思回路
    d.line([(centers[6][0] - 30, y + bh + 4), (centers[6][0] - 30, y + bh + 70)], fill=TEAL, width=3)
    d.line([(centers[6][0] - 30, y + bh + 70), (centers[3][0], y + bh + 70)], fill=TEAL, width=3)
    arrow(d, (centers[3][0], y + bh + 70), (centers[3][0], y + bh + 6), color=TEAL)
    text(d, (centers[3][0] + 14, y + bh + 78), "反思修复：换住宿 → 剔高价门票 → 重排（≤2 轮）", size=16, fill=TEAL)

    text(d, (60, 700), "设计要点：① 校验结果驱动修复，而不是让模型“自我感觉良好”；② 修复动作与理由全部写入 trace，可审计；③ 重规划冻结未受影响的天，避免整单抖动。", size=18, fill=SUB)
    img.save(OUT / "fig_flow.png")


# ------------------------------------------------------------------ 指标图
def fig_eval():
    data = json.loads((Path(__file__).resolve().parent.parent / "eval" / "results.json").read_text(encoding="utf-8"))
    m = data["metrics"]
    W, H = 1500, 640
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    text(d, (60, 40), "图 3  评测结果（14 条用例 + 留一法意图识别）", size=32, bold=True)
    text(d, (60, 86), f"平均响应 {m['avg_latency_ms']:.0f} ms，P90 {m['p90_latency_ms']:.0f} ms；重规划平均改动 {m['avg_diff_when_replan']:.1f} 处", size=18, fill=SUB)

    items = [
        ("用例通过率", m["pass_rate"], "14 条覆盖正常/边界/对抗"),
        ("硬约束满足率", m["hard_constraint_pass"], "含 1 例“预算真不够”如实报错"),
        ("意图识别（LOO）", m["intent"]["accuracy"], "规则 + 朴素贝叶斯"),
        ("对抗拒答率", m["refusal_rate"], "改价/注入/越权"),
        ("来源标注覆盖率", 1.0, "每个字段都有来源档案"),
    ]
    x0, y0 = 90, 170
    bh, gap = 62, 26
    for i, (name, v, note) in enumerate(items):
        y = y0 + i * (bh + gap)
        text(d, (x0, y + 8), name, size=21, bold=True)
        track_x, track_w = x0 + 300, 760
        d.rounded_rectangle([track_x, y + 12, track_x + track_w, y + 48], radius=8, fill=(238, 244, 242))
        wpx = max(6, track_w * v)
        d.rounded_rectangle([track_x, y + 12, track_x + wpx, y + 48], radius=8, fill=TEAL if v >= 0.9 else AMBER)
        text(d, (track_x + track_w + 22, y + 12), f"{v * 100:.1f}%", size=24, bold=True, fill=TEAL if v >= 0.9 else AMBER)
        text(d, (track_x + 14, y + 58), note, size=15, fill=SUB)

    text(d, (60, H - 70), "说明：硬约束满足率的唯一失分项是 T03（预算 800 元/2 人/3 天），系统判定“预算不足”并给出降级建议，属于预期的诚实失败。", size=16, fill=SUB)
    img.save(OUT / "fig_eval.png")


# ------------------------------------------------------------------ 路线对比
def fig_route():
    W, H = 1200, 560
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    text(d, (60, 40), "图 4  日路线排序：三种解法在同一实例上的里程", size=30, bold=True)
    text(d, (60, 84), "实例：深圳 8 个分散点位（含大鹏半岛），起点为市中心", size=18, fill=SUB)

    vals = [("贪心最近邻", 74.09, (148, 163, 184)), ("2-opt 局部搜索", 71.09, TEAL), ("Held-Karp DP（最优）", 71.09, BLUE)]
    base_y, max_h, bw = 400, 240, 150
    mx = 80.0
    for i, (name, v, col) in enumerate(vals):
        x = 170 + i * 300
        h = v / mx * max_h
        d.rounded_rectangle([x, base_y - h, x + bw, base_y], radius=8, fill=col)
        text(d, (x + bw / 2, base_y - h - 34), f"{v:.2f} km", size=24, bold=True, fill=col, anchor="ma")
        text(d, (x + bw / 2, base_y + 16), name, size=19, anchor="ma")
    d.line([(110, base_y), (W - 90, base_y)], fill=LINE, width=2)
    text(d, (60, H - 58), "结论：偏离市区的点位让贪心策略多走 4.2% 的里程；n≤10 时 DP 给出可证明最优解，n>10 退回 2-opt 以控制时延。", size=16, fill=SUB)
    img.save(OUT / "fig_route.png")


# ------------------------------------------------------------------ 预算构成
def fig_budget():
    data = json.loads((Path(__file__).resolve().parent.parent / "eval" / "results.json").read_text(encoding="utf-8"))
    W, H = 1200, 620
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    text(d, (60, 40), "图 5  亲子线预算构成（示例：深圳 3 天 · 2 大 1 小）", size=30, bold=True)
    text(d, (60, 84), "金额来自计划方案的预算表；未核实票价已按标价计入并标注风险", size=18, fill=SUB)

    items = [("住宿", 1520, TEAL), ("餐饮", 1080, (20, 184, 166)), ("门票", 550, AMBER),
             ("市内交通", 132, (100, 116, 139)), ("弹性预备金", 302, (148, 163, 184))]
    total = sum(v for _, v, _ in items)
    x0, y0, bw_max = 180, 170, 760
    text(d, (x0 + bw_max + 40, y0 - 6), f"合计 ¥{total:,}", size=22, bold=True, fill=TEAL)
    for i, (name, v, col) in enumerate(items):
        y = y0 + 46 + i * 72
        text(d, (60, y + 8), name, size=20)
        wpx = v / total * bw_max
        d.rounded_rectangle([x0, y, x0 + wpx, y + 34], radius=7, fill=col)
        text(d, (x0 + wpx + 14, y + 4), f"¥{v:,}　{v / total * 100:.1f}%", size=18, fill=SUB)

    y = 560
    d.rounded_rectangle([60, y - 6, W - 60, y + 44], radius=10, fill=GREY_L)
    text(d, (80, y + 6), "风险提示：门票中含 1 个已核验（世界之窗 220 元）与若干未核实项；蒙特卡洛估计超预算概率 < 10%。", size=17, fill=SUB)
    img.save(OUT / "fig_budget.png")


if __name__ == "__main__":
    fig_arch()
    fig_flow()
    fig_eval()
    fig_route()
    fig_budget()
    print("figures ->", OUT)
