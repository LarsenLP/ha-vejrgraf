"""Draw the forecast chart with Pillow.

Originally a port of a matplotlib renderer, keeping its layout, colours, icons and label rules.
It needs only Pillow, which Home Assistant Core already ships, so the integration has no
requirements to install.

Shapes are drawn on a supersampled canvas and reduced (box filter) for anti-aliasing; text is
drawn afterwards at the final resolution with FreeType, positioned with matplotlib's rules.
All sizes are in layout pixels (the image is width*scale x height*scale pixels); line widths
and font sizes are given in points like matplotlib (1 pt = 100/72 layout px at dpi 100).

Pure Python + Pillow, no Home Assistant imports: blocking and CPU-bound, so call it from an
executor.
"""
from __future__ import annotations

import io
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

TZ = ZoneInfo("Europe/Copenhagen")
FONT_DIR = Path(__file__).parent / "fonts"

DAYS = ["Mandag", "Tirsdag", "Onsdag", "Torsdag", "Fredag", "Lørdag", "Søndag"]
MONTHS = ["januar", "februar", "marts", "april", "maj", "juni", "juli",
          "august", "september", "oktober", "november", "december"]

RED, BLUE = "#e8141b", "#1e8fe0"
RAIN_DARK, RAIN_LIGHT = "#1a8fe3", "#9fd0f5"
WIND = "#1a97a8"
GRID_BAND, GRID_LINE, TEXT = "#f2f2f2", "#d6d6d6", "#222222"
CREDIT, CREDIT_PT, CREDIT_COLOR = "Kilde: DMI", 7.0, "#9a9a9a"

PT = 100 / 72          # layout pixels per point
FONT_PT, DAY_FONT_PT = 8.5, 11.5
MIN_HEIGHT = 300       # below this the two charts get too short to read
MAX_CANVAS = 26e6      # max supersampled canvas pixels (memory: 3 bytes each)
NAN = float("nan")


@dataclass
class Forecast:
    """Hourly forecast series (NaN where missing)."""

    times: list[datetime]    # UTC, hourly
    temp: list[float]        # °C
    wind: list[float]        # m/s
    gust: list[float]        # m/s
    wdir: list[float]        # degrees, wind FROM
    precip: list[float]      # mm in the hour ending at times[i]
    precip_hi: list[float]   # mm, 90th percentile (NaN if unavailable)
    cloud: list[float]       # 0..1
    vis: list[float]         # m


# ---------------------------------------------------------------- helpers ----
def _isnan(v: float) -> bool:
    return v is None or v != v


def _nanmin(vals) -> float:
    return min(v for v in vals if not _isnan(v))


def _nanmax(vals) -> float:
    return max(v for v in vals if not _isnan(v))


def _nz(v: float) -> float:
    return 0.0 if _isnan(v) else v


def _arange(a: float, b: float, step: float) -> list[float]:
    """numpy.arange for the whole-step ranges used here."""
    n = max(0, math.ceil((b - a) / step - 1e-9))
    return [a + k * step for k in range(n)]


def sun_elevation(dt: datetime, lat: float, lon: float) -> float:
    """Solar elevation in degrees (NOAA approximation)."""
    dt = dt.astimezone(timezone.utc)
    n = dt.timetuple().tm_yday
    h = dt.hour + dt.minute / 60
    g = 2 * math.pi / 365 * (n - 1 + (h - 12) / 24)
    eqt = 229.18 * (0.000075 + 0.001868 * math.cos(g) - 0.032077 * math.sin(g)
                    - 0.014615 * math.cos(2 * g) - 0.040849 * math.sin(2 * g))
    decl = (0.006918 - 0.399912 * math.cos(g) + 0.070257 * math.sin(g) - 0.006758 * math.cos(2 * g)
            + 0.000907 * math.sin(2 * g) - 0.002697 * math.cos(3 * g) + 0.00148 * math.sin(3 * g))
    ha = math.radians((h * 60 + eqt + 4 * lon) / 4 - 180)
    la = math.radians(lat)
    cz = math.sin(la) * math.sin(decl) + math.cos(la) * math.cos(decl) * math.cos(ha)
    return 90 - math.degrees(math.acos(max(-1, min(1, cz))))


def smooth(x: list[float], y: list[float], per: int = 12) -> tuple[list[float], list[float]]:
    """Catmull-Rom spline through the hourly points."""
    if len(x) < 3:
        return list(x), list(y)
    xs: list[float] = []
    ys: list[float] = []
    p = [y[0], *y, y[-1]]
    for i in range(len(x) - 1):
        p0, p1, p2, p3 = p[i], p[i + 1], p[i + 2], p[i + 3]
        for k in range(per):
            t = k / per
            ys.append(0.5 * (2 * p1 + (-p0 + p2) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t ** 2
                             + (-p0 + 3 * p1 - 3 * p2 + p3) * t ** 3))
            xs.append(x[i] + (x[i + 1] - x[i]) * t)
    xs.append(x[-1])
    ys.append(y[-1])
    return xs, ys


def nice_range(lo: float, hi: float, step: float, min_span: float) -> tuple[float, float]:
    lo, hi = math.floor(lo / step) * step, math.ceil(hi / step) * step
    while hi - lo < min_span:
        hi += step
    return lo, hi


def fit_scale(lo: float, hi: float, px: float, min_px: float = 16) -> tuple[float, float, float]:
    """Widen the label step (2, 4, 10, 20, 50) until labels are at least min_px apart.

    The range is rounded out to whole steps so the top and bottom are labelled."""
    for step in (2, 4, 10, 20, 50):
        a, b = math.floor(lo / step) * step, math.ceil(hi / step) * step
        if (b - a) / step * min_px <= px:
            break
    return a, b, step


def day_label(d: datetime, today: datetime) -> str:
    name = "I dag" if d.date() == today.date() else DAYS[d.weekday()]
    return f"{name} {d.day}. {MONTHS[d.month - 1]}"


def classify(f: Forecast, i: int) -> str:
    rain = sum(_nz(v) for v in f.precip[i + 1:i + 3])
    if rain >= 0.2:
        return "snow" if f.temp[i] <= 0.5 else "rain"
    if f.vis[i] < 500:
        return "fog"
    c = f.cloud[i]
    if c < 0.25:
        return "clear"
    if c < 0.75:
        return "partly"
    return "cloudy"


# ------------------------------------------------------------ drawing -------
def _rgb(c: str) -> tuple[int, int, int]:
    return int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)


class _Pen:
    """Draws on an image whose pixel (0, 0) is layout point (ox, oy), k pixels per layout px."""

    def __init__(self, img: Image.Image, k: float, ox: float = 0.0, oy: float = 0.0) -> None:
        self.img, self.k, self.ox, self.oy = img, k, ox, oy
        self.d = ImageDraw.Draw(img)

    def _p(self, x: float, y: float) -> tuple[float, float]:
        # continuous coordinates -> Pillow's pixel-centre coordinates
        return (x - self.ox) * self.k - 0.5, (y - self.oy) * self.k - 0.5

    def poly(self, pts, color) -> None:
        self.d.polygon([self._p(x, y) for x, y in pts], fill=_rgb(color))

    def rect(self, x0, y0, x1, y1, color) -> None:
        self.poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], color)

    def disc(self, cx, cy, r, color) -> None:
        if r <= 0:
            return
        a, b = self._p(cx - r, cy - r), self._p(cx + r, cy + r)
        self.d.ellipse([a, b], fill=_rgb(color))

    def circle(self, cx, cy, r, fill, edge=None, lw_pt=0.0) -> None:
        """matplotlib Circle: fill to r, then an edge stroke centred on r."""
        if edge and lw_pt:
            h = lw_pt * PT / 2
            self.disc(cx, cy, r + h, edge)
            self.disc(cx, cy, r - h, fill)
        else:
            self.disc(cx, cy, r, fill)

    def stroke(self, pts, lw_pt: float, color, cap: str = "projecting") -> None:
        """Polyline with round joins; cap is 'butt', 'round' or 'projecting'."""
        pts = [p for k, p in enumerate(pts) if k == 0 or p != pts[k - 1]]
        if len(pts) < 2:
            return
        h = lw_pt * PT / 2
        if cap == "projecting":
            pts = list(pts)
            for a, b, idx in ((pts[1], pts[0], 0), (pts[-2], pts[-1], -1)):
                dx, dy = b[0] - a[0], b[1] - a[1]
                n = math.hypot(dx, dy)
                pts[idx] = (b[0] + dx / n * h, b[1] + dy / n * h)
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            dx, dy = x1 - x0, y1 - y0
            n = math.hypot(dx, dy)
            nx, ny = -dy / n * h, dx / n * h
            self.poly([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)], color)
        joins = pts[1:-1] if cap != "round" else pts
        for x, y in joins:
            self.disc(x, y, h, color)

    def dashed(self, pts, lw_pt: float, color, on_pt: float, off_pt: float) -> None:
        """Dashed polyline (butt caps, round joins), dash lengths in points."""
        on, off = on_pt * PT, off_pt * PT
        dash: list[tuple[float, float]] = [pts[0]]
        drawing, left = True, on
        for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
            seg = math.hypot(x1 - x0, y1 - y0)
            pos = 0.0
            while seg - pos > left:
                pos += left
                p = (x0 + (x1 - x0) * pos / seg, y0 + (y1 - y0) * pos / seg)
                if drawing:
                    dash.append(p)
                    self.stroke(dash, lw_pt, color, "butt")
                else:
                    dash = [p]
                drawing = not drawing
                left = on if drawing else off
            left -= seg - pos
            if drawing:
                dash.append((x1, y1))
        if drawing and len(dash) > 1:
            self.stroke(dash, lw_pt, color, "butt")

    def star(self, cx, cy, ms_pt, color) -> None:
        """matplotlib marker '*' of size ms (points): 5-point star, outer radius ms/2."""
        r = ms_pt * PT / 2
        pts = []
        for k in range(10):
            a = math.pi / 2 + k * math.pi / 5
            rr = r if k % 2 == 0 else r * 0.381966
            pts.append((cx + rr * math.cos(a), cy - rr * math.sin(a)))
        self.poly(pts, color)

    def arrow(self, start, end, lw_pt: float, mutation_pt: float, color,
              head_length: float = 0.45, head_width: float = 0.22) -> None:
        """matplotlib '-|>' arrow (FancyArrowPatch: round caps and joins)."""
        hl, hw, lw = head_length * mutation_pt * PT, head_width * mutation_pt * PT, lw_pt * PT
        hd = math.hypot(hl, hw)
        cos_t, sin_t = hl / hd, hw / hd
        ux, uy = end[0] - start[0], end[1] - start[1]
        n = math.hypot(ux, uy)
        ux, uy = ux / n, uy / n
        pad = 0.5 * lw / sin_t              # matplotlib pulls the tip back by this much
        tip = (end[0] - ux * pad, end[1] - uy * pad)
        bx, by = -ux * hd, -uy * hd
        p1 = (tip[0] + cos_t * bx + sin_t * by, tip[1] - sin_t * bx + cos_t * by)
        p2 = (tip[0] + cos_t * bx - sin_t * by, tip[1] + sin_t * bx + cos_t * by)
        self.stroke([start, tip], lw_pt, color, "round")
        # filled head plus its edge stroke (round joins, as FancyArrowPatch draws it)
        self.poly([p1, tip, p2], color)
        self.stroke([p1, tip, p2, p1], lw_pt, color, "round")


class _Clip:
    """Draw clipped to a layout-pixel box: a cropped piece of the canvas, pasted back on exit."""

    def __init__(self, canvas: Image.Image, k: float, x0, y0, x1, y1) -> None:
        self.canvas = canvas
        self.box = (max(0, math.floor(x0 * k + 1e-6)), max(0, math.floor(y0 * k + 1e-6)),
                    min(canvas.width, math.ceil(x1 * k - 1e-6)), min(canvas.height, math.ceil(y1 * k - 1e-6)))
        self.img = canvas.crop(self.box)
        self.pen = _Pen(self.img, k, self.box[0] / k, self.box[1] / k)

    def __enter__(self) -> _Pen:
        return self.pen

    def __exit__(self, *exc) -> None:
        self.canvas.paste(self.img, self.box[:2])


# --------------------------------------------------------------- icons ------
class _IconPen:
    """Icon coordinates (-1..1, y up) inside a square of `size` layout px centred on (x, y)."""

    def __init__(self, pen: _Pen, x: float, y: float, size: float) -> None:
        self.pen, self.x, self.y, self.u = pen, x, y, size / 2

    def p(self, ix, iy):
        return self.x + ix * self.u, self.y - iy * self.u

    def circle(self, cx, cy, r, fill, edge=None, lw=0.0):
        self.pen.circle(*self.p(cx, cy), r * self.u, fill, edge, lw)

    def line(self, pts, color, lw, cap="projecting"):
        self.pen.stroke([self.p(*q) for q in pts], lw, color, cap)


def _cloud(ip: _IconPen, cx, cy, s, fill="#ffffff", edge="#8c8c8c"):
    parts = [(-0.45, -0.05, 0.28), (-0.12, 0.15, 0.36), (0.3, 0.02, 0.3)]
    for dx, dy, r in parts:
        ip.circle(cx + dx * s, cy + dy * s, r * s, fill, edge, 1.1)
    x0, y0 = ip.p(cx - 0.45 * s, cy - 0.33 * s)
    x1, y1 = ip.p(cx + 0.3 * s, cy - 0.03 * s)
    ip.pen.rect(x0, y1, x1, y0, fill)
    ip.line([(cx - 0.45 * s, cy - 0.33 * s), (cx + 0.3 * s, cy - 0.33 * s)], edge, 1.1)
    for dx, dy, r in parts:  # hide inner outlines
        ip.circle(cx + dx * s, cy + dy * s, r * s * 0.82, fill)


def _sun(ip: _IconPen, cx, cy, s):
    for k in range(8):
        a = k * math.pi / 4
        ip.line([(cx + 0.48 * s * math.cos(a), cy + 0.48 * s * math.sin(a)),
                 (cx + 0.72 * s * math.cos(a), cy + 0.72 * s * math.sin(a))], "#f5a400", 1.6)
    ip.circle(cx, cy, 0.36 * s, "#ffcc2e", "#f5a400", 1.2)


def _moon(ip: _IconPen, cx, cy, s, stars=True):
    ip.circle(cx, cy, 0.34 * s, "#8a8a8a")
    ip.circle(cx + 0.17 * s, cy + 0.12 * s, 0.3 * s, "#ffffff")
    if stars:
        for dx, dy, ms in [(-0.62, -0.4, 5), (0.55, -0.45, 4), (0.6, 0.45, 3.5)]:
            ip.pen.star(*ip.p(cx + dx * s, cy + dy * s), ms, "#f5b400")


def draw_icon(ip: _IconPen, cx, cy, s, kind: str, day: bool):
    if kind == "clear":
        (_sun if day else _moon)(ip, cx, cy, s)
    elif kind == "partly":
        if day:
            _sun(ip, cx - 0.25 * s, cy + 0.2 * s, s * 0.75)
        else:
            _moon(ip, cx - 0.25 * s, cy + 0.22 * s, s * 0.8, stars=False)
        _cloud(ip, cx + 0.12 * s, cy - 0.12 * s, s * 0.8)
    elif kind == "cloudy":
        _cloud(ip, cx, cy, s)
    elif kind == "fog":
        for k, w in enumerate([0.9, 0.7, 0.9, 0.6]):
            y = cy + (0.33 - k * 0.22) * s
            ip.line([(cx - w / 2 * s, y), (cx + w / 2 * s, y)], "#8c8c8c", 1.8, "round")
    elif kind in ("rain", "snow"):
        _cloud(ip, cx, cy + 0.12 * s, s * 0.95, fill="#e6e6e6")
        for dx in (-0.25, 0.0, 0.25):
            if kind == "rain":
                ip.line([(cx + dx * s, cy - 0.3 * s), (cx + (dx - 0.06) * s, cy - 0.5 * s)], RAIN_DARK, 1.5)
            else:
                ip.pen.star(*ip.p(cx + dx * s, cy - 0.42 * s), 4, RAIN_DARK)


# ---------------------------------------------------------------- text ------
@lru_cache(maxsize=16)
def _font(px: float, bold: bool, font_dir: str) -> ImageFont.FreeTypeFont:
    name = "Roboto-Bold.ttf" if bold else "Roboto-Regular.ttf"
    return ImageFont.truetype(str(Path(font_dir) / name), px)


class _Text:
    """Text at the final resolution, aligned like matplotlib (ink box; 'lp' sets the line height)."""

    def __init__(self, img: Image.Image, scale: float, font_dir: Path) -> None:
        self.d = ImageDraw.Draw(img)
        self.scale, self.font_dir = scale, str(font_dir)

    def font(self, pt: float, bold: bool) -> ImageFont.FreeTypeFont:
        return _font(pt * PT * self.scale, bold, self.font_dir)

    def layout(self, x, y, s, pt=FONT_PT, bold=False, ha="center", va="center"):
        """Return (origin, ink box) in output pixels for text anchored at layout point (x, y)."""
        f = self.font(pt, bold)
        l, t, r, b = f.getbbox(s, anchor="ls")
        _, lt, _, lb = f.getbbox("lp", anchor="ls")
        h, d = max(b - t, lb - lt), max(b, lb)
        asc = h - d
        X, Y = x * self.scale, y * self.scale
        ox = X - l if ha == "left" else X - r if ha == "right" else X - (l + r) / 2
        base = Y + (asc - d) / 2 if va == "center" else Y + asc / 2   # else: center_baseline
        return (ox, base), (ox + l, base - asc, ox + r, base + d), f

    def draw(self, x, y, s, pt=FONT_PT, bold=False, ha="center", va="center", color=TEXT):
        origin, box, f = self.layout(x, y, s, pt, bold, ha, va)
        self.d.text(origin, s, font=f, fill=_rgb(color), anchor="ls")
        return box


# -------------------------------------------------------------- render ------
def render(f: Forecast, lat: float, lon: float, hours: int = 48, width: int = 767,
           height: int = 432, scale: float = 2, now: datetime | None = None,
           font_dir: Path | str = FONT_DIR) -> bytes:
    """Draw the forecast and return PNG bytes (width*scale x height*scale pixels).

    Text rows, icons and arrows have fixed sizes; the temperature and wind charts share the
    remaining height 60/40, and the plot fills the width between fixed side margins."""
    if height < MIN_HEIGHT:
        raise ValueError(f"height must be at least {MIN_HEIGHT}")
    now = (now or datetime.now(timezone.utc)).astimezone(TZ)
    start = now.replace(minute=0, second=0, microsecond=0)
    if start.hour % 2:
        start -= timedelta(hours=1)
    local = [t.astimezone(TZ) for t in f.times]
    sel = [i for i, t in enumerate(local) if start <= t <= start + timedelta(hours=hours)]
    if len(sel) < 6:
        raise RuntimeError("Forecast does not cover the requested period")
    i0 = sel[0]
    x = [(local[i] - local[i0]).total_seconds() / 3600 for i in sel]
    xmax = x[-1]

    W, H = width, height
    out_w, out_h = round(W * scale), round(H * scale)
    ss = max(2, min(8, round(8 / scale)))          # supersampling: ~8 canvas px per layout px
    while ss > 2 and out_w * out_h * ss * ss > MAX_CANVAS:
        ss -= 1
    k = out_w * ss / W
    canvas = Image.new("RGB", (out_w * ss, out_h * ss), "white")
    pen = _Pen(canvas, k)

    L, R = 34.0, W - 34.0                          # plot area, layout px
    PAD = 6 * PT                                   # tick label gap
    HOUR_Y, T_TOP = 84, 102                        # hour row centre, temperature chart top
    charts = H - 31 - T_TOP - 36                   # 36 = gap + "m/s" row between the charts
    T_PX = round(charts * 0.6)                     # 60 % temperature, 40 % wind
    W_PX = charts - T_PX
    W_TOP = T_TOP + T_PX + 36
    ICON_Y, ARROW_Y = 28 + 21, H - 30 + 17         # icon and arrow row centres

    px_per_h = (R - L) / xmax
    hstep = next((s for s in (2, 4, 6) if px_per_h * s >= 26), 6)

    def X(xx: float) -> float:
        return L + (R - L) * xx / xmax

    def Yf(top: float, h: float, lo: float, hi: float):
        return lambda v: top + h - (v - lo) / (hi - lo) * h

    midnights = [xx for xx, i in zip(x, sel) if local[i].hour == 0]
    noons = [xx for xx, i in zip(x, sel) if local[i].hour == 12]
    vlines = sorted(set([0.0, xmax] + midnights + noons))

    # --- temperature + precipitation panel
    temp = [f.temp[i] for i in sel]
    lo, hi = nice_range(_nanmin(temp), _nanmax(temp), 2, 8)
    if _nanmax(temp) > hi - 0.6:
        hi += 2
    lo, hi, tstep = fit_scale(lo, hi, T_PX)
    yt = Yf(T_TOP, T_PX, lo, hi)
    pr = [_nz(f.precip[i]) for i in sel]
    ph = [_nz(f.precip_hi[i]) for i in sel]
    pmax = max(pr + ph)
    _, ptop, pstep = fit_scale(0, max(6, pmax), T_PX)
    yp = Yf(T_TOP, T_PX, 0, ptop)

    with _Clip(canvas, k, L, T_TOP, R, T_TOP + T_PX) as cp:
        for n, yv in enumerate(_arange(lo, hi, tstep)):
            if n % 2 == 0:   # temperature bands, one per label step
                cp.rect(L, yt(yv + tstep), R, yt(yv), GRID_BAND)
        for vals, color in ((ph, RAIN_LIGHT), (pr, RAIN_DARK)):
            for xx, v in zip(x, vals):
                if v > 0:    # bar for the hour ending at xx, 0.8 h wide
                    cp.rect(X(xx - 0.9), yp(v), X(xx - 0.1), yp(0), color)
        for v in vlines:
            cp.stroke([(X(v), T_TOP), (X(v), T_TOP + T_PX)], 1.6, GRID_LINE)
        xs, ys = smooth(x, temp)
        for a, b, ya, yb in zip(xs, xs[1:], ys, ys[1:]):
            cp.stroke([(X(a), yt(ya)), (X(b), yt(yb))], 1.8, RED if (ya + yb) / 2 >= 0 else BLUE, "round")

    # --- wind panel
    wind = [f.wind[i] for i in sel]
    gust = [f.gust[i] for i in sel]
    _, wtop, wstep = fit_scale(0, max(6, _nanmax(gust)), W_PX)
    yw = Yf(W_TOP, W_PX, 0, wtop)
    with _Clip(canvas, k, L, W_TOP, R, W_TOP + W_PX) as cp:
        for n, yv in enumerate(_arange(0, wtop, wstep)):
            if n % 2 == 0:
                cp.rect(L, yw(yv + wstep), R, yw(yv), GRID_BAND)
        for v in vlines:
            cp.stroke([(X(v), W_TOP), (X(v), W_TOP + W_PX)], 1.6, GRID_LINE)
        gx, gy = smooth(x, gust)
        cp.dashed([(X(a), yw(b)) for a, b in zip(gx, gy)], 1.0, WIND, 4.0, 2.0)
        wx, wy = smooth(x, wind)
        cp.stroke([(X(a), yw(b)) for a, b in zip(wx, wy)], 1.8, WIND)

    for top, h in ((T_TOP, T_PX), (W_TOP, W_PX)):   # top and bottom borders
        for yb in (top, top + h):
            pen.stroke([(L, yb), (R, yb)], 1.6, GRID_LINE)

    # --- icons, every hstep hours, clipped to their square
    icon_px = min(px_per_h * hstep * 1.15, 34)    # fill ~57 % of a slot, at most 34 px
    for xx, i in zip(x, sel):
        if local[i].hour % hstep:
            continue
        cx = X(xx)
        with _Clip(canvas, k, cx - icon_px / 2, ICON_Y - icon_px / 2,
                   cx + icon_px / 2, ICON_Y + icon_px / 2) as cp:
            day = sun_elevation(f.times[i], lat, lon) > -0.833
            draw_icon(_IconPen(cp, cx, ICON_Y, icon_px), 0, 0, 0.95, classify(f, i), day)

    # --- wind direction arrows (they point where the wind blows to)
    for xx, i in zip(x, sel):
        if local[i].hour % hstep == 0 and not _isnan(f.wdir[i]):
            a = math.radians(90 - (f.wdir[i] + 180) % 360)
            dx, dy = 8 * math.cos(a), -8 * math.sin(a)   # half arrow length, y down
            pen.arrow((X(xx) - dx, ARROW_Y - dy), (X(xx) + dx, ARROW_Y + dy), 1.3, FONT_PT, TEXT)

    img = canvas.reduce(ss) if ss > 1 else canvas
    del canvas, pen
    txt = _Text(img, scale, Path(font_dir))

    # --- tick labels
    def labels(vals, y, xpos, ha, fmt):
        return [txt.draw(xpos, y(v), fmt(v), ha=ha, va="center_baseline") for v in vals]

    def minus(v: float) -> str:
        return f"{v:.0f}".replace("-", "−")

    t_boxes = labels(_arange(lo, hi + 0.1, tstep), yt, L - PAD, "right", minus)
    p_boxes = labels(_arange(0, ptop + 0.1, pstep), yp, R + PAD, "left", lambda v: f"{v:g}")
    w_boxes = labels(_arange(0, wtop + 0.1, wstep), yw, L - PAD, "right", lambda v: f"{v:g}")

    # --- hour labels (not at the panel edges: the unit headers sit there)
    for xx, i in zip(x, sel):
        if local[i].hour % hstep == 0 and 0 < xx < xmax:
            txt.draw(X(xx), HOUR_Y, f"{local[i].hour:02d}")

    # --- day headers; drop one that would run into the next (or off the image)
    heads = [(0.0, local[i0])] + [(m, local[i0] + timedelta(hours=m)) for m in midnights]
    lays = [(X(xx) - 15, day_label(d, now)) for xx, d in heads]
    boxes = [txt.layout(hx, 12, s, DAY_FONT_PT, True, "left")[1] for hx, s in lays]
    for n, ((hx, s), b) in enumerate(zip(lays, boxes)):
        nxt = boxes[n + 1][0] if n + 1 < len(boxes) else out_w
        if b[2] + 8 * scale <= nxt:
            txt.draw(hx, 12, s, DAY_FONT_PT, True, "left")

    # --- unit headers, centred over their tick-label column
    def col_center(bxs) -> float:
        return (min(b[0] for b in bxs) + max(b[2] for b in bxs)) / 2 / scale

    txt.draw(col_center(t_boxes), HOUR_Y, "°C", bold=True)
    txt.draw(col_center(p_boxes), HOUR_Y, "mm", bold=True)
    txt.draw(col_center(w_boxes), W_TOP - 16, "m/s", bold=True)

    # --- source credit (DMI open data, CC BY 4.0), in the free row between the charts
    txt.draw(R, W_TOP - 16, CREDIT, pt=CREDIT_PT, ha="right", color=CREDIT_COLOR)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=False)
    return buf.getvalue()
