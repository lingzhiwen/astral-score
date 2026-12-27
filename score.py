# SPDX-License-Identifier: GPL-3.0-or-later
"""Standard MIDI file parsing and the built-in fallback piano synth.

No external sequencer or sound bank is required.  `read()` turns a .mid/.midi
file into a list of `Note` objects with absolute times in seconds, grouped by
hand (`side`: 0 = upper staff / right hand, 1 = lower staff / left hand).
`piano()` renders a light additive piano WAV when no sample bank is used.
"""
import bisect
import collections
import math
import wave
from dataclasses import dataclass
from pathlib import Path

MAX_FILE_BYTES = 64_000_000
MAX_DURATION_SECONDS = 7200
MAX_GRID_LINES = 50_000
DEFAULT_TEMPO = 500_000          # microseconds per quarter note (120 BPM)
PERCUSSION_CHANNEL = 9           # MIDI channel 10 is drums; those notes are ignored
MIN_NOTE_SECONDS = 0.045         # shortest time a note is kept audible


@dataclass
class Note:
    """One sounding note: tick fields come from the file, time fields are seconds."""

    tick: int
    end: int
    release: int
    pitch: int
    vel: int
    track: int
    channel: int
    side: int = 0        # 0 = upper staff / right hand, 1 = lower staff / left hand
    t: float = 0.0       # start time in seconds
    off: float = 0.0     # time the sound stops (after key release and pedal)
    beats: float = 0.0   # written length in quarter notes


class MidiStream:
    """Cursor over a bytes buffer with the primitives a MIDI file needs."""

    def __init__(self, data):
        self.data = data
        self.pos = 0

    def take(self, count):
        start = self.pos
        self.pos += count
        if self.pos > len(self.data):
            raise ValueError('MIDI 文件不完整')
        return self.data[start:self.pos]

    def byte(self):
        return self.take(1)[0]

    def number(self, size):
        return int.from_bytes(self.take(size), 'big')

    def vlq(self):
        """Variable-length quantity, used for delta times and meta lengths."""
        value = 0
        for _ in range(4):
            b = self.byte()
            value = (value << 7) | (b & 0x7F)
            if b < 0x80:
                return value
        raise ValueError('MIDI 变长数值错误')


# ---------------------------------------------------------------------------
# MIDI file parsing
# ---------------------------------------------------------------------------
def _read_header(stream):
    """Parse the MThd chunk; returns (format, track_count, ticks_per_quarter)."""
    if stream.take(4) != b'MThd':
        raise ValueError('请选择标准 MIDI 文件（.mid 或 .midi）')
    header = MidiStream(stream.take(stream.number(4)))
    fmt, track_count, ppq = header.number(2), header.number(2), header.number(2)
    if fmt not in (0, 1) or not 0 < ppq < 32768:
        raise ValueError('仅支持标准 MIDI 0/1 和 PPQ 时间制，请先用编曲软件转换')
    return fmt, track_count, ppq


def _read_track(stream, track_index, tempo_events, signatures, events):
    """Parse one MTrk chunk into `events`, collecting tempo and time signatures.

    Returns the last tick seen in the track.  Only events that matter for the
    visuals are kept: note on/off and the sustain / all-notes / all-sound
    controllers, on non-percussion channels.
    """
    while True:
        tag = stream.take(4)
        chunk = stream.take(stream.number(4))
        if tag == b'MTrk':
            break
    track = MidiStream(chunk)
    tick = 0
    last_tick = 0
    running = None
    while track.pos < len(chunk):
        tick += track.vlq()
        last_tick = max(last_tick, tick)
        status = track.byte()
        if status < 0x80:                       # running status: reuse previous status byte
            if running is None:
                raise ValueError('无效的 MIDI 事件')
            track.pos -= 1
            status = running
        if status == 0xFF:                      # meta event
            kind = track.byte()
            payload = track.take(track.vlq())
            running = None
            if kind == 0x51 and len(payload) == 3 and any(payload):
                tempo_events.append((tick, int.from_bytes(payload, 'big')))
            if kind == 0x58 and len(payload) >= 2 and payload[0] and payload[1] <= 6:
                signatures[tick] = (payload[0], 1 << payload[1])
            if kind == 0x2F:                    # end of track
                break
        elif status in (0xF0, 0xF7):            # sysex
            track.take(track.vlq())
            running = None
        elif status < 0xF0:                     # channel message
            running = status
            kind = status >> 4
            channel = status & 0x0F
            data1 = track.byte()
            data2 = 0 if kind in (12, 13) else track.byte()   # program change / channel pressure: one data byte
            if max(data1, data2) > 127:
                raise ValueError('无效的 MIDI 通道数据')
            wanted = kind in (8, 9) or (kind == 11 and data1 in (64, 120, 123))
            if channel != PERCUSSION_CHANNEL and wanted:
                events.append((tick, track_index, channel, kind, data1, data2))
        else:
            raise ValueError('无法解析 MIDI 系统事件')
    return last_tick


def _tempo_map(tempo_events, ppq, speed):
    """Return a function converting ticks to seconds, honouring tempo changes and `speed`."""
    times, seconds, rates = [], [], []
    elapsed = 0.0
    for tick, micros in sorted(dict(tempo_events).items()):
        if times:
            elapsed += (tick - times[-1]) * rates[-1]
        times.append(tick)
        seconds.append(elapsed)
        rates.append(micros / (ppq * 1e6 * speed))

    def tick_to_seconds(tick):
        i = bisect.bisect_right(times, tick) - 1
        return seconds[i] + (tick - times[i]) * rates[i]

    return tick_to_seconds


def _collect_notes(events, last_tick):
    """Turn sorted MIDI events into Note objects, applying the sustain pedal."""
    notes = []
    held = collections.defaultdict(collections.deque)   # (track, channel, pitch) -> open notes
    pedal_down = [False] * 16
    pedal_tails = [[] for _ in range(16)]

    def stop(note, tick):
        note.end = max(tick, note.tick + 1)
        if pedal_down[note.channel]:
            pedal_tails[note.channel].append(note)
        else:
            note.release = note.end

    for tick, track, channel, kind, data1, data2 in sorted(events, key=lambda event: event[0]):
        key = (track, channel, data1)
        if kind == 9 and data2:                         # note on with velocity
            note = Note(tick, 0, 0, data1, data2, track, channel)
            notes.append(note)
            held[key].append(note)
        elif kind in (8, 9):                            # note off, or note on with velocity 0
            if held[key]:
                stop(held[key].popleft(), tick)
        elif data1 == 64:                               # sustain pedal
            pedal_down[channel] = data2 >= 64
            if not pedal_down[channel]:
                for note in pedal_tails[channel]:
                    note.release = max(tick, note.end)
                pedal_tails[channel].clear()
        else:
            # Other controllers / program changes release everything held on the channel.
            for held_key, queue in held.items():
                if held_key[1] == channel:
                    while queue:
                        stop(queue.popleft(), tick)
            if data1 == 120:                            # all sound off
                for note in pedal_tails[channel]:
                    note.release = max(tick, note.end)
                pedal_tails[channel].clear()
    return notes


def _assign_hands(notes, mode, split):
    """Set note.side for every note: by track when possible, otherwise by pitch."""
    pitches_by_track = collections.defaultdict(list)
    for note in notes:
        pitches_by_track[note.track].append(note.pitch)
    means = {track: sum(pitches) / len(pitches) for track, pitches in pitches_by_track.items()}
    lowest_track = min(means, key=means.get)
    use_tracks = (mode == 'TRACK' and len(means) > 1) or (
        mode == 'AUTO' and len(means) == 2 and max(means.values()) - means[lowest_track] > 5
    )
    midpoint = (min(means.values()) + max(means.values())) * .5
    for note in notes:
        if use_tracks:
            note.side = int(means[note.track] < midpoint)
        else:
            note.side = int(note.pitch < split)


def _fill_bar_grid(grid, notes, signatures, ppq, tick_to_seconds):
    """Append the time of every barline to `grid` (used to draw bar lines)."""
    starts = sorted(signatures)
    end = max(note.end for note in notes)
    for initial, stop in zip(starts, starts[1:] + [end]):
        numerator, denominator = signatures[initial]
        bar_ticks = max(1, 4 * ppq * numerator / denominator)
        tick = initial
        while tick < min(end, stop) and len(grid) < MAX_GRID_LINES:
            grid.append(tick_to_seconds(tick))
            tick += bar_ticks


def read(path, split=60, mode='AUTO', speed=1.0, grid=None):
    """Parse a standard MIDI file into timed notes.

    Returns (notes, ppq).  `grid`, when given as a list, receives the absolute
    time in seconds of every barline.
    """
    signatures = {0: (4, 4)}
    file = Path(path)
    if file.stat().st_size > MAX_FILE_BYTES:
        raise ValueError('MIDI 文件超过 64 MB')
    stream = MidiStream(file.read_bytes())
    _format, track_count, ppq = _read_header(stream)
    tempo_events = [(0, DEFAULT_TEMPO)]
    events = []
    last_tick = 0
    for track_index in range(track_count):
        last_tick = max(last_tick, _read_track(stream, track_index, tempo_events, signatures, events))

    tick_to_seconds = _tempo_map(tempo_events, ppq, speed)
    notes = _collect_notes(events, last_tick)
    if not notes:
        raise ValueError('没有可演奏的音符（已忽略第 10 通道打击乐）')
    _assign_hands(notes, mode, split)

    for note in notes:
        if not note.end:
            note.end = max(note.tick + ppq // 2, last_tick)
        if not note.release:
            note.release = max(last_tick, note.end)
        note.t = tick_to_seconds(note.tick)
        note.off = max(note.t + MIN_NOTE_SECONDS, tick_to_seconds(note.release))
        note.beats = (note.end - note.tick) / ppq
    if max(note.off for note in notes) > MAX_DURATION_SECONDS:
        raise ValueError('请先将 MIDI 分成两小时以内的分段')
    if grid is not None:
        _fill_bar_grid(grid, notes, signatures, ppq, tick_to_seconds)
    return notes, ppq


# ---------------------------------------------------------------------------
# Built-in additive piano (fallback when the sample bank is not selected)
# ---------------------------------------------------------------------------
SYNTH_RATE = 44100
HARMONIC_WEIGHTS = (1, .54, .29, .21, .095, .078, .046, .032, .021, .016, .014, .009)
# (delay in seconds, gain, output channel) of the simple stereo echoes.
SYNTH_ECHOES = ((.039, .09, 1), (.057, .1, 0), (.088, .074, 0), (.134, .072, 1),
                (.206, .04, 0), (.283, .033, 1), (.368, .02, 0), (.44, .017, 1))


def piano(notes, duration, lead, path):
    """Synthesize a lightweight additive piano into a stereo 16-bit WAV file."""
    import numpy as np

    rate = SYNTH_RATE
    size = round(duration * rate)
    rng = np.random.default_rng(17)
    cache = collections.OrderedDict()   # key -> float32 mono sample, LRU of 48

    def sample(key):
        if key in cache:
            cache.move_to_end(key)
            return cache[key]
        freq = 440 * 2 ** ((key - 69) / 12)
        length = int(rate * min(8., max(2., 6 * (220 / freq) ** .33)))
        t = np.arange(length) / rate
        sound = np.zeros(length)
        stiffness = .00011 + .0001 * (freq / 800) ** 1.8
        for order, weight in enumerate(HARMONIC_WEIGHTS, 1):
            hz = freq * order * math.sqrt((1 + stiffness * order * order) / (1 + stiffness))
            if hz > 18000:
                break
            phase = t * (2 * math.pi * hz)
            offset = rng.uniform(-.4, .4)
            decay = np.exp(-t * (.65 + .42 * (freq / 330) ** .62) * (1 + .27 * (order - 1)))
            sound += weight * decay * (np.sin(phase + offset) * .6
                                       + .22 * np.sin(phase * 1.00087 + offset)
                                       + .18 * np.sin(phase * .99912 + offset))
        sound += rng.normal(size=length) * .024 * np.exp(-t * 100)
        sound *= np.minimum(t * 240, 1) * np.clip((t[-1] - t) * 8, 0, 1)
        cache[key] = sound.astype('f')
        if len(cache) > 48:
            cache.popitem(last=False)
        return cache[key]

    # Sum fixed 8-second blocks, carrying ringing notes across block boundaries.
    with wave.open(str(path), 'wb') as out:
        out.setparams((2, 2, rate, 0, 'NONE', 'NONE'))
        index = 0
        voices = []
        carry = np.zeros((rate, 2), dtype='f')
        block = rate * 8
        for start in range(0, size, block):
            length = min(size - start, block)
            end = start + length
            while index < len(notes) and (notes[index].t + lead) * rate < end:
                voices.append(notes[index])
                index += 1
            buf = np.zeros((length + rate, 2), dtype='f')
            for note in voices:
                first = round((note.t + lead) * rate)
                a = max(0, start - first)
                b = min(end - first, round((note.off - note.t + .58) * rate))
                if b <= a or a >= 8 * rate:
                    continue
                snd = sample(note.pitch)
                b = min(len(snd), b)
                if b <= a:
                    continue
                src = snd[a:b] * (.23 * (note.vel / 100) ** 1.32)
                release = round((note.off - note.t) * rate) - a
                damp = max(0, release)
                if damp < len(src):
                    src[damp:] *= np.exp(-np.arange(damp - release, len(src) - release) / (rate * .101))
                pan = max(-.33, min(.33, (note.pitch - 60) / 96))
                offset = first + a - start
                buf[offset:offset + len(src), 0] += src * (1 - pan)
                buf[offset:offset + len(src), 1] += src * (1 + pan)
            voices = [n for n in voices if (min(n.off + .58, n.t + 8) + lead) * rate > end]
            for delay, gain, channel in SYNTH_ECHOES:
                offset = int(rate * delay)
                buf[offset:offset + length, channel] += gain * buf[:length, 1 - channel]
            buf[:rate] += carry
            carry = buf[length:].copy()
            if end == size:
                fade = min(length, int(.35 * rate))
                buf[length - fade:length] *= np.linspace(1, 0, fade)[:, None]
            out.writeframes((np.tanh(buf[:length]) * 30000).astype('<i2').tobytes())
