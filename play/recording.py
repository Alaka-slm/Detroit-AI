"""Isolated OBS recording, direct window capture, and lossless remux."""
from base64 import b64decode, b64encode
import configparser
from contextlib import suppress
from datetime import datetime
import hashlib
import json
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import threading
import time
import wave
from uuid import uuid4

import imageio_ffmpeg
import websocket
from adapt.saves import PRIVATE, plain
from play.ownership import bind

ROOT = PRIVATE/'recording'
PORTABLE = ROOT/'obs'
INSTALLED = Path(r'C:\Program Files\obs-studio')
PROFILE = 'DetroitRecording'
MANUAL_PROFILE = 'DetroitManual'
SCENE = 'Detroit Window'
EXE = PORTABLE/'bin/64bit/obs64.exe'
WINDOW = 'Detroit only'
VOICE = 'Vivian'
EFFECT = 'Original test effects'
GAME_AUDIO = 'Detroit effects and dialogue'
TRACKS = ('混合','游戏','Vivian')
OPENING = ROOT/'vivian-opening.wav'
MIN_FREE = 8*2**30
NVIDIA = 'obs_nvenc_h264_tex'


def ini(path, sections):
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.optionxform = str
    cfg.read_dict(sections)
    with path.open('w',encoding='utf8') as stream:
        cfg.write(stream,space_around_delimiters=False)


def prepare(folder,port,password,split_minutes,*,preview=False):
    if not EXE.is_file():
        for name in ('bin','core','data','obs-plugins'):
            shutil.copytree(INSTALLED/name,PORTABLE/name,dirs_exist_ok=True,
                            ignore=shutil.ignore_patterns('*.pdb','*.dSYM'))
    root=PORTABLE/'config/obs-studio'
    name=MANUAL_PROFILE if preview else PROFILE
    profile=root/'basic/profiles'/name
    profile.mkdir(parents=True,exist_ok=True)
    scenes=root/'basic/scenes'
    scenes.mkdir(exist_ok=True)
    ws=root/'plugin_config/obs-websocket'
    ws.mkdir(parents=True,exist_ok=True)
    (ws/'config.json').write_text(json.dumps(dict(server_enabled=True,server_port=port,
                                                auth_required=True,server_password=password,
                                                alerts_enabled=False)),encoding='utf8')
    ini(root/'user.ini',{'General':{'FirstRun':'true'},'Basic':{'Profile':name,'ProfileDir':name,
        'SceneCollection':name,'SceneCollectionFile':name},
        'BasicWindow':{'PreviewEnabled':str(preview).lower(),'WarnBeforeStartingStream':'true'}})
    existing=preview and (scenes/(name+'.json')).exists() and (profile/'basic.ini').exists()
    if existing:
        return name
    ini(profile/'basic.ini',{'General':{'Name':name},
        'Video':{'BaseCX':1920,'BaseCY':1080,'OutputCX':1920,'OutputCY':1080,'FPSType':0,
                 'FPSCommon':30,'ColorFormat':'NV12','ColorSpace':'709','ColorRange':'Partial'},
        'Audio':{'SampleRate':48000,'ChannelSetup':'Stereo'},
        'Output':{'Mode':'Advanced','FilenameFormatting':'%CCYY-%MM-%DD_%hh-%mm-%ss',
                  'OverwriteIfExists':'false','AutoRemux':'false'},
        'AdvOut':{'RecType':'Standard','RecFormat2':'mkv','RecFilePath':folder.as_posix(),
                  'RecEncoder':NVIDIA,'RecAudioEncoder':'ffmpeg_aac','RecTracks':7,
                  'Track1Bitrate':192,'Track2Bitrate':192,'Track3Bitrate':192,
                  'Track1Name':TRACKS[0],'Track2Name':TRACKS[1],'Track3Name':TRACKS[2],
                  'RecSplitFile':'true','RecSplitFileType':'Time','RecSplitFileTime':split_minutes}})
    (profile/'recordEncoder.json').write_text(json.dumps(dict(rate_control='CQP',cqp=22,
        keyint_sec=2,preset='p4',tune='hq',multipass='disabled',profile='high',
        lookahead=False,psycho_aq=False,adaptive_quantization=False,bf=2)),encoding='utf8')
    (scenes/(name+'.json')).write_text(json.dumps(dict(name=name,
        current_scene=SCENE,current_program_scene=SCENE,
        sources=[dict(name=SCENE,id='scene',versioned_id='scene',settings={'items':[]})])),
        encoding='utf8')
    return name


class OBS:
    def __init__(self,port,password):
        self.ws=websocket.create_connection(f'ws://127.0.0.1:{port}',timeout=3,
                                           subprotocols=['obswebsocket.json'])
        try:
            hello=json.loads(self.ws.recv())
            if hello.get('op')!=0 or 'authentication' not in hello['d']:
                raise RuntimeError('OBS authentication required')
            auth=hello['d']['authentication']
            secret=b64encode(hashlib.sha256((password+auth['salt']).encode()).digest())
            answer=b64encode(hashlib.sha256(secret+auth['challenge'].encode()).digest()).decode()
            self.ws.send(json.dumps(dict(op=1,d=dict(rpcVersion=1,authentication=answer,eventSubscriptions=0))))
            if json.loads(self.ws.recv())['op']!=2:
                raise RuntimeError('OBS identification failed')
        except BaseException:
            self.ws.close()
            raise
        self.lock=threading.Lock()

    def call(self,method,**data):
        key=uuid4().hex
        with self.lock:
            self.ws.send(json.dumps(dict(op=6,d=dict(requestType=method,requestId=key,requestData=data))))
            while True:
                msg=json.loads(self.ws.recv())
                if msg['op']!=7 or msg['d']['requestId']!=key:
                    continue
                row=msg['d']
                if not row['requestStatus']['result']:
                    raise RuntimeError(method+' '+str(row['requestStatus'].get('comment','failed')))
                return row.get('responseData',{})

    def source(self,name,kind,settings,tracks=None,db=None):
        result=self.call('CreateInput',sceneName=SCENE,inputName=name,inputKind=kind,
                         inputSettings=settings,sceneItemEnabled=True)
        if tracks:
            self.call('SetInputAudioTracks',inputName=name,inputAudioTracks={str(i):i in tracks for i in range(1,7)})
            self.call('SetInputAudioMonitorType',inputName=name,monitorType='OBS_MONITORING_TYPE_NONE')
            self.call('SetInputVolume',inputName=name,inputVolumeDb=db)
        return result

    def media(self,name,path,tracks,db):
        self.source(name,'ffmpeg_source',dict(is_local_file=True,local_file=str(plain(path)),
                    restart_on_activate=False,close_when_inactive=False),tracks,db)
        self.call('TriggerMediaInputAction',inputName=name,mediaAction='OBS_WEBSOCKET_MEDIA_INPUT_ACTION_STOP')


def ffmpeg(*args,**kwargs):
    return subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-nostdin',*map(str,args)],
                          creationflags=subprocess.CREATE_NO_WINDOW,**kwargs)


def remux(folder):
    result=[]
    for index,mkv in enumerate(sorted(folder.glob('*.mkv')),1):
        target=folder/f'{folder.name}_{index:03}.mp4'
        if target.exists():
            raise FileExistsError(target)
        temporary=target.with_name(target.stem+'.partial.mp4')
        ffmpeg('-n','-loglevel','error','-i',mkv,'-map','0:v:0','-map','0:a','-c','copy',
               *(arg for i,title in enumerate(TRACKS) for arg in (f'-metadata:s:a:{i}',f'handler_name={title}')),
               '-movflags','+faststart',temporary,check=True,timeout=180)
        temporary.rename(target)
        result.append(target)
    return result


class Recording:
    def __init__(self,mode='formal',*,split_minutes=30):
        self.mode=mode
        if split_minutes!=30 and not (mode=='menu-test' and split_minutes==1):
            raise ValueError('split duration')
        self.split_minutes=split_minutes
        self.folder=plain(ROOT/'videos'/(datetime.now().astimezone().strftime('%Y-%m-%d_%H-%M-%S-%f')+'_'+mode))
        self.folder.mkdir(parents=True,exist_ok=False)
        self.lock=plain(ROOT/'instance.lock')
        self.proc = self.obs = self.job = None
        self.started=False
        self.finished=[]
        self.vivian_output=None

    def __enter__(self):
        self.lock.touch(exist_ok=False)
        try:
            import psutil
            if any(str(p.info['exe'] or '').casefold()==str(EXE).casefold()
                   for p in psutil.process_iter(['exe'])):
                raise RuntimeError('项目 OBS 已经运行，请使用现有窗口')
            if shutil.disk_usage(self.folder).free<MIN_FREE:
                raise RuntimeError('磁盘空间不足')
            with socket.socket() as probe:
                probe.bind(('127.0.0.1',0))
                port=probe.getsockname()[1]
            password=secrets.token_urlsafe(32)
            name=prepare(self.folder,port,password,self.split_minutes,preview=self.mode=='manual')
            display=[] if self.mode=='manual' else ['--minimize-to-tray']
            self.proc=subprocess.Popen([str(EXE),'--portable','--multi',*display,'--disable-updater',
                '--disable-missing-files-check','--only-bundled-plugins','--profile',name,'--collection',name],
                cwd=EXE.parent,creationflags=subprocess.CREATE_NO_WINDOW)
            if self.mode!='manual':
                self.job=bind(self.proc)
            until=time.monotonic()+20
            while time.monotonic()<until:
                if self.proc.poll() is not None:
                    raise RuntimeError('OBS exited during startup')
                try:
                    self.obs=OBS(port,password)
                    break
                except (OSError,websocket.WebSocketException):
                    time.sleep(.25)
            if self.obs is None:
                raise RuntimeError('OBS WebSocket unavailable')
            while True:
                try:
                    profile=self.obs.call('GetProfileList')['currentProfileName']
                    break
                except RuntimeError as exc:
                    if 'OBS is not ready' not in str(exc) or time.monotonic()>=until:
                        raise
                    time.sleep(.25)
            if profile!=name:
                raise RuntimeError('unexpected recording profile')
            if self.obs.call('GetSceneList')['currentProgramSceneName']!=SCENE:
                raise RuntimeError('unexpected recording scene')
            if self.mode!='manual' and self.obs.call('GetInputList')['inputs']:
                raise RuntimeError('unexpected input sources')
            if any(self.obs.call('GetSpecialInputs').values()):
                raise RuntimeError('global audio inputs must be disabled')
            self.obs.call('SetRecordDirectory',recordDirectory=self.folder.as_posix())
            return self
        except BaseException:
            self.__exit__()
            raise

    def window(self, *, music_disabled=False, check_game_audio=False, require_foreground=True):
        from vision.capture import Source
        src=Source()
        if not src.valid() or (require_foreground and not src.focused()):
            raise RuntimeError('game not in foreground')
        existing={item['inputName']:item['inputKind'] for item in self.obs.call('GetInputList')['inputs']}
        if WINDOW not in existing:
            self.obs.source(WINDOW,'window_capture',dict(method=2,priority=0,cursor=False,capture_audio=False))
        elif existing[WINDOW]!='window_capture':
            raise RuntimeError('unexpected game capture source type')
        deadline=time.monotonic()+6
        while True:
            choices=self.obs.call('GetInputPropertiesListPropertyItems',inputName=WINDOW,
                                  propertyName='window')['propertyItems']
            match=[x['itemValue'] for x in choices if isinstance(x['itemValue'],str) and
                   x['itemValue'].endswith(':'+src.cls+':DetroitBecomeHuman.exe') and
                   x['itemValue'].split(':',1)[0]=='Detroit#3A Become Human']
            if match or time.monotonic()>=deadline:
                break
            time.sleep(.25)
        if len(match)!=1:
            raise RuntimeError('cannot resolve unique verified OBS window')
        self.obs.call('SetInputSettings',inputName=WINDOW,inputSettings={'window':match[0]},overlay=True)
        # Enable only after music-free game output has been reviewed in person.
        if music_disabled or check_game_audio:
            self.obs.source(GAME_AUDIO,'wasapi_process_output_capture',dict(window=match[0],priority=0),
                            (1,2),-9.)
            self.obs.call('SetInputMute',inputName=GAME_AUDIO,inputMuted=not music_disabled)
        self.game_audio=music_disabled
        self.game_audio_configured=music_disabled or check_game_audio

    def attach_vivian(self,output):
        from play.vivian_output import CLASS
        if not output.valid():
            raise RuntimeError('Vivian output process is not ready')
        self.obs.source(VOICE,'wasapi_process_output_capture',dict(priority=0),(1,3),-4.)
        items=self.obs.call('GetInputPropertiesListPropertyItems',inputName=VOICE,
                            propertyName='window')['propertyItems']
        targets=[x['itemValue'] for x in items if isinstance(x['itemValue'],str)
                 and x['itemValue'].startswith(output.title+':'+CLASS+':')]
        if len(targets)!=1:
            raise RuntimeError('OBS did not find the unique Vivian playback window')
        self.obs.call('SetInputSettings',inputName=VOICE,inputSettings={'window':targets[0]},overlay=True)
        self.vivian_output=output

    def start(self):
        items=self.obs.call('GetSceneItemList',sceneName=SCENE)['sceneItems']
        source_names={item['sourceName'] for item in items}
        permitted={WINDOW,GAME_AUDIO,VOICE,EFFECT} if self.mode=='menu-test' else {WINDOW,GAME_AUDIO,VOICE}
        if WINDOW not in source_names or source_names-permitted or any(self.obs.call('GetSpecialInputs').values()):
            raise RuntimeError('unexpected recording source')
        deadline=time.monotonic()+4
        while not self.preview_ok():
            if time.monotonic()>=deadline:
                raise RuntimeError('OBS 游戏预览为空')
            time.sleep(.2)
        self.obs.call('StartRecord')
        self.started=True
        deadline=time.monotonic()+8
        while not self.obs.call('GetRecordStatus')['outputActive']:
            if time.monotonic()>=deadline:
                raise RuntimeError('OBS 未确认启动编码')
            time.sleep(.1)
        self.health()

    def preview_ok(self):
        import cv2
        import numpy as np
        data=self.obs.call('GetSourceScreenshot',sourceName=SCENE,imageFormat='jpg',imageWidth=480)['imageData']
        image=cv2.imdecode(np.frombuffer(b64decode(data.split(',',1)[1]),dtype=np.uint8),cv2.IMREAD_COLOR)
        return bool(image is not None and image.std()>12)

    def health(self):
        disk=shutil.disk_usage(self.folder).free
        status=self.obs.call('GetRecordStatus')
        stats=self.obs.call('GetStats')
        if not status['outputActive'] or status['outputPaused'] or disk<MIN_FREE:
            raise RuntimeError('录像停止、暂停或空间不足')
        audio={}
        for name in ([VOICE] if self.vivian_output else []) + (
                [GAME_AUDIO] if getattr(self,'game_audio_configured',False) else []):
            audio[name]=self.obs.call('GetInputMute',inputName=name)['inputMuted']
        return dict(free=disk,audio_muted=audio) | status | stats

    def play_vivian(self,pcm,gain,cancelled):
        if not self.started or self.vivian_output is None or not self.vivian_output.valid():
            raise RuntimeError('recording or Vivian output is not ready')
        if self.game_audio:
            self.obs.call('SetInputVolume',inputName=GAME_AUDIO,inputVolumeDb=-13.)
        try:
            return self.vivian_output.play(pcm,gain,cancelled)
        finally:
            if self.game_audio:
                self.obs.call('SetInputVolume',inputName=GAME_AUDIO,inputVolumeDb=-9.)

    def opening(self, gain, cancelled):
        with wave.open(str(OPENING),'rb') as audio:
            if (audio.getframerate(),audio.getnchannels(),audio.getsampwidth())!=(24000,1,2):
                raise ValueError('invalid Vivian opening format')
            pcm=audio.readframes(audio.getnframes())
        if cancelled():
            return
        self.play_vivian(pcm,gain,cancelled)

    def __exit__(self,*_):
        if self.mode=='manual':
            if self.obs:
                self.obs.ws.close()
            self.lock.unlink(missing_ok=True)
            return
        try:
            if self.obs and self.started:
                if self.obs.call('GetRecordStatus')['outputActive']:
                    self.obs.call('StopRecord')
                    deadline=time.monotonic()+8
                    while self.obs.call('GetRecordStatus')['outputActive'] and time.monotonic()<deadline:
                        time.sleep(.1)
                    # Allow the current MKV cluster and index to reach disk before opening them.
                    time.sleep(1.2)
                self.finished=remux(self.folder)
        finally:
            if self.obs:
                self.obs.ws.close()
            if self.job:
                self.job.Close()
            if self.proc:
                with suppress(subprocess.TimeoutExpired):
                    self.proc.wait(timeout=5)
            self.lock.unlink(missing_ok=True)


def prepare_opening():
    """Render an independently drafted opening when the game and recorder are idle."""
    import psutil
    from adapt.saves import active
    from commentary.vivian import Resident, wav, LIVE_OPTIONS, LIVE_THREADS
    from commentary.speech import sentences
    if OPENING.is_file():
        return OPENING
    draft=ROOT/'opening-draft.json'
    if not draft.is_file():
        raise RuntimeError('需要先用独立玩家会话撰写开场白')
    if active()['game'] or (ROOT/'instance.lock').exists():
        raise RuntimeError('请在游戏与 OBS 录像任务关闭后预生成开场白')
    if psutil.virtual_memory().available<5800*2**20:
        raise MemoryError('准备 Vivian 开场白需要至少 5800 MiB 可用内存')
    row=json.loads(plain(draft).read_text(encoding='utf8'))
    if row['model']!='gpt-6.1-terra' or row['effort']!='low':
        raise ValueError('unexpected player model')
    chunks=[]
    lines=[]
    with Resident(LIVE_THREADS,options=LIVE_OPTIONS,gentle=True) as voice:
        for line in sentences(row['text']):
            speech,_=voice.generate(line)
            if chunks and (sum(map(len,chunks))+len(speech)+9600*len(chunks))>45*48000 and lines[-1].endswith(('。','！','？')):
                break
            chunks.append(speech)
            lines.append(line)
            if sum(map(len,chunks))>=36*48000 and line.endswith(('。','！','？')):
                break
    pcm=(b'\0'*(2*24000//5)).join(chunks)
    if not 30<=len(pcm)/48000<=45:
        raise RuntimeError(f'开场白实测 {len(pcm)/48000:.1f} 秒，需要调整稿件')
    tmp=OPENING.with_name('opening-'+uuid4().hex+'.wav')
    wav(tmp,pcm)
    tmp.rename(OPENING)
    OPENING.with_suffix('.txt').write_text(''.join(lines),encoding='utf8')
    return OPENING


def draft_opening():
    from .formal_state import PERSONA
    from .subscription import Server, MODEL, allocate
    dest=plain(ROOT/'opening-draft.json')
    if dest.is_file():
        return dest
    with Server(workspace=plain(ROOT/'empty-opening-player')) as server:
        server.start(PERSONA,('low',))
        view=dict(options=['OPENING'],task='撰写自然的中文直播开场白，总共约150到180个汉字。'
                  '用goal写前半、memory写后半，两段直接连读，commentary留空。'
                  '向观众打招呼，介绍自己是AI玩家，会亲自操控、自主做决定，说说期待。'
                  '只写未来的期待，不说任何已发生或未来剧情。')
        reply,elapsed=server.decide(view,time.perf_counter()+40,lambda *a,**k:None,
                                    reserve=lambda:allocate(ROOT/'opening-turns.sqlite3',cap=1))
        result=dict(model=MODEL,effort=server.effort,seconds=elapsed,
                    text=reply['goal']+reply['memory'])
        with dest.open('x',encoding='utf8') as stream:
            json.dump(result,stream,ensure_ascii=False,indent=2)
    return dest


if __name__=='__main__':
    import argparse
    args=argparse.ArgumentParser()
    args.add_argument('action',choices=['draft','opening'])
    print(draft_opening() if args.parse_args().action=='draft' else prepare_opening())
