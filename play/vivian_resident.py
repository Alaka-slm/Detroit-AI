"""One preloaded Vivian model shared by formal commentary and local probes."""
import argparse
from contextlib import contextmanager
import json
from multiprocessing.connection import Client, Listener
import re
import secrets
import threading
import time

import psutil
import win32api
import win32event

from adapt.saves import PRIVATE, plain
from commentary.vivian import LIVE_OPTIONS, LIVE_THREADS, Resident
from .formal_policy import resources
from .ownership import bind

DESCRIPTOR = PRIVATE/'recording'/'vivian-resident.json'
MUTEX = r'Local\DetroitAI-Vivian-Resident-v1'
EMERGENCY_MIB = 850
SHORT_TOKENS = 86


def warm_budget(free_mib, cpu, measured_headroom=0):
    """Reserve observed growth plus headroom for other active applications."""
    if cpu >= 78 or free_mib < EMERGENCY_MIB + max(200, measured_headroom + 128):
        return 0
    return SHORT_TOKENS if free_mib < 3000 else 160


def short_line(text):
    from commentary.speech import sentences
    first=next(sentences(text), '')
    if len(first)<=24:
        return first
    clause=re.split(r'[，、,：；]',first,maxsplit=1)[0].strip()
    return clause+'。' if 4<=len(clause)<24 else ''


def measured_speech(voice, line, tokens):
    process=psutil.Process(voice.p.pid)
    start_free=psutil.virtual_memory().available/2**20
    start_rss=process.memory_info().rss/2**20
    samples=[(start_free,start_rss)]
    done=threading.Event()
    def sample():
        while not done.wait(.05):
            try:
                samples.append((psutil.virtual_memory().available/2**20,process.memory_info().rss/2**20))
            except psutil.Error:
                return
    monitor=threading.Thread(target=sample,daemon=True)
    monitor.start()
    try:
        pcm,stats=voice.generate(line,max_tokens=tokens)
    finally:
        done.set()
        monitor.join()
    minimum=min(free for free,_ in samples)
    return pcm,dict(seconds=round(stats['elapsed'],2),audio=stats['audio'],
                    before_mib=round(start_free),low_mib=round(minimum),
                    system_drop_mib=round(start_free-minimum),
                    rss_growth_mib=round(max(rss for _,rss in samples)-start_rss))


@contextmanager
def own_model():
    handle = win32event.CreateMutex(None, False, MUTEX)
    acquired = False
    try:
        acquired = win32event.WaitForSingleObject(handle, 0) in (0, 128)
        if not acquired:
            raise RuntimeError('已有 Vivian 合成进程')
        yield
    finally:
        if acquired:
            win32event.ReleaseMutex(handle)
        win32api.CloseHandle(handle)


def identity(row):
    try:
        return psutil.Process(row['owner']).create_time() == row['created']
    except psutil.NoSuchProcess:
        return False


class SharedVoice:
    def __init__(self, row):
        self.row = row

    @classmethod
    def discover(cls):
        path = plain(DESCRIPTOR)
        if not path.is_file():
            return None
        row = json.loads(path.read_text(encoding='utf8'))
        return cls(row) if identity(row) else None

    def request(self, op, **data):
        row=self.row
        if not identity(row):
            raise RuntimeError('Vivian 常驻进程已退出')
        with Client(row['pipe'], family='AF_PIPE', authkey=bytes.fromhex(row['key'])) as conn:
            conn.send_bytes(json.dumps(dict(op=op, **data),ensure_ascii=False).encode())
            if not conn.poll(72):
                raise TimeoutError('Vivian 常驻响应超时')
            meta=json.loads(conn.recv_bytes(4096))
            if 'error' in meta:
                raise RuntimeError(meta['error'])
            return (conn.recv_bytes(48000*60),meta) if op=='speak' else meta

    def generate(self, text, *, max_tokens=160):
        return self.request('speak',text=text,max_tokens=max_tokens)


def serve(warm_text):
    with own_model():
        free=psutil.virtual_memory().available/2**20
        if not resources(free,psutil.cpu_percent()).dynamic_voice:
            raise MemoryError(f'Vivian 冷启动保护，可用内存 {free:.0f} MiB')
        proc=psutil.Process()
        key=secrets.token_bytes(32)
        pipe=r'\\.\pipe\DetroitVivian-'+secrets.token_hex(16)
        path=plain(DESCRIPTOR)
        tmp=path.with_suffix('.pending')
        with Resident(LIVE_THREADS,options=LIVE_OPTIONS,gentle=True) as voice, \
                Listener(pipe,family='AF_PIPE',authkey=key) as listener:
            job=bind(voice.p)
            try:
                # Initial synthesis is part of the guarded cold start.
                pcm,stats=voice.generate(warm_text,max_tokens=120)
                print(dict(pid=voice.p.pid,synthesis_s=round(stats['elapsed'],2),
                           audio_s=stats['audio'],min_mib=round(min(r[2] for r in voice.resources))),
                      flush=True)
                from .vivian_output import Output
                from vision.capture import emergency
                with Output() as output:
                    if not output.play(pcm,.35,emergency):
                        raise RuntimeError('预热语音播放已中止')
                print('warm_played=True',flush=True)
                tmp.write_text(json.dumps(dict(owner=proc.pid,created=proc.create_time(),
                                               pipe=pipe,key=key.hex())),encoding='utf8')
                tmp.replace(path)
                def wake_on_exit():
                    voice.p.wait()
                    try:
                        with Client(pipe,family='AF_PIPE',authkey=key) as conn:
                            conn.send_bytes(b'{"op":"status"}')
                    except OSError:
                        pass
                threading.Thread(target=wake_on_exit,daemon=True).start()
                recent_growth=[]
                while voice.p.poll() is None:
                    with listener.accept() as conn:
                        try:
                            req=json.loads(conn.recv_bytes(4096))
                            free=psutil.virtual_memory().available/2**20
                            meta=dict(pid=voice.p.pid,available_mib=round(free),
                                      rss_mib=round(psutil.Process(voice.p.pid).memory_info().rss/2**20),
                                      minimum_mib=round(min((r[2] for r in voice.resources),default=free)),
                                      warmed=True)
                            if req['op']=='status':
                                conn.send_bytes(json.dumps(meta).encode())
                                continue
                            line=req.get('text')
                            if req['op']!='speak' or not isinstance(line,str) or not 1<=len(line.strip())<=100:
                                raise ValueError('无效语音请求')
                            tokens=warm_budget(free,psutil.cpu_percent(),max(recent_growth,default=0))
                            if not tokens:
                                raise MemoryError(f'Vivian 内存或 CPU 保护，可用内存 {free:.0f} MiB')
                            if tokens==SHORT_TOKENS:
                                line=short_line(line)
                                if not line:
                                    raise ValueError('轻量模式需要一条完整短句')
                            pcm,stats=measured_speech(voice,line,min(tokens,req['max_tokens']))
                            recent_growth=(recent_growth+[stats['rss_growth_mib']])[-5:]
                            meta.update(stats,minimum_mib=round(min(r[2] for r in voice.resources)))
                            print(dict(pid=voice.p.pid,**stats),flush=True)
                            try:
                                conn.send_bytes(json.dumps(meta).encode())
                                conn.send_bytes(pcm)
                            finally:
                                del pcm
                        except Exception as exc:
                            try:
                                conn.send_bytes(json.dumps(dict(error=str(exc)),ensure_ascii=False).encode())
                            except OSError:
                                pass
            finally:
                print(dict(model_exit=voice.p.poll(),reason=voice.reason,
                           min_mib=round(min((r[2] for r in voice.resources),default=0))),flush=True)
                path.unlink(missing_ok=True)
                job.Close()


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('op',choices=['serve','status','probe'])
    parser.add_argument('text',nargs='*')
    args=parser.parse_args()
    if args.op=='serve':
        serve(' '.join(args.text) or '声音先试一下。好，我这边已经能说话了。')
        return
    voice=SharedVoice.discover()
    if not voice:
        raise RuntimeError('Vivian 常驻进程未启动')
    if args.op=='status':
        print(voice.request('status'),flush=True)
        return
    if not args.text:
        parser.error('probe requires new text')
    current=voice.request('status')
    print(current,flush=True)
    from .vivian_output import Output
    import win32api

    def emergency():
        return bool(win32api.GetAsyncKeyState(0x7B)&0x8000)

    with Output() as output:
        for line in args.text:
            deadline=time.monotonic()+12
            while True:
                if emergency():
                    raise RuntimeError('F12')
                try:
                    pcm,meta=voice.generate(line)
                    break
                except RuntimeError as exc:
                    if '内存或 CPU 保护' not in str(exc) or time.monotonic()>=deadline:
                        raise
                    time.sleep(.6)
            played=output.play(pcm,.35,emergency)
            del pcm
            print(dict(played=played,**meta),flush=True)
            if not played:
                raise RuntimeError('测试播放被中断')
    print(voice.request('status'),flush=True)


if __name__=='__main__':
    main()
