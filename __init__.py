# SPDX-License-Identifier: GPL-3.0-or-later
"""Astral Score | 星轨琴谱 — local Blender extension for macOS.

Module map:
- ASTRAL_Settings: panel properties, stored on Scene.astral_score;
- build_options(): validates the panel and builds the worker's options dict;
- ExportJob / poll_job(): runs worker.py in the background and reports progress;
- ASTRAL_OT_*: export, cancel and "open result in a new scene" operators;
- ASTRAL_PT_panel: the sidebar panel in the 3D viewport.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty, StringProperty

PANEL_VERSION = '1.3'
WORKER = Path(__file__).with_name('worker.py')
FFMPEG_CANDIDATES = ('/opt/homebrew/bin/ffmpeg', '/usr/local/bin/ffmpeg', '/opt/local/bin/ffmpeg')
POLL_INTERVAL = 0.35
LOG_TAIL_BYTES = 3500
DRAFT_SECONDS = 8
RESOLUTION_SHORT_EDGE = {'HD': 1080, 'M': 720, 'S': 540}
DEFAULT_TAIL_SECONDS = 0.34


class ASTRAL_Settings(bpy.types.PropertyGroup):
    """All parameters shown in the sidebar panel."""

    midi: StringProperty(name='MIDI', subtype='FILE_PATH', description='标准 MIDI 0 或 1；跳过打击乐通道')
    sound: StringProperty(name='音频', subtype='FILE_PATH', description='选填，留空合成琴声；如果指定音频，请确保从 MIDI 第 0 秒开始对齐')
    folder: StringProperty(name='输出', subtype='DIR_PATH', description='留空时写入 MIDI 所在文件夹，不覆盖已导出的视频')
    title: StringProperty(name='曲名', description='留空时使用 MIDI 文件名')
    subtitle: StringProperty(name='副题', default='Piano instrumental music')
    style: EnumProperty(name='画面风格', items=[
        ('STAGE', '纵深双谱 · 跳珠', '立体透视、和弦双球、落键留光'),
        ('CLASSIC', '经典斜谱 · 流星', '斜向双谱、和弦双球与发光尾迹'),
    ], default='CLASSIC')
    tone: EnumProperty(name='内置音色', items=[
        ('GRAND', '三角钢琴', 'Salamander Grand Piano V3 · Alexander Holm · CC BY 3.0'),
        ('SYNTH', '合成琴声', '轻量合成器'),
    ])
    display: EnumProperty(name='标题', items=[('HOLD', '始终显示', ''), ('FADE', '片头渐隐', ''), ('OFF', '不显示', '')], default='FADE')
    aspect: EnumProperty(name='构图', items=[('P', '3:4  竖屏', ''), ('V', '9:16  手机竖屏', ''), ('L', '16:9  横屏', '')], default='V')
    depth: FloatProperty(name='透视强度', default=1, min=.4, max=1.55)
    retain: BoolProperty(name='落键持续发光', default=True)
    poly: BoolProperty(name='和弦双球', default=True, description='同一只手同时弹多个音时用两个发光球表现；关闭则只用一个')
    adaptive: BoolProperty(name='密集段自动加速', default=True, description='只改变画面间距，不改变演奏速度')
    intro: BoolProperty(name='片头耳机图形', default=True)
    keybed: BoolProperty(name='开场琴键与谱号', default=True)
    bars: BoolProperty(name='显示小节线', default=True)
    glow: FloatProperty(name='光晕强度', default=1, min=0, max=2)
    title_seconds: FloatProperty(name='片头时长', default=8, min=1, max=30, subtype='TIME')
    quality: EnumProperty(name='画质', items=[('HD', '高清 · 1080', ''), ('M', '标准 · 720', ''), ('S', '快速 · 540', '')])
    fps: EnumProperty(name='帧率', items=[('30', '30 fps', ''), ('60', '60 fps', ''), ('24', '24 fps', '')])
    mode: EnumProperty(name='分谱', items=[
        ('AUTO', '自动识别', '两条音域分明的旋律轨按轨道分配，否则按分界音分配'),
        ('KEY', '按音高', '低于分界音进入低音谱'),
        ('TRACK', '按轨道', '按轨道平均音高区分高低声部；单轨按音高'),
    ])
    split: IntProperty(name='分界音', default=60, min=1, max=127, description='中央 C = 60')
    scroll: FloatProperty(name='卷谱速度', default=121, min=50, max=320, description='调节谱面间距，不会改变音乐速度')
    jump: FloatProperty(name='跳跃高度', default=1, min=.15, max=2.5)
    tail: FloatProperty(name='尾迹长度（秒）', default=DEFAULT_TAIL_SECONDS, min=.08, max=.9, description='飞行光球身后彗尾的长度，调大尾巴更长')
    linger: FloatProperty(name='余光（秒）', default=1.65, min=.1, max=4)
    lead: FloatProperty(name='前奏留白（秒）', default=.68, min=0, max=5)
    speed: FloatProperty(name='演奏倍速', default=1, min=.5, max=2)
    more: BoolProperty(default=False)
    last: StringProperty(name='成片', subtype='FILE_PATH')


# ---------------------------------------------------------------------------
# Settings -> worker options
# ---------------------------------------------------------------------------
def find_ffmpeg():
    """Locate an FFmpeg executable, preferring the usual Homebrew / MacPorts paths."""
    for path in (*FFMPEG_CANDIDATES, shutil.which('ffmpeg')):
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def _unique_destination(folder, stem):
    """Pick an output MP4 path that does not exist yet (never overwrite an export)."""
    destination = folder / (stem + '.mp4')
    serial = 1
    while destination.exists():
        serial += 1
        destination = folder / (stem + ' ' + str(serial) + '.mp4')
    return destination


def build_options(settings, draft):
    """Validate the panel settings and turn them into the worker's options dict."""
    if sys.platform != 'darwin':
        raise ValueError('此版本仅支持 macOS')
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise ValueError('找不到 FFmpeg，请先安装含 libx264 和 AAC 的 FFmpeg')
    source = Path(bpy.path.abspath(settings.midi)).expanduser()
    if not settings.midi or not source.is_file():
        raise ValueError('请先选择 .mid 或 .midi 文件')
    sound = str(Path(bpy.path.abspath(settings.sound)).expanduser()) if settings.sound else ''
    if sound and not Path(sound).is_file():
        raise ValueError('找不到指定音频，可留空使用内置合成')
    folder = Path(bpy.path.abspath(settings.folder)).expanduser() if settings.folder else source.parent
    folder.mkdir(parents=True, exist_ok=True)
    stem = source.stem + (' · 试片' if draft else ' · 星轨琴谱')
    destination = _unique_destination(folder, stem)

    short = 540 if draft else RESOLUTION_SHORT_EDGE[settings.quality]
    long = 2 * round(short * 8 / 9)
    width, height = {'P': (short, short * 4 // 3), 'V': (short, long), 'L': (long, short)}[settings.aspect]

    options = {key: getattr(settings, key) for key in (
        'subtitle', 'split', 'mode', 'scroll', 'linger', 'jump', 'lead', 'speed',
        'style', 'tone', 'poly', 'adaptive', 'intro', 'keybed', 'depth', 'bars', 'glow',
        'title_seconds', 'retain', 'tail',
    )}
    options.update(
        midi=str(source), sound=sound, dest=str(destination), ffmpeg=ffmpeg,
        title='' if settings.display == 'OFF' else (settings.title.strip() or source.stem),
        hold=settings.display == 'HOLD', w=width, h=height,
        fps=30 if draft else int(settings.fps), limit=DRAFT_SECONDS if draft else 0,
    )
    return options


# ---------------------------------------------------------------------------
# Background export job
# ---------------------------------------------------------------------------
class ExportJob:
    """One export running in a separate Python process (worker.py)."""

    def __init__(self, scene, draft):
        self.scene = scene
        self.stopped = False
        self.options = build_options(scene.astral_score, draft)
        self.tempdir = tempfile.TemporaryDirectory(prefix='astral-score-')
        workdir = Path(self.tempdir.name)
        config = workdir / 'options.json'
        config.write_text(json.dumps(self.options, ensure_ascii=False), 'utf-8')
        self.log_path = workdir / 'run.log'
        with self.log_path.open('wb') as log:
            self.process = subprocess.Popen(
                [sys.executable, '-E', '-s', '-u', str(WORKER), str(config)],
                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            )

    def log_lines(self):
        """Last lines printed by the worker (capped so the UI stays responsive)."""
        with self.log_path.open('rb') as log:
            log.seek(max(0, self.log_path.stat().st_size - LOG_TAIL_BYTES))
            return log.read().decode('utf-8', 'replace').strip().splitlines()

    def cancel(self):
        if self.process.poll() is None:
            self.stopped = True
            self.process.terminate()

    def cleanup(self):
        self.tempdir.cleanup()


_job = None
_message = ''


def redraw():
    """Ask every 3D viewport to repaint so the panel shows fresh progress."""
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type == 'VIEW_3D':
                area.tag_redraw()


def poll_job():
    """Timer callback: show progress while the worker runs, clean up when it ends."""
    global _job, _message
    job = _job
    if job is None:
        return None
    code = job.process.poll()
    lines = job.log_lines()
    _message = lines[-1] if lines else '启动离线渲染…'
    if code is None:
        redraw()
        return POLL_INTERVAL
    try:
        if job.stopped:
            _message = '已取消导出'
        elif code or not os.path.isfile(job.options['dest']):
            print('Astral Score:', *lines, sep='\n')
            detail = _message.split(': ', 1)[-1][:72] if lines else '请检查输入'
            _message = '导出失败：' + detail
        else:
            job.scene.astral_score.last = job.options['dest']
    except ReferenceError:
        pass  # the scene was closed while rendering
    finally:
        job.cleanup()
        _job = None
        redraw()
    return None


# ---------------------------------------------------------------------------
# Operators
# ---------------------------------------------------------------------------
class ASTRAL_OT_render(bpy.types.Operator):
    bl_idname = 'astral_score.export'
    bl_label = '导出星轨琴谱'
    bl_description = '在后台生成带声音的 MP4，不改变当前场景和渲染设置'
    draft: BoolProperty(default=False)

    def execute(self, context):
        global _job, _message
        if _job:
            return {'CANCELLED'}
        try:
            _job = ExportJob(context.scene, self.draft)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        _message = '准备中…'
        bpy.app.timers.register(poll_job, first_interval=.25, persistent=True)
        return {'FINISHED'}


class ASTRAL_OT_cancel(bpy.types.Operator):
    bl_idname = 'astral_score.cancel'
    bl_label = '取消导出'

    def execute(self, context):
        if _job:
            _job.cancel()
        return {'FINISHED'}


def import_movie(path):
    """Create a new scene holding the rendered movie and its soundtrack."""
    scene = bpy.data.scenes.new('星轨预览 · ' + Path(path).stem)
    try:
        editor = scene.sequence_editor_create()
        strips = editor.strips if hasattr(editor, 'strips') else editor.sequences
        movie = strips.new_movie('星轨画面', path, 2, 1, fit_method='ORIGINAL')
        fps = round(movie.fps) or 30
        scene.render.fps = fps
        scene.render.fps_base = 1.0
        scene.render.resolution_x = movie.elements[0].orig_width
        scene.render.resolution_y = movie.elements[0].orig_height
        scene.render.resolution_percentage = 100
        strips.new_sound('钢琴音轨', path, 1, 1)
        scene.frame_end = movie.frame_final_duration
        scene.sync_mode = 'AUDIO_SYNC'
        scene.view_settings.view_transform = 'Standard'
        scene.astral_score.last = path
        return scene
    except Exception:
        bpy.data.scenes.remove(scene)
        raise


class ASTRAL_OT_preview(bpy.types.Operator):
    bl_idname = 'astral_score.watch'
    bl_label = '在新场景打开剪辑'
    bl_description = '在单独的新场景中加入成片和音轨；不会修改原场景中的物体'

    def execute(self, context):
        try:
            scene = import_movie(context.scene.astral_score.last)
            context.window.scene = scene
            if context.area:
                context.area.type = 'SEQUENCE_EDITOR'
                context.area.spaces.active.view_type = 'SEQUENCER_PREVIEW'
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


# ---------------------------------------------------------------------------
# Sidebar panel
# ---------------------------------------------------------------------------
class ASTRAL_PT_panel(bpy.types.Panel):
    bl_idname = 'ASTRAL_PT_score'
    bl_label = '星轨琴谱 · MIDI ' + PANEL_VERSION
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = '星轨琴谱'

    def draw(self, context):
        settings = context.scene.astral_score
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False

        column = layout.column(align=True)
        column.prop(settings, 'midi')
        column.prop(settings, 'sound')
        column.prop(settings, 'folder')
        layout.label(text='音频留空自动配琴声，默认导出至 MIDI 目录', icon='INFO')
        if not settings.sound:
            layout.prop(settings, 'tone')
        layout.prop(settings, 'style')

        stage = settings.style == 'STAGE'
        column = layout.column(align=True)
        column.prop(settings, 'display')
        if settings.display != 'OFF':
            column.prop(settings, 'title')
            column.prop(settings, 'subtitle')
            if stage:
                if settings.display == 'FADE':
                    column.prop(settings, 'title_seconds')
                column.prop(settings, 'intro')

        column = layout.column(align=True)
        column.prop(settings, 'aspect')
        column.prop(settings, 'quality')
        column.prop(settings, 'fps')

        layout.prop(settings, 'more', text='声部与动效', emboss=False,
                    icon='TRIA_DOWN' if settings.more else 'TRIA_RIGHT')
        if settings.more:
            box = layout.box()
            for key in ('mode', 'split', 'speed', 'lead', 'scroll', 'jump', 'tail'):
                box.prop(settings, key)
            if stage:
                for key in ('depth', 'glow', 'keybed', 'bars', 'adaptive', 'poly', 'retain'):
                    box.prop(settings, key)
            if not stage or not settings.retain:
                box.prop(settings, 'linger')

        layout.separator()
        if not find_ffmpeg():
            layout.label(text='未找到 FFmpeg', icon='ERROR')
        if _job:
            layout.operator('astral_score.cancel', icon='CANCEL')
        else:
            layout.operator('astral_score.export', text='试渲染前 8 秒', icon='PLAY').draft = True
            row = layout.row()
            row.scale_y = 1.5
            row.operator('astral_score.export', text='导出完整 MP4', icon='RENDER_ANIMATION').draft = False
        if _message:
            for i in range(0, len(_message), 24):
                layout.label(text=_message[i:i + 24])
        if settings.last and Path(settings.last).is_file():
            layout.label(text=Path(settings.last).name, icon='FILE_MOVIE')
            layout.operator('wm.path_open', text='打开输出文件夹', icon='FILE_FOLDER').filepath = str(Path(settings.last).parent)
            layout.operator('astral_score.watch', icon='SEQUENCE')


CLASSES = (ASTRAL_Settings, ASTRAL_OT_render, ASTRAL_OT_cancel, ASTRAL_OT_preview, ASTRAL_PT_panel)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.astral_score = PointerProperty(type=ASTRAL_Settings)


def unregister():
    global _job
    if bpy.app.timers.is_registered(poll_job):
        bpy.app.timers.unregister(poll_job)
    if _job:
        _job.cancel()
        _job.process.wait()
        _job.cleanup()
        _job = None
    del bpy.types.Scene.astral_score
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
