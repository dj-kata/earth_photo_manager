"""Original soundtrack for the film, 49 bars at 96 BPM.
Run from the project root with Python 3, NumPy, SciPy and FFmpeg."""
from pathlib import Path
import subprocess
import numpy as np
from scipy.io.wavfile import write
from scipy.signal import butter,sosfilt
SR=44100
beat=60/96
end=122.5
track=np.zeros((round(SR*end),2),dtype='float32')
rng=np.random.default_rng(1505)
pi=np.pi
def tone(at,note,d,kind,level,pan=0):
    pos=max(0,round(SR*at*beat))
    t=np.arange(min(len(track)-pos,int(d*SR*beat)))/SR
    if len(t)<10:return
    f=440*2**((note-69)/12)
    w=2*pi*f*t
    release=np.minimum(1,np.maximum(0,(t[-1]-t)/.065))
    if kind=='keys':
        sig=(np.sin(w+.42*np.exp(-8*t)*np.sin(2*w))+.25*np.sin(w*2.001)*np.exp(-1.9*t)+.095*np.sin(3.01*w)*np.exp(-4*t)+.18*np.sin(w*.996))*(1-np.exp(-180*t))*np.exp(-1.12*t)
    elif kind=='wood':
        sig=(np.sin(w+.35*np.sin(2.001*w)*np.exp(-11*t))+.15*np.sin(3.99*w)*np.exp(-5*t)+.02*np.sin(7.91*w)*np.exp(-8*t))*(1-np.exp(-310*t))*np.exp(-3.6*t)
    elif kind=='bass':
        sig=(np.sin(w+.27*(1-np.exp(-22*t)))+.27*np.sin(2*w+.22)*np.exp(-2*t)+.07*np.sin(3*w)*np.exp(-3*t))*(1-np.exp(-94*t))*np.exp(-1.83*t)
    elif kind=='kick':
        sig=np.sin(2*pi*(53*t+2.65*(1-np.exp(-47*t))))*np.exp(-15*t)*(1-np.exp(-560*t))
    else:
        noise=rng.normal(0,1,len(t))
        if kind=='tick':sig=sosfilt(butter(2,[6500,12200],btype='bandpass',fs=SR,output='sos'),noise)*np.exp(-45*t)*(1-np.exp(-340*t))
        else:sig=(sosfilt(butter(2,[1200,6300],btype='bandpass',fs=SR,output='sos'),noise)*.34+np.sin(2*pi*360*t)*np.exp(-55*t))*(1-np.exp(-540*t))*np.exp(-30*t)
    a=(pan+1)*pi/4
    track[pos:pos+len(t)]+=((level*release*sig)[:,None]*np.array([np.cos(a),np.sin(a)])).astype('float32')
# Progression in D, borrowing B minor and G Lydian colors.
chords={'D':(38,[54,57,61,64]),'Bm':(35,[54,57,62,66]),'G':(31,[55,59,62,66]),'A':(33,[55,59,61,64]),'Em':(40,[55,59,62,66]),'Fs':(42,[57,61,64,68]),'C':(36,[55,59,62,64]),'D6':(38,[54,57,59,64,69])}
bars='D Bm G A D Bm Em A G Fs Em A D Bm G A Bm Fs G D Em Fs G A G D Em A Bm Fs Em A G Fs Em A G A D D6'.split()
motifs={
'D':[(.02,74),(.56,76),(1.48,81),(2.55,78),(3.02,76)],
'G':[(.55,71),(1.05,74),(2,78),(3.08,76),(3.53,74)],
'Bm':[(0,71),(1,74),(1.55,76),(2.55,73)],
'A':[(0,73),(.55,71),(1.56,69),(3,76)],
'Em':[(0,76),(1.04,78),(1.53,79),(2.52,78),(3.1,74)],
'Fs':[(0,73),(.56,76),(1.54,69),(2.55,68),(3.1,69)],
'D6':[(0,74),(.46,81)]}
bars=bars[:21]+('G D Bm A Em G D Em A'.split())+bars[21:]
last=len(bars)-1
for b,name in enumerate(bars):
    root,ch=chords[name]
    start=b*4
    light=b in (0,1,15,21,25,26,33,34,last-2,last-1,last)
    for count,offset in enumerate([0,2.56] if b%2==0 else [0,1.56,3.04]):
        if count and (light or b%4==3):continue
        for j,n in enumerate(ch):
            tone(start+offset+.022*j,n,(4.1 if b==last else 3.3 if not count else 1.2),'keys',(.068 if not count else .033)*rng.uniform(.84,1.05),-.52+.27*j)
    tone(start,root,3.4 if light else 1.8,'bass',.17)
    if not light:
        tone(start+2.025,root+7,1.1,'bass',.105)
        if b%2==1:tone(start+3.56,root+12,.55,'bass',.073)
        for i in (0,2):tone(start+i,0,.64,'kick',.118)
        for i in (1,3):tone(start+i+.025,0,.36,'rim',.065,-.15)
        for i in range(8):
            tone(start+.5*i+(.057 if i%2 else 0)+rng.uniform(-.008,.008),0,.4,'tick',.031 if i%2 else .016, .42 if i%2 else -.27)
    for j,(off,n) in enumerate(motifs[name]):
        if b%8 in (3,6) and j>1: continue
        if b%8 in (4,5) and j in (0,2): continue
        if b in (15,21,25,33,last-2) and j>1:continue
        if b==last-1 and j>0:continue
        if b in (8,9,10,11,20,29,30,31,32):n-=12
        tone(start+off+(.02 if j else 0),n,2.3 if b==last else 1.62,'wood',rng.uniform(.083,.115),.21)
# Crossed early reflections and a small diffused tail. No samples or loops.
dry=track.copy()
for d,k in ((.047,.08),(.079,.068),(.128,.067),(.195,.06),(.234,.04),(.321,.045),(.469,.06),(.625,.023)):
    p=round(SR*d)
    track[p:]+=dry[:-p,::-1]*k
t=np.arange(SR*end)/SR
track*=np.clip(t/.035,0,1)[:,None]*np.clip((end-t)/1.65,0,1)[:,None]
track=np.tanh(1.75*track)
track=track*.79/np.max(np.abs(track))
write('score.wav',SR,(track*32767).astype('<i2'))
subprocess.run(['ffmpeg','-v','error','-y','-i','score.wav','-c:a','libmp3lame','-b:a','144k','public/score.mp3'],check=True)
