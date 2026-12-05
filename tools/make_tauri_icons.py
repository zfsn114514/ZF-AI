"""生成 Tauri 需要的图标（圆角渐变 + 播放三角）。"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "src-tauri" / "icons"
OUT.mkdir(parents=True, exist_ok=True)

S = 1024


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def make(scale: int = 1) -> Image.Image:
    size = S * scale
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    # 圆角底
    radius = int(size * 0.24)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)

    base = Image.new("RGBA", (size, size), (8, 11, 18, 255))
    # 对角渐变
    grad = Image.new("RGBA", (size, size))
    gd = ImageDraw.Draw(grad)
    stops = [(0.0, (110, 231, 199)), (0.48, (124, 178, 255)), (1.0, (178, 141, 255))]
    steps = 512
    for i in range(steps):
        t = i / (steps - 1)
        if t < 0.48:
            color = lerp(stops[0][1], stops[1][1], t / 0.48)
        else:
            color = lerp(stops[1][1], stops[2][1], (t - 0.48) / 0.52)
        x0 = int(size * t)
        gd.rectangle([x0, 0, x0 + size // steps + 2, size], fill=(*color, 255))
    # 只保留左侧一条发光斜边，主体仍是深色
    glow = grad.filter(__import__("PIL.ImageFilter", fromlist=["GaussianBlur"]).GaussianBlur(size * 0.02))
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.ellipse(
        [int(-size * 0.15), int(-size * 0.2), int(size * 1.15), int(size * 0.95)],
        fill=(124, 178, 255, 60),
    )
    shadow = shadow.filter(__import__("PIL.ImageFilter", fromlist=["GaussianBlur"]).GaussianBlur(size * 0.08))

    img = Image.alpha_composite(img, shadow)
    img = Image.alpha_composite(img, base)
    # 顶部极光
    aurora = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aurora)
    ad.ellipse(
        [int(-size * 0.2), int(-size * 0.55), int(size * 1.2), int(size * 0.45)],
        fill=(110, 231, 199, 70),
    )
    aurora = aurora.filter(__import__("PIL.ImageFilter", fromlist=["GaussianBlur"]).GaussianBlur(size * 0.10))
    img = Image.alpha_composite(img, aurora)
    img = Image.alpha_composite(img, glow.point(lambda v: int(v * 0.18)))

    # 播放三角（渐变填充）
    tri_mask = Image.new("L", (size, size), 0)
    td = ImageDraw.Draw(tri_mask)
    cx, cy = size * 0.5, size * 0.52
    w, h = size * 0.30, size * 0.38
    td.polygon(
        [(cx - w * 0.42, cy - h / 2), (cx - w * 0.42, cy + h / 2), (cx + w * 0.62, cy)],
        fill=255,
    )
    tri = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    tri.paste(grad, (0, 0), tri_mask)
    img = Image.alpha_composite(img, tri)

    # 渐变描边
    ring_mask = Image.new("L", (size, size), 0)
    rd = ImageDraw.Draw(ring_mask)
    stroke = max(2, int(size * 0.008))
    rd.rounded_rectangle(
        [stroke, stroke, size - stroke, size - stroke],
        radius=radius,
        outline=255,
        width=stroke,
    )
    ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ring.paste(grad, (0, 0), ring_mask)
    ring.putalpha(ring_mask.point(lambda v: int(v * 0.55)))
    img = Image.alpha_composite(img, ring)

    # 右上角小点
    dot = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dd = ImageDraw.Draw(dot)
    r = size * 0.055
    dd.ellipse([size * 0.70 - r, size * 0.26 - r, size * 0.70 + r, size * 0.26 + r], fill=(110, 231, 199, 255))
    dot = dot.filter(__import__("PIL.ImageFilter", fromlist=["GaussianBlur"]).GaussianBlur(size * 0.004))
    img = Image.alpha_composite(img, dot)

    img.putalpha(mask)
    return img


base = make(1)
for name, size in {
    "32x32.png": 32,
    "128x128.png": 128,
    "128x128@2x.png": 256,
    "icon.png": 512,
    "Square30x30Logo.png": 30,
    "Square44x44Logo.png": 44,
    "Square71x71Logo.png": 71,
    "Square89x89Logo.png": 89,
    "Square107x107Logo.png": 107,
    "Square142x142Logo.png": 142,
    "Square150x150Logo.png": 150,
    "Square284x284Logo.png": 284,
    "Square310x310Logo.png": 310,
    "StoreLogo.png": 50,
}.items():
    base.resize((size, size), Image.LANCZOS).save(OUT / name)

base.resize((256, 256), Image.LANCZOS).save(
    OUT / "icon.ico",
    sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
)
print("icons ->", OUT)
