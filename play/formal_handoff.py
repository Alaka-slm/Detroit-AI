"""Background-first formal startup and focus-safe play lifecycle."""
import argparse
from contextlib import ExitStack, contextmanager
import json
import queue
import threading
import time
import wave
import os
import traceback

import cv2
import psutil
import win32api
import win32event

from adapt.menu import LocalOCR, MAIN, PAUSE, Source, emergency, frame, identify
from adapt.saves import PRIVATE, SOURCE, plain, scan, stamp, verify
from .formal_control import Controller
from .formal_focus import FocusTrace
from .formal_menu import LaunchMenu
from .formal_state import (BACKUP_ID, LATCH, activate_prepared, archive_calibration_session,
                           backup_check, connect, prepare_new_session, prepared_id, session_id)
from .recording import OPENING
from .subscription import Pause, guard
from .vivian_output import Output
from .vivian_resident import SharedVoice

STATUS=PRIVATE/'formal'/'handoff-status.json'


@contextmanager
def single_player():
    handle=win32event.CreateMutex(None,False,r'Local\DetroitAI-Formal-Handoff')
    held=False
    try:
        held=win32event.WaitForSingleObject(handle,0) in (0,128)
        if not held:
            raise Pause('正式接管程序正在运行')
        yield
    finally:
        if held:
            win32event.ReleaseMutex(handle)
        win32api.CloseHandle(handle)


def known_saves():
    baseline=verify(plain(PRIVATE/'backups'/BACKUP_ID))
    current=scan(SOURCE)
    if set(current['files'])!=set(baseline['files']):
        raise Pause('当前存档文件范围与备份不一致，停止覆盖未知存档')
    return current


def opening_audio():
    with wave.open(str(OPENING),'rb') as file:
        if ((file.getnchannels(),file.getsampwidth(),file.getframerate())!=(1,2,24000)
                or not 43.07<=file.getnframes()/24000<=43.09):
            raise Pause('正式开场白格式或时长不符')
        return file.readframes(file.getnframes())


def take_control(source,pad,trace,hard_stop,*,timeout=None):
    while not hard_stop():
        epoch=pad.focus_epoch
        trace.wait(hard_stop,timeout=timeout)
        if pad.enable_output(epoch):
            return
    raise Pause('控制器或安全机制已停止')


def wait_for_play(menu,timeout=75):
    end=time.monotonic()+timeout
    initial=0
    while not menu.stopped() and time.monotonic()<end:
        current=frame(menu.source,initial)
        initial=current.start
        if current.image[::24,::24].std()>=5 and menu.screen(current)[0]=='unknown':
            return
        time.sleep(.15)
    raise Pause('尚未取得可观察的游戏画面')


def resume_pause(menu):
    menu.navigate('pause',PAUSE,'继续')
    menu.press('A',('pause','继续'))
    time.sleep(1.2)
    if menu.screen(frame(menu.source))==('pause','继续'):
        # A newly attached controller can take its first press just to change UI mode.
        menu.press('A',('pause','继续'))
    wait_for_play(menu,timeout=10)


def play(source,pad,trace,menu,journal,server,output,ocr,settings,hard_stop,emit):
    from .formal import run_loop,speech_worker

    stopped=threading.Event()
    work=queue.Queue(1)
    worker=threading.Thread(target=speech_worker,args=(
        work,lambda:stopped.is_set() or hard_stop(),settings,emit,output),daemon=True)
    worker.start()
    def heartbeat():
        while not stopped.wait(2):
            current=source.latest
            emit(event='heartbeat',pid=os.getpid(),turn=journal.data['turn'],
                 foreground=source.focused(),frame=source.count,
                 age_ms=round((time.perf_counter()-current.start)*1000) if current else None,
                 slot=pad.slot,connected=pad.read(pad.slot)[0]==0,
                 enabled=pad.enabled and not pad.stopped(),controller=pad.engine.reason,
                 last_input=pad.engine.last_command,server=server.alive(),
                 speech_worker=worker.is_alive())
    monitor=threading.Thread(target=heartbeat,daemon=True)
    monitor.start()
    try:
        while not hard_stop():
            epoch=pad.focus_epoch
            generation=trace.sample()
            def lost_focus():
                return (not source.focused() or pad.focus_epoch!=epoch
                        or trace.sample()!=generation)
            def stop_turn():
                return hard_stop() or lost_focus()
            try:
                run_loop(source,pad,journal,server,ocr,stop_turn,emit,work=work,settings=settings)
            except (RuntimeError,TimeoutError):
                if hard_stop() or not lost_focus():
                    raise
            if hard_stop() or not lost_focus():
                return
            pad.lock_output()
            journal.save(pending='失焦后重新观察，之前的操作不会回放')
            emit(status='等待游戏回到前台，手柄已归零')
            take_control(source,pad,trace,hard_stop)
            state,_=menu.screen(frame(source))
            if state=='pause':
                # Restore play only after the game actually returned to the foreground.
                resume_pause(menu)
    finally:
        stopped.set()
        pad.neutral()
        monitor.join()
        worker.join()


def run(mode,stop,emit,settings,*,replace_session=False):
    def cancelled():
        if emergency():
            LATCH.parent.mkdir(parents=True,exist_ok=True)
            LATCH.touch()
        return stop() or LATCH.exists()

    # Observe startup before spawning children. The trace stores process identity only.
    source=Source(30)
    with single_player(),FocusTrace(source,emit) as trace,ExitStack() as stack:
        trace.mark('backup_and_memory')
        if cancelled():
            raise Pause('急停锁定')
        from controller.resident_client import require_ready
        service=require_ready()
        emit(controller_service=service['service_id'],controller_slot=service['slot'])
        backup_check()
        if mode in ('prepare','first','continue-launch'):
            known_saves()
        if mode=='prepare' and replace_session:
            old=archive_calibration_session()
            emit(archived=bool(old))
        if mode in ('prepare','first','continue-launch'):
            if session_id():
                raise Pause('已有正式体验，禁止再次新开')
            uid=prepare_new_session() if mode=='prepare' else prepared_id()
            if not uid:
                raise Pause('尚未准备空白玩家数据库')
            if mode!='continue-launch':
                pcm=opening_audio()
        else:
            uid=session_id()
            if not uid:
                raise Pause('没有可恢复的正式体验')

        trace.mark('app_server')
        journal,server=stack.enter_context(connect(uid,cancelled))
        from .player_cost import Meter
        server.meter=Meter(emit)
        stack.callback(server.meter.close)
        emit(model=server.meta['model'],effort=server.meta['effort'],
             provider=server.meta['provider'],quota=server.meta['quota'])
        trace.mark('vivian')
        shared=SharedVoice.discover()
        emit(vivian=shared.request('status') if shared else 'resident_missing',
             available_mib=round(psutil.virtual_memory().available/2**20))
        output=stack.enter_context(Output())
        trace.register_helper(output.hwnd)
        trace.mark('capture')
        ocr=LocalOCR('windows')
        stack.enter_context(source)
        pad=Controller(source,emergency,LATCH,cancelled,gated=True)
        trace.mark('xinput_initialized_output_locked')
        limit=45 if mode=='prepare' else None
        trace.wait(cancelled,timeout=limit)
        trace.mark('xbox_bootstrap_on_verified_foreground')
        stack.enter_context(pad)
        emit(virtual_slot=pad.slot,output_locked=not pad.enabled)
        def hard_stop():
            return cancelled() or pad.stopped() or not source.valid() or source.closed.is_set()

        trace.mark('handoff')
        if mode=='prepare':
            verified=trace.wait(hard_stop,timeout=45)
            state,selection,_=identify(ocr,verified)
            emit(prepared=True,output_locked=not pad.enabled,game=state,selection=selection,
                 frame_size=list(verified.full_size),dynamic_voice=bool(shared))
            return

        take_control(source,pad,trace,hard_stop)
        def visual_selection(current):
            path=plain(journal.mem.path.parent/'menu-current.png')
            try:
                path.write_bytes(cv2.imencode('.png',current.image)[1].tobytes())
                answer,_=server.decide(dict(options=(*MAIN,'unknown'),
                    task='仅观察主菜单截图。action 填深色高亮且有选中边框的选项名称。'
                         '如果看见弹窗、无法分辨、或当前不是主菜单，立即返回 unknown。'
                         'goal 填视觉依据，memory 和 commentary 留空。'),
                    time.perf_counter()+25,server.meter.logger('menu_review','full'),
                    reserve=journal.reserve,image=path)
                server.meter.finish(journal.data['turn'],False,None,'menu_observation_only')
                emit(menu_visual_selection=answer['action'])
                return answer['action']
            finally:
                path.unlink(missing_ok=True)
        menu=LaunchMenu(source,pad,ocr,lambda:hard_stop() or not pad.valid(),visual_selection)
        try:
            if mode in ('first','continue-launch'):
                if mode=='first':
                    play_opening(source,pad,trace,menu,output,pcm,settings,hard_stop)
                baseline=known_saves()
                menu.reach_new_story(recheck_controller=mode=='continue-launch')
                guard(server.refresh())
                def before_confirm():
                    if known_saves()!=baseline or not pad.valid():
                        raise Pause('存档或游戏焦点发生变化，停止覆盖')
                    activate_prepared(uid)
                menu.press('A',('new-confirm','是'),before_send=before_confirm)
                wait_for_play(menu)
                journal.save(pending='已提交新故事，从当前画面继续')
            else:
                (scene,_),_=menu.wait(lambda s:s[0] in ('pause','unknown'))
                if scene=='pause':
                    resume_pause(menu)
            trace.mark('formal_play')
            play(source,pad,trace,menu,journal,server,output,ocr,settings,hard_stop,emit)
        finally:
            pad.neutral()
            if session_id()==uid:
                journal.save(pending=journal.data.get('pending') or '恢复时重新观察')
            # Only attempt pause from a presently verified gameplay screen.
            if not hard_stop() and pad.valid() and session_id()==uid:
                try:
                    state,_=menu.screen(frame(source))
                    if state=='unknown':
                        menu.press('START',('unknown',None))
                        menu.wait(lambda s:s[0]=='pause',timeout=3)
                        emit(game='画面已确认游戏暂停')
                except (RuntimeError,TimeoutError):
                    emit(game='输入已停止，游戏暂停未确认')


def play_opening(source,pad,trace,menu,output,pcm,settings,hard_stop):
    menu.wait(lambda s:s[0] in ('main','pause'))
    pad.lock_output()
    opening_focus=trace.sample()
    def stop_opening():
        return hard_stop() or not source.focused() or trace.sample()!=opening_focus
    if not output.play(pcm,settings()[1],stop_opening):
        raise Pause('开场白播放中断')
    take_control(source,pad,trace,hard_stop)


@contextmanager
def logged_run(notify):
    path=plain(PRIVATE/'formal'/('handoff-'+stamp()+'.jsonl'))
    path.parent.mkdir(parents=True,exist_ok=True)
    lock=threading.Lock()
    with path.open('x',encoding='utf8',buffering=1) as file:
        def emit(**row):
            with lock:
                file.write(json.dumps(dict(at=stamp(),**row),ensure_ascii=False)+'\n')
            notify(**row)
        plain(STATUS).write_text(json.dumps({'log':str(path)}),encoding='utf8')
        try:
            yield emit
        except Exception as exc:
            emit(error=type(exc).__name__,reason=str(exc),trace=traceback.format_exc(limit=6))
            raise
        finally:
            emit(event='exit',pid=os.getpid())


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('mode',choices=('prepare','first','continue-launch','resume'))
    parser.add_argument('--archive-existing',action='store_true')
    parser.add_argument('--recording-confirmed',action='store_true')
    args=parser.parse_args()
    if args.mode in ('first','continue-launch') and not args.recording_confirmed:
        parser.error('首次正式开播需要录像确认')
    with logged_run(lambda **row:None) as emit:
        run(args.mode,lambda:False,emit,lambda:(True,.35,30),replace_session=args.archive_existing)


if __name__=='__main__':
    main()
