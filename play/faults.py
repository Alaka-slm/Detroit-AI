"""End-to-end fault injection with no network, credential or real controller access."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch
import psutil

from commentary.memory import Memory
from controller.actions import NEUTRAL
from .core import ROOT,Hub,clock
from .main import Run,Mock,Pause
from .subscription import guard,validate

CASES=('network','json','quota','ocr','frozen','focus','F12','voice','repeat','navigation','timeout')


def crash(folder):
    with Hub(folder) as h:
        done,ok=h.session.save([], '试验','simulator','before_crash',dict(resume='复核现场'))
        assert done.wait(4) and ok[0]
        (folder/'child.txt').write_text(str(h.voice.p.pid))
        os._exit(71)


def simulate(case,folder):
    stop=threading.Event()
    focus=threading.Event()
    hub=[]
    class Exercise(Run):
        def observe(self):
            if not hub:
                hub.append(self.h)
                if case=='ocr':
                    self.h.ocr.read=lambda image: ([],0)
            return super().observe()

        def travel(self,target):
            if case=='frozen':
                static=self.world.render().copy()
                self.world.render=lambda:static.copy()
            if case=='navigation':
                self.failures=1
                self.h.walk=lambda *a,**kw:'replan'
            if case in ('focus','F12'):
                threading.Timer(.48,(focus if case=='focus' else stop).set).start()
            super().travel(target)

        def press(self,*args):
            if case=='repeat':
                return
            super().press(*args)

    def decide(client,view,deadline,log):
        if case=='timeout':
            time.sleep(30.3)
        if case=='network':
            raise ConnectionError('offline')
        if case=='json':
            validate('not-json',view['options'])
        if case=='quota':
            guard(dict(ordinary=False,primary=dict(usedPercent=100)))
        if case=='voice':
            hub[0].voice.p.terminate()
            hub[0].voice.p.wait(5)
        return dict(action='A',goal='测试',memory='正在测试',commentary=''),0.
    # Same scene with no visible result; no alternate choice is made.
    if case=='repeat':
        Exercise.travel=lambda self,target:None
    run=Exercise(folder=folder,focus=lambda:not focus.is_set(),stop=stop.is_set,pace=0.)
    start=clock()
    with patch.object(Mock,'decide',decide):
        result=run.execute()
    h=hub[0]
    db=Memory(folder/'memory.sqlite3','work')
    snapshot=db.restore()
    db.close()
    expected={'network':'ConnectionError','json':'invalid_json','quota':'quota_reserve','ocr':'ocr_failed',
              'frozen':'frozen','voice':'RuntimeError','repeat':'repeated_scene',
              'navigation':'navigation_repeated_failure','timeout':'late_decision'}
    matches=result==expected.get(case) if case in expected else result in ['safety','F12','focus_lost','emergency']
    released=not h.engine or (h.engine.backend.state==NEUTRAL and not h.engine.armed and not h.engine.backend.connected)
    row=dict(case=case,result=result,seconds=round(clock()-start,2),
             checkpoint=snapshot['checkpoint'].get('resume')==result,neutral=released,
             child_closed=h.voice.p.poll() is not None,matched=matches)
    return row


def run_all(cases):
    folder=ROOT/('faults-'+str(time.time_ns()))
    folder.mkdir(parents=True)
    for case in cases:
        sub=folder/case
        if case=='exit':
            child=subprocess.run([sys.executable,'-m','play.faults','--crash',str(sub)],timeout=35)
            pid=int((sub/'child.txt').read_text())
            for _ in range(35):
                if not psutil.pid_exists(pid):
                    break
                time.sleep(.1)
            db=Memory(sub/'memory.sqlite3','work')
            restored=db.restore()['checkpoint'].get('resume')=='复核现场'
            db.close()
            row=dict(case=case,matched=child.returncode==71,checkpoint=restored,
                     child_closed=not psutil.pid_exists(pid),neutral='process memory discarded')
        else:
            row=simulate(case,sub)
        print(row,flush=True)
        with (folder/'results.jsonl').open('a') as fp:
            fp.write(json.dumps(row)+'\n')


if __name__=='__main__':
    if sys.argv[1:2]==['--crash']:
        crash(Path(sys.argv[2]))
    else:
        run_all(sys.argv[1:] or (*CASES,'exit'))
