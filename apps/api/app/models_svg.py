"""Standard-specific visual models for DI and review packets.

Each benchmark gets the picture teachers use to teach it:
  time        -> analog clock, elapsed-time number line
  fractions   -> fraction circles, fraction bars (strips), fraction number lines
  area        -> unit-square grids (incl. composite figures), area model
  perimeter   -> labeled rectangles / polygons
  measurement -> ruler, beaker (liquid volume), thermometer
  geometry    -> points, lines, segments, rays, intersecting / perpendicular /
                 parallel lines (MA.3.GR.1.1); quadrilaterals & shapes; symmetry
  data        -> bar graphs, picture graphs, line plots, tally charts

Every drawing takes the problem's spec dict and `reveal`: reveal=True is a
worked example (labels / answers shown); reveal=False is a practice picture that
still shows what the student must read (the clock's hands, the shaded parts) but
never writes the answer.
"""
from __future__ import annotations

import html
import math
import re

INK = "#26302A"
MUTED = "#6B7A6E"
BRAND = "#4E7C2F"
FILL = "#BFE3A0"
FILL2 = "#F9D79B"
LINE = "#B9C2AE"
RED = "#C0392B"
FONT = 'font-family="Atkinson Hyperlegible, sans-serif"'
BFONT = 'font-family="Baloo 2, sans-serif" font-weight="800"'

# Models whose picture IS the question (read the clock, name the fraction, find
# the area, name the line…). They are drawn on every problem, at every grade.
PICTURE_MODELS = {
    "clock", "elapsed_time", "fraction_circle", "fraction_bar", "fraction_line",
    "area_grid", "area_model", "perimeter", "ruler", "beaker", "thermometer",
    "lines", "shape", "bar_graph", "picture_graph", "line_plot", "tally",
}


def _esc(s) -> str:
    return html.escape("" if s is None else str(s))


def _num(v, default=0.0) -> float:
    try:
        return float(v)
    except Exception:
        return default


def _int(v, default=0) -> int:
    try:
        return int(round(float(v)))
    except Exception:
        return default


def _text(spec: dict) -> str:
    return " ".join(str(spec.get(k, "")) for k in ("statement", "problem", "text"))


def _svg(w, h, label, body) -> str:
    return (f'<svg width="100%" viewBox="0 0 {w:.0f} {h:.0f}" style="max-width:{w:.0f}px" '
            f'preserveAspectRatio="xMinYMin meet" role="img" aria-label="{_esc(label)}">'
            f'{"".join(body)}</svg>')


def _t(x, y, s, size=13, anchor="middle", fill=INK, bold=False, extra="") -> str:
    font = BFONT if bold else FONT
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" text-anchor="{anchor}" '
            f'fill="{fill}" {font} {extra}>{_esc(s)}</text>')


# ── Time ─────────────────────────────────────────────────────────────────────

_TIME_RE = re.compile(r"\b(\d{1,2}):(\d{2})\b")


def _parse_time(v) -> tuple | None:
    m = _TIME_RE.search(str(v or ""))
    if not m:
        return None
    return int(m.group(1)) % 24, int(m.group(2)) % 60


def _clock_time(spec: dict) -> tuple | None:
    if spec.get("hour") is not None:
        return _int(spec.get("hour")) % 24, _int(spec.get("minute"), 0) % 60
    for k in ("time", "start"):
        t = _parse_time(spec.get(k))
        if t:
            return t
    return _parse_time(_text(spec))


def clock(spec: dict, reveal: bool = True) -> str:
    """Analog clock face: 12 numbers, 60 minute ticks, hour + minute hands.
    `blank` draws no hands (the student draws them). Under the clock, a digital
    box shows the time on worked examples and is left blank on practice."""
    t = _clock_time(spec)
    blank = bool(spec.get("blank")) or t is None
    h, m = t if t else (12, 0)
    S, cx, cy, R = 210, 105, 105, 92
    b = [f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="#fff" stroke="{INK}" stroke-width="4"/>']
    for k in range(60):
        a = math.radians(k * 6 - 90)
        r1 = R - (11 if k % 5 == 0 else 6)
        b.append(f'<line x1="{cx + r1 * math.cos(a):.1f}" y1="{cy + r1 * math.sin(a):.1f}" '
                 f'x2="{cx + (R - 2) * math.cos(a):.1f}" y2="{cy + (R - 2) * math.sin(a):.1f}" '
                 f'stroke="{INK}" stroke-width="{2.4 if k % 5 == 0 else 1}"/>')
    for n in range(1, 13):
        a = math.radians(n * 30 - 90)
        b.append(_t(cx + (R - 25) * math.cos(a), cy + (R - 25) * math.sin(a) + 6, n,
                    size=18, bold=True))
    if not blank:
        ha = math.radians(((h % 12) + m / 60) * 30 - 90)
        ma = math.radians(m * 6 - 90)
        b.append(f'<line x1="{cx}" y1="{cy}" x2="{cx + R * .5 * math.cos(ha):.1f}" '
                 f'y2="{cy + R * .5 * math.sin(ha):.1f}" stroke="{INK}" stroke-width="7" '
                 f'stroke-linecap="round"/>')
        b.append(f'<line x1="{cx}" y1="{cy}" x2="{cx + R * .78 * math.cos(ma):.1f}" '
                 f'y2="{cy + R * .78 * math.sin(ma):.1f}" stroke="{BRAND}" stroke-width="4" '
                 f'stroke-linecap="round"/>')
    b.append(f'<circle cx="{cx}" cy="{cy}" r="6" fill="{INK}"/>')
    # Digital readout box.
    ap = spec.get("ampm") or ""
    shown = f"{(h % 12) or 12}:{m:02d}{(' ' + str(ap)) if ap else ''}" if (reveal and t) else ""
    b.append(f'<rect x="{cx - 52}" y="{S + 4}" width="104" height="38" rx="8" fill="#fff" '
             f'stroke="{LINE}" stroke-width="2"/>')
    b.append(_t(cx, S + 31, shown if shown else "___ : ___", size=22 if shown else 18,
                bold=bool(shown), fill=INK if shown else MUTED))
    return _svg(S, S + 48, f"clock showing {shown or 'a time'}", b)


def _fmt_time(mins: int) -> str:
    h, m = divmod(mins % (24 * 60), 60)
    return f"{(h % 12) or 12}:{m:02d}"


def elapsed_time(spec: dict, reveal: bool = True) -> str:
    """Open number line for elapsed time: jump to the next hour, whole hours,
    then the leftover minutes. `ask` = end | elapsed | start hides that part on
    practice."""
    st = _parse_time(spec.get("start"))
    en = _parse_time(spec.get("end"))
    if st is None:
        times = _TIME_RE.findall(_text(spec))
        if times:
            st = (int(times[0][0]), int(times[0][1]))
            if len(times) > 1 and en is None:
                en = (int(times[1][0]), int(times[1][1]))
    if st is None:
        return ""
    s = st[0] * 60 + st[1]
    if en is not None:
        e = en[0] * 60 + en[1]
        if e <= s:
            e += 12 * 60
    else:
        e = s + max(1, _int(spec.get("minutes"), 60))
    ask = str(spec.get("ask") or "elapsed")
    # Jumps: to the next hour, whole hours, leftover minutes.
    jumps, cur = [], s
    if cur % 60 and (cur // 60 + 1) * 60 <= e:
        nxt = (cur // 60 + 1) * 60
        jumps.append((cur, nxt))
        cur = nxt
    while cur + 60 <= e:
        jumps.append((cur, cur + 60))
        cur += 60
    if cur < e:
        jumps.append((cur, e))
    W, x0, x1, y = 460, 24, 436, 96
    total = max(1, e - s)
    px = lambda v: x0 + (x1 - x0) * (v - s) / total
    b = [f'<line x1="{x0}" y1="{y}" x2="{x1}" y2="{y}" stroke="{INK}" stroke-width="2.5"/>']
    hide_jumps = (not reveal) and ask == "elapsed"
    for a, c in jumps:
        xa, xc = px(a), px(c)
        mid = (xa + xc) / 2
        hgt = max(22, min(52, (xc - xa) * .45))
        b.append(f'<path d="M{xa:.1f},{y} Q{mid:.1f},{y - hgt * 2:.1f} {xc:.1f},{y}" '
                 f'fill="none" stroke="{BRAND}" stroke-width="2.2"/>')
        d = c - a
        lbl = "?" if hide_jumps else ("+1 hr" if d == 60 else f"+{d} min")
        b.append(_t(mid, y - hgt - 4, lbl, size=12, bold=True, fill=BRAND))
    marks = sorted({s, e, *[a for a, _ in jumps]})
    for v in marks:
        X = px(v)
        b.append(f'<line x1="{X:.1f}" y1="{y - 7}" x2="{X:.1f}" y2="{y + 7}" stroke="{INK}" stroke-width="2"/>')
        lbl = _fmt_time(v)
        if not reveal and ((v == e and ask == "end") or (v == s and ask == "start")):
            lbl = "?"
        elif not reveal and v not in (s, e):
            lbl = ""
        b.append(_t(X, y + 24, lbl, size=13, bold=v in (s, e)))
    if reveal:
        el = e - s
        b.append(_t(W / 2, y + 48, f"Elapsed time: {el // 60} hr {el % 60} min" if el >= 60
                    else f"Elapsed time: {el} min", size=13, bold=True, fill=BRAND))
    return _svg(W, y + 56, "elapsed time number line", b)


# ── Fractions ────────────────────────────────────────────────────────────────

_FRAC_RE = re.compile(r"\b(\d{1,2})\s*/\s*(\d{1,2})\b")


def _frac(spec: dict) -> tuple | None:
    if spec.get("den") is not None:
        return _int(spec.get("num"), 0), max(1, _int(spec.get("den"), 1))
    m = _FRAC_RE.search(str(spec.get("fraction") or "")) or _FRAC_RE.search(_text(spec))
    if m:
        return int(m.group(1)), max(1, int(m.group(2)))
    return None


def fraction_circle(spec: dict, reveal: bool = True) -> str:
    """Circles cut into `den` equal slices with `num` shaded (more than one whole
    draws extra circles). `blank` = no shading (the student shades)."""
    f = _frac(spec)
    if not f:
        return ""
    n, d = f
    d = max(1, min(12, d))
    wholes = max(1, min(3, math.ceil(max(n, 1) / d)))
    R, gap = 52, 18
    W = wholes * (2 * R + gap) + 6
    b = []
    left = 0 if spec.get("blank") else n
    for w in range(wholes):
        cx, cy = 4 + R + w * (2 * R + gap), R + 6
        for k in range(d):
            a0 = math.radians(k * 360 / d - 90)
            a1 = math.radians((k + 1) * 360 / d - 90)
            shaded = left > 0
            left -= 1
            if d == 1:
                b.append(f'<circle cx="{cx}" cy="{cy}" r="{R}" fill="{FILL if shaded else "#fff"}" '
                         f'stroke="{INK}" stroke-width="2.2"/>')
                continue
            large = 1 if (a1 - a0) > math.pi else 0
            b.append(f'<path d="M{cx},{cy} L{cx + R * math.cos(a0):.2f},{cy + R * math.sin(a0):.2f} '
                     f'A{R},{R} 0 {large} 1 {cx + R * math.cos(a1):.2f},{cy + R * math.sin(a1):.2f} Z" '
                     f'fill="{FILL if shaded else "#fff"}" stroke="{INK}" stroke-width="2"/>')
    if reveal:
        b.append(_t(W / 2, 2 * R + 34, f"{n}/{d} shaded", size=15, bold=True, fill=BRAND))
    return _svg(W, 2 * R + (42 if reveal else 14), f"fraction circle {n}/{d}", b)


def fraction_bar(spec: dict, reveal: bool = True) -> str:
    """Fraction strips: one bar per fraction, all the SAME length so they can be
    compared / shown equivalent. `bars` = [[num, den], …]; else num/den."""
    bars = spec.get("bars")
    if not isinstance(bars, list) or not bars:
        f = _frac(spec)
        if not f:
            return ""
        n, d = f
        # Over one whole: extra bars for the extra wholes.
        if n > d:
            bars = []
            while n > 0:
                bars.append([min(n, d), d])
                n -= d
        else:
            bars = [[n, d]]
    bars = [[_int(x[0]), max(1, min(12, _int(x[1], 1)))] for x in bars[:4]
            if isinstance(x, (list, tuple)) and len(x) >= 2]
    if not bars:
        return ""
    W, x0, bw, bh, gap = 440, 64, 360, 40, 16
    b = []
    for i, (n, d) in enumerate(bars):
        y = 6 + i * (bh + gap)
        cw = bw / d
        for k in range(d):
            shaded = (k < n) and not spec.get("blank")
            b.append(f'<rect x="{x0 + k * cw:.1f}" y="{y}" width="{cw:.1f}" height="{bh}" '
                     f'fill="{(FILL if i % 2 == 0 else FILL2) if shaded else "#fff"}" '
                     f'stroke="{INK}" stroke-width="2"/>')
            if reveal or spec.get("label_parts"):
                b.append(_t(x0 + (k + .5) * cw, y + bh / 2 + 5, f"1/{d}", size=12 if d <= 8 else 10))
        b.append(_t(x0 - 10, y + bh / 2 + 6, f"{n}/{d}" if reveal else "", size=15,
                    anchor="end", bold=True, fill=BRAND))
    H = 6 + len(bars) * (bh + gap)
    return _svg(W, H, "fraction bars", b)


def fraction_line(spec: dict, reveal: bool = True) -> str:
    """Number line from 0 to `max` (1 or 2…) cut into `den` equal parts per whole.
    Worked: every tick is labeled. Practice: only whole numbers are labeled; a
    point marked by the problem shows '?' (name it), or no point (`plot`)."""
    pts = spec.get("points")
    f = _frac(spec)
    d = _int(spec.get("den"), 0) or (f[1] if f else 0)
    if isinstance(pts, list) and pts and not d:
        d = _int(pts[0][1], 4)
    d = max(2, min(12, d or 4))
    if not isinstance(pts, list) or not pts:
        pts = [[f[0], f[1]]] if f else []
    mx = max(1, min(3, _int(spec.get("max"), 0) or max([1] + [math.ceil(_num(p[0]) / max(1, _num(p[1], 1))) for p in pts])))
    W, x0, x1, y = 460, 24, 436, 46
    steps = mx * d
    px = lambda k: x0 + (x1 - x0) * k / steps
    b = [f'<line x1="{x0}" y1="{y}" x2="{x1}" y2="{y}" stroke="{INK}" stroke-width="2.5"/>']
    for k in range(steps + 1):
        whole = k % d == 0
        b.append(f'<line x1="{px(k):.1f}" y1="{y - (12 if whole else 8)}" x2="{px(k):.1f}" '
                 f'y2="{y + (12 if whole else 8)}" stroke="{INK}" stroke-width="{2.5 if whole else 1.6}"/>')
        if whole:
            b.append(_t(px(k), y + 30, k // d, size=15, bold=True))
        elif reveal:
            b.append(_t(px(k), y + 30, f"{k}/{d}", size=12))
    if not spec.get("plot") or reveal:
        letters = "ABCD"
        for i, p in enumerate(pts[:4]):
            pn, pd = _int(p[0]), max(1, _int(p[1], d))
            k = pn * d / pd
            X = px(k)
            b.append(f'<circle cx="{X:.1f}" cy="{y}" r="7" fill="#F4B6AC" stroke="{RED}" stroke-width="2"/>')
            lbl = f"{pn}/{pd}" if reveal else (letters[i] if len(pts) > 1 else "?")
            b.append(_t(X, y - 16, lbl, size=13, bold=True, fill=RED))
    return _svg(W, y + 40, f"fraction number line 0 to {mx} in {d} parts", b)


# ── Area & perimeter ─────────────────────────────────────────────────────────

_DIM_RE = re.compile(r"(\d+)\s*(?:units?|feet|foot|ft|inches|in|cm|meters?|m|yards?|yd)?\s*(?:by|x|×)\s*(\d+)", re.I)


def _dims(spec: dict) -> tuple | None:
    r = spec.get("rows", spec.get("width"))
    c = spec.get("cols", spec.get("length"))
    if r is not None and c is not None:
        return _int(r, 1), _int(c, 1)
    m = _DIM_RE.search(_text(spec))
    if m:
        return int(m.group(1)), int(m.group(2))
    return None


def area_grid(spec: dict, reveal: bool = True) -> str:
    """Rectangle (or composite figure, `rects` = [[rows, cols], …] side by side
    on one base line) covered with unit squares. Worked: side lengths + area.
    Practice: the squares are there to count; no labels unless `labels`."""
    rects = spec.get("rects")
    if not isinstance(rects, list) or not rects:
        d = _dims(spec)
        if not d:
            return ""
        rects = [list(d)]
    rects = [[max(1, min(12, _int(r[0], 1))), max(1, min(12, _int(r[1], 1)))]
             for r in rects[:3] if isinstance(r, (list, tuple)) and len(r) >= 2]
    if not rects:
        return ""
    total_cols = sum(c for _, c in rects)
    max_rows = max(r for r, _ in rects)
    u = max(16, min(32, int(320 / max(total_cols, max_rows))))
    x0, top = 52, 26
    W = x0 + total_cols * u + 30
    H = top + max_rows * u + 34
    b = []
    labels = reveal or spec.get("labels")
    unit = str(spec.get("unit") or "")
    colors = [FILL, FILL2, "#CFE0F4"]
    x = x0
    area = 0
    for i, (r, c) in enumerate(rects):
        y = top + (max_rows - r) * u
        area += r * c
        for rr in range(r):
            for cc in range(c):
                b.append(f'<rect x="{x + cc * u}" y="{y + rr * u}" width="{u}" height="{u}" '
                         f'fill="{colors[i % 3]}" stroke="{BRAND}" stroke-width="1.2"/>')
        b.append(f'<rect x="{x}" y="{y}" width="{c * u}" height="{r * u}" fill="none" '
                 f'stroke="{INK}" stroke-width="2.5"/>')
        if labels:
            b.append(_t(x + c * u / 2, y - 7, f"{c} {unit}".strip(), size=13, bold=True))
            b.append(_t(x - 6 if i == 0 else x + c * u + 4, y + r * u / 2 + 5, f"{r} {unit}".strip(),
                        size=13, bold=True, anchor="end" if i == 0 else "start"))
        x += c * u
    if reveal:
        b.append(_t(W / 2, H - 6, f"Area = {area} square {unit or 'units'}", size=14, bold=True, fill=BRAND))
    return _svg(W + 20, H, "area grid of unit squares", b)


def area_model(spec: dict, reveal: bool = True) -> str:
    """Area model for multiplication / the distributive property: a rectangle
    `rows` tall split into `parts` widths (e.g. 4 × (5 + 2))."""
    rows = _int(spec.get("rows"), 0)
    parts = spec.get("parts")
    if not rows or not isinstance(parts, list) or not parts:
        d = _dims(spec)
        if not d:
            return ""
        rows, parts = d[0], [d[1]]
    parts = [max(1, _int(p, 1)) for p in parts[:3]]
    total = sum(parts)
    W, x0, top, bw, bh = 420, 40, 26, 340, 110
    b = []
    x = x0
    colors = [FILL, FILL2, "#CFE0F4"]
    for i, p in enumerate(parts):
        w = bw * p / total
        b.append(f'<rect x="{x:.1f}" y="{top}" width="{w:.1f}" height="{bh}" fill="{colors[i % 3]}" '
                 f'stroke="{INK}" stroke-width="2.2"/>')
        b.append(_t(x + w / 2, top - 8, p, size=15, bold=True))
        inner = f"{rows} × {p} = {rows * p}" if reveal else f"{rows} × {p}"
        b.append(_t(x + w / 2, top + bh / 2 + 5, inner, size=14 if w > 90 else 11, bold=True))
        x += w
    b.append(_t(x0 - 8, top + bh / 2 + 6, rows, size=15, bold=True, anchor="end"))
    if reveal:
        b.append(_t(W / 2, top + bh + 26, f"{rows} × {total} = {rows * total}", size=15, bold=True, fill=BRAND))
    return _svg(W, top + bh + (34 if reveal else 8), "area model", b)


def perimeter(spec: dict, reveal: bool = True) -> str:
    """A rectangle (`length`, `width`) or polygon (`sides` list) with every side
    labeled. `unknown` (a side index, or "length"/"width") shows '?'. Worked
    examples add 'P = a + b + … = total'."""
    unit = str(spec.get("unit") or "")
    unknown = spec.get("unknown")
    sides = spec.get("sides")
    b = []
    if isinstance(sides, list) and len(sides) >= 3 and not (len(sides) == 4 and spec.get("rectangle")):
        vals = [_int(s) for s in sides[:8]]
        n = len(vals)
        R, cx, cy = 82, 150, 110
        pts = [(cx + R * math.cos(math.radians(-90 + k * 360 / n)),
                cy + R * math.sin(math.radians(-90 + k * 360 / n))) for k in range(n)]
        b.append('<polygon points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) +
                 f'" fill="{FILL}" fill-opacity=".45" stroke="{INK}" stroke-width="2.5"/>')
        for k in range(n):
            (xa, ya), (xb, yb) = pts[k], pts[(k + 1) % n]
            mx, my = (xa + xb) / 2, (ya + yb) / 2
            ox, oy = mx - cx, my - cy
            L = math.hypot(ox, oy) or 1
            lx, ly = mx + ox / L * 20, my + oy / L * 20 + 5
            hide = (unknown is not None and str(unknown) == str(k))
            b.append(_t(lx, ly, "?" if hide and not reveal else f"{vals[k]} {unit}".strip(), size=13, bold=True,
                        fill=RED if hide else INK))
        total = sum(vals)
        if reveal:
            b.append(_t(150, 226, f"P = {' + '.join(map(str, vals))} = {total} {unit}".strip(),
                        size=13, bold=True, fill=BRAND))
        return _svg(300, 234 if reveal else 210, "polygon with labeled sides", b)
    L_, Wd = _int(spec.get("length"), 0), _int(spec.get("width"), 0)
    if isinstance(sides, list) and len(sides) == 4:
        L_, Wd = _int(sides[0]), _int(sides[1])
    if not (L_ and Wd):
        d = _dims(spec)
        if not d:
            return ""
        L_, Wd = d[1], d[0]
    scale = 220 / max(L_, Wd)
    w, h = max(60, L_ * scale), max(40, Wd * scale)
    x0, y0 = 50, 26
    b.append(f'<rect x="{x0}" y="{y0}" width="{w:.0f}" height="{h:.0f}" fill="{FILL}" fill-opacity=".45" '
             f'stroke="{INK}" stroke-width="2.5"/>')
    hl = str(unknown) == "length"
    hw = str(unknown) == "width"
    lt = "?" if hl and not reveal else f"{L_} {unit}".strip()
    wt = "?" if hw and not reveal else f"{Wd} {unit}".strip()
    b.append(_t(x0 + w / 2, y0 - 8, lt, size=14, bold=True, fill=RED if hl else INK))
    b.append(_t(x0 + w / 2, y0 + h + 20, lt, size=14, bold=True, fill=RED if hl else INK))
    b.append(_t(x0 - 8, y0 + h / 2 + 5, wt, size=14, bold=True, anchor="end", fill=RED if hw else INK))
    b.append(_t(x0 + w + 8, y0 + h / 2 + 5, wt, size=14, bold=True, anchor="start", fill=RED if hw else INK))
    H = y0 + h + 30
    if reveal:
        b.append(_t(x0 + w / 2, H + 12, f"P = {L_} + {Wd} + {L_} + {Wd} = {2 * (L_ + Wd)} {unit}".strip(),
                    size=13, bold=True, fill=BRAND))
        H += 22
    return _svg(x0 + w + 70, H, "rectangle with labeled sides", b)


# ── Measurement ──────────────────────────────────────────────────────────────

def ruler(spec: dict, reveal: bool = True) -> str:
    """A ruler (inches with half/quarter marks, or centimeters) with an object
    lined up from `start` (default 0) to start + `length`."""
    unit = str(spec.get("unit") or "in").lower()
    cm = unit.startswith("c")
    length = _num(spec.get("length", spec.get("value")), 0)
    if not length:
        m = re.search(r"(\d+(?:\.\d+)?|\d+\s+\d/\d)\s*(?:inch|in\b|cm|centimet)", _text(spec), re.I)
        if m:
            s = m.group(1)
            if " " in s:
                w_, fr = s.split()
                a, c = fr.split("/")
                length = int(w_) + int(a) / int(c)
            else:
                length = float(s)
    if not length:
        return ""
    start = _num(spec.get("start"), 0)
    top = max(4 if not cm else 6, math.ceil(start + length) + 1)
    top = min(15 if cm else 12, top)
    sub = 1 if cm else 4  # quarter-inch marks
    W, x0 = 470, 20
    u = (W - 40) / top
    y = 78
    b = [f'<rect x="{x0 - 8}" y="{y}" width="{top * u + 16:.0f}" height="46" rx="4" fill="#F7E6B5" stroke="#B48A2C" stroke-width="2"/>']
    for k in range(top * sub + 1):
        X = x0 + k * u / sub
        hh = 22 if k % sub == 0 else (15 if (not cm and k % 2 == 0) else 9)
        b.append(f'<line x1="{X:.1f}" y1="{y}" x2="{X:.1f}" y2="{y + hh}" stroke="{INK}" stroke-width="{1.8 if k % sub == 0 else 1}"/>')
        if k % sub == 0:
            b.append(_t(X, y + 38, k // sub, size=12, bold=True))
    b.append(_t(x0 - 4, y + 60, "centimeters" if cm else "inches", size=11, anchor="start", fill=MUTED))
    xa, xb = x0 + start * u, x0 + (start + length) * u
    obj = str(spec.get("object") or "")
    b.append(f'<rect x="{xa:.1f}" y="{y - 40}" width="{xb - xa:.1f}" height="24" rx="11" fill="#9FC7E8" stroke="#2E6E9E" stroke-width="2"/>')
    if obj:
        b.append(_t((xa + xb) / 2, y - 23, obj, size=12, bold=True))
    for X in (xa, xb):
        b.append(f'<line x1="{X:.1f}" y1="{y - 14}" x2="{X:.1f}" y2="{y}" stroke="#2E6E9E" stroke-width="1.5" stroke-dasharray="3 2"/>')
    if reveal:
        val = f"{length:g}"
        if not cm and length != int(length):
            whole, frac = int(length), length - int(length)
            q = {0.25: "1/4", 0.5: "1/2", 0.75: "3/4"}.get(round(frac, 2))
            if q:
                val = f"{whole} {q}" if whole else q
        b.append(_t(W / 2, y - 50, f"Length: {val} {'cm' if cm else 'inches'}", size=14, bold=True, fill=BRAND))
    return _svg(W, y + 66, "ruler measuring an object", b)


def beaker(spec: dict, reveal: bool = True) -> str:
    """A beaker with scale marks and liquid filled to `value` (mL by default)."""
    mx = max(10, _int(spec.get("max"), 0) or 500)
    v = _num(spec.get("value"), -1)
    if v < 0:
        nums = [int(n) for n in re.findall(r"\d+", _text(spec))]
        v = next((n for n in nums if n <= mx), -1)
    if v < 0:
        return ""
    step = _int(spec.get("step"), 0) or (mx // 10 if mx >= 10 else 1)
    unit = str(spec.get("unit") or "mL")
    W, H, x0, top, bw, bh = 230, 250, 60, 20, 110, 200
    b = [f'<path d="M{x0},{top} L{x0},{top + bh} Q{x0},{top + bh + 12} {x0 + 12},{top + bh + 12} '
         f'L{x0 + bw - 12},{top + bh + 12} Q{x0 + bw},{top + bh + 12} {x0 + bw},{top + bh} L{x0 + bw},{top}" '
         f'fill="#fff" stroke="{INK}" stroke-width="2.5"/>']
    ly = top + bh - bh * min(v, mx) / mx
    b.append(f'<rect x="{x0 + 2}" y="{ly:.1f}" width="{bw - 4}" height="{top + bh + 10 - ly:.1f}" '
             f'fill="#9FC7E8" fill-opacity=".85"/>')
    k = 0
    while k <= mx:
        Y = top + bh - bh * k / mx
        major = (k % (step * 2) == 0) or mx // step <= 6
        b.append(f'<line x1="{x0 + bw - (26 if major else 14)}" y1="{Y:.1f}" x2="{x0 + bw}" y2="{Y:.1f}" stroke="{INK}" stroke-width="{2 if major else 1}"/>')
        if major:
            b.append(_t(x0 + bw + 8, Y + 4, k, size=11, anchor="start"))
        k += step
    b.append(_t(x0 - 8, top + 10, unit, size=12, anchor="end", fill=MUTED, bold=True))
    if reveal:
        b.append(_t(x0 + bw / 2, top + bh + 34, f"{v:g} {unit}", size=15, bold=True, fill=BRAND))
    return _svg(W, H + (12 if reveal else 0), f"beaker scale to {mx} {unit}", b)


def thermometer(spec: dict, reveal: bool = True) -> str:
    """A thermometer (°F by default) from `min` to `max`, filled to `value`."""
    lo = _int(spec.get("min"), 0)
    hi = _int(spec.get("max"), 0) or 100
    v = _num(spec.get("value"), -999)
    if v == -999:
        nums = [int(n) for n in re.findall(r"-?\d+", _text(spec))]
        v = next((n for n in nums if lo <= n <= hi), -999)
    if v == -999 or hi <= lo:
        return ""
    unit = str(spec.get("unit") or "°F")
    x, top, h = 70, 16, 220
    b = [f'<rect x="{x}" y="{top}" width="24" height="{h}" rx="12" fill="#fff" stroke="{INK}" stroke-width="2.5"/>',
         f'<circle cx="{x + 12}" cy="{top + h + 12}" r="20" fill="{RED}" stroke="{INK}" stroke-width="2.5"/>']
    ly = top + h - h * (min(max(v, lo), hi) - lo) / (hi - lo)
    b.append(f'<rect x="{x + 6}" y="{ly:.1f}" width="12" height="{top + h + 8 - ly:.1f}" fill="{RED}"/>')
    span = hi - lo
    minor = 1 if span <= 20 else 2 if span <= 60 else 5 if span <= 150 else 10
    k = lo
    while k <= hi:
        Y = top + h - h * (k - lo) / span
        major = k % (minor * 5) == 0
        b.append(f'<line x1="{x + 24}" y1="{Y:.1f}" x2="{x + (40 if major else 32)}" y2="{Y:.1f}" stroke="{INK}" stroke-width="{1.8 if major else 1}"/>')
        if major:
            b.append(_t(x + 46, Y + 4, k, size=11, anchor="start"))
        k += minor
    b.append(_t(x - 8, top + 12, unit, size=12, anchor="end", fill=MUTED, bold=True))
    if reveal:
        b.append(_t(x + 12, top + h + 52, f"{v:g}{unit}", size=15, bold=True, fill=BRAND))
    return _svg(170, top + h + (60 if reveal else 36), "thermometer", b)


# ── Geometry ─────────────────────────────────────────────────────────────────

_LINE_KINDS = {
    "point": ("Point", "an exact location"),
    "line": ("Line", "straight, goes on forever both ways"),
    "line_segment": ("Line segment", "part of a line with 2 endpoints"),
    "ray": ("Ray", "1 endpoint, goes on forever one way"),
    "intersecting": ("Intersecting lines", "lines that cross"),
    "perpendicular": ("Perpendicular lines", "cross to make square corners"),
    "parallel": ("Parallel lines", "never cross, stay the same distance apart"),
}
_LINE_ALIASES = {"segment": "line_segment", "linesegment": "line_segment",
                 "line segment": "line_segment", "intersecting lines": "intersecting",
                 "perpendicular lines": "perpendicular", "parallel lines": "parallel"}


def _arrow(x, y, ang) -> str:
    a1, a2 = math.radians(ang + 150), math.radians(ang - 150)
    return (f'<path d="M{x + 11 * math.cos(a1):.1f},{y + 11 * math.sin(a1):.1f} L{x:.1f},{y:.1f} '
            f'L{x + 11 * math.cos(a2):.1f},{y + 11 * math.sin(a2):.1f}" fill="none" stroke="{INK}" '
            f'stroke-width="2.5" stroke-linejoin="round"/>')


def _dot(x, y, lbl=None) -> str:
    s = f'<circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="{INK}"/>'
    if lbl:
        s += _t(x, y - 10, lbl, size=13, bold=True)
    return s


def _line_figure(kind: str, ox: float, oy: float, w: float = 150) -> list:
    """Draw one figure in a w×70 cell at (ox, oy)."""
    cy = oy + 40
    xa, xb = ox + 14, ox + w - 14
    L = f'stroke="{INK}" stroke-width="2.5"'
    if kind == "point":
        return [_dot(ox + w / 2, cy, "A")]
    if kind == "line":
        return [f'<line x1="{xa}" y1="{cy}" x2="{xb}" y2="{cy}" {L}/>', _arrow(xa, cy, 180), _arrow(xb, cy, 0),
                _dot(ox + w * .35, cy, "A"), _dot(ox + w * .65, cy, "B")]
    if kind == "line_segment":
        return [f'<line x1="{xa + 6}" y1="{cy}" x2="{xb - 6}" y2="{cy}" {L}/>',
                _dot(xa + 6, cy, "A"), _dot(xb - 6, cy, "B")]
    if kind == "ray":
        return [f'<line x1="{xa + 6}" y1="{cy}" x2="{xb}" y2="{cy}" {L}/>', _arrow(xb, cy, 0),
                _dot(xa + 6, cy, "A"), _dot(ox + w * .6, cy, "B")]
    if kind == "intersecting":
        return [f'<line x1="{xa}" y1="{oy + 14}" x2="{xb}" y2="{oy + 66}" {L}/>',
                f'<line x1="{xa}" y1="{oy + 62}" x2="{xb}" y2="{oy + 22}" {L}/>',
                _arrow(xb, oy + 66, math.degrees(math.atan2(52, xb - xa))),
                _arrow(xa, oy + 14, math.degrees(math.atan2(-52, xa - xb))),
                _arrow(xb, oy + 22, math.degrees(math.atan2(-40, xb - xa))),
                _arrow(xa, oy + 62, math.degrees(math.atan2(40, xa - xb)))]
    if kind == "perpendicular":
        mx = ox + w / 2
        return [f'<line x1="{xa}" y1="{cy + 10}" x2="{xb}" y2="{cy + 10}" {L}/>',
                f'<line x1="{mx}" y1="{oy + 6}" x2="{mx}" y2="{cy + 30}" {L}/>',
                _arrow(xa, cy + 10, 180), _arrow(xb, cy + 10, 0), _arrow(mx, oy + 6, -90), _arrow(mx, cy + 30, 90),
                f'<path d="M{mx},{cy - 2} L{mx + 12},{cy - 2} L{mx + 12},{cy + 10}" fill="none" stroke="{RED}" stroke-width="2"/>']
    if kind == "parallel":
        return [f'<line x1="{xa}" y1="{oy + 22}" x2="{xb}" y2="{oy + 22}" {L}/>',
                f'<line x1="{xa}" y1="{oy + 56}" x2="{xb}" y2="{oy + 56}" {L}/>',
                _arrow(xa, oy + 22, 180), _arrow(xb, oy + 22, 0), _arrow(xa, oy + 56, 180), _arrow(xb, oy + 56, 0)]
    return []


def lines_chart(highlight: str = "") -> str:
    """Reference chart of every MA.3.GR.1.1 figure — picture, name, meaning."""
    kinds = list(_LINE_KINDS)
    cw, ch, cols = 210, 128, 3
    rows = math.ceil(len(kinds) / cols)
    b = []
    for i, k in enumerate(kinds):
        ox, oy = (i % cols) * cw + 4, (i // cols) * ch + 4
        hi = k == highlight
        b.append(f'<rect x="{ox}" y="{oy}" width="{cw - 8}" height="{ch - 8}" rx="10" '
                 f'fill="{"#EEF4E6" if hi else "#fff"}" stroke="{BRAND if hi else LINE}" stroke-width="{2.5 if hi else 1.5}"/>')
        b += _line_figure(k, ox + 25, oy + 4)
        name, mean = _LINE_KINDS[k]
        b.append(_t(ox + (cw - 8) / 2, oy + 96, name, size=14, bold=True))
        b.append(_t(ox + (cw - 8) / 2, oy + 112, mean, size=10.5, fill=MUTED))
    return _svg(cols * cw, rows * ch, "chart of points, lines, line segments, rays, intersecting, perpendicular and parallel lines", b)


def lines(spec: dict, reveal: bool = True) -> str:
    """One MA.3.GR.1.1 figure (`figure`). Worked: drawn with its name and
    meaning. Practice: the figure only — the student names it. `figure`="all"
    draws the full reference chart."""
    k = str(spec.get("figure") or spec.get("kind") or "").strip().lower()
    k = _LINE_ALIASES.get(k, k.replace(" ", "_"))
    if k in ("all", "chart", ""):
        return lines_chart()
    if k not in _LINE_KINDS:
        return ""
    b = _line_figure(k, 40, 0, 240)
    H = 90
    if reveal:
        name, mean = _LINE_KINDS[k]
        b.append(_t(160, 102, name, size=16, bold=True, fill=BRAND))
        b.append(_t(160, 120, mean, size=12, fill=MUTED))
        H = 128
    return _svg(320, H, _LINE_KINDS[k][0], b)


_SHAPES = {
    "square": ("Square", "4 equal sides, 4 right angles"),
    "rectangle": ("Rectangle", "opposite sides equal, 4 right angles"),
    "rhombus": ("Rhombus", "4 equal sides"),
    "parallelogram": ("Parallelogram", "2 pairs of parallel sides"),
    "trapezoid": ("Trapezoid", "at least 1 pair of parallel sides"),
    "triangle": ("Triangle", "3 sides, 3 vertices"),
    "pentagon": ("Pentagon", "5 sides, 5 vertices"),
    "hexagon": ("Hexagon", "6 sides, 6 vertices"),
    "octagon": ("Octagon", "8 sides, 8 vertices"),
    "circle": ("Circle", "round, no sides or vertices"),
    "semicircle": ("Semicircle", "half of a circle"),
}


def _tick(xa, ya, xb, yb, n=1) -> str:
    mx, my = (xa + xb) / 2, (ya + yb) / 2
    ang = math.atan2(yb - ya, xb - xa) + math.pi / 2
    out = []
    for i in range(n):
        off = (i - (n - 1) / 2) * 5
        cx_, cy_ = mx + off * math.cos(ang - math.pi / 2), my + off * math.sin(ang - math.pi / 2)
        out.append(f'<line x1="{cx_ + 6 * math.cos(ang):.1f}" y1="{cy_ + 6 * math.sin(ang):.1f}" '
                   f'x2="{cx_ - 6 * math.cos(ang):.1f}" y2="{cy_ - 6 * math.sin(ang):.1f}" stroke="{RED}" stroke-width="2"/>')
    return "".join(out)


def _corner(x, y, dx, dy) -> str:
    return (f'<path d="M{x + dx * 12},{y} L{x + dx * 12},{y + dy * 12} L{x},{y + dy * 12}" '
            f'fill="none" stroke="{RED}" stroke-width="1.8"/>')


def _shape_figure(k: str, ox: float, oy: float, s: float = 110, marks: bool = True) -> tuple:
    """Return (svg parts, symmetry line or None) for one shape in an s×s box."""
    P = lambda pts: ('<polygon points="' + " ".join(f"{ox + x * s:.1f},{oy + y * s:.1f}" for x, y in pts) +
                     f'" fill="{FILL}" fill-opacity=".55" stroke="{INK}" stroke-width="2.5"/>')
    X = lambda v: ox + v * s
    Y = lambda v: oy + v * s
    b, sym = [], None
    if k == "square":
        pts = [(.1, .1), (.9, .1), (.9, .9), (.1, .9)]
        b.append(P(pts))
        if marks:
            for i in range(4):
                (xa, ya), (xb, yb) = pts[i], pts[(i + 1) % 4]
                b.append(_tick(X(xa), Y(ya), X(xb), Y(yb)))
            b += [_corner(X(.1), Y(.1), 1, 1), _corner(X(.9), Y(.1), -1, 1), _corner(X(.9), Y(.9), -1, -1), _corner(X(.1), Y(.9), 1, -1)]
        sym = (X(.5), Y(.02), X(.5), Y(.98))
    elif k == "rectangle":
        pts = [(0, .22), (1, .22), (1, .78), (0, .78)]
        b.append(P(pts))
        if marks:
            b += [_tick(X(0), Y(.22), X(1), Y(.22)), _tick(X(0), Y(.78), X(1), Y(.78)),
                  _tick(X(1), Y(.22), X(1), Y(.78), 2), _tick(X(0), Y(.22), X(0), Y(.78), 2),
                  _corner(X(0), Y(.22), 1, 1), _corner(X(1), Y(.22), -1, 1), _corner(X(1), Y(.78), -1, -1), _corner(X(0), Y(.78), 1, -1)]
        sym = (X(.5), Y(.12), X(.5), Y(.88))
    elif k == "rhombus":
        pts = [(.5, .02), (.9, .5), (.5, .98), (.1, .5)]
        b.append(P(pts))
        if marks:
            for i in range(4):
                (xa, ya), (xb, yb) = pts[i], pts[(i + 1) % 4]
                b.append(_tick(X(xa), Y(ya), X(xb), Y(yb)))
        sym = (X(.5), Y(0), X(.5), Y(1))
    elif k == "parallelogram":
        pts = [(.25, .25), (1, .25), (.75, .75), (0, .75)]
        b.append(P(pts))
        if marks:
            b += [_tick(X(.25), Y(.25), X(1), Y(.25)), _tick(X(0), Y(.75), X(.75), Y(.75)),
                  _tick(X(1), Y(.25), X(.75), Y(.75), 2), _tick(X(.25), Y(.25), X(0), Y(.75), 2)]
    elif k == "trapezoid":
        pts = [(.28, .22), (.72, .22), (1, .78), (0, .78)]
        b.append(P(pts))
        sym = (X(.5), Y(.12), X(.5), Y(.88))
    elif k == "triangle":
        b.append(P([(.5, .06), (.95, .9), (.05, .9)]))
        sym = (X(.5), Y(0), X(.5), Y(.96))
    elif k in ("pentagon", "hexagon", "octagon"):
        n = {"pentagon": 5, "hexagon": 6, "octagon": 8}[k]
        rot = -90 if n != 8 else -67.5
        b.append(P([(.5 + .46 * math.cos(math.radians(rot + i * 360 / n)),
                     .52 + .46 * math.sin(math.radians(rot + i * 360 / n))) for i in range(n)]))
        sym = (X(.5), Y(0), X(.5), Y(1.02))
    elif k == "circle":
        b.append(f'<circle cx="{X(.5)}" cy="{Y(.5)}" r="{s * .44:.1f}" fill="{FILL}" fill-opacity=".55" stroke="{INK}" stroke-width="2.5"/>')
        sym = (X(.5), Y(.02), X(.5), Y(.98))
    elif k == "semicircle":
        b.append(f'<path d="M{X(.06)},{Y(.7)} A{s * .44:.1f},{s * .44:.1f} 0 0 1 {X(.94)},{Y(.7)} Z" '
                 f'fill="{FILL}" fill-opacity=".55" stroke="{INK}" stroke-width="2.5"/>')
        sym = (X(.5), Y(.2), X(.5), Y(.78))
    return b, sym


def shape(spec: dict, reveal: bool = True) -> str:
    """One shape (`shape`). Worked: name + attributes, with equal-side ticks and
    right-angle marks. `symmetry` draws the line of symmetry (worked only, unless
    `show_symmetry`). `shape`="quadrilaterals" draws the quadrilateral chart."""
    k = str(spec.get("shape") or spec.get("figure") or "").strip().lower()
    if k in ("quadrilateral", "quadrilaterals", "all", "chart"):
        return shapes_chart()
    k = {"rhombi": "rhombus", "squares": "square", "rectangles": "rectangle",
         "trapezoids": "trapezoid", "parallelograms": "parallelogram",
         "triangles": "triangle", "circles": "circle"}.get(k, k)
    if k not in _SHAPES:
        return ""
    b, sym = _shape_figure(k, 60, 6, 150, marks=reveal)
    if sym and spec.get("symmetry") and (reveal or spec.get("show_symmetry")):
        b.append(f'<line x1="{sym[0]:.1f}" y1="{sym[1]:.1f}" x2="{sym[2]:.1f}" y2="{sym[3]:.1f}" '
                 f'stroke="{RED}" stroke-width="2.5" stroke-dasharray="7 5"/>')
    H = 166
    if reveal:
        name, mean = _SHAPES[k]
        b.append(_t(135, 178, name, size=16, bold=True, fill=BRAND))
        b.append(_t(135, 196, mean, size=12, fill=MUTED))
        H = 204
    return _svg(270, H, _SHAPES[k][0], b)


def shapes_chart(highlight: str = "") -> str:
    """Reference chart of the MA.3.GR.1.2 quadrilaterals."""
    kinds = ["square", "rectangle", "rhombus", "parallelogram", "trapezoid"]
    cw, ch = 170, 190
    b = []
    for i, k in enumerate(kinds):
        ox, oy = (i % 3) * cw + 4, (i // 3) * ch + 4
        hi = k == highlight
        b.append(f'<rect x="{ox}" y="{oy}" width="{cw - 8}" height="{ch - 8}" rx="10" '
                 f'fill="{"#EEF4E6" if hi else "#fff"}" stroke="{BRAND if hi else LINE}" stroke-width="{2.5 if hi else 1.5}"/>')
        parts, _ = _shape_figure(k, ox + 26, oy + 8, 110)
        b += parts
        name, mean = _SHAPES[k]
        b.append(_t(ox + (cw - 8) / 2, oy + 140, name, size=14, bold=True))
        b.append(_t(ox + (cw - 8) / 2, oy + 158, mean, size=10, fill=MUTED))
    return _svg(3 * cw, 2 * ch, "chart of quadrilaterals", b)


# ── Data ─────────────────────────────────────────────────────────────────────

def _cats(spec: dict) -> tuple:
    cats = spec.get("categories") or spec.get("labels") or []
    vals = spec.get("values") or []
    if isinstance(cats, list) and isinstance(vals, list) and cats and len(cats) == len(vals):
        return [str(c) for c in cats[:6]], [max(0, _num(v)) for v in vals[:6]]
    return [], []


def bar_graph(spec: dict, reveal: bool = True) -> str:
    """Scaled bar graph with a title, labeled axis and gridlines (`scale` = the
    count between gridlines)."""
    cats, vals = _cats(spec)
    if not cats:
        return ""
    mx = max(vals) or 1
    scale = _int(spec.get("scale"), 0) or (1 if mx <= 10 else 2 if mx <= 20 else 5 if mx <= 50 else 10)
    top_v = math.ceil(mx / scale) * scale
    W, x0, y0, gh = 440, 50, 34, 180
    bw = (W - x0 - 20) / len(cats)
    b = [_t(W / 2, 18, spec.get("title") or "", size=14, bold=True)]
    k = 0
    while k <= top_v:
        Y = y0 + gh - gh * k / top_v
        b.append(f'<line x1="{x0}" y1="{Y:.1f}" x2="{W - 14}" y2="{Y:.1f}" stroke="{LINE}" stroke-width="1"/>')
        b.append(_t(x0 - 6, Y + 4, k, size=11, anchor="end"))
        k += scale
    b.append(f'<line x1="{x0}" y1="{y0}" x2="{x0}" y2="{y0 + gh}" stroke="{INK}" stroke-width="2"/>')
    b.append(f'<line x1="{x0}" y1="{y0 + gh}" x2="{W - 14}" y2="{y0 + gh}" stroke="{INK}" stroke-width="2"/>')
    for i, (c, v) in enumerate(zip(cats, vals)):
        h = gh * v / top_v
        x = x0 + i * bw + bw * .2
        b.append(f'<rect x="{x:.1f}" y="{y0 + gh - h:.1f}" width="{bw * .6:.1f}" height="{h:.1f}" fill="{FILL if i % 2 == 0 else FILL2}" stroke="{INK}" stroke-width="1.5"/>')
        b.append(_t(x + bw * .3, y0 + gh + 16, c, size=11))
        if reveal:
            b.append(_t(x + bw * .3, y0 + gh - h - 5, f"{v:g}", size=11, bold=True, fill=BRAND))
    return _svg(W, y0 + gh + 26, f"bar graph {spec.get('title') or ''}", b)


def _star(cx: float, cy: float, r: float = 11, half: bool = False) -> str:
    """A 5-point star; half=True keeps only its left half (half the key)."""
    pts = []
    for i in range(10):
        a = math.radians(-90 + i * 36)
        rr = r if i % 2 == 0 else r * .45
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    if half:
        # Left half: top tip, around the left side, to the bottom notch.
        pts = [pts[0], pts[9], pts[8], pts[7], pts[6], pts[5]]
    return ('<polygon points="' + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) +
            '" fill="#E0A800" stroke="#B07F00" stroke-width="1"/>')


def picture_graph(spec: dict, reveal: bool = True) -> str:
    """Scaled pictograph: one ★ = `key` items (half a star for half the key)."""
    cats, vals = _cats(spec)
    if not cats:
        return ""
    key = max(1, _int(spec.get("key"), 1))
    W, rh = 440, 34
    b = [_t(W / 2, 18, spec.get("title") or "", size=14, bold=True)]
    for i, (c, v) in enumerate(zip(cats, vals)):
        y = 30 + i * rh
        b.append(f'<rect x="4" y="{y}" width="{W - 8}" height="{rh}" fill="none" stroke="{LINE}"/>')
        b.append(_t(14, y + 22, c, size=12, anchor="start", bold=True))
        full, half = int(v // key), (v % key) >= key / 2
        for j in range(min(12, full + (1 if half else 0))):
            b.append(_star(130 + j * 26, y + rh / 2, half=(half and j == full)))
    H = 30 + len(cats) * rh
    b.append(_star(W - 70, H + 13, r=8))
    b.append(_t(W - 8, H + 18, f"= {key}", size=12, anchor="end", bold=True))
    b.append(_t(W - 84, H + 18, "Key:", size=12, anchor="end", bold=True))
    return _svg(W, H + 26, "picture graph", b)


def line_plot(spec: dict, reveal: bool = True) -> str:
    """Line plot: an X above the number line for every data value."""
    vals = [v for v in (spec.get("values") or []) if isinstance(v, (int, float, str))]
    nums = []
    for v in vals[:40]:
        try:
            nums.append(float(v))
        except Exception:
            m = _FRAC_RE.search(str(v))
            if m:
                nums.append(int(m.group(1)) / max(1, int(m.group(2))))
    if not nums:
        return ""
    lo = _num(spec.get("min"), min(nums))
    hi = _num(spec.get("max"), max(nums))
    step = _num(spec.get("step"), 0) or (0.25 if any(n != int(n) for n in nums) else 1)
    n_ticks = int(round((hi - lo) / step)) + 1
    if n_ticks < 2 or n_ticks > 25:
        return ""
    W, x0, x1 = 440, 24, 416
    counts = {}
    for n in nums:
        counts[round(n, 3)] = counts.get(round(n, 3), 0) + 1
    top = max(counts.values())
    y = 30 + top * 18
    px = lambda v: x0 + (x1 - x0) * (v - lo) / max(step, hi - lo)
    b = [_t(W / 2, 14, spec.get("title") or "", size=13, bold=True),
         f'<line x1="{x0 - 8}" y1="{y}" x2="{x1 + 8}" y2="{y}" stroke="{INK}" stroke-width="2"/>']
    for i in range(n_ticks):
        v = lo + i * step
        X = px(v)
        b.append(f'<line x1="{X:.1f}" y1="{y - 6}" x2="{X:.1f}" y2="{y + 6}" stroke="{INK}" stroke-width="1.6"/>')
        if v == int(v):
            lbl = str(int(v))
        else:
            q = {0.25: "1/4", 0.5: "1/2", 0.75: "3/4"}.get(round(v - int(v), 2), f"{v:g}")
            lbl = f"{int(v)} {q}" if int(v) else q
        b.append(_t(X, y + 22, lbl, size=11))
        for j in range(counts.get(round(v, 3), 0)):
            b.append(_t(X, y - 10 - j * 18, "X", size=15, bold=True, fill=BRAND))
    if spec.get("unit"):
        b.append(_t(W / 2, y + 40, spec.get("unit"), size=11, fill=MUTED))
    return _svg(W, y + 46, "line plot", b)


def tally(spec: dict, reveal: bool = True) -> str:
    """Tally chart: groups of five (four strokes + a slash)."""
    cats, vals = _cats(spec)
    if not cats:
        return ""
    W, rh = 380, 36
    b = [f'<rect x="4" y="4" width="{W - 8}" height="{rh}" fill="#EEF4E6" stroke="{LINE}"/>',
         _t(70, 28, "Category", size=12, bold=True), _t(250, 28, "Tally", size=12, bold=True)]
    for i, (c, v) in enumerate(zip(cats, vals)):
        y = 4 + (i + 1) * rh
        b.append(f'<rect x="4" y="{y}" width="{W - 8}" height="{rh}" fill="#fff" stroke="{LINE}"/>')
        b.append(_t(70, y + 23, c, size=13))
        n, x = int(v), 160
        while n > 0:
            g = min(5, n)
            for s_ in range(min(4, g)):
                b.append(f'<line x1="{x + s_ * 7}" y1="{y + 8}" x2="{x + s_ * 7}" y2="{y + rh - 8}" stroke="{INK}" stroke-width="2"/>')
            if g == 5:
                b.append(f'<line x1="{x - 4}" y1="{y + rh - 10}" x2="{x + 25}" y2="{y + 10}" stroke="{INK}" stroke-width="2"/>')
            x += 38
            n -= g
        if reveal:
            b.append(_t(W - 16, y + 23, int(v), size=13, bold=True, anchor="end", fill=BRAND))
    b.append(f'<line x1="140" y1="4" x2="140" y2="{4 + (len(cats) + 1) * rh}" stroke="{LINE}"/>')
    return _svg(W, 8 + (len(cats) + 1) * rh, "tally chart", b)


_DRAW = {
    "clock": clock, "elapsed_time": elapsed_time,
    "fraction_circle": fraction_circle, "fraction_bar": fraction_bar, "fraction_line": fraction_line,
    "area_grid": area_grid, "area_model": area_model, "perimeter": perimeter,
    "ruler": ruler, "beaker": beaker, "thermometer": thermometer,
    "lines": lines, "shape": shape,
    "bar_graph": bar_graph, "picture_graph": picture_graph, "line_plot": line_plot, "tally": tally,
}


def draw(model: str, spec: dict, reveal: bool = True) -> str:
    fn = _DRAW.get(model)
    if not fn or not isinstance(spec, dict):
        return ""
    try:
        return fn(spec, reveal)
    except Exception:
        return ""


def has_fields(model: str, spec: dict) -> bool:
    """Whether a problem gives enough to draw this model (structured fields, or
    a time / fraction / dimensions the drawing can read from the words)."""
    if not isinstance(spec, dict):
        return False
    t = _text(spec)
    if model == "clock":
        return spec.get("hour") is not None or bool(_parse_time(spec.get("time")) or _parse_time(t)) or bool(spec.get("blank"))
    if model == "elapsed_time":
        return bool(_parse_time(spec.get("start")) or _TIME_RE.search(t))
    if model in ("fraction_circle", "fraction_line"):
        return _frac(spec) is not None or bool(spec.get("points"))
    if model == "fraction_bar":
        return _frac(spec) is not None or bool(spec.get("bars"))
    if model in ("area_grid", "area_model", "perimeter"):
        return (bool(spec.get("rects")) or bool(spec.get("sides")) or bool(spec.get("parts"))
                or _dims(spec) is not None)
    if model == "ruler":
        return spec.get("length") is not None or spec.get("value") is not None
    if model in ("beaker", "thermometer"):
        return spec.get("value") is not None
    if model == "lines":
        return True  # no figure -> the reference chart
    if model == "shape":
        return bool(spec.get("shape") or spec.get("figure"))
    if model in ("bar_graph", "picture_graph", "tally"):
        return bool(_cats(spec)[0])
    if model == "line_plot":
        return bool(spec.get("values"))
    return False


# Prompt text: the allowed models + fields, for the AI.
MODEL_GUIDE = (
    "  - clock: analog clock (TIME) — \"hour\" (1-12), \"minute\" (0-59), optional \"ampm\"; "
    "\"blank\": true for 'draw the hands'\n"
    "  - elapsed_time: elapsed-time number line — \"start\":\"2:15\", \"end\":\"3:40\" "
    "(or \"minutes\"), \"ask\":\"end|elapsed|start\"\n"
    "  - fraction_circle: circle cut in equal slices, some shaded — \"num\",\"den\"\n"
    "  - fraction_bar: fraction strips (same-length bars to compare / show equivalent) — "
    "\"num\",\"den\", or \"bars\":[[1,2],[2,4]]\n"
    "  - fraction_line: number line 0 to \"max\" cut into \"den\" parts — \"num\",\"den\" "
    "(the point), or \"points\":[[1,4],[3,4]]; \"plot\": true when the student plots it\n"
    "  - area_grid: unit-square grid (AREA by counting squares) — \"rows\",\"cols\"; "
    "composite figures: \"rects\":[[3,4],[2,2]]; \"unit\"\n"
    "  - area_model: split rectangle for multiplication / distributive — \"rows\", \"parts\":[5,2]\n"
    "  - perimeter: labeled rectangle — \"length\",\"width\", or polygon \"sides\":[3,4,5]; "
    "\"unknown\": \"length\"/\"width\"/side index for a missing side; \"unit\"\n"
    "  - ruler: object measured on a ruler — \"length\" (quarter inches OK: 2.75), "
    "\"unit\":\"in|cm\", \"object\"\n"
    "  - beaker: liquid volume — \"value\",\"max\",\"step\",\"unit\":\"mL\"\n"
    "  - thermometer: temperature — \"value\",\"min\",\"max\",\"unit\":\"°F\"\n"
    "  - lines: MA.3.GR.1.1 — \"figure\": point|line|line_segment|ray|intersecting|"
    "perpendicular|parallel (\"all\" = the full reference chart)\n"
    "  - shape: \"shape\": square|rectangle|rhombus|parallelogram|trapezoid|triangle|"
    "pentagon|hexagon|octagon|circle|semicircle (\"quadrilaterals\" = chart); "
    "\"symmetry\": true for line-of-symmetry problems\n"
    "  - bar_graph / picture_graph / tally: \"title\",\"categories\":[…],\"values\":[…]; "
    "bar_graph \"scale\"; picture_graph \"key\" (each ★ = key)\n"
    "  - line_plot: \"values\":[list of every data point], optional \"min\",\"max\",\"step\"\n"
)
