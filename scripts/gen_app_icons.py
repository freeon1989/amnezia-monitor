# -*- coding: utf-8 -*-
"""Собрать значки Amnezia Monitor из мастер-картинки.

Мастер: assets/brand/icon-1024.png (квадрат, углы за скруглением прозрачные).
Первый раз: python scripts/gen_app_icons.py --source path/to/approved.jpg

Пишет:
  * Windows: assets/brand/AmneziaMonitor.ico (16, 24, 32, 48, 64, 128, 256) и favicon.ico
  * macOS: assets/brand/AmneziaMonitor.icns и Assets.xcassets (iconset)
  * Android: mipmap-* (ic_launcher, ic_launcher_round) и adaptive foreground
  * панель: icon-32.png, icon-128.png, icon-192.png
"""
from __future__ import annotations

import argparse
import io
import json
import re
import struct
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
BRAND = ROOT / "assets" / "brand"
MASTER = BRAND / "icon-1024.png"

# Доля холста adaptive foreground (108dp), которую занимает мастер.
# Лицо и визор остаются внутри круга 66dp; волосы почти не режет маска 72dp.
ADAPTIVE_SCALE = 0.76

ANDROID_LEGACY = {
    "mipmap-mdpi": 48,
    "mipmap-hdpi": 72,
    "mipmap-xhdpi": 96,
    "mipmap-xxhdpi": 144,
    "mipmap-xxxhdpi": 192,
}
ANDROID_FG = {
    "drawable-mdpi": 108,
    "drawable-hdpi": 162,
    "drawable-xhdpi": 216,
    "drawable-xxhdpi": 324,
    "drawable-xxxhdpi": 432,
}
ICO_SIZES = (16, 24, 32, 48, 64, 128, 256)
MAC_ICONSET = (
    ("icon_16x16.png", 16),
    ("icon_16x16@2x.png", 32),
    ("icon_32x32.png", 32),
    ("icon_32x32@2x.png", 64),
    ("icon_128x128.png", 128),
    ("icon_128x128@2x.png", 256),
    ("icon_256x256.png", 256),
    ("icon_256x256@2x.png", 512),
    ("icon_512x512.png", 512),
    ("icon_512x512@2x.png", 1024),
)


def _resized(master: Image.Image, size: int) -> Image.Image:
    if master.size == (size, size):
        img = master.copy()
    else:
        img = master.resize((size, size), Image.Resampling.LANCZOS)
    if size <= 32:
        # На 16–32 px визор занимает 1–2 пикселя. Чуть поднимаем светлые каналы,
        # чтобы бирюзовое свечение не схлопнулось в серое пятно.
        img = _lift_highlights(img)
    return img


def _lift_highlights(img: Image.Image) -> Image.Image:
    out = img.copy()
    px = out.load()
    w, h = out.size

    def lift(c: int) -> int:
        if c < 16:
            return c
        return min(255, int((c - 16) * 1.4 + 16))

    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a:
                px[x, y] = (lift(r), lift(g), lift(b), a)
    return out


def _save_png(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", optimize=True)


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def save_ico(master: Image.Image, path: Path, sizes: tuple[int, ...]) -> None:
    # Pillow сам уменьшает исходник до каждого размера и пишет 256 как PNG внутри ICO.
    largest = max(sizes)
    base = _resized(master, largest)
    base.save(path, format="ICO", sizes=[(s, s) for s in sizes])


def save_icns(master: Image.Image, path: Path) -> None:
    """ICNS из PNG-блоков (icp4…ic14). iconutil на Linux нет."""
    chunks = [
        (b"icp4", 16),
        (b"icp5", 32),
        (b"ic11", 32),   # 16 pt @2x
        (b"icp6", 64),
        (b"ic12", 64),   # 32 pt @2x
        (b"ic07", 128),
        (b"ic08", 256),
        (b"ic13", 256),  # 128 pt @2x
        (b"ic09", 512),
        (b"ic14", 512),  # 256 pt @2x
        (b"ic10", 1024),
    ]
    parts = []
    cache: dict[int, bytes] = {}
    for ostype, size in chunks:
        data = cache.get(size)
        if data is None:
            data = _png_bytes(_resized(master, size))
            cache[size] = data
        parts.append(ostype + struct.pack(">I", 8 + len(data)) + data)
    body = b"".join(parts)
    path.write_bytes(b"icns" + struct.pack(">I", 8 + len(body)) + body)


def punch_rounded_corners(src: Image.Image, thresh: int = 10) -> Image.Image:
    """Чёрное поле за скруглением — прозрачное. Бирюзовая кромка не даёт заливке съесть фон внутри."""
    from collections import deque

    rgb = src.convert("RGB")
    w, h = rgb.size
    src_px = rgb.load()
    outside = bytearray(w * h)
    q: deque[tuple[int, int]] = deque()

    def push(x: int, y: int) -> None:
        i = y * w + x
        if outside[i]:
            return
        r, g, b = src_px[x, y]
        if max(r, g, b) > thresh:
            return
        outside[i] = 1
        q.append((x, y))

    for x in range(w):
        push(x, 0)
        push(x, h - 1)
    for y in range(h):
        push(0, y)
        push(w - 1, y)
    while q:
        x, y = q.popleft()
        if x > 0:
            push(x - 1, y)
        if x + 1 < w:
            push(x + 1, y)
        if y > 0:
            push(x, y - 1)
        if y + 1 < h:
            push(x, y + 1)

    out = rgb.convert("RGBA")
    px = out.load()
    for y in range(h):
        row = y * w
        for x in range(w):
            if outside[row + x]:
                px[x, y] = (0, 0, 0, 0)
    return out


def field_color(master: Image.Image) -> tuple[int, int, int]:
    """Тёмный фон значка (не чёрные прозрачные углы) — цвет слоя adaptive background."""
    px = master.load()
    w, h = master.size
    acc = [0, 0, 0]
    n = 0
    for y in range(int(h * 0.2), int(h * 0.8), 4):
        for x in range(int(w * 0.08), int(w * 0.22), 3):
            r, g, b, a = px[x, y]
            if a < 200:
                continue
            if max(r, g, b) > 28:
                continue
            acc[0] += r
            acc[1] += g
            acc[2] += b
            n += 1
    if not n:
        return (7, 11, 18)
    return tuple(c // n for c in acc)  # type: ignore[return-value]


def adaptive_foreground(master: Image.Image, size: int) -> Image.Image:
    """Мастер по центру холста 108dp. Лицо внутри безопасной зоны, углы прозрачные."""
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    inner = max(1, int(round(size * ADAPTIVE_SCALE)))
    icon = _resized(master, inner)
    off = (size - inner) // 2
    canvas.paste(icon, (off, off), icon)
    return canvas


def circle_icon(master: Image.Image, size: int) -> Image.Image:
    icon = _resized(master, size)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, size - 1, size - 1], fill=255)
    icon.putalpha(mask)
    return icon


def build_master(source: Path) -> Image.Image:
    im = Image.open(source).convert("RGB")
    side = min(im.size)
    if im.size != (side, side):
        left = (im.width - side) // 2
        top = (im.height - side) // 2
        im = im.crop((left, top, left + side, top + side))
    if side != 1024:
        im = im.resize((1024, 1024), Image.Resampling.LANCZOS)
    return punch_rounded_corners(im)


def write_android(master: Image.Image) -> None:
    res = ROOT / "android" / "app" / "src" / "main" / "res"
    for folder, size in ANDROID_LEGACY.items():
        _save_png(_resized(master, size), res / folder / "ic_launcher.png")
        _save_png(circle_icon(master, size), res / folder / "ic_launcher_round.png")
    for folder, size in ANDROID_FG.items():
        _save_png(adaptive_foreground(master, size), res / folder / "ic_launcher_foreground.png")
    _save_png(_resized(master, 168), res / "drawable-xxxhdpi" / "brand_icon.png")
    vector = res / "drawable" / "ic_launcher_foreground.xml"
    if vector.is_file():
        vector.unlink()


def write_macos_iconset(master: Image.Image) -> None:
    iconset = (
        ROOT / "macos" / "AmneziaMonitor" / "Assets.xcassets" / "AppIcon.appiconset"
    )
    images = []
    for name, size in MAC_ICONSET:
        _save_png(_resized(master, size), iconset / name)
    spec = [
        ("16x16", "1x", "icon_16x16.png"),
        ("16x16", "2x", "icon_16x16@2x.png"),
        ("32x32", "1x", "icon_32x32.png"),
        ("32x32", "2x", "icon_32x32@2x.png"),
        ("128x128", "1x", "icon_128x128.png"),
        ("128x128", "2x", "icon_128x128@2x.png"),
        ("256x256", "1x", "icon_256x256.png"),
        ("256x256", "2x", "icon_256x256@2x.png"),
        ("512x512", "1x", "icon_512x512.png"),
        ("512x512", "2x", "icon_512x512@2x.png"),
    ]
    for size, scale, name in spec:
        images.append({"size": size, "idiom": "mac", "filename": name, "scale": scale})
    (iconset / "Contents.json").write_text(
        json.dumps({"images": images, "info": {"version": 1, "author": "xcode"}}, indent=2) + "\n",
        encoding="utf-8",
    )
    catalog = iconset.parent
    (catalog / "Contents.json").write_text(
        json.dumps({"info": {"version": 1, "author": "xcode"}}, indent=2) + "\n",
        encoding="utf-8",
    )
    imageset = catalog / "BrandIcon.imageset"
    _save_png(_resized(master, 36), imageset / "brand_36.png")
    _save_png(_resized(master, 72), imageset / "brand_72.png")
    (imageset / "Contents.json").write_text(
        json.dumps(
            {
                "images": [
                    {"idiom": "mac", "scale": "1x", "filename": "brand_36.png"},
                    {"idiom": "mac", "scale": "2x", "filename": "brand_72.png"},
                ],
                "info": {"version": 1, "author": "xcode"},
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def write_launcher_color(rgb: tuple[int, int, int]) -> None:
    path = ROOT / "android" / "app" / "src" / "main" / "res" / "values" / "colors.xml"
    text = path.read_text(encoding="utf-8")
    hex_color = "#FF%02X%02X%02X" % rgb
    new, n = re.subn(
        r'(<color name="ic_launcher_background">)#[0-9A-Fa-f]{6,8}(</color>)',
        r"\1" + hex_color + r"\2",
        text,
        count=1,
    )
    if n != 1:
        raise SystemExit("в colors.xml нет ic_launcher_background")
    path.write_text(new, encoding="utf-8")


def write_brand(master: Image.Image) -> tuple[int, int, int]:
    BRAND.mkdir(parents=True, exist_ok=True)
    _save_png(master, MASTER)
    _save_png(_resized(master, 32), BRAND / "icon-32.png")
    _save_png(_resized(master, 128), BRAND / "icon-128.png")
    _save_png(_resized(master, 192), BRAND / "icon-192.png")
    save_ico(master, BRAND / "AmneziaMonitor.ico", ICO_SIZES)
    save_ico(master, BRAND / "favicon.ico", (16, 32, 48))
    save_icns(master, BRAND / "AmneziaMonitor.icns")
    return field_color(master)


def main() -> None:
    p = argparse.ArgumentParser(description="Сгенерировать значки Amnezia Monitor")
    p.add_argument("--source", type=Path, help="утверждённый мастер (jpg/png); пересобирает icon-1024.png")
    args = p.parse_args()
    if args.source:
        master = build_master(args.source)
    elif MASTER.is_file():
        master = Image.open(MASTER).convert("RGBA")
    else:
        raise SystemExit(f"нет мастера {MASTER}; укажите --source")
    if master.size != (1024, 1024):
        master = punch_rounded_corners(master.resize((1024, 1024), Image.Resampling.LANCZOS))
    color = write_brand(master)
    write_android(master)
    write_macos_iconset(master)
    write_launcher_color(color)
    print(f"background #{color[0]:02X}{color[1]:02X}{color[2]:02X}")
    print(f"master {MASTER}")


if __name__ == "__main__":
    main()
