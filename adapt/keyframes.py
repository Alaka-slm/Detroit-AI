"""Bounded visual observations. No controller, game state or simulator metadata."""
import argparse
from pathlib import Path
import hashlib
import json
import time
from play.subscription import Server, MODEL, Pause, allocate, guard
from vision.capture import emergency
from .saves import PRIVATE, plain

FOLDER = PRIVATE/'simulation'/'b1'
PROMPT = """你只做当前单帧的视觉定位，无工具，不参考游戏知识、剧情、身份或文件名。忽略界面层和文字。
用简短中文描述环境和建议观察动作。逐个框出可见人物、主要可移动物品、家具、门和潜在通路、待调查位置，最多八项。
若有背对镜头的近景人物可标为 player_candidate，不能确定可操控性。其余人物用 person。
以整图左上为原点，右下为(1000,1000)，box=[左,上,右,下]，紧贴可见外缘，center=[]。
只有中心可确定时用box=[]和center=[x,y]。完全不确定两者都空。置信度0到1。不可见的目标不要编造。
交互性不确定用unknown。门不代表能打开。不要复述角色名字或剧情。"""
def obj(**props):
    return dict(type='object',additionalProperties=False,required=list(props),properties=props)


def enum(*values):
    return dict(type='string',enum=list(values))


STR = dict(type='string')
NUM = dict(type='number')
COORD = dict(type='array',items=NUM)
BOOL = dict(type='boolean')
ITEM = obj(name=STR,kind=enum('player_candidate','person','item','furniture','door','route','inspect','unknown'),
           box=COORD,center=COORD,confidence=NUM,interactable=enum('yes','no','unknown'),
           direction=STR,review=BOOL)
SCHEMA = obj(scene=STR,action=STR,review=BOOL,targets=dict(type='array',items=ITEM))


def normalize(data):
    if len(data['targets'])>12:
        raise ValueError('too many targets')
    for t in data['targets']:
        if type(t['confidence']) not in (float,int) or not 0<=t['confidence']<=1:
            raise ValueError('confidence')
        for k,n in [('box',4),('center',2)]:
            arr=t[k]
            if not isinstance(arr,list) or len(arr) not in (0,n) or not all(
                    type(v) in (float,int) and 0<=v<=1000 for v in arr):
                raise ValueError('invalid extent')
            t[k]=[v/1000 for v in arr]
        if t['box']:
            x,y,r,b=t['box']
            if r<=x or b<=y:
                raise ValueError('inverted box')
            t['center']=[(x+r)/2,(y+b)/2]
        elif not t['center']:
            t['review']=True
    return data


def observe(s,path):
    row=request(s,path,PROMPT,SCHEMA,PRIVATE/'adaptation'/'8b1-turns.sqlite3','仅据此图定位。')
    row['view']=normalize(row['view'])
    return row


def request(s,path,prompt,schema,ledger,question,*,cap=10):
    s.start(prompt,('low',))
    guard(s.refresh())
    if s.stop():
        raise Pause('cancelled')
    # Reuse the stricter ten-turn allocator, independent of the sealed 8A ledger.
    n=allocate(ledger,cap=cap)
    start=time.perf_counter()
    end=start+65
    turn=s.rpc('turn/start',dict(threadId=s.thread,model=MODEL,effort=s.effort,
        approvalPolicy='never',outputSchema=schema,input=[
        dict(type='text',text=question),dict(type='localImage',path=str(path))]),end)['turn']['id']
    msg=usage=None
    while True:
        m=s.recv(end)
        event=m.get('method')
        p=m.get('params') or {}
        if p.get('threadId',s.thread)!=s.thread or p.get('turnId',turn)!=turn:
            continue
        if event=='model/rerouted' or (event=='error' and not p.get('willRetry')):
            raise Pause('turn_failed')
        if event=='thread/tokenUsage/updated':
            usage=p['tokenUsage']['last']
        if event=='item/completed' and p['item']['type']=='agentMessage':
            msg=p['item']['text']
        if event=='turn/completed' and p['turn']['id']==turn:
            if p['turn']['status']!='completed':
                raise Pause('incomplete')
            break
    return dict(n=n,elapsed=time.perf_counter()-start,usage=usage,meta=s.meta,view=json.loads(msg))


def cached(path):
    result=json.loads(path.with_suffix('.json').read_text(encoding='utf8'))
    if result['image_sha256']!=hashlib.sha256(path.read_bytes()).hexdigest():
        raise ValueError('stale keyframe')
    return result


def run(paths):
    paths=list(paths)
    if all(p.with_suffix('.json').exists() for p in paths):
        for path in paths:
            cached(path)
        return
    with Server(emergency) as s:
        for path in paths:
            plain(path)
            dest=path.with_suffix('.json')
            if dest.exists():
                cached(path)
                continue
            sha=hashlib.sha256(path.read_bytes()).hexdigest()
            row=observe(s,path)
            row['image_sha256']=sha
            if sha!=hashlib.sha256(path.read_bytes()).hexdigest():
                raise Pause('frame changed')
            with dest.open('x',encoding='utf8') as f:
                json.dump(row,f,ensure_ascii=False,indent=2)
            print(path.stem,row['n'],round(row['elapsed'],2),row['meta']['effort'],
                  [(t['kind'],t['box']) for t in row['view']['targets']],flush=True)
            guard(s.meta['quota'])


def authorized_provider(paths,*,online=False):
    """Bind review to explicitly selected, immutable image files. Default is cache-only."""
    import cv2
    import numpy as np
    approved=[]
    for p in paths:
        plain(p)
        if not ((p.parent==FOLDER and p.name in ('a.png','b.png','c.png','legacy.png')) or
                (p.parent.parent==PRIVATE/'adaptation' and p.name=='pause.png' and
                 json.loads(p.with_name('probe.json').read_text(encoding='utf8'))['status']=='verified_menu')):
            raise Pause('outside_approved_images')
        approved.append((p,hashlib.sha256(p.read_bytes()).hexdigest()))

    def lookup(im):
        for p,sha in approved:
            if sha!=hashlib.sha256(p.read_bytes()).hexdigest():
                raise Pause('changed_image')
            if np.array_equal(im,cv2.imread(str(p))):
                if online and not p.with_suffix('.json').exists():
                    run([p])
                return cached(p)['view']
        return dict(review=True,targets=[])
    return lookup


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('frames',nargs='+',choices=['pause','a','b','c','legacy'])
    args=parser.parse_args()
    paths=[]
    for key in args.frames:
        if key=='pause':
            path,=list((PRIVATE/'adaptation').glob('*/pause.png'))
            if json.loads(path.with_name('probe.json').read_text(encoding='utf8'))['status']!='verified_menu':
                raise Pause('unverified')
        else:
            path=FOLDER/(key+'.png')
        paths.append(path)
    run(paths)
