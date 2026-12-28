"""Read only two historical captures. No subscription, game, controller client or player DB."""
import json
import time
import threading
from pathlib import Path
from collections import Counter
import cv2

from adapt.saves import PRIVATE
from vision.capture import Frame
from .skills import Skills
from .locomotion import Navigator, measure
from .tutorial import Tutorials, identity, query_trigger
from .spatial import atomic

CAPTURES=('mobility-20261228-141506-127231+0800','mobility-20261228-141610-245210+0800')
OUTPUT=PRIVATE/'development'/'spatial-replay'


class NoOCR:
    def __init__(self,*_):
        pass

    def read(self,picture):
        return [],0


class Still:
    """Frozen pixels, fake input sink. It cannot produce evidence of navigation success."""
    def __init__(self,image):
        self.image=cv2.resize(image,(1920,1080))
        self.number=0
        self.closed=threading.Event()
        self.focus_epoch=0
        self.writes=0

    def valid(self):
        return True

    focused=valid

    @property
    def latest(self):
        self.number+=1
        return Frame(self.number,0,time.perf_counter(),self.image,(0,0),(1920,1080),0)

    def steer(self,uid,previous,value,f,deadline):
        assert uid.startswith('nav-') and not value.buttons and not value.lt and not value.rt
        self.writes+=1
        return True

    def neutral(self):
        pass


def dry_track(im,proposal):
    import tempfile
    events=[]
    def log(**row):
        events.append(row)
    sink=Still(im)
    nav=Navigator(sink,sink,lambda:False,log,ocr_factory=NoOCR)
    with tempfile.TemporaryDirectory(dir=PRIVATE/'development') as tmp:
        lib=Skills(tmp,nav,log)
        f=sink.latest
        lib.observe(f,proposal)
        lib.start(dict(proposal,seconds=.68),f,'preview')
        nav.worker.join(1.5)
        nav.halt()
    return dict(skill=proposal['skill'],initialized=any(e.get('event')=='landmark_start' for e in events),
                updates=nav.result.get('tracked',0),sink_writes=sink.writes,
                real_inputs=0,reason=nav.result['reason'],progress='unverified')


def replay(output=OUTPUT):
    output.mkdir(exist_ok=True,parents=True)
    root=output/'spatial'
    if (root/'map.json').exists():
        # Each replay gets a fresh graph, never resume a previous replay.
        root=output/('spatial-'+str(time.time_ns()))
    frames={}
    count=Counter()
    rows=[]
    motion=[]
    for session in CAPTURES:
        folder=PRIVATE/'formal'/session
        rows.extend(json.loads(s) for s in (folder/'trace.jsonl').read_text('utf8').splitlines())
        for p in folder.glob('*.jpg'):
            img=cv2.imread(str(p))
            if img is None:
                raise ValueError(p.name)
            kind=p.stem.split('-')[0]
            count[kind]+=1
            frames[(session,p.stem)]=img
        for action in sorted({name.split('-')[1] for s,name in frames if s==session and name.startswith('nav-')}):
            pictures=sorted([(k.split('-')[2],im) for (s,k),im in frames.items()
                             if s==session and k.startswith('nav-'+action+'-')],
                            key=lambda x:int(x[0]) if x[0]!='end' else 10**6)
            samples=[cv2.cvtColor(cv2.resize(pic,(512,288)),cv2.COLOR_BGR2GRAY) for _,pic in pictures]
            motion.append(dict(turn=int(action),pairs=[measure(a,b) for a,b in zip(samples,samples[1:])]))
    logs=[]
    def emit(**kw):
        logs.append(kw)
    nav=Navigator(None,None,lambda:False,emit,ocr_factory=NoOCR)
    skills=Skills(root,nav,emit)
    m=skills.map
    plans={r['turn']:r['plan'] for r in rows if r.get('event')=='route_plan'}
    results={int(r['feedback']['id'][4:]):r['feedback'] for r in rows if r.get('event')=='nav_end'}
    outcomes={r['turn']:r for r in rows if r.get('event')=='model_outcome'}
    turns=[]
    trial=None
    for i,d in sorted(plans.items()):
        image=next(im for (s,k),im in frames.items() if k==f'observe-{i:02}')
        r=results.get(i,dict(xinput_read=False,reason=outcomes[i]['evidence']))
        f=Frame(i,0,time.perf_counter(),image,(0,0),(1152,648),0)
        skills.observe(f,d)
        draft=skills.compile(d)
        # Evaluate the newly selected viewpoint separately. Never apply its outcome to history.
        if draft and draft['action']=='APPROACH':
            trial=(i,image,draft)
        row=dict(turn=i,old=d['action'],direction=d['direction'],sent=r['xinput_read'],
                 actual_stop=r['reason'],place=m.current,match=logs[-1]['match'],
                 cues=m.node['landmarks'],candidate_count=len(m.node['candidates']),
                 proposed=draft and [draft['skill'],draft['action'],draft['direction']],
                 probe=draft and draft.get('target'),counterfactual='unverified')
        turns.append(row)
        m.record(dict(d,skill='LookAround' if d['action']=='LOOK' else 'ExploreRoom'),r)
        if not r['xinput_read']:
            # A rejected attempt must not create a traversed edge.
            assert not m.pending['shift']
    # The final frame and each pause image are accounted for but pause is not a place.
    finish=frames[CAPTURES[-1],'finish']
    m.observe(finish,{'memory':'','transition':'unknown'})
    m.skill='历史回放 · 已结束'
    m.target='局部观察点候选，未执行'
    m.next='复核可观察边界，禁止推定已出门'
    m.publish()
    oldcard=next(r['alert'][1] for r in rows if r.get('event')=='nav_end' and r.get('alert'))
    # Reference transcription of the visible overlay, not new OCR or proof it was read.
    clear=dict(text='教学按住RT查询你的任务目标',mode='hold',keys=['RT'])
    book=Tutorials()
    book.done.add(identity(clear))
    rt=dict(old=oldcard,stable_id=identity(clear)==identity(oldcard),
            interrupts_after_verified_read=book.changes(clear,oldcard),
            noise_permits_input=bool(query_trigger(oldcard)),completion='assumed_only_for_regression')
    track=None
    if trial:
        i,image,proposal=trial
        track=dict(frame=i,**dry_track(image,proposal))
    summary=dict(images=dict(count),rows=len(rows),motions=motion,turns=turns,
                 samples=Counter(r.get('event') for r in rows if r.get('event') in ('stick','motion','input')),
                 graph=str(root.name)+'/map.json',nodes=len(m.nodes),links=m.links,
                 blocked={k:n['blocked'] for k,n in m.nodes.items() if n['blocked']},
                 rt=rt,track=track,player_requests=0,real_inputs=0,
                 finish_pause_mean_abs=[round(float(cv2.absdiff(cv2.resize(frames[s,'finish'],(320,180)),
                            cv2.resize(frames[s,'pause'],(320,180))).mean()),2) for s in CAPTURES])
    atomic(output/'replay.json',summary)
    return summary


if __name__=='__main__':
    s=replay()
    for r in s.pop('turns'):
        print(r['turn'],r['place'],r['match'],r['candidate_count'],r['proposed'])
    s.pop('motions')
    print(json.dumps(s,ensure_ascii=False))
