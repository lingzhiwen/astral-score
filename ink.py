# SPDX-License-Identifier: GPL-3.0-or-later
"""macOS Quartz / CoreText drawing layer.

Coordinates are in points with the origin at the top-left corner and the Y
axis pointing down.  This module only knows *how to draw* (paths, colours,
glows, text, the starry backdrop and comet tails); music logic lives in
`score.py`, `music.py` and the two style renderers.
"""
import ctypes as c
from typing import NamedTuple

import numpy as np

# ---------------------------------------------------------------------------
# CoreGraphics / CoreFoundation / CoreText bindings
# ---------------------------------------------------------------------------
_D = c.c_double
_P = c.c_void_p
_I = c.c_long
_U = c.c_uint


class CGPoint(c.Structure):
    _fields_ = [('x', _D), ('y', _D)]


class CGRect(c.Structure):
    _fields_ = [('x', _D), ('y', _D), ('w', _D), ('h', _D)]


class CFRange(c.Structure):
    _fields_ = [('location', _I), ('length', _I)]


def _framework(name):
    return c.CDLL('/System/Library/Frameworks/' + name + '.framework/' + name)


_cg = _framework('CoreGraphics')
_cf = _framework('CoreFoundation')
_ct = _framework('CoreText')


def _bind(lib, name, restype, *argtypes):
    fn = getattr(lib, name)
    fn.restype = restype
    fn.argtypes = argtypes
    return fn


def _cg_call(name, *argtypes):
    """Bind a CGContext* function: every one returns void and takes the context first."""
    return _bind(_cg, 'CGContext' + name, None, _P, *argtypes)


# Graphics state ------------------------------------------------------------
save = _cg_call('SaveGState')
restore = _cg_call('RestoreGState')
translate = _cg_call('TranslateCTM', _D, _D)
scale = _cg_call('ScaleCTM', _D, _D)
rotate = _cg_call('RotateCTM', _D)
alpha = _cg_call('SetAlpha', _D)
blend = _cg_call('SetBlendMode', _I)
cap = _cg_call('SetLineCap', _I)
flush = _cg_call('Flush')

# Paths and colours ---------------------------------------------------------
fill = _cg_call('SetRGBFillColor', _D, _D, _D, _D)
stroke = _cg_call('SetRGBStrokeColor', _D, _D, _D, _D)
width = _cg_call('SetLineWidth', _D)
move = _cg_call('MoveToPoint', _D, _D)
line = _cg_call('AddLineToPoint', _D, _D)
curve = _cg_call('AddCurveToPoint', _D, _D, _D, _D, _D, _D)
draw = _cg_call('StrokePath')
area = _cg_call('FillPath')
ellipse = _cg_call('FillEllipseInRect', CGRect)
text_position = _cg_call('SetTextPosition', _D, _D)

# Gradients and bitmap contexts ---------------------------------------------
_gradient = _bind(_cg, 'CGGradientCreateWithColorComponents', _P, _P, c.POINTER(_D), c.POINTER(_D), _I)
radial = _cg_call('DrawRadialGradient', _P, CGPoint, _D, CGPoint, _D, _U)
_color_space = _bind(_cg, 'CGColorSpaceCreateDeviceRGB', _P)()
_bitmap_context = _bind(_cg, 'CGBitmapContextCreate', _P, _P, _I, _I, _I, _I, _P, _U)

# CoreFoundation strings / numbers -------------------------------------------
_UTF8 = 0x08000100
_kCFNumberDouble = 13
_cf_string = _bind(_cf, 'CFStringCreateWithCString', _P, _P, c.c_char_p, _U)
_cf_release = _bind(_cf, 'CFRelease', None, _P)
_cf_length = _bind(_cf, 'CFStringGetLength', _I, _P)
_number_create = _bind(_cf, 'CFNumberCreate', _P, _P, _I, _P)
_true = _P.in_dll(_cf, 'kCFBooleanTrue')

# CoreText attributed strings -------------------------------------------------
_attr_create = _bind(_cf, 'CFAttributedStringCreateMutable', _P, _P, _I)
_attr_replace = _bind(_cf, 'CFAttributedStringReplaceString', None, _P, CFRange, _P)
_attr_set = _bind(_cf, 'CFAttributedStringSetAttribute', None, _P, CFRange, _P, _P)
_font_create = _bind(_ct, 'CTFontCreateWithName', _P, _P, _D, _P)
_line_create = _bind(_ct, 'CTLineCreateWithAttributedString', _P, _P)
_line_measure = _bind(_ct, 'CTLineGetTypographicBounds', _D, _P, _P, _P, _P)
_line_paint = _bind(_ct, 'CTLineDraw', None, _P, _P)
_font_key = _P.in_dll(_ct, 'kCTFontAttributeName')
_color_from_context_key = _P.in_dll(_ct, 'kCTForegroundColorFromContextAttributeName')
_kern_key = _P.in_dll(_ct, 'kCTKernAttributeName')


class TextLine(NamedTuple):
    """A laid-out line of text: the CTLine, its width and a fit-to-width scale."""

    line: int
    width: float
    scale: float


def text_line(text, font_name, size, kern, max_width):
    """Lay out a single line of text and scale it down if wider than max_width."""
    cf_text = _cf_string(None, text.encode('utf-8'), _UTF8)
    cf_name = _cf_string(None, font_name.encode('utf-8'), _UTF8)
    ct_font = _font_create(cf_name, size, None)
    attributed = _attr_create(None, 0)
    _attr_replace(attributed, CFRange(0, 0), cf_text)
    full = CFRange(0, _cf_length(cf_text))
    kern_value = _D(kern)
    kern_number = _number_create(None, _kCFNumberDouble, c.byref(kern_value))
    for key, value in ((_font_key, ct_font), (_color_from_context_key, _true), (_kern_key, kern_number)):
        _attr_set(attributed, full, key, value)
    line = _line_create(attributed)
    measured = _line_measure(line, None, None, None)
    for obj in (cf_text, cf_name, ct_font, attributed, kern_number):
        _cf_release(obj)
    return TextLine(line, measured, min(1.0, max_width / max(measured, 0.01)))


def label(ctx, text, x, y, color):
    """Draw a centred TextLine at (x, y)."""
    save(ctx)
    translate(ctx, x, y)
    scale(ctx, text.scale, -text.scale)
    fill(ctx, *color)
    text_position(ctx, -text.width / 2, 0)
    _line_paint(text.line, ctx)
    restore(ctx)


# ---------------------------------------------------------------------------
# Glow
# ---------------------------------------------------------------------------
def glowmap(color):
    """Radial gradient fading from `color` at the centre to transparent."""
    values = []
    locations = [0, .042, .11, .24, .46, .70, 1.]
    for opacity in (1, .91, .61, .36, .156, .052, 0.):
        values.extend((*color, opacity))
    return _gradient(_color_space, (_D * len(values))(*values), (_D * len(locations))(*locations), len(locations))


def glow(ctx, gradient, x, y, radius, power):
    """Paint an additive radial glow centred on (x, y)."""
    save(ctx)
    blend(ctx, 2)  # kCGBlendModeScreen: light adds up instead of covering
    alpha(ctx, power)
    point = CGPoint(x, y)
    radial(ctx, gradient, point, 0, point, radius, 0)
    restore(ctx)


# ---------------------------------------------------------------------------
# Starry night backdrop
# ---------------------------------------------------------------------------
CLOUD_OCTAVES = ((70, .51), (32, .28), (15, .17), (8, .1), (4, .085), (2, .06), (1, .04))
STAR_DENSITY = .0038
STAR_TINT = np.array([.85, .91, 1], dtype='f')
SKY_TINT = np.array([.68, .86, 1.48], dtype='f')
PAPER_TINT = np.array([1., .962, .921])


def _value_noise(rng, x, y, step):
    """Smooth value noise sampled on the point grid (x, y)."""
    a = x / step
    b = y / step
    u = a.astype('i')
    v = b.astype('i')
    fx = a - u
    fy = b - v
    lattice = rng.standard_normal((v.max() + 2, u.max() + 2), dtype='f')
    return (((1 - fx) * lattice[v, u] + fx * lattice[v, u + 1]) * (1 - fy)
            + ((1 - fx) * lattice[v + 1, u] + fx * lattice[v + 1, u + 1]) * fy).astype('f')


def _paint_stars(rgb, rng, w, h, W, H):
    """Scatter tiny soft stars over the sky part of the canvas."""
    for _ in range(int(W * H * STAR_DENSITY)):
        i = int(rng.integers(0, w))
        j = int(rng.integers(0, h))
        radius = rng.uniform(.22, .87) * w / W
        lum = rng.uniform(.18, 1) ** 1.8
        if rng.random() < .055:
            radius *= 1.55
        x0 = max(0, i - int(5 * radius + 2))
        y0 = max(0, j - int(5 * radius + 2))
        yy, xx = np.ogrid[y0:min(h, j + int(5 * radius + 3)), x0:min(w, i + int(5 * radius + 3))]
        d = ((xx - i) ** 2 + (yy - j) ** 2) / (radius * radius)
        light = np.exp(-d) * lum * 220 + np.exp(-d / 11) * lum ** 2 * 22
        rgb[y0:y0 + d.shape[0], x0:x0 + d.shape[1]] += light[:, :, None] * STAR_TINT


def background(w, h, W, H, stage=False):
    """Build the RGBA starfield + moonlit paper backdrop for one canvas."""
    rng = np.random.default_rng(268)
    x = np.arange(w, dtype='f')[None, :] * W / w
    y = np.arange(h, dtype='f')[:, None] * H / h

    def noise(step):
        return _value_noise(rng, x, y, step)

    clouds = sum(noise(step) * weight for step, weight in CLOUD_OCTAVES)
    u = x - W * .5
    v = y - H * .651

    # A silvery band of moonlight follows the vanishing lines of the page.
    across = .69 * u + .725 * v
    along = .725 * u - .69 * v
    border = H * .231 - .53 * u + clouds * 10
    if stage:
        border = .143 * H - .52 * u + clouds * 6
        across = (x - .555 * W) + (.51 if W < 700 else 1.06) * (y - H * .493)
        along = .493 * H - y

    # Sky: deep blue gradient plus a soft glow of moonlight near the horizon.
    sky = 6 + 3 * clouds + np.maximum(0, clouds + .6) ** 2 * 6 * np.exp(-((y + .42 * x - H * .27) / 88) ** 2)
    rgb = sky[:, :, None] * SKY_TINT + [1, 1, 6]

    _paint_stars(rgb, rng, w, h, W, H)

    # Clouds along the horizon: three stacked layers, darker as they go down.
    for offset, shade in ((-31, 1.), (-11, .64), (4, .4)):
        mask = y > border + offset + noise(12) * 4 + noise(3) * 1.7
        value = (np.maximum(0, clouds * 9 + noise(8) * 3 + 8) + 5) * shade
        rgb[mask] = value[mask, None] * [.87, .94, 1.21]

    # Paper: a bright band along the page with grain and vignette.
    grain = rng.normal(0, 1.0, (h, w)).astype('f')
    paper = 12 + 108 * np.exp(-((across - 6) / (168 - .06 * along)) ** 2)
    if stage:
        paper = 12 + 103 * np.exp(-((across - 3) / (245 - .23 * along)) ** 2)
        paper *= 1 + .075 * np.exp(-(across / 93) ** 2)
    paper *= .94 + .042 * clouds + .032 * grain + .024 * noise(1.65)
    paper *= np.clip((y - border - 8) / 128, 0, 1) * .94 + .06
    paper *= 1 - .36 * np.minimum(1, ((u / W) ** 2 + (v / H) ** 2) * 1.9)
    mask = y > border + 8
    rgb[mask] = paper[mask, None] * PAPER_TINT + [1, 1, 3]

    bg = np.empty((h, w, 4), dtype='uint8')
    bg[:, :, :3] = np.clip(rgb, 0, 255)
    bg[:, :, 3] = 255
    return bg


# ---------------------------------------------------------------------------
# Palette and drawing primitives shared by both styles
# ---------------------------------------------------------------------------
INK = (.048, .034, .04, .98)
BRONZE = (.225, .118, .065, 1)
COLORS = [(.96, .45, 1.), (1., .54, .21)]   # glow tint: [0] upper voice (purple), [1] lower voice (orange)
LIGHT = [(1., .82, 1.), (1., .87, .69)]     # core colour of the landed orbs

DEFAULT_TAIL_SECONDS = .34                  # comet tail length; overridden by options['tail']
TAIL_SEGMENTS = 26


def segment(ctx, start, end, line_width, color=INK):
    """Stroke a straight line."""
    stroke(ctx, *color)
    width(ctx, line_width)
    move(ctx, *start)
    line(ctx, *end)
    draw(ctx)


def dot(ctx, x, y, radius, ratio=1, angle=0):
    """Fill an ellipse; `ratio` squashes it vertically, `angle` rotates it (radians)."""
    if angle:
        save(ctx)
        translate(ctx, x, y)
        rotate(ctx, angle)
        ellipse(ctx, CGRect(-radius, -radius * ratio, 2 * radius, 2 * radius * ratio))
        restore(ctx)
    else:
        ellipse(ctx, CGRect(x - radius, y - radius * ratio, 2 * radius, 2 * radius * ratio))


def comet_tail(ctx, path, start, end, line_width, colors, light, segments=TAIL_SEGMENTS):
    """Draw a comet tail along path(t) from `start` (faint tip) to `end` (the ball).

    `path` maps a time-like parameter to (x, y); `line_width` is the width at
    the ball, so the tail tapers from thin and transparent to wide and bright.
    """
    previous = path(start)
    for i in range(1, segments + 1):
        a = i / segments
        point = path(start + (end - start) * a)
        segment(ctx, previous, point, (1 + a * 6) * line_width, (*colors, a * .13))
        segment(ctx, previous, point, (.22 + 2 * a) * line_width, (*light, a * .95))
        previous = point


class Canvas:
    """Pixel buffer + Quartz context whose drawing unit is one point."""

    def __init__(self, width, height, title, subtitle, stage=False):
        self.frame = np.empty((height, width, 4), dtype=np.uint8)
        unit = min(width / 540, height / 650)
        self.W = width / unit
        self.H = height / unit
        self.bg = background(width, height, self.W, self.H, stage)
        self.c = _bitmap_context(self.frame.ctypes.data, width, height, 8, width * 4, _color_space, 16384 + 5)
        if not self.c:
            raise RuntimeError('无法创建 Quartz 画布')
        ctx = self.c
        translate(ctx, 0, height)
        scale(ctx, unit, -unit)
        cap(ctx, 1)
        self.halo = [glowmap(color) for color in COLORS]
        self.title = text_line(title, 'STKaiti', 51, 3, self.W * .85) if title else None
        self.subtitle = text_line(subtitle, 'Baskerville', 17, 1.35, self.W * .77) if title and subtitle else None

    def clear(self):
        """Reset the frame to the cached backdrop."""
        self.frame[:] = self.bg

    def rgba(self):
        """Frame bytes in RGBA order, ready to pipe into FFmpeg."""
        return memoryview(self.frame).cast('B')

    def header(self, opacity):
        """Title card used by the classic style (fades with `opacity`)."""
        if not self.title or opacity <= 0:
            return
        ctx = self.c
        x = self.W * .5
        y = self.H * .293
        save(ctx)
        alpha(ctx, opacity)
        for text, dy in ((self.title, 0), (self.subtitle, 34)):
            if not text:
                continue
            label(ctx, text, x + 1.4, y + dy + 2, (0, 0, 0, .84))
            label(ctx, text, x, y + dy, (1, .973, .945, 1 if not dy else .85))
        restore(ctx)
