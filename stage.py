# SPDX-License-Identifier: GPL-3.0-or-later
"""Portrait grand staff with a single projective camera and beat-locked spheres."""
from bisect import bisect_left, bisect_right
import math
import numpy as np
from ink import (Canvas, INK, segment, dot, glow, save, restore, fill, stroke,
                 move, line, area, curve, draw, width, text_line, label, flush)

GOLD=(.395,.239,.058,1)
NOTES=((.976,.74,1.),(1.,.731,.46))
ORBS=((1.,.893,1.),(1.,.952,.775))

def polygon(c,points,color):
    fill(c,*color);move(c,*points[0])
    for p in points[1:]:line(c,*p)
    area(c)

def ease(x):
    u=min(1.,max(0.,x));return u*u*(3-2*u)

def travel(sides,end,base,adaptive):
    # Integrate a smoothed density field. All voices, bars and the camera use
    # the same spatial clock, so a tempo change cannot move a landing off beat.
    t=np.arange(-6,end+8,.1);rate=np.full_like(t,base)
    if adaptive:
        for _,times in sides:
            for a,b in zip(times,times[1:]):
                if b-a>.20:continue
                target=min(base*2.35,18/max(.055,b-a))
                if target<=base:continue
                i=max(0,int((a+5)*10));j=i+23
                ramp=np.clip((1.02-np.abs(t[i:j]-(a+b)*.5))/.84,0,1)
                rate[i:j]=np.maximum(rate[i:j],base+(target-base)*ramp*ramp*(3-2*ramp))
    distances=np.cumsum(rate)*.1
    return lambda x:float(np.interp(x,t,distances))

class Stage(Canvas):
    def __init__(self,opt,notes,q,timeline):
        super().__init__(opt['w'],opt['h'],'','',True)
        self.opt=opt;self.sides=[timeline(notes,q,j) for j in range(2)]
        wide=self.W>700;self.cx=self.W*(.52 if wide else .557);self.cy=self.H*(.575 if wide else .49)
        self.dx=1.06 if wide else .51;self.depth=self.H*(1.13 if wide else .64)/opt['depth']
        self.s=1.14 if wide else min(1.,self.H/850+.015)
        self.position=travel(self.sides,max(n.off for n in notes),opt['scroll']*1.22,opt['adaptive'])
        self.first=self.position(notes[0].t)-92;self.last=self.position(max(n.off for n in notes))+29
        self.bars=[self.position(t) for t in opt['grid'] if self.first+98<self.position(t)<self.last-22]
        self.lookup=[]
        for hits,times in self.sides:
            self.lookup.append([self.position(t) for t in times])
            for h in hits:
                h.dist=self.position(h.t);h.v=[v*1.25 for v in h.v]
                h.stem=max(h.v)+41
            for i,h in enumerate(hits):
                if not h.links or h.prev:continue
                b=i+1
                while b<len(hits)-1 and hits[b].links:b+=1
                group=hits[i:b+1];slope=max(-12,min(12,group[-1].stem-h.stem))/(group[-1].dist-h.dist)
                top=max(a.stem-(a.dist-h.dist)*slope for a in group)
                for a in group:a.stem=top+(a.dist-h.dist)*slope
        if opt['title']:
            latin=opt['title'].isascii();face='AvenirNext-HeavyItalic' if latin else 'STKaiti'
            self.title=text_line(opt['title'],face,51 if latin else 56,2.8,min(482,self.W*.89))
            self.subtitle=text_line(opt['subtitle'],'SnellRoundhand',28,1.15,min(400,self.W*.75)) if opt['subtitle'] else None
        self.white=(1.,.985,.965)

    def xy(self,u,v):
        k=1/max(.29,1+u/self.depth);v*=self.s
        return self.cx+(self.dx*u+v)*k,self.cy+(-u+.074*v)*k

    def point(self,h,v):
        u=h.dist-self.now;x,y=self.xy(u,self.mid(h.side)+v)
        return x,y,self.s/max(.29,1+u/self.depth)

    @staticmethod
    def mid(j):return -106 if not j else 106

    def block(self,u0,u1,v0,v1,color):
        p=self.xy;polygon(self.c,(p(u0,v0),p(u1,v0),p(u1,v1),p(u0,v1)),color)

    def start_page(self,u):
        c=self.c;p=self.xy
        if u < -self.depth*.62 or p(u,-150)[1]>self.H+100:return
        # Two octaves of foreshortened ivory keys at the beginning of the scroll.
        for mid in (-106,106):
            for i in range(10):
                a=u-20-15*i
                self.block(a,a-15,mid-40,mid+40,(.071,.057,.055,1))
                self.block(a-.7,a-14.4,mid-39.25,mid+39.25,(.71,.68,.64,1))
            for i in (1,2,4,5,6,8,9):
                a=u-20-15*i;self.block(a+4,a-4,mid-12,mid+40,(.025,.02,.03,1))
        # Draw both clefs directly on the paper instead of relying on a music font.
        k=self.s/max(.3,1+(u+21)/self.depth)
        for dv,color,wt in ((1.3,(.075,.041,.01,.85),4.3),(0,GOLD,3.25)):
            def g(x,y):return p(u+23+x,-106+y+dv)
            stroke(c,*color);width(c,wt*k);move(c,*g(1,18));curve(c,*g(13,12),*g(7,-4),*g(-3,4));curve(c,*g(-18,17),*g(9,32),*g(12,12));curve(c,*g(19,-8),*g(-13,-20),*g(-3,-41));curve(c,*g(15,-29),*g(3,-8),*g(1,4));curve(c,*g(-2,30),*g(-5,45),*g(-13,34));draw(c)
            def f(x,y):return p(u+24+x,106+y+dv)
            move(c,*f(-5,-12));curve(c,*f(-16,-26),*f(6,-30),*f(6,-12));curve(c,*f(6,4),*f(-3,14),*f(-13,18));draw(c)
            fill(c,*color);dot(c,*f(-6,-12),k*4.5,.82)
            for y in (-18,-6):dot(c,*f(13,y),k*2.1)
        for mid in (-106,106):
            for i in (-1,1):
                a=u+54;v=mid+10*i
                self.block(a-6,a+5,v-6,v+6,GOLD);self.block(a-2,a+1,v-3,v+3,INK)
        stroke(c,*INK);width(c,k*1.9);move(c,*p(u-3,-131));curve(c,*p(u-13,-93),*p(u+1,-14),*p(u-11,0));curve(c,*p(u+1,14),*p(u-13,93),*p(u-3,131));draw(c)

    def staff(self,lo,hi):
        c=self.c;p=self.xy;a=self.first-self.now;b=self.last-self.now
        if a>hi or b<lo:return
        for mid in (-106,106):
            for i in range(-2,3):
                v=mid+i*12.5;self.block(max(lo,a),min(hi,b),v-.76,v+.76,(.027,.019,.024,.97))
        if self.opt['bars']:
            for u in self.bars[bisect_left(self.bars,lo+self.now):bisect_right(self.bars,hi+self.now)]:
                d=u-self.now;segment(c,p(d,-131),p(d,131),1.35*self.s/(1+d/self.depth),INK)
        if lo<=a<hi:
            segment(c,p(a,-131),p(a,131),1.8*self.s/(1+a/self.depth),INK)
            if self.opt['keybed']:self.start_page(a)
        if lo<=b<hi:
            self.block(b-2,b+2,-131,131,INK);self.block(b-7,b-6,-131,131,INK)

    def mark(self,h):
        c=self.c;u=h.dist-self.now;mid=self.mid(h.side);x,y,k=self.point(h,0)
        if not (-195*k<x<self.W+195*k and -25<y<self.H+40):return
        def p(a,b):return self.xy(u+a,mid+b)
        # Landing pads and stems sit on the same plane as the perspective staff.
        for sign,bound in ((1,max(h.v)),(-1,-min(h.v))):
            for i in range(3,int(bound/12.5)+1):
                v=i*12.5*sign;segment(c,p(-10,v),p(10,v),1.26*k)
        if h.beats<3.65:
            segment(c,p(-4,min(h.v)),p(-4,h.stem),1.48*k)
            for z in range(h.links):
                v=h.stem-7*z;v2=h.next.stem-7*z;d=h.next.dist-h.dist
                for offset,color in ((1.3,(.08,.045,.016,.91)),(0,GOLD)):
                    polygon(c,[p(-4,v+offset),p(d-4,v2+offset),p(d-4,v2-5+offset),p(-4,v-5+offset)],color)
            for z in range(max(h.prev,h.links),h.beams):
                v=h.stem-7*z;stroke(c,*GOLD);width(c,k*3.3);move(c,*p(-4,v));curve(c,*p(2,v-4),*p(1,v-10),*p(10,v-14));draw(c)
        for n,v in zip(h.notes,h.v):
            x,y=p(0,v);r=k*7.5
            if k>.47:
                fill(c,.025,.016,.016,.43);dot(c,x+.85*k,y+2.35*k,r*1.05,.64,.16)
            fill(c,*INK);dot(c,x,y,r,.655,.16)
            if h.beats>=1.85:
                fill(c,.36,.34,.34,1);dot(c,x,y,r*.70,.46,.18)
            if n.pitch%12 in (1,3,6,8,10) and k>.49:
                for off in (-2.15,2.15):
                    segment(c,p(-14+off,v-7),p(-14+off,v+7),1.03*k)
                    segment(c,p(-18,v+off+.9),p(-10,v+off-.9),1.4*k)

    def light(self,h):
        c=self.c;j=h.side;age=self.t-h.t
        fade=1 if self.opt['retain'] else 1-ease(age/self.opt['linger'])
        if fade<=0:return
        punch=math.exp(-age*12);a=self.opt['glow'];intensity=.64+.35*h.vel
        for v in h.v:
            x,y,k=self.point(h,v);r=k*(7.55+1.05*punch)
            if x< -45 or x>self.W+45 or y>self.H+54:continue
            if a:
                glow(c,self.halo[j],x,y,4.3*r,min(1,fade*a*(.46+.28*punch)*intensity))
                glow(c,self.halo[j],x,y,r*1.72,min(1,fade*a*.84))
            fill(c,*NOTES[j],fade*.98);dot(c,x,y-.6*k,r,.68,.16)
            fill(c,*ORBS[j],fade*(.34+.59*punch));dot(c,x-.42*k,y-1.62*k,r*.78,.59,.17)

    def bounce(self,hits,times):
        i=bisect_right(times,self.t);c=self.c
        if i==len(hits):return
        future=hits[i];j=future.side;prev=hits[i-1] if i else None
        gap=future.t-prev.t if prev else .55
        launch=future.t-min(.86,gap)
        if self.t<launch:return
        t=(self.t-launch)/(future.t-launch);arc=4*t*(1-t)
        lift=self.opt['jump']*min(52,7+64*(future.t-launch))
        targets=future.v if self.opt['poly'] else [future.v[0 if j else -1]]
        for ix,v in enumerate(targets):
            x1,y1,k1=self.point(future,v)
            if prev and gap<=.86:
                pos=round(ix*(len(prev.v)-1)/(len(targets)-1)) if len(targets)>1 else (0 if j else -1)
                x0,y0,k0=self.point(prev,prev.v[pos])
            else:
                x0,y0,k0=x1-self.dx*(future.dist-self.now),self.cy+(v+self.mid(j))*.074*self.s+8,self.s
            k=k0*(1-t)+k1*t;r=6.05*k
            x=x0+(x1-x0)*t;ground=y0+(y1-y0)*t
            y=ground-lift*arc*k-r*(.47+.2*arc)
            if gap>.86 or prev is None: y-=44*(1-t)**2
            fill(c,.075,.044,.055,.24*(1-.7*arc));dot(c,x+2,ground+2,r,.37)
            if self.opt['glow']:glow(c,self.halo[j],x,y,3.75*r,min(.95,.61*self.opt['glow']))
            fill(c,*NOTES[j],1);dot(c,x,y,r,1-.12*(1-arc)**3)
            fill(c,*ORBS[j],1);dot(c,x-r*.06,y-r*.12,r*.90,.98)
            fill(c,1,1,1,.78);dot(c,x-r*.29,y-r*.36,r*.27)

    def caption(self,t):
        if not self.title:return
        c=self.c;x=self.W/2;y=self.H*.236;duration=self.opt['title_seconds']
        a=ease((t+.55)/.64)*(1 if self.opt['hold'] else ease((duration-t)/.9))
        if not a:return
        if self.opt['intro'] and t<duration:
            opacity=a*ease((duration-t)/1.15);cy=y-91
            stroke(c,1,1,1,opacity);width(c,5);move(c,x-29,cy);curve(c,x-29,cy-40,x+29,cy-40,x+29,cy);draw(c)
            for sign in (-1,1):
                side=x+28*sign;segment(c,(side,cy+1),(side-sign*1.3,cy+15),10,(1,1,1,opacity))
        for txt,dy in ((self.title,0),(self.subtitle,39)):
            if txt:
                label(c,txt,x+1.4,y+dy+2,(0,0,0,.78*a));label(c,txt,x,y+dy,(*self.white,a))

    def render(self,t):
        self.t=t;self.now=self.position(t);self.frame[:]=self.bg
        lo=-self.depth*(self.H-self.cy+80)/(self.depth+self.H-self.cy+80);hi=self.depth*5.4
        self.staff(lo,hi)
        for j,(hits,times) in enumerate(self.sides):
            axis=self.lookup[j];a=bisect_left(axis,self.now+lo);b=bisect_right(axis,self.now+hi)
            for h in reversed(hits[a:b]):self.mark(h)
            for h in hits[a:bisect_right(times,t)]:self.light(h)
            self.bounce(hits,times)
        self.caption(t);flush(self.c);return memoryview(self.frame).cast('B')
