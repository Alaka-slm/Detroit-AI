"""Image-local places. A tentative transition never becomes a route on pixel change alone."""
from collections import deque
import json
from pathlib import Path
import time

import cv2
import numpy as np

from adapt.saves import plain
from .formal_actions import DIRECTIONS

PASSAGES=('door','corridor','junction')
LABELS=('墙','雕像','柱','玻璃','楼梯','水景','鱼缸','窗','桌','柜','木质','架','石质')


def gray(image):
    return cv2.cvtColor(cv2.resize(image,(512,288),interpolation=cv2.INTER_AREA),cv2.COLOR_BGR2GRAY)


def features(im):
    mask=np.zeros_like(im)
    mask[22:256,10:502]=255
    mask[:,170:342]=0
    mask[:150,304:]=0
    pts,desc=cv2.ORB_create(nfeatures=480,fastThreshold=7).detectAndCompute(im,mask)
    return im,np.float32([p.pt for p in pts]),desc


def compare(a,b):
    """Score background agreement. Reject support confined to one strip or the actor."""
    x,p,d=a
    y,q,e=b
    if d is None or e is None or min(len(p),len(q))<9:
        return 0.
    matches=cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d,e,k=2)
    good={v.trainIdx:v.queryIdx for v,w in matches if v.distance<.77*w.distance}
    if len(good)<8:
        return 0.
    start=p[list(good.values())]
    mat,mask=cv2.estimateAffinePartial2D(start,q[list(good)],ransacReprojThreshold=2.)
    if mat is None or not .83<np.linalg.norm(mat[0,:2])<1.21:
        return 0.
    support=start[mask.ravel()==1]
    if len(support)<8:
        return 0.
    # Also test multiple textured patches, so identical trim on another wall is weak evidence.
    pred=cv2.warpAffine(x,mat,(512,288))
    errors=[]
    for i in (14,86,348,420):
        for j in (32,100,168):
            if i>=348 and j<150:
                continue
            block=np.s_[j:j+60,i:i+68]
            if y[block].std()>7:
                errors.append(float(cv2.absdiff(pred[block],y[block]).mean()))
    wide=np.ptp(support,axis=0)
    if wide[0]<110 or wide[1]<36 or len(errors)<2 or np.median(errors)>18:
        return .32
    return round(min(.99,.50+.25*len(support)/len(good)+.24*min(1,len(support)/45)),3)


def landmarks(plan):
    return list(dict.fromkeys(plan.get('landmarks') or [k for k in LABELS if k in plan.get('memory','')]))[:6]


def marker(b):
    return [round((b[0]+b[2])/2,3),round((b[1]+b[3])/2,3)]


def surface_targets(im):
    """Low-confidence observation hypotheses only. No geometry or free-space claim."""
    # Find bottom-connected smooth patches with a nearby *trackable* border.
    edges=cv2.Canny(im,35,95)
    out=[]
    for cx in range(68,450,62):
        if abs(cx-256)<64:
            continue
        region=edges[175:264,cx-28:cx+28]
        if np.mean(region>0)>.12 or im[185:251,cx-24:cx+24].mean()<13:
            continue
        chip=im[151:244,cx-46:cx+46]
        corners=cv2.goodFeaturesToTrack(chip,32,.012,6)
        if corners is None or len(corners)<9 or np.ptp(corners[:,0],axis=0).min()<22:
            continue
        direction='UL' if cx<202 else 'UR' if cx>310 else 'U'
        box=[(cx-46)/512,151/288,(cx+46)/512,244/288]
        score=round(.42+.1*len(corners)/32-.3*float(np.mean(region>0)),3)
        out.append(dict(type='viewpoint',box=box,center=marker(box),direction=direction,name='可观察边界',
                        confidence=score,relevance=.25,reason='下方低边缘密度及邻近纹理，通行性未知',source='local'))
    return sorted(out,key=lambda c:-c['confidence'])


def atomic(path,data):
    tmp=plain(path.with_suffix('.tmp'))
    tmp.write_text(json.dumps(data,ensure_ascii=False,allow_nan=False),encoding='utf8')
    tmp.replace(plain(path))


class Topology:
    def __init__(self,folder,emit):
        self.folder=plain(Path(folder))
        self.folder.mkdir(exist_ok=True,parents=True)
        self.emit=emit
        self.nodes={}
        self.current=None
        self.path=self.folder/'map.json'
        self.cache={}
        self.links=[]
        self.events=deque(maxlen=80)
        self.skill='待命'
        self.target=self.failure=self.next=''
        self.serial=0
        self.pending=None
        self.last=None
        self.after_cut=False
        self.last_result=None
        if self.path.is_file():
            data=json.loads(plain(self.path).read_text('utf8'))
            self.nodes=data['nodes']
            self.serial=data['serial']
            self.links=data['links']
            self.events.extend(data['events'])
            self.failure=data['failure']
            # Never restore an in-flight plan or assume the old camera survived restart.
            self.after_cut=True

    @property
    def node(self):
        return self.nodes[self.current]

    def photo(self,key):
        return plain(self.folder/(key+'.png'))

    def load(self,key):
        if key not in self.cache:
            im=cv2.imdecode(np.frombuffer(self.photo(key).read_bytes(),np.uint8),0)
            if im is None or im.shape!=(288,512):
                raise ValueError('invalid spatial keyframe')
            self.cache[key]=features(im)
            if len(self.cache)>48:
                self.cache.pop(next(iter(self.cache)))
        return self.cache[key]

    def fresh(self,im,labels,camera,confidence):
        self.serial+=1
        key='V%04d'%self.serial
        self.photo(key).write_bytes(cv2.imencode('.png',im)[1].tobytes())
        self.nodes[key]=dict(id=key,keyframe=key+'.png',views=[key],landmarks=labels,
            heading='未知',camera=camera,neighbors={},attempts={},passed=[],blocked={},
            unexplored=list(DIRECTIONS),passages=[],visits=0,confidence=confidence,observations=0,
            provisional=True,looks={},failures={},candidates=[])
        return key

    def observe(self,image,plan,camera=0,*,cut=False):
        im=gray(image)
        desc=features(im)
        labels=landmarks(plan)
        origin=self.current
        pending=self.pending
        confirmed=False
        proof='unknown'
        self.last_result=None
        changed=bool(pending and pending['shift'])
        switched=cut or self.after_cut or bool(origin and self.node['camera']!=camera)
        self.after_cut=False
        best,key=0.,None
        # Bounded place retrieval, never use a semantic label alone.
        order=list(self.nodes)[-14:]
        if origin:
            order=[origin,*self.node['neighbors'],*reversed(order)]
        scores=[]
        for name in list(dict.fromkeys(order))[:16]:
            n=self.nodes[name]
            if labels and n['landmarks'] and set(labels).isdisjoint(n['landmarks']) and name!=origin:
                continue
            score=max(compare(self.load(v),desc) for v in n['views'][-3:])
            scores.append((score,name))
        if scores:
            scores.sort(reverse=True)
            best,key=scores[0]
            if len(scores)>1 and best-scores[1][0]<.05:
                key=None
            if best<.74 or (key!=origin and (best<.84 or not labels or
                    len(set(labels)&set(self.nodes[key]['landmarks']))<2)):
                key=None
        # Ambiguous moves, discontinuities and cuts may create independent hypotheses.
        if switched or (changed and key==origin and best<.91):
            key=None
        if (not key and origin and not switched and not changed and self.last is not None
                and not (labels and self.last[2] and set(labels).isdisjoint(self.last[2]))
                and self.last[0]==origin and
                (cv2.absdiff(self.last[1],im).mean()<6 or
                 (pending and pending['look'] and best>=.32 and self.last[2] and
                  set(labels)&set(self.last[2])))):
            key=origin
            best=.63
        if key is None:
            key=self.fresh(im,labels,camera,.45)
        n=self.nodes[key]
        if origin!=key:
            n['visits']+=1
        if key==origin and pending and pending['look'] and not switched:
            n['heading']='镜头相对'+pending['direction']+'，角度未知'
            if len(n['views'])<3 and cv2.absdiff(self.load(key)[0],im).mean()>6:
                view=key+'-'+str(len(n['views']))
                self.photo(view).write_bytes(cv2.imencode('.png',im)[1].tobytes())
                n['views'].append(view)
        n['observations']+=1
        n['landmarks']=list(dict.fromkeys(n['landmarks']+labels))[-12:]
        n['confidence']=max(n['confidence'],best if scores and scores[0][1]==key else 0)
        n['provisional']=n['confidence']<.75
        self.current=key
        self.last=(key,im,labels)
        if pending and origin!=key and not switched and changed and not pending['look']:
            direction=pending['direction']
            proof=plan.get('transition','unknown')
            confirmed=(proof in ('moved','crossed') and pending['clean'] and plan.get('confidence',0)>=.8
                       and plan.get('prior')=='confirmed' and pending['fresh']>time.monotonic())
            link=dict(start=origin,end=key,direction=direction,confirmed=confirmed,
                      crossed=confirmed and proof=='crossed',skill=pending['skill'])
            self.links=(self.links+[link])[-160:]
            if confirmed:
                src=self.nodes[origin]
                src['neighbors'][key]=direction
                if direction not in src['passed']:
                    src['passed'].append(direction)
        if pending:
            kind=pending['skill']
            result='未确认'
            if kind=='Backtrack' and key==pending.get('return_to') and best>=.84 and confirmed:
                result='回访匹配'
            elif kind=='FindPassage' and pending['sent'] and not switched and any(
                    c['type'] in PASSAGES and c['confidence']>=.7 for c in plan.get('candidates',[])):
                result='发现候选通道'
            elif origin!=key and not switched and changed and not pending['look'] and confirmed:
                if kind=='PassThrough':
                    result='穿越获复核' if proof=='crossed' else '只确认换位'
                else:
                    result='换位获复核'
            self.last_result=dict(skill=kind,origin=origin,current=key,result=result)
            self.emit(event='spatial_review',**self.last_result)
        self.pending=None
        options=[dict(c,center=marker(c['box']),source='model') for c in plan.get('candidates',[])]
        n['candidates']=options+surface_targets(im)
        n['passages']=[c for c in options if c['type'] in PASSAGES]
        self.emit(event='place',node=key,prior=origin,match=best,cut=switched,
                  landmarks=n['landmarks'],options=len(n['candidates']))
        return n

    def rank(self,allow_people=False):
        n=self.node
        def score(c):
            d=c['direction']
            k=c['type']
            seen=n['attempts'].get(d,0)
            target=next((self.nodes[v]['visits'] for v,r in n['neighbors'].items() if r==d),0)
            return (2*c['confidence']+c['relevance']+(.65 if d in n['unexplored'] else 0)
                +(.65 if k in PASSAGES else .35 if k in ('open','viewpoint') else 0)
                +(.45 if c['source']=='model' else 0)-.55*seen-.25*target
                -2*n['blocked'].get(d,0)-.8*n['failures'].get(d,0))
        return sorted((c for c in n['candidates'] if (allow_people or c['type'] not in ('person','object'))
                       and c['confidence']>=.35),key=score,reverse=True)

    def record(self,d,r):
        n=self.node
        direct=r.get('actual_direction',d['direction'])
        why=r['reason']
        look=d['action']=='LOOK'
        sent=r['xinput_read']
        shift=sent and not look and r.get('moving',0)>=3 and r.get('moving_ms',0)>=450
        jam=why in ('stalled','revisited','recovery_scan') or bool(r.get('recoveries'))
        clean=not jam and not r.get('steered') and why in ('near','expired','passage_probe','lost_features')
        if sent:
            field='looks' if look else 'attempts'
            n[field][direct]=n[field].get(direct,0)+1
            if not look and direct in n['unexplored']:
                n['unexplored'].remove(direct)
            if jam:
                n['blocked'][direct]=n['blocked'].get(direct,0)+1
        # Real steps that a newer answer redirected or replaced are not a failed direction.
        walked=shift and not jam and why in ('expired','interrupted','dialogue','prompt')
        if not walked and (not sent or jam or not clean or (not shift and not look)
                           or why in ('lost_features','target_lost')):
            self.failure=why
            if not look:
                n['failures'][direct]=n['failures'].get(direct,0)+1
        self.pending=dict(direction=direct,shift=shift,look=look and sent,clean=clean,
                          skill=d['skill'],reason=why,sent=sent,return_to=d.get('return_to'),
                          fresh=time.monotonic()+24)
        self.after_cut=why in ('cut','sensitive_screen')
        self.events.append(dict(node=self.current,action=d['skill'],direction=direct,
            sent=sent,reason=why,estimated_ms=r.get('moving_ms',0),recovery=bool(jam)))
        return shift and clean

    def summary(self):
        if not self.current:
            return {}
        return {k:self.node[k] for k in ('id','landmarks','heading','visits','unexplored','blocked','attempts','neighbors','looks')}

    def publish(self):
        atomic(self.path,dict(version=1,updated=time.time(),serial=self.serial,current=self.current,
            nodes=self.nodes,links=self.links,events=list(self.events),skill=self.skill,target=self.target,
            failure=self.failure,next=self.next,review=self.last_result))
