# -*- coding: utf-8 -*-
"""把找到的战争机器红齿轮 logo 做成 Windows 图标（.ico 多尺寸 + 窗口用 png）。

白底转透明后做了去噪：alpha 中值滤波 + 低值截断，避免 JPG 噪点变成小黑点。
"""
import os
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'assets', 'logo-src1.png')

src = Image.open(SRC).convert('RGB')
w, h = src.size

# 1) 用「绿/蓝通道有多亮」反推覆盖率：白底 → 0，纯红 → 255
alpha = Image.new('L', (w, h))
sp, ap = src.load(), alpha.load()
for y in range(h):
    for x in range(w):
        r, g, b = sp[x, y]
        a = 255 - max(g, b)
        ap[x, y] = 0 if a < 45 else min(255, int(a * 1.08))

# 2) 去噪：中值滤波抹掉孤立噪点，再硬截一次
alpha = alpha.filter(ImageFilter.MedianFilter(3))
alpha = alpha.point(lambda v: 0 if v < 55 else (255 if v > 200 else v))

RED = (191, 30, 26)
cog = Image.new('RGBA', (w, h), RED + (0,))
cog.putalpha(alpha)
cog = cog.crop(cog.getbbox())

# 3) 深色圆角底 + 细红边，小尺寸下也看得清
S = 1024
base = Image.new('RGBA', (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(base)
pad, radius = 8, 220
d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=radius, fill=(20, 22, 25, 255))
d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=radius,
                    outline=(150, 26, 22, 255), width=14)

inner = int(S * 0.70)
cw, ch = cog.size
scale = inner / max(cw, ch)
cog2 = cog.resize((max(1, int(cw * scale)), max(1, int(ch * scale))), Image.LANCZOS)
base.alpha_composite(cog2, ((S - cog2.width) // 2, (S - cog2.height) // 2))

png_path = os.path.join(HERE, 'icon.png')
base.save(png_path)
ico_path = os.path.join(HERE, 'GearsTrainer.ico')
base.save(ico_path, sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print('写好：', png_path, ico_path, os.path.getsize(ico_path), 'bytes')
