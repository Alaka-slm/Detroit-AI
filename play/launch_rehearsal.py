"""B6 short live synthesis while the real menu, OBS and vision are running."""
import argparse
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from adapt.menu import Source, LocalOCR, identify, emergency, frame
from commentary.vivian import Resident
from controller.backends import Simulated
from controller.engine import Engine
from .recording import Recording, GAME_AUDIO
from .recording_joint import ready
from .recording_probe import measure
from .vivian_output import Output

LINES=(
    '画面稳住了。好，我先认认菜单。',
    '选项就在这儿，我先看看，手不急。',
    '主菜单还挺安静，给我一点热身时间。',
    '我已经准备好了，手柄还在原地待命。',
    '这回画面和声音都跟上了，咱们接着看。',
)
LIGHT=('conv_weight_type=f16','kv_cache_type=f16','voice_prompt_cache_slots=0')
LIGHT_THREADS=6


def rehearsal(threads, streaming, compact):
    options=LIGHT+('speech_decoder_weight_type=q8_0',) if compact else LIGHT
    with Source(30) as source, Resident(threads,streaming,options,gentle=True) as voice:
        print('Vivian process ready; waiting for menu foreground',flush=True)
        ready(source)
        baseline=[]
        begin=time.monotonic()
        start_frames=source.count
        ocr=LocalOCR('windows')
        while time.monotonic()-begin<5:
            identify(ocr,frame(source))
            baseline.append(measure())
            time.sleep(.8)
        base_fps=(source.count-start_frames)/(time.monotonic()-begin)
        samples=[]
        results=[]
        failure=None
        try:
            with Output() as output, Recording('menu-test') as rec, ThreadPoolExecutor(1) as pool:
                print('OBS ready; keep the verified menu foreground',flush=True)
                ready(source)
                rec.window(check_game_audio=True)
                rec.attach_vivian(output)
                if not rec.preview_ok():
                    time.sleep(.6)
                    if not rec.preview_ok():
                        raise RuntimeError('OBS preview is black')
                if not rec.obs.call('GetInputMute',inputName=GAME_AUDIO)['inputMuted']:
                    raise RuntimeError('game recording source is not muted')
                if rec.obs.call('GetRecordStatus')['outputActive']:
                    raise RuntimeError('unexpected active recording')
                stop=threading.Event()
                backend=Simulated()
                engine=Engine(backend,lambda:source.focused() and source.valid(),emergency)
                engine.arm()
                def supervise():
                    try:
                        while not stop.wait(.005) and engine.armed:
                            engine.tick()
                            f=source.latest
                            if engine.armed and f and engine.clock()-f.start<.2:
                                engine.beat(f.start)
                    finally:
                        if engine.armed:
                            engine.stop('test_done')
                monitor=threading.Thread(target=supervise,daemon=True)
                monitor.start()
                def narrate():
                    for i,line in enumerate(LINES):
                        if stop.is_set():
                            return
                        pcm,meta=voice.generate(line,601+i,max_tokens=86)
                        meta['played']=output.play(pcm,.48,stop.is_set)
                        results.append(meta)
                        print('clip',i+1,meta['elapsed'],meta['audio'],meta['played'],flush=True)
                start=time.monotonic()
                captured=source.count
                n=0
                try:
                    job=pool.submit(narrate)
                    while not job.done():
                        if not engine.armed or emergency():
                            raise RuntimeError(f'control guard {engine.reason}, foreground={source.focused()}, frame={source.count}')
                        if identify(ocr,frame(source))[0]!='main':
                            raise RuntimeError('unexpected screen')
                        if n%3==0:
                            stats=rec.obs.call('GetStats')
                            if rec.obs.call('GetRecordStatus')['outputActive']:
                                raise RuntimeError('unexpected active recording')
                            samples.append(measure() | stats)
                        n+=1
                        time.sleep(.45)
                    job.result()
                finally:
                    stop.set()
                    monitor.join(2)
                    elapsed=time.monotonic()-start
                    capture_fps=(source.count-captured)/elapsed
        except Exception as exc:
            failure=f'{type(exc).__name__}: {exc}'
        if 'rec' not in locals():
            raise RuntimeError(failure or 'recording unavailable')
        row=dict(failure=failure,voice_guard=voice.reason,threads=threads,streaming=streaming,options=options,baseline=baseline,
                 baseline_fps=base_fps,capture_fps=locals().get('capture_fps'),samples=samples,
                 clips=results,tts_resources=voice.resources,files=[str(x) for x in rec.finished])
        path=rec.folder/'b6.json'
        path.write_text(json.dumps(row,ensure_ascii=False,indent=2),encoding='utf8')
        print(path,flush=True)
        if failure or len(results)!=5 or not all(x['played'] for x in results):
            raise RuntimeError(failure or 'incomplete')


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--threads',type=int,choices=(4,6,8),default=LIGHT_THREADS)
    p.add_argument('--streaming',action='store_true')
    p.add_argument('--compact-decoder',action='store_true')
    args=p.parse_args()
    rehearsal(args.threads,args.streaming,args.compact_decoder)
