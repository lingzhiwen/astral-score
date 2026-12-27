# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline render worker.

Runs with Blender's bundled Python and never imports bpy.  The add-on writes
an options JSON file and spawns this script with its path:

    python worker.py /path/to/options.json

Pipeline: MIDI -> notes -> soundtrack WAV -> RGBA frames piped to FFmpeg -> MP4.
Progress lines are printed to stdout, which the add-on shows in its panel.
"""
import ctypes
import json
import math
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from score import piano, read

OUTRO_SECONDS = 1.22           # extra video time after the last note stops
VIDEO_FADE_IN = 0.54
VIDEO_FADE_OUT = 0.76
VIDEO_FADE_TAIL = 0.02         # fade starts this much before the audio ends
AUDIO_FADE_OUT = 0.32
RENAME_EXCL = 4                # macOS renamex_np flag: fail instead of overwriting


def _status(message):
    """Print one progress line (the add-on shows the last one in the panel)."""
    print(message, flush=True)


def _make_soundtrack(options, notes, seconds, lead, workdir):
    """Return (audio_path, extra_ffmpeg_output_args) for the requested sound source."""
    if options['sound']:
        return options['sound'], []
    wav = workdir / 'piano.wav'
    if options.get('tone') == 'GRAND':
        from grand import CREDIT, perform
        _status('加载本地三角钢琴 · %d 个音符' % len(notes))
        perform(notes, seconds, lead, wav, options['ffmpeg'])
        return str(wav), ['-metadata', 'comment=' + CREDIT]
    _status('本地合成琴声 · %d 个音符' % len(notes))
    piano(notes, seconds, lead, wav)
    return str(wav), []


def _make_scene(options, notes, ppq, seconds):
    """Create the frame renderer and the extra output filters for the chosen style."""
    if options.get('style') == 'STAGE':
        from stage import Stage
        fade_out_start = max(0, seconds - VIDEO_FADE_OUT - VIDEO_FADE_TAIL)
        filters = ['-vf', 'fade=t=in:d=%.2f,fade=t=out:st=%.6f:d=%.2f' % (VIDEO_FADE_IN, fade_out_start, VIDEO_FADE_OUT)]
        return Stage(options, notes, ppq), filters
    from film import Film
    return Film(options, notes, ppq), []


def _audio_filters(options, lead, seconds):
    """FFmpeg audio filters: align external audio to the lead-in and fade the end."""
    filters = []
    if options['sound']:
        if options['speed'] != 1:
            filters.append('atempo=%.6f' % options['speed'])
        filters.append('adelay=%d:all=1' % round(lead * 1000))
    filters += ['apad', 'afade=t=out:st=%.6f:d=%.2f' % (max(0, seconds - AUDIO_FADE_OUT), AUDIO_FADE_OUT)]
    return filters


def _ffmpeg_command(options, seconds, sound, filters, extra_args, destination):
    """Build the FFmpeg command that encodes raw RGBA frames plus the soundtrack."""
    return [
        options['ffmpeg'], '-nostdin', '-hide_banner', '-loglevel', 'error',
        '-f', 'rawvideo', '-pixel_format', 'rgba',
        '-video_size', '%dx%d' % (options['w'], options['h']),
        '-framerate', str(options['fps']),
        '-i', 'pipe:0', '-i', sound,
        '-map', '0:v:0', '-map', '1:a:0',
        '-af', ','.join(filters), '-t', str(seconds),
        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '17', '-pix_fmt', 'yuv420p',
        '-c:a', 'aac', '-ar', '44100', '-b:a', '224k', '-movflags', '+faststart',
        *extra_args, str(destination),
    ]


def _encode(scene, options, total_frames, command):
    """Render every frame into the FFmpeg process; terminate it on any failure."""
    fps = options['fps']
    lead = options['lead']
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL) as process:
        try:
            for i in range(total_frames):
                if i % max(1, fps // 3) == 0:
                    _status('绘制 %d%%  ·  %d / %d 帧' % (i * 100 / total_frames, i, total_frames))
                process.stdin.write(scene.render(i / fps - lead))
            process.stdin.close()
            if process.wait() != 0:
                raise RuntimeError('视频编码失败，请检查音频格式和磁盘空间')
        except BaseException:
            if process.poll() is None:
                process.terminate()
            raise


def _publish(movie, destination):
    """Atomically move the finished video into place, never overwriting an existing file."""
    # macOS renamex_np(RENAME_EXCL) atomically refuses a colliding name, which
    # also protects against concurrent exports.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(movie), os.fsencode(destination), RENAME_EXCL):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code), str(destination))


def main(config_path):
    options = json.loads(Path(config_path).read_text('utf-8'))
    destination = Path(options['dest'])
    folder = destination.parent
    options['grid'] = []

    _status('读取 MIDI')
    notes, ppq = read(options['midi'], options['split'], options['mode'], options['speed'], options['grid'])
    lead = options['lead']
    fps = options['fps']
    seconds = lead + max(note.off for note in notes) + OUTRO_SECONDS
    if options['limit']:
        seconds = min(seconds, options['limit'])
    total_frames = math.ceil(seconds * fps)
    seconds = total_frames / fps

    with tempfile.TemporaryDirectory(dir=folder, prefix='.astral-') as temp:
        workdir = Path(temp)
        sound, metadata = _make_soundtrack(options, notes, seconds, lead, workdir)
        _status('绘制星空与谱面')
        scene, video_filters = _make_scene(options, notes, ppq, seconds)
        command = _ffmpeg_command(
            options, seconds, sound, _audio_filters(options, lead, seconds),
            metadata + video_filters, workdir / 'video.mp4',
        )
        _encode(scene, options, total_frames, command)
        _publish(workdir / 'video.mp4', destination)
        _status('完成 · %d 帧 / %.2f 秒' % (total_frames, seconds))


if __name__ == '__main__':
    def _cancel(signum, frame):
        raise SystemExit(130)

    signal.signal(signal.SIGTERM, _cancel)
    main(sys.argv[1])
