"""From an authorized game menu, start once using verified on-screen states."""
from dataclasses import replace
import time
from uuid import uuid4

import cv2

from adapt.menu import MAIN, PAUSE, crop, frame, identify, read
from controller.actions import State
from .formal_policy import Kind
from .subscription import Pause


def selected(image, names, y, centers):
    matches=[]
    for name,x in zip(names,centers):
        patch=crop(image,(x-.048,y-.012,x+.048,y+.012))
        b,_,r=cv2.split(patch)
        if ((cv2.subtract(b,r)>30)&(r<100)&(b>35)).mean()>.50:
            matches.append(name)
    return matches[0] if len(matches)==1 else None


def main_selection(ocr, current):
    scores = []
    for name, x in zip(MAIN, (.135,.317,.50,.682,.865)):
        strip = crop(current.image, (x-.072,.770,x+.072,.812))
        blue, _, red = cv2.split(strip)
        dark_blue = ((cv2.subtract(blue, red)>18) & (red<115)).mean()
        scores.append((float(dark_blue), name, strip))
    scores.sort(key=lambda item:item[0], reverse=True)
    score, name, strip = scores[0]
    if score < .32 or score - scores[1][0] < .20:
        return None
    enlarged = cv2.resize(strip, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    label = read(ocr,replace(current,image=enlarged))[0]
    return name if name in label else None


class LaunchMenu:
    def __init__(self,source,pad,ocr,stopped,visual_selection=None):
        self.source,self.pad,self.ocr,self.stopped=source,pad,ocr,stopped
        self.visual_selection=visual_selection
        self.visual_reference=None

    def screen(self,current):
        if current.full_size!=(1920,1080):
            raise Pause('启动菜单画面尺寸变化')
        words=read(self.ocr,current,'modal')[0]
        header=read(self.ocr,replace(current,image=crop(current.image,(.26,.31,.76,.56))))[0]
        text=(header+'|'+words).replace(' ','')
        if any(word in text for word in ('云同步','云存档冲突','同步冲突','选择存档','购买','SteamCloud')):
            raise Pause('发现超出授权的存档或同步提示')
        if ('进度将会消失' in text or '进度将丢失' in text) and ('未储存' in text or '未保存' in text):
            return 'exit-confirm',selected(current.image,('确认','取消'),.67,(.75,.83))
        if '开始新故事' in text and ('储存点会被取代' in text or '保存点会被取代' in text):
            return 'new-confirm',selected(current.image,('是','否'),.67,(.75,.83))
        mode,pick,_=identify(self.ocr,current)
        if mode in ('main','unknown'):
            labels=read(self.ocr,current,'main')[0]
            exit_label=read(self.ocr,current,'exit')[0]
            active=selected(current.image,MAIN,.787,(.135,.317,.50,.682,.865))
            if sum(name in labels for name in MAIN)>=2 and (
                    mode=='main' or any(word in exit_label for word in ('返回桌面','返回生面'))):
                return 'main', main_selection(self.ocr,current) or (active if active and active in labels else None) or pick
        if mode=='pause':
            pick=selected(current.image,PAUSE,.685,(.154,.307,.48,.652)) or pick
        return mode,pick

    def wait(self,accept,timeout=8):
        deadline=time.monotonic()+timeout
        last=0
        while not self.stopped() and time.monotonic()<deadline:
            current=frame(self.source,last)
            last=current.start
            status=self.screen(current)
            if status==('main',None) and self.visual_selection and accept(('main','新故事')):
                band=crop(current.image,(.045,.745,.958,.836))
                signature=cv2.resize(band,(320,32),interpolation=cv2.INTER_AREA)
                if self.visual_reference is None:
                    pick=self.visual_selection(current)
                    self.visual_reference=(signature,pick)
                reference,pick=self.visual_reference
                if pick in MAIN and cv2.absdiff(reference,signature).mean()<5:
                    status=('main',pick)
                if not self.stopped() and accept(status):
                    return status,current
            if accept(status):
                return status,current
            time.sleep(.15)
        raise Pause(f'菜单变化未通过画面确认，最后识别为 {status!r}' if last else '未取得可验证的菜单画面')

    def press(self,key,expected,*,before_send=None):
        state,observed=self.wait(lambda s:s==expected)
        latest=frame(self.source,observed.start)
        # Use the classified frame as a visual guard. OCR takes longer than the
        # allowed age of the actual sampled frame.
        ref=cv2.resize(observed.image,(160,90),interpolation=cv2.INTER_AREA)
        def allowed():
            fresh=self.source.latest
            return (not self.stopped() and fresh is not None and fresh.full_size==observed.full_size
                    and cv2.absdiff(ref,cv2.resize(fresh.image,(160,90),
                                                  interpolation=cv2.INTER_AREA)).mean()<8)
        if before_send:
            before_send()
            latest=frame(self.source,latest.start)
        duration = 1400 if key=='A' and state==('main','新故事') else 110
        report=self.pad.send('menu-'+uuid4().hex,State(buttons=frozenset({key})),
                             Kind.CONFIRM,state[0],latest,allowed,ms=duration)
        if not report.xinput_read:
            raise Pause('菜单按键未通过 XInput 核验')
        time.sleep(duration/1000+.15)

    def navigate(self,mode,labels,target):
        for _ in range(len(labels)):
            (seen,pick),_=self.wait(lambda s:s[0]==mode and s[1] in labels)
            if pick==target:
                return
            next_pick=labels[labels.index(pick)+(1 if labels.index(pick)<labels.index(target) else -1)]
            direction='RIGHT' if labels.index(pick)<labels.index(target) else 'LEFT'
            self.press(direction,(seen,pick))
            try:
                self.wait(lambda s:s==(mode,next_pick),timeout=2)
            except Pause:
                # A fresh unchanged menu can justify one reversible repeat.
                self.press(direction,(seen,pick))
                self.wait(lambda s:s==(mode,next_pick))
        raise Pause('菜单选项未定位')

    def reach_new_story(self,*,recheck_controller=False):
        (mode,_),_=self.wait(lambda s:s[0] in ('main','pause','new-confirm'))
        if mode=='new-confirm':
            return
        if mode=='pause':
            self.navigate('pause',PAUSE,'主选单')
            self.press('A',('pause','主选单'))
            self.press('A',('exit-confirm','确认'))
            self.wait(lambda s:s[0]=='main',timeout=30)
        if recheck_controller:
            self.navigate('main',MAIN,'继续')
        self.navigate('main',MAIN,'新故事')
        self.press('A',('main','新故事'))
        self.wait(lambda s:s==('new-confirm','是'))
