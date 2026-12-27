"""Synthetic player only. No CLI login or model calls."""
import argparse
import threading
import time
from navlab.world import Gallery
from commentary.queue import Line
from .core import Hub,ROOT,card,clock

ROOMS = ['钟楼','南廊','旧库房','蓝厅','回声馆','北门','小展厅','东侧书房','木楼梯','西廊']
TARGETS = {'folio':'档案','lens':'镜片','guide':'向导'}


def run(seconds):
    folder = ROOT/f'soak-{time.time_ns()}'
    print(folder,flush=True)
    with Hub(folder,.22) as h:
        start = clock()
        def monitor():
            while not h.finish.wait(5):
                try:
                    h.log('sample', **h.sample())
                except Exception as exc:
                    h.log('sample_error',error=type(exc).__name__)
        meter = threading.Thread(target=monitor,daemon=True)
        h.threads.append(meter)
        meter.start()
        i = 0
        h.log('begin',mode='mock',duration=seconds)
        while clock()-start<seconds:
            h.check()
            tick = clock()
            room = ROOMS[i%len(ROOMS)]
            goal = list(TARGETS)[i%3]
            name = TARGETS[goal]
            world = Gallery(90000+i,True,i%4==1,True)
            hud = card([f'目标：在{room}寻找{name}', '按下提示键完成调查'])
            state,lines = h.observe(i,world,hud)
            h.session.observe('展馆',state)
            if name not in ''.join(lines):
                h.log('mock_skip',reason='ocr_mismatch')
            else:
                def notify(p,f):
                    if p.qte:
                        h.audio.react('sudden',str(i),'展馆',time.monotonic(),'qte')
                status = h.walk(world,goal,notify=notify)
                h.check()
                outcome = '已确认' if status=='complete' else '待重新观察'
                h.session.save([dict(key=f'step{i}',category='space',kind='fact',
                    text=f'{room}寻找{name}，{outcome}',confidence=1.)],'展馆','simulator',str(i),
                    dict(goal=name,index=i))
                if i%2==0 and seconds-(clock()-start)>17:
                    text = (f'{room}的{name}找到了，先记下这个位置。' if status=='complete'
                            else f'{room}这边还得再看一眼。')
                    h.audio.submit(Line(text,'explore','展馆',time.monotonic()+21))
            h.log('cycle',index=i,goal=goal,memory=len(h.session.restored.get('entries',[])))
            i += 1
            period = 28 if h.voice.resources and h.voice.resources[-1][2]<1450 else 23
            next_scan = clock()
            while clock()<min(start+seconds,tick+period):
                h.check()
                if clock()>=next_scan:
                    h.capture(world,hud,f'idle-{h.number}')
                    next_scan = clock()+4
                else:
                    h.capture(world)
                time.sleep(.2)
        h.log('end',cycles=i,elapsed=clock()-start,**h.sample())
        print('completed',i,clock()-start,flush=True)


if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--seconds',type=int,default=1800)
    run(ap.parse_args().seconds)
