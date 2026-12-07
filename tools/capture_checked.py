"""抓图并自检：地图区域若大面积纯白（瓦片没加载），自动重拍，最多 N 次。

用法：
    python tools/capture_checked.py ui_multi2 "http://127.0.0.1:8765/?demo=multi2" 1600,1900
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from PIL import Image

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
WS = Path(r"C:\Users\ASUS\Documents\deepseek-harness\default-workspace")
PROF = WS / "_edge_prof"


def white_ratio(png: Path) -> float:
    """在地图左半部分取一块（避开标记与图例），统计接近纯白的比例。

    瓦片加载成功时这里通常是绿地/水域/道路（近白比例 20% 左右）；
    瓦片缺失时是一整块 #F7F7F7（近白比例 60% 以上）。
    """
    im = Image.open(png).convert("RGB")
    w, h = im.size
    box = im.crop((int(w * 0.26), int(h * 0.50), int(w * 0.46), int(h * 0.62)))
    px = list(box.resize((60, 30)).getdata())
    near_white = sum(1 for r, g, b in px if r > 240 and g > 240 and b > 240)
    return near_white / len(px)


def capture(name: str, url: str, size: str, budget: int = 45000, tries: int = 4) -> bool:
    png = WS / "shots" / f"{name}.png"
    for i in range(1, tries + 1):
        if png.exists():
            png.unlink()
        subprocess.run([EDGE, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                        f"--user-data-dir={PROF}", f"--window-size={size}",
                        f"--virtual-time-budget={budget}", f"--screenshot={png}", url],
                       capture_output=True)
        time.sleep(2)
        if not png.exists():
            print(f"  try {i}: 没有产出文件")
            continue
        ratio = white_ratio(png)
        flag = "OK " if ratio < 0.50 else "白底"
        print(f"  try {i}: 白像素占比 {ratio:.1%} {flag}")
        if ratio < 0.50:
            return True
        time.sleep(4)
    return False


if __name__ == "__main__":
    name = sys.argv[1]
    url = sys.argv[2]
    size = sys.argv[3] if len(sys.argv) > 3 else "1600,1700"
    ok = capture(name, url, size)
    print(("RESULT OK   " if ok else "RESULT FAIL ") + name)
