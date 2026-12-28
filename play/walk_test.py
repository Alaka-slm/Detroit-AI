"""Walk 5 s, stop, turn the view, walk 5 s. Sticks only, no player model and no quota use."""
from contextlib import ExitStack
import json
import sys
import threading
import time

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
WHY=dict(expired='走满了时间',stalled='人物没有往前移动，可能撞墙或被挡住',prompt='屏幕出现新的按键提示',
         dialogue='有人说话',cut='画面切换',lost_features='画面太暗或太空，看不清有没有在走',
         new_instruction='屏幕上有新的按键提示',sensitive_screen='当前画面不适合走路',
         view_changed='开始前画面变了',look_would_interact='旁边有右摇杆互动提示，转视角会误触',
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


def exercise(source,pad,nav,stop,say,rest=1.):
    """Return True when every step ran for its full time. The sticks are released on every path."""
    try:
        for i,(name,action,direction,seconds) in enumerate(STEPS):
            if stop():
                say(name+'：没有开始，'+WHY['interlock'])
                return False
            nav.start(dict(action=action,direction=direction,confidence=.9,box=[],armed='NONE',
                           spatial=True,skill='Walk' if action=='WALK' else 'LookAround'),
                      frame(source),i+1,seconds=seconds)
            nav.worker.join()
            nav.halt()
            r=nav.result
            say(f"{name}：{r['ms']/1000:.1f} 秒，{WHY.get(r['reason'],r['reason'])}"
                +(f"，约 {r['first_motion_ms']/1000:.1f} 秒后画面开始移动"
                  if action=='WALK' and 'first_motion_ms' in r else ''))
            if r['reason']!='expired':
                return False
            if not centred(pad):
                say('停下时摇杆没有归零')
                return False
            time.sleep(rest)
        return True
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
        nav=Navigator(source,pad,lost,emit,folder)
        done=False
        try:
            done=exercise(source,pad,nav,lost,tell)
        finally:
            tell('摇杆已归零' if centred(pad) else '警告：没有确认摇杆归零，请按 F12')
        tell('测试完成：两次走路都走满了 5 秒' if done else '测试没有全部走完，原因见上面')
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
