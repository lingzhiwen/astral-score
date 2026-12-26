"""Standard MIDI files -> timed notes. No external sequencer or sound bank."""
import bisect, collections, math, struct, wave
from dataclasses import dataclass
from pathlib import Path

@dataclass
class Note:
    tick:int
    end:int
    release:int
    pitch:int
    vel:int
    track:int
    channel:int
    side:int=0
    t:float=0
    off:float=0
    beats:float=0

class Stream:
    def __init__(self, data): self.data,self.pos=data,0
    def take(self,n):
        a=self.pos; self.pos+=n
        if self.pos>len(self.data): raise ValueError('MIDI 文件不完整')
        return self.data[a:self.pos]
    def byte(self): return self.take(1)[0]
    def num(self,n): return int.from_bytes(self.take(n),'big')
    def vlq(self):
        val=0
        for _ in range(4):
            b=self.byte();val=(val<<7)|(b&127)
            if b<128:return val
        raise ValueError('MIDI 变长数值错误')

def read(path,split=60,mode='AUTO',speed=1.0,grid=None):
    signatures={0:(4,4)}
    file=Path(path)
    if file.stat().st_size>64000000: raise ValueError('MIDI 文件超过 64 MB')
    s=Stream(file.read_bytes())
    if s.take(4)!=b'MThd':raise ValueError('请选择标准 MIDI 文件（.mid 或 .midi）')
    h=Stream(s.take(s.num(4)));fmt,nt,q=h.num(2),h.num(2),h.num(2)
    if fmt not in (0,1) or not 0<q<32768: raise ValueError('仅支持标准 MIDI 0/1 和 PPQ 时间制，请先用编曲软件转换')
    tempo=[(0,500000)]; events=[]; last=0
    for tr in range(nt):
        while True:
            tag=s.take(4); data=s.take(s.num(4))
            if tag==b'MTrk':break
        r=Stream(data);tick=0;run=None
        while r.pos<len(data):
            tick+=r.vlq();last=max(last,tick); b=r.byte()
            if b<128:
                if run is None:raise ValueError('无效的 MIDI 事件')
                r.pos-=1;b=run
            if b==255:
                typ=r.byte();v=r.take(r.vlq());run=None
                if typ==81 and len(v)==3 and any(v):tempo.append((tick,int.from_bytes(v,'big')))
                if typ==88 and len(v)>=2 and v[0] and v[1]<=6:signatures[tick]=(v[0],1<<v[1])
                if typ==47:break
            elif b in (240,247):r.take(r.vlq());run=None
            elif b<240:
                run=b;k=b>>4;ch=b&15;a=r.byte();v=0 if k in (12,13) else r.byte()
                if max(a,v)>127:raise ValueError('无效的 MIDI 通道数据')
                if ch!=9 and (k in (8,9) or k==11 and a in (64,120,123)):
                    events.append((tick,tr,ch,k,a,v))
            else:raise ValueError('无法解析 MIDI 系统事件')
    times=[];secs=[];rates=[];acc=0
    for t,m in sorted(dict(tempo).items()):
        if times:acc+=(t-times[-1])*rates[-1]
        times.append(t);secs.append(acc);rates.append(m/(q*1e6*speed))
    def seconds(t):
        i=bisect.bisect_right(times,t)-1
        return secs[i]+(t-times[i])*rates[i]
    notes=[]; held=collections.defaultdict(collections.deque);ped=[False]*16; tail=[[] for _ in ped]
    def stop(n,t):
        n.end=max(t,n.tick+1)
        if ped[n.channel]:tail[n.channel].append(n)
        else:n.release=n.end
    for t,tr,ch,k,a,v in sorted(events,key=lambda e:e[0]):
        key=tr,ch,a
        if k==9 and v:
            n=Note(t,0,0,a,v,tr,ch);notes.append(n);held[key].append(n)
        elif k in (8,9):
            if held[key]:stop(held[key].popleft(),t)
        elif a==64:
            ped[ch]=v>=64
            if not ped[ch]:
                for n in tail[ch]:n.release=max(t,n.end)
                tail[ch].clear()
        else:
            for key,d in held.items():
                if key[1]==ch:
                    while d:stop(d.popleft(),t)
            if a==120:
                for n in tail[ch]:n.release=max(t,n.end)
                tail[ch].clear()
    if not notes: raise ValueError('没有可演奏的音符（已忽略第 10 通道打击乐）')
    tracks=collections.defaultdict(list)
    for n in notes: tracks[n.track].append(n.pitch)
    means={k:sum(v)/len(v) for k,v in tracks.items()}; low=min(means,key=means.get)
    use_tracks=(mode=='TRACK' and len(means)>1) or (mode=='AUTO' and len(means)==2 and max(means.values())-means[low]>5)
    for n in notes:
        if not n.end:n.end=max(n.tick+q//2,last)
        if not n.release:n.release=max(last,n.end)
        n.t=seconds(n.tick);n.off=max(n.t+.045,seconds(n.release));n.beats=(n.end-n.tick)/q
        n.side=int(means[n.track]<(min(means.values())+max(means.values()))*.5) if use_tracks else int(n.pitch<split)
    if max(n.off for n in notes)>7200:raise ValueError('请先将 MIDI 分成两小时以内的分段')
    if grid is not None:
        starts=sorted(signatures);end=max(a.end for a in notes)
        for initial,stop in zip(starts,starts[1:]+[end]):
            numerator,denominator=signatures[initial];bar=max(1,4*q*numerator/denominator)
            tick=initial
            while tick<min(end,stop) and len(grid)<50000:
                grid.append(seconds(tick));tick+=bar
    return notes,q

def piano(notes,duration,lead,path):
    import numpy as np
    rate=44100;size=round(duration*rate);rng=np.random.default_rng(17)
    # Sum blocks independently, retaining ringing notes across block boundaries.
    cache=collections.OrderedDict()
    def sample(key):
        if key in cache:
            cache.move_to_end(key);return cache[key]
        f=440*2**((key-69)/12);t=np.arange(int(rate*min(8.,max(2.,6*(220/f)**.33))))/rate
        s=np.zeros(len(t));stiff=.00011+.0001*(f/800)**1.8
        for h,w in enumerate((1,.54,.29,.21,.095,.078,.046,.032,.021,.016,.014,.009),1):
            hz=f*h*math.sqrt((1+stiff*h*h)/(1+stiff))
            if hz>18000:break
            a=t*(2*math.pi*hz);phi=rng.uniform(-.4,.4)
            envelope=np.exp(-t*(.65+.42*(f/330)**.62)*(1+.27*(h-1)))
            s+=w*envelope*(np.sin(a+phi)*.6+.22*np.sin(a*1.00087+phi)+.18*np.sin(a*.99912+phi))
        s+=rng.normal(size=len(t))*.024*np.exp(-t*100)
        s*=np.minimum(t*240,1)*np.clip((t[-1]-t)*8,0,1)
        cache[key]=s.astype('f')
        if len(cache)>48:cache.popitem(last=False)
        return cache[key]
    with wave.open(str(path),'wb') as out:
        out.setparams((2,2,rate,0,'NONE','NONE'));i=0;voices=[]; carry=np.zeros((rate,2),dtype='f')
        for start in range(0,size,rate*8):
            length=min(size-start,rate*8);end=start+length
            while i<len(notes) and (notes[i].t+lead)*rate<end:
                n=notes[i];voices.append(n);i+=1
            buf=np.zeros((length+rate,2),dtype='f')
            for n in voices:
                first=round((n.t+lead)*rate);a=max(0,start-first);b=min(end-first,round((n.off-n.t+.58)*rate))
                if b<=a or a>=8*rate:continue
                snd=sample(n.pitch);b=min(len(snd),b)
                if b<=a:continue
                src=snd[a:b]*(.23*(n.vel/100)**1.32);rel=round((n.off-n.t)*rate)-a
                j=max(0,rel)
                if j<len(src):src[j:]*=np.exp(-np.arange(j-rel,len(src)-rel)/(rate*.101))
                pan=max(-.33,min(.33,(n.pitch-60)/96));idx=first+a-start
                buf[idx:idx+len(src),0]+=src*(1-pan);buf[idx:idx+len(src),1]+=src*(1+pan)
            voices=[n for n in voices if (min(n.off+.58,n.t+8)+lead)*rate>end]
            for delay,gain,ch in ((.039,.09,1),(.057,.1,0),(.088,.074,0),(.134,.072,1),(.206,.04,0),(.283,.033,1),(.368,.02,0),(.44,.017,1)):
                off=int(rate*delay);buf[off:off+length,ch]+=gain*buf[:length,1-ch]
            buf[:rate]+=carry;carry=buf[length:].copy()
            if end==size:
                m=min(length,int(.35*rate));buf[length-m:length]*=np.linspace(1,0,m)[:,None]
            out.writeframes((np.tanh(buf[:length])*30000).astype('<i2').tobytes())
