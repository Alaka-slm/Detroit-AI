"""Wall-clock original radio mystery. Scripted observations and responses, real synthesis."""
import json
import sys
import threading
import time

import numpy as np
import psutil

from commentary.device import Device
from commentary.live import VivianQueue
from commentary.queue import Line
from commentary.vivian import OUT, RATE, Resident, wav
from navlab.evaluate import Trial
from qte.bench import monitor
from vision.capture import emergency

SCENE = '退潮邮局'
# Each row is disclosed to the queue only at its deadline on the simulation clock.
STORY = [
    ('海上邮局开门，地上有贝壳',None,'这间邮局只在退潮的时候开门，难怪地板上全是小贝壳。'),
    ('窗口挂着潜水镜','funny','你们看窗口挂的那副潜水镜，在这儿上班还得会游泳啊。'),
    ('大厅出现一封湿信，邮票干燥','new_clue','信封都湿透了，只有邮票是干的，像是刚刚才贴上去的。'),
    ('邮戳日期为今天，署名阿岚','thinking','落款是阿岚，邮戳又是今天的，我想先找她问问。'),
    ('先前经过的鲸鱼墙画再现','lost','这条鲸鱼我认识，三分钟前我还跟它打过招呼呢。'),
    ('绕过柜台找到后门','escaped','原来门藏在柜台后面，我刚才一直在绕着门把手找门。'),
    ('传送带突然反转','sudden','刚才传送带一倒转，我手上的信差点就跟着进去了。'),
    ('拉杆按错，纸箱散落','failure','这根杆子是卸货用的，怪不得刚才纸箱全往我脸上飞。'),
    ('闸门落下，及时滑过','impressed','刚才那个滑铲我给满分，落地的时候就别看了。'),
    ('值班员说阿岚从没寄过信','confused','他说阿岚从来不寄信，可那枚邮戳明明是今天盖的呀。'),
    ('退件筐有一叠同名信件','new_clue','等等，这一摞全是退信，收件人和寄件人居然都是阿岚。'),
    ('退信按年份排好',None,'你们会给未来的自己写信吗，我大概会问一句，还在迷路吗？'),
    ('阿岚请求保密，值班员想拆信','hesitant','她都说了不想让人看，我再好奇，也不能替她把信拆了。'),
    ('选择将信交还本人',None,'我选亲手还给她，至于信里写了什么，她想说的时候再说吧。'),
    ('阿岚说每年都寄一封给过去的自己','thinking','我刚才猜反了，她想说话的对象，其实是从前的自己。'),
    ('阿岚在信封画了鲸鱼','funny','哎，这条鲸鱼又出现了，今天到底是谁在跟踪谁啊？'),
    ('潮水漫上台阶，关门铃响起',None,'涨潮了，咱们先上岸，我可不想成为今天最后一件漂流邮件。'),
]
LIVE = OUT/'live'


class LoggedDevice(Device):
    def started(self):
        line = self.speech.current
        self.log.append(dict(start=time.monotonic()-self.t, text=line.text, origin=line.origin,
                             lag=time.monotonic()-line.offered))

    def play(self,samples,rate,gain,cancelled):
        n = len(self.log)
        result = super().play(samples,rate,gain,cancelled)
        if len(self.log)>n:
            self.log[-1].update(end=time.monotonic()-self.t, complete=result)
            wav(LIVE/f'output-{n:02d}.wav',(samples*32767).astype('<i2').tobytes())
        return result


def trials(seeds, rows, stop, pace=0):
    for seed in seeds:
        if stop.is_set() or emergency():
            return
        trial = Trial(seed,True)
        try:
            while not trial.step():
                if stop.is_set() or emergency():
                    return
            rows.append(trial.result())
        finally:
            trial.close()
        if pace:
            stop.wait(pace)


def run(threads, beat, gentle=False):
    global LIVE
    LIVE = OUT/('gentle' if gentle else 'live')
    story = STORY[:6] if gentle else STORY
    LIVE.mkdir(exist_ok=True,parents=True)
    seeds = list(range(76000,76032))
    stop = threading.Event()
    data = dict(threads=threads,beat=beat,baseline=[],concurrent=[],output=[],events=[],gpu=[],load=[])
    trials(seeds,data['baseline'],stop)
    if emergency() or len(data['baseline'])!=len(seeds):
        raise InterruptedError()
    with Resident(threads) as synth:
        if gentle:
            psutil.Process(synth.p.pid).nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
            data['priority'] = 'below normal'
        _, data['warmup'] = synth.generate('嗯，准备好了。')
        start = time.monotonic()
        device = LoggedDevice()
        device.t,device.log,device.on_start = start,data['output'],device.started
        queue = VivianQueue(synth,device,emergency)
        device.speech = queue
        queue.gain = 0.
        queue.context(SCENE,False)
        process = psutil.Process()
        process.cpu_percent()
        nav = threading.Thread(target=trials,args=(seeds,data['concurrent'],stop,2.4))
        gpu = threading.Thread(target=monitor,args=(stop,data['gpu']))
        nav.start()
        gpu.start()
        index = 0
        tick = 0.
        try:
            while (now:=time.monotonic())-start < len(story)*beat+8:
                elapsed = now-start
                if queue.stopped or queue.error or synth.p.poll() is not None:
                    raise RuntimeError(queue.error or synth.reason or 'stopped')
                if index<len(story) and elapsed>=index*beat:
                    fact,kind,text = story[index]
                    talk = index in {9,12,14}
                    queue.context(SCENE,talk)
                    priority = 'choice' if index in {12,13} else 'clue' if index in {2,10} else 'analysis'
                    react = queue.react(kind,str(index),SCENE,now,'simulator') if kind and not talk else False
                    accepted = queue.submit(Line(text,priority,SCENE,now+beat+6))
                    data['events'].append(dict(at=elapsed,fact=fact,kind=kind,cached=react,admitted=accepted,
                                               text=text,dialogue=talk))
                    index+=1
                    print(index, round(elapsed,2),accepted,react,dict(queue.stats),flush=True)
                if queue.dialogue and elapsed-(index-1)*beat >= 5.:
                    queue.context(SCENE,False)
                if elapsed>=tick:
                    state = queue.status()
                    data['load'].append([elapsed,process.memory_info().rss/2**20,process.cpu_percent()/psutil.cpu_count(),
                                         len(state['pending']),bool(state['waiting']),bool(state['synthesizing'])])
                    tick=elapsed+.25
                time.sleep(.01)
        finally:
            stop.set()
            queue.close()
            device.close()
            nav.join()
            gpu.join()
            data.update(elapsed=time.monotonic()-start,stats=queue.status(),dynamic=list(queue.timing),
                        service=synth.resources,server_start=synth.ready,reason=synth.reason)
            (LIVE/'results.json').write_text(json.dumps(data,ensure_ascii=False,indent=1),encoding='utf8')


if __name__ == '__main__':
    run(int(sys.argv[1]),float(sys.argv[2]),'--gentle' in sys.argv)
