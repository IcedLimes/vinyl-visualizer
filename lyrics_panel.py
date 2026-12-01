"""The lyrics panel: a pane of frosted glass under the record, with the
song's lyrics going by line by line. The line being sung is bright, the ones
coming up dimmer and the ones sung dimmer still, like the lyrics view in
Spotify and YouTube Music; the panel glides from one line to the next.

The glass is a tint, a sheen and a little grain, drawn here. The frosting,
the blur of whatever is behind it, is the compositor's (see the README: a
Hyprland layer rule), since an app can't see what's behind its window.
"""

import bisect
import math

import cairo
import gi
import numpy as np

gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Pango, PangoCairo  # noqa: E402

FONT = "Inter Display, Inter, Cantarell, Sans Bold"
ROWS = 5                # rows of text the panel shows, unless set otherwise
MIN_ROWS, MAX_ROWS = 2, 15
FOCUS = 0.42            # where the line being sung sits, from the top of the text
LEAD = 0.1              # s: start gliding to a line just before it's sung
TINT = 0.42             # the glass's opacity
UPCOMING, SUNG = 0.42, 0.22  # line opacities next to the one being sung, on the glass
# Without the glass they're solid greys instead (this far from the outline's
# color to the text's): see-through white over a light wallpaper stays white.
SOLID_UPCOMING, SOLID_SUNG = 0.62, 0.45
GLIDE, GLOW, FADE = 0.16, 0.08, 0.3  # seconds: line to line, highlight, panel in/out
POP, POP_TIME = 0.12, 0.07   # the line under the pointer grows this much, this quickly


def font_px(radius):
    """Lyrics text size for a record of this radius."""
    return max(12.0, min(30.0, radius * 0.125))


def panel_height(radius, rows=ROWS):
    """The panel's height, with the gap above it, for a record of this radius."""
    px = font_px(radius)
    return round(rows * px * 1.35 + 2 * _pad(px)) + _gap(px)


def _pad(px):
    return round(px * 0.8)


def _gap(px):
    return round(px * 0.5)


class LyricsPanel:
    def __init__(self):
        self.lines = ()
        self.alpha = 0.0        # the panel fades in once there are lyrics...
        self._shown = 0.0       # ...to this: 1 with lyrics, 0 without, kept while loading
        self._ink = 0.0         # the text's opacity: new lyrics fade in
        self._times = []
        self._current = -1      # the line being sung; -1 before the first
        self._glow = {}         # line -> how lit it is, 0..1 (eased)
        self._scroll = None     # y of the focus in the text, eased; None: jump there
        self._fonts = None      # (font px, text width) the layouts below are for
        self._layouts = []
        self._tops = []         # each line's top in the text, px
        self._grain, self._grain_pixels = _grain()
        self.hover = -1         # the line under the pointer, or -1
        self._pop = {}          # line -> how far it has popped out, 0..1 (eased)
        self._box = None        # (x, y, w, h, focus) of the text when last drawn
        self._line_gap = 0.0    # px between two lines

    def set_lines(self, lines):
        """New lyrics (a tuple of lyrics.Line); () for none; None while
        they're being looked up, which keeps the glass as it is meanwhile, so
        it doesn't blink between two songs that both have lyrics."""
        if lines is not None:
            self._shown = 1.0 if lines else 0.0
        self.lines = lines or ()
        self._ink = 0.0
        self._times = [line.time for line in self.lines]
        self._current = -1
        self._glow = {}
        self._scroll = None
        self._fonts = None
        self._layouts, self._tops = [], []  # laid out again at the next draw
        self.hover, self._pop = -1, {}

    @property
    def settled(self):
        """Nothing is moving: it can be drawn less often."""
        return (self.alpha == self._shown and self._ink in (0.0, 1.0)
                and all(g in (0.0, 1.0) for g in self._glow.values())
                and all(p in (0.0, 1.0) for p in self._pop.values())
                and (self._scroll is None or not self._layouts
                     or abs(self._scroll - self._focus_y()) < 0.5))

    def update(self, position, dt):
        """Moves on to the line sung at `position` (s into the track as heard)."""
        self.alpha = _ease(self.alpha, self._shown, dt, FADE)
        self._ink = _ease(self._ink, 1.0 if self.lines else 0.0, dt, FADE)
        self._current = bisect.bisect_right(self._times, position + LEAD) - 1
        for i in set(self._glow) | ({self._current} if self._current >= 0 else set()):
            lit = _ease(self._glow.get(i, 0.0), 1.0 if i == self._current else 0.0, dt, GLOW)
            if lit or i == self._current:
                self._glow[i] = lit
            else:
                del self._glow[i]
        for i in set(self._pop) | ({self.hover} if self.hover >= 0 else set()):
            popped = _ease(self._pop.get(i, 0.0), 1.0 if i == self.hover else 0.0, dt, POP_TIME)
            if popped or i == self.hover:
                self._pop[i] = popped
            else:
                del self._pop[i]
        if self._layouts and self._scroll is not None:
            self._scroll = _ease(self._scroll, self._focus_y(), dt, GLIDE, 0.05)

    def contains(self, px, py):
        """Whether (px, py) is on the panel, as it was last drawn."""
        if not self._box or self.alpha < 0.05:
            return False
        x, y, w, h, _focus = self._box
        return x <= px < x + w and y <= py < y + h

    def line_at(self, px, py):
        """The line drawn at (px, py), or -1: the gaps between lines count
        toward the nearer one, so the pointer never falls between two."""
        if not self.contains(px, py) or not self._layouts or self._scroll is None:
            return -1
        _x, y, _w, h, focus = self._box
        half_gap = self._line_gap / 2
        for i, layout in enumerate(self._layouts):
            top = focus + self._tops[i] - self._scroll
            height = layout.get_pixel_extents()[1].height
            if top - half_gap <= py < top + height + half_gap:
                return i
        return -1

    def draw(self, cr, box, px, tint, ink, opacity, glass=True, text_opacity=1.0):
        """Draws the panel in box (x, y, w, h of the whole area, the gap
        above it included), with lyrics at px, glass tinted `tint` and text
        in `ink` (rgb tuples). Without glass, the lyrics float on their own,
        outlined in `tint` so they stay readable over whatever is behind.
        text_opacity makes the lyrics see-through, outline and all."""
        a = self.alpha * opacity
        if a < 0.005:
            return
        x, y, w, h = box
        gap, pad = _gap(px), _pad(px)
        y, h = y + gap, h - gap
        self._lay_out(px, w - 2 * pad)
        if self._scroll is None and self._layouts:
            self._scroll = self._focus_y()

        self._box = (x, y, w, h, y + pad + (h - 2 * pad) * FOCUS)
        cr.save()
        _rounded(cr, x + 0.5, y + 0.5, w - 1, h - 1, min(px * 1.1, h / 3))
        cr.clip_preserve()
        if glass:
            cr.set_source_rgba(*tint, TINT * a)
            cr.fill_preserve()
            sheen = cairo.LinearGradient(0, y, 0, y + h * 0.6)
            sheen.add_color_stop_rgba(0, 1, 1, 1, 0.07 * a)
            sheen.add_color_stop_rgba(1, 1, 1, 1, 0)
            cr.set_source(sheen)
            cr.fill_preserve()
            cr.set_source(self._grain)
            cr.paint_with_alpha(0.035 * a)
            cr.set_line_width(1)
            cr.set_source_rgba(1, 1, 1, 0.13 * a)
            cr.stroke()
        else:
            cr.new_path()

        if self._layouts:
            cr.push_group()
            focus = y + pad + (h - 2 * pad) * FOCUS
            for i, layout in enumerate(self._layouts):
                top = focus + self._tops[i] - self._scroll
                height = layout.get_pixel_extents()[1].height
                if top > y + h or top + height < y:
                    continue
                popped = self._pop.get(i, 0.0)
                lit = max(self._glow.get(i, 0.0), popped)
                cr.save()
                if popped:  # grows from its own middle
                    middle = (x + w / 2, top + height / 2)
                    cr.translate(*middle)
                    cr.scale(1 + POP * popped, 1 + POP * popped)
                    cr.translate(-middle[0], -middle[1])
                cr.move_to(x + pad, top)
                if glass:
                    dim = UPCOMING if i > self._current else SUNG
                    cr.set_source_rgba(*ink, (dim + (1 - dim) * lit) * self._ink)
                else:
                    dim = SOLID_UPCOMING if i > self._current else SOLID_SUNG
                    level = dim + (1 - dim) * lit
                    PangoCairo.layout_path(cr, layout)  # a soft dark edge around the letters
                    cr.set_line_join(cairo.LINE_JOIN_ROUND)
                    cr.set_line_width(max(2.0, px * 0.2))
                    cr.set_source_rgba(*tint, 0.45 * self._ink)
                    cr.stroke()
                    cr.move_to(x + pad, top)
                    cr.set_source_rgba(*(t + (k - t) * level for t, k in zip(tint, ink)), self._ink)
                PangoCairo.show_layout(cr, layout)
                cr.restore()
            text = cr.pop_group()
            # lines fade out toward the panel's top and bottom edges
            edge = min(0.3, 1.6 * pad / h)
            fade = cairo.LinearGradient(0, y, 0, y + h)
            for stop, alpha in ((0, 0), (edge, a * text_opacity), (1 - edge, a * text_opacity),
                                (1, 0)):
                fade.add_color_stop_rgba(stop, 0, 0, 0, alpha)
            cr.set_source(text)
            cr.mask(fade)
        cr.restore()

    def _focus_y(self):
        """Where the text should be scrolled to: the middle of the line being
        sung, or of the first line before it starts."""
        i = max(self._current, 0)
        height = self._layouts[i].get_pixel_extents()[1].height
        return self._tops[i] + height / 2

    def _lay_out(self, px, width):
        if self._fonts == (px, width):
            return
        self._fonts = (px, width)
        font = Pango.FontDescription.from_string(FONT)
        font.set_absolute_size(px * Pango.SCALE)
        context = PangoCairo.FontMap.get_default().create_context()
        self._layouts, self._tops, top = [], [], 0.0
        self._line_gap = px * 0.55
        for line in self.lines:
            layout = Pango.Layout.new(context)
            layout.set_font_description(font)
            layout.set_width(max(1, round(width * Pango.SCALE)))
            layout.set_wrap(Pango.WrapMode.WORD_CHAR)
            layout.set_alignment(Pango.Alignment.CENTER)
            layout.set_spacing(round(px * 0.1 * Pango.SCALE))
            layout.set_text(line.text or "♪", -1)
            self._layouts.append(layout)
            self._tops.append(top)
            top += layout.get_pixel_extents()[1].height + self._line_gap
        if self._scroll is not None and self._layouts:
            self._scroll = self._focus_y()  # resized: no glide from the old size


def _ease(value, target, dt, tau, snap=1e-4):
    value += (target - value) * (1 - math.exp(-dt / tau))
    return target if abs(target - value) < snap else value


def _rounded(cr, x, y, w, h, r):
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _grain():
    """A tile of white noise, painted faintly over the glass for its frost."""
    size = 96
    alpha = np.random.default_rng(7).integers(0, 256, (size, size), dtype=np.uint8)
    pixels = bytearray(np.repeat(alpha[:, :, None], 4, axis=2).tobytes())  # premultiplied white
    image = cairo.ImageSurface.create_for_data(pixels, cairo.FORMAT_ARGB32, size, size, size * 4)
    pattern = cairo.SurfacePattern(image)
    pattern.set_extend(cairo.EXTEND_REPEAT)
    return pattern, pixels  # the image draws from pixels: keep them alive with it
