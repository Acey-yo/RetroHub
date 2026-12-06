"""Einfache Kachelbilder (600x800) für die Moonlight-App-Liste – ohne Marken-Logos."""
from __future__ import annotations

from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # Pillow optional – dann ohne Bilder
    Image = None

FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)


def _font(size: int):
    for f in FONT_CANDIDATES:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def render_tile(dest: Path, big: str, name: str, colors: tuple[str, str], footer: str = "") -> Path | None:
    if Image is None:
        return None
    w, h = 600, 800
    top, bottom = _hex(colors[0]), _hex(colors[1])
    img = Image.new("RGB", (w, h))
    draw = ImageDraw.Draw(img)
    for y in range(h):
        t = y / (h - 1)
        draw.line([(0, y), (w, y)], fill=tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    # dezente Diagonalstreifen
    for x in range(-h, w, 48):
        draw.line([(x, h), (x + h, 0)], fill=tuple(min(255, c + 10) for c in bottom), width=2)
    size = 220 if len(big) <= 3 else 170 if len(big) <= 4 else 110
    f_big = _font(size)
    bbox = draw.textbbox((0, 0), big, font=f_big)
    draw.text(((w - (bbox[2] - bbox[0])) / 2, 250 - (bbox[3] - bbox[1]) / 2), big, font=f_big, fill=(255, 255, 255))
    f_name = _font(44)
    bbox = draw.textbbox((0, 0), name, font=f_name)
    draw.text(((w - (bbox[2] - bbox[0])) / 2, 520), name, font=f_name, fill=(255, 255, 255))
    if footer:
        f_foot = _font(32)
        bbox = draw.textbbox((0, 0), footer, font=f_foot)
        draw.text(((w - (bbox[2] - bbox[0])) / 2, 600), footer, font=f_foot, fill=(235, 235, 235))
    f_small = _font(26)
    draw.text((32, h - 60), "RetroHub", font=f_small, fill=(255, 255, 255))
    dest.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest, "PNG")
    return dest
