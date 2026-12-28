"""Render macOS TrueType fonts into 1-bit BDF fonts for the e-ink display.

Usage: python make_fonts.py <out_dir>
Needs Pillow and fontTools.
"""

import os
import sys

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

SUP = "/System/Library/Fonts/Supplemental"

ASCII = [chr(c) for c in range(32, 127)]
EXTRA = list("°…·–—‘’“”→")
# Latin-1 letters + Latin Extended-A, so file names with accents/Polish letters render
LATIN = [chr(c) for c in range(0xC0, 0x180)]

# name, ttf path, pixel size, character set
FONTS = [
    ("small", f"{SUP}/Verdana.ttf", 11, ASCII + EXTRA + LATIN),
    ("bold", f"{SUP}/Verdana Bold.ttf", 12, ASCII + EXTRA + LATIN),
    ("big", f"{SUP}/DIN Condensed Bold.ttf", 52, ASCII + EXTRA),
]


def make_bdf(name, path, size, chars):
    cmap = TTFont(path).getBestCmap()
    chars = [c for c in dict.fromkeys(chars) if ord(c) in cmap]
    font = ImageFont.truetype(path, size)
    ascent, descent = font.getmetrics()

    glyphs = []
    for ch in chars:
        advance = round(font.getlength(ch))
        x0, y0, x1, y1 = font.getbbox(ch, anchor="ls")
        # hinting can push pixels outside getbbox, so draw with a margin and crop to ink
        pad = size // 2
        x0, y0 = x0 - pad, y0 - pad
        w, h = x1 - x0 + pad, y1 - y0 + pad
        img = Image.new("1", (w, h), 0)
        draw = ImageDraw.Draw(img)
        draw.fontmode = "1"
        draw.text((-x0, -y0), ch, font=font, fill=1, anchor="ls")
        ink = img.getbbox()
        if ink:  # trim to the pixels that actually got drawn
            img = img.crop(ink)
            x0, y0 = x0 + ink[0], y0 + ink[1]
            w, h = img.size
        else:
            w = h = 1
            x0, y0 = 0, 0
        rows = []
        for y in range(h):
            bits = "".join("1" if img.getpixel((x, y)) else "0" for x in range(w))
            bits = bits.ljust((w + 7) // 8 * 8, "0")
            rows.append("%0*X" % (len(bits) // 4, int(bits, 2)))
        # BDF y offset is the bottom of the box relative to the baseline, up positive
        glyphs.append((ch, advance, w, h, x0, -(y0 + h), rows))

    bw = max(g[2] + max(g[4], 0) for g in glyphs)
    lines = [
        "STARTFONT 2.1",
        f"FONT {name}",
        f"SIZE {size} 72 72",
        f"FONTBOUNDINGBOX {bw} {ascent + descent} 0 {-descent}",
        "STARTPROPERTIES 2",
        f"FONT_ASCENT {ascent}",
        f"FONT_DESCENT {descent}",
        "ENDPROPERTIES",
        f"CHARS {len(glyphs)}",
    ]
    for ch, adv, w, h, xo, yo, rows in glyphs:
        lines += [
            f"STARTCHAR U+{ord(ch):04X}",
            f"ENCODING {ord(ch)}",
            f"SWIDTH {round(adv * 1000 / size)} 0",
            f"DWIDTH {adv} 0",
            f"BBX {w} {h} {xo} {yo}",
            "BITMAP",
            *rows,
            "ENDCHAR",
        ]
    lines.append("ENDFONT")
    return "\n".join(lines) + "\n", len(glyphs)


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    for name, path, size, chars in FONTS:
        data, n = make_bdf(name, path, size, chars)
        with open(os.path.join(out, f"{name}.bdf"), "w") as f:
            f.write(data)
        print(f"{name}.bdf: {n} glyphs, {len(data) // 1024} KB")


if __name__ == "__main__":
    main()
