"""生成 ZF AI 安卓图标（紫渐变圆角方块 + 白色 Z）。"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1] / "app" / "src" / "main" / "res"
SIZE = 1024
PAD = 0.06
RADIUS = 0.225

TOP = (139, 111, 240)
BOTTOM = (196, 169, 255)
DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def gradient(size: int) -> Image.Image:
    img = Image.new("RGB", (1, size))
    px = img.load()
    for y in range(size):
        t = y / max(1, size - 1)
        r = round(TOP[0] + (BOTTOM[0] - TOP[0]) * t)
        g = round(TOP[1] + (BOTTOM[1] - TOP[1]) * t)
        b = round(TOP[2] + (BOTTOM[2] - TOP[2]) * t)
        px[0, y] = (r, g, b)
    return img.resize((size, size))


def make_icon(size: int) -> Image.Image:
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    inset = int(size * PAD)
    box = (inset, inset, size - inset, size - inset)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        box, radius=int(size * RADIUS), fill=255
    )
    body = gradient(size).convert("RGBA")
    canvas.paste(body, (0, 0), mask)

    font = None
    for candidate in ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/arialbd.ttf"):
        try:
            font = ImageFont.truetype(candidate, int(size * 0.60))
            break
        except OSError:
            continue
    draw = ImageDraw.Draw(canvas)
    text = "Z"
    if font is not None:
        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            ((size - tw) / 2 - bbox[0], (size - th) / 2 - bbox[1]),
            text,
            font=font,
            fill=(255, 255, 255, 255),
        )
    else:
        draw.rectangle(
            [size * 0.3, size * 0.3, size * 0.7, size * 0.7], fill=(255, 255, 255, 255)
        )
    return canvas


def main() -> None:
    master = make_icon(SIZE)
    for density in DENSITIES:
        (ROOT / f"mipmap-{density}").mkdir(parents=True, exist_ok=True)
    master.save(ROOT / "mipmap-xxxhdpi" / "ic_launcher.png")
    for density, px in DENSITIES.items():
        folder = ROOT / f"mipmap-{density}"
        folder.mkdir(parents=True, exist_ok=True)
        master.resize((px, px), Image.LANCZOS).save(folder / "ic_launcher.png")
    # 设置页用的 256 大图（可选）
    master.resize((256, 256), Image.LANCZOS).save(ROOT / "mipmap-xxxhdpi" / "ic_launcher_large.png")
    print("ok")


if __name__ == "__main__":
    main()
