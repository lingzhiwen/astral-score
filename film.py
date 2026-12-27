# SPDX-License-Identifier: GPL-3.0-or-later
"""Classic angled-staff style ("经典斜谱 · 流星").

A tilted grand staff in perspective with glowing note heads.  Every hit is
announced by comet ball(s) flying in from the previous hit: a single ball for
a single note, two balls for a chord played by the same hand.
"""
import bisect
import math

from ink import (BRONZE, COLORS, DEFAULT_TAIL_SECONDS, INK, LIGHT, TAIL_SEGMENTS,
                 Canvas, comet_tail, curve, dot, draw, fill, flush, glow, move, segment, stroke, width)
from music import NO_STEM_BEATS, timeline

# --- Geometry (canvas points) ------------------------------------------------
STAFF_GAP = 82                 # distance from the centre line to each staff
LINE_SPACING = 10              # spacing between staff lines
STAFF_CENTER = (-STAFF_GAP, STAFF_GAP)   # [0] upper staff, [1] lower staff
STAFF_COLOR = (.036, .024, .034, .90)
# Staff line segments: (u0, u1, line width), from far behind to far ahead.
STAFF_SEGMENTS = ((-760, -220, 1.43), (-220, 18, 1.06), (18, 314, .91), (314, 650, .71), (650, 2010, .56))
ACCIDENTAL_PITCH_CLASSES = (1, 3, 6, 8, 10)   # C#, D#, F#, G#, A#

# --- Flight tuning -------------------------------------------------------------
LONG_GAP_SECONDS = 2.4         # a longer pause restarts the ball from a resting point
RESTART_FLIGHT_SECONDS = .56   # flight length used after a pause or before the first hit
MAX_JUMP = 110
SECOND_BALL_HEIGHT = .82       # the second ball of a chord jumps a little lower
SECOND_BALL_MAX_LAG = .06      # ... and starts a little later, so the two arcs stay distinct
SECOND_BALL_LAG_FRACTION = .18
TAIL_MAX_FRACTION = .94        # tail never wraps around the whole arc


class Film(Canvas):
    """Frame renderer for the classic angled-staff style."""

    def __init__(self, options, notes, ppq):
        super().__init__(options['w'], options['h'], options['title'], options['subtitle'])
        self.options = options
        self.sides = [timeline(notes, ppq, side) for side in (0, 1)]
        self.speed = options['scroll']
        self.t = 0.0
        narrow = self.W < 700
        self.dx = .748 if narrow else .91
        self.dy = -.682 if narrow else -.44
        self.cx = self.W * .485
        self.cy = self.H * .665
        self.depth = 1280 if narrow else 2200

    # --- Projection ------------------------------------------------------------
    def project(self, u, v):
        """Project staff coordinates to the screen.

        u = distance along the scroll (bigger = further ahead, to the right),
        v = offset across the staff (negative = upper staff).
        Returns (x, y, k) where k is the perspective scale.
        """
        k = 1 / max(.26, 1 + u / self.depth)
        return self.cx + (self.dx * u + .91 * v) * k, self.cy + (self.dy * u + .34 * v) * k, k

    def uv(self, hit, v=None):
        """Staff coordinates of `hit` at offset v (defaults to the main ball anchor)."""
        u = (hit.t - self.t) * self.speed
        return u, STAFF_CENTER[hit.side] + (hit.tip if v is None else v)

    def pt(self, hit, v=None):
        """Screen position (x, y, k) of `hit` at offset v."""
        return self.project(*self.uv(hit, v))

    # --- Staff -----------------------------------------------------------------
    def draw_staff(self, side):
        ctx = self.c
        middle = STAFF_CENTER[side]
        for i in range(-2, 3):
            v = middle + i * LINE_SPACING
            for u0, u1, line_width in STAFF_SEGMENTS:
                segment(ctx, self.project(u0, v)[:2], self.project(u1, v)[:2], line_width, STAFF_COLOR)

    def draw_notes(self, hit):
        """Draw ledger lines, stems, beams, flags, note heads and accidentals of one hit."""
        ctx = self.c
        u, v0 = self.uv(hit, 0)
        x, y, k = self.project(u, v0)
        if not (-145 < x < self.W + 140 and -140 < y < self.H + 140):
            return

        def point(du, dv):
            return self.project(u + du, v0 + dv)[:2]

        def beam(du, dv, du2, dv2, line_width, color=INK):
            segment(ctx, point(du, dv), point(du2, dv2), line_width * k, color)

        # Ledger lines above and below the staff.
        for v in range(30, int(max(hit.v)) + 1, 10):
            beam(-9, v, 9, v, 1.1)
        for v in range(-30, int(min(hit.v)) - 1, -10):
            beam(-9, v, 9, v, 1.1)

        # Stem, beams shared with neighbours, and flags.
        if hit.beats < NO_STEM_BEATS:
            beam(-5, min(hit.v), -5, hit.stem, 1.46)
            for z in range(hit.links):
                start = point(-5, hit.stem - 6 * z)
                un, vn = self.uv(hit.next, hit.next.stem - 6 * z)
                end = self.project(un - 5, vn)[:2]
                segment(ctx, start, end, k * 4.4, INK)
                segment(ctx, start, end, k * 2.9, BRONZE)
            for z in range(max(hit.links, hit.prev), hit.beams):
                v = hit.stem - 6 * z
                stroke(ctx, *BRONZE)
                width(ctx, k * 2.65)
                move(ctx, *point(-5, v))
                curve(ctx, *point(4, v - 4), *point(4, v - 12), *point(13, v - 16))
                draw(ctx)

        # Note heads (hollow centre for long notes) and accidentals.
        for note, v in zip(hit.notes, hit.v):
            x, y = point(0, v)
            fill(ctx, *INK)
            dot(ctx, x, y, 5.8 * k, .74, -.16)
            if note.beats >= 1.8:
                fill(ctx, .44, .415, .395, 1)
                dot(ctx, x, y, 3.8 * k, .49, -.32)
            if note.pitch % 12 in ACCIDENTAL_PITCH_CLASSES:
                for off in (-1.9, 1.9):
                    beam(-14 + off, v - 7, -14 + off, v + 7, 1.04)
                    beam(-18, v + off + .9, -10, v + off - .9, 1.6)

    # --- Lights ------------------------------------------------------------------
    def draw_glow(self, hit):
        """Afterglow orbs left on the staff after a hit has landed."""
        ctx = self.c
        side = hit.side
        age = self.t - hit.t
        linger = self.options['linger']
        if not 0 <= age < linger:
            return
        fade = 1 - (age / linger) ** 1.45
        power = min(1, (.62 + hit.vel * .4) * fade + .27 * math.exp(-age * 7))
        for v in hit.ball_positions():
            x, y, k = self.pt(hit, v)
            if x < -60 or y > self.H + 60:
                continue
            r = k * (5.55 + 1.9 * math.exp(-age * 10))
            glow(ctx, self.halo[side], x, y, 10 * r, power * .84)
            glow(ctx, self.halo[side], x, y, 2.9 * r, power * .91)
            fill(ctx, *LIGHT[side], power)
            dot(ctx, x, y, r, .76, -.2)
            if age < .24:
                fill(ctx, 1, .99, .96, (1 - age / .24) * .95)
                dot(ctx, x, y, r * .69, .71, -.2)

    def draw_flight(self, hits, times):
        """Draw the comet ball(s) travelling towards the next hit.

        A chord gets two balls: ball 0 keeps the original anchor and arc, ball 1
        heads for the other end of the chord with a slightly lower, later arc.
        """
        index = bisect.bisect_right(times, self.t)
        if index == len(hits):
            return
        nxt = hits[index]
        side = nxt.side
        ctx = self.c
        finish = nxt.t
        if index:
            old = hits[index - 1]
            start = old.t
            if finish - start > LONG_GAP_SECONDS:
                start = finish - RESTART_FLIGHT_SECONDS
                old = None
        else:
            start = finish - RESTART_FLIGHT_SECONDS
            old = None
        if self.t < start:
            return

        duration = finish - start
        targets = nxt.ball_positions()
        sources = old.ball_positions() if old is not None else []
        jump = min(MAX_JUMP, 13 + math.sqrt(duration) * 45) * self.options['jump']
        tail_seconds = max(0.0, float(self.options.get('tail', DEFAULT_TAIL_SECONDS)))

        for ball, target_v in enumerate(targets):
            lag = 0.0 if ball == 0 else min(SECOND_BALL_MAX_LAG, duration * SECOND_BALL_LAG_FRACTION)
            local = (self.t - start - lag) / (duration - lag)
            if local < 0:
                continue
            p = min(1.0, local)
            x1, y1, k1 = self.pt(nxt, target_v)
            if sources:
                x0, y0, k0 = self.pt(old, sources[min(ball, len(sources) - 1)])
            else:
                x0, y0, k0 = x1 - 46, y1 + 38, k1
            height = jump * (1.0 if ball == 0 else SECOND_BALL_HEIGHT)

            def path(t, x0=x0, y0=y0, x1=x1, y1=y1, height=height):
                lift = 4 * t * (1 - t) * height
                return x0 + (x1 - x0) * t + .105 * lift, y0 + (y1 - y0) * t - lift

            x, y = path(p)
            k = k0 + (k1 - k0) * p
            if tail_seconds > 0:
                tail_start = max(0.0, p - min(TAIL_MAX_FRACTION, tail_seconds / duration))
                comet_tail(ctx, path, tail_start, p, k, COLORS[side], LIGHT[side], TAIL_SEGMENTS)
            glow(ctx, self.halo[side], x, y, k * 29, .88)
            fill(ctx, 1, .98, 1, 1)
            dot(ctx, x, y, k * 2.62)

    # --- Frame -------------------------------------------------------------------
    def render(self, t):
        self.t = t
        self.clear()
        self.draw_staff(0)
        self.draw_staff(1)
        for side, (hits, times) in enumerate(self.sides):
            first = bisect.bisect_left(times, t - 790 / self.speed)
            last = bisect.bisect_right(times, t + min(1900, self.W * 2.0) / self.speed)
            for hit in hits[first:last]:
                self.draw_notes(hit)
            glow_from = bisect.bisect_left(times, t - self.options['linger'])
            for hit in hits[glow_from:bisect.bisect_right(times, t)]:
                self.draw_glow(hit)
            self.draw_flight(hits, times)
        self.header(1 if self.options['hold'] else max(0, min(1, (4.5 - t) * 1.6)))
        flush(self.c)
        return self.rgba()
