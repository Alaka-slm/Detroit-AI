"""Walk up to 5 s, stop, turn the view unless that would use an object, walk again.

Sticks only, no player model and no quota use.
"""
from contextlib import ExitStack
import json
import sys
import threading
import time

import cv2

from adapt.menu import LocalOCR, Source, emergency, frame
from adapt.saves import PRIVATE, stamp
from controller.actions import NEUTRAL
from controller.backends import xbox_values
from controller.resident_client import Client, require_ready
from .formal_control import Controller
from .formal_focus import FocusTrace
from .formal_handoff import resume_pause, single_player, take_control
from .formal_menu import LaunchMenu
from .formal_state import LATCH
from .locomotion import Navigator
from .subscription import Pause

STEPS=(('第一次走路','WALK','U',5.),('转视角','LOOK','R',.95),('第二次走路','WALK','U',5.))
WHY=dict(expired='走满了时间',stalled='撞墙或被挡住（正常）',prompt='屏幕出现必须马上处理的提示',
         dialogue='有人说话',cut='画面切换',lost_features='画面太暗或太空，看不清有没有在走',
         new_instruction='屏幕上有必须马上处理的按键提示',sensitive_screen='当前画面不适合走路',
         view_changed='开始前画面变了',look_would_interact='屏幕上有右操作杆互动提示',
         revisited='走了一会又回到原来的画面',interlock='按了 F12，或游戏不在最前面',
         interrupted='按了 F12，或游戏不在最前面',ocr_timeout='电脑读屏幕文字太慢',
         lease_lost='手柄输出中断',stale_frame='游戏画面卡顿',xinput_unconfirmed='手柄没有响应')


def centred(pad):
    """Ask Windows, not our own records, whether both sticks are released."""
    end=time.monotonic()+.5
    while time.monotonic()<end:
        if pad.read(pad.slot)==(0,xbox_values(NEUTRAL)):
            return True
        time.sleep(.01)
    return pad.read(pad.slot)[0]==1167  # A detached pad cannot hold a stick.


class Record:
    """Keep the full pictures and the text behind every stop."""
    PICTURES=(('start','起步前'),('last','最后一次识字'))

    def __init__(self,folder,emit):
        self.folder,self.emit=folder,emit

    def save(self,step,name,nav):
        result=nav.result or {}
        lines=[f"第 {step} 步 {name}",f"结束原因：{result.get('reason')}",f"触发内容：{nav.alert}"]
        for key,label in self.PICTURES:
            row=nav.readings.get(key)
            if not row:
                lines.append(label+'：没有')
                continue
            file=self.picture(step,key,row['frame'])
            lines+=[f"{label}：{file}",f"  右上角原文：{row['corner']!r}",f"  右上角判断：{row['card'].get('text','')!r}",
                    f"  字幕：{row['line']!r}",f"  全屏文字：{row['words']!r}"]
            self.emit(event='reading',step=step,when=key,frame=row['frame'].number,file=file,corner=row['corner'],
                      card=row['card'],line=row['line'],words=row['words'])
        if nav.last_frame is not None:
            lines.append('停下时：'+self.picture(step,'stop',nav.last_frame))
        self.emit(event='step_stop',step=step,name=name,reason=result.get('reason'),alert=nav.alert)
        with (self.folder/'停下记录.txt').open('a',encoding='utf8') as file:
            file.write('\n'.join(lines)+'\n\n')

    def picture(self,step,key,f):
        file=f'step{step}-{key}.jpg'
        (self.folder/file).write_bytes(cv2.imencode('.jpg',f.image,[cv2.IMWRITE_JPEG_QUALITY,92])[1].tobytes())
        return file


def describe(row):
    """One line of the summary."""
    if row['skipped']:
        return f"{row['name']}：已跳过，{row['why']}"
    text=f"{row['name']}：{row['seconds']:.1f} 秒，{row['why']}"
    if row['action']=='WALK':
        passed='、'.join(f"“{p['text']}”（{'起步前就有' if not p['at'] else '第 %.1f 秒' % p['at']}）" for p in row['passed'])
        text+='；路过的提示：'+(passed or '没有')
    return text


def summary(rows):
    lost=[ms for row in rows for ms in row['outages']]
    return ['—— 结果 ——',*map(describe,rows),
            f'手柄输出中断：{len(lost)} 次'+(f'，最长约 {max(lost)/1000:.2f} 秒' if lost else '')]


# A wall is an ordinary end of a walk. After these the next step may still run.
CARRY_ON=('expired','stalled','lost_features','revisited')


def exercise(source,pad,nav,stop,say,rest=1.,record=None,cause=lambda:None,rows=None):
    """Return True when no step was cut short. rows collects the result of every step.

    The sticks are released on every path.
    """
    rows=[] if rows is None else rows
    good=True
    try:
        for i,(name,action,direction,seconds) in enumerate(STEPS):
            if stop():
                say(name+'：没有开始，'+(cause() or WHY['interlock']))
                return False
            nav.start(dict(action=action,direction=direction,confidence=.9,box=[],armed='NONE',
                           spatial=True,skill='Walk' if action=='WALK' else 'LookAround'),
                      frame(source),i+1,seconds=seconds)
            nav.worker.join()
            # The sticks are already released here, so saving cannot prolong a walk.
            if record:
                record.save(i+1,name,nav)
            r=nav.result
            why=WHY.get(r['reason'],r['reason'])
            if nav.alert and nav.alert[0]=='ocr_error':
                why='电脑读屏幕文字时出错'
            elif r['reason'] in ('interlock','interrupted','fault'):
                why=cause() or why
            turned_down=action=='LOOK' and r['reason']=='look_would_interact'
            still=action=='WALK' and r['reason']=='stalled' and r.get('moving',0)<3
            if still:
                why='人物一直没有动，可能起步时就顶着东西，也可能手柄没起作用'
            if turned_down and r['ticks']:
                why='转到一半出现右操作杆互动提示，提前停下'
            row=dict(name=name,action=action,seconds=r['ms']/1000,why=why,reason=r['reason'],
                     skipped=turned_down and not r['ticks'],passed=list(nav.passed),
                     outages=r.get('outages_ms',[]))
            rows.append(row)
            say(describe(row))
            if r['reason']=='fault' and cause():
                nav.fault=None
                return False
            nav.halt()
            if r['reason'] not in CARRY_ON and not turned_down:
                return False
            good=good and not still and (r['reason'] in ('expired','stalled') or turned_down)
            if not centred(pad):
                say('停下时摇杆没有归零')
                return False
            time.sleep(rest)
        return good
    finally:
        try:
            nav.halt()
        finally:
            pad.neutral()


def run(say):
    if LATCH.exists():
        raise Pause('F12 急停还锁着，请先按说明解除')
    # Without a running game this raises before the pad is touched.
    try:
        source=Source(30)
    except RuntimeError as exc:
        raise Pause('没有找到正在运行的游戏，请先打开游戏') from exc
    folder=PRIVATE/'formal'/('walktest-'+stamp())
    folder.mkdir(parents=True)
    lock=threading.Lock()
    def emit(**row):
        with lock, (folder/'trace.jsonl').open('a',encoding='utf8') as file:
            file.write(json.dumps(dict(at=stamp(),**row),ensure_ascii=False,default=float)+'\n')
    def tell(text):
        emit(event='message',text=text)
        say(text)
    with single_player(),ExitStack() as stack:
        with Client() as client:
            locked=client.request('status')['inhibited']
        if locked:
            def relock():
                with Client() as client:
                    client.request('lock')
            stack.callback(relock)
            with Client() as client:
                client.request('unlock')
        require_ready()
        stack.enter_context(source)
        def stop():
            if emergency():
                LATCH.touch()
            return LATCH.exists() or not source.valid() or source.closed.is_set()
        trace=stack.enter_context(FocusTrace(source,emit))
        tell('请在 60 秒内切回游戏，并保持游戏在最前面')
        trace.wait(stop,timeout=60)
        pad=stack.enter_context(Controller(source,emergency,LATCH,stop,gated=True))
        take_control(source,pad,trace,stop,timeout=15)
        def lost():
            return stop() or not pad.valid()
        ocr=LocalOCR('windows')
        menu=LaunchMenu(source,pad,ocr,lost)
        state=menu.screen(frame(source))[0]
        if state=='pause':
            tell('游戏在暂停，先选“继续”')
            resume_pause(menu)
            time.sleep(1.5)
        elif state!='unknown':
            raise Pause('请先进入能自由走动的画面，不要停在菜单')
        def cause():
            if trace.fault:
                return '监视窗口的部分出错'
            if LATCH.exists():
                return '按了 F12'
            if not source.focused():
                return '游戏不在最前面'
        nav=Navigator(source,pad,lost,emit,folder)
        done=False
        rows=[]
        try:
            done=exercise(source,pad,nav,lost,tell,record=Record(folder,emit),cause=cause,rows=rows)
        finally:
            tell('摇杆已归零' if centred(pad) else '警告：没有确认摇杆归零，请按 F12')
            for line in summary(rows):
                tell(line)
            tell('截图和文字在：'+str(folder))
        tell('测试正常完成' if done else '测试提前结束，或有一段不正常，原因见上面')
    return done


def main():
    def say(text):
        print(text,flush=True)
    try:
        return 0 if run(say) else 1
    except Exception as exc:
        # The pad service also centres the sticks by itself when this program goes away.
        say('测试停止：'+str(exc))
        return 1


if __name__=='__main__':
    sys.exit(main())
