# SPDX-License-Identifier: GPL-3.0-or-later
"""Local stereo sample playback; no network access or extraction of package code."""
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
RATE=44100

def perform(notes,duration,lead,out,ffmpeg):
    size=round(duration*RATE)
    with tarfile.open(Path(__file__).with_name('pianokeys.tgz'),'r:gz') as bank:
        @functools.lru_cache(28)
        def key(k):
            name={0:'C',3:'D#',6:'F#',9:'A'}[k%12]+str(k//12-1)
            raw=bank.extractfile('package/audio/'+name+'v8.mp3').read()
            cmd=[ffmpeg,'-v','error','-i','pipe:0','-t','9','-f','f32le','-ar',str(RATE),'-ac','2','pipe:1']
            pcm=subprocess.check_output(cmd,input=raw,timeout=20)
            a=np.frombuffer(pcm,'<f4').reshape(-1,2)
            peak=np.max(np.abs(a));attack=np.flatnonzero(np.max(np.abs(a[:RATE]),axis=1)>peak*.025)
            a=a[max(0,int(attack[0])-110):] if len(attack) else a
            return a/max(.001,np.sqrt(np.mean(a[:11025]**2)))**.78
        @functools.lru_cache(36)
        def voice(p):
            k=min(108,max(21,round(p/3)*3));s=key(k);step=2**((p-k)/12)
            x=np.arange(0,min(len(s)-1,9*RATE*step),step);i=x.astype('i');f=(x-i).astype('f')[:,None]
            a=s[i]+f*(s[i+1]-s[i]);m=min(len(a),6000);a[-m:]*=np.linspace(1,0,m)[:,None]
            return a
        # Fixed blocks and carry keep memory bounded even for long recitals.
        with wave.open(str(out),'wb') as dest:
            dest.setparams((2,2,RATE,0,'NONE','NONE'));pos=0;playing=[];carry=np.zeros((RATE,2),'f')
            for start in range(0,size,8*RATE):
                length=min(size-start,8*RATE);end=start+length
                while pos<len(notes) and (notes[pos].t+lead)*RATE<end:
                    playing.append(notes[pos]);pos+=1
                buf=np.zeros((length+RATE,2),'f')
                for n in playing:
                    first=round((lead+n.t)*RATE);a=max(0,start-first);rel=round((n.off-n.t)*RATE)
                    snd=voice(n.pitch);b=min(len(snd),end-first,rel+round(RATE*.88))
                    if a>=b:continue
                    gain=.20*(n.vel/85)**1.62*(.84 if n.pitch<46 else 1.)
                    amp=gain*np.exp(-np.maximum(np.arange(a,b)-rel,0)/(RATE*.107))
                    buf[first+a-start:first+b-start]+=snd[a:b]*amp.astype('f')[:,None]
                playing=[n for n in playing if (lead+min(n.off+.88,n.t+9))*RATE>end]
                for j,delay in enumerate((.033,.049,.071,.106,.138,.167,.212,.299,.354,.436,.531,.613)):
                    offset=round(delay*RATE);buf[offset:offset+length,j%2]+=buf[:length,1-j%2]*(.103*np.exp(-3.25*delay))
                buf[:RATE]+=carry;carry=buf[length:].copy()
                dest.writeframes((np.tanh(buf[:length])*30000).astype('<i2').tobytes())
        voice.cache_clear();key.cache_clear()
