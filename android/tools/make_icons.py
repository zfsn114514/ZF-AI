"""生成 ZF AI 安卓图标（薄荷-天蓝-淡紫极光渐变圆角方块 + 深色 Z）。"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1] / "app" / "src" / "main" / "res"
SIZE = 1024
PAD = 0.06
RADIUS = 0.225

# 与 Ui.java / 桌面端同一套极光色
STOPS = [(110, 231, 199), (124, 178, 255), (178, 141, 255)]
DENSITIES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def _mix(a, b, t: float):
    return (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
    )


def gradient(size: int) -> Image.Image:
    """左上薄荷 → 中间天蓝 → 右下淡紫的对角渐变。"""
    img = Image.new("RGB", (size, size))
    px = img.load()
    last = max(1, 2 * (size - 1))
    for y in range(size):
        for x in range(size):
            t = (x + y) / last
            if t <= 0.5:
                color = _mix(STOPS[0], STOPS[1], t / 0.5)
            else:
                color = _mix(STOPS[1], STOPS[2], (t - 0.5) / 0.5)
            px[x, y] = color
    return img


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
            font = ImageFont.truetype(candidate, int(size * 0.58))
            break
        except OSError:
            continue
    draw = ImageDraw.Draw(canvas)
    text = "Z"
    ink = (5, 7, 11, 255)
    if font is not None:
        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        draw.text(
            ((size - tw) / 2 - bbox[0], (size - th) / 2 - bbox[1]),
            text,
            font=font,
            fill=ink,
        )
    else:
        draw.rectangle(
            [size * 0.3, size * 0.3, size * 0.7, size * 0.7], fill=ink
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
