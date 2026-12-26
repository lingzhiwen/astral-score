"""macOS Quartz renderer. Coordinates are in points, positive Y down."""
import ctypes as c, math
import numpy as np
D=c.c_double;P=c.c_void_p;I=c.c_long;U=c.c_uint
class Pt(c.Structure): _fields_=[('x',D),('y',D)]
class Box(c.Structure): _fields_=[('x',D),('y',D),('w',D),('h',D)]
class Range(c.Structure): _fields_=[('loc',I),('len',I)]
def framework(n):return c.CDLL('/System/Library/Frameworks/'+n+'.framework/'+n)
cg=framework('CoreGraphics');cf=framework('CoreFoundation');ct=framework('CoreText')
def fun(lib,name,out,*args):
    f=getattr(lib,name);f.restype=out;f.argtypes=args;return f

def cmd(name,*args):return fun(cg,'CGContext'+name,None,P,*args)
space=fun(cg,'CGColorSpaceCreateDeviceRGB',P)()
context=fun(cg,'CGBitmapContextCreate',P,P,I,I,I,I,P,U)
save=cmd('SaveGState');restore=cmd('RestoreGState');translate=cmd('TranslateCTM',D,D);scale=cmd('ScaleCTM',D,D);rotate=cmd('RotateCTM',D)
fill=cmd('SetRGBFillColor',D,D,D,D);stroke=cmd('SetRGBStrokeColor',D,D,D,D);width=cmd('SetLineWidth',D);move=cmd('MoveToPoint',D,D);line=cmd('AddLineToPoint',D,D);curve=cmd('AddCurveToPoint',D,D,D,D,D,D);draw=cmd('StrokePath');area=cmd('FillPath');ellipse=cmd('FillEllipseInRect',Box);alpha=cmd('SetAlpha',D);blend=cmd('SetBlendMode',I);cap=cmd('SetLineCap',I);flush=cmd('Flush')
gradient=fun(cg,'CGGradientCreateWithColorComponents',P,P,c.POINTER(D),c.POINTER(D),I)
radial=cmd('DrawRadialGradient',P,Pt,D,Pt,D,U)
string=fun(cf,'CFStringCreateWithCString',P,P,c.c_char_p,U);release=fun(cf,'CFRelease',None,P);strlen=fun(cf,'CFStringGetLength',I,P)
attr=fun(cf,'CFAttributedStringCreateMutable',P,P,I);replace=fun(cf,'CFAttributedStringReplaceString',None,P,Range,P);setattr_=fun(cf,'CFAttributedStringSetAttribute',None,P,Range,P,P)
font=fun(ct,'CTFontCreateWithName',P,P,D,P);new_line=fun(ct,'CTLineCreateWithAttributedString',P,P);measure=fun(ct,'CTLineGetTypographicBounds',D,P,P,P,P);paint=fun(ct,'CTLineDraw',None,P,P);pos=cmd('SetTextPosition',D,D)
fontkey=P.in_dll(ct,'kCTFontAttributeName');colorkey=P.in_dll(ct,'kCTForegroundColorFromContextAttributeName');yes=P.in_dll(cf,'kCFBooleanTrue');kernkey=P.in_dll(ct,'kCTKernAttributeName');number=fun(cf,'CFNumberCreate',P,P,I,P)

def text_line(text,name,size,kern,max_w):
    st=string(None,text.encode('utf8'),0x08000100);nm=string(None,name.encode(),0x08000100);f=font(nm,size,None);s=attr(None,0);replace(s,Range(0,0),st);rg=Range(0,strlen(st));a=D(kern);k=number(None,13,c.byref(a))
    for key,val in [(fontkey,f),(colorkey,yes),(kernkey,k)]:setattr_(s,rg,key,val)
    ln=new_line(s);w=measure(ln,None,None,None)
    for ob in [st,nm,f,s,k]:release(ob)
    return ln,w,min(1,max_w/max(w,.01))

def label(ctx,txt,x,y,color):
    l,w,z=txt;save(ctx);translate(ctx,x,y);scale(ctx,z,-z);fill(ctx,*color);pos(ctx,-w/2,0);paint(l,ctx);restore(ctx)

def glowmap(color):
    values=[];loc=[0,.042,.11,.24,.46,.70,1.]
    for opacity in (1,.91,.61,.36,.156,.052,0.):values.extend((*color,opacity))
    return gradient(space,(D*len(values))(*values),(D*len(loc))(*loc),len(loc))

def glow(ctx,g,x,y,r,power):
    save(ctx);blend(ctx,2);alpha(ctx,power);pt=Pt(x,y);radial(ctx,g,pt,0,pt,r,0);restore(ctx)

def background(w,h,W,H,stage=False):
    rng=np.random.default_rng(268);x=np.arange(w,dtype='f')[None,:]*W/w;y=np.arange(h,dtype='f')[:,None]*H/h
    def noise(step):
        a=x/step;b=y/step;u=a.astype('i');v=b.astype('i');fx=a-u;fy=b-v
        z=rng.standard_normal((v.max()+2,u.max()+2),dtype='f')
        return (((1-fx)*z[v,u]+fx*z[v,u+1])*(1-fy)+((1-fx)*z[v+1,u]+fx*z[v+1,u+1])*fy).astype('f')
    clouds=sum(noise(r)*v for r,v in [(70,.51),(32,.28),(15,.17),(8,.1),(4,.085),(2,.06),(1,.04)])
    u=x-W*.5;v=y-H*.651
    # A silvery band of moonlight follows the vanishing lines of the page.
    across=(.69*u+.725*v);along=.725*u-.69*v
    border=H*.231-.53*u+clouds*10
    if stage:
        border=.143*H-.52*u+clouds*6
        across=(x-.555*W)+(.51 if W<700 else 1.06)*(y-H*.493)
        along=.493*H-y
    sky=6+3*clouds+np.maximum(0,clouds+.6)**2*6*np.exp(-((y+.42*x-H*.27)/88)**2)
    rgb=sky[:,:,None]*np.array([.68,.86,1.48],dtype='f')+[1,1,6]
    for _ in range(int(W*H*.0038)):
        i,j=rng.integers(0,w),rng.integers(0,h);r=rng.uniform(.22,.87)*w/W;lum=rng.uniform(.18,1)**1.8
        if rng.random()<.055:r*=1.55
        a=max(0,i-int(5*r+2));b=max(0,j-int(5*r+2));Y,X=np.ogrid[b:min(h,j+int(5*r+3)),a:min(w,i+int(5*r+3))];d=((X-i)**2+(Y-j)**2)/(r*r)
        rgb[b:b+d.shape[0],a:a+d.shape[1]]+=(np.exp(-d)*lum*220+np.exp(-d/11)*lum**2*22)[:,:,None]*np.array([.85,.91,1])
    for off,c in [(-31,1.),(-11,.64),(4,.4)]:
        mask=y>border+off+noise(12)*4+noise(3)*1.7
        val=(np.maximum(0,clouds*9+noise(8)*3+8)+5)*c
        rgb[mask]=val[mask,None]*[.87,.94,1.21]
    grain=rng.normal(0,1.0,(h,w)).astype('f');paper=12+108*np.exp(-((across-6)/(168-.06*along))**2)
    if stage:
        paper=12+103*np.exp(-((across-3)/(245-.23*along))**2)
        paper*=1+.075*np.exp(-(across/93)**2)
    paper*=.94+.042*clouds+.032*grain+.024*noise(1.65)
    paper*=np.clip((y-border-8)/128,0,1)*.94+.06
    paper*=1-.36*np.minimum(1,((u/W)**2+(v/H)**2)*1.9)
    mask=y>border+8
    rgb[mask]=paper[mask,None]*[1.,.962,.921]+[1,1,3]
    bg=np.empty((h,w,4),dtype='uint8');bg[:,:,:3]=np.clip(rgb,0,255);bg[:,:,3]=255
    return bg

INK=(.048,.034,.04,.98)
BRONZE=(.225,.118,.065,1)
COLORS=[(.96,.45,1.),(1.,.54,.21)]
LIGHT=[(1.,.82,1.),(1.,.87,.69)]

def segment(c,p,q,w,color=INK):
    stroke(c,*color);width(c,w);move(c,*p);line(c,*q);draw(c)

def dot(c,x,y,r,ratio=1,angle=0):
    if angle:
        save(c);translate(c,x,y);rotate(c,angle);ellipse(c,Box(-r,-r*ratio,2*r,2*r*ratio));restore(c)
    else:ellipse(c,Box(x-r,y-r*ratio,2*r,2*r*ratio))

class Canvas:
    def __init__(self,w,h,title,subtitle,stage=False):
        self.frame=np.empty((h,w,4),dtype=np.uint8);unit=min(w/540,h/650);self.W=w/unit;self.H=h/unit
        self.bg=background(w,h,self.W,self.H,stage);self.c=context(self.frame.ctypes.data,w,h,8,w*4,space,16384+5)
        if not self.c:raise RuntimeError('无法创建 Quartz 画布')
        c=self.c;translate(c,0,h);scale(c,unit,-unit);cap(c,1)
        self.halo=[glowmap(x) for x in COLORS]
        self.title=text_line(title,'STKaiti',51,3,self.W*.85) if title else None
        self.subtitle=text_line(subtitle,'Baskerville',17,1.35,self.W*.77) if title and subtitle else None
    def header(self,opacity):
        if self.title and opacity>0:
            c=self.c;x=self.W*.5;y=self.H*.293;save(c);alpha(c,opacity)
            for txt,dy in [(self.title,0),(self.subtitle,34)]:
                if not txt:continue
                label(c,txt,x+1.4,y+dy+2,(0,0,0,.84));label(c,txt,x,y+dy,(1,.973,.945,1 if not dy else .85))
            restore(c)
