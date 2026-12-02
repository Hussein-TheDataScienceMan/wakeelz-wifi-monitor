"""App icon: a backlit nameplate (the dashboard's signature) carrying the Wi-Fi mark, on a graphite tile.
Drawn at 1024 px and downsampled so every size stays crisp.  Run:  python -m wifimon.icon"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

GRAPHITE = (24, 27, 30, 255)
LIGHT = (255, 212, 122, 255)
INK = (46, 34, 7, 255)
LED = (57, 197, 122, 255)
GREY = (139, 148, 156, 255)
RED = (255, 106, 77, 255)


def draw(size: int = 256, state: str = "ok") -> Image.Image:
    S = 1024
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((32, 32, S - 32, S - 32), radius=210, fill=GRAPHITE)
    plate = LIGHT if state != "paused" else GREY
    # the backlit nameplate
    d.rounded_rectangle((150, 250, S - 150, S - 250), radius=90, fill=plate)
    # Wi-Fi mark engraved in the plate
    cx, cy = S // 2, 690
    for r, w in ((330, 58), (225, 58), (120, 58)):
        d.arc((cx - r, cy - r, cx + r, cy + r), 222, 318, fill=INK, width=w)
    d.ellipse((cx - 40, cy - 40, cx + 40, cy + 40), fill=INK)
    # status LED on the plate's corner
    led = {"ok": LED, "paused": GRAPHITE, "bad": RED}[state]
    d.ellipse((S - 268, 300, S - 196, 372), fill=led)
    return img.resize((size, size), Image.LANCZOS)


def write(web_dir: Path):
    big = draw(256)
    big.save(web_dir / "icon.png")
    big.save(web_dir / "icon.ico", sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)])


if __name__ == "__main__":
    write(Path(__file__).resolve().parent.parent / "web")
    print("icons written")
