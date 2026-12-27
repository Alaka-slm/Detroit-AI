"""Original, generic interface fixtures with explicit reference text."""
from pathlib import Path
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from .capture import Frame

SCREENS = [
    [("主菜单", 80, 60), ("开始练习", 85, 200), ("设置", 85, 275),
     ("退出", 85, 350), ("TRAINING 42", 800, 60)],
    [("设置", 80, 60), ("音量", 85, 200), ("显示模式", 85, 275),
     ("分辨率", 85, 350), ("1920 x 1080", 740, 350), ("返回", 80, 640)],
    [("目标：找到蓝色雨伞", 52, 50), ("按 E 交互", 510, 290),
     ("林晓：我们从北门出发。", 365, 595)],
    [("请选择", 560, 80), ("询问路线", 365, 245), ("原地等待", 710, 245),
     ("剩余 15 秒", 540, 420), ("陈宁：天快黑了。", 420, 595)],
    [("目标：返回车站", 52, 50), ("按 F 查看", 510, 290),
     ("林晓：请看那边的路标。", 365, 595)],
    [("请选择", 560, 80), ("继续前进", 365, 245), ("返回车站", 710, 245),
     ("陈宁：你准备好了吗？", 420, 595)],
]


def fixture(index, width=1280):
    scale = width/1280
    h = round(720*scale)
    img = Image.new("RGB", (width, h), "#142638")
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", round(32*scale))
    for text, x, y in SCREENS[index]:
        draw.text((round(x*scale), round(y*scale)), text, fill="#f6f8ff", font=font)
    return Frame(index+1, time.time_ns()//1_000_000, time.perf_counter(),
                 cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR), (0, 0), (width, h), 0)


if __name__ == "__main__":
    out = Path("phase4-results")
    out.mkdir(exist_ok=True)
    for i in range(len(SCREENS)):
        cv2.imwrite(str(out/f"sample-{i}.png"), fixture(i).image)
