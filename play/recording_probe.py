"""Foreground main menu test plus original audio fixtures. No game input."""
import json
import subprocess
import time
import wave

import numpy as np
import psutil

from adapt.menu import Source, frame, identify, LocalOCR, emergency
from adapt.saves import ROOT as PROJECT
from .recording import EFFECT, SCENE, VOICE, Recording

DURATION=68
VOICE_CLIP=PROJECT/'phase7-tts-results/auditions/0.6B-native-q8/Vivian.wav'


def measure():
    row=dict(cpu=psutil.cpu_percent(),available_mib=psutil.virtual_memory().available/2**20)
    try:
        stats=subprocess.check_output(['nvidia-smi','--query-gpu=utilization.gpu,utilization.encoder,memory.used',
                                      '--format=csv,noheader,nounits'],timeout=3,creationflags=subprocess.CREATE_NO_WINDOW)
        row.update(zip(('gpu','encoder','vram_mib'),map(int,stats.decode().strip().split(','))))
    except (OSError,subprocess.SubprocessError,ValueError):
        pass
    return row


def fixture(path):
    """Sparse synthesized clicks for track isolation. No game soundtrack."""
    rate=24000
    data=np.zeros(rate*64,dtype=np.int16)
    x=np.arange(rate//7)/rate
    pulse=(np.sin(2*np.pi*(480*x-600*x*x))*np.exp(-25*x)*5400).astype(np.int16)
    for sec in (4,16,30,44,59):
        data[sec*rate:sec*rate+len(x)]=pulse
    with wave.open(str(path),'wb') as wav:
        wav.setparams((1,2,rate,0,'NONE',''))
        wav.writeframes(data.tobytes())


def voice_fixture(path):
    with wave.open(str(VOICE_CLIP),'rb') as clip:
        rate=clip.getframerate()
        if clip.getsampwidth()!=2 or clip.getnchannels()!=1:
            raise ValueError('invalid Vivian sample')
        line=np.frombuffer(clip.readframes(clip.getnframes()),'<i2')
    data=np.zeros(rate*DURATION,dtype='<i2')
    for sec in (9,26,49):
        start=sec*rate
        take=min(len(line),len(data)-start)
        data[start:start+take]=line[:take]
    with wave.open(str(path),'wb') as audio:
        audio.setparams((1,2,rate,0,'NONE',''))
        audio.writeframes(data.tobytes())


def main():
    with Source(30) as source:
        print('Waiting for the verified game foreground',flush=True)
        deadline=time.monotonic()+35
        while not source.focused() and time.monotonic()<deadline and not emergency():
            time.sleep(.2)
        ocr=LocalOCR('windows')
        if identify(ocr,frame(source))[:2]!=('main','选项'):
            raise RuntimeError('需要已核实的主菜单，选项高亮')
        before=[]
        for _ in range(5):
            time.sleep(1)
            frame(source)
            before.append(measure())
        count=source.count
        during=[]
        with Recording('menu-test',split_minutes=1) as desk:
            print('OBS ready; waiting for the verified game foreground',flush=True)
            deadline=time.monotonic()+35
            while not source.focused() and time.monotonic()<deadline and not emergency():
                time.sleep(.2)
            if identify(ocr,frame(source))[:2]!=('main','选项'):
                raise RuntimeError('需要已核实的主菜单，选项高亮')
            desk.window()
            end=time.monotonic()+8
            while not desk.preview_ok():
                if emergency() or time.monotonic()>end:
                    raise RuntimeError('OBS 游戏预览为空')
                time.sleep(.5)
            sound=desk.folder/'fixture.wav'
            fixture(sound)
            voice=desk.folder/'vivian-fixture.wav'
            voice_fixture(voice)
            desk.obs.media(EFFECT,sound,(1,2),-8.)
            desk.obs.media(VOICE,voice,(1,3),-4.)
            desk.start()
            t=time.monotonic()
            desk.obs.call('TriggerMediaInputAction',inputName=EFFECT,mediaAction='OBS_WEBSOCKET_MEDIA_INPUT_ACTION_RESTART')
            desk.obs.call('TriggerMediaInputAction',inputName=VOICE,mediaAction='OBS_WEBSOCKET_MEDIA_INPUT_ACTION_RESTART')
            sample_at=0
            while time.monotonic()-t<DURATION:
                if emergency() or not source.focused():
                    raise RuntimeError('F12 或游戏失焦')
                f=frame(source)
                elapsed=time.monotonic()-t
                if elapsed>=sample_at:
                    status=desk.health()
                    state=identify(ocr,f)[0]
                    if state!='main':
                        raise RuntimeError('菜单识别变化')
                    if not desk.preview_ok():
                        raise RuntimeError('OBS 预览为空')
                    during.append(dict(elapsed=elapsed,**measure(),**status))
                    sample_at+=5
                time.sleep(.025)
            duration=time.monotonic()-t
        row=dict(baseline=before,recording=during,seconds=duration,
                 capture_frames=source.count-count,files=[str(p) for p in desk.finished])
        (desk.folder/'measurements.json').write_text(json.dumps(row,indent=2),encoding='utf8')
        print(desk.folder,flush=True)


if __name__=='__main__':
    main()
