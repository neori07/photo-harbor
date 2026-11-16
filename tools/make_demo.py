"""生成示例照片（带 EXIF 时间 / GPS），仅用于演示与自动化测试。"""
from __future__ import annotations

import math
import random
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

OUT = Path(__file__).resolve().parent.parent / "demo_photos"
W, H = 1600, 1067
random.seed(20240501)
np.random.seed(20240501)


def gradient(top: tuple[int, int, int], bottom: tuple[int, int, int], w: int = W, h: int = H) -> Image.Image:
    t = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    a = np.array(top, dtype=np.float32)[None, None, :]
    b = np.array(bottom, dtype=np.float32)[None, None, :]
    arr = a * (1 - t) + b * t
    arr = np.repeat(arr, w, axis=1)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def grain(img: Image.Image, amount: float = 4.0) -> Image.Image:
    arr = np.asarray(img, dtype=np.float32)
    noise = np.random.normal(0, amount, (arr.shape[0], arr.shape[1], 1)).astype(np.float32)
    arr = np.clip(arr + noise, 0, 255)
    return Image.fromarray(arr.astype(np.uint8), "RGB")


def vignette(img: Image.Image, strength: float = 0.28) -> Image.Image:
    w, h = img.size
    y, x = np.ogrid[:h, :w]
    cx, cy = w / 2, h / 2
    d = ((x - cx) ** 2 + (y - cy) ** 2) / ((w * 0.62) ** 2 + (h * 0.62) ** 2)
    mask = np.clip(1 - strength * d, 0.45, 1.0)[..., None]
    arr = np.asarray(img, dtype=np.float32) * mask
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def bokeh(img: Image.Image, count: int, colors: list[tuple[int, int, int]], area: tuple[int, int, int, int],
          rmin: int = 10, rmax: int = 60, alpha: int = 55) -> Image.Image:
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = area
    for _ in range(count):
        r = random.randint(rmin, rmax)
        x = random.randint(x0, x1)
        y = random.randint(y0, y1)
        color = random.choice(colors) + (random.randint(alpha // 2, alpha),)
        draw.ellipse((x - r, y - r, x + r, y + r), fill=color)
    layer = layer.filter(ImageFilter.GaussianBlur(7))
    return Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")


def finish(img: Image.Image, strength: float = 0.22) -> Image.Image:
    return vignette(grain(img, 3.2), strength)


def sakura_lake() -> Image.Image:
    img = gradient((170, 205, 226), (238, 220, 205))
    draw = ImageDraw.Draw(img)
    # 远山
    draw.polygon([(0, 560), (220, 430), (390, 520), (600, 410), (840, 540), (1060, 455), (1300, 540), (1600, 470), (1600, 640), (0, 640)], fill=(126, 150, 146))
    draw.polygon([(0, 600), (260, 510), (500, 585), (760, 500), (1020, 590), (1280, 520), (1600, 590), (1600, 700), (0, 700)], fill=(88, 118, 112))
    # 湖面
    draw.rectangle((0, 640, W, H), fill=(177, 201, 205))
    for y in range(650, H, 18):
        offset = random.randint(-40, 40)
        draw.line((0, y, W, y + offset), fill=(196, 216, 218), width=2)
    # 远处塔
    draw.rectangle((1110, 445, 1140, 545), fill=(80, 75, 70))
    for i in range(4):
        y = 452 + i * 22
        draw.polygon([(1080, y + 12), (1125, y - 12), (1170, y + 12)], fill=(62, 58, 55))
    # 樱花枝
    branch = Image.new("RGBA", img.size, (0, 0, 0, 0))
    bd = ImageDraw.Draw(branch)
    bd.line((0, 80, 280, 180, 520, 160, 760, 250), fill=(58, 42, 38, 255), width=17, joint="curve")
    bd.line((250, 175, 340, 330), fill=(58, 42, 38, 255), width=9)
    bd.line((470, 165, 560, 300), fill=(58, 42, 38, 255), width=8)
    for _ in range(160):
        t = random.random()
        x = int(20 + t * 760) if random.random() < 0.7 else random.randint(0, 600)
        y = int(90 + random.random() * 280)
        r = random.randint(8, 22)
        color = random.choice([(246, 187, 199), (250, 208, 216), (236, 157, 176), (255, 225, 230)])
        bd.ellipse((x - r, y - r * 0.7, x + r, y + r * 0.7), fill=color + (random.randint(160, 235),))
    branch = branch.filter(ImageFilter.GaussianBlur(0.6))
    img = Image.alpha_composite(img.convert("RGBA"), branch).convert("RGB")
    draw = ImageDraw.Draw(img)
    # 飘落花瓣
    for _ in range(45):
        x, y = random.randint(0, W), random.randint(240, 900)
        r = random.randint(3, 8)
        draw.ellipse((x, y, x + r, y + r // 2), fill=(245, 190, 202))
    return finish(img, 0.18)


def sunset_lake() -> Image.Image:
    img = gradient((244, 158, 97), (70, 84, 116))
    draw = ImageDraw.Draw(img)
    # 太阳光晕
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for r, a in [(260, 16), (190, 28), (120, 45), (70, 80)]:
        gd.ellipse((980 - r, 380 - r, 980 + r, 380 + r), fill=(255, 219, 160, a))
    img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
    draw = ImageDraw.Draw(img)
    draw.ellipse((920, 320, 1040, 440), fill=(255, 232, 181))
    # 远山
    draw.polygon([(0, 520), (260, 440), (510, 515), (760, 430), (1080, 525), (1350, 450), (1600, 505), (1600, 640), (0, 640)], fill=(97, 79, 90))
    draw.polygon([(0, 590), (320, 520), (610, 595), (900, 515), (1210, 600), (1600, 540), (1600, 690), (0, 690)], fill=(62, 60, 74))
    # 水面
    draw.rectangle((0, 640, W, H), fill=(61, 76, 102))
    for i in range(80):
        y = 650 + i * 5
        width = random.randint(30, 260)
        x = random.randint(760, 1180) - width // 2
        draw.line((x, y, x + width, y), fill=(236, 170, 108, 255), width=random.randint(1, 3))
    # 小船
    draw.polygon([(500, 800), (690, 800), (650, 840), (540, 840)], fill=(34, 35, 42))
    draw.line((590, 800, 590, 690), fill=(34, 35, 42), width=5)
    draw.polygon([(595, 700), (700, 790), (595, 790)], fill=(52, 52, 60))
    return finish(img, 0.3)


def kyoto_maples() -> Image.Image:
    img = gradient((226, 190, 146), (110, 72, 56))
    draw = ImageDraw.Draw(img)
    # 寺院屋顶
    draw.polygon([(0, 700), (360, 610), (760, 660), (1120, 600), (1600, 680), (1600, 1067), (0, 1067)], fill=(67, 58, 52))
    draw.polygon([(0, 670), (420, 585), (850, 630), (1250, 575), (1600, 645), (1600, 690), (0, 720)], fill=(43, 42, 40))
    for x in range(60, W, 180):
        draw.rectangle((x, 650, x + 14, 760), fill=(92, 62, 48))
    # 红叶层
    foliage = Image.new("RGBA", img.size, (0, 0, 0, 0))
    fd = ImageDraw.Draw(foliage)
    for _ in range(900):
        x = random.randint(-60, W + 60)
        y = random.randint(-40, 560)
        r = random.randint(16, 52)
        color = random.choice([(174, 46, 34), (204, 73, 38), (232, 118, 39), (245, 158, 55), (134, 42, 38)])
        alpha = random.randint(120, 235)
        fd.ellipse((x - r, y - r * 0.7, x + r, y + r * 0.7), fill=color + (alpha,))
    foliage = foliage.filter(ImageFilter.GaussianBlur(1.6))
    img = Image.alpha_composite(img.convert("RGBA"), foliage).convert("RGB")
    draw = ImageDraw.Draw(img)
    # 石阶
    for i in range(7):
        y = 800 + i * 38
        draw.rectangle((360 - i * 18, y, 1240 + i * 18, y + 28), fill=(122, 110, 98))
        draw.line((360 - i * 18, y + 28, 1240 + i * 18, y + 28), fill=(79, 70, 62), width=3)
    # 灯笼
    for x in (1050, 1200):
        draw.line((x, 540, x, 660), fill=(35, 30, 28), width=4)
        draw.ellipse((x - 38, 640, x + 38, 730), fill=(215, 112, 62))
        draw.ellipse((x - 22, 650, x + 22, 720), fill=(241, 177, 104))
    return finish(img, 0.33)


def kyoto_street() -> Image.Image:
    img = gradient((38, 32, 36), (98, 67, 55))
    draw = ImageDraw.Draw(img)
    # 透视街道
    vanishing = (800, 500)
    draw.polygon([(0, 1067), (0, 300), (vanishing[0], vanishing[1]), (vanishing[0], 1067)], fill=(92, 74, 65))
    draw.polygon([(W, 1067), (W, 300), (vanishing[0], vanishing[1]), (vanishing[0], 1067)], fill=(72, 58, 52))
    for side in (-1, 1):
        for i in range(7):
            t = i / 7
            x = int(800 + side * (760 * (1 - t * 0.82)))
            y0 = int(1067 - 750 * (1 - t * 0.7))
            y1 = int(1067 - 300 * (1 - t * 0.55))
            w = int(170 * (1 - t * 0.75))
            color = (54, 43, 40) if i % 2 == 0 else (74, 55, 48)
            draw.rectangle((min(x, x - side * w), y0, max(x, x - side * w), y1), fill=color)
            # 门窗暖光
            if random.random() < 0.6:
                lx = x - side * w // 2
                draw.rectangle((lx - 22, y0 + 90, lx + 22, y0 + 210), fill=(216, 150, 86))
    # 路面反光
    draw.polygon([(0, 1067), (560, 620), (1040, 620), (1600, 1067)], fill=(54, 48, 48))
    for _ in range(50):
        y = random.randint(640, 1060)
        x = random.randint(450, 1150)
        draw.line((x, y, x + random.randint(20, 120), y), fill=(180, 126, 78), width=2)
    # 灯笼串
    for x in range(300, 1350, 150):
        y = 360 + abs(x - 800) // 5
        draw.line((x, 250, x, y - 40), fill=(28, 25, 25), width=3)
        draw.ellipse((x - 34, y - 40, x + 34, y + 34), fill=(206, 64, 48))
        draw.ellipse((x - 20, y - 28, x + 20, y + 22), fill=(242, 138, 88))
    return bokeh(finish(img, 0.4), 45, [(255, 180, 100), (255, 130, 80)], (200, 300, 1400, 900), 8, 26, 60)


def qingdao_beach() -> Image.Image:
    img = gradient((102, 174, 222), (198, 229, 238))
    draw = ImageDraw.Draw(img)
    # 云
    clouds = Image.new("RGBA", img.size, (0, 0, 0, 0))
    cd = ImageDraw.Draw(clouds)
    for _ in range(14):
        x = random.randint(0, W)
        y = random.randint(80, 330)
        for j in range(random.randint(3, 7)):
            r = random.randint(40, 100)
            cd.ellipse((x + j * 50 - r, y - r // 2, x + j * 50 + r, y + r // 2), fill=(255, 255, 255, random.randint(70, 140)))
    clouds = clouds.filter(ImageFilter.GaussianBlur(9))
    img = Image.alpha_composite(img.convert("RGBA"), clouds).convert("RGB")
    draw = ImageDraw.Draw(img)
    # 海
    draw.rectangle((0, 520, W, 820), fill=(36, 132, 162))
    draw.rectangle((0, 640, W, 830), fill=(29, 108, 143))
    for y in range(530, 820, 16):
        draw.line((0, y, W, y + random.randint(-4, 4)), fill=(92, 185, 199), width=random.randint(1, 3))
    # 沙滩
    draw.polygon([(0, 770), (W, 740), (W, H), (0, H)], fill=(224, 198, 157))
    for _ in range(300):
        x, y = random.randint(0, W), random.randint(790, H)
        draw.point((x, y), fill=random.choice([(197, 169, 128), (238, 216, 178), (208, 181, 140)]))
    # 遮阳伞
    draw.line((1250, 640, 1250, 900), fill=(84, 66, 53), width=8)
    draw.pieslice((1080, 540, 1420, 880), 180, 360, fill=(232, 104, 89))
    draw.pieslice((1080, 540, 1420, 880), 180, 270, fill=(244, 226, 196))
    # 海鸥
    for x, y in [(300, 250), (380, 220), (470, 270)]:
        draw.arc((x - 22, y - 12, x, y + 8), 200, 340, fill=(60, 65, 70), width=3)
        draw.arc((x, y - 12, x + 22, y + 8), 200, 340, fill=(60, 65, 70), width=3)
    return finish(img, 0.18)


def seafood_plate() -> Image.Image:
    img = gradient((109, 73, 57), (49, 35, 32))
    draw = ImageDraw.Draw(img)
    # 木桌纹理
    for y in range(0, H, 22):
        draw.line((0, y, W, y + random.randint(-6, 6)), fill=(72, 49, 40), width=2)
    # 盘子
    draw.ellipse((350, 220, 1250, 920), fill=(229, 220, 201))
    draw.ellipse((395, 260, 1205, 880), fill=(245, 239, 224))
    # 食物
    for _ in range(25):
        x, y = random.randint(470, 1120), random.randint(330, 790)
        r = random.randint(20, 55)
        draw.ellipse((x - r, y - r // 2, x + r, y + r // 2), fill=random.choice([(206, 92, 52), (226, 130, 66), (186, 61, 43), (240, 178, 92)]))
    # 柠檬
    for x, y in [(520, 380), (1080, 700), (980, 330)]:
        draw.ellipse((x - 42, y - 42, x + 42, y + 42), fill=(238, 206, 77))
        draw.ellipse((x - 30, y - 30, x + 30, y + 30), fill=(248, 232, 154))
        for a in range(0, 360, 60):
            draw.line((x, y, x + 26 * math.cos(math.radians(a)), y + 26 * math.sin(math.radians(a))), fill=(226, 196, 90), width=2)
    # 香草
    for _ in range(20):
        x, y = random.randint(600, 1000), random.randint(520, 680)
        draw.line((x, y, x + random.randint(-20, 20), y - random.randint(18, 36)), fill=(57, 108, 62), width=4)
    # 杯子
    draw.ellipse((1240, 300, 1470, 530), fill=(231, 218, 197))
    draw.ellipse((1270, 330, 1440, 500), fill=(88, 57, 43))
    return finish(img, 0.38)


def snow_forest() -> Image.Image:
    img = gradient((157, 185, 207), (225, 231, 235))
    draw = ImageDraw.Draw(img)
    # 雪地
    draw.polygon([(0, 650), (400, 620), (820, 670), (1200, 610), (1600, 660), (1600, H), (0, H)], fill=(236, 240, 243))
    draw.polygon([(0, 760), (500, 720), (1000, 770), (1600, 730), (1600, H), (0, H)], fill=(247, 249, 250))
    # 松树
    for x, scale in [(180, 1.1), (420, 0.8), (700, 1.2), (1010, 0.9), (1290, 1.15), (1480, 0.7)]:
        base = 720
        for i in range(4):
            y = base - i * 90 * scale
            half = (180 - i * 32) * scale
            draw.polygon([(x, y - 190 * scale), (x - half, y), (x + half, y)], fill=(38, 66, 58))
            draw.polygon([(x, y - 190 * scale), (x - half, y), (x - half * 0.1, y)], fill=(52, 84, 71))
            # 雪
            draw.polygon([(x, y - 190 * scale), (x - half * 0.75, y - 35 * scale), (x + half * 0.55, y - 20 * scale)], fill=(241, 246, 248))
    # 小木屋
    draw.rectangle((1120, 700, 1360, 880), fill=(105, 69, 52))
    draw.polygon([(1090, 710), (1240, 610), (1390, 710)], fill=(64, 46, 40))
    draw.polygon([(1090, 710), (1240, 610), (1390, 710)], fill=(247, 249, 250))
    draw.rectangle((1200, 780, 1260, 880), fill=(50, 36, 30))
    draw.rectangle((1150, 740, 1190, 780), fill=(240, 197, 112))
    # 飘雪
    for _ in range(240):
        x, y = random.randint(0, W), random.randint(0, H)
        r = random.randint(1, 4)
        draw.ellipse((x, y, x + r, y + r), fill=(255, 255, 255))
    return finish(img, 0.2)


def night_city() -> Image.Image:
    img = gradient((10, 16, 34), (31, 30, 53))
    draw = ImageDraw.Draw(img)
    # 远景楼群
    for layer, color in [(0, (22, 29, 48)), (1, (16, 21, 37))]:
        for x in range(-50, W + 100, 90):
            h = random.randint(180, 430) + layer * 50
            w = random.randint(55, 100)
            y = 780 - h + layer * 40
            draw.rectangle((x, y, x + w, 900 + layer * 60), fill=color)
            for wy in range(y + 22, 880, 30):
                for wx in range(x + 14, x + w - 10, 24):
                    if random.random() < 0.45:
                        draw.rectangle((wx, wy, wx + 9, wy + 12), fill=random.choice([(240, 194, 103), (222, 156, 84), (180, 206, 222)]))
    # 前景楼
    draw.rectangle((0, 720, 260, H), fill=(9, 13, 24))
    draw.rectangle((1330, 650, W, H), fill=(9, 13, 24))
    for wy in range(700, H, 36):
        for wx in range(30, 230, 40):
            if random.random() < 0.5:
                draw.rectangle((wx, wy, wx + 16, wy + 18), fill=(230, 179, 89))
    # 街道与车灯
    draw.polygon([(0, 1067), (650, 780), (1000, 780), (1600, 1067)], fill=(16, 18, 28))
    for _ in range(20):
        y = random.randint(850, 1050)
        x = random.randint(300, 1300)
        draw.line((x, y, x + random.randint(20, 80), y), fill=(232, 92, 63), width=3)
    # 月亮
    draw.ellipse((1280, 110, 1380, 210), fill=(246, 236, 200))
    return bokeh(finish(img, 0.36), 70, [(255, 186, 92), (255, 120, 70), (145, 190, 235)], (200, 500, 1400, 1000), 6, 30, 55)


def portrait() -> Image.Image:
    img = gradient((60, 40, 38), (22, 20, 24))
    # 暖色背景光
    img = bokeh(img, 80, [(231, 158, 84), (189, 103, 72), (246, 196, 120)], (0, 0, W, H), 10, 55, 40)
    draw = ImageDraw.Draw(img, "RGBA")
    # 身体
    draw.ellipse((500, 720, 1150, 1250), fill=(42, 50, 58, 255))
    draw.polygon([(560, 930), (680, 790), (930, 780), (1080, 910), (1120, 1067), (520, 1067)], fill=(53, 63, 72, 255))
    # 脖子
    draw.rectangle((760, 620, 880, 840), fill=(190, 136, 110, 255))
    # 脸
    draw.ellipse((650, 300, 990, 730), fill=(221, 166, 135, 255))
    # 头发
    draw.ellipse((620, 255, 1000, 600), fill=(38, 30, 28, 255))
    draw.ellipse((670, 330, 960, 620), fill=(221, 166, 135, 255))
    draw.polygon([(620, 390), (690, 260), (900, 260), (995, 430), (930, 360), (700, 360)], fill=(38, 30, 28, 255))
    # 五官（侧脸）
    draw.ellipse((795, 470, 830, 505), fill=(54, 40, 36, 255))
    draw.ellipse((875, 470, 910, 505), fill=(54, 40, 36, 255))
    draw.line((850, 510, 835, 570, 860, 578), fill=(160, 106, 88, 255), width=4)
    draw.arc((810, 570, 900, 630), 20, 160, fill=(142, 70, 65, 255), width=5)
    # 轮廓光
    glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.arc((620, 250, 1020, 740), 150, 320, fill=(255, 200, 140, 100), width=18)
    glow = glow.filter(ImageFilter.GaussianBlur(9))
    img = Image.alpha_composite(img.convert("RGBA"), glow).convert("RGB")
    return finish(img, 0.32)


def museum() -> Image.Image:
    img = gradient((206, 216, 219), (120, 133, 141))
    draw = ImageDraw.Draw(img)
    # 天空留白 + 混凝土体块
    draw.polygon([(0, 760), (520, 470), (1600, 380), (1600, H), (0, H)], fill=(191, 187, 178))
    draw.polygon([(0, 760), (520, 470), (760, 500), (300, 900), (0, 900)], fill=(160, 157, 150))
    draw.polygon([(520, 470), (980, 420), (1240, 600), (760, 680)], fill=(210, 206, 197))
    draw.polygon([(760, 680), (1240, 600), (1600, 760), (1600, 980), (900, 900)], fill=(177, 173, 165))
    # 阴影和线条
    draw.polygon([(520, 470), (760, 500), (300, 900), (0, 900), (0, 760)], fill=(146, 143, 137))
    draw.line((520, 470, 980, 420), fill=(231, 228, 219), width=5)
    draw.line((980, 420, 1240, 600), fill=(231, 228, 219), width=5)
    draw.line((760, 680, 1240, 600), fill=(80, 79, 76), width=4)
    # 入口
    draw.rectangle((1010, 700, 1180, 930), fill=(41, 44, 46))
    draw.rectangle((1010, 700, 1180, 930), outline=(220, 216, 206), width=6)
    # 人影
    draw.ellipse((1110, 850, 1130, 872), fill=(30, 30, 30))
    draw.polygon([(1090, 930), (1115, 872), (1135, 872), (1155, 930)], fill=(30, 30, 30))
    # 地面
    draw.polygon([(0, 930), (900, 900), (1600, 980), (1600, H), (0, H)], fill=(126, 124, 118))
    return finish(img, 0.24)


def cake() -> Image.Image:
    img = gradient((80, 54, 55), (40, 32, 38))
    draw = ImageDraw.Draw(img)
    # 桌面
    draw.rectangle((0, 700, W, H), fill=(96, 64, 57))
    for y in range(720, H, 28):
        draw.line((0, y, W, y + random.randint(-4, 4)), fill=(82, 53, 48), width=2)
    # 盘子
    draw.ellipse((440, 600, 1180, 900), fill=(230, 220, 206))
    draw.ellipse((490, 630, 1130, 870), fill=(244, 238, 226))
    # 蛋糕
    draw.rectangle((620, 410, 1000, 700), fill=(243, 201, 195))
    draw.ellipse((620, 360, 1000, 470), fill=(250, 222, 214))
    draw.rectangle((620, 560, 1000, 600), fill=(226, 168, 166))
    # 奶油
    for x in range(630, 1000, 32):
        draw.ellipse((x, 380, x + 26, 430), fill=(255, 239, 231))
        draw.ellipse((x + 4, 590, x + 24, 625), fill=(250, 224, 215))
    # 草莓
    for x, y in [(700, 410), (820, 390), (930, 415), (760, 480), (900, 500)]:
        draw.ellipse((x - 24, y - 20, x + 24, y + 26), fill=(191, 43, 47))
        draw.polygon([(x - 20, y - 20), (x, y - 40), (x + 20, y - 20)], fill=(59, 108, 56))
        for _ in range(5):
            draw.point((x + random.randint(-12, 12), y + random.randint(-10, 14)), fill=(245, 208, 171))
    # 蜡烛
    draw.rectangle((800, 300, 816, 380), fill=(242, 230, 205))
    draw.ellipse((802, 278, 814, 302), fill=(248, 181, 63))
    return bokeh(finish(img, 0.35), 30, [(255, 205, 150)], (0, 0, W, 400), 10, 30, 50)


def document() -> Image.Image:
    img = Image.new("RGB", (1240, 1754), (231, 228, 221))
    draw = ImageDraw.Draw(img)
    draw.rectangle((100, 80, 1140, 1670), fill=(252, 251, 248))
    draw.rectangle((100, 80, 1140, 1670), outline=(212, 208, 200), width=2)
    draw.rectangle((160, 140, 1080, 180), fill=(60, 64, 70))
    draw.rectangle((160, 230, 760, 246), fill=(190, 190, 188))
    draw.rectangle((160, 280, 980, 296), fill=(190, 190, 188))
    # 段落
    y = 360
    for block in range(4):
        draw.rectangle((160, y, 420, y + 24), fill=(78, 82, 88))
        y += 44
        for _ in range(random.randint(4, 7)):
            width = random.randint(700, 960)
            draw.rectangle((160, y, 160 + width, y + 14), fill=(198, 198, 196))
            y += 30
        y += 26
    # 表格
    draw.rectangle((160, 1180, 1080, 1420), outline=(110, 112, 115), width=2)
    for i in range(1, 4):
        draw.line((160, 1180 + i * 60, 1080, 1180 + i * 60), fill=(150, 152, 155), width=1)
    for x in (480, 780):
        draw.line((x, 1180, x, 1420), fill=(150, 152, 155), width=1)
    # 印章
    draw.ellipse((830, 1460, 1010, 1640), outline=(180, 52, 48), width=8)
    draw.ellipse((870, 1500, 970, 1600), outline=(180, 52, 48), width=3)
    return finish(img, 0.12)


def cat() -> Image.Image:
    img = gradient((84, 62, 54), (48, 39, 38))
    draw = ImageDraw.Draw(img)
    # 沙发
    draw.rectangle((0, 500, W, H), fill=(89, 91, 88))
    draw.ellipse((100, 420, 900, 820), fill=(105, 107, 103))
    draw.ellipse((950, 460, 1500, 840), fill=(96, 98, 95))
    draw.rectangle((0, 760, W, H), fill=(73, 75, 73))
    # 猫身体
    draw.ellipse((560, 480, 1160, 830), fill=(201, 119, 57))
    draw.ellipse((705, 380, 1015, 680), fill=(211, 132, 68))
    # 耳朵
    draw.polygon([(720, 430), (740, 300), (825, 400)], fill=(211, 132, 68))
    draw.polygon([(900, 400), (980, 300), (1000, 440)], fill=(211, 132, 68))
    draw.polygon([(742, 405), (754, 336), (804, 398)], fill=(224, 164, 150))
    draw.polygon([(916, 398), (966, 338), (980, 416)], fill=(224, 164, 150))
    # 脸
    draw.ellipse((760, 470, 825, 520), fill=(55, 84, 64))
    draw.ellipse((895, 470, 960, 520), fill=(55, 84, 64))
    draw.ellipse((778, 486, 805, 508), fill=(24, 28, 25))
    draw.ellipse((913, 486, 940, 508), fill=(24, 28, 25))
    draw.polygon([(850, 535), (875, 535), (862, 552)], fill=(170, 91, 80))
    draw.arc((820, 545, 860, 585), 20, 160, fill=(100, 60, 50), width=3)
    draw.arc((865, 545, 905, 585), 20, 160, fill=(100, 60, 50), width=3)
    # 胡须
    for side in (-1, 1):
        for dy in (-10, 0, 10):
            draw.line((862 + side * 40, 548 + dy, 862 + side * 150, 540 + dy * 2), fill=(235, 218, 195), width=2)
    # 尾巴
    draw.arc((1050, 570, 1350, 900), 250, 80, fill=(201, 119, 57), width=34)
    # 绿植
    draw.rectangle((1330, 560, 1450, 760), fill=(117, 76, 57))
    for _ in range(14):
        x, y = random.randint(1250, 1530), random.randint(380, 600)
        draw.ellipse((x - 60, y - 24, x + 60, y + 24), fill=random.choice([(49, 96, 61), (61, 116, 71), (38, 82, 53)]))
    return finish(img, 0.28)


def plant_room() -> Image.Image:
    img = gradient((213, 202, 184), (130, 118, 104))
    draw = ImageDraw.Draw(img)
    # 窗
    draw.rectangle((880, 80, 1480, 720), fill=(222, 232, 235))
    draw.rectangle((880, 80, 1480, 720), outline=(80, 71, 62), width=16)
    draw.line((1180, 80, 1180, 720), fill=(80, 71, 62), width=12)
    draw.line((880, 400, 1480, 400), fill=(80, 71, 62), width=12)
    # 墙与地板
    draw.rectangle((0, 720, W, H), fill=(146, 123, 100))
    for x in range(0, W, 120):
        draw.line((x, 720, x + 40, H), fill=(128, 106, 86), width=3)
    # 植物架
    draw.rectangle((100, 560, 820, 590), fill=(96, 69, 52))
    draw.rectangle((120, 590, 140, 920), fill=(96, 69, 52))
    draw.rectangle((780, 590, 800, 920), fill=(96, 69, 52))
    # 花盆
    for x, y, s in [(220, 700, 1.0), (480, 720, 0.8), (680, 680, 1.2)]:
        draw.polygon([(x - 70 * s, y), (x + 70 * s, y), (x + 50 * s, y + 150 * s), (x - 50 * s, y + 150 * s)], fill=(157, 96, 69))
        draw.rectangle((x - 76 * s, y - 18, x + 76 * s, y + 8), fill=(174, 108, 78))
    # 大叶子
    for _ in range(80):
        x = random.randint(80, 820)
        y = random.randint(200, 680)
        r = random.randint(30, 80)
        color = random.choice([(48, 102, 63), (64, 124, 75), (35, 83, 52), (82, 139, 83)])
        draw.ellipse((x - r, y - r // 2, x + r, y + r // 2), fill=color)
        draw.line((x - r, y, x + r, y), fill=(30, 70, 44), width=2)
    # 光斑
    img = bokeh(img, 30, [(249, 232, 189)], (850, 100, 1450, 700), 20, 70, 40)
    return finish(img, 0.22)


def save(img: Image.Image, name: str, when: datetime, gps: tuple[float, float] | None,
         make: str, model: str, quality: int = 88) -> None:
    exif = Image.Exif()
    exif[0x010F] = make
    exif[0x0110] = model
    exif[0x0132] = when.strftime("%Y:%m:%d %H:%M:%S")
    exif[0x9003] = when.strftime("%Y:%m:%d %H:%M:%S")
    exif[0x9004] = when.strftime("%Y:%m:%d %H:%M:%S")
    exif[0x829A] = (1, 250)
    exif[0x829D] = (28, 10)
    exif[0x8827] = 200
    exif[0x920A] = (50, 1)
    if gps:
        lat, lon = gps

        def dms(value: float) -> tuple[int, int, float]:
            value = abs(value)
            degrees = int(value)
            minutes_float = (value - degrees) * 60
            minutes = int(minutes_float)
            seconds = round((minutes_float - minutes) * 60, 2)
            return degrees, minutes, seconds

        exif[0x8825] = {
            1: "N" if lat >= 0 else "S",
            2: dms(lat),
            3: "E" if lon >= 0 else "W",
            4: dms(lon),
        }
    out = OUT / name
    if out.suffix.lower() == ".png":
        img.save(out, "PNG", optimize=True)
    else:
        img.save(out, "JPEG", quality=quality, optimize=True, progressive=True, exif=exif)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    specs = [
        ("2024-04-05_杭州西湖_樱花.jpg", sakura_lake(), datetime(2024, 4, 5, 16, 42), (30.2465, 120.1490), "SONY", "ILCE-7M3"),
        ("2024-04-05_西湖_日落.jpg", sunset_lake(), datetime(2024, 4, 5, 18, 21), (30.2465, 120.1490), "SONY", "ILCE-7M3"),
        ("2023-10-02_京都_红叶.jpg", kyoto_maples(), datetime(2023, 10, 2, 10, 15), (35.0094, 135.6668), "FUJIFILM", "X-T5"),
        ("2023-10-03_京都_街拍.jpg", kyoto_street(), datetime(2023, 10, 3, 19, 36), (35.0037, 135.7788), "FUJIFILM", "X-T5"),
        ("2022-07-18_青岛_海边.jpg", qingdao_beach(), datetime(2022, 7, 18, 15, 8), (36.0560, 120.3840), "Apple", "iPhone 14 Pro"),
        ("2022-07-19_青岛_海鲜.jpg", seafood_plate(), datetime(2022, 7, 19, 18, 55), (36.0560, 120.3840), "Apple", "iPhone 14 Pro"),
        ("2021-12-25_雪景_圣诞.jpg", snow_forest(), datetime(2021, 12, 25, 9, 30), (43.8170, 125.3230), "Canon", "EOS R5"),
        ("2021-12-25_夜晚_城市.jpg", night_city(), datetime(2021, 12, 25, 21, 12), (43.8170, 125.3230), "Canon", "EOS R5"),
        ("2024-06-10_人像_毕业照.jpg", portrait(), datetime(2024, 6, 10, 17, 20), (39.9990, 116.3260), "SONY", "ILCE-7M3"),
        ("2024-06-10_建筑_美术馆.jpg", museum(), datetime(2024, 6, 10, 14, 5), (39.9990, 116.3260), "SONY", "ILCE-7M3"),
        ("2023-02-14_美食_蛋糕.jpg", cake(), datetime(2023, 2, 14, 20, 30), (31.2304, 121.4737), "Apple", "iPhone 14 Pro"),
        ("2023-08-09_文档_合同截图.png", document(), datetime(2023, 8, 9, 11, 2), None, "Microsoft", "Windows"),
        ("2023-05-20_猫_橘猫.jpg", cat(), datetime(2023, 5, 20, 14, 45), (31.2304, 121.4737), "Apple", "iPhone 14 Pro"),
        ("2023-05-20_家_绿植.jpg", plant_room(), datetime(2023, 5, 20, 16, 10), (31.2304, 121.4737), "Apple", "iPhone 14 Pro"),
    ]
    for name, image, when, gps, make, model in specs:
        save(image, name, when, gps, make, model)
        print("generated", name)
    print(f"\n{len(specs)} photos -> {OUT}")


if __name__ == "__main__":
    main()
