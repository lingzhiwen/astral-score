# SPDX-License-Identifier: GPL-3.0-or-later
"""Group notes into "hits" — the unit both visual styles animate.

A *hit* is everything one hand plays at the same instant: a single note or a
chord.  It knows each note's vertical staff position, the stem / beam layout
and the anchors of the glowing balls (one ball for a single note, exactly two
for a chord).
"""
from dataclasses import dataclass, field
from typing import Optional

from score import Note

SIMULTANEOUS_SECONDS = 0.012     # notes closer than this belong to the same hit
BEAM_WINDOW_SECONDS = 0.85       # hits further apart than this never share a beam
DOUBLE_BEAM_BEATS = 0.32         # sixteenth notes and shorter
SINGLE_BEAM_BEATS = 0.81         # eighth notes and shorter
NO_STEM_BEATS = 3.65             # whole notes and longer are drawn without a stem

# Diatonic step of each pitch class inside an octave: C D E F G A B.
_DIATONIC_STEP = (0, 0, 1, 1, 2, 3, 3, 4, 4, 5, 5, 6)


@dataclass
class Hit:
    """All notes one hand plays at the same moment."""

    t: float
    tick: int
    side: int
    notes: list[Note] = field(default_factory=list)
    links: int = 0               # beams shared with the next hit
    prev: int = 0                # beams shared with the previous hit
    next: Optional['Hit'] = None
    vel: float = 0.0             # 0..1, loudest note of the hit
    beats: float = 0.0           # shortest written duration in the hit
    v: list[float] = field(default_factory=list)   # staff offsets, one per note (same order as notes)
    tip: float = 0.0             # landing anchor of the main ball
    stem: float = 0.0
    beams: int = 0
    dist: float = 0.0            # scroll-clock position (stage style only)

    def finish(self):
        """Compute everything that depends on the collected notes."""
        self.notes.sort(key=lambda note: note.pitch)
        self.vel = max(note.vel for note in self.notes) / 127
        self.beats = min(note.beats for note in self.notes)
        self.v = [self._staff_offset(note) for note in self.notes]
        # Main ball lands on the chord note nearest to the middle of the grand staff:
        # the lowest note for the upper staff, the highest note for the lower staff.
        self.tip = self.v[0] if self.side == 0 else self.v[-1]
        self.stem = max(self.v) + 33
        self.beams = 2 if self.beats < DOUBLE_BEAM_BEATS else (1 if self.beats < SINGLE_BEAM_BEATS else 0)

    def _staff_offset(self, note):
        degree = note.pitch // 12 * 7 + _DIATONIC_STEP[note.pitch % 12]
        base = 41 if self.side == 0 else 29
        return max(-12, min(12, base - degree)) * 5

    def ball_positions(self):
        """Staff offsets (v) where this hit's glowing balls sit.

        A single note keeps one ball.  When one hand plays several notes at once
        (a chord) the hit is shown by exactly two balls: the main ball keeps its
        original anchor `tip` (the chord note nearest the middle of the grand
        staff) and a second ball sits on the opposite end of the chord.
        """
        if not self.v:
            return []
        if len(self.v) == 1:
            return [self.v[0]]
        other_end = min(self.v) if self.side == 0 else max(self.v)
        return [self.tip, other_end]


def timeline(notes, ppq, side):
    """Group the notes of one hand into hits and lay out their beams.

    Returns (hits, times) where times[i] == hits[i].t, ready for bisect.
    """
    hits = []
    for note in notes:
        if note.side != side:
            continue
        if not hits or note.t - hits[-1].t > SIMULTANEOUS_SECONDS:
            hits.append(Hit(note.t, note.tick, note.side))
        last = hits[-1]
        if all(existing.pitch != note.pitch for existing in last.notes):
            last.notes.append(note)
    for hit in hits:
        hit.finish()

    # Link neighbouring hits that can share a beam: same half bar, close in
    # time and short enough to be beamed.
    for current, following in zip(hits, hits[1:]):
        if (current.tick // (2 * ppq) == following.tick // (2 * ppq)
                and following.tick - current.tick <= ppq * .72
                and following.t - current.t < BEAM_WINDOW_SECONDS):
            current.links = following.prev = min(current.beams, following.beams)
            current.next = following

    # Use a common beam for every group rather than joining a zigzag of stem tips.
    start = 0
    while start < len(hits):
        end = start
        while end < len(hits) - 1 and hits[end].links:
            end += 1
        if end > start:
            group = hits[start:end + 1]
            rise = max(-10, min(10, group[-1].stem - group[0].stem))
            slope = rise / (group[-1].t - group[0].t)
            base = max(hit.stem - slope * (hit.t - group[0].t) for hit in group) - 5
            for hit in group:
                hit.stem = base + slope * (hit.t - group[0].t)
        start = end + 1
    return hits, [hit.t for hit in hits]
