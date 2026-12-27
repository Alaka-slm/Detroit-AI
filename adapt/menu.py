"""B2 menu observations. Never captures a desktop. No controller imports."""
import sys, time, json
from functools import lru_cache
from dataclasses import replace
import cv2
import numpy as np
from vision.capture import Source,Frame,emergency
from vision.ocr import LocalOCR
from .saves import PRIVATE,plain,stamp

OUT=plain(PRIVATE/'adaptation'/'b2')
clock=time.perf_counter
MAIN=('继续','新故事','章节','选项','特别收录')
PAUSE=('继续','主选单','流程图','选项')
TABS=('影像','音讯','语言','难度','操作方式')
ROI={'main':(.045,.745,.958,.836),'exit':(.78,.18,.97,.29),'pause':(.06,.63,.79,.74),
     'title':(.05,.24,.36,.48),'modal':(.26,.365,.82,.71),'hint':(.72,.85,1.,1.),
     'tabs':(.056,.63,.94,.743),'settings':(.04,.20,.95,.86)}


def crop(pic,rect):
    h,w=pic.shape[:2]
    x,y,r,b=np.rint(np.array(rect)*[w,h,w,h]).astype(int)
    return pic[y:b,x:r]


def save(pic,name):
    if not name.isascii() or not name.replace('_','').isalnum():
        raise ValueError('bad name')
    OUT.mkdir(exist_ok=True,parents=True)
    p=plain(OUT/(name+'.png'))
    if p.exists():
        p=OUT/(name+'-'+stamp()+'.png')
    with p.open('xb') as f:
        f.write(cv2.imencode('.png',pic)[1].tobytes())
    return p


def frame(s,after=0,timeout=3):
    end=clock()+timeout
    while clock()<end:
        if emergency() or not s.valid() or not s.focused() or s.closed.is_set():
            raise RuntimeError('F12 / focus / target lost')
        f=s.latest
        if f and f.start>after and clock()-f.start<.14:
            return f
        time.sleep(.004)
    raise TimeoutError('no fresh foreground frame')


def read(ocr,f,roi=None):
    pic=f.image if roi is None else crop(f.image,ROI[roi])
    if roi in ('main','exit') and f.image.shape[0]<=720:
        pic=cv2.resize(pic,None,fx=3,fy=3,interpolation=cv2.INTER_CUBIC)
    items,ms=ocr.read(replace(f,image=pic,origin=(0,0)))
    return '|'.join(i['text'].replace(' ','') for i in items),ms


def highlight(im,kind='main'):
    if kind=='main':
        labels,y,left=MAIN,.787,.135
    elif kind=='pause':
        labels,y,left=PAUSE,.691,.151
    elif kind=='options':
        labels,y,left=TABS,.69,.150
    else:
        return None
    scores=[]
    for j,name in enumerate(labels):
        x=left+j*(.1705 if kind=='options' else .1823)
        q=crop(im,(x-.071,y-.016,x+.071,y+.016))
        b,g,r=cv2.split(q)
        scores.append(float(((cv2.subtract(b,r)>35)&(r<95)&(b>48)).mean()))
    picks=[k for k,v in zip(labels,scores) if v>.59]
    return picks[0] if len(picks)==1 else None


def classify(text):
    if any(w in text for w in ('警告','未储存','确定要','确认','覆盖','购买','冲突','是否','未保存','丢失','取消','退出','離開','遗失','确定离开','要离开','放弃','确定返回')):
        return 'sensitive'
    if ('加载' in text or '正在载入' in text or '着色器' in text or
            'COMPILATIONPROCESS' in text.upper() or 'CREATINGSHADERPIPELINES' in text.upper()):
        return 'loading'
    if ('暂停' in text and ('继续' in text or '主选单' in text)) or ('主选单' in text and '流程图' in text):
        return 'pause'
    if sum(w in text for w in MAIN)>=3 and ('返回桌面' in text or '特别收录' in text):
        return 'main'
    if '选项' in text and sum(w in text for w in TABS)>=3:
        return 'options'
    if '分辨率' in text and ('帧' in text or '画质' in text or '影像' in text or 'FPS' in text):
        return 'video'
    if '字幕' in text and '语言' in text:
        return 'language'
    if '音讯' in text and '音频系统' in text and '音量' in text:
        return 'audio'
    if '难度' in text and ('休闲' in text or '专家' in text or '经验' in text):
        return 'difficulty'
    if '键盘设定' in text and '按键绑定' in text:
        return 'keyboard'
    if '操作方式' in text and sum(k in text for k in ('切换视角','震动','视角','移动','轴反转'))>=2:
        return 'controls'
    return 'unknown'


@lru_cache(maxsize=5)
def reference(name):
    return cv2.imread(str(OUT/(name+'.png')))


def buttons(im):
    ref=OUT/'settings.png'
    if not ref.exists():
        return {}
    original=reference('settings')
    if original is None:
        return {}
    results={}
    for name,rect in [('A',(.829,.897,.847,.929)),('B',(.889,.897,.907,.929))]:
        chip=crop(original,rect)
        box=crop(im,ROI['hint'])
        chip=cv2.resize(chip,(round(chip.shape[1]*im.shape[1]/original.shape[1]),
                              round(chip.shape[0]*im.shape[0]/original.shape[0])))
        match=cv2.matchTemplate(box,chip,cv2.TM_CCOEFF_NORMED)
        score,xy=cv2.minMaxLoc(match)[1::2]
        if score>.79:
            results[name]=[round(score,3),list(xy)]
    return results


def identify(ocr,f):
    parts=[read(ocr,f,k)[0] for k in ('main','exit','modal','hint')]
    text='|'.join(parts)
    scene=classify(text)
    if scene=='unknown' and '返回桌面' in parts[1] and sum(k in parts[0] for k in MAIN)>=2:
        scene='main'
    if scene=='unknown':
        extra=read(ocr,f)[0]
        text+='|'+extra
        scene=classify(text)
        if scene=='unknown':
            text+='|'+read(ocr,f,'tabs')[0]+'|'+read(ocr,f,'title')[0]
            scene=classify(text)
    if scene=='unknown' and sum(k in text for k in TABS)>=4 and title_is(f.image,'settings',(.063,.275,.166,.376)):
        scene='options'
    if scene=='unknown' and title_is(f.image,'graphics',(.063,.275,.166,.376)) and 'B' in buttons(f.image):
        scene='video'
    sel=highlight(f.image,scene)
    if scene=='main' and sel=='选项':
        chip=crop(f.image,(.604,.766,.654,.809))
        large=cv2.resize(chip,None,fx=3,fy=3,interpolation=cv2.INTER_CUBIC)
        detail,_=read(ocr,replace(f,image=large))
        text+='|'+detail
    return scene,sel,text


def title_is(im,name,rect):
    ref=reference(name)
    if ref is None:
        return False
    a=crop(im,rect)
    b=cv2.resize(crop(ref,rect),a.shape[1::-1])
    return cv2.matchTemplate(a,b,cv2.TM_CCOEFF_NORMED)[0,0]>.92


def inspect(name):
    ocr=LocalOCR('windows')
    with Source(30) as s:
        f=frame(s)
        p=save(f.image,name)
        text,ms=read(ocr,f)
        print(p.name,f.full_size,s.focused(),classify(text),highlight(f.image),round(ms,1),text[:480],flush=True)
        print([(k,read(ocr,f,k)[0]) for k in ('main','exit','modal','hint')])
        small=cv2.resize(f.image,(960,540),interpolation=cv2.INTER_AREA)
        cv2.imwrite(str(OUT/'preview.jpg'),small)


if __name__=='__main__':
    inspect(sys.argv[1])
