"""电台封面自动生成模块（1500x1500 高清正方形 PNG，完全符合 Apple 播客与 CarPlay 规范）。"""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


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


def generate_cover_art(
    out_path: Path,
    station_name: str = "行途新闻广播",
    english_name: str = "DRIVE NEWS FM",
    subtitle: str = "每日要闻 · 全球局势 · 科技前沿",
    size: int = 1500,
) -> Path:
    """生成经典深蓝琥珀金广播风格电台封面。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (size, size), (10, 22, 46))
    draw = ImageDraw.Draw(img)

    # 深邃夜航蓝垂直渐变背景
    for y in range(size):
        ratio = y / size
        r = int(11 + 12 * ratio)
        g = int(24 + 22 * ratio)
        b = int(52 + 34 * ratio)
        draw.line([(0, y), (size, y)], fill=(r, g, b))

    # 广播电波同心圆弧装饰（右上象限透出科技广播感）
    cx, cy = int(size * 0.82), int(size * 0.22)
    for radius, color, width in [
        (240, (42, 82, 138), 6),
        (390, (34, 68, 118), 5),
        (550, (28, 56, 100), 4),
        (730, (23, 46, 86), 3),
        (930, (19, 39, 75), 3),
    ]:
        bbox = [cx - radius, cy - radius, cx + radius, cy + radius]
        draw.ellipse(bbox, outline=color, width=width)

    # 左上金色广播台标徽章（自动居中留白）
    badge_x, badge_y = 110, 120
    badge_w, badge_h = 368, 76
    badge_text = "LIVE · CARPLAY"
    draw.rounded_rectangle([badge_x, badge_y, badge_x + badge_w, badge_y + badge_h], radius=38, fill=(214, 158, 46))
    font_badge = _load_font(34, bold=True)
    bbox = draw.textbbox((0, 0), badge_text, font=font_badge)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(
        (badge_x + (badge_w - tw) / 2 - bbox[0], badge_y + (badge_h - th) / 2 - bbox[1]),
        badge_text,
        fill=(14, 24, 46),
        font=font_badge,
    )

    # 顶部电波波形装饰条
    bar_heights = [28, 52, 92, 60, 118, 76, 44, 104, 132, 80, 56, 94, 42, 30]
    bx = 115
    by_center = 420
    for h in bar_heights:
        draw.rounded_rectangle(
            [bx, by_center - h // 2, bx + 16, by_center + h // 2],
            radius=8,
            fill=(232, 180, 72),
        )
        bx += 32

    # 主标题（超大清晰字号，车载屏幕一目了然）
    font_title = _load_font(170, bold=True)
    font_en = _load_font(56, bold=True)
    font_sub = _load_font(50, bold=False)

    draw.text((110, 550), station_name, fill=(248, 250, 252), font=font_title)

    # 金色分隔线
    draw.rectangle([115, 785, 420, 795], fill=(214, 158, 46))

    draw.text((115, 835), english_name, fill=(214, 158, 46), font=font_en)
    draw.text((115, 935), subtitle, fill=(185, 204, 228), font=font_sub)

    # 底部广播刻度标尺（经典收音机 FM 调频视觉彩蛋）
    ruler_y = 1230
    draw.line([(110, ruler_y), (size - 110, ruler_y)], fill=(74, 106, 150), width=4)
    font_scale = _load_font(30, bold=False)
    for i in range(25):
        tx = 110 + i * int((size - 220) / 24)
        is_major = (i % 4 == 0)
        h = 34 if is_major else 18
        col = (214, 158, 46) if i == 12 else (112, 146, 190)
        draw.line([(tx, ruler_y - h), (tx, ruler_y + h // 2)], fill=col, width=4 if is_major else 2)
        if is_major:
            label = f"{88 + i // 2:.0f}.0"
            draw.text((tx - 28, ruler_y + 30), label, fill=(140, 170, 206), font=font_scale)

    # 红色调频指针
    ptr_x = 110 + 12 * int((size - 220) / 24)
    draw.rectangle([ptr_x - 4, ruler_y - 52, ptr_x + 4, ruler_y + 24], fill=(239, 83, 80))

    img.save(out_path, format="PNG", optimize=True)
    return out_path
