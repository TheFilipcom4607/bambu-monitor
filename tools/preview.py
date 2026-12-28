"""Render the monitor's screens to a PNG on a computer, through the same
screen.py and BDF fonts the device uses. Text placement mimics
adafruit_display_text, so expect a pixel or so of difference on the panel.

Usage: python preview.py <out.png>
"""

import os
import sys

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import screen  # noqa: E402

W, H = screen.W, screen.H


def load_bdf(path):
    glyphs, cur = {}, None
    with open(path) as f:
        for line in f:
            parts = line.split()
            if not parts:
                continue
            key = parts[0]
            if key == "ENCODING":
                cur = {"code": int(parts[1]), "rows": []}
            elif key == "DWIDTH":
                cur["adv"] = int(parts[1])
            elif key == "BBX":
                cur["w"], cur["h"], cur["xo"], cur["yo"] = map(int, parts[1:5])
            elif key == "BITMAP":
                cur["bitmap"] = True
            elif key == "ENDCHAR":
                glyphs[chr(cur["code"])] = cur
                cur = None
            elif cur and cur.get("bitmap"):
                cur["rows"].append(int(key, 16))
    asc = max(glyphs[c]["h"] + glyphs[c]["yo"] for c in "Mj'")
    desc = max(-glyphs[c]["yo"] for c in "Mj'")
    return {"g": glyphs, "asc": asc, "desc": desc}


class Canvas:
    def __init__(self, img):
        self.img = img

    def fill(self, x, y, w, h, v):
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
        if x1 > x0 and y1 > y0:
            self.img.paste(0 if v else 1, (x0, y0, x1, y1))

    def px(self, x, y, v):
        if 0 <= x < W and 0 <= y < H:
            self.img.putpixel((x, y), 0 if v else 1)


class Text:
    def __init__(self, img, fonts):
        self.img, self.fonts = img, fonts

    def width(self, font, s):
        g = self.fonts[font]["g"]
        return sum(g[ch]["adv"] for ch in s if ch in g)

    def text(self, font, s, x, y, ax, white, scale=1):
        f = self.fonts[font]
        x = round(x - ax * self.width(font, s) * scale)
        base = y + f["asc"] * scale
        color = 1 if white else 0
        for ch in s:
            g = f["g"].get(ch)
            if not g:
                continue
            stride = (g["w"] + 7) // 8 * 8
            for j, row in enumerate(g["rows"]):
                for i in range(g["w"]):
                    if row >> (stride - 1 - i) & 1:
                        px, py = x + g["xo"] * scale + i * scale, base - (g["yo"] + g["h"]) * scale + j * scale
                        for dy in range(scale):
                            for dx in range(scale):
                                if 0 <= px + dx < W and 0 <= py + dy < H:
                                    self.img.putpixel((px + dx, py + dy), color)
            x += g["adv"] * scale


def view(**kw):
    v = {
        "header": "", "corner": "X2D · 14:32", "title": "", "big": "", "info": [],
        "progress": None, "nozzle": "", "bed": "", "filament": "", "scene": "idle", "phase": 0, "ams": (1, 2, 1, 0),
    }
    v.update(kw)
    return v


def idle(card, **kw):
    return view(mode="idle", card=card, **kw)


SPOOLS = (("White", "PLA Basic", 82, 0, False), ("Blue", "PLA Matte", 35, 12, True),
          ("Black", "PETG HF", None, 16, False), None)

SCREENS = [
    view(header="PRINTING", title="3DBenchy_PLA_0.2mm", big="47%",
         info=["1h 46m left", "Done 16:18", "Layer 141/300"], progress=0.47,
         nozzle="220°", bed="60°", filament="PLA Basic", scene="printing", phase=141, speed=2),
    view(header="PREPARING", corner="X2D · 14:02", title="Uchwyt na słuchawki v3 – final final",
         big="0%", info=["Heating bed", "3h 05m left", "Done Sat 01:07"], progress=0.0,
         nozzle="140°", bed="48/60°", filament="PETG HF", scene="prepare", tool=1, speed=1),
    view(header="PAUSED", title="Cable clips x12", big="82%",
         info=["Changing filament", "21m left", "Layer 98/120"], progress=0.82,
         nozzle="220°", bed="60°", filament="PLA Matte", scene="paused", phase=98, speed=3),
    view(header="FINISHED", corner="X2D · 16:20", title="3DBenchy_PLA_0.2mm", big="Done",
         info=["at 16:18", "300 layers"], progress=1.0,
         nozzle="31°", bed="29°", filament="PLA Basic", scene="done"),
    view(header="FAILED", corner="X2D · 15:10", title="Big vase spiral", big="63%",
         info=["Error 0300-400C", "Layer 210/333"], progress=0.63,
         nozzle="220°", bed="60°", filament="PLA Silk", scene="failed"),
    idle("clock", big="14:32", info=["Sun", "01.12"], phase=32),
    idle("clock", big="21:07", info=["Sun", "01.12"], phase=7, moon=0.38, night=True),
    idle("ams", header="FILAMENT", spools=SPOOLS),
    idle("ams", header="FILAMENT", corner="X2D · 21:08", spools=SPOOLS, night=True),
    idle("humidity", header="HUMIDITY", corner="AMS 24° · 14:32", big="18%", title="Dry as a desert", mood="dry"),
    idle("humidity", header="HUMIDITY", corner="AMS 24° · 14:32", big="42%", title="Getting damp in there", mood="damp"),
    idle("humidity", header="HUMIDITY", corner="AMS 24° · 14:32", big="63%", title="Dry your filament!", mood="wet"),
    idle("temps", header="TEMPERATURE", title="Chilling", mood="cold", nozzle="24°", bed="23°", targets=("", "")),
    idle("temps", header="TEMPERATURE", title="Warming up", mood="hot", nozzle="180°", bed="48°",
         targets=("230°", "70°")),
    idle("temps", header="TEMPERATURE", title="Cooling down", mood="cooling", nozzle="121°", bed="52°",
         targets=("", "")),
    idle("last", header="LAST PRINT", title="3DBenchy_PLA_0.2mm", big="Done",
         info=["300 layers", "Finished 16:18"], filament="Blue PLA Basic", scene="done"),
    idle("last", header="LAST PRINT", title="Big vase spiral", big="Failed",
         info=["333 layers", "Error 0300-400C"], filament="Red PLA Silk", scene="failed"),
    idle("network", header="NETWORK", title="Fritz!Box 7490", bars=3,
         info=["192.168.1.23", "Good", "192.168.1.50"]),
    idle("benchy", phase=0, info=["Ready when you are"]),
    idle("benchy", phase=1, info=["Vase mode"]),
    idle("benchy", phase=2, info=["Bed adhesion failed"]),
    idle("benchy", phase=2, info=["Bed adhesion failed"], night=True),
    view(header="OFFLINE", corner="X2D · 09:41", title="Offline",
         info=["Can't reach printer", "192.168.1.50", "Connection refused"], scene="offline",
         ams=(1, 1, 1, 1)),
]

def render(fonts, v):
    img = Image.new("1", (W, H), 1)
    screen.paint(Canvas(img), Text(img, fonts), v)
    return img


def main():
    fonts = {n: load_bdf(os.path.join(ROOT, "fonts", f"{n}.bdf")) for n in ("small", "bold", "big")}
    scale, gap, cols = 3, 12, 2
    rows = (len(SCREENS) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * (W * scale + gap) + gap, rows * (H * scale + gap) + gap), (90, 90, 90))
    for i, v in enumerate(SCREENS):
        img = render(fonts, v).convert("RGB").resize((W * scale, H * scale), Image.NEAREST)
        sheet.paste(img, (gap + (i % cols) * (W * scale + gap), gap + (i // cols) * (H * scale + gap)))
    sheet.save(sys.argv[1])


if __name__ == "__main__":
    main()
