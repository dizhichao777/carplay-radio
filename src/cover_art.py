"""电台封面自动生成模块（1500x1500 阳光晨曦风格 PNG，完全符合 Apple 播客与 CarPlay 规范）。"""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\simsun.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/System/Library/Fonts/PingFang.ttc",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _draw_sunny_fallback_bg(size: int) -> Image.Image:
    """无底图时的纯代码阳光晨曦背景（明快晴空蓝 + 暖阳奶油金）。"""
    img = Image.new("RGB", (size, size), (255, 248, 232))
    draw = ImageDraw.Draw(img)
    for y in range(size):
        t = y / size
        if t < 0.45:
            k = t / 0.45
            r = int(214 + (255 - 214) * k)
            g = int(238 + (246 - 238) * k)
            b = int(252 + (222 - 252) * k)
        else:
            k = (t - 0.45) / 0.55
            r = int(255 + (255 - 255) * k)
            g = int(246 + (214 - 246) * k)
            b = int(222 + (150 - 222) * k)
        draw.line([(0, y), (size, y)], fill=(r, g, b))

    # 右上暖阳与柔和同心电波光环
    cx, cy = int(size * 0.80), int(size * 0.22)
    for rad, col in [
        (520, (255, 236, 186)),
        (370, (255, 224, 150)),
        (240, (255, 206, 108)),
        (145, (255, 182, 66)),
    ]:
        draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=col)
    return img


def generate_cover_art(
    out_path: Path,
    station_name: str = "行途新闻广播",
    english_name: str = "DRIVE NEWS FM",
    subtitle: str = "每日要闻 · 全球局势 · 科技前沿",
    size: int = 1500,
    bg_image_path: Path | None = None,
) -> Path:
    """生成阳光清朗风格的 1500x1500 电台封面（支持叠加高清晨曦插画底图）。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    if bg_image_path and bg_image_path.exists():
        base = Image.open(bg_image_path).convert("RGBA")
        # 居中裁切正方形并高质量缩放到 1500x1500
        w, h = base.size
        side = min(w, h)
        left, top = (w - side) // 2, (h - side) // 2
        base = base.crop((left, top, left + side, top + side)).resize(
            (size, size), Image.Resampling.LANCZOS
        )
    else:
        base = _draw_sunny_fallback_bg(size).convert("RGBA")

    img = base.copy()
    draw = ImageDraw.Draw(img)

    # 左上暖橙阳光台标徽章
    badge_x, badge_y = 112, 120
    badge_w, badge_h = 376, 78
    badge_text = "MORNING · CARPLAY"
    draw.rounded_rectangle(
        [badge_x, badge_y, badge_x + badge_w, badge_y + badge_h],
        radius=39,
        fill=(240, 120, 40),
    )
    font_badge = _load_font(30, bold=True)
    bbox = draw.textbbox((0, 0), badge_text, font=font_badge)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(
        (badge_x + (badge_w - tw) / 2 - bbox[0], badge_y + (badge_h - th) / 2 - bbox[1]),
        badge_text,
        fill=(255, 253, 248),
        font=font_badge,
    )

    # 顶部明快暖金电波音律条
    bar_heights = [24, 48, 84, 54, 106, 70, 42, 92, 114, 72, 48, 82, 38, 24]
    bx = 118
    by_center = 342
    for idx, bh in enumerate(bar_heights):
        col = (240, 124, 42) if idx % 2 == 0 else (246, 168, 52)
        draw.rounded_rectangle(
            [bx, by_center - bh // 2, bx + 16, by_center + bh // 2],
            radius=8,
            fill=col,
        )
        bx += 32

    # 主标题与副标题（深海晨蓝配极轻柔白光衬底，在阳光晴空上极度清爽锐利）
    font_title = _load_font(166, bold=True)
    font_en = _load_font(52, bold=True)
    font_sub = _load_font(46, bold=True)

    draw.text((113, 463), station_name, fill=(255, 255, 255, 195), font=font_title)
    draw.text((110, 458), station_name, fill=(21, 50, 78), font=font_title)

    # 暖阳珊瑚橙分隔条
    draw.rounded_rectangle([116, 686, 408, 698], radius=6, fill=(240, 120, 40))

    draw.text((116, 730), english_name, fill=(212, 96, 26), font=font_en)
    draw.text((116, 816), subtitle, fill=(45, 82, 117), font=font_sub)

    rgb = img.convert("RGB")
    if out_path.suffix.lower() in (".jpg", ".jpeg"):
        rgb.save(out_path, format="JPEG", quality=92, subsampling=0, optimize=True)
    else:
        rgb.save(out_path, format="PNG", optimize=True)
    return out_path
