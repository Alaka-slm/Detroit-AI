"""Bounded live calibration: sticks only in-game. Never load, interact or choose."""
import sys,json,time,threading,os
from contextlib import ExitStack
import cv2
from adapt.menu import Source,LocalOCR,frame,emergency,read
from adapt.saves import PRIVATE,stamp
from .formal_handoff import single_player,take_control,resume_pause
from .formal_menu import LaunchMenu
from .formal_control import Controller
from .formal_focus import FocusTrace
from .formal_state import LATCH,PERSONA
from .formal_actions import Contract,blocked,DIRECTIONS
from .subscription import Server,guard,Pause
from .locomotion import Navigator,GUIDE,clock
from .player_cost import Meter
from .decision_events import urgent


def explore_exit(folder,server,nav,menu,ocr,emit,lost,prior=None):
    """Use the same async loop with a separate, stick-only journal and a hard request cap."""
    import queue
    from commentary.memory import Memory
    from .formal import _loop
    from .formal_state import Journal
    used=0
    observations=[]
    if prior:
        rows=[json.loads(line) for line in (folder.parent/prior/'trace.jsonl').read_text('utf8').splitlines()]
        used=max([0]+[e['turn'] for e in rows if e.get('event')=='model_request'])
        observations=[dict(action=e['action'],executed=e['executed'],evidence=e['evidence'])
                      for e in rows if e.get('event')=='model_outcome'][-4:]
    meter=Meter(emit)
    mem=Memory(folder/'navigation.sqlite3','adaptation/'+folder.name)
    try:
        journal=Journal(mem)
        journal.save(turn=used)
        nav.calibration=dict(cap=12,prior=observations)
        _loop(menu.source,nav.pad,journal,server,ocr,lost,emit,lambda:(False,0,30),
              queue.Queue(1),nav,meter)
    finally:
        try:
            nav.halt()
        finally:
            meter.close()
            mem.close()

def main():
    folder=PRIVATE/'formal'/('mobility-'+stamp())
    folder.mkdir()
    lock=threading.Lock()
    def emit(**row):
        with lock:
            with (folder/'trace.jsonl').open('a',encoding='utf8') as file:
                file.write(json.dumps(dict(at=stamp(),**row),ensure_ascii=False)+'\n')
            if row.get('event') not in ('stick','motion','pad_heartbeat') and 'cost' not in row:
                print(row,flush=True)
    with single_player(),ExitStack() as stack:
        from controller.resident_client import require_ready
        service=require_ready()
        emit(controller_service=service['service_id'],controller_slot=service['slot'])
        s=stack.enter_context(Source(30))
        def stop():
            if emergency():
                LATCH.touch()
            return LATCH.exists() or not s.valid() or s.closed.is_set()
        trace=stack.enter_context(FocusTrace(s,emit))
        server=stack.enter_context(Server(stop,workspace=PRIVATE/'adaptation/b3/empty-player'))
        guard(server.meta['quota'])
        auto=sys.argv[1]=='auto'
        exit_test=sys.argv[1]=='exit'
        prior=None
        if exit_test and len(sys.argv)>2:
            import re
            prior=sys.argv[2]
            if not re.fullmatch(r'mobility-\d{8}-\d{6}-\d{6}[+-]\d{4}',prior):
                raise ValueError('invalid previous navigation report name')
        if exit_test:
            server.start(PERSONA+'\n'+GUIDE+'本次只验证找到房间出口。禁止交互、剧情操作及查询外部资料。',('low',))
            emit(event='navigation_model',model=server.meta['model'],effort=server.meta['effort'],
                 quota=server.meta['quota'])
        elif auto:
            server.start('只校准游戏里的行走。只观察可见画面，不查询外部资料，不执行互动，不靠近人物或离开当前室内区域。',('low',))
        trace.wait(stop,timeout=45 if exit_test else 10)
        pad=stack.enter_context(Controller(s,emergency,LATCH,stop,gated=True))
        take_control(s,pad,trace,stop,timeout=8)
        lost=lambda:stop() or not pad.valid()
        ocr=LocalOCR('windows')
        menu=LaunchMenu(s,pad,ocr,lost)
        start=menu.screen(frame(s))
        emit(screen=start)
        if start[0]!='pause':
            raise Pause('only from verified pause')
        nav=Navigator(s,pad,lost,emit,folder)
        health_stop=threading.Event()
        def health():
            while not health_stop.is_set():
                emit(event='pad_heartbeat',pid=os.getpid(),slot=pad.slot,
                     connected=pad.read(pad.slot)[0]==0,armed=not pad.stopped(),focus=s.focused(),
                     engine=pad.engine.reason)
                health_stop.wait(.5)
        if exit_test:
            worker=threading.Thread(target=health,daemon=True)
            worker.start()
            stack.callback(worker.join)
            stack.callback(health_stop.set)
        try:
            resume_pause(menu)
            time.sleep(1.45)
            if exit_test:
                explore_exit(folder,server,nav,menu,ocr,emit,lost,prior)
                return
            for i in range(1,6 if auto else 2):
                guard(server.refresh())
                f=frame(s)
                words=read(ocr,f)[0]
                emit(text=words[:120],frame=f.number)
                if blocked(words) or menu.screen(frame(s))[0]!='unknown':
                    break
                if auto:
                    path=folder/f'observe-{i}.jpg'
                    cv2.imwrite(str(path),cv2.resize(f.image,(1024,576)))
                    d,latency=server.decide(dict(options=['WALK','APPROACH','LOOK','WAIT'],
                        task=GUIDE+'当前仅校准，在同一室内主动寻找未见区域，空旷时选 WALK，选中可见家具或墙面地标时用 APPROACH。避开人物、剧情和门外。'
                        'box 用 0 到 1000 的左上右下四坐标。scene=explore，方向 U/D/L/R 或对角，button=armed=NONE。'
                        '遇到对白、菜单、过场或无法判断时 WAIT。物品互动提示在场时仅可走开，不得拨右杆。不要说话。',navigation=nav.context()),
                        clock()+22,lambda *a,**k:None,reserve=lambda:i,image=path,contract=Contract)
                    emit(plan=d,latency=latency,model=server.meta['model'],effort=server.meta['effort'])
                    if d['scene']!='explore' or d['action'] not in ('WALK','APPROACH','LOOK') or d['confidence']<.7:
                        break
                    if nav.active() or nav.worker:
                        nav.halt()
                        if nav.alert or nav.result['reason'] in ('cut','lost_features'):
                            continue
                    seconds=.48 if d['action']=='LOOK' else 4.5
                else:
                    action,dr,duration=sys.argv[1:4]
                    assert action in ('WALK','APPROACH','LOOK') and dr in DIRECTIONS
                    seconds=float(duration)
                    assert .2<=seconds<=6
                    box=list(map(float,sys.argv[4:8]))
                    d=dict(action=action,direction=dr,confidence=.9,box=box,armed='NONE')
                if lost() or d['direction']=='NONE':
                    break
                d['armed']='NONE'
                nav.start(d,f,i,seconds=seconds)
                if not auto and len(sys.argv)>8:
                    time.sleep(float(sys.argv[8]))
                    if nav.active():
                        nav.turn_update=DIRECTIONS[sys.argv[9]]
                if auto and i<5:
                    nav.worker.join(1.25)
                else:
                    nav.worker.join()
                if nav.alert or lost():
                    break
            nav.halt()
        finally:
            try:
                nav.halt()
            finally:
                pad.neutral()
                if not lost():
                    time.sleep(1.15)
                    last=frame(s)
                    cv2.imwrite(str(folder/'finish.jpg'),cv2.resize(last.image,(960,540)))
                    if menu.screen(last)[0]=='unknown':
                        try:
                            menu.press('START',('unknown',None))
                        except RuntimeError as exc:
                            if str(exc)!='stale or unauthorized action':
                                raise
                            time.sleep(.6)
                            menu.press('START',('unknown',None))
                    state,paused=menu.wait(lambda pair:pair[0]=='pause',timeout=4)
                    cv2.imwrite(str(folder/'pause.jpg'),cv2.resize(paused.image,(768,432)))
                    emit(paused=state)
if __name__=='__main__':
    main()
