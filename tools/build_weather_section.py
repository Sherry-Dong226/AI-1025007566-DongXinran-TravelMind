# -*- coding: utf-8 -*-
"""生成"（十一）实时天气接入"一节（单页），风格与报告正文一致，用于插入正文中间。"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
WS = ROOT.parent
SHOT = WS / "shots" / "ui_weather.png"
CROP = WS / "dist" / "weather_shot_crop.png"
OUT = WS / "dist" / "weather_section.docx"

CN_H = "思源宋体"
CN_B = "宋体"


def set_font(run, cn=CN_B, size=12, bold=False):
    run.font.name = cn
    run.font.size = Pt(size)
    run.bold = bold
    run.font.color.rgb = RGBColor(0, 0, 0)
    run._element.rPr.rFonts.set(qn("w:eastAsia"), cn)


def h2(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(10)
    p.paragraph_format.space_after = Pt(6)
    set_font(p.add_run(text), cn=CN_H, size=14, bold=True)
    p.style = doc.styles["Heading 2"]
    return p


def para(doc, text, size=12):
    p = doc.add_paragraph()
    pf = p.paragraph_format
    pf.line_spacing = 1.5
    pf.space_after = Pt(6)
    pf.space_before = Pt(0)
    pf.first_line_indent = Pt(size * 2)
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    set_font(p.add_run(text), size=size)


def caption(doc, text):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(10)
    set_font(p.add_run(text), size=10.5)


def main() -> None:
    # 只截"行程单 + 每日天气"这一段，避免整页缩得太小
    im = Image.open(SHOT)
    w, h = im.size
    im.crop((0, int(h * 0.55), w, min(int(h * 1.0), 1700))).save(CROP)

    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.6)
    sec.top_margin = Cm(2.4)
    sec.bottom_margin = Cm(2.4)

    h2(doc, "（十一）实时天气接入：从常年值到可查的预报")
    para(doc, "前面几版的天气用的是城市气候常年值——1991 到 2020 年同期的平均，只能说清“这个季节大致怎样”，"
              "说不了“我出发那天下不下雨”。所以正文里一直把它标成估算，重规划时也只能拿它当参考。"
              "这一版把天气接上了真实预报：调用 Open-Meteo 的免费接口（不需要 Key），取未来七天的逐日天气、"
              "最高最低温和降水概率，坐标直接复用数据层里每座城市的经纬度，时区固定为 Asia/Shanghai。")
    para(doc, "实现放在独立的 travelmind/weather.py 里，做三件事：把接口返回的 WMO 天气代码翻成中文"
              "（61 是小雨、80 是阵雨、95 是雷阵雨），按行程日期逐天匹配到 DayPlan.weather，"
              "再给结果加一个六十分钟的本地缓存，免得每生成一次方案就打一次接口。"
              "服务端另开了 GET /api/weather?city=shenzhen&start=2026-12-08&days=3，供界面上的"
              "「刷新天气」按钮手动取一次。")
    para(doc, "它和票价守的是同一条规矩：只有真抓到了，才允许标“实时”。逐天匹配时要求整段日期都能在七天预报里找到，"
              "缺一天就整段回退；抓取失败或行程排到七天之外，自动退回离线气候快照，并在提示里写明“实时天气不可用”，"
              "不会拿半截实时、半截先验的数据糊在一起。方案指标里还会记下 weather_source 与 weather_live_days，"
              "界面上每天都带一个「实时天气」标签，哪几天是预报、哪几天是常年值，一眼能分清。")

    pic = doc.add_paragraph()
    pic.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pic.paragraph_format.space_before = Pt(4)
    pic.add_run().add_picture(str(CROP), width=Cm(12.0))
    caption(doc, "图 4-11　接入实时天气后的行程单：三天依次为阴雨、雷阵雨、暴雨，标题右侧带「实时天气」标签")

    para(doc, "口径说明：此前“天气为常年值、存在不确定性”一类表述不再适用；方案内天气已换为实时预报，"
              "超出七天或断网时才回退并在界面标注，其余字段口径未变。")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    print("section docx ->", OUT)


if __name__ == "__main__":
    main()
