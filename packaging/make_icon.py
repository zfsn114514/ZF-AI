"""生成应用图标 packaging/nexus.ico（Pillow 绘制简洁 "N" 标识）。

用法::

    python packaging/make_icon.py [输出路径]

独立可重复运行；不依赖网络。多尺寸 ICO（256/128/64/48/32/16）。
"""
from __future__ import annotations

import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError as exc:  # pragma: no cover
    raise SystemExit(
        f"缺少 Pillow（{exc}）。请先安装：python -m pip install pillow>=10,<12"
    ) from exc

ROOT = Path(__file__).resolve().parents[1]
#: 图标同时放在 ``src/nexus_ai/assets/``（运行时加载、打包时一起带走）
DEFAULT_OUT = ROOT / "src" / "nexus_ai" / "assets" / "nexus.ico"
#: 兼容旧路径：仓库根的 packaging/nexus.ico 仍然生成一份
LEGACY_OUT = Path(__file__).resolve().parent / "nexus.ico"

# 主题色与 UI 深色主题一致
BG_TOP = (24, 28, 38)      # 深蓝黑
BG_BOTTOM = (38, 46, 64)   # 渐变底
ACCENT = (91, 141, 239)    # 品牌蓝（与 Avatar 头像色一致）

SIZES = [256, 128, 64, 48, 32, 16]


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in (
        r"C:\Windows\Fonts\arialbd.ttf",  # Arial Bold
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def draw_icon(size: int) -> Image.Image:
    """绘制 size×size 的单帧图标。"""
    scale = size / 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 圆角矩形背景（垂直渐变）
    radius = int(56 * scale)
    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    base_draw = ImageDraw.Draw(base)
    base_draw.rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=radius, fill=BG_BOTTOM
    )
    # 渐变叠加：逐行 alpha 蒙版
    gradient = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    grad_draw = ImageDraw.Draw(gradient)
    for y in range(size):
        t = y / max(size - 1, 1)
        color = tuple(int(a + (b - a) * t) for a, b in zip(BG_BOTTOM, BG_TOP))
        grad_draw.line([(0, y), (size, y)], fill=color)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    img.paste(gradient, (0, 0), mask)
    img.alpha_composite(base)

    # "N" 字标（品牌蓝，底部微阴影增强可读性）
    font = _font(int(168 * scale))
    text = "N"
    left, top, right, bottom = draw.textbbox((0, 0), text, font=font)
    tw, th = right - left, bottom - top
    x = (size - tw) // 2 - left
    y = (size - th) // 2 - top
    shadow_offset = max(2, int(6 * scale))
    draw.text((x + shadow_offset, y + shadow_offset), text, font=font, fill=(0, 0, 0, 120))
    draw.text((x, y), text, font=font, fill=ACCENT)

    # 右下角小圆点（点缀）
    dot_r = max(3, int(18 * scale))
    cx, cy = int(size * 0.82), int(size * 0.84)
    draw.ellipse(
        [cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r],
        fill=ACCENT,
    )
    return img


def make_icon(out: Path = DEFAULT_OUT) -> Path:
    frames = [draw_icon(s) for s in SIZES]
    out.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(out, format="ICO", sizes=[(s, s) for s in SIZES], append_images=frames[1:])
    if out != LEGACY_OUT:
        # 同步一份到 packaging/（打包脚本的检查点）
        try:
            frames[0].save(
                LEGACY_OUT,
                format="ICO",
                sizes=[(s, s) for s in SIZES],
                append_images=frames[1:],
            )
        except OSError:
            pass
    return out


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_OUT
    path = make_icon(target)
    print(f"图标已生成: {path} ({path.stat().st_size} bytes, sizes={SIZES})")
