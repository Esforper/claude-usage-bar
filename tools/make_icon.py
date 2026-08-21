"""Generates app.ico from the same glyph the tray icon uses, so the exe, the
Alt-Tab entry and the tray all look like one application.

Run: python tools/make_icon.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtGui import QIcon, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from claude_usage_bar.core.models import ConnectionState, LimitWindow, UsageSnapshot  # noqa: E402
from claude_usage_bar.ui.bars import render_tray_icon  # noqa: E402
from claude_usage_bar.ui.theme import palette  # noqa: E402

SIZES = [16, 24, 32, 48, 64, 128, 256]
OUT = Path(__file__).resolve().parents[1] / "assets" / "app.ico"


def main() -> int:
    app = QApplication([])  # noqa: F841 - QPixmap needs a QGuiApplication alive

    # A representative reading rather than an empty one: the icon should show
    # the shape people actually see, not two empty tracks.
    snapshot = UsageSnapshot(
        five_hour=LimitWindow("five_hour", "5 saatlik oturum", 62.0),
        seven_day=LimitWindow("seven_day", "Weekly limit", 40.0),
        state=ConnectionState.OK,
    )

    OUT.parent.mkdir(parents=True, exist_ok=True)
    icon = QIcon()
    images: list[QImage] = []
    for size in SIZES:
        pixmap = render_tray_icon(snapshot, palette("semantic"), size)
        icon.addPixmap(pixmap)
        images.append(pixmap.toImage())

    largest = images[-1]
    if not largest.save(str(OUT), "ICO"):
        print("could not write the ICO - the Qt ico plugin looks to be missing")
        png = OUT.with_suffix(".png")
        largest.save(str(png), "PNG")
        print(f"PNG olarak kaydedildi: {png}")
        return 1

    print(f"wrote: {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
