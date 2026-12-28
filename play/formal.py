"""Formal player entry. System menus and save prompts remain human-controlled."""
import argparse
from datetime import timedelta
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

import cv2
import psutil

from adapt.menu import Source, LocalOCR, identify, frame, emergency
from adapt.saves import plain
from commentary.vivian import LIVE_OPTIONS, LIVE_THREADS, Resident
from .formal_policy import resources, safe_template
from .formal_actions import (ACTIONS, ACTIVE, execute, blocked, small, repeated,
                             delta, chip, observe as observe_frame)
from .formal_control import Controller
from .formal_state import (LATCH, backup_check, connect, memory_counts, quota_status,
                           select, session_id)
from .subscription import guard, remaining, Pause
from qte.bench import monitor
from .recording import OPENING
from .vivian_output import Output
from .vivian_resident import SharedVoice, own_model, short_line, warm_budget
from .tutorial import casual, right_stick, tutorial, query_objectives, query_trigger
from .locomotion import Navigator, NAV, DIRECTIONS
from .skills import Skills, MOTION, compatible
import wave


def wait_foreground(stop):
    end = time.monotonic()+45
    while not stop() and time.monotonic()<end:
        try:
            source = Source(30)
            if source.focused():
                return source
        except (RuntimeError, psutil.Error):
            pass
        time.sleep(.25)
    raise RuntimeError('未检测到前台游戏窗口')


def speech_worker(work, cancelled, settings, emit, output):
    resident = None
    owned = False
    ownership = None
    last_short = float('-inf')
    recently_played = {}
    try:
        while not cancelled():
            try:
                line,expires,still_current = work.get(timeout=.2)
            except queue.Empty:
                continue
            enabled,gain,_ = settings()
            if not enabled or not still_current() or time.monotonic()>=expires:
                continue
            if resident is None:
                resident = SharedVoice.discover()
            free = psutil.virtual_memory().available/2**20
            cpu = psutil.cpu_percent()
            short = isinstance(resident,SharedVoice) and free < 3000
            if free < 3000:
                from commentary.reactions import cached_pcm
                pcm = cached_pcm(line)
                if pcm is not None and free >= 1050:
                    if time.monotonic()-recently_played.get(line,float('-inf'))>=90:
                        if output.play(pcm,gain,lambda:cancelled() or not settings()[0] or
                                       not still_current() or time.monotonic()>=expires):
                            recently_played[line]=time.monotonic()
                    del pcm
                    continue
            allowed = (warm_budget(free,cpu) if isinstance(resident,SharedVoice) else
                       resources(free,cpu,resident is not None).dynamic_voice)
            if not allowed or (short and time.monotonic()-last_short<30):
                if owned:
                    resident.close()
                    resident = None
                    owned = False
                    ownership.__exit__(None,None,None)
                    ownership = None
                continue
            try:
                if resident is None:
                    lock = own_model()
                    lock.__enter__()
                    ownership = lock
                    resident = Resident(LIVE_THREADS,options=LIVE_OPTIONS,gentle=True).__enter__()
                    owned = True
                text = short_line(line) if short else line
                if not text:
                    continue
                pcm,_ = resident.generate(text,max_tokens=160)
                if short:
                    last_short=time.monotonic()
                enabled,gain,_ = settings()
                if not enabled or not still_current() or cancelled() or time.monotonic()>=expires:
                    del pcm
                    continue
                played=output.play(pcm,gain,
                            lambda:cancelled() or not settings()[0] or
                            not still_current() or time.monotonic()>=expires)
                emit(event='speech',played=played,seconds=len(pcm)/48000)
                del pcm
            except (RuntimeError, ValueError) as exc:
                emit(status='Vivian 动态播放暂不可用 · '+str(exc)[:110])
                if isinstance(resident,SharedVoice):
                    continue
                return
            except Exception as exc:
                emit(status='Vivian 动态播放暂不可用 · '+str(exc)[:110])
                return
    finally:
        try:
            if owned:
                resident.close()
        finally:
            if ownership:
                ownership.__exit__(None,None,None)


def formal_run(mode, stopped, emit, settings, opening_confirmed=False):
    # Only invoked by the Phase 9-enabled panel. There is no game menu activation here.
    if mode not in ('first','resume') or stopped() or LATCH.exists():
        raise Pause('启动未获授权或急停锁定')
    if mode=='first' and (not opening_confirmed or not OPENING.is_file()
                          or not settings()[0] or settings()[1]<=0):
        raise Pause('首次体验需确认手动录像已开始，并启用 Vivian 开场白')
    if (mode=='first' and (session_id() or any(memory_counts()))) or (mode=='resume' and not session_id()):
        raise Pause('首次或恢复模式与现有记忆不符')
    backup_check()
    quota,low = quota_status(stopped)
    guard(quota)
    if not low:
        raise RuntimeError('Terra Low 不可用')
    with Output() as output:
        emit(status='请切回游戏菜单',record='录像由用户手动操作')
        source = wait_foreground(stopped)
        with source:
            first=frame(source)
            if first.full_size!=(1920,1080):
                raise RuntimeError('需要 1920×1080 窗口捕获')
            menu=identify(LocalOCR('windows'),first)[0]
            if menu not in ('main','pause') or (mode=='first' and menu!='main'):
                raise RuntimeError('需要从主菜单或已暂停界面准备')
            if mode=='first' and opening_confirmed and settings()[0] and OPENING.is_file():
                with wave.open(str(OPENING),'rb') as wav:
                    if (wav.getnchannels(),wav.getsampwidth(),wav.getframerate())!=(1,2,24000):
                        raise ValueError('Vivian 开场白格式不符')
                    pcm=wav.readframes(wav.getnframes())
                emit(status='收到手动录像确认，Vivian 正在播报开场')
                if not output.play(pcm,settings()[1],lambda:stopped() or not source.focused()):
                    raise Pause('开场播放未完成')
            emit(status='请按所选模式核对游戏提示并进入可观察界面')
            observe(mode,stopped,emit,settings,output,source)


def observe(mode,stopped,emit,settings,output,source):
    work=queue.Queue(1)
    closing=threading.Event()
    ocr=LocalOCR('windows')
    until=time.monotonic()+180
    while not stopped() and time.monotonic()<until:
        current=frame(source)
        scene,_,words=identify(ocr,current)
        if scene=='unknown' and not blocked(words) and small(current).std()>=5:
            break
        closing.wait(.35)
    else:
        raise Pause('等待进入游玩画面已停止')
    with Controller(source,emergency,LATCH,stopped) as controller:
        stop=lambda: (stopped() or closing.is_set() or controller.stopped() or
                      not source.focused() or not source.valid() or source.closed.is_set())
        uid=select(mode)
        with connect(uid,stop) as (journal,server):
            worker=threading.Thread(target=speech_worker,args=(work,stop,settings,emit,output),daemon=True)
            worker.start()
            try:
                run_loop(source,controller,journal,server,ocr,stop,emit,settings,work)
            finally:
                closing.set()
                try:
                    controller.neutral()
                    journal.save(pending=journal.data.get('pending') or '恢复时重新观察')
                finally:
                    worker.join()


def run_loop(source,controller,journal,server,ocr,stop,emit,settings,work):
    from .player_cost import Meter
    meter=getattr(server,'meter',None) or Meter(emit)
    nav=Navigator(source,controller,stop,emit,ocr_factory=LocalOCR)
    nav.prompt_folder=journal.mem.path.parent/'prompts'
    try:
        return _loop(source,controller,journal,server,ocr,stop,emit,settings,work,nav,meter)
    finally:
        try:
            nav.halt()
            finish_steering(nav,meter)
            if nav.result and nav.result['id'].startswith('nav-') and nav.result['id'][4:].isdigit():
                turn=int(nav.result['id'][4:])
                if turn in meter.pending:
                    meter.moving+=nav.result.get('moving_ms',0)/1000
                    meter.finish(turn,nav.result['xinput_read'],nav.result.get('moving',0)>=3,
                                 'stopped_'+nav.result['reason'])
        finally:
            meter.close()


def finish_steering(nav,meter):
    for n,prior in nav.steer_results.items():
        meter.finish(n,True,nav.result.get('moving',0)-prior>=2,'steering_feedback')
    for n,row in list(meter.pending.items()):
        if row.get('steering'):
            meter.finish(n,False,False,'steering_cancelled')


def _loop(source,controller,journal,server,ocr,stop,emit,settings,work,nav,meter):
    from .decision_events import Gate, Observation, similar
    from .player_request import decide,ROI
    from .formal_actions import PULSES
    target=plain(journal.mem.path.parent/'current.png')
    skills=Skills(target.parent/'spatial',nav,emit)
    calibration=getattr(nav,'calibration',None)
    began=time.monotonic()
    last_voice=began-100
    bank={}
    candidate=None
    blocked_since=None
    last_card=''
    last_observation=-1e6
    spoken=[]
    gate=Gate()
    driving_turn=None
    issued=False
    pending=None
    def health():
        return dict(foreground=source.focused(),controller=controller.engine.reason,
                    permission=controller.valid(),connected=controller.read(controller.slot)[0]==0,
                    navigation=nav.active(),last_input=controller.engine.last_command,
                    last_failure=gate.failure,repeat=gate.repeat)
    def collect():
        nonlocal issued,driving_turn
        if nav.worker:
            nav.halt()
            finish_steering(nav,meter)
            result=nav.result
            n,plan=driving_turn
            issued=result['xinput_read']
            progress=skills.finish(plan,result)
            progress=progress or (result['action']!='LOOK' and result.get('moving',0)>=3
                                  and result.get('moving_ms',0)>=450
                                  and result['reason'] in ('expired','interrupted','dialogue','prompt'))
            meter.moving+=result.get('moving_ms',0)/1000
            if n is not None:
                meter.finish(n,issued,progress,result['reason'])
            gate.record(plan,issued,progress,result['reason'])
            if result['reason']=='dialogue':
                # Someone is speaking. Waiting for that is not a failed action.
                gate.misses=0
            driving_turn=None
            journal.save(feedback=result,actions=journal.data['actions'] | {result['id']:'unconfirmed'},
                         pending='根据新画面判断实际位移与剩余路线')
            if result['reason']=='xinput_unconfirmed':
                raise Pause('导航输出未通过手柄回读，已停止输入')
    def launch(plan,current,turn):
        nonlocal driving_turn
        uid=str(turn) if turn is not None else f"local-{journal.data['turn']}-{current.number}"
        journal.begin_action('nav-'+uid,pending='局部导航中，恢复时先重新观察')
        driving_turn=(turn,plan)
        skills.start(plan,current,uid,bank)

    while not stop():
        if nav.worker and not nav.active():
            collect()
        meter.display()
        current=frame(source)
        now=time.monotonic()
        if now-last_observation>=3:
            emit(event='observation',frame=current.number,turn=journal.data['turn'])
            last_observation=now
        scene,words=observe_frame(ocr,current)
        if calibration and (scene=='blocked' or journal.data['turn']>=calibration['cap']):
            if scene=='blocked' or not nav.active():
                collect()
                emit(event='route_budget_reached' if scene!='blocked' else 'blocked',
                     requests=journal.data['turn'])
                break
            time.sleep(.05)
            continue
        if scene=='blocked':
            collect()
            skills.cancel()
            skills.map.after_cut=True
            controller.neutral()
            if blocked_since is None:
                blocked_since=now
            if now-blocked_since>=60:
                raise Pause('画面持续不允许输入')
            time.sleep(.2)
            continue
        blocked_since=None
        if stop():
            break
        card=tutorial(ocr,current)
        kind=nav.tutorials.update(card)
        benign=nav.tutorials.benign(card)
        shown={} if benign or kind=='unclear' and not nav.tutorials.texts() else nav.tutorials.shown(card)
        if casual(shown):
            # Something nearby can be used. The player sees it in the next view, walking goes on.
            shown={}
        obs=Observation.from_frame(current,words,shown,nav.revision)
        if pending:
            turn,prior,issued,why=pending
            changed,actor,new_text,hint=obs.compare(gate.last)
            progress=bool(issued and (changed or new_text or hint or
                          (prior['action']=='LOOK' and actor)))
            meter.finish(turn,issued,progress,why)
            gate.record(prior,issued,progress,why)
            pending=None
        event_id=last_card if kind=='unclear' else nav.tutorials.key(card)
        if calibration:
            if obs.urgent:
                collect()
                raise Pause('校准遇到限时决策，停止输入')
            if kind=='immediate':
                # Stick-only calibration never presses RT or completes the objective.
                nav.tutorials.seen.add(event_id)
                benign=True
                obs.hint=''
        if event_id!=last_card or kind=='immediate':
            if card and not benign and kind in ('new','immediate'):
                collect()
                skills.cancel()
            emit(event='tutorial_change',card=card,identity=event_id,classification=kind)
            last_card=event_id
            if (not calibration and kind=='immediate' and not obs.urgent and not journal.data.get('unresolved')
                    and skills.read(card,source,controller,ocr,journal,stop)):
                gate=Gate()
                issued=True
                continue
        route=gate.route(obs,now,driving=nav.active(),feedback=issued)
        if skills.retry and route and (route[0] in ('urgent','tutorial','new_text','prompt_change','action_feedback')
                                        or (route[0]=='scene' and not skills.map.events[-1]['recovery'])):
            skills.cancel()
        if not nav.worker and skills.retry and not journal.data.get('unresolved'):
            guard(server.meta['quota'])
            follow=skills.fallback(current,words,card)
            if follow and not stop() and controller.valid():
                launch(follow,current,None)
                continue
        if nav.active() and benign and not obs.urgent and gate.last is not None:
            # OCR fluctuations inside a known objective card cannot preempt a live lease.
            if not obs.compare(gate.last)[0]:
                time.sleep(.06)
                continue
        if route is None:
            time.sleep(.10)
            continue
        reason,mode=route
        if reason in ('executor_review','fault'):
            collect()
            controller.neutral()
            diag=health()
            emit(event='executor_check',misses=gate.misses,**diag)
            if reason=='fault' or not all(diag[k] for k in ('permission','connected','foreground')):
                journal.save(pending='执行器无进展，已停止重复请求，恢复时请重新观察')
                raise Pause('连续两轮无有效进展，已停止请求并释放输入')
        if reason in ('urgent','tutorial'):
            collect()
            skills.cancel()
        if calibration and mode=='crop':
            mode='full'
        if nav.active() and reason!='urgent' and nav.deadline-time.perf_counter()>5.8:
            time.sleep(.08)
            continue
        checkpoint=journal.restore_view()
        if gate.last is not None:
            checkpoint.pop('recent',None)
        view=dict(options=ACTIONS,text=words[:350],checkpoint=checkpoint,reason=reason,
                  image=mode,verified_mechanical=list(bank),tutorial=card,
                  pending_confirmation=bool(journal.data.get('unresolved')))
        view['spatial']=skills.map.summary()
        view['tutorial_status']=kind
        if calibration:
            view.update(options=['EXPLORE','APPROACH','WALK','LOOK','WAIT','OBSERVE','STOP'],
                        task='只用摇杆寻找房间出口，观察可通行地面及遮挡，按证据列出候选。'
                             '禁止互动和剧情操作。确认跨区时 STOP 并给出证据。',previous=calibration['prior'])
            name=f"observe-{journal.data['turn']+1:02}.jpg"
            cv2.imwrite(str(nav.folder/name),cv2.resize(current.image,(1152,648)))
            emit(event='route_view',turn=journal.data['turn']+1,frame=current.number,file=name,text=words[:250])
        if right_stick(card,words) or nav.tutorials.interact_near():
            # The right stick would use the object, so turning the view is not offered.
            view['options']=[a for a in view['options'] if a!='LOOK']
        if mode=='crop':
            view['roi']=ROI
        if reason=='executor_review':
            view['review']=diag
            view['task']='画面稳定，根据上次观察和失败原因，重新规划可逆探索。禁止交互和选择。'
        if nav.history or nav.active():
            context=nav.context()
            context['attempts']=context['attempts'][-2:]
            view['navigation']=context
        gate.mark(obs,now)
        issued=False
        journal.save(pending='等待本轮决策，未提交新动作')
        d,lag=decide(server,view,reason,mode,target,current,journal,meter,source,stop,ocr,nav,emit)
        if stop():
            break
        turn=journal.data['turn']
        if d is None:
            collect()
            skills.cancel()
            continue
        if calibration:
            emit(event='route_plan',turn=turn,plan=d,seconds=lag)
            if d['action']=='STOP' or d['scene']!='explore' or d['action'] not in view['options'] or d['button']!='NONE':
                collect()
                meter.finish(turn,False,None,'calibration_stop')
                emit(event='exit_claim' if d['action']=='STOP' else 'calibration_stop',turn=turn,evidence=d['memory'])
                break
            d=dict(d,armed='NONE')
        emit(game=d['scene'],turn=turn,frame=current.number,confidence=d['confidence'],
             button=d['button'],direction=d['direction'],box=d['box'],
             quota=server.meta['quota'],elapsed=int(time.monotonic()-began),
             goal=d['goal'],decision=d['memory'],latency=lag,status='玩家决策 · '+d['action'])
        driving=(d['action'] in NAV and d['scene']=='explore' and d['confidence']>=.70
                 and (d['direction'] in DIRECTIONS or d['action']=='APPROACH' and d['box'])
                 and (d['action']!='APPROACH' or bool(d['box'])) and mode!='crop'
                 and not journal.data.get('unresolved'))
        if d['armed'] not in ('NONE',*bank,candidate[1] if candidate else 'NONE'):
            # No verified icon exists for this key, so it could never fire.
            d=dict(d,armed='NONE')
        if d['action']=='MOVE' and d['scene']=='explore' and d['armed']=='NONE':
            # A short nudge ends before the first step. Use the watched walk instead.
            d=dict(d,action='WALK')
            driving=driving or (d['confidence']>=.70 and d['direction'] in DIRECTIONS
                                and mode!='crop' and not journal.data.get('unresolved'))
        if nav.worker:
            # Walking changes the view by itself. Only a cut or an alert makes it a new place.
            broken=nav.alert or nav.revision!=obs.camera
            moved=delta(current,frame(source))>16
            changed=broken or moved and not nav.healthy()
            simple=(d['action']!='APPROACH' and not d.get('candidates') and not driving_turn[1].get('target')
                    and d.get('skill','AUTO') in ('AUTO','Walk','ExploreRoom'))
            # An old view cannot place a target precisely, but its direction still applies.
            if (nav.active() and not changed and driving and (simple or moved)
                    and d['direction'] in DIRECTIONS and not obs.urgent and compatible(d,mode)
                    and nav.phase=='walk' and nav.deadline-time.perf_counter()>.12):
                if turn in meter.pending:
                    meter.pending[turn]['steering']=True
                nav.renew(turn,d['direction'],current)
                emit(event='steering_update',turn=turn,direction=d['direction'],latency=lag)
                continue
            collect()
            skills.cancel()
            if changed or nav.alert or nav.result['reason'] in ('cut','recovery_scan','target_lost','lost_features'):
                meter.finish(turn,False,False,'superseded_by_navigation')
                emit(event='navigation_reobserve',turn=turn,latency=lag)
                continue
        if ((mode=='json' and d['action'] in PULSES) or
                (mode=='crop' and d['action'] not in ('WAIT','OBSERVE','INTERACT','GESTURE'))):
            pending=(turn,d,False,'insufficient_visual_evidence')
            continue
        journal.remember(d)
        feedback=journal.data.get('feedback',{})
        hint=journal.data.get('last_hint')
        hint_present=repeated(current,hint)
        if hint and not hint_present:
            journal.save(last_hint=None)
        if (mode=='full' and d['prior']=='confirmed' and feedback.get('xinput_read') and
                feedback.get('change',0)>.15 and not feedback.get('visual_confirmed') and
                not hint_present and d['confidence']>=.85):
            ident=feedback['id']
            gate.misses=0
            journal.save(actions=journal.data['actions'] | {ident:'confirmed'},
                         feedback=feedback | dict(visual_confirmed=True,verified_by='player'),
                         unresolved=None,pending='')
            if candidate and candidate[0]==ident:
                _,key,box,icon=candidate
                bank[key]=(box,icon)
                candidate=None
        if (d['action']=='STOP' and d['category']=='chapter' and d['confidence']>=.9
                and any(text in d['memory'] for text in ('全剧结束','全剧终','最终演职员表'))):
            journal.save(pending='玩家报告全剧结束')
            meter.finish(turn,False,None,'ending')
            emit(event='ending',evidence=d['memory'])
            break

        if d['action']=='STOP':
            controller.neutral()
            pending=(turn,d,False,'non_final_stop')
            continue
        if (journal.data.get('unresolved') and not hint_present and feedback.get('xinput_read')
                and feedback.get('change',0)>10 and d['scene']=='explore'
                and d['action'] in ('MOVE','WALK','LOOK','APPROACH') and d['confidence']>=.80):
            journal.save(unresolved=None,pending='界面已变化，保留未知结果，禁止回放旧操作')
        if journal.data.get('unresolved'):
            controller.neutral()

            journal.save(pending='复核上次操作结果，避免重复选择')
            pending=(turn,d,False,'unresolved')
            continue
        now=time.monotonic()
        skills.observe(current,d,mode)
        if (d['commentary'] and settings()[0] and now-last_voice>=settings()[2]
                and not gate.misses and (not driving or nav.history)
                and (not nav.history or nav.history[-1].get('moving',0)>1)
                and not any(similar(d['commentary'],s) for s in spoken)
                and d['scene']=='explore' and work.empty() and delta(current,frame(source))<13):
            work.put_nowait((d['commentary'],now+18,lambda ref=small(current), valid=stop:
                             not valid() and source.latest is not None and
                             cv2.absdiff(ref,small(source.latest)).mean()<15))
            last_voice=now
            spoken=(spoken+[d['commentary']])[-8:]
        if compatible(d,mode) and not obs.urgent and not journal.data.get('unresolved'):
            plan=skills.compile(d,mode)
            if plan:
                launch(plan,current,turn)
                continue
            if d['action'] in MOTION:
                emit(event='skill_reject',reason='no_supported_target_or_safe_probe',turn=turn)
                pending=(turn,d,False,'navigation_not_authorized')
                continue
        if obs.urgent and d['action'] in (*MOTION,'MOVE'):
            pending=(turn,d,False,'urgent_no_navigation')
            continue
        if d['action'] in NAV and not driving:
            pending=(turn,d,False,'navigation_not_authorized')
            continue
        if d['action']=='EXPLORE':
            d=dict(d,action='WALK')
        try:
            why=execute(d,current,source,controller,journal,stop,ocr,bank,emit,book=nav.tutorials)
        except RuntimeError as exc:
            if str(exc) not in ('stale or unauthorized action','invalid_hint','QTE expired') or stop():
                raise
            controller.neutral()
            why=str(exc)
        acted=d['action'] in ACTIVE and not why
        pending=(turn,d,acted,why or ('await_feedback' if acted else d['action']))
        if acted and d['action']=='QTE':
            try:
                safe_template(current.image,d['box'])
                candidate=(journal.data['feedback']['id'],d['button'],d['box'],
                           chip(current,d['box']).copy())
            except ValueError:
                candidate=None
        if why:
            journal.save(pending=why)
            emit(status=why)
        time.sleep(.12)


class Panel:
    def __init__(self, root, phase9):
        self.root,self.phase9=root,phase9
        self.data=queue.SimpleQueue()
        self.cancel=threading.Event()
        self.busy=None
        self.running=False
        self.latch = LATCH.exists()
        self.settings=(True,.35,30)
        self.preflight_ok=False
        self.began=None
        self.gpu=[]
        self.telemetry_stop=threading.Event()
        root.title('Detroit AI · 正式游玩控制台')
        root.geometry('820x675')
        root.option_add('*Font',('Microsoft YaHei UI',10))
        body=ttk.Frame(root,padding=24)
        body.pack(fill='both',expand=True)
        ttk.Label(body,text='自主游玩控制台',font=('Microsoft YaHei UI',18,'bold')).pack(anchor='w')
        self.values={}
        for key,label,initial in (
            ('readiness','就绪检查','正在查询'),('status','运行状态','准备模式' if not phase9 else '待机'),
            ('quota','额度窗口','正在查询'),('game','游戏状态','等待识别'),('goal','当前目标',''),
            ('decision','最近决策',''),('elapsed','运行时长','00:00:00'),('resource','系统资源',''),
            ('cost','玩家用量','等待请求'),('efficiency','行动反馈','等待观察'),
            ('record','本地录像','手动控制')):
            row=ttk.Frame(body)
            row.pack(fill='x',pady=4)
            ttk.Label(row,text=label,width=12).pack(side='left')
            var=self.values[key]=tk.StringVar(value=initial)
            ttk.Label(row,textvariable=var,wraplength=560).pack(side='left')
        audio=ttk.Frame(body)
        audio.pack(fill='x',pady=14)
        self.voice=tk.BooleanVar(value=True)
        self.record_confirmed=tk.BooleanVar(value=False)
        self.gain=tk.DoubleVar(value=.35)
        self.rate=tk.IntVar(value=30)
        ttk.Checkbutton(audio,text='Vivian 语音',variable=self.voice).pack(side='left')
        ttk.Label(audio,text='音量').pack(side='left',padx=(18,4))
        ttk.Scale(audio,variable=self.gain,from_=0,to=1,length=130).pack(side='left')
        ttk.Label(audio,text='间隔（秒）').pack(side='left',padx=(18,4))
        ttk.Spinbox(audio,from_=15,to=90,textvariable=self.rate,width=6,state='readonly').pack(side='left')
        ttk.Checkbutton(body,text='我已开始录像，可以播放首次开场白',
                        variable=self.record_confirmed).pack(anchor='w',pady=(0,8))
        self.start_buttons={}
        row=ttk.Frame(body)
        row.pack(fill='x')
        for text,op in (('正式开始首次体验','first'),('恢复上次自主游玩','resume')):
            button=ttk.Button(row,text=text,command=lambda mode=op:self.start(mode),state='disabled')
            button.pack(side='left',padx=3)
            self.start_buttons[op]=button
        for text,cb in (('暂停自主游玩',self.pause),('紧急停止 F12',self.estop),('重新检查',self.check)):
            ttk.Button(row,text=text,command=cb).pack(side='left',padx=3)
        root.protocol('WM_DELETE_WINDOW',self.close)
        root.bind('<F12>',lambda _:self.estop())
        self.check()
        self.tick()

    def emit(self,**data):
        self.data.put(data)

    def check(self):
        if self.busy and self.busy.is_alive():
            return
        self.preflight_ok=False
        self.cancel.clear()
        def work():
            try:
                backup_check()
                counts=memory_counts()
                self.emit(readiness=f'备份核验通过 · 正式记忆 {sum(counts)} 行 · B3 等待第九阶段' if not self.phase9
                          else f'备份核验通过 · 正式记忆 {sum(counts)} 行')
            except Exception as exc:
                self.emit(readiness='检查待处理 · '+str(exc)[:90])
                return
            try:
                source=Source()
                self.emit(game='游戏窗口已核验' if source.focused() else '游戏窗口在后台，暂停状态未知')
            except (psutil.Error,RuntimeError):
                self.emit(game='未检测到游戏窗口')
            try:
                from controller.resident_client import require_ready
                require_ready()
                quota,low=quota_status(self.cancel.is_set)
                self.emit(quota=quota)
                guard(quota)
                self.preflight_ok=low
            except Exception as exc:
                self.emit(status='等待额度或连接 · '+str(exc)[:70])
        self.busy=threading.Thread(target=work,daemon=True)
        self.busy.start()

    def start(self,mode):
        if not self.phase9 or self.latch or not self.preflight_ok or self.busy.is_alive():
            return
        self.cancel.clear()
        self.running=True
        self.began=time.monotonic()
        self.telemetry_stop.clear()
        self.telemetry=threading.Thread(target=monitor,args=(self.telemetry_stop,self.gpu),daemon=True)
        self.telemetry.start()
        self.values['status'].set('正在准备正式游玩')
        opening_confirmed=self.record_confirmed.get()
        self.record_confirmed.set(False)
        def work():
            try:
                from .formal_handoff import run,logged_run
                if mode=='first' and not opening_confirmed:
                    raise Pause('首次正式开播需要录像确认')
                with logged_run(self.emit) as emit:
                    run(mode,lambda:self.cancel.is_set() or self.latch,emit,lambda:self.settings)
            except Exception as exc:
                self.emit(status='已停止游玩 · '+str(exc)[:100])
            finally:
                self.telemetry_stop.set()
                self.telemetry.join(3)
                self.running=False
                self.emit(game='输入已停止，游戏暂停未确认')
        self.busy=threading.Thread(target=work,daemon=True)
        self.busy.start()

    def pause(self):
        self.cancel.set()
        self.values['status'].set('已请求停止自主游玩，游戏暂停需查看画面')

    def estop(self):
        if not self.latch:
            LATCH.parent.mkdir(parents=True,exist_ok=True)
            LATCH.touch()
        self.latch=True
        self.pause()
        self.values['status'].set('急停锁定')

    def close(self):
        self.cancel.set()
        if self.busy and self.busy.is_alive():
            self.root.after(100,self.close)
        else:
            self.root.destroy()

    def tick(self):
        if emergency() and not self.latch:
            self.estop()
        self.settings=(self.voice.get(),self.gain.get(),self.rate.get())
        while not self.data.empty():
            for k,v in self.data.get().items():
                if k=='quota':
                    credits=v.get('credits_available')
                    try:
                        v=' · '.join(f"{v[k]['windowDurationMins']} 分钟剩余 {remaining(v[k]):g}%"
                                     for k in ('primary','secondary') if v.get(k)
                                     and v[k].get('windowDurationMins') is not None) or '未知'
                    except Pause:
                        v='额度数据异常，已停止'
                    if credits is not None:
                        v+=' · '+('账号有额外用量积分' if credits else '账号无额外用量积分')
                if k=='elapsed':
                    v=str(timedelta(seconds=v))
                if k in self.values:
                    self.values[k].set(v)
        try:
            active=session_id() if self.phase9 else None
            valid_session=True
        except (OSError,ValueError,KeyError):
            active=None
            valid_session=False
            self.values['readiness'].set('正式会话索引损坏，需人工检查')
        for mode,button in self.start_buttons.items():
            allowed=(valid_session and self.phase9 and self.preflight_ok and not self.latch and not self.busy.is_alive()
                     and bool(active)==(mode=='resume'))
            button.configure(state='normal' if allowed else 'disabled')
        if self.running and self.began is not None:
            self.values['elapsed'].set(str(timedelta(seconds=int(time.monotonic()-self.began))))
        gpu = f' · GPU {self.gpu[-1][0]}% · 显存 {self.gpu[-1][1]} MiB' if self.running and self.gpu else ''
        self.values['resource'].set(f'CPU {psutil.cpu_percent():.0f}% · 可用内存 {psutil.virtual_memory().available/2**20:.0f} MiB'+gpu)
        self.root.after(500,self.tick)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--phase9',action='store_true')
    args=parser.parse_args()
    root=tk.Tk()
    Panel(root,args.phase9)
    root.mainloop()


if __name__=='__main__':
    main()
