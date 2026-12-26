# SPDX-License-Identifier: GPL-3.0-or-later
"""Astral Score | 星轨琴谱 — local Blender extension for macOS."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import bpy
from bpy.props import (StringProperty, BoolProperty, FloatProperty, IntProperty,
                       EnumProperty, PointerProperty)

class ASTRAL_Settings(bpy.types.PropertyGroup):
    midi: StringProperty(name='MIDI', subtype='FILE_PATH', description='标准 MIDI 0 或 1；跳过打击乐通道')
    sound: StringProperty(name='音频', subtype='FILE_PATH', description='选填，留空合成琴声；如果指定音频，请确保从 MIDI 第 0 秒开始对齐')
    folder: StringProperty(name='输出', subtype='DIR_PATH', description='留空时写入 MIDI 所在文件夹，不覆盖已导出的视频')
    title: StringProperty(name='曲名', description='留空时使用 MIDI 文件名')
    subtitle: StringProperty(name='副题', default='Piano instrumental music')
    style: EnumProperty(name='画面风格',items=[('STAGE','纵深双谱 · 跳珠','立体透视、和弦分球、落键留光'),('CLASSIC','经典斜谱 · 流星','原版斜谱和光尾')])
    tone: EnumProperty(name='内置音色',items=[('GRAND','三角钢琴','Salamander Grand Piano V3 · Alexander Holm · CC BY 3.0'),('SYNTH','合成琴声','轻量合成器')])
    display: EnumProperty(name='标题', items=[('HOLD','始终显示',''),('FADE','片头渐隐',''),('OFF','不显示','')],default='FADE')
    aspect: EnumProperty(name='构图', items=[('P','3:4  竖屏',''),('V','9:16  手机竖屏',''),('L','16:9  横屏','')],default='V')
    depth: FloatProperty(name='透视强度',default=1,min=.4,max=1.55)
    retain: BoolProperty(name='落键持续发光',default=True)
    poly: BoolProperty(name='和弦多球',default=True)
    adaptive: BoolProperty(name='密集段自动加速',default=True,description='只改变画面间距，不改变演奏速度')
    intro: BoolProperty(name='片头耳机图形',default=True)
    keybed: BoolProperty(name='开场琴键与谱号',default=True)
    bars: BoolProperty(name='显示小节线',default=True)
    glow: FloatProperty(name='光晕强度',default=1,min=0,max=2)
    title_seconds: FloatProperty(name='片头时长',default=8,min=1,max=30,subtype='TIME')
    quality: EnumProperty(name='画质', items=[('HD','高清 · 1080',''),('M','标准 · 720',''),('S','快速 · 540','')])
    fps: EnumProperty(name='帧率',items=[('30','30 fps',''),('60','60 fps',''),('24','24 fps','')])
    mode: EnumProperty(name='分谱',items=[('AUTO','自动识别','两条音域分明的旋律轨按轨道分配，否则按分界音分配'),('KEY','按音高','低于分界音进入低音谱'),('TRACK','按轨道','按轨道平均音高区分高低声部；单轨按音高')])
    split: IntProperty(name='分界音',default=60,min=1,max=127,description='中央 C = 60')
    scroll: FloatProperty(name='卷谱速度',default=121,min=50,max=320,description='调节谱面间距，不会改变音乐速度')
    jump: FloatProperty(name='跳跃高度',default=1,min=.15,max=2.5)
    linger: FloatProperty(name='余光（秒）',default=1.65,min=.1,max=4)
    lead: FloatProperty(name='前奏留白（秒）',default=.68,min=0,max=5)
    speed: FloatProperty(name='演奏倍速',default=1,min=.5,max=2)
    more: BoolProperty(default=False)
    last: StringProperty(name='成片',subtype='FILE_PATH')

def binary():
    for f in ('/opt/homebrew/bin/ffmpeg','/usr/local/bin/ffmpeg','/opt/local/bin/ffmpeg',shutil.which('ffmpeg')):
        if f and os.path.isfile(f) and os.access(f,os.X_OK):return f
    return None

def settings(s,draft):
    if sys.platform!='darwin':raise ValueError('此版本仅支持 macOS')
    if not binary():raise ValueError('找不到 FFmpeg，请先安装含 libx264 和 AAC 的 FFmpeg')
    src=Path(bpy.path.abspath(s.midi)).expanduser()
    if not s.midi or not src.is_file():raise ValueError('请先选择 .mid 或 .midi 文件')
    sound=str(Path(bpy.path.abspath(s.sound)).expanduser()) if s.sound else ''
    if sound and not Path(sound).is_file():raise ValueError('找不到指定音频，可留空使用内置合成')
    folder=Path(bpy.path.abspath(s.folder)).expanduser() if s.folder else src.parent
    folder.mkdir(parents=True,exist_ok=True)
    stem=src.stem+(' · 试片' if draft else ' · 星轨琴谱');dest=folder/(stem+'.mp4');serial=1
    while dest.exists():
        serial+=1;dest=folder/(stem+' '+str(serial)+'.mp4')
    short=540 if draft else dict(HD=1080,M=720,S=540)[s.quality]
    long=2*round(short*8/9)
    w,h={'P':(short,short*4//3),'V':(short,long),'L':(long,short)}[s.aspect]
    opt={k:getattr(s,k) for k in ('subtitle','split','mode','scroll','linger','jump','lead','speed')}
    opt.update({k:getattr(s,k) for k in ('style','tone','poly','adaptive','intro','keybed','depth','bars','glow','title_seconds','retain')})
    opt.update(midi=str(src),sound=sound,dest=str(dest),ffmpeg=binary(),title='' if s.display=='OFF' else (s.title.strip() or src.stem),hold=s.display=='HOLD',w=w,h=h,fps=30 if draft else int(s.fps),limit=8 if draft else 0)
    return opt

class Job:
    def __init__(self,scene,draft):
        self.scene=scene;self.stopped=False;self.opt=settings(scene.astral_score,draft)
        self.tmp=tempfile.TemporaryDirectory(prefix='astral-score-');d=Path(self.tmp.name)
        config=d/'options.json';config.write_text(json.dumps(self.opt,ensure_ascii=False),'utf-8');self.log=d/'run.log'
        with self.log.open('wb') as out:
            self.proc=subprocess.Popen([sys.executable,'-E','-s','-u',str(Path(__file__).with_name('film.py')),str(config)],stdin=subprocess.DEVNULL,stdout=out,stderr=out)
    def message(self):
        with self.log.open('rb') as f:
            f.seek(max(0,self.log.stat().st_size-3500));return f.read().decode('utf-8','replace').strip().splitlines()
    def cancel(self):
        if self.proc.poll() is None:self.stopped=True;self.proc.terminate()

_job=None
_message=''

def redraw():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type=='VIEW_3D':area.tag_redraw()

def poll_job():
    global _job,_message
    j=_job
    if j is None:return None
    code=j.proc.poll();lines=j.message();_message=lines[-1] if lines else '启动离线渲染…'
    if code is None:
        redraw();return .35
    try:
        if j.stopped:_message='已取消导出'
        elif code or not os.path.isfile(j.opt['dest']):
            print('Astral Score:',*lines,sep='\n');_message='导出失败：'+(_message.split(': ',1)[-1][:72] if lines else '请检查输入')
        else:
            j.scene.astral_score.last=j.opt['dest']
    except ReferenceError:pass
    finally:
        j.tmp.cleanup();_job=None;redraw()
    return None

class ASTRAL_OT_render(bpy.types.Operator):
    bl_idname='astral_score.export';bl_label='导出星轨琴谱';bl_description='在后台生成带声音的 MP4，不改变当前场景和渲染设置'
    draft: BoolProperty(default=False)
    def execute(self,context):
        global _job,_message
        if _job:return {'CANCELLED'}
        try:_job=Job(context.scene,self.draft)
        except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        _message='准备中…';bpy.app.timers.register(poll_job,first_interval=.25,persistent=True)
        return {'FINISHED'}

class ASTRAL_OT_cancel(bpy.types.Operator):
    bl_idname='astral_score.cancel';bl_label='取消导出'
    def execute(self,context):
        if _job:_job.cancel()
        return {'FINISHED'}

def import_movie(path):
    scene=bpy.data.scenes.new('星轨预览 · '+Path(path).stem)
    try:
        editor=scene.sequence_editor_create();strips=editor.strips if hasattr(editor,'strips') else editor.sequences
        v=strips.new_movie('星轨画面',path,2,1,fit_method='ORIGINAL');fps=round(v.fps) or 30
        scene.render.fps=fps;scene.render.fps_base=1.;scene.render.resolution_x=v.elements[0].orig_width;scene.render.resolution_y=v.elements[0].orig_height;scene.render.resolution_percentage=100
        strips.new_sound('钢琴音轨',path,1,1);scene.frame_end=v.frame_final_duration;scene.sync_mode='AUDIO_SYNC';scene.view_settings.view_transform='Standard';scene.astral_score.last=path
        return scene
    except Exception:
        bpy.data.scenes.remove(scene);raise

class ASTRAL_OT_preview(bpy.types.Operator):
    bl_idname='astral_score.watch';bl_label='在新场景打开剪辑';bl_description='在单独的新场景中加入成片和音轨；不会修改原场景中的物体'
    def execute(self,context):
        try:
            scene=import_movie(context.scene.astral_score.last);context.window.scene=scene
            if context.area:context.area.type='SEQUENCE_EDITOR';context.area.spaces.active.view_type='SEQUENCER_PREVIEW'
        except Exception as exc:self.report({'ERROR'},str(exc));return {'CANCELLED'}
        return {'FINISHED'}

class ASTRAL_PT_panel(bpy.types.Panel):
    bl_idname='ASTRAL_PT_score';bl_label='星轨琴谱 · MIDI 1.2';bl_space_type='VIEW_3D';bl_region_type='UI';bl_category='星轨琴谱'
    def draw(self,context):
        s=context.scene.astral_score;layout=self.layout;layout.use_property_split=True;layout.use_property_decorate=False
        box=layout.column(align=True);box.prop(s,'midi');box.prop(s,'sound');box.prop(s,'folder')
        layout.label(text='音频留空自动配琴声，默认导出至 MIDI 目录',icon='INFO')
        if not s.sound:layout.prop(s,'tone')
        layout.prop(s,'style')
        stage=s.style=='STAGE'
        box=layout.column(align=True);box.prop(s,'display')
        if s.display!='OFF':
            box.prop(s,'title');box.prop(s,'subtitle')
            if stage:
                if s.display=='FADE':box.prop(s,'title_seconds')
                box.prop(s,'intro')
        box=layout.column(align=True);box.prop(s,'aspect');box.prop(s,'quality');box.prop(s,'fps')
        layout.prop(s,'more',text='声部与动效',emboss=False,icon='TRIA_DOWN' if s.more else 'TRIA_RIGHT')
        if s.more:
            box=layout.box()
            for key in ('mode','split','speed','lead','scroll','jump'):box.prop(s,key)
            if stage:
                for key in ('depth','glow','keybed','bars','adaptive','poly','retain'):box.prop(s,key)
            if not stage or not s.retain:box.prop(s,'linger')
        layout.separator()
        if not binary():layout.label(text='未找到 FFmpeg',icon='ERROR')
        if _job:layout.operator('astral_score.cancel',icon='CANCEL')
        else:
            layout.operator('astral_score.export',text='试渲染前 8 秒',icon='PLAY').draft=True
            row=layout.row();row.scale_y=1.5;row.operator('astral_score.export',text='导出完整 MP4',icon='RENDER_ANIMATION').draft=False
        if _message:
            for i in range(0,len(_message),24):layout.label(text=_message[i:i+24])
        if s.last and Path(s.last).is_file():
            layout.label(text=Path(s.last).name,icon='FILE_MOVIE');layout.operator('wm.path_open',text='打开输出文件夹',icon='FILE_FOLDER').filepath=str(Path(s.last).parent);layout.operator('astral_score.watch',icon='SEQUENCE')

classes=(ASTRAL_Settings,ASTRAL_OT_render,ASTRAL_OT_cancel,ASTRAL_OT_preview,ASTRAL_PT_panel)
def register():
    for cls in classes:bpy.utils.register_class(cls)
    bpy.types.Scene.astral_score=PointerProperty(type=ASTRAL_Settings)

def unregister():
    global _job
    if bpy.app.timers.is_registered(poll_job):bpy.app.timers.unregister(poll_job)
    if _job:
        _job.cancel();_job.proc.wait();_job.tmp.cleanup();_job=None
    del bpy.types.Scene.astral_score
    for cls in reversed(classes):bpy.utils.unregister_class(cls)
