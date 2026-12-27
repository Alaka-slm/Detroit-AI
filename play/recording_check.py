"""Validate OBS test container, independent stems, and visual integrity."""
import argparse
import json
from pathlib import Path
import re
import subprocess

import cv2
import numpy as np
from .recording import ffmpeg


def audio(path,index):
    proc=ffmpeg('-loglevel','error','-i',path,'-map',f'0:a:{index}',
        '-ac','1','-ar','16000','-c:a','pcm_f32le','-f','f32le','pipe:1',
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=90)
    return np.frombuffer(proc.stdout,'<f4')


def peak(x):
    a=np.max(np.abs(x))
    return float(20*np.log10(max(a,1e-9)))


def onsets(x):
    windows=np.array([peak(x[i:i+800]) for i in range(0,len(x),800)])
    audible=windows>-44
    transitions=np.where(audible & ~np.r_[False,audible[:-1]])[0]
    return [round(int(i)*.05,2) for i in transitions]


def inspect(path):
    combined,effects,voice=(audio(path,i) for i in range(3))
    n=min(map(len,(combined,effects,voice)))
    e,v,m=effects[:n],voice[:n],combined[:n]
    rms=lambda x: float(np.sqrt(np.mean(x*x)))
    profile=ffmpeg('-i',path,stderr=subprocess.PIPE,encoding='utf8',errors='replace',timeout=20).stderr
    streams=[line.strip() for line in profile.splitlines() if re.search(r'Stream #0:\d',line)]
    decoded=ffmpeg('-loglevel','error','-i',path,'-map','0:v:0','-vf','scale=96:54',
                   '-pix_fmt','gray','-f','rawvideo','pipe:1',stdout=subprocess.PIPE,
                   stderr=subprocess.PIPE,check=True,timeout=90)
    frames=np.frombuffer(decoded.stdout,np.uint8).reshape(-1,54,96)
    poster=path.with_name('menu-test-preview.jpg')
    ffmpeg('-n','-loglevel','error','-ss','10','-i',path,'-frames:v','1','-vf','scale=960:540',
           poster,check=True,timeout=30) if not poster.exists() else None
    return dict(streams=streams,frames=len(frames),black_frames=int(np.sum(frames.std(axis=(1,2))<5)),
                identical_pairs=int(np.all(frames[1:]==frames[:-1],axis=(1,2)).sum()),
                peaks_dBFS=[peak(x) for x in (m,e,v)],mix_error_relative=rms(m-e-v)/max(rms(m),1e-5),
                stem_correlation=float(np.corrcoef(e,v)[0,1]),effects_onset=onsets(e),voice_onset=onsets(v))


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('file',type=Path)
    a=p.parse_args()
    row=inspect(a.file)
    print(json.dumps(row,indent=2,ensure_ascii=False))
