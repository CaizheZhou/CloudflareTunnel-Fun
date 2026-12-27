"""从 assets/cftunfun.svg 生成多尺寸 PNG 与 Windows ICO。"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QRectF
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PIL import Image

ROOT = Path(__file__).resolve().parent
SIZES = [16, 24, 32, 48, 64, 128, 256, 512]


def render(size: int, renderer: QSvgRenderer) -> Image.Image:
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(QColor(0, 0, 0, 0))
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, size, size))
    painter.end()
    ptr = image.constBits()
    data = bytes(ptr)
    if len(data) != image.sizeInBytes():
        data = data[: image.sizeInBytes()]
    return Image.frombytes("RGBA", (size, size), data, "raw", "BGRA")


def main() -> None:
    app = QGuiApplication(sys.argv)
    renderer = QSvgRenderer(str(ROOT / "cftunfun.svg"))
    if not renderer.isValid():
        raise RuntimeError("SVG 图标解析失败")
    images = {size: render(size, renderer) for size in SIZES}
    for size, img in images.items():
        img.save(ROOT / f"cftunfun_{size}.png")
    images[256].save(ROOT / "cftunfun.ico", format="ICO", sizes=[(s, s) for s in SIZES])
    print("generated icons:", ", ".join(f"{s}px" for s in SIZES), "+ cftunfun.ico")


if __name__ == "__main__":
    main()
