"""Menu-only rehearsal with isolated Vivian process audio and neutral control."""
from concurrent.futures import ThreadPoolExecutor
import json
import time
import wave

from adapt.menu import Source, LocalOCR, frame, identify, emergency
from controller.engine import Engine
from controller.backends import Simulated
from .formal_policy import resources
from .recording import Recording, GAME_AUDIO, VOICE
from .recording_probe import VOICE_CLIP, measure
from .vivian_output import Output


def ready(source):
    until=time.monotonic()+40
    while not source.focused() and time.monotonic()<until and not emergency():
        time.sleep(.15)
    ocr=LocalOCR('windows')
    for _ in range(8):
        if identify(ocr,frame(source))[:2]==('main','选项'):
            return
        time.sleep(.25)
    raise RuntimeError('需要选项高亮的真实主菜单')


def main():
    with wave.open(str(VOICE_CLIP),'rb') as clip:
        if (clip.getframerate(),clip.getsampwidth(),clip.getnchannels())!=(24000,2,1):
            raise ValueError('expected original Vivian mono PCM')
        pcm=clip.readframes(clip.getnframes())
    with Source(30) as source:
        print('Waiting for menu foreground',flush=True)
        ready(source)
        baseline=[measure()]
        with Output() as output, Recording('menu-test') as recording, ThreadPoolExecutor(1) as pool:
            print('OBS and Vivian ready; waiting for the menu foreground',flush=True)
            ready(source)
            recording.window(check_game_audio=True)
            recording.attach_vivian(output)
            assert recording.obs.call('GetInputMute',inputName=GAME_AUDIO)['inputMuted']
            assert not recording.obs.call('GetInputMute',inputName=VOICE)['inputMuted']
            recording.start()
            backend=Simulated()
            engine=Engine(backend,lambda:source.focused() and source.valid(),emergency)
            engine.arm()
            import threading
            stop=threading.Event()
            def supervise():
                try:
                    while not stop.wait(.005):
                        if not engine.armed:
                            return
                        engine.tick()
                        if source.latest and engine.clock()-source.latest.start<.2:
                            engine.beat(source.latest.start)
                finally:
                    if engine.armed:
                        engine.stop('rehearsal_finished')
            watcher=threading.Thread(target=supervise,daemon=True)
            watcher.start()
            began=time.monotonic()
            samples=[]
            next_sample=0
            playback=None
            recognizer=LocalOCR('windows')
            try:
                while time.monotonic()-began<32:
                    elapsed=time.monotonic()-began
                    if emergency() or not engine.armed:
                        raise RuntimeError('control guard stopped')
                    f=frame(source)
                    if playback is None and elapsed>=3:
                        playback=pool.submit(recording.play_vivian,pcm,.55,stop.is_set)
                    if elapsed>=next_sample:
                        result=measure()
                        if identify(recognizer,f)[0]!='main':
                            raise RuntimeError('unexpected menu change')
                        result |= recording.health()
                        result['dynamic_allowed']=resources(result['available_mib'],result['cpu']).dynamic_voice
                        samples.append(result)
                        next_sample+=3
                    time.sleep(.035)
                if playback is None or not playback.result(timeout=3):
                    raise RuntimeError('Vivian output incomplete')
            finally:
                stop.set()
                watcher.join(2)
        data=dict(baseline=baseline,samples=samples,files=[str(x) for x in recording.finished],
                  playback_done=True,controller='Simulated neutral guard only',game_audio='muted')
        (recording.folder/'b5-joint.json').write_text(json.dumps(data,indent=2),encoding='utf8')
        print(recording.folder,flush=True)


if __name__=='__main__':
    main()
