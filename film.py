"""Offline worker. Run with Blender's bundled Python; never imports bpy."""
import bisect, json, math, os, subprocess, sys, tempfile, traceback
from pathlib import Path
from score import read,piano
from ink import *

class Hit:
    def __init__(self,n):
        self.t=n.t;self.tick=n.tick;self.side=n.side;self.notes=[];self.links=0;self.prev=0;self.next=None
    def finish(self):
        self.notes.sort(key=lambda a:a.pitch);self.vel=max(n.vel for n in self.notes)/127
        self.beats=min(n.beats for n in self.notes);self.v=[]
        for n in self.notes:
            degree=n.pitch//12*7+(0,0,1,1,2,3,3,4,4,5,5,6)[n.pitch%12]
            self.v.append(max(-12,min(12,(29 if self.side else 41)-degree))*5)
        self.tip=(self.v[0] if self.side else self.v[-1]);self.stem=max(self.v)+33
        self.beams=2 if self.beats<.32 else (1 if self.beats<.81 else 0)

def timeline(notes,q,j):
    hits=[]
    for n in notes:
        if n.side!=j:continue
        if not hits or n.t-hits[-1].t>.012:hits.append(Hit(n))
        if n.pitch not in (a.pitch for a in hits[-1].notes):hits[-1].notes.append(n)
    for h in hits:h.finish()
    for a,b in zip(hits,hits[1:]):
        if (a.tick//(2*q)==b.tick//(2*q) and b.tick-a.tick<=q*.72 and b.t-a.t<.85):
            a.links=b.prev=min(a.beams,b.beams);a.next=b
    # Use a common beam for every group rather than joining a zigzag of stem tips.
    a=0
    while a<len(hits):
        b=a
        while b<len(hits)-1 and hits[b].links:b+=1
        if b>a:
            group=hits[a:b+1];rise=max(-10,min(10,group[-1].stem-group[0].stem))
            slope=rise/(group[-1].t-group[0].t)
            base=max(h.stem-slope*(h.t-group[0].t) for h in group)-5
            for h in group:h.stem=base+slope*(h.t-group[0].t)
        a=b+1
    return hits,[x.t for x in hits]

class Film(Canvas):
    def __init__(self,opt,notes,q):
        super().__init__(opt['w'],opt['h'],opt['title'],opt['subtitle']);self.opt=opt
        self.sides=[timeline(notes,q,j) for j in (0,1)];self.speed=opt['scroll'];self.t=0
        self.dx=.748 if self.W<700 else .91;self.dy=-.682 if self.W<700 else -.44
        self.cx=self.W*.485;self.cy=self.H*.665;self.depth=1280 if self.W<700 else 2200
    def project(self,u,v):
        k=1/max(.26,1+u/self.depth)
        return self.cx+(self.dx*u+.91*v)*k,self.cy+(self.dy*u+.34*v)*k,k
    def uv(self,h,v=None):
        return (h.t-self.t)*self.speed,(-82 if h.side==0 else 82)+(h.tip if v is None else v)
    def pt(self,h,v=None):return self.project(*self.uv(h,v))
    def lines(self,j):
        c=self.c;mid=82 if j else -82
        for i in range(-2,3):
            v=mid+i*10
            for a,b,w in [(-760,-220,1.43),(-220,18,1.06),(18,314,.91),(314,650,.71),(650,2010,.56)]:
                segment(c,self.project(a,v)[:2],self.project(b,v)[:2],w,(.036,.024,.034,.90))
    def marks(self,h):
        c=self.c;u,v0=self.uv(h,0);x,y,k=self.project(u,v0)
        if not (-145<x<self.W+140 and -140<y<self.H+140):return
        def point(du,dv):return self.project(u+du,v0+dv)[:2]
        def beam(du,dv,du2,dv2,w,color=INK):segment(c,point(du,dv),point(du2,dv2),w*k,color)
        for v in range(30,int(max(h.v))+1,10):beam(-9,v,9,v,1.1)
        for v in range(-30,int(min(h.v))-1,-10):beam(-9,v,9,v,1.1)
        if h.beats<3.65:
            beam(-5,min(h.v),-5,h.stem,1.46)
            for z in range(h.links):
                p=point(-5,h.stem-6*z);un,vn=self.uv(h.next,h.next.stem-6*z);q=self.project(un-5,vn)[:2]
                segment(c,p,q,k*4.4,INK);segment(c,p,q,k*2.9,BRONZE)
            for z in range(max(h.links,h.prev),h.beams):
                v=h.stem-6*z;stroke(c,*BRONZE);width(c,k*2.65);move(c,*point(-5,v));curve(c,*point(4,v-4),*point(4,v-12),*point(13,v-16));draw(c)
        for a,v in zip(h.notes,h.v):
            x,y=point(0,v);fill(c,*INK);dot(c,x,y,5.8*k,.74,-.16)
            if a.beats>=1.8:
                fill(c,.44,.415,.395,1);dot(c,x,y,3.8*k,.49,-.32)
            if a.pitch%12 in (1,3,6,8,10):
                for off in (-1.9,1.9):
                    beam(-14+off,v-7,-14+off,v+7,1.04);beam(-18,v+off+.9,-10,v+off-.9,1.6)
    def lights(self,h):
        c=self.c;j=h.side;dt=self.t-h.t
        if not 0<=dt<self.opt['linger']:return
        f=(1-(dt/self.opt['linger'])**1.45);power=min(1,(.62+h.vel*.4)*f+.27*math.exp(-dt*7))
        for v in h.v:
            x,y,k=self.pt(h,v)
            if x< -60 or y>self.H+60:continue
            r=k*(5.55+1.9*math.exp(-dt*10));glow(c,self.halo[j],x,y,10*r,power*.84)
            glow(c,self.halo[j],x,y,2.9*r,power*.91);fill(c,*LIGHT[j],power);dot(c,x,y,r,.76,-.2)
            if dt<.24:
                fill(c,1,.99,.96,(1-dt/.24)*.95);dot(c,x,y,r*.69,.71,-.2)
    def flight(self,hits,times):
        i=bisect.bisect_right(times,self.t)
        if i==len(hits):return
        nxt=hits[i];j=nxt.side;c=self.c;finish=nxt.t
        if i:
            old=hits[i-1];start=old.t
            if finish-start>2.4:start=finish-.56;old=None
        else: start=finish-.56;old=None
        if self.t<start:return
        p=(self.t-start)/(finish-start);x1,y1,k1=self.pt(nxt)
        if old is not None:x0,y0,k0=self.pt(old)
        else:x0,y0,k0=x1-46,y1+38,k1
        h=min(110,13+math.sqrt(finish-start)*45)*self.opt['jump']
        def path(t):
            lift=4*t*(1-t)*h
            return x0+(x1-x0)*t+.105*lift,y0+(y1-y0)*t-lift
        x,y=path(p);k=k0+(k1-k0)*p;tail=max(0,p-min(.9,.185/(finish-start)));prev=path(tail)
        for s in range(1,19):
            a=s/18;xy=path(tail+(p-tail)*a)
            segment(c,prev,xy,(1+a*6)*k,(*COLORS[j],a*.13));segment(c,prev,xy,(.22+2*a)*k,(*LIGHT[j],a*.95));prev=xy
        glow(c,self.halo[j],x,y,k*29,.88);fill(c,1,.98,1,1);dot(c,x,y,k*2.62)
    def render(self,t):
        self.t=t;self.frame[:]=self.bg
        self.lines(0);self.lines(1)
        for j,(hits,times) in enumerate(self.sides):
            a=bisect.bisect_left(times,t-790/self.speed);b=bisect.bisect_right(times,t+min(1900,self.W*2.0)/self.speed)
            for h in hits[a:b]:self.marks(h)
            for h in hits[bisect.bisect_left(times,t-self.opt['linger']):bisect.bisect_right(times,t)]:self.lights(h)
            self.flight(hits,times)
        self.header(1 if self.opt['hold'] else max(0,min(1,(4.5-t)*1.6)))
        flush(self.c);return memoryview(self.frame).cast('B')

def main(config):
    opt=json.loads(Path(config).read_text('utf-8'));dest=Path(opt['dest']);folder=dest.parent
    def status(s):print(s,flush=True)
    opt['grid']=[]
    status('读取 MIDI');notes,q=read(opt['midi'],opt['split'],opt['mode'],opt['speed'],opt['grid']);lead=opt['lead'];fps=opt['fps']
    seconds=lead+max(n.off for n in notes)+1.22
    if opt['limit']:seconds=min(seconds,opt['limit'])
    total=math.ceil(seconds*fps);seconds=total/fps
    with tempfile.TemporaryDirectory(dir=folder,prefix='.astral-') as temp:
        wav=Path(temp)/'piano.wav';movie=Path(temp)/'video.mp4';sound=opt['sound']
        metadata=[]
        if not sound:
            if opt.get('tone')=='GRAND':
                from grand import perform, CREDIT
                status('加载本地三角钢琴 · %d 个音符'%len(notes))
                perform(notes,seconds,lead,wav,opt['ffmpeg'])
                metadata=['-metadata','comment='+CREDIT]
            else:
                status('本地合成琴声 · %d 个音符'%len(notes));piano(notes,seconds,lead,wav)
            sound=str(wav)
        status('绘制星空与谱面')
        if opt.get('style')=='STAGE':
            from stage import Stage
            movie_scene=Stage(opt,notes,q,timeline)
            metadata+=['-vf','fade=t=in:d=0.54,fade=t=out:st=%.6f:d=0.76'%max(0,seconds-.78)]
        else:movie_scene=Film(opt,notes,q)
        # Soundtrack zero corresponds to MIDI zero. Add the same lead-in to both timelines.
        filters=[]
        if opt['sound']:
            if opt['speed']!=1:filters.append('atempo=%.6f'%opt['speed'])
            filters.append('adelay=%d:all=1'%round(lead*1000))
        filters+=['apad','afade=t=out:st=%.6f:d=0.32'%max(0,seconds-.32)]
        cmd=[opt['ffmpeg'],'-nostdin','-hide_banner','-loglevel','error','-f','rawvideo','-pixel_format','rgba','-video_size',f"{opt['w']}x{opt['h']}",'-framerate',str(fps),'-i','pipe:0','-i',sound,'-map','0:v:0','-map','1:a:0','-af',','.join(filters),'-t',str(seconds),'-c:v','libx264','-preset','veryfast','-crf','17','-pix_fmt','yuv420p','-c:a','aac','-ar','44100','-b:a','224k','-movflags','+faststart',*metadata,str(movie)]
        with subprocess.Popen(cmd,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL) as p:
            try:
                for i in range(total):
                    if i%max(1,fps//3)==0:status('绘制 %d%%  ·  %d / %d 帧'%(i*100/total,i,total))
                    p.stdin.write(movie_scene.render(i/fps-lead))
                p.stdin.close()
                if p.wait()!=0:raise RuntimeError('视频编码失败，请检查音频格式和磁盘空间')
            except BaseException:
                if p.poll() is None:p.terminate()
                raise
        # Avoid replacing an existing file, including concurrent exports.
        # macOS renamex_np(RENAME_EXCL) atomically refuses a colliding name.
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True)
        if libc.renamex_np(os.fsencode(movie),os.fsencode(dest),4):
            code=ctypes.get_errno();raise OSError(code,os.strerror(code),str(dest))
        status('完成 · %d 帧 / %.2f 秒'%(total,seconds))
if __name__=='__main__':
    import signal
    def cancel(*args):raise SystemExit(130)
    signal.signal(signal.SIGTERM,cancel)
    main(sys.argv[1])
