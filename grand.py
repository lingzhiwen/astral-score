# SPDX-License-Identifier: GPL-3.0-or-later
"""Local stereo piano sample playback (Salamander Grand Piano V3).

Samples come from the bundled `pianokeys.tgz`; nothing is downloaded and no
package code is executed — only MP3 audio is decoded through FFmpeg.
"""
import functools
import subprocess
import tarfile
import wave
from pathlib import Path

import numpy as np

CREDIT = ('Piano: Salamander Grand Piano V3, Alexander Holm, '
          'https://archive.org/details/SalamanderGrandPianoV3 ; CC BY 3.0 '
          'https://creativecommons.org/licenses/by/3.0/ ; resampled, enveloped and mixed. '
          'MP3 pack: Jan Forst, @audio-samples/piano-mp3-velocity8 1.0.5.')

RATE = 44100
BLOCK_SECONDS = 8
SAMPLE_SECONDS = 9
VOICE_MAX_SECONDS = 9.0
NOTE_TAIL_SECONDS = .88
KEY_MIN, KEY_MAX, KEY_STEP = 21, 108, 3
# Stereo echoes: (delay in seconds, gain).  Alternating channels.
ECHOES = (.033, .049, .071, .106, .138, .167, .212, .299, .354, .436, .531, .613)
SAMPLE_NAMES = {0: 'C', 3: 'D#', 6: 'F#', 9: 'A'}


class SampleBank:
    """Decoded, level-normalised samples keyed by the nearest sampled key."""

    def __init__(self, ffmpeg):
        self.ffmpeg = ffmpeg
        self.archive = tarfile.open(Path(__file__).with_name('pianokeys.tgz'), 'r:gz')
        self.key = functools.lru_cache(28)(self._load_key)
        self.voice = functools.lru_cache(36)(self._make_voice)

    def close(self):
        self.key.cache_clear()
        self.voice.cache_clear()
        self.archive.close()

    def _load_key(self, key):
        """Decode one sampled key, trim its silence and normalise its loudness."""
        name = SAMPLE_NAMES[key % 12] + str(key // 12 - 1)
        raw = self.archive.extractfile('package/audio/' + name + 'v8.mp3').read()
        cmd = [self.ffmpeg, '-v', 'error', '-i', 'pipe:0', '-t', str(SAMPLE_SECONDS),
               '-f', 'f32le', '-ar', str(RATE), '-ac', '2', 'pipe:1']
        pcm = subprocess.check_output(cmd, input=raw, timeout=20)
        samples = np.frombuffer(pcm, '<f4').reshape(-1, 2)
        peak = np.max(np.abs(samples))
        attack = np.flatnonzero(np.max(np.abs(samples[:RATE]), axis=1) > peak * .025)
        if len(attack):
            samples = samples[max(0, int(attack[0]) - 110):]
        return samples / max(.001, np.sqrt(np.mean(samples[:11025] ** 2))) ** .78

    def _make_voice(self, pitch):
        """Resample the nearest sampled key to the requested pitch."""
        key = min(KEY_MAX, max(KEY_MIN, round(pitch / KEY_STEP) * KEY_STEP))
        sample = self.key(key)
        step = 2 ** ((pitch - key) / 12)
        x = np.arange(0, min(len(sample) - 1, VOICE_MAX_SECONDS * RATE * step), step)
        i = x.astype('i')
        frac = (x - i).astype('f')[:, None]
        voice = sample[i] + frac * (sample[i + 1] - sample[i])
        fade = min(len(voice), 6000)
        voice[-fade:] *= np.linspace(1, 0, fade)[:, None]
        return voice


def perform(notes, duration, lead, out, ffmpeg):
    """Render `notes` into a stereo 16-bit WAV at `out`, with `lead` seconds of silence first."""
    size = round(duration * RATE)
    bank = SampleBank(ffmpeg)
    try:
        with wave.open(str(out), 'wb') as dest:
            dest.setparams((2, 2, RATE, 0, 'NONE', 'NONE'))
            position = 0
            playing = []
            carry = np.zeros((RATE, 2), 'f')
            block = BLOCK_SECONDS * RATE
            # Fixed blocks and carry keep memory bounded even for long recitals.
            for start in range(0, size, block):
                length = min(size - start, block)
                end = start + length
                while position < len(notes) and (notes[position].t + lead) * RATE < end:
                    playing.append(notes[position])
                    position += 1
                buf = np.zeros((length + RATE, 2), 'f')
                for note in playing:
                    first = round((lead + note.t) * RATE)
                    a = max(0, start - first)
                    release = round((note.off - note.t) * RATE)
                    snd = bank.voice(note.pitch)
                    b = min(len(snd), end - first, release + round(RATE * NOTE_TAIL_SECONDS))
                    if a >= b:
                        continue
                    gain = .20 * (note.vel / 85) ** 1.62 * (.84 if note.pitch < 46 else 1.)
                    amp = gain * np.exp(-np.maximum(np.arange(a, b) - release, 0) / (RATE * .107))
                    buf[first + a - start:first + b - start] += snd[a:b] * amp.astype('f')[:, None]
                playing = [n for n in playing if (lead + min(n.off + NOTE_TAIL_SECONDS, n.t + VOICE_MAX_SECONDS)) * RATE > end]
                for j, delay in enumerate(ECHOES):
                    offset = round(delay * RATE)
                    buf[offset:offset + length, j % 2] += buf[:length, 1 - j % 2] * (.103 * np.exp(-3.25 * delay))
                buf[:RATE] += carry
                carry = buf[length:].copy()
                dest.writeframes((np.tanh(buf[:length]) * 30000).astype('<i2').tobytes())
    finally:
        bank.close()
