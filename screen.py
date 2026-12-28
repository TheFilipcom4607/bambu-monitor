# Screen drawing, shared by code.py (on the XIAO) and tools/preview.py (on a computer).
#
# All drawing goes through two small adapters so the same code runs in both places:
#   c.fill(x, y, w, h, v)   filled rectangle, v = 1 black / 0 white, clipped to the screen
#   c.px(x, y, v)           one pixel, clipped
#   t.width(font, s)        text width in pixels; font is "small", "bold" or "big"
#   t.text(font, s, x, y, ax, white)   text whose top is at y; ax 0 = left edge at x, 1 = right edge
#
# A view is a dict built by code.py:
#   header, corner, title, big, info (up to 3 lines), progress (0..1 or None),
#   nozzle, bed, filament (short strings, "" to hide), scene, phase,
#   ams (4 AMS slots: 0 empty, 1 loaded, 2 feeding), tool (nozzle in use: 0 right, 1 left),
#   speed (1 silent .. 4 ludicrous, None to hide),
#   page (which part of too-long text to show; paint() returns whether any was split),
#   mode "idle" (with card) marks the idle screens code.py cycles while nothing
#   is printing. Each card is its own picture and may use:
#     night (white on black), moon (phase 0..1, 0.5 full),
#     spools (per slot: None or (colour, type, % left or None, shade 0..16, loaded)),
#     mood (temps: "cold", "hot", "cooling"; humidity: "dry", "damp", "wet"),
#     targets (nozzle, bed), bars (Wi-Fi, 0..4)

from math import cos, sin

W, H = 250, 122
COL = 82  # left edge of the text column
BAR_Y, BAR_H = 83, 7
ICON_Y = 103

# Side view of a 3DBenchy, bow to the right. "#" black, "." white, " " untouched.
BENCHY = (
    "              #####                ",
    "              #####                ",
    "               ###                 ",
    "               ###                 ",
    "             ##############        ",
    "             ##############        ",
    "             ##############        ",
    "              ###########          ",
    "              ###########          ",
    "              ####...####          ",
    "              ###.....###          ",
    "              ###.....###          ",
    "              ###.....###        ##",
    "              ###.....###      ####",
    "              ###.....###    ######",
    "              ###.....###  ###..###",
    "              ###.....#######..####",
    "        #########.....#############",
    "   ##   #########.....############ ",
    "   ##   #########....############# ",
    "################################## ",
    "#################################  ",
    " ################################  ",
    "  ##############################   ",
    "   ############################    ",
)
BENCHY_W, BENCHY_H = len(BENCHY[0]), len(BENCHY)


# ---------------------------------------------------------------- primitives


def line(c, x0, y0, x1, y1, v=1):
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx + dy
    while True:
        c.px(x0, y0, v)
        if x0 == x1 and y0 == y1:
            return
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy


def disc(c, cx, cy, r, v=1):
    for dy in range(-r, r + 1):
        dx = int(((r + 0.5) ** 2 - dy * dy) ** 0.5)
        c.fill(cx - dx, cy + dy, 2 * dx + 1, 1, v)


def sprite(c, rows, x, y, first_row=0, scale=1):
    for j in range(first_row, len(rows)):
        for i, ch in enumerate(rows[j]):
            if ch == " ":
                continue
            v = 1 if ch == "#" else 0
            if scale == 1:
                c.px(x + i, y + j, v)
            else:
                c.fill(x + i * scale, y + j * scale, scale, scale, v)


def fit(t, font, s, max_w):
    if t.width(font, s) <= max_w:
        return s
    while s and t.width(font, s + "…") > max_w:
        s = s[:-1]
    return s.rstrip() + "…"


def page(t, font, s, max_w, n):
    """Text too wide for max_w is split at words into parts shown in turn
    ("White PLA…", "…Basic"); returns part n and whether s was split."""
    if t.width(font, s) <= max_w:
        return s, False
    parts, cur = [], ""
    for w in s.split(" "):
        nxt = cur + " " + w if cur else ("…" if parts else "") + w
        if cur and t.width(font, nxt + "…") > max_w:
            parts.append(cur + "…")
            cur = "…" + w
        else:
            cur = nxt
    parts.append(cur)
    return fit(t, font, parts[n % len(parts)], max_w), len(parts) > 1


def wrap(t, font, lines, max_w, rows):
    """Word-wraps lines that are too wide onto rows nobody else needs; what
    still doesn't fit is left for page() to split."""
    out = []
    for i, s in enumerate(lines):
        spare = rows - len(out) - (len(lines) - i)  # rows this line may take beyond its own
        words = s.split(" ")
        cur = words[0]
        for w in words[1:]:
            if spare and t.width(font, cur + " " + w) > max_w:
                out.append(cur)
                cur, spare = w, spare - 1
            else:
                cur += " " + w
        out.append(cur)
    return out


# ---------------------------------------------------------------- the printer


def sparkle(c, x, y, r):
    c.fill(x - r, y, 2 * r + 1, 1, 1)
    c.fill(x, y - r, 1, 2 * r + 1, 1)


def letter_z(c, x, y, s):
    line(c, x, y, x + s, y)
    line(c, x + s, y, x, y + s)
    line(c, x, y + s, x + s, y + s)


def heat(c, x, y0, y1):
    for y in range(y0, y1):
        c.px(x + (1 if (y // 2) % 2 else 0), y, 1)


def spaghetti(c, x0, y0, x1, y1):
    seed = 7
    px, py = (x0 + x1) // 2, y1
    for _ in range(26):
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        nx = x0 + seed % (x1 - x0)
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        ny = y0 + seed % (y1 - y0)
        line(c, px, py, nx, ny)
        px, py = nx, ny


def rounded(c, x, y, w, h, r, v=1):
    """Rectangle with rounded top corners."""
    for j in range(h):
        inset = 0
        if j < r:
            inset = r - int((r * r - (r - j - 0.5) ** 2) ** 0.5 + 0.5)
        c.fill(x + inset, y + j, w - 2 * inset, 1, v)


def spool(c, x, y, w, h, slot):
    if slot == 0:  # empty bay: dotted outline
        for xx in range(x + 2, x + w - 2, 2):
            c.px(xx, y, 1)
        for yy in range(y + 2, y + h, 2):
            c.px(x, yy, 1)
            c.px(x + w - 1, yy, 1)
        return
    rounded(c, x, y, w, h, 3, 1)
    if slot == 1:  # loaded: flanges on the sides, hatched filament in between
        rounded(c, x + 2, y + 2, w - 4, h - 2, 2, 0)
        for yy in range(y + 2, y + h):
            for xx in range(x + 2, x + w - 2):
                if (xx + yy) % 3 == 0:
                    c.px(xx, yy, 1)
    else:  # the spool feeding right now: solid, with a hub highlight
        c.fill(x + w // 2, y + 3, 1, h - 6, 0)


# "X2D" badge on the front, lit pixels as "."
BADGE = (
    ".   . ... .. ",
    " . .    . . .",
    "  .   ... . .",
    " . .  .   . .",
    ".   . ... .. ",
)


def ams(c, x, y, w, slots):
    """AMS 2 Pro seen from the front: clear dome with four spools over the
    dark feeder base, each feeder with its little lit window."""
    rounded(c, x, y, w, 20, 6, 1)
    rounded(c, x + 1, y + 1, w - 2, 19, 5, 0)
    pitch = (w - 6) // 4
    body = y + 20
    c.fill(x, body, w, 10, 1)
    for i in range(4):
        sx = x + 3 + i * pitch + (pitch - 12) // 2
        spool(c, sx, y + 4, 12, 15, slots[i] if i < len(slots) else 1)
        c.fill(sx + 4, body + 2, 4, 5, 0)  # feeder window
        c.fill(sx + 5, body + 4, 2, 3, 1)


def printer(c, x, y, w, h, scene, progress, phase, slots, tool):
    """X2D with an AMS 2 Pro on top: closed body with a glass door, so we look
    through it at the CoreXY gantry. The toolhead stays up at the rail and the
    bed drops as the print grows. Two nozzles; the one in use hangs lower."""
    ams(c, x + 1, y, w - 2, slots)

    top = y + 30  # top band with the touchscreen and badge
    door = top + 12
    base = y + h - 5
    ix0, ix1 = x + 4, x + w - 4  # glass, ix1 exclusive
    iy0, iy1 = door, base
    mid = (ix0 + ix1) // 2

    # lead screws at the back
    for sx in (ix0 + 2, ix1 - 3):
        for yy in range(iy0 + 8, iy1, 2):
            c.px(sx, yy, 1)

    rail = iy0 + 8
    c.fill(ix0, rail, ix1 - ix0, 2, 1)

    bx = mid - BENCHY_W // 2
    tip = iy0 + 21  # lower nozzle tip row
    shown = round(BENCHY_H * min(max(progress, 0), 1))
    parked = ix0 + 9
    head_x = parked

    if scene == "printing" or scene == "paused":
        head_x = bx + 6 + (phase * 7) % (BENCHY_W - 12)
        bed = tip + 1 + shown
    elif scene == "prepare":
        head_x = mid
        bed = tip + 13
        for hx in (mid - 14, mid - 4, mid + 6, mid + 16):
            heat(c, hx, tip + 3, bed - 2)
    elif scene == "done":
        bed = tip + 3 + BENCHY_H
        shown = BENCHY_H
    elif scene == "failed":
        bed = tip + 1 + max(shown, 12)
        shown = min(shown, 5)
        head_x = ix1 - 10
    else:  # idle, offline
        bed = iy1 - 6
        shown = 0

    # print on the bed
    if shown:
        sprite(c, BENCHY, bx, bed - BENCHY_H, BENCHY_H - shown)
    if scene == "failed":
        spaghetti(c, bx + 2, max(bed - 24, tip + 3), bx + BENCHY_W - 2, bed - shown - 1)
    # bed plate with a textured PEI sheet
    c.fill(ix0 + 1, bed, ix1 - ix0 - 2, 4, 1)
    for xx in range(ix0 + 3, ix1 - 3, 3):
        c.px(xx, bed + 1, 0)

    # toolhead on the rail: tall box with the label window up top, the round
    # fan, a separate lower section and the camera on its right side
    hy = iy0 + 3
    c.fill(head_x - 5, hy, 11, 15, 1)
    c.fill(head_x - 3, hy + 1, 7, 1, 0)  # label window
    if scene == "paused":
        c.fill(head_x - 3, hy + 4, 2, 6, 0)
        c.fill(head_x + 2, hy + 4, 2, 6, 0)
    else:
        disc(c, head_x, hy + 7, 4, 0)
        disc(c, head_x, hy + 7, 3, 1)
        disc(c, head_x, hy + 7, 1, 0)
    c.fill(head_x - 3, hy + 12, 7, 1, 0)  # seam above the lower section
    c.fill(head_x + 6, hy + 8, 3, 4, 1)  # toolhead camera
    # nozzles: id 0 is the right one; the idle one is lifted
    for nid, nx in ((0, head_x + 3), (1, head_x - 3)):
        drop = 3 if nid == tool else 1
        c.fill(nx - 1, hy + 15, 3, drop - 1, 1)
        c.px(nx, hy + 14 + drop, 1)

    # body: top band with the touchscreen and badge, walls around the door, plinth
    c.fill(x, top, w, door - top, 1)
    c.fill(x, door, 4, base - door, 1)
    c.fill(x + w - 4, door, 4, base - door, 1)
    c.fill(x, base, w, h - (base - y), 1)
    c.fill(x + w - 3, (door + base) // 2 - 4, 2, 8, 0)  # door handle
    sprite(c, BADGE, x + w - 17, top + 4)
    sx, sy = x + 4, top - 5  # touchscreen, sitting proud of the AMS base
    c.fill(sx - 1, sy - 1, 24, 15, 1)
    c.fill(sx, sy, 22, 13, 0)
    c.fill(sx + 1, sy + 1, 2, 11, 1)  # side bar
    for k in range(4):
        c.fill(sx + 5, sy + 2 + 3 * k, 7, 1, 1)
    c.fill(sx + 14, sy + 2, 7, 9, 1)  # model preview
    c.fill(sx + 15, sy + 8, 5, 1, 0)

    if scene == "done":
        btop = bed - BENCHY_H
        sparkle(c, bx + BENCHY_W + 1, btop + 1, 3)
        sparkle(c, bx + BENCHY_W - 7, btop - 5, 2)
        sparkle(c, bx + 3, btop + 7, 2)
    elif scene == "idle":
        letter_z(c, head_x + 10, iy0 + 26, 3)
        letter_z(c, head_x + 16, iy0 + 20, 4)
        letter_z(c, head_x + 23, iy0 + 13, 5)
    elif scene == "offline":
        for d in range(-1, 2):
            line(c, mid - 12 + d, iy0 + 14, mid + 12 + d, iy0 + 36)
            line(c, mid + 12 + d, iy0 + 14, mid - 12 + d, iy0 + 36)


# ---------------------------------------------------------------- icons (12 x 12)


def icon_nozzle(c, x, y):
    c.fill(x + 1, y, 10, 2, 1)  # heatsink fins
    c.fill(x + 1, y + 3, 10, 1, 1)
    c.fill(x + 2, y + 5, 8, 3, 1)  # heater block
    c.fill(x + 4, y + 8, 4, 2, 1)
    c.fill(x + 5, y + 10, 2, 2, 1)


def icon_bed(c, x, y):
    for hx in (x + 1, x + 5, x + 9):
        heat(c, hx, y, y + 8)
    c.fill(x, y + 9, 12, 3, 1)


def icon_spool(c, x, y):
    disc(c, x + 6, y + 6, 6, 1)
    disc(c, x + 6, y + 6, 3, 0)
    disc(c, x + 6, y + 6, 1, 1)


ICONS = {"nozzle": icon_nozzle, "bed": icon_bed, "filament": icon_spool}

# needle tip per speed level (1 silent 50%, 2 standard 100%, 3 sport 150%, 4 ludicrous 166%)
NEEDLE = {1: (-5, -3), 2: (0, -6), 3: (5, -3), 4: (6, 0)}


def speedo(c, cx, cy, level):
    """Little white speedometer on the black header; ludicrous pegs the needle."""
    disc(c, cx, cy, 9, 0)
    disc(c, cx, cy, 7, 1)
    c.fill(cx - 9, cy + 1, 19, 17 - cy, 1)  # keep the top half only
    c.fill(cx - 9, 18, 19, cy + 9 - 17, 0)  # and nothing below the header
    dx, dy = NEEDLE[level]
    line(c, cx, cy, cx + dx, cy + dy, 0)
    disc(c, cx, cy, 1, 0)


# ---------------------------------------------------------------- whole screen


def header_bar(c, t, v):
    c.fill(0, 0, W, 18, 1)
    t.text("bold", v["header"], 5, 4, 0, True)
    room = W - 20 - t.width("bold", v["header"])
    if v.get("speed") in NEEDLE:
        speedo(c, 5 + t.width("bold", v["header"]) + 16, 14, v["speed"])
        room -= 25
    t.text("small", fit(t, "small", v["corner"], room), W - 5, 5, 1, True)


class Night:
    """Canvas and text adapter that swaps black and white: the idle screens after dark."""

    def __init__(self, c, t):
        self.c, self.t, self.width = c, t, t.width

    def fill(self, x, y, w, h, v):
        self.c.fill(x, y, w, h, 1 - v)

    def px(self, x, y, v):
        self.c.px(x, y, 1 - v)

    def text(self, font, s, x, y, ax, white, scale=1):
        self.t.text(font, s, x, y, ax, not white, scale)


def center(t, font, s, x, y, white=False, scale=1):
    t.text(font, s, x - t.width(font, s) * scale // 2, y, 0, white, scale)


def ring(c, cx, cy, r, v=1):
    disc(c, cx, cy, r, v)
    disc(c, cx, cy, r - 1, 1 - v)


# 4 x 4 ordered dither: a pixel is black when its threshold is below the shade (0..16)
BAYER = ((0, 8, 2, 10), (12, 4, 14, 6), (3, 11, 1, 9), (15, 7, 13, 5))
SWELL = (0, 0, 1, 2, 3, 3, 3, 2, 1, 0, 0, 0)  # one wave, as depth below the crest
CLOUD = (
    "        #####          ",
    "      ##.....###       ",
    "  #####........#####   ",
    " #..................## ",
    "#.....................#",
    " ##################### ",
)
GULL = ("##   ##", "  # #  ", "   #   ")
MINI = (  # Benchy again, half the size
    "       ###        ",
    "       ###        ",
    "        ##        ",
    "      ########    ",
    "      ########    ",
    "       ##..##     ",
    "       #...##    #",
    "       #...##  ###",
    "    ####...####.##",
    " #  ####...###### ",
    "################# ",
    " ###############  ",
    "  #############   ",
)
PENGUIN = (
    "     ####     ",
    "    ######    ",
    "   ########   ",
    "   #..##..#   ",
    "   #.#..#.#   ",
    "   ##....##   ",
    "   #..##..#   ",
    "  ##......##  ",
    " ###......### ",
    " ##........## ",
    "###........###",
    "# #........# #",
    "# #........# #",
    "  #........#  ",
    "  ##......##  ",
    "   ########   ",
    "  ###    ###  ",
)
FISH = (
    "#    ####  ",
    "##  #....# ",
    "###.....#.#",
    "##  #....# ",
    "#    ####  ",
)


def tone(c, x, y, w, shade):
    """A row of w pixels in a dithered grey, 0 (white) to 16 (black)."""
    c.fill(x, y, w, 1, 1 if shade > 15 else 0)
    if 0 < shade < 16:
        row = BAYER[y % 4]
        for xx in range(x, x + w):
            if row[xx % 4] < shade:
                c.px(xx, y, 1)


def poly(c, pts, shade, outline=True):
    """Filled polygon in a dithered grey."""
    edges = list(zip(pts, pts[1:] + pts[:1]))
    for y in range(min(p[1] for p in pts), max(p[1] for p in pts) + 1):
        xs = sorted(
            round(x0 + (y - y0) * (x1 - x0) / (y1 - y0))
            for (x0, y0), (x1, y1) in edges
            if y0 != y1 and min(y0, y1) <= y < max(y0, y1)
        )
        for a, b in zip(xs[::2], xs[1::2]):
            tone(c, a, y, b - a + 1, shade)
    if outline:
        for (x0, y0), (x1, y1) in edges:
            line(c, x0, y0, x1, y1)


def curve(c, p0, p1, p2, r0, r1, v=1):
    """A bend from p0 to p2, pulled towards p1, tapering from radius r0 to r1."""
    n = abs(p1[0] - p0[0]) + abs(p1[1] - p0[1]) + abs(p2[0] - p1[0]) + abs(p2[1] - p1[1])
    if r1:  # wide enough to skip every other step
        n //= 2
    for i in range(n + 1):
        a, b = (n - i) / n, i / n
        x, y = (round(a * a * p0[k] + 2 * a * b * p1[k] + b * b * p2[k]) for k in (0, 1))
        disc(c, x, y, round(r0 * a + r1 * b), v)


def caption(c, t, s):
    c.fill(0, 104, W, H - 104, 1)
    center(t, "bold", s, W // 2, 107, True)


def water(c, y, x0=0, x1=W, shift=0, depth=7):
    """A line of waves; everything just below the crest is washed over."""
    for x in range(x0, x1):
        d = SWELL[(x + shift) % 12]
        c.fill(x, y + d, 1, depth, 0)
        c.px(x, y + d, 1)


def stars(c, x0, y0, x1, y1, n, seed=5):
    for i in range(n):
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        x = x0 + (seed >> 8) % (x1 - x0)
        seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
        y = y0 + (seed >> 8) % (y1 - y0)
        if i % 4:
            c.px(x, y, 1)
        else:
            sparkle(c, x, y, 1)


def sun(c, cx, cy):
    ring(c, cx, cy, 9)
    for dx, dy in ((0, -1), (1, 0), (0, 1), (-1, 0)):
        line(c, cx + dx * 12, cy + dy * 12, cx + dx * 16, cy + dy * 16)
    for dx, dy in ((1, -1), (1, 1), (-1, 1), (-1, -1)):
        line(c, cx + dx * 9, cy + dy * 9, cx + dx * 11, cy + dy * 11)


def moon(c, cx, cy, r, phase):
    """phase 0..1: 0 new, 0.5 full; lit side as seen from the northern hemisphere."""
    ring(c, cx, cy, r)
    k = 1 - 4 * phase if phase < 0.5 else 4 * phase - 3  # terminator: 1 new, -1 full
    for dy in range(-r, r + 1):
        half = int(((r + 0.5) ** 2 - dy * dy) ** 0.5)
        edge = int(half * k)
        if phase < 0.5:  # waxing: lit on the right
            c.fill(cx + edge, cy + dy, half - edge + 1, 1, 1)
        else:
            c.fill(cx - half, cy + dy, half - edge + 1, 1, 1)


def lighthouse(c, x, y, lit):
    """Stands on its rock with the base at row y, 13 wide."""
    c.fill(x + 4, y - 32, 5, 2, 1)
    c.fill(x + 3, y - 30, 7, 6, 1)
    c.fill(x + 5, y - 29, 3, 4, 0)
    c.fill(x + 1, y - 24, 11, 2, 1)
    for j in range(22):
        w = 7 + j // 8 * 2
        left = x + 6 - w // 2
        c.fill(left, y - 22 + j, w, 1, 1)
        if j // 5 % 2:
            c.fill(left + 1, y - 22 + j, w - 2, 1, 0)
    c.fill(x - 3, y, 19, 3, 1)
    if lit:
        for d in range(6, 34, 2):
            for e in range(-(d // 6), d // 6 + 1, 2):
                c.px(x + 2 - d, y - 27 + e, 1)


def clock_card(c, t, v):
    """The time over the sea. Benchy crosses once an hour and reaches the
    lighthouse on the hour; the sky has the sun, or tonight's moon."""
    night = v.get("night")
    if night:
        stars(c, 186, 2, 248, 46, 12)
        stars(c, 2, 82, 215, 98, 10, 11)
        moon(c, 212, 22, 14, v.get("moon", 0.5))
    else:
        sun(c, 220, 20)
        sprite(c, CLOUD, 185, 27)
    center(t, "big", v["big"], 91, 5, False, 2)
    for font, s, y in zip(("bold", "small"), v["info"], (48, 63)):
        center(t, font, s, 212, y)
    lighthouse(c, 233, 106, night)
    x = 3 + v["phase"] * 188 // 59
    sprite(c, BENCHY, x, 83)
    if not night:
        gx = x + 60 if x < 95 else x - 45
        sprite(c, GULL, gx, 86)
        sprite(c, GULL, gx + 12, 91)
    for i in range(3):
        water(c, 104 + 7 * i, shift=5 * i + v["phase"] * 3)


def balloon(c, t, cx, y, shade, left, benchy):
    """Hot air balloon with its top at y, in the filament's shade, 60 tall."""
    r, contrast = 18, 1 if shade < 8 else 0
    for j in range(43):
        d = j - r
        half = int(((r + 0.5) ** 2 - d * d) ** 0.5) if d < 10 else 15 - (d - 10) * 10 // 15
        c.fill(cx - half, y + j, 2 * half + 1, 1, 1)
        if 0 < j < 42:
            tone(c, cx - half + 1, y + j, 2 * half - 1, shade)
            for g in (half * 2 // 5, half * 3 // 4):  # seams
                c.px(cx - g, y + j, contrast)
                c.px(cx + g, y + j, contrast)
    if left is not None:  # ribbon across the middle
        s = f"{left}%"
        w = t.width("small", s) + 7
        x = cx - w // 2
        c.fill(x, y + 12, w, 15, 1)
        c.fill(x + 1, y + 13, w - 2, 13, 0)
        center(t, "small", s, cx, y + 14)
    if benchy:
        for x in (cx - 4, cx + 4):  # ropes to the bow and stern
            line(c, x, y + 43, cx + (x - cx) * 7 // 4, y + 56)
        sprite(c, MINI, cx - 9, y + 47)
    else:
        c.fill(cx - 4, y + 43, 1, 4, 1)
        c.fill(cx + 4, y + 43, 1, 4, 1)
        c.fill(cx - 4, y + 47, 9, 7, 1)
        c.fill(cx - 3, y + 49, 7, 1, 0)
        c.fill(cx - 3, y + 51, 7, 1, 0)


def spools_card(c, t, v):
    """Every spool is a balloon: the more filament left, the higher it flies.
    Benchy rides under the loaded one; an empty slot is a balloon still packed."""
    items = v["spools"]
    pitch = W // len(items)
    if v.get("night"):
        stars(c, 2, 2, 248, 80, 34)
    else:
        sun(c, 228, 20)
        sprite(c, CLOUD, 50, 6)
        sprite(c, CLOUD, 186, 27)
        sprite(c, CLOUD, 108, 66)
        sprite(c, GULL, 118, 12)
        sprite(c, GULL, 130, 17)
    labels = []
    for i, item in enumerate(items):
        cx = pitch * i + pitch // 2
        label = f"{i + 1} " if len(items) > 1 else ""
        if not item:
            # a heap of cloth next to its basket
            heap = [(-26, 96), (-23, 87), (-15, 83), (-8, 85), (0, 81), (8, 84), (13, 88), (15, 96)]
            poly(c, [(cx + x, y) for x, y in heap], 0)
            for x0, y0, x1 in ((-15, 83, -18), (-8, 85, -9), (0, 81, -2), (0, 81, 5)):  # folds
                line(c, cx + x0, y0, cx + x1, 91)
            c.fill(cx + 18, 84, 9, 9, 1)
            c.fill(cx + 19, 86, 7, 1, 0)
            c.fill(cx + 19, 88, 7, 1, 0)
            name, kind = "empty", ""
        else:
            name, kind, left, shade, loaded = item
            if v.get("night"):
                shade = 16 - shade  # stays the filament's real shade once swapped
            y = 1 + 30 * (100 - min(max(100 if left is None else left, 0), 100)) // 100
            balloon(c, t, cx, y, shade, left, loaded)
        name, kind = name or kind, kind if name else ""
        if t.width("small", label + name) <= pitch - 2:  # the slot number, if there's room
            name = label + name
        labels += [(name, cx, 96), (kind, cx, 108)]
    for x in range(W):  # hills
        y = 92 + round(2 * sin(x / 19) + sin(x / 7))
        c.fill(x, y, 1, H - y, 1)
    for s, x, y in labels:
        center(t, "small", fit(t, "small", s, pitch - 2), x, y, True)


def rain(c, y1):
    for j, y in enumerate(range(22, y1, 11)):
        for x in range(140 + j * 7 % 15, W, 15):
            line(c, x, y + x % 4, x - 2, y + x % 4 + 5)


def humidity_card(c, t, v):
    """How damp the AMS is: a desert, an umbrella or a flood."""
    t.text("big", v["big"], 5, 24, 0, False, 2)
    mood = v["mood"]
    if mood == "dry":
        sun(c, 166, 40)
        for x, y, w, h in ((201, 34, 13, 66), (183, 54, 9, 22), (187, 69, 16, 8), (225, 46, 9, 24), (212, 63, 18, 8)):
            rounded(c, x, y, w, h, 4)
        for y in range(40, 98, 6):  # spines
            c.fill(204, y, 1, 3, 0)
            c.fill(210, y + 3, 1, 3, 0)
        for x in range(136, W):  # dunes
            y = 97 - round(3 * sin((x - 136) / 14))
            c.fill(x, y, 1, 104 - y, 0)
            c.px(x, y, 1)
    elif mood == "damp":
        rain(c, 98)
        c.fill(166, 60, 56, 44, 0)  # dry underneath
        disc(c, 194, 62, 31, 1)
        c.fill(160, 63, 70, 32, 0)
        for x in (173, 194, 215):  # scalloped edge
            disc(c, x, 66, 9, 0)
        c.fill(193, 28, 3, 5, 1)
        c.fill(193, 57, 3, 5, 1)
        icon_spool(c, 199, 91)
        c.fill(193, 57, 2, 40, 1)
        c.fill(185, 97, 10, 2, 1)
        c.fill(185, 93, 2, 5, 1)
    else:
        rain(c, 76)
        sprite(c, BENCHY, 160, 35, scale=2)
        for i in range(3):
            water(c, 80 + 7 * i, 136, W, 5 * i, 20)
    caption(c, t, v["title"])


def cool_penguin(c, x, y):
    """Sunglasses, a drink, feet at row y."""
    for rx, ry, v in ((12, 16, 1), (8, 13, 0)):  # body and belly
        for d in range(-ry, ry + 1):
            half = round(rx * (1 - (d / (ry + 0.5)) ** 2) ** 0.5)
            c.fill(x - half, y - 16 + d, 2 * half + 1, 1, v)
    disc(c, x, y - 32, 10)
    for d in (-4, 4):
        disc(c, x + d, y - 30, 5, 0)
        c.fill(x + d * 2 - 4, y - 2, 8, 3, 1)  # feet
    c.fill(x - 10, y - 35, 21, 2, 1)  # sunglasses
    for d in (-8, 2):
        c.fill(x + d, y - 34, 7, 4, 1)
        c.fill(x + d + 1, y - 30, 5, 1, 1)
        c.px(x + d + 2, y - 33, 0)
        c.px(x + d + 1, y - 32, 0)
    c.fill(x - 2, y - 28, 5, 2, 1)  # beak
    c.fill(x - 1, y - 26, 3, 1, 1)
    curve(c, (x + 10, y - 21), (x + 16, y - 16), (x + 15, y - 8), 2, 1)
    curve(c, (x - 10, y - 20), (x - 16, y - 16), (x - 19, y - 22), 2, 1)
    for j in range(6):  # the drink, with a straw
        c.fill(x - 26 + j, y - 34 + j, 13 - 2 * j, 1, 1)
        if 0 < j < 5:
            c.fill(x - 25 + j, y - 34 + j, 11 - 2 * j, 1, 0)
    line(c, x - 20, y - 31, x - 25, y - 40)
    c.fill(x - 20, y - 28, 1, 6, 1)
    c.fill(x - 23, y - 22, 7, 1, 1)


def ice(c, v):
    """Penguins on the ice, one of them properly chilling."""
    stars(c, 4, 62, 150, 84, 9)
    stars(c, 156, 2, 248, 50, 16)
    # iceberg: lit faces and shaded ones
    poly(c, [(150, 88), (160, 62), (172, 52), (180, 34), (193, 24), (200, 46), (194, 88)], 0)
    poly(c, [(193, 24), (208, 38), (215, 56), (232, 66), (243, 88), (194, 88), (200, 46)], 4)
    poly(c, [(180, 34), (186, 58), (176, 88), (194, 88), (200, 46), (193, 24)], 1)
    line(c, 215, 56, 210, 74)
    for i in range(2):
        water(c, 85 + 7 * i, shift=5 * i, depth=20)
    # floe in front
    poly(c, [(88, 90), (228, 90), (238, 95), (222, 101), (98, 101), (80, 95)], 0)
    for x in range(86, 232):
        tone(c, x, 97, 1, 6)
        tone(c, x, 98, 1, 6)
    cool_penguin(c, 188, 91)
    sprite(c, PENGUIN, 144, 75)
    sprite(c, PENGUIN, 126, 76)
    sprite(c, PENGUIN, 214, 75)
    sprite(c, MINI, 22, 77)
    water(c, 88, 14, 48, 3)


def volcano(c, v):
    # smoke first, so the mountain stands in front of it
    puffs = ((196, 30, 9), (184, 22, 10), (206, 18, 11), (172, 12, 10), (190, 8, 12), (221, 9, 12), (238, 14, 9))
    for x, y, r in puffs:
        disc(c, x, y, r + 1, 1)
    for x, y, r in puffs:
        for d in range(-r, r + 1):
            half = int(((r + 0.5) ** 2 - d * d) ** 0.5)
            tone(c, x - half, y + d, 2 * half + 1, 3 if d < r // 3 else 7)
    # lava fountain and flying rocks
    for x, y, bend in ((172, 48, 180), (180, 36, 188), (212, 36, 204), (222, 50, 212)):
        curve(c, (196, 50), (bend, 26), (x, y), 1, 1)
        disc(c, x, y, 2)
    for y in range(48, 104):  # the slopes flare out towards the sea
        k = y - 48
        half = 11 + k * 5 // 12 + k * k // 95
        c.fill(196 - half, y, 2 * half + 1, 1, 1)
    c.fill(187, 48, 19, 2, 0)  # glowing crater
    for x0, x1, x2, end, r in ((192, 184, 180, 78, 2), (198, 194, 203, 92, 2), (201, 206, 212, 84, 1)):
        curve(c, (x0, 49), (x1, 62), (x2, end), r, r, 0)  # lava
    for x, y in ((170, 86), (190, 88), (222, 86), (212, 74)):
        c.fill(x, y, 3, 1, 0)
    sprite(c, MINI, 104, 80)
    for i in range(2):
        water(c, 90 + 7 * i, shift=5 * i, depth=20)


def sunset(c, v):
    cx, cy, r = 192, 84, 44
    for y in range(cy - r, cy):  # the sun, sliced thinner towards the sea
        k = y - (cy - r)
        if k > 14 and k % 7 < k // 11:
            continue
        half = int(((r + 0.5) ** 2 - (y - cy) ** 2) ** 0.5)
        c.fill(cx - half, y, 2 * half + 1, 1, 1)
    c.fill(0, cy, W, 1, 1)
    for i in range(6):  # its reflection, and a few glints either side
        w = 74 - 9 * i
        c.fill(cx - w // 2 + (i * 7) % 5 - 2, cy + 3 + 3 * i, w, 1 if i > 3 else 2, 1)
    for x, y, w in ((8, 90, 16), (40, 95, 22), (90, 89, 14), (70, 99, 12), (112, 97, 18), (18, 99, 10)):
        c.fill(x, y, w, 1, 1)
    sprite(c, MINI, 104, 72)
    c.fill(100, 85, 26, 1, 0)
    c.fill(102, 85, 20, 1, 1)
    for x, y in ((126, 63), (138, 68)):
        sprite(c, GULL, x, y)
    # palm on its island, with a light edge where it crosses the sun
    for grow, v2 in ((1, 0), (0, 1)):
        curve(c, (238, 100), (240, 62), (222, 34), 2 + grow, 1 + grow, v2)
        for bend, tip in (((206, 16), (194, 36)), ((210, 28), (206, 54)), ((216, 12), (200, 16)),
                          ((232, 12), (246, 20)), ((242, 20), (248, 42)), ((234, 32), (233, 56))):
            curve(c, (222, 33), bend, tip, 2 + grow, grow, v2)
    for x in range(208, W):
        y = 104 - round(8 * sin((x - 208) / 27))
        c.fill(x, y - 1, 1, 1, 0)
        c.fill(x, y, 1, 104 - y, 1)


MOODS = {"cold": ice, "hot": volcano, "cooling": sunset}


def temps_card(c, t, v):
    MOODS[v["mood"]](c, v)
    for x, icon, name, now, target in (
        (6, icon_nozzle, "Nozzle", v["nozzle"], v["targets"][0]),
        (87, icon_bed, "Bed", v["bed"], v["targets"][1]),
    ):
        icon(c, x, 5)
        t.text("bold", name, x + 17, 5, 0, False)
        t.text("big", now, x - 1, 21, 0, False)
        if target:
            t.text("small", f"to {target}", x, 63, 0, False)
    caption(c, t, v["title"])


def pasta_monster(c, cx, y):
    """What went wrong: noodles, two meatballs and a pair of eyes."""
    for a, b, e in (((-20, 24), (-40, 26), (-40, 8)), ((20, 24), (40, 30), (41, 10)), ((-18, 32), (-34, 44), (-42, 34)),
                    ((18, 32), (32, 46), (42, 36))):  # arms
        p = [(cx + q[0], y + q[1]) for q in (a, b, e)]
        curve(c, *p, 2, 2)
        curve(c, *p, 1, 1, 0)
    for x in (-7, 7):  # eye stalks
        curve(c, (cx + x, y + 20), (cx + x * 2, y + 14), (cx + x, y + 6), 1, 1)
    for grow in (1, 0):  # the body, a heap of noodles with loops sticking out
        for k in range(14):
            a = k * 0.4488
            disc(c, cx + round(25 * cos(a)), y + 35 + round(14 * sin(a)), 4 + grow, grow)
    for j in range(-14, 15):
        half = round(26 * (1 - (j / 15) ** 2) ** 0.5)
        c.fill(cx - half, y + 35 + j, 2 * half + 1, 1, 0)
    for n, j in enumerate(range(-15, 18, 3)):
        half = round(28 * (1 - (j / 19) ** 2) ** 0.5)
        for x in range(-half, half + 1):
            c.px(cx + x, y + 35 + j + round(1.6 * sin(x / 2.6 + n * 0.6)), 1)
    for x in (-17, 17):
        disc(c, cx + x, y + 31, 6)
        for px, py in ((-3, -2), (1, -4), (3, 1), (-1, 3)):
            c.px(cx + x + px, y + 31 + py, 0)
    for j in range(7):  # a big open grin
        half = (8, 8, 8, 7, 6, 5, 3)[j]
        c.fill(cx - half, y + 28 + j, 2 * half + 1, 1, 1)
    c.fill(cx - 5, y + 28, 4, 2, 0)
    c.fill(cx + 2, y + 28, 4, 2, 0)
    c.fill(cx - 44, y + 53, 89, 2, 1)  # stuck to the bed, for once
    for x in (-8, 8):
        disc(c, cx + x, y + 6, 6)
        disc(c, cx + x, y + 6, 5, 0)
        disc(c, cx + x - x // 4, y + 7, 2)


def last_card(c, t, v):
    """The last print makes the front page."""
    center(t, "bold", "DAILY BENCHY", W // 2, 0, scale=2)
    c.fill(4, 23, W - 8, 2, 1)
    t.text("small", v["corner"], 5, 26, 0, False)
    t.text("small", "Extra! Extra!", W - 5, 26, 1, False)
    c.fill(4, 39, W - 8, 1, 1)

    # the photo, x 4..99, with its caption underneath
    c.fill(4, 43, 97, 76, 1)
    c.fill(5, 44, 95, 60, 0)
    if v["scene"] == "failed":
        pasta_monster(c, 52, 47)
    else:
        if v["scene"] == "done":  # rays of glory
            for y in range(44, 104):
                for x in range(5, 100):
                    dx, dy = x - 52, y - 100
                    if (dx * 100 // (1 - dy) if dy < 0 else 999) // 28 % 2 and (x + y) % 2:
                        c.px(x, y, 1)
        else:
            sun(c, 24, 62)
        sprite(c, BENCHY, 17, 48, scale=2)
        for i in range(2):
            water(c, 92 + 6 * i, 5, 100, 5 * i, 6)
    c.fill(4, 104, 97, 15, 1)
    center(t, "bold", v["big"], 52, 105, True)

    x, y, room = 107, 42, W - 5 - 107
    # file names break at underscores as well as spaces
    paged = False
    for s in wrap(t, "bold", [v["title"].replace("_", " ")], room, 2):
        s, p = page(t, "bold", s, room, v.get("page", 0))
        paged |= p
        t.text("bold", s, x, y, 0, False)
        y += 14
    c.fill(x, y + 2, room, 1, 1)
    y += 5
    for s in v["info"]:
        t.text("small", fit(t, "small", s, room), x, y, 0, False)
        y += 13
    if v["filament"]:
        icon_spool(c, x, 106)
        t.text("small", fit(t, "small", v["filament"], room - 17), x + 17, 107, 0, False)
    return paged


def network_card(c, t, v):
    """An octopus runs the network: one arm on this screen, one on the printer,
    and the signal over its head."""
    cx = 125
    for x, y, s in ((14, 82, 1), (22, 86, 2), (232, 80, 5), (240, 84, 3), (92, 86, 4), (164, 87, 2)):  # seaweed
        for yy in range(y - 18, 95):
            c.fill(x + (0, 1, 2, 2, 1, 0)[(yy // 2 + s) % 6], yy, 2, 1, 1)
    for x, y, r in ((84, 30, 2), (88, 22, 1), (82, 12, 3), (170, 34, 1), (166, 26, 2), (172, 14, 3), (8, 40, 2), (12, 32, 1)):
        ring(c, x, y, r)
    sprite(c, FISH, 20, 10)
    sprite(c, FISH, 40, 17)
    sprite(c, ["".join(reversed(row)) for row in FISH], 216, 8)

    # arms: two hold the devices, the rest curl on the sand
    for d in (-1, 1):
        curve(c, (cx + 8 * d, 66), (cx + 30 * d, 84), (cx + 52 * d, 62), 4, 2)
        for bend, tip in (((34, 98), (44, 82)), ((22, 104), (31, 88)), ((10, 104), (17, 90)), ((1, 90), (3, 94))):
            curve(c, (cx + 7 * d, 68), (cx + bend[0] * d, bend[1]), (cx + tip[0] * d, tip[1]), 4, 1)
    c.fill(cx - 2, 66, 5, 26, 1)
    for y in range(35, 74):  # head
        d = y - 51
        half = int((16.5**2 - d * d) ** 0.5) if d < 8 else 14 - (d - 8) // 5
        c.fill(cx - half, y, 2 * half + 1, 1, 1)
    for x in (-7, 7):  # eyes: closed when there's no signal
        if v["bars"]:
            disc(c, cx + x, 54, 4, 0)
            disc(c, cx + x + 1, 55, 2, 1)
            c.px(cx + x, 54, 0)
        else:
            c.fill(cx + x - 3, 55, 7, 1, 0)
    if v["bars"] > 1:  # smile
        for x, y in ((-3, 62), (-2, 63), (-1, 64), (0, 64), (1, 64), (2, 63), (3, 62)):
            c.px(cx + x, y, 0)
    else:
        c.fill(cx - 2, 63, 5, 1, 0)

    # Wi-Fi arcs, the missing ones dotted
    disc(c, cx, 31, 1, 1 if v["bars"] else 0)
    for n, r in enumerate((6, 10, 14)):
        for k in range(-45, 46, 3):
            a = k * 0.0174533
            x, y = cx + round(r * sin(a)), 32 - round(r * cos(a))
            if v["bars"] > n + 1:
                c.fill(x, y, 2, 2, 1)
            elif k % 15 == 0:
                c.px(x, y, 1)

    # this screen
    c.fill(18, 34, 58, 36, 1)
    c.fill(20, 36, 54, 32, 0)
    sprite(c, BENCHY, 29, 38)
    water(c, 59, 20, 74, 0, 5)
    # printer
    c.fill(177, 26, 42, 48, 1)
    c.fill(180, 29, 36, 6, 0)
    for x in range(182, 214, 9):
        c.fill(x, 30, 6, 5, 1)
    c.fill(181, 43, 34, 26, 0)
    c.fill(181, 47, 34, 2, 1)
    c.fill(194, 45, 7, 8, 1)
    c.fill(197, 53, 1, 2, 1)
    c.fill(183, 65, 30, 2, 1)
    c.fill(193, 59, 9, 6, 1)

    for x in range(W):  # sand
        y = 93 + round(1.5 * sin(x / 15))
        c.fill(x, y, 1, H - y, 1)
    center(t, "bold", fit(t, "bold", v["title"], 118), cx, 96, True)
    center(t, "small", v["info"][1], cx, 109, True)
    for x, name, ip in ((43, "Screen", v["info"][0]), (207, "Printer", v["info"][2])):
        center(t, "small", name, x, 97, True)
        center(t, "small", ip, x, 109, True)


def benchy_card(c, t, v):
    """Benchy has adventures; a different one each time round."""
    scene = v["phase"] % 3
    if scene == 0:  # big seas
        if v.get("night"):
            stars(c, 4, 4, 246, 40, 26)
        else:
            sun(c, 30, 24)
            sprite(c, CLOUD, 176, 12, scale=2)
            sprite(c, CLOUD, 48, 30)
            for x, y in ((206, 40), (222, 34), (232, 45)):
                sprite(c, GULL, x, y)
        sprite(c, BENCHY, 72, 22, scale=3)
        for j in range(18):  # a shark is following
            c.fill(30 + (j * j) // 60, 70 + j, 1 + j * 5 // 4, 1, 1)
        water(c, 84, depth=20)
        water(c, 91, shift=5)
        water(c, 98, shift=10)
    elif scene == 1:  # ship in a bottle
        for r, v2 in ((0, 1), (2, 0)):
            for j in range(r, 80 - r):
                # body with rounded ends, then the neck
                e = min(j, 79 - j)
                inset = 16 - int((256 - (16 - e) ** 2) ** 0.5) if e < 16 else 0
                c.fill(18 + inset + r, 8 + j, 158 - 2 * (inset + r), 1, v2)
            c.fill(170, 34 + r, 44, 28 - 2 * r, v2)
        c.fill(210, 31, 5, 34, 1)
        c.fill(215, 36, 20, 24, 1)  # cork
        for k in range(7):
            c.px(218 + k * 5 % 14, 39 + k * 3, 0)
        c.fill(36, 14, 60, 2, 1)  # shine
        c.fill(100, 14, 8, 2, 1)
        sprite(c, BENCHY, 62, 22, scale=2)
        water(c, 66, 22, 172)
        water(c, 73, 25, 169, 5)
        for x in (48, 136):  # stand
            c.fill(x, 88, 10, 8, 1)
        c.fill(36, 96, 122, 4, 1)
    else:  # abducted
        stars(c, 4, 4, 246, 90, 40)
        for j in range(62):  # tractor beam
            half = 16 + j * 3 // 4
            c.fill(125 - half, 32 + j, 2 * half + 1, 1, 0)
            for x in range(125 - half, 126 + half):
                if (x + 2 * j) % 5 == 0 and j % 2:
                    c.px(x, 32 + j, 1)
            c.px(125 - half, 32 + j, 1)
            c.px(125 + half, 32 + j, 1)
        disc(c, 125, 15, 12, 1)
        disc(c, 125, 15, 10, 0)
        c.fill(123, 9, 5, 5, 1)  # pilot
        c.fill(122, 14, 7, 5, 1)
        for j in range(13):
            half = 44 - (j - 6) * (j - 6)
            c.fill(125 - half, 19 + j, 2 * half + 1, 1, 1)
        for x in range(93, 160, 16):
            c.fill(x - 1, 24, 3, 3, 0)
        for j, row in enumerate(BENCHY):  # tilting as it goes up
            for i, ch in enumerate(row):
                if ch != " ":
                    c.fill(90 + i * 2, 42 + j * 2 - i // 3, 2, 2, 1 if ch == "#" else 0)
        c.fill(20, 98, 210, 1, 1)
    caption(c, t, v["info"][0])


CARDS = {
    "clock": clock_card,
    "ams": spools_card,
    "humidity": humidity_card,
    "temps": temps_card,
    "last": last_card,
    "network": network_card,
    "benchy": benchy_card,
}


def idle_screen(c, t, v):
    """The cards code.py cycles while nothing is printing, each its own picture."""
    if v.get("night"):
        c = t = Night(c, t)
    c.fill(0, 0, W, H, 0)
    if v["card"] == "humidity":  # the rest are pictures edge to edge
        header_bar(c, t, v)
    return bool(CARDS[v["card"]](c, t, v))


def paint(c, t, v):
    """Draws the view; returns whether some text was too long and shows only
    part v["page"] of itself, so the caller knows to page on."""
    if v.get("mode") == "idle":
        return idle_screen(c, t, v)
    c.fill(0, 0, W, H, 0)
    n, paged = v.get("page", 0), False
    header_bar(c, t, v)

    printer(c, 4, 20, 70, 101, v["scene"], v["progress"] or 0, v["phase"], v.get("ams") or (), v.get("tool", 0))

    # text column
    s, p = page(t, "bold", v["title"], W - 5 - COL, n)
    paged |= p
    t.text("bold", s, COL, 24, 0, False)
    if v["big"]:
        t.text("big", v["big"], COL - 1, 39, 0, False)
        x, y, rows = max(COL + 64, COL - 1 + t.width("big", v["big"]) + 10), 42, 3
        if v["progress"] is None:  # no bar, so the full width under the big text is free
            x, y, rows = COL, 89, 1  # below the "y" of Ready, above the icon row
    else:
        x, y, rows = COL, 44, 3
    for i, s in enumerate(wrap(t, "small", v["info"][:rows], W - 5 - x, rows)):
        s, p = page(t, "small", s, W - 5 - x, n)
        paged |= p
        t.text("small", s, x, y + 13 * i, 0, False)

    if v["progress"] is not None:
        bw = W - 5 - COL
        c.fill(COL, BAR_Y, bw, BAR_H, 1)
        c.fill(COL + 1, BAR_Y + 1, bw - 2, BAR_H - 2, 0)
        filled = int((bw - 4) * min(max(v["progress"], 0), 1))
        c.fill(COL + 2, BAR_Y + 2, filled, BAR_H - 4, 1)
        for q in (1, 2, 3):  # quarter ticks
            c.px(COL + bw * q // 4, BAR_Y + BAR_H, 1)

    # icon row: nozzle, bed, filament
    x = COL
    for key in ("nozzle", "bed", "filament"):
        s = v.get(key)
        if not s:
            continue
        ICONS[key](c, x, ICON_Y)
        s, p = page(t, "small", s, W - 5 - (x + 15), n)
        paged |= p
        t.text("small", s, x + 15, ICON_Y + 1, 0, False)
        x += 15 + t.width("small", s) + 9
    return paged
