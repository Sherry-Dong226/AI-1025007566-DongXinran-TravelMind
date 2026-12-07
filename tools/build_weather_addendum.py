# -*- coding: utf-8 -*-
"""生成"实时天气接入"补充页（docx），再转 PDF 追加到用户原 PDF 之后。

**不修改用户原有文档**：只新建一页补充说明，合并时放在最后。
"""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt
from docx.oxml.ns import qn

ROOT = Path(__file__).resolve().parent.parent
WS = ROOT.parent
SHOT = WS / "shots" / "ui_weather.png"
OUT = WS / "dist" / "weather_addendum.docx"

CN_H = "思源宋体"
CN_B = "宋体"


def set_font(run, cn=CN_B, size=11, bold=False):
    run.font.name = cn
    run.font.size = Pt(size)
    run.bold = bold
    run._element.rPr.rFonts.set(qn("w:eastAsia"), cn)


def para(doc, text, size=10.5, first_indent=True, space=4):
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    p.paragraph_format.first_line_indent = Cm(0.74) if first_indent else None
    p.paragraph_format.line_spacing = 1.5
    p.paragraph_format.space_after = Pt(space)
    set_font(p.add_run(text), size=size)
    return p


def head(doc, text, size=13):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(6)
    set_font(p.add_run(text), cn=CN_H, size=size, bold=True)
    return p


def main() -> None:
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.6)
    sec.top_margin = sec.bottom_margin = Cm(2.4)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_font(p.add_run("补充说明：实时天气接入（新增功能）"), cn=CN_H, size=15, bold=True)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    set_font(p.add_run("2026-12-07 追加 · 本节之前的内容未作任何改动"), size=9)

    head(doc, "一、为什么新增这一项")
    para(doc, "此前方案里的天气是城市气候常年值（1991—2020 年同期平均），只能说明“这个季节大致怎么样”，"
              "并不是出行当天的预报，因此在正文中一直标为“估算 / 不确定”。这一版接入了实时天气预报接口，"
              "把“天气”从先验估计变成了可核查的在线数据：行程里的每一天都能看到出发日对应的天气状况、"
              "最高最低温和降水概率，并标注数据来源与更新时间。")

    head(doc, "二、接入方式")
    para(doc, "接口选用 Open-Meteo（https://api.open-meteo.com/v1/forecast），免费、无需 API Key，"
              "提供未来 7 天的逐日预报与降水概率，坐标直接复用数据层里每座城市的经纬度，时区固定为 Asia/Shanghai。")
    para(doc, "实现为一个独立模块 travelmind/weather.py：把接口返回的 WMO 天气代码翻译成中文描述"
              "（如 61→小雨、95→雷阵雨、80→阵雨），再按行程日期逐天匹配到 DayPlan.weather。"
              "抓取结果带 60 分钟本地缓存，避免每生成一次方案就打一次接口；服务端另提供 "
              "GET /api/weather?city=shenzhen&start=2026-12-08&days=3 供界面手动刷新。")

    head(doc, "三、与“不许编数据”原则的一致性")
    para(doc, "天气和票价执行同一套规则：只有真的抓到了，才允许标“实时”。具体有三条："
              "其一，逐天匹配时要求整段日期都能在 7 天预报里找到，缺一天就整段回退，避免半截实时半截先验；"
              "其二，抓取失败或行程日期超出预报范围时，自动退回离线气候快照，并在提示里写明“实时天气不可用”；"
              "其三，每份方案都会在指标里记下 weather_source（live / snapshot）与 weather_live_days，"
              "界面与导出的数据都能追溯，不靠人工记忆。")

    head(doc, "四、界面变化")
    para(doc, "行程单的导出条新增「刷新天气」按钮，点一下按当前行程的城市与日期重新取一次预报；"
              "每日标题右侧会多出一个「实时天气」标签，用来区分实时预报与离线快照。下图是接入后的实际运行界面"
              "（https://travelmind-qz90.onrender.com ，2026-12-08 至 12-10 深圳亲子线）。")

    if SHOT.exists():
        pic = doc.add_paragraph()
        pic.alignment = WD_ALIGN_PARAGRAPH.CENTER
        pic.add_run().add_picture(str(SHOT), width=Cm(15.4))
        cap = doc.add_paragraph()
        cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
        set_font(cap.add_run("附图　实时天气接入后的行程单：每日标题显示实时天气标签，"
                             "三天分别为阴雨 23.2~28℃/降水 96%、雷阵雨 17.4~23.3℃/降水 98%、"
                             "暴雨 14.8~20.4℃/降水 80%"), size=9)

    head(doc, "五、口径修正")
    para(doc, "本文档此前出现的“天气为常年气候值、存在不确定性”“无法获取真实天气”一类表述，"
              "自本补充页起不再适用：方案内的天气已改为实时预报，仅在行程日期超出未来 7 天、"
              "或网络不可用时才回退到常年值，并会在界面上明确标注回退状态。"
              "接驳时间、票价、营业时间等其他字段的口径未做任何调整。")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc.save(OUT)
    print("addendum docx ->", OUT)


if __name__ == "__main__":
    main()
