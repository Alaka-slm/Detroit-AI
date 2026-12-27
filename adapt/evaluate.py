"""Offline, scoring-only harness. No network, desktop capture or device creation."""
import json
import time
import math
import cv2
import numpy as np
import psutil
import onnxruntime as ort
from pathlib import Path
from navlab.interior import Room
from .keyframes import cached,FOLDER
from .tracking import Tracker,correction

OUT=Path(__file__).resolve().parents[1]/'phase8b1-results'
cv2.setNumThreads(1)


def iou(a,b):
    l,t,r,d=a
    x,y,u,v=b
    inter=max(0,min(r,u)-max(x,l))*max(0,min(d,v)-max(t,y))
    return float(inter/((r-l)*(d-t)+(u-x)*(v-y)-inter))


def pixels(im,box):
    return np.array(box)*(list(im.shape[1::-1])*2)


def center(a):
    return (a[0]+a[2])/2,(a[1]+a[3])/2


def stats(values):
    return dict(n=len(values),mean=float(np.mean(values)),p95=float(np.percentile(values,95)),
                maximum=float(max(values)))


def pick(view,kind):
    return next(t for t in view['targets'] if t['kind']==kind and (kind!='item' or '箱' in t['name']))


def key(k):
    return FOLDER/(k+'.png')


def cached_view(k,im):
    if not np.array_equal(im,cv2.imread(str(key(k)))):
        raise ValueError('image changed')
    return cached(key(k))['view']


def replay(tracker,key_id,kind):
    generation,frame,why,im=tracker.requests.get_nowait()
    v=cached_view(key_id,im)
    return tracker.seed(im,frame,pick(v,kind),generation)


def trial(i,k,timings):
    room=Room(i)
    base=room.observe()
    view=cached_view(k,base)
    scores={}
    for kind in ('player_candidate','person','door','item'):
        target=pick(view,kind)
        box=pixels(base,target['box'])
        truth=room.score_box(kind)
        scores[kind]=dict(error=math.dist(center(box),center(truth)),iou=iou(box,truth))
    results={}
    for kind in ('player_candidate','person','item'):
        tr=Tracker()
        ok=tr.seed(base,0,pick(view,kind))
        hits=0
        errors=[]
        for f in range(1,33):
            room.pan=23*math.sin(f*.14)
            room.walk=round(-27*abs(math.sin(.11*f))) if i!=1 else round(27*abs(math.sin(.11*f)))
            im=cv2.convertScaleAbs(room.observe(),alpha=1+.05*math.sin(f*.19))
            tick=time.perf_counter()
            state=tr.update(im,f)
            timings.append((time.perf_counter()-tick)*1000)
            if state['box']:
                pred=pixels(im,state['box'])
                truth=room.score_box(kind)
                hits+=int(iou(pred,truth)>=.5)
                errors.append(math.dist(center(pred),center(truth)))
        results[kind]=dict(hits=hits,frames=32,mean_error=float(np.mean(errors)) if errors else None)
    nav=[]
    for pace in (.66,.85,1.,1.13):
        room.pan=0
        room.walk=0
        room.zoom=1
        tr=Tracker()
        obj=pick(view,'item')
        tr.seed(base,0,obj)
        state=obj
        goal=(obj['box'][2]-obj['box'][0])*1.22
        initial=room.score_box('item')
        for f in range(1,81):
            turn,fwd=correction(state,goal)
            if not turn and not fwd:
                break
            room.move(turn*pace,fwd*pace)
            state=tr.update(room.observe(),f,True)
        truth=room.score_box('item')
        x=center(truth)[0]/base.shape[1]
        growth=(truth[2]-truth[0])/(initial[2]-initial[0])
        nav.append(dict(pace=pace,steps=f,offset=abs(x-.5),growth=growth,
            ok=bool(abs(x-.5)<=.03 and growth>=1.20 and not state['review'] and f<80),
            status=state.get('status')))
    return dict(localization=scores,tracking=results,nav=nav)


def disruptions():
    a,b=Room(),Room(1)
    tr=Tracker()
    im=a.observe()
    tr.seed(im,0,pick(cached_view('a',im),'item'))
    a.cover=True
    loss=tr.update(a.observe(),1,now=0)
    a.cover=False
    tr.update(a.observe(),2,now=2)
    recovered=replay(tr,'a','item')
    visible=tr.update(a.observe(),3)
    cut=tr.update(b.observe(),4)
    old=tr.seed(im,0,pick(cached_view('a',im),'item'))
    reset=replay(tr,'b','item')
    changed=tr.update(b.observe(),5)
    b.blocked=True
    for f in range(6,11):
        b.move(.9,.1)
        stop=tr.update(b.observe(),f,True)
    return dict(cover=loss,reacquired=recovered,after=visible['status'],cut=cut,stale_accepted=old,
                reset=reset,after_cut=changed['status'],stall=stop)


def resources():
    images=[cv2.imread(str(key(k))) for k in 'abc']
    from .nano import Nano
    nano=Nano()
    orb=cv2.ORB_create(500)
    costs,found,points,boxes=[],[],[],[]
    for im in images*3:
        t=time.perf_counter()
        kp,desc=orb.detectAndCompute(cv2.cvtColor(im,cv2.COLOR_BGR2GRAY),None)
        costs.append((time.perf_counter()-t)*1000)
        points.append(len(kp))
        t=time.perf_counter()
        rects=nano.detect(im)
        found.append((time.perf_counter()-t)*1000)
        boxes.append(rects)
    import rapidocr_onnxruntime as rapid
    model=next(Path(rapid.__file__).parent.rglob('*det_infer.onnx'))
    opt=ort.SessionOptions()
    opt.intra_op_num_threads=2
    opt.inter_op_num_threads=1
    session=ort.InferenceSession(str(model),opt,providers=['CPUExecutionProvider'])
    ms=[]
    for im in images*3:
        x=cv2.resize(im,(640,352)).astype(np.float32)/255
        x=(x-np.float32([.485,.456,.406]))/np.float32([.229,.224,.225])
        t=time.perf_counter()
        session.run(None,{session.get_inputs()[0].name:x.transpose(2,0,1)[None]})
        ms.append((time.perf_counter()-t)*1000)
    return dict(orb=stats(costs),orb_first=costs[0],orb_warm=stats(costs[1:]),points=points,nano_ms=stats(found),detections=boxes[:3],
                ort=ort.__version__,provider=session.get_providers(),detector=model.name,onnx_ms=stats(ms))


def main():
    OUT.mkdir(exist_ok=True)
    p=psutil.Process()
    p.cpu_percent()
    timings=[]
    rows=[trial(i,k,timings) for i,k in enumerate('abc')]
    d=disruptions()
    cpu=p.cpu_percent()/psutil.cpu_count()
    summary=dict(trials=rows,disruptions=d,tracking_ms=stats(timings),cpu=cpu,
                 rss_mb=p.memory_info().rss/2**20,benchmarks=resources())
    (OUT/'metrics.json').write_text(json.dumps(summary,indent=2))
    print(OUT/'metrics.json')


if __name__=='__main__':
    main()
