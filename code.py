# Bambu Lab printer monitor
# Waveshare 2.13" e-Paper V4 (SSD1680) on a Seeed XIAO ESP32-S3, CircuitPython 10
#
# Reads the printer's local MQTT feed (LAN access code, port 8883) and draws a
# little X2D + AMS 2 Pro that prints a Benchy along with the real job's progress.
# Small changes use the panel's partial refresh (no flash); state changes and
# every FULL_EVERY updates do a full refresh to clear ghosting.
# Without BAMBU_* settings in settings.toml it cycles through demo screens.

import binascii
import gc
import json
import os
import ssl
import time

import adafruit_minimqtt.adafruit_minimqtt as MQTT
import adafruit_ntp
import bitmaptools
import board
import busio
import displayio
import rtc
import socketpool
import wifi
from adafruit_bitmap_font import bitmap_font

import epd
import screen

PRINTER_IP = os.getenv("BAMBU_IP", "")
SERIAL = os.getenv("BAMBU_SERIAL", "")
ACCESS_CODE = os.getenv("BAMBU_ACCESS_CODE", "")
PRINTER_NAME = os.getenv("BAMBU_NAME", "X2D")
TZ_OFFSET = int(os.getenv("TZ_OFFSET") or 0)  # hours from UTC, standard (winter) time
TZ_DST = os.getenv("TZ_DST", "")  # "EU" to apply European summer time
# shortest gap between screen updates (partial refreshes are flash-free)
REFRESH_SECONDS = int(os.getenv("REFRESH_SECONDS") or 10)
FULL_EVERY = 30  # partial refreshes before a full one clears the ghosting
OFFLINE_GRACE = 120  # seconds to keep showing the last state while reconnecting
RESULT_KEEP = 600  # seconds to keep FINISHED/FAILED up before the idle cards take over
IDLE_ROTATE = int(os.getenv("IDLE_ROTATE") or 60)  # seconds per idle screen
DEMO = not (PRINTER_IP and SERIAL and ACCESS_CODE)

ACTIVE = ("RUNNING", "PAUSE", "PREPARE", "SLICING")
HEADERS = {
    "RUNNING": "PRINTING",
    "PAUSE": "PAUSED",
    "PREPARE": "PREPARING",
    "SLICING": "SLICING",
    "FINISH": "FINISHED",
    "FAILED": "FAILED",
    "IDLE": "IDLE",
}
SCENES = {
    "RUNNING": "printing",
    "PAUSE": "paused",
    "PREPARE": "prepare",
    "SLICING": "prepare",
    "FINISH": "done",
    "FAILED": "failed",
}
# stg_cur names, as Bambu Studio words them (stg_cur 0 is plain printing,
# which the header already says)
STAGES = {
    1: "Auto bed leveling",
    2: "Heatbed preheating",
    3: "Vibration compensation",
    4: "Changing filament",
    5: "M400 pause",
    6: "Paused (filament ran out)",
    7: "Heating nozzle",
    8: "Calibrating dynamic flow",
    9: "Scanning bed surface",
    10: "Inspecting first layer",
    11: "Identifying build plate type",
    12: "Calibrating Micro Lidar",
    13: "Homing toolhead",
    14: "Cleaning nozzle tip",
    15: "Checking extruder temperature",
    16: "Paused by the user",
    17: "Pause (front cover fall off)",
    18: "Calibrating the micro lidar",
    19: "Calibrating flow ratio",
    20: "Pause (nozzle temperature malfunction)",
    21: "Pause (heatbed temperature malfunction)",
    22: "Filament unloading",
    23: "Pause (step loss)",
    24: "Filament loading",
    25: "Motor noise cancellation",
    26: "Pause (AMS offline)",
    27: "Pause (low speed of the heatbreak fan)",
    28: "Pause (chamber temperature control problem)",
    29: "Cooling chamber",
    30: "Pause (Gcode inserted by user)",
    31: "Motor noise showoff",
    32: "Pause (nozzle clumping)",
    33: "Pause (cutter error)",
    34: "Pause (first layer error)",
    35: "Pause (nozzle clog)",
    36: "Measuring motion precision",
    37: "Enhancing motion precision",
    38: "Measure motion accuracy",
    39: "Nozzle offset calibration",
    40: "High temperature auto bed levelling",
    41: "Auto Check: Quick Release Lever",
    42: "Auto Check: Door and Upper Cover",
    43: "Laser Calibration",
    44: "Auto Check: Platform",
    45: "Confirming BirdsEye Camera location",
    46: "Calibrating BirdsEye Camera",
    47: "Auto bed leveling -phase 1",
    48: "Auto bed leveling -phase 2",
    49: "Heating chamber",
    50: "Adjusting heatbed temperature",
    51: "Printing calibration lines",
    52: "Auto Check: Material",
    53: "Live View Camera Calibration",
    54: "Waiting for heatbed to reach target temperature",
    55: "Auto Check: Material Position",
    56: "Cutting Module Offset Calibration",
    57: "Measuring Surface",
    58: "Homing Blade Holder",
    59: "Calibrating Camera Offset",
    60: "Calibrating Blade Holder Position",
    61: "Hotend Pick and Place Test",
    62: "Waiting for the Chamber temperature to equalize",
    63: "Preparing Hotend",
    64: "Calibrating the detection position of nozzle clumping",
    65: "Purifying the chamber air",
    66: "Measuring Rotary Attachment",
    67: "The toolhead moves above the purge chute",
    68: "Cooling down the nozzle",
    69: "The toolhead moves to the center of the heatbed",
    70: "Active Arc Fitting",
    71: "Hotend Type Detection",
    72: "Build plate alignment detection",
    73: "Heatbed surface foreign object detection",
    74: "Heatbed underside foreign object detection",
    75: "Pre-extrusion before printing",
    76: "Preparing AMS",
}
# ---------------------------------------------------------------- display

displayio.release_displays()
spi = busio.SPI(clock=board.SCK, MOSI=board.MOSI)
panel = epd.EPD(spi, cs=board.D1, dc=board.D0, rst=board.D3, busy=board.D4)
W, H = screen.W, screen.H  # landscape, as screen.py draws it

FONTS = {
    "small": bitmap_font.load_font("/fonts/small.bdf"),
    "bold": bitmap_font.load_font("/fonts/bold.bdf"),
    "big": bitmap_font.load_font("/fonts/big.bdf"),
}

# The frame lives in the panel's native portrait layout, so its memory can go
# straight to the controller. Landscape (x, y) lands at native (y, 249 - x).
# Stored bit 1 = white, which is what the panel wants.
frame_bmp = displayio.Bitmap(128, epd.HEIGHT, 2)
frame = memoryview(frame_bmp)


class Canvas:
    def fill(self, x, y, w, h, v):
        x0, y0, x1, y1 = max(x, 0), max(y, 0), min(x + w, W), min(y + h, H)
        if x1 > x0 and y1 > y0:
            bitmaptools.fill_region(frame_bmp, y0, W - x1, y1, W - x0, 0 if v else 1)

    def px(self, x, y, v):
        if 0 <= x < W and 0 <= y < H:
            frame_bmp[y, W - 1 - x] = 0 if v else 1


class Text:
    """Draws font glyphs straight into the frame. A line's baseline sits one
    ascent ("Mj'" glyphs) below the requested top, as in tools/preview.py."""

    def __init__(self):
        self.ascent = {}
        for name, f in FONTS.items():
            f.load_glyphs("Mj'")
            self.ascent[name] = max(f.get_glyph(ord(c)).height + f.get_glyph(ord(c)).dy for c in "Mj'")

    def width(self, font, s):
        f = FONTS[font]
        f.load_glyphs(s)
        total = 0
        for ch in s:
            glyph = f.get_glyph(ord(ch))
            if glyph:
                total += glyph.shift_x
        return total

    def text(self, font, s, x, y, ax, white, scale=1):
        f = FONTS[font]
        f.load_glyphs(s)
        if ax:
            x -= self.width(font, s) * scale
        base = y + self.ascent[font] * scale
        value = 1 if white else 0
        for ch in s:
            g = f.get_glyph(ord(ch))
            if not g:
                continue
            bmp, top, left = g.bitmap, base - (g.height + g.dy) * scale, x + g.dx * scale
            if scale == 1:
                for j in range(g.height):
                    ly = top + j
                    if not 0 <= ly < H:
                        continue
                    for i in range(g.width):
                        lx = left + i
                        if bmp[i, j] and 0 <= lx < W:
                            frame_bmp[ly, W - 1 - lx] = value
            else:  # each glyph pixel becomes a scale x scale block (the idle clock)
                for j in range(g.height):
                    ly = top + j * scale
                    for i in range(g.width):
                        lx = left + i * scale
                        if not bmp[i, j]:
                            continue
                        for dy in range(scale):
                            yy = ly + dy
                            if not 0 <= yy < H:
                                continue
                            for dx in range(scale):
                                xx = lx + dx
                                if 0 <= xx < W:
                                    frame_bmp[yy, W - 1 - xx] = value
            x += g.shift_x * scale


canvas = Canvas()
text = Text()


def show(view, full):
    paged = screen.paint(canvas, text, view)
    if full:
        panel.full(frame)
    else:
        panel.partial(frame)
    return paged


# ---------------------------------------------------------------- time


def eu_dst(utc):
    year = time.localtime(utc).tm_year
    start = time.mktime((year, 3, 31 - (5 * year // 4 + 4) % 7, 1, 0, 0, 0, 0, -1))
    end = time.mktime((year, 10, 31 - (5 * year // 4 + 1) % 7, 1, 0, 0, 0, 0, -1))
    return start <= utc < end


def local(utc):
    offset = TZ_OFFSET + (1 if TZ_DST == "EU" and eu_dst(utc) else 0)
    return time.localtime(utc + offset * 3600)


def hhmm(t):
    return f"{t.tm_hour:02d}:{t.tm_min:02d}"


clock_ok = False


def clock():
    return hhmm(local(time.time())) if clock_ok else ""


WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def eta(minutes):
    now = local(time.time())
    done = local(time.time() + minutes * 60)
    if done.tm_yday == now.tm_yday:
        return hhmm(done)
    return WEEKDAYS[done.tm_wday] + " " + hhmm(done)


def duration(minutes):
    if minutes >= 60:
        return f"{minutes // 60}h {minutes % 60:02d}m"
    return f"{minutes}m"


# ---------------------------------------------------------------- printer state

state = {}  # merged "print" object from the printer's reports
got_report = False
finished_at = ""
want_pushall = False


def on_message(client, topic, message):
    global got_report, finished_at, want_pushall
    try:
        report = json.loads(message).get("print")
    except (ValueError, AttributeError):
        return
    if not report or report.get("command") != "push_status":
        return
    # P1/A1 printers only send the fields that changed, so merge into what we have
    was_state, was_job = state.get("gcode_state"), state.get("subtask_name")
    for key, value in report.items():
        if key == "ams" and isinstance(value, dict) and isinstance(state.get(key), dict):
            state[key].update(value)
        else:
            state[key] = value
    now_state = state.get("gcode_state")
    if was_state and was_state != "FINISH" and now_state == "FINISH":
        finished_at = clock()
    # a new job or state can leave the last job's %, layers, etc. behind: ask
    # for the full status so stale fields get replaced
    if got_report and (now_state != was_state or state.get("subtask_name") != was_job):
        want_pushall = True
    got_report = True
    gc.collect()


def job_name(s):
    name = (s.get("subtask_name") or s.get("gcode_file") or "").split("/")[-1]
    for ext in (".gcode.3mf", ".3mf", ".gcode"):
        if name.endswith(ext):
            name = name[: -len(ext)]
    return name


def ams_trays(s):
    """The first AMS unit's trays by slot number."""
    ams = s.get("ams") or {}
    for unit in ams.get("ams") or []:
        if str(unit.get("id")) == "0":
            return {str(t.get("id")): t for t in unit.get("tray") or []}
    return {}


# filament ID -> name, from tools/make_filaments.py (external spools only send the ID)
try:
    with open("/filaments.json") as f:
        FILAMENTS = json.load(f)
except OSError:
    FILAMENTS = {}


def extruders(s):
    """Nozzles on dual-nozzle printers (H2/X2D), the active one first. Its id
    sits in bits 4-7 of device.extruder.state; 0 is the right nozzle."""
    ext = (s.get("device") or {}).get("extruder") or {}
    active = (int(ext.get("state") or 0) >> 4) & 0xF
    return sorted(ext.get("info") or [], key=lambda i: i.get("id") != active)


def extruder(s):
    """The nozzle in use on dual-nozzle printers, else None."""
    infos = extruders(s)
    return infos[0] if infos else None


def tray_now(s):
    """(AMS unit, slot) feeding the nozzle; unit 254/255 is an external spool.
    The active nozzle can be empty: around a job (before it loads, after it
    unloads) use the trays the job is mapped to, when idle the other nozzle's."""
    infos = extruders(s)
    if infos:  # per nozzle: ams_id << 8 | slot, 0xFFFF when nothing is loaded
        trays = [int(i.get("snow", 0xFFFF)) for i in infos]
        if s.get("gcode_state") in ACTIVE + ("FINISH", "FAILED"):
            trays = trays[:1] + [int(m) for m in s.get("mapping") or []]
        for tray in trays:
            if tray & 0xFF != 255:
                return (tray >> 8, tray & 0xFF)
        return None
    now = int((s.get("ams") or {}).get("tray_now", 255))
    if now == 255:
        return None
    return (254, 0) if now == 254 else (now // 4, now % 4)


def ams_slots(s):
    trays, now = ams_trays(s), tray_now(s)
    if not trays:
        return (1, 1, 1, 1)
    slots = []
    for i in range(4):
        tray = trays.get(str(i)) or {}
        slots.append(2 if now == (0, i) else 1 if tray.get("tray_type") else 0)
    return tuple(slots)


def color_name(hex_color):
    """Plain colour name for a tray colour like "FFFFFFFF" (RRGGBBAA)."""
    try:
        r, g, b = (int(hex_color[i : i + 2], 16) for i in (0, 2, 4))
        alpha = int(hex_color[6:8], 16) if len(hex_color) >= 8 else 255
    except (ValueError, TypeError):
        return ""
    if alpha < 64:
        return "Clear"
    hi, lo = max(r, g, b), min(r, g, b)
    v, sat = hi / 255, (hi - lo) / hi if hi else 0
    if sat < 0.15 or hi - lo < 20:
        return "White" if v > 0.85 else "Black" if v < 0.2 else "Silver" if v > 0.65 else "Grey"
    d = hi - lo
    if hi == r:
        hue = (60 * (g - b) / d) % 360
    elif hi == g:
        hue = 60 * (2 + (b - r) / d)
    else:
        hue = 60 * (4 + (r - g) / d)
    pale = sat < 0.45 and v > 0.7
    if hue < 8 or hue >= 345:
        return "Pink" if pale else "Red"
    if hue < 45:
        return "Beige" if pale else "Brown" if v < 0.65 else "Orange"
    if hue < 70:
        return "Beige" if pale else "Yellow"
    if hue < 160:
        return "Lime" if hue < 90 else "Green"
    if hue < 200:
        return "Light Blue" if pale else "Teal" if v < 0.6 else "Cyan"
    if hue < 250:
        return "Light Blue" if pale else "Navy" if v < 0.35 else "Blue"
    if hue < 290:
        return "Purple"
    return "Pink" if pale else "Magenta"


def filament(s):
    now = tray_now(s)
    if now is None:
        return ""
    unit, slot = now
    if unit >= 254:  # external spool: vt_tray on P1/X1, one per nozzle in vir_slot on H2/X2D
        tray = s.get("vt_tray") or {}
        for t in s.get("vir_slot") or []:
            if t.get("id") == str(unit):
                tray = t
    elif unit == 0:
        tray = ams_trays(s).get(str(slot)) or {}
    else:
        return ""
    kind = (
        tray.get("tray_sub_brands")
        or FILAMENTS.get(tray.get("tray_info_idx"))
        or tray.get("tray_type")
        or ""
    )
    hex_color = tray.get("tray_color") or ""
    # an unset colour comes through as all zeros
    color = color_name(hex_color) if hex_color.strip("0") else ""
    if color and kind:
        return f"{color} {kind}"
    return kind


def nozzle_temp(s):
    ext = extruder(s)
    if ext:  # the top-level nozzle_temper is always the right nozzle; temp is target << 16 | current
        packed = int(ext.get("temp") or 0)
        return temp(packed & 0xFFFF, packed >> 16)
    return temp(s.get("nozzle_temper"), s.get("nozzle_target_temper"))


def temp(cur, target):
    cur, target = round(cur or 0), round(target or 0)
    if target and abs(cur - target) > 2:
        return f"{cur}/{target}°"
    # at temperature: show the target so ±1° wobble doesn't redraw the screen
    return f"{target or cur}°"


def corner():
    return " · ".join(x for x in (PRINTER_NAME, clock()) if x)


def offline_view(problem, lines):
    return {
        "header": "OFFLINE",
        "corner": corner(),
        "title": problem,
        "big": "",
        "info": lines,
        "progress": None,
        "nozzle": "",
        "bed": "",
        "filament": "",
        "scene": "offline",
        "phase": 0,
        "ams": ams_slots(state),
        "tool": 0,
        "quiet": True,
    }


def printer_view(s):
    gs = s.get("gcode_state") or "IDLE"
    preparing = gs in ("PREPARE", "SLICING")
    # until the first layer starts, % and layers still belong to the last job
    pct = 0 if preparing else int(s.get("mc_percent") or 0)
    left = int(s.get("mc_remaining_time") or 0)
    layer, layers = int(s.get("layer_num") or 0), int(s.get("total_layer_num") or 0)
    layer_text = f"Layer {layer}/{layers}" if layers and not preparing else ""
    view = {
        "header": HEADERS.get(gs, gs),
        "corner": corner(),
        "title": job_name(s),
        "big": f"{pct}%",
        "info": [],
        "progress": pct / 100,
        "nozzle": nozzle_temp(s),
        "bed": temp(s.get("bed_temper"), s.get("bed_target_temper")),
        "filament": filament(s),
        "scene": SCENES.get(gs, "idle"),
        "phase": layer,
        "ams": ams_slots(s),
        "tool": (extruder(s) or {}).get("id", 0),
        "speed": int(s.get("spd_lvl") or 0) if gs in ACTIVE else None,
        # nothing is happening, so drifting temps shouldn't redraw the panel
        "quiet": gs not in ACTIVE
        and not s.get("nozzle_target_temper")
        and not s.get("bed_target_temper"),
    }
    if gs in ACTIVE:
        lines = [
            STAGES.get(s.get("stg_cur"), ""),
            f"{duration(left)} left" if left else "",
            f"Done {eta(left)}" if left and clock_ok else "",
            layer_text,
        ]
        view["info"] = [x for x in lines if x][:3]
    elif gs == "FINISH":
        view["big"] = "Done"
        view["progress"] = 1
        view["info"] = [f"at {finished_at}" if finished_at else "Print done"]
        if layers:
            view["info"].append(f"{layers} layers")
    elif gs == "FAILED":
        err = int(s.get("print_error") or 0)
        view["info"] = [f"Error {err >> 16:04X}-{err & 0xFFFF:04X}" if err else "Print failed"]
        if layer_text:
            view["info"].append(layer_text)
    else:
        name = job_name(s)
        view.update(title=f"Last: {name}" if name else "No active print", big="Ready", progress=None)
        # the line under "Ready" has room for the whole filament name; the icon row doesn't
        view["info"] = [view["filament"]] if view["filament"] else []
        view["filament"] = ""
    return view


# ---------------------------------------------------------------- idle screens

# what to show while nothing is printing; the clock is the resting screen and
# the other cards interleave between its slots
IDLE_CARDS = ("clock", "ams", "clock", "humidity", "clock", "temps", "clock", "last", "clock", "network", "clock", "benchy")
CARD_NAMES = {
    "clock": "IDLE",
    "ams": "FILAMENT",
    "humidity": "HUMIDITY",
    "temps": "TEMPERATURE",
    "last": "LAST PRINT",
    "network": "NETWORK",
    "benchy": "BENCHY",
}


NIGHT = (20, 7)  # idle screens turn white on black between these hours
NEW_MOON, LUNATION = 947182440, 2551443  # a new moon (2000-01-06 18:14 UTC), seconds between them
BENCHY_LINES = ("Ready when you are", "Vase mode", "Bed adhesion failed")  # one per scene in screen.py


def shade(hex_color):
    """How dark a tray colour is, 0 (white) to 16 (black)."""
    try:
        r, g, b = (int(hex_color[i : i + 2], 16) for i in (0, 2, 4))
    except (ValueError, TypeError):
        return 8
    return 16 - (r * 30 + g * 59 + b * 11) * 16 // 25500


def spool_info(tray, loaded):
    """(colour, type, % left, shade, loaded) for the filament card, None if empty."""
    if not tray.get("tray_type"):
        return None
    hex_color = tray.get("tray_color") or ""
    known = hex_color.strip("0")  # an unset colour comes through as all zeros
    kind = tray.get("tray_sub_brands") or FILAMENTS.get(tray.get("tray_info_idx")) or tray["tray_type"]
    left = int(tray.get("remain", -1))  # negative when the printer can't tell
    return (
        color_name(hex_color) if known else "",
        kind,
        left if left >= 0 else None,
        shade(hex_color) if known else 8,
        loaded,
    )


def ams_air(s):
    """(humidity %, temperature) in the first AMS unit; 0 for what it doesn't report."""
    for unit in (s.get("ams") or {}).get("ams") or []:
        if str(unit.get("id")) == "0":
            return int(unit.get("humidity_raw") or 0), max(round(float(unit.get("temp") or 0)), 0)
    return 0, 0


def wifi_bars():
    try:
        rssi = wifi.radio.ap_info.rssi
    except AttributeError:  # not connected
        return 0
    return 4 if rssi >= -55 else 3 if rssi >= -67 else 2 if rssi >= -75 else 1


def idle_view(s, card, turn):
    """turn counts full rounds of the cards, so Benchy's scene changes each time."""
    if card == "humidity" and not ams_air(s)[0]:
        card = "clock"  # no AMS, or one that only reports a rough level
    tm = local(time.time())
    view = {
        "header": CARD_NAMES[card],
        # the big clock card doesn't need the corner clock next to it
        "corner": PRINTER_NAME if card == "clock" else corner(),
        "title": "",
        "big": "",
        "info": [],
        "progress": None,
        "nozzle": "",
        "bed": "",
        "filament": "",
        "scene": "idle",
        "phase": 0,
        "ams": ams_slots(s),
        "tool": (extruder(s) or {}).get("id", 0),
        "speed": None,
        # the idle cards redraw on their own schedule; drifting temps shouldn't
        # add to it (the temperature card wants the opposite, see below)
        "quiet": True,
        "mode": "idle",
        "card": card,
        "night": clock_ok and (tm.tm_hour >= NIGHT[0] or tm.tm_hour < NIGHT[1]),
    }
    if card == "clock":
        view["big"] = clock() or "--:--"
        view["phase"] = tm.tm_min  # Benchy's way across
        view["moon"] = (time.time() - NEW_MOON) % LUNATION / LUNATION
        view["info"] = [WEEKDAYS[tm.tm_wday], f"{tm.tm_mday:02d}.{tm.tm_mon:02d}"] if clock_ok else ["No time"]
    elif card == "ams":
        trays, now = ams_trays(s), tray_now(s)
        if trays:
            view["spools"] = tuple(spool_info(trays.get(str(i)) or {}, now == (0, i)) for i in range(4))
        else:  # no AMS: the external spool, if any
            name = filament(s)
            view["spools"] = ((name, "External spool", None, 8, True) if name else None,)
    elif card == "humidity":
        rh, inside = ams_air(s)
        view["big"] = f"{rh}%"
        if inside:
            view["corner"] = " · ".join(x for x in (f"AMS {inside}°", clock()) if x)
        if rh <= 30:
            view["mood"], view["title"] = "dry", "Dry as a desert"
        elif rh <= 50:
            view["mood"], view["title"] = "damp", "Getting damp in there"
        else:
            view["mood"], view["title"] = "wet", "Dry your filament!"
    elif card == "temps":
        ext = extruder(s)
        if ext:  # packed as in nozzle_temp()
            packed = int(ext.get("temp") or 0)
            nc, nt = packed & 0xFFFF, packed >> 16
        else:
            nc, nt = round(s.get("nozzle_temper") or 0), round(s.get("nozzle_target_temper") or 0)
        bc, bt = round(s.get("bed_temper") or 0), round(s.get("bed_target_temper") or 0)
        if nt or bt:
            view["mood"], view["title"] = "hot", "Warming up" if nt - nc > 2 or bt - bc > 2 else "Staying warm"
        elif nc > 45 or bc > 45:
            view["mood"], view["title"] = "cooling", "Cooling down"
        else:
            view["mood"], view["title"] = "cold", "Chilling"
        view["nozzle"], view["bed"] = f"{nc}°", f"{bc}°"
        view["targets"] = (f"{nt}°" if nt else "", f"{bt}°" if bt else "")
        view["quiet"] = False  # heating/cooling is exactly what this card shows
    elif card == "last":
        gs = s.get("gcode_state") or "IDLE"
        view["scene"] = SCENES.get(gs, "idle")  # Benchy on show, or the spaghetti
        view["title"] = job_name(s) or "No print yet"
        view["big"] = "Done" if gs == "FINISH" else "Failed" if gs == "FAILED" else "Ready"
        layers = int(s.get("total_layer_num") or 0)
        if gs == "FAILED":
            err = int(s.get("print_error") or 0)
            outcome = f"Error {err >> 16:04X}-{err & 0xFFFF:04X}" if err else "Print failed"
        elif finished_at:
            outcome = f"Finished {finished_at}"
        else:
            outcome = ""
        view["info"] = [x for x in (f"{layers} layers" if layers else "", outcome) if x]
        view["filament"] = filament(s)
    elif card == "network":
        view["title"] = os.getenv("CIRCUITPY_WIFI_SSID") or "Not connected"
        view["bars"] = wifi_bars()
        view["info"] = [
            str(wifi.radio.ipv4_address or "–"),
            ("No signal", "Weak", "Okay", "Good", "Great")[view["bars"]],
            PRINTER_IP or "–",
        ]
    else:  # benchy
        view["phase"] = turn % len(BENCHY_LINES)
        view["info"] = [BENCHY_LINES[view["phase"]]]
    return view


def signature(view):
    # the clock in the corner is an "as of" stamp, not a reason to redraw
    return (
        view["header"],
        view["title"],
        view["big"],
        tuple(view["info"]),
        None if view["progress"] is None else int(view["progress"] * 100),
        None if view["quiet"] else (view["nozzle"], view["bed"]),
        view["filament"],
        view["scene"],
        view["ams"],
        view["tool"],
        view.get("speed"),
        view.get("card"),
        view.get("night"),
        view.get("spools"),
        view.get("targets"),
    )


# ---------------------------------------------------------------- demo

DEMO_AMS = {
    "tray_now": "1",
    "ams": [
        {
            "id": "0",
            "humidity_raw": "24",
            "temp": "23.5",
            "tray": [
                {"id": "0", "tray_type": "PLA", "tray_color": "FFFFFFFF"},
                {"id": "1", "tray_type": "PLA", "tray_color": "0A2989FF"},
                {"id": "2", "tray_type": "PETG", "tray_color": "000000FF"},
                {"id": "3"},
            ],
        }
    ],
}
DEMO_COMMON = {
    "subtask_name": "3DBenchy_PLA_0.2mm",
    "total_layer_num": 240,
    "nozzle_temper": 220,
    "nozzle_target_temper": 220,
    "bed_temper": 60,
    "bed_target_temper": 60,
    "spd_lvl": 2,
    "ams": DEMO_AMS,
}
DEMO_STATES = [
    {"gcode_state": "RUNNING", "mc_percent": 47, "mc_remaining_time": 26, "layer_num": 113},
    {"gcode_state": "RUNNING", "mc_percent": 48, "mc_remaining_time": 25, "layer_num": 115},
    {"gcode_state": "RUNNING", "mc_percent": 49, "mc_remaining_time": 24, "layer_num": 118},
    {"gcode_state": "PREPARE", "mc_percent": 0, "mc_remaining_time": 52, "stg_cur": 2,
     "bed_temper": 41, "nozzle_temper": 140, "nozzle_target_temper": 140},
    {"gcode_state": "FINISH", "mc_percent": 100, "layer_num": 240, "nozzle_temper": 34,
     "nozzle_target_temper": 0, "bed_temper": 38, "bed_target_temper": 0},
    {"gcode_state": "IDLE", "nozzle_temper": 24, "nozzle_target_temper": 0, "bed_temper": 23,
     "bed_target_temper": 0},
]
demo_index = 0


def demo_view():
    s = dict(DEMO_COMMON)
    s.update(DEMO_STATES[demo_index % len(DEMO_STATES)])
    if s["gcode_state"] == "IDLE":
        return idle_view(s, IDLE_CARDS[demo_index % len(IDLE_CARDS)], demo_index)
    return printer_view(s)


# ---------------------------------------------------------------- network


class BambuTLS:
    """Verifies the printer against Bambu's own CA (bambu_ca.pem, taken from the
    printer's certificate chain). The certificate is issued to the serial number,
    not the IP, so that's the name we check; MiniMQTT would pass the IP."""

    def __init__(self):
        self.context = ssl.SSLContext()
        with open("/bambu_ca.pem") as f:
            self.context.load_verify_locations(cadata=f.read())

    def wrap_socket(self, sock, server_hostname=None):
        return self.context.wrap_socket(sock, server_hostname=SERIAL)


pool = socketpool.SocketPool(wifi.radio)
ntp = adafruit_ntp.NTP(pool, tz_offset=0, cache_seconds=3600)
mqtt = None
mqtt_ok = False
last_error = ""
lost_at = None  # when the printer connection last dropped

if not DEMO:
    mqtt = MQTT.MQTT(
        broker=PRINTER_IP,
        port=8883,
        username="bblp",
        password=ACCESS_CODE,
        client_id="eink-" + binascii.hexlify(wifi.radio.mac_address).decode(),
        is_ssl=True,
        ssl_context=BambuTLS(),
        socket_pool=pool,
        keep_alive=60,
        connect_retries=1,
    )
    mqtt.on_message = on_message

next_wifi_try = 0


def ensure_wifi():
    global next_wifi_try
    if wifi.radio.connected:
        return True
    if time.monotonic() < next_wifi_try:
        return False
    next_wifi_try = time.monotonic() + 30
    try:
        wifi.radio.connect(os.getenv("CIRCUITPY_WIFI_SSID"), os.getenv("CIRCUITPY_WIFI_PASSWORD"))
    except Exception as e:  # noqa: BLE001
        print("wifi:", e)
    return wifi.radio.connected


def pushall():
    mqtt.publish(
        f"device/{SERIAL}/request",
        json.dumps({"pushing": {"sequence_id": "0", "command": "pushall"}}),
    )


def mqtt_connect():
    global mqtt_ok, last_error, lost_at
    try:
        mqtt.connect()
        mqtt.subscribe(f"device/{SERIAL}/report")
        pushall()
        mqtt_ok = True
        last_error = ""
        lost_at = None
        print("mqtt: connected to", PRINTER_IP)
    except Exception as e:  # noqa: BLE001
        last_error = str(e) or type(e).__name__
        print("mqtt connect:", repr(e))
        mqtt_drop()


def mqtt_drop():
    global mqtt_ok, lost_at
    mqtt_ok = False
    if lost_at is None:
        lost_at = time.monotonic()
    try:
        mqtt.disconnect()
    except Exception:  # noqa: BLE001
        pass


def sync_clock():
    global clock_ok
    try:
        rtc.RTC().datetime = ntp.datetime
        clock_ok = True
        print("ntp: synced", clock())
    except Exception as e:  # noqa: BLE001
        print("ntp:", e)


# ---------------------------------------------------------------- main loop

boot = time.monotonic()
next_mqtt_try = 0
next_ntp = 0
last_pushall = 0
shown = None
shown_header = None
shown_night = False  # ...in white on black
shown_idle = False  # the panel is showing one of the idle cards
idle_since = None  # when FINISH/FAILED was first reported
last_refresh = -REFRESH_SECONDS
partials = 0
page, paged = 0, False  # text too long for its spot is shown a part per refresh

print("demo mode" if DEMO else f"monitoring {SERIAL} at {PRINTER_IP}")

while True:
    now = time.monotonic()
    online = ensure_wifi()

    if online and now >= next_ntp:
        sync_clock()
        next_ntp = now + (12 * 3600 if clock_ok else 600)

    if DEMO:
        view = demo_view()
        time.sleep(1)
    else:
        if online and not mqtt_ok and now >= next_mqtt_try:
            mqtt_connect()
            next_mqtt_try = now + 5
        if mqtt_ok:
            try:
                mqtt.loop(timeout=1)
                if want_pushall and now - last_pushall > 10:
                    pushall()
                    want_pushall = False
                    last_pushall = now
            except Exception as e:  # noqa: BLE001
                last_error = str(e) or type(e).__name__
                print("mqtt loop:", repr(e))
                mqtt_drop()
        else:
            time.sleep(1)

        # brief drops (the printer goes quiet while it downloads a job) keep the
        # last known state on screen instead of flashing "Offline"
        recent = lost_at is None or now - lost_at < OFFLINE_GRACE
        if got_report and (mqtt_ok or recent):
            gs = state.get("gcode_state") or "IDLE"
            if gs in ACTIVE:
                idle_since = None  # a print (re)started: forget the last result's timer
                idle = False
            elif gs in ("FINISH", "FAILED"):
                if idle_since is None:
                    idle_since = now  # keep the result up a while before the idle cards
                idle = now - idle_since >= RESULT_KEEP
            else:
                idle = True
            if idle:
                slot = int(now // IDLE_ROTATE)
                view = idle_view(state, IDLE_CARDS[slot % len(IDLE_CARDS)], slot // len(IDLE_CARDS))
            else:
                view = printer_view(state)
        elif now - boot < 45 and not got_report:
            continue  # give the first connection a chance before showing "Offline"
        elif not online:
            view = offline_view("No Wi-Fi", [os.getenv("CIRCUITPY_WIFI_SSID") or ""])
        else:
            view = offline_view("Offline", ["Can't reach printer", PRINTER_IP, last_error])

    if paged and now - last_refresh >= REFRESH_SECONDS:
        page += 1
    view["page"] = page
    sig = signature(view) + ((page,) if paged else ())
    # a print starting (or the connection dropping) while the idle cards are up
    # redraws at once instead of waiting out the refresh gap
    urgent = shown_idle and view.get("mode") != "idle"
    if sig != shown and (urgent or now - last_refresh >= REFRESH_SECONDS):
        if shown is None:
            full = True
        elif view.get("mode") == "idle" and shown_idle:
            # night falling (or lifting) flips every pixel, which needs a full refresh
            full = view["night"] != shown_night or partials >= FULL_EVERY  # card swaps stay flash-free; ghosting clears on schedule
        else:
            full = view["header"] != shown_header or partials >= FULL_EVERY
        started = time.monotonic()
        paged = show(view, full)
        partials = 0 if full else partials + 1
        shown, shown_header = sig, view["header"]
        shown_idle = view.get("mode") == "idle"
        shown_night = view.get("night")
        last_refresh = time.monotonic()
        if DEMO:
            demo_index += 1
        print(
            "refresh:",
            "full" if full else "partial",
            f"{last_refresh - started:.1f}s",
            view["header"],
            view["big"],
        )
        gc.collect()
