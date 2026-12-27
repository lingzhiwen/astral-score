# SPDX-License-Identifier: GPL-3.0-or-later
"""Stage style ("纵深双谱 · 跳珠").

A portrait grand staff drawn with a single projective camera.  Each hit is
announced by ball(s) that hop from the previous hit along a parabola and land
on the staff, where they keep glowing.  A chord played by one hand uses two
balls, the same rule as the classic style.
"""
import bisect
import math

import numpy as np

from ink import (COLORS, DEFAULT_TAIL_SECONDS, INK, LIGHT, TAIL_SEGMENTS, Canvas, area, comet_tail,
                 curve, dot, draw, fill, flush, glow, label, line, move, segment, stroke, text_line, width)
from music import NO_STEM_BEATS, timeline

GOLD = (.395, .239, .058, 1)
NOTES = ((.976, .74, 1.), (1., .731, .46))      # landed orb body colour per voice
ORBS = ((1., .893, 1.), (1., .952, .775))       # highlight colour per voice
STAFF_MIDDLE = (-106, 106)     # centre line of each staff: [0] upper, [1] lower
LINE_SPACING = 12.5
STAFF_EXTENT = 131             # half height of the staff block drawn by `draw_staff`

# Bounce tuning (stage style).
BOUNCE_MAX_SECONDS = .86       # longest hop between two hits
FIRST_BOUNCE_SECONDS = .55     # hop length used before the very first hit
BOUNCE_MIN_LIFT = 7
BOUNCE_LIFT_GAIN = 64
BOUNCE_MAX_LIFT = 52
DROP_HEIGHT = 44               # extra drop-in when the ball comes from off-staff
TAIL_MAX_FRACTION = .62        # stage hops are short; keep the tail inside the arc


def polygon(ctx, points, color):
    """Fill a closed polygon given by its corner points."""
    fill(ctx, *color)
    move(ctx, *points[0])
    for point in points[1:]:
        line(ctx, *point)
    area(ctx)


def ease(x):
    """Smoothstep easing on [0, 1]."""
    u = min(1., max(0., x))
    return u * u * (3 - 2 * u)


def travel(sides, end, base, adaptive):
    """Build the scroll-clock function position(t).

    The scroll speed follows a smoothed density field: dense passages get more
    staff spacing, never less than `base`.  Every voice, bar line and the
    camera read the same clock, so spacing changes never move a landing off
    its beat.
    """
    times = np.arange(-6, end + 8, .1)
    rate = np.full_like(times, base)
    if adaptive:
        for _, hit_times in sides:
            for a, b in zip(hit_times, hit_times[1:]):
                if b - a > .20:
                    continue
                target = min(base * 2.35, 18 / max(.055, b - a))
                if target <= base:
                    continue
                i = max(0, int((a + 5) * 10))
                j = i + 23
                ramp = np.clip((1.02 - np.abs(times[i:j] - (a + b) * .5)) / .84, 0, 1)
                rate[i:j] = np.maximum(rate[i:j], base + (target - base) * ramp * ramp * (3 - 2 * ramp))
    distances = np.cumsum(rate) * .1
    return lambda x: float(np.interp(x, times, distances))


class Stage(Canvas):
    """Frame renderer for the stage (perspective) style."""

    def __init__(self, options, notes, ppq):
        super().__init__(options['w'], options['h'], '', '', stage=True)
        self.options = options
        self.sides = [timeline(notes, ppq, side) for side in range(2)]

        wide = self.W > 700
        self.cx = self.W * (.52 if wide else .557)
        self.cy = self.H * (.575 if wide else .49)
        self.dx = 1.06 if wide else .51
        self.depth = self.H * (1.13 if wide else .64) / options['depth']
        self.s = 1.14 if wide else min(1., self.H / 850 + .015)

        last_time = max(note.off for note in notes)
        self.position = travel(self.sides, last_time, options['scroll'] * 1.22, options['adaptive'])
        self.first = self.position(notes[0].t) - 92
        self.last = self.position(last_time) + 29
        self.bars = [self.position(t) for t in options.get('grid', [])
                     if self.first + 98 < self.position(t) < self.last - 22]
        self._layout_hits()

        if options['title']:
            latin = options['title'].isascii()
            face = 'AvenirNext-HeavyItalic' if latin else 'STKaiti'
            self.title = text_line(options['title'], face, 51 if latin else 56, 2.8, min(482, self.W * .89))
            self.subtitle = (text_line(options['subtitle'], 'SnellRoundhand', 28, 1.15, min(400, self.W * .75))
                             if options['subtitle'] else None)
        self.white = (1., .985, .965)

    def _layout_hits(self):
        """Attach scroll positions, enlarge staff offsets and straighten beamed stems."""
        self.lookup = []
        for hits, times in self.sides:
            self.lookup.append([self.position(t) for t in times])
            for hit in hits:
                hit.dist = self.position(hit.t)
                hit.v = [v * 1.25 for v in hit.v]
                hit.stem = max(hit.v) + 41
            for i, hit in enumerate(hits):
                if not hit.links or hit.prev:
                    continue
                end = i + 1
                while end < len(hits) - 1 and hits[end].links:
                    end += 1
                group = hits[i:end + 1]
                slope = max(-12, min(12, group[-1].stem - hit.stem)) / (group[-1].dist - hit.dist)
                top = max(member.stem - (member.dist - hit.dist) * slope for member in group)
                for member in group:
                    member.stem = top + (member.dist - hit.dist) * slope

    # --- Projection ------------------------------------------------------------
    def xy(self, u, v):
        """Project staff coordinates (u = distance along the scroll, v = staff offset)."""
        k = 1 / max(.29, 1 + u / self.depth)
        v *= self.s
        return self.cx + (self.dx * u + v) * k, self.cy + (-u + .074 * v) * k

    def point(self, hit, v):
        """Screen position (x, y, k) of `hit` at staff offset v."""
        u = hit.dist - self.now
        x, y = self.xy(u, self.mid(hit.side) + v)
        return x, y, self.s / max(.29, 1 + u / self.depth)

    @staticmethod
    def mid(side):
        return STAFF_MIDDLE[side]

    def block(self, u0, u1, v0, v1, color):
        p = self.xy
        polygon(self.c, (p(u0, v0), p(u1, v0), p(u1, v1), p(u0, v1)), color)

    # --- Staff and opening keybed -------------------------------------------------
    def draw_start_page(self, u):
        """Draw the foreshortened ivory keys, both clefs and the opening barline at u."""
        ctx = self.c
        p = self.xy
        if u < -self.depth * .62 or p(u, -150)[1] > self.H + 100:
            return

        # Two octaves of foreshortened ivory keys at the beginning of the scroll.
        for middle in STAFF_MIDDLE:
            for i in range(10):
                a = u - 20 - 15 * i
                self.block(a, a - 15, middle - 40, middle + 40, (.071, .057, .055, 1))
                self.block(a - .7, a - 14.4, middle - 39.25, middle + 39.25, (.71, .68, .64, 1))
            for i in (1, 2, 4, 5, 6, 8, 9):
                a = u - 20 - 15 * i
                self.block(a + 4, a - 4, middle - 12, middle + 40, (.025, .02, .03, 1))

        # Draw both clefs directly on the paper instead of relying on a music font.
        k = self.s / max(.3, 1 + (u + 21) / self.depth)
        for dv, color, weight in ((1.3, (.075, .041, .01, .85), 4.3), (0, GOLD, 3.25)):
            def treble(x, y, dv=dv):
                return p(u + 23 + x, -106 + y + dv)

            stroke(ctx, *color)
            width(ctx, weight * k)
            move(ctx, *treble(1, 18))
            curve(ctx, *treble(13, 12), *treble(7, -4), *treble(-3, 4))
            curve(ctx, *treble(-18, 17), *treble(9, 32), *treble(12, 12))
            curve(ctx, *treble(19, -8), *treble(-13, -20), *treble(-3, -41))
            curve(ctx, *treble(15, -29), *treble(3, -8), *treble(1, 4))
            curve(ctx, *treble(-2, 30), *treble(-5, 45), *treble(-13, 34))
            draw(ctx)

            def bass(x, y, dv=dv):
                return p(u + 24 + x, 106 + y + dv)

            move(ctx, *bass(-5, -12))
            curve(ctx, *bass(-16, -26), *bass(6, -30), *bass(6, -12))
            curve(ctx, *bass(6, 4), *bass(-3, 14), *bass(-13, 18))
            draw(ctx)
            fill(ctx, *color)
            dot(ctx, *bass(-6, -12), k * 4.5, .82)
            for y in (-18, -6):
                dot(ctx, *bass(13, y), k * 2.1)

        # Gold ornaments either side of the staff and the long opening barline.
        for middle in STAFF_MIDDLE:
            for i in (-1, 1):
                a = u + 54
                v = middle + 10 * i
                self.block(a - 6, a + 5, v - 6, v + 6, GOLD)
                self.block(a - 2, a + 1, v - 3, v + 3, INK)
        stroke(ctx, *INK)
        width(ctx, k * 1.9)
        move(ctx, *p(u - 3, -STAFF_EXTENT))
        curve(ctx, *p(u - 13, -93), *p(u + 1, -14), *p(u - 11, 0))
        curve(ctx, *p(u + 1, 14), *p(u - 13, 93), *p(u - 3, STAFF_EXTENT))
        draw(ctx)

    def draw_staff(self, lo, hi):
        """Draw staff lines, bar lines and the opening / closing bars within [lo, hi]."""
        ctx = self.c
        p = self.xy
        left = self.first - self.now
        right = self.last - self.now
        if left > hi or right < lo:
            return
        for middle in STAFF_MIDDLE:
            for i in range(-2, 3):
                v = middle + i * LINE_SPACING
                self.block(max(lo, left), min(hi, right), v - .76, v + .76, (.027, .019, .024, .97))
        if self.options['bars']:
            for u in self.bars[bisect.bisect_left(self.bars, lo + self.now):bisect.bisect_right(self.bars, hi + self.now)]:
                d = u - self.now
                segment(ctx, p(d, -STAFF_EXTENT), p(d, STAFF_EXTENT), 1.35 * self.s / (1 + d / self.depth), INK)
        if lo <= left < hi:
            segment(ctx, p(left, -STAFF_EXTENT), p(left, STAFF_EXTENT), 1.8 * self.s / (1 + left / self.depth), INK)
            if self.options['keybed']:
                self.draw_start_page(left)
        if lo <= right < hi:
            self.block(right - 2, right + 2, -STAFF_EXTENT, STAFF_EXTENT, INK)
            self.block(right - 7, right - 6, -STAFF_EXTENT, STAFF_EXTENT, INK)

    # --- Notes on the staff -------------------------------------------------------
    def draw_notes(self, hit):
        """Draw ledger lines, stem, beams and note heads of one hit."""
        ctx = self.c
        u = hit.dist - self.now
        middle = self.mid(hit.side)
        x, y, k = self.point(hit, 0)
        if not (-195 * k < x < self.W + 195 * k and -25 < y < self.H + 40):
            return

        def p(du, dv):
            return self.xy(u + du, middle + dv)

        # Landing pads and stems sit on the same plane as the perspective staff.
        for sign, bound in ((1, max(hit.v)), (-1, -min(hit.v))):
            for i in range(3, int(bound / LINE_SPACING) + 1):
                v = i * LINE_SPACING * sign
                segment(ctx, p(-10, v), p(10, v), 1.26 * k)
        if hit.beats < NO_STEM_BEATS:
            segment(ctx, p(-4, min(hit.v)), p(-4, hit.stem), 1.48 * k)
            for z in range(hit.links):
                v = hit.stem - 7 * z
                v2 = hit.next.stem - 7 * z
                d = hit.next.dist - hit.dist
                for offset, color in ((1.3, (.08, .045, .016, .91)), (0, GOLD)):
                    polygon(ctx, [p(-4, v + offset), p(d - 4, v2 + offset),
                                  p(d - 4, v2 - 5 + offset), p(-4, v - 5 + offset)], color)
            for z in range(max(hit.prev, hit.links), hit.beams):
                v = hit.stem - 7 * z
                stroke(ctx, *GOLD)
                width(ctx, k * 3.3)
                move(ctx, *p(-4, v))
                curve(ctx, *p(2, v - 4), *p(1, v - 10), *p(10, v - 14))
                draw(ctx)
        for note, v in zip(hit.notes, hit.v):
            x, y = p(0, v)
            r = k * 7.5
            if k > .47:
                fill(ctx, .025, .016, .016, .43)
                dot(ctx, x + .85 * k, y + 2.35 * k, r * 1.05, .64, .16)
            fill(ctx, *INK)
            dot(ctx, x, y, r, .655, .16)
            if hit.beats >= 1.85:
                fill(ctx, .36, .34, .34, 1)
                dot(ctx, x, y, r * .70, .46, .18)
            if note.pitch % 12 in (1, 3, 6, 8, 10) and k > .49:
                for off in (-2.15, 2.15):
                    segment(ctx, p(-14 + off, v - 7), p(-14 + off, v + 7), 1.03 * k)
                    segment(ctx, p(-18, v + off + .9), p(-10, v + off - .9), 1.4 * k)

    # --- Glow ---------------------------------------------------------------------
    def draw_glow(self, hit):
        """Glowing orb(s) left on the landing pads after a hit."""
        ctx = self.c
        side = hit.side
        age = self.t - hit.t
        fade = 1 if self.options['retain'] else 1 - ease(age / self.options['linger'])
        if fade <= 0:
            return
        punch = math.exp(-age * 12)
        strength = self.options['glow']
        intensity = .64 + .35 * hit.vel
        for v in hit.ball_positions():
            x, y, k = self.point(hit, v)
            r = k * (7.55 + 1.05 * punch)
            if x < -45 or x > self.W + 45 or y > self.H + 54:
                continue
            if strength:
                glow(ctx, self.halo[side], x, y, 4.3 * r, min(1, fade * strength * (.46 + .28 * punch) * intensity))
                glow(ctx, self.halo[side], x, y, r * 1.72, min(1, fade * strength * .84))
            fill(ctx, *NOTES[side], fade * .98)
            dot(ctx, x, y - .6 * k, r, .68, .16)
            fill(ctx, *ORBS[side], fade * (.34 + .59 * punch))
            dot(ctx, x - .42 * k, y - 1.62 * k, r * .78, .59, .17)

    # --- Bouncing balls -------------------------------------------------------------
    def draw_bounce(self, hits, times):
        """Draw the ball(s) hopping towards the next hit, with a comet trail."""
        index = bisect.bisect_right(times, self.t)
        if index == len(hits):
            return
        ctx = self.c
        future = hits[index]
        side = future.side
        prev = hits[index - 1] if index else None
        gap = future.t - prev.t if prev else FIRST_BOUNCE_SECONDS
        launch = future.t - min(BOUNCE_MAX_SECONDS, gap)
        if self.t < launch:
            return
        flight = future.t - launch
        t = (self.t - launch) / flight
        arc = 4 * t * (1 - t)
        lift = self.options['jump'] * min(BOUNCE_MAX_LIFT, BOUNCE_MIN_LIFT + BOUNCE_LIFT_GAIN * flight)

        anchors = future.ball_positions()
        targets = anchors if self.options['poly'] else anchors[:1]
        sources = prev.ball_positions() if prev else []
        tail_seconds = max(0.0, float(self.options.get('tail', DEFAULT_TAIL_SECONDS)))

        for i, v in enumerate(targets):
            x1, y1, k1 = self.point(future, v)
            if prev and gap <= BOUNCE_MAX_SECONDS:
                x0, y0, k0 = self.point(prev, sources[min(i, len(sources) - 1)])
            else:
                x0 = x1 - self.dx * (future.dist - self.now)
                y0 = self.cy + (v + self.mid(side)) * .074 * self.s + 8
                k0 = self.s

            def position(u, x0=x0, y0=y0, x1=x1, y1=y1, k0=k0, k1=k1):
                """Ball centre at normalised flight time u (0 = launch, 1 = landing)."""
                k = k0 * (1 - u) + k1 * u
                r = 6.05 * k
                bounce = 4 * u * (1 - u)
                x = x0 + (x1 - x0) * u
                ground = y0 + (y1 - y0) * u
                y = ground - lift * bounce * k - r * (.47 + .2 * bounce)
                if gap > BOUNCE_MAX_SECONDS or prev is None:
                    y -= DROP_HEIGHT * (1 - u) ** 2
                return x, y

            x, y = position(t)
            k = k0 * (1 - t) + k1 * t
            r = 6.05 * k
            ground = y0 + (y1 - y0) * t
            if tail_seconds > 0:
                tail_start = max(0.0, t - min(TAIL_MAX_FRACTION, tail_seconds / flight))
                comet_tail(ctx, position, tail_start, t, r / 2.62, COLORS[side], LIGHT[side], TAIL_SEGMENTS)
            fill(ctx, .075, .044, .055, .24 * (1 - .7 * arc))
            dot(ctx, x + 2, ground + 2, r, .37)
            if self.options['glow']:
                glow(ctx, self.halo[side], x, y, 3.75 * r, min(.95, .61 * self.options['glow']))
            fill(ctx, *NOTES[side], 1)
            dot(ctx, x, y, r, 1 - .12 * (1 - arc) ** 3)
            fill(ctx, *ORBS[side], 1)
            dot(ctx, x - r * .06, y - r * .12, r * .90, .98)
            fill(ctx, 1, 1, 1, .78)
            dot(ctx, x - r * .29, y - r * .36, r * .27)

    # --- Title card -------------------------------------------------------------------
    def draw_caption(self, t):
        """Fade the title and subtitle in, with the optional headphone doodle."""
        if not self.title:
            return
        ctx = self.c
        x = self.W / 2
        y = self.H * .236
        duration = self.options['title_seconds']
        a = ease((t + .55) / .64) * (1 if self.options['hold'] else ease((duration - t) / .9))
        if not a:
            return
        if self.options['intro'] and t < duration:
            opacity = a * ease((duration - t) / 1.15)
            cy = y - 91
            stroke(ctx, 1, 1, 1, opacity)
            width(ctx, 5)
            move(ctx, x - 29, cy)
            curve(ctx, x - 29, cy - 40, x + 29, cy - 40, x + 29, cy)
            draw(ctx)
            for sign in (-1, 1):
                side = x + 28 * sign
                segment(ctx, (side, cy + 1), (side - sign * 1.3, cy + 15), 10, (1, 1, 1, opacity))
        for text, dy in ((self.title, 0), (self.subtitle, 39)):
            if text:
                label(ctx, text, x + 1.4, y + dy + 2, (0, 0, 0, .78 * a))
                label(ctx, text, x, y + dy, (*self.white, a))

    # --- Frame -------------------------------------------------------------------------
    def render(self, t):
        self.t = t
        self.now = self.position(t)
        self.clear()
        lo = -self.depth * (self.H - self.cy + 80) / (self.depth + self.H - self.cy + 80)
        hi = self.depth * 5.4
        self.draw_staff(lo, hi)
        for side, (hits, times) in enumerate(self.sides):
            axis = self.lookup[side]
            a = bisect.bisect_left(axis, self.now + lo)
            b = bisect.bisect_right(axis, self.now + hi)
            for hit in reversed(hits[a:b]):
                self.draw_notes(hit)
            for hit in hits[a:bisect.bisect_right(times, t)]:
                self.draw_glow(hit)
            self.draw_bounce(hits, times)
        self.draw_caption(t)
        flush(self.c)
        return self.rgba()
