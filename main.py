#!/usr/bin/env python3
"""The Cat Clearly Did Not Knock Over That Mug.

Draws one square picture with nothing but the Python standard library:
a small supersampling rasteriser (spans, ellipses, polygons, thick
strokes) paints a flat, warm illustration, then the frame is averaged
down to 1024x1024 and written as a PNG to /output/entry.png.
"""

import binascii
import math
import os
import struct
import zlib

SIZE = 1024          # final picture is SIZE x SIZE
SS = 3               # supersampling factor while painting
W = SIZE * SS


def mix(a, b, t):
    """Blend two RGB tuples, t=0 gives a, t=1 gives b."""
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


class Canvas:
    """RGB framebuffer kept as three planes of bytearray rows.

    Keeping the channels apart lets a translucent span be blended with a
    256-entry translation table per channel instead of a per-pixel loop.
    """

    def __init__(self):
        self.planes = [[bytearray(W) for _ in range(W)] for _ in range(3)]
        self._luts = {}

    def _lut(self, channel_value, alpha):
        key = (channel_value, alpha)
        table = self._luts.get(key)
        if table is None:
            keep = 255 - alpha
            table = bytes((channel_value * alpha + v * keep) // 255
                          for v in range(256))
            self._luts[key] = table
        return table

    def span(self, y, x0, x1, colour, alpha=255):
        """Fill one horizontal run on row y (canvas pixels)."""
        if y < 0 or y >= W:
            return
        x0 = max(0, int(round(x0)))
        x1 = min(W - 1, int(round(x1)))
        if x1 < x0:
            return
        n = x1 - x0 + 1
        for ch in range(3):
            row = self.planes[ch][y]
            if alpha >= 255:
                row[x0:x1 + 1] = bytes((colour[ch],)) * n
            elif alpha > 0:
                row[x0:x1 + 1] = bytes(row[x0:x1 + 1]).translate(
                    self._lut(colour[ch], alpha))

    def v_gradient(self, y_top, y_bottom, top, bottom):
        """Vertical colour gradient between two picture-space rows."""
        y0, y1 = int(y_top * SS), int(y_bottom * SS)
        for y in range(max(0, y0), min(W, y1)):
            t = (y - y0) / max(1, y1 - y0)
            self.span(y, 0, W - 1, mix(top, bottom, t))

    def ellipse(self, cx, cy, rx, ry, colour, alpha=255):
        """Filled axis-aligned ellipse, picture-space coordinates."""
        cx, cy, rx, ry = cx * SS, cy * SS, rx * SS, ry * SS
        for y in range(int(cy - ry), int(cy + ry) + 1):
            f = (y - cy) / ry
            if -1.0 <= f <= 1.0:
                dx = rx * math.sqrt(1.0 - f * f)
                self.span(y, cx - dx, cx + dx, colour, alpha)

    def polygon(self, points, colour, alpha=255):
        """Filled polygon via scanline edge intersections."""
        pts = [(x * SS, y * SS) for x, y in points]
        ys = [p[1] for p in pts]
        edges = list(zip(pts, pts[1:] + pts[:1]))
        for y in range(int(min(ys)), int(max(ys)) + 1):
            hits = []
            for (ax, ay), (bx, by) in edges:
                if ay == by:
                    continue
                if min(ay, by) <= y < max(ay, by):
                    hits.append(ax + (bx - ax) * (y - ay) / (by - ay))
            hits.sort()
            for i in range(0, len(hits) - 1, 2):
                self.span(y, hits[i], hits[i + 1], colour, alpha)

    def disc(self, cx, cy, r, colour, alpha=255):
        self.ellipse(cx, cy, r, r, colour, alpha)

    def stroke(self, points, width, colour, alpha=255, taper=False):
        """Thick polyline: stamp discs along every segment."""
        total = len(points)
        for i in range(total - 1):
            ax, ay = points[i]
            bx, by = points[i + 1]
            steps = max(2, int(math.hypot(bx - ax, by - ay) / 2.5))
            for s in range(steps + 1):
                t = s / steps
                w = width
                if taper:
                    w = width * (0.35 + 0.65 * (i + t) / max(1, total - 1))
                self.disc(ax + (bx - ax) * t, ay + (by - ay) * t,
                          w / 2.0, colour, alpha)

    def save_png(self, path):
        """Box-average down to SIZE x SIZE and write a PNG file."""
        rows = []
        for oy in range(SIZE):
            src = [self.planes[ch][oy * SS + k]
                   for ch in range(3) for k in range(SS)]
            line = bytearray(SIZE * 3)
            for ox in range(SIZE):
                base = ox * SS
                for ch in range(3):
                    acc = 0
                    for k in range(SS):
                        r = src[ch * SS + k]
                        acc += r[base] + r[base + 1] + r[base + 2]
                    line[ox * 3 + ch] = acc // (SS * SS)
            rows.append(b"\x00" + bytes(line))
        raw = zlib.compress(b"".join(rows), 9)

        def chunk(tag, data):
            return (struct.pack(">I", len(data)) + tag + data
                    + struct.pack(">I", binascii.crc32(tag + data)
                                  & 0xFFFFFFFF))

        png = (b"\x89PNG\r\n\x1a\n"
               + chunk(b"IHDR", struct.pack(">IIBBBBB", SIZE, SIZE,
                                            8, 2, 0, 0, 0))
               + chunk(b"IDAT", raw)
               + chunk(b"IEND", b""))
        with open(path, "wb") as fh:
            fh.write(png)


def bezier(p0, p1, p2, p3, steps=28):
    """Sample a cubic Bezier curve into a polyline."""
    pts = []
    for i in range(steps + 1):
        t = i / steps
        u = 1.0 - t
        pts.append((
            u**3 * p0[0] + 3 * u * u * t * p1[0]
            + 3 * u * t * t * p2[0] + t**3 * p3[0],
            u**3 * p0[1] + 3 * u * u * t * p1[1]
            + 3 * u * t * t * p2[1] + t**3 * p3[1]))
    return pts


def rotated(points, cx, cy, degrees):
    """Rotate picture-space points around a centre."""
    a = math.radians(degrees)
    ca, sa = math.cos(a), math.sin(a)
    return [(cx + (x - cx) * ca - (y - cy) * sa,
             cy + (x - cx) * sa + (y - cy) * ca) for x, y in points]


def ellipse_points(cx, cy, rx, ry, n=48):
    return [(cx + rx * math.cos(2 * math.pi * i / n),
             cy + ry * math.sin(2 * math.pi * i / n)) for i in range(n)]


# ---------------------------------------------------------------- palette
WALL_TOP = (250, 231, 199)
WALL_LOW = (240, 205, 158)
TABLE_TOP = (196, 138, 90)
TABLE_LOW = (146, 94, 56)
WOOD_LINE = (128, 80, 46)
FUR = (238, 154, 74)          # ginger coat
FUR_DARK = (205, 113, 45)     # tabby stripes
FUR_LIGHT = (255, 236, 205)   # cream muzzle, chest, paws
PINK = (244, 150, 150)
INK = (58, 38, 28)
MUG_RED = (196, 52, 48)
MUG_DARK = (150, 34, 34)
COFFEE = (74, 42, 24)
COFFEE_HI = (122, 78, 46)


def paint_room(cv):
    """Warm kitchen wall, wooden table, a shaft of window light."""
    cv.v_gradient(0, 648, WALL_TOP, WALL_LOW)
    cv.v_gradient(648, SIZE, TABLE_TOP, TABLE_LOW)
    # table front edge catching the light
    cv.polygon([(0, 648), (SIZE, 648), (SIZE, 664), (0, 664)],
               (222, 170, 116))
    # plank seams on the tabletop
    for y in (716, 792, 876, 962):
        cv.stroke([(0, y), (SIZE, y + 6)], 3, WOOD_LINE, alpha=70)
    # diagonal sunlight from an unseen window, top right
    cv.polygon([(560, 0), (1024, 0), (1024, 470), (760, 648), (430, 648)],
               (255, 246, 214), alpha=64)
    cv.ellipse(800, 760, 330, 120, (255, 240, 200), alpha=46)
    # little framed fish print on the wall, upper left
    cv.polygon([(84, 96), (300, 96), (300, 268), (84, 268)], (140, 96, 60))
    cv.polygon([(100, 112), (284, 112), (284, 252), (100, 252)],
               (252, 244, 226))
    cv.ellipse(178, 182, 58, 30, (120, 170, 190))
    cv.polygon([(228, 182), (268, 152), (268, 212)], (120, 170, 190))
    cv.disc(150, 172, 6, INK)
    # a round kitchen clock, upper right: it is always just-after
    cv.disc(872, 168, 84, (140, 96, 60))
    cv.disc(872, 168, 72, (252, 244, 226))
    for ang in range(0, 360, 30):
        a = math.radians(ang)
        cv.disc(872 + 58 * math.sin(a), 168 - 58 * math.cos(a), 5,
                (150, 110, 76))
    cv.stroke([(872, 168), (872, 118)], 9, INK)          # minute hand
    cv.stroke([(872, 168), (906, 188)], 11, INK)         # hour hand
    cv.disc(872, 168, 9, MUG_RED)


def paint_cat(cv):
    """One ginger cat, sitting very still, denying everything."""
    cx = 392                      # cat centre line
    # soft shadow pooling under the cat
    cv.ellipse(cx + 16, 918, 252, 44, (90, 52, 30), alpha=88)
    # haunches and pear-shaped body
    cv.ellipse(cx - 148, 812, 104, 128, FUR)
    cv.ellipse(cx + 148, 812, 104, 128, FUR)
    cv.ellipse(cx, 712, 196, 238, FUR)
    cv.ellipse(cx, 762, 118, 168, FUR_LIGHT)          # cream chest/belly
    # tail wrapped neatly around the front, cream tip by the paws:
    # the tidiest tail in the world, belonging to an innocent cat
    tail = (bezier((566, 806), (656, 856), (640, 944), (520, 962))
            + bezier((520, 962), (420, 976), (300, 962), (238, 916))[1:])
    cv.stroke(tail, 54, FUR)
    cv.stroke(tail[-8:], 50, FUR_LIGHT)
    for t in (0.10, 0.26, 0.44, 0.62):  # tabby bands across the tail
        i = int(t * (len(tail) - 1))
        x, y = tail[i]
        cv.stroke([(x - 4, y - 23), (x + 6, y + 23)], 13, FUR_DARK)
    # short tabby dashes low on each flank
    for sx, flip in ((cx - 172, 1), (cx + 172, -1)):
        for dy in (-52, 0, 52):
            cv.stroke([(sx, 706 + dy), (sx + 40 * flip, 720 + dy)],
                      13, FUR_DARK)
    # front legs planted neatly side by side, paws together
    for lx in (cx - 58, cx + 58):
        cv.stroke([(lx, 742), (lx, 884)], 66, FUR)
        cv.ellipse(lx, 902, 46, 30, FUR_LIGHT)
        for toe in (-16, 16):
            cv.stroke([(lx + toe, 886), (lx + toe, 906)], 5, FUR_DARK,
                       alpha=170)
    # ears, tall and alert, pink inside
    for ex, flip in ((cx - 128, -1), (cx + 128, 1)):
        cv.polygon([(ex - 66 * flip, 330), (ex + 30 * flip, 168),
                    (ex + 84 * flip, 322)], FUR)
        cv.polygon([(ex - 34 * flip, 316), (ex + 26 * flip, 212),
                    (ex + 56 * flip, 310)], PINK)
    # big round head with cheek fluff
    cv.ellipse(cx, 428, 202, 186, FUR)
    for fx, flip in ((cx - 188, -1), (cx + 188, 1)):
        cv.polygon([(fx, 478), (fx + 34 * flip, 514), (fx + 2 * flip, 526),
                    (fx + 28 * flip, 560), (fx - 8 * flip, 574)], FUR)
    # forehead tabby stripes, kept clear of the eyebrows
    for dx, tilt in ((-64, -14), (0, 0), (64, 14)):
        cv.stroke(bezier((cx + dx + tilt, 262), (cx + dx, 292),
                         (cx + dx, 312), (cx + dx - tilt // 2, 330)),
                  15, FUR_DARK)
    # cream muzzle
    cv.ellipse(cx, 540, 104, 72, FUR_LIGHT)
    # blush: the faintest hint of a conscience
    cv.ellipse(cx - 138, 522, 40, 24, PINK, alpha=110)
    cv.ellipse(cx + 138, 522, 40, 24, PINK, alpha=110)
    # enormous innocent eyes, pupils wide, locked on the viewer
    for ex in (cx - 82, cx + 82):
        cv.ellipse(ex, 438, 56, 68, (255, 252, 246))
        cv.ellipse(ex, 442, 40, 52, (96, 160, 92))     # green iris
        cv.ellipse(ex, 446, 27, 38, (30, 24, 20))      # dilated pupil
        cv.disc(ex - 13, 418, 12, (255, 255, 255))      # catchlights
        cv.disc(ex + 15, 462, 6, (255, 255, 255))
        # raised eyebrow arc, pure "who, me?"
        cv.stroke(bezier((ex - 46, 356), (ex - 18, 332),
                         (ex + 22, 332), (ex + 48, 354)), 11, FUR_DARK)
    # tiny pink nose and a very small, very calm mouth
    cv.polygon([(cx - 20, 516), (cx + 20, 516), (cx, 540)], (232, 110, 120))
    cv.stroke(bezier((cx, 540), (cx - 4, 556), (cx - 22, 562),
                     (cx - 34, 552)), 7, INK)
    cv.stroke(bezier((cx, 540), (cx + 4, 556), (cx + 22, 562),
                     (cx + 34, 552)), 7, INK)
    # whiskers, fanned and unbothered
    for side in (-1, 1):
        for dy, lift in ((-16, -26), (4, -4), (24, 20)):
            cv.stroke(bezier((cx + 62 * side, 532 + dy),
                             (cx + 140 * side, 528 + dy + lift // 2),
                             (cx + 196 * side, 524 + dy + lift),
                             (cx + 238 * side, 520 + dy + lift)),
                      5, (255, 250, 240), alpha=220)


def paint_mug_and_spill(cv):
    """The evidence: a toppled red mug and its escaping coffee."""
    # glossy puddle spreading toward the viewer
    blob = []
    for i in range(64):
        a = 2 * math.pi * i / 64
        r = 1.0 + 0.16 * math.sin(3 * a + 0.7) + 0.10 * math.sin(5 * a)
        blob.append((812 + 196 * r * math.cos(a),
                     902 + 74 * r * math.sin(a)))
    cv.polygon(blob, COFFEE)
    cv.ellipse(770, 884, 128, 34, COFFEE_HI, alpha=120)   # sheen
    cv.ellipse(872, 922, 66, 18, COFFEE_HI, alpha=90)
    # stray droplets and one drip trail back toward the cat
    for dx, dy, r in ((618, 934, 13), (566, 952, 9), (668, 962, 8),
                      (972, 856, 11), (1000, 902, 8), (636, 884, 7)):
        cv.disc(dx, dy, r, COFFEE)
    cv.stroke(bezier((700, 896), (650, 908), (612, 922), (584, 940)),
              9, COFFEE, alpha=200)
    # shadow under the mug
    cv.ellipse(798, 856, 150, 30, (90, 52, 30), alpha=88)
    # mug lying on its side, mouth tipped toward the puddle
    mx, my, tilt = 788, 768, 108
    body = [(mx - 86, my - 104), (mx + 86, my - 104),
            (mx + 78, my + 104), (mx - 78, my + 104)]
    cv.polygon(rotated(body, mx, my, tilt), MUG_RED)
    # handle, looped up off the table
    handle = bezier((mx - 84, my - 58), (mx - 178, my - 44),
                    (mx - 178, my + 52), (mx - 80, my + 62))
    cv.stroke(rotated(handle, mx, my, tilt), 30, MUG_DARK)
    cv.stroke(rotated(handle, mx, my, tilt), 19, MUG_RED)
    # pale band and a highlight running down the glaze
    band = [(mx - 84, my + 44), (mx + 82, my + 44),
            (mx + 80, my + 78), (mx - 80, my + 78)]
    cv.polygon(rotated(band, mx, my, tilt), (252, 240, 222))
    shine = [(mx - 58, my - 92), (mx - 30, my - 92),
             (mx - 34, my + 92), (mx - 60, my + 92)]
    cv.polygon(rotated(shine, mx, my, tilt), (255, 255, 255), alpha=70)
    # the open mouth, dark coffee still clinging inside the rim
    rim = ellipse_points(mx, my - 104, 86, 30)
    cv.polygon(rotated(rim, mx, my, tilt), (252, 240, 222))
    inner = ellipse_points(mx, my - 104, 70, 21)
    cv.polygon(rotated(inner, mx, my, tilt), COFFEE)
    lip = ellipse_points(mx - 18, my - 110, 34, 9)
    cv.polygon(rotated(lip, mx, my, tilt), COFFEE_HI, alpha=160)
    # coffee still escaping: a glossy tongue from rim to puddle,
    # plus splash droplets frozen mid-air
    cv.stroke(bezier((906, 836), (922, 868), (916, 892), (896, 908)),
              20, COFFEE)
    cv.disc(688, 838, 8, COFFEE)
    cv.disc(660, 806, 6, COFFEE)
    cv.disc(716, 800, 5, COFFEE)
    # steam curling up from the warm spill, as if nothing happened
    for sx, phase in ((668, 0.0), (952, 1.6)):
        pts = [(sx + 22 * math.sin(phase + t * 4.4), 884 - t * 190)
               for t in (i / 26 for i in range(27))]
        cv.stroke(pts, 10, (255, 252, 246), alpha=85, taper=True)


def main():
    cv = Canvas()
    paint_room(cv)
    paint_mug_and_spill(cv)
    paint_cat(cv)
    out = "/output/entry.png"
    try:
        os.makedirs("/output", exist_ok=True)
    except OSError:
        out = "entry.png"
    cv.save_png(out)
    print("wrote", out)


if __name__ == "__main__":
    main()
