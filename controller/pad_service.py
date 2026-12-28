"""One Windows process owns the ViGEm target. Clients only own short leases."""
import argparse
from contextlib import contextmanager
import ctypes as ct
from ctypes import wintypes
from datetime import datetime
import json
import os
from pathlib import Path
from queue import Empty
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
import time
from uuid import uuid4

import psutil
import win32api
import win32crypt
import win32event
import win32gui
import win32process

from .actions import BUTTONS, NEUTRAL, State, number
from .backends import Xbox
from .device_events import DeviceEvents, present_xbox
from .resident_client import ADDRESS, DIRECTORY, ROOT, Client, encode, matches, message
from .xinput_reader import Gamepad, Packet

GAME = Path(r'D:\steam\steamapps\common\Detroit Become Human\DetroitBecomeHuman.exe')
LATCH = ROOT/'private-local'/'adaptation'/'b2'/'F12.lock'
HEARTBEAT = .40
MAX_STATE_NS = 110_000_000
AXES = tuple(name for name, _ in Gamepad._fields_)
ZERO = (0,) * len(AXES)
window_property = ct.WinDLL('user32').GetPropW
window_property.argtypes = (wintypes.HWND,wintypes.LPCWSTR)
window_property.restype = wintypes.HANDLE


def emergency():
    return bool(win32api.GetAsyncKeyState(0x7B) & 0x8000)


def xinput():
    read = ct.WinDLL('xinput1_4').XInputGetState
    read.argtypes = (ct.c_uint32, ct.POINTER(Packet))
    read.restype = ct.c_uint32
    def sample(slot):
        packet = Packet()
        code = read(slot, ct.byref(packet))
        return code, tuple(getattr(packet.pad, k) for k in AXES)
    return sample


@contextmanager
def only_service():
    handle = win32event.CreateMutex(None, False, r'Local\DetroitAI-XboxResident-v1')
    held = win32event.WaitForSingleObject(handle, 0) in (0, 128)
    try:
        yield held
    finally:
        if held:
            win32event.ReleaseMutex(handle)
        win32api.CloseHandle(handle)


class Target:
    def __init__(self, hwnd, fixture):
        if type(hwnd) is not int or not hwnd:
            raise ValueError('invalid target window')
        self.hwnd = hwnd
        self.pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        self.process = psutil.Process(self.pid)
        if fixture is None:
            if Path(self.process.exe()) != GAME or win32gui.GetWindowText(hwnd) != 'Detroit: Become Human':
                raise ValueError('target is not the verified game window')
        else:
            if (not isinstance(fixture, str)
                    or not fixture.startswith(('DetroitAI_', 'DetroitAIAccept_'))
                    or window_property(hwnd,fixture)!=1
                    or Path(self.process.exe()).stem.lower() not in ('python', 'pythonw')
                    or not win32gui.GetWindowText(hwnd).startswith('Detroit AI')):
                raise ValueError('target is not a registered local test window')
        self.fixture = fixture

    def foreground(self):
        try:
            return (win32gui.GetForegroundWindow() == self.hwnd and self.process.is_running()
                    and win32process.GetWindowThreadProcessId(self.hwnd)[1] == self.pid
                    and (self.fixture is None or window_property(self.hwnd,self.fixture)==1))
        except (psutil.Error, OSError, win32api.error):
            return False


def decode_state(row):
    buttons = row['buttons']
    if not isinstance(buttons,list) or any(type(b) is not str or b not in BUTTONS for b in buttons):
        raise ValueError('invalid buttons')
    buttons = frozenset(buttons)
    if {'UP','DOWN'} <= buttons or {'LEFT','RIGHT'} <= buttons:
        raise ValueError('opposite D-pad inputs')
    def axes(key):
        vals = row[key]
        if not isinstance(vals,list) or len(vals)!=2:
            raise ValueError('expected two stick axes')
        return tuple(number(v,-1,1) for v in vals)
    return State(buttons,axes('left'),axes('right'),number(row['lt'],0,1),number(row['rt'],0,1))


class Owner:
    def __init__(self, locked, log, devices):
        self.lock = threading.RLock()
        self.done = threading.Event()
        self.emit = log
        self.devices = devices
        self.sample = xinput()
        self.pad = Xbox(_service_owner=True)
        self.identity = uuid4().hex
        self.inhibited = locked
        self.slot = None
        self.instances = []
        self.created = None
        self.creates = self.detaches = self.clients = self.acquires = self.samples = 0
        self.owner = self.target = None
        self.watch_deadline = 0.
        self.action_deadline = self.last_issued = 0
        self.value = NEUTRAL
        self.slot_codes = None
        self.xinput_transitions = self.pnp_removals = self.non_neutral_samples = 0
        self.non_neutral_writes = 0
        self.max_sample_gap_ms = 0.
        self.last_sample = None
        self.last_hint = None

    def attach(self):
        if LATCH.exists() or emergency():
            raise RuntimeError('F12 已锁定，服务未连接设备')
        if any(self.sample(i)[0]!=1167 for i in range(4)):
            raise RuntimeError('存在其他 XInput 设备，无法独立识别本项目手柄')
        before = present_xbox()
        self.pad.open()
        self.creates += 1
        self.created = datetime.now().astimezone().isoformat()
        self.emit('device_create', service_id=self.identity, created=self.created,
                  initialization_axis_units=1, initialization_buttons=0)
        until = time.perf_counter()+3
        initial = None
        while time.perf_counter()<until and not emergency() and not LATCH.exists():
            readback = [self.sample(i) for i in range(4)]
            if initial!=readback:
                initial=readback
                self.emit('startup_xinput',reports=readback)
            online = [i for i,result in enumerate(readback) if result==(0,ZERO)]
            self.instances = sorted(present_xbox()-before)
            if len(online)==1 and self.instances:
                self.slot = online[0]
                self.emit('device_identity', instance_ids=self.instances, slot=self.slot)
                return
            self.pad.write(NEUTRAL)
            time.sleep(.035)
        raise RuntimeError('未能读取唯一中立槽位和新设备实例')

    def neutral(self, reason):
        if self.value!=NEUTRAL:
            self.pad.write(NEUTRAL)
            self.value = NEUTRAL
            self.emit('neutral',reason=reason)
        self.action_deadline = 0

    def release(self, reason):
        self.neutral(reason)
        if self.owner:
            self.emit('lease_release',client=self.owner,reason=reason,neutral=True)
        self.owner = self.target = None
        self.watch_deadline = 0.

    def detach(self, reason):
        if not self.pad.connected:
            return
        self.inhibited = True
        try:
            self.release(reason)
        finally:
            self.detaches += 1
            self.emit('device_release',reason=reason,instance_ids=self.instances)
            self.pad.close()

    def service_tick(self):
        if emergency() or LATCH.exists():
            LATCH.parent.mkdir(parents=True,exist_ok=True)
            LATCH.touch()
            self.detach('F12')
        if self.owner:
            if time.perf_counter()>=self.watch_deadline:
                self.release('client_heartbeat_timeout')
            elif self.target and not self.target.foreground():
                self.release('foreground_lost')
            elif self.action_deadline and time.perf_counter_ns()>=self.action_deadline:
                self.neutral('instruction_expired')

    def poll(self):
        while True:
            try:
                kind,instance = self.devices.queue.get_nowait()
            except Empty:
                break
            matches_instance = any(x.upper()==instance.upper() for x in self.instances)
            self.emit('windows_device',action=kind,instance=instance,owned=matches_instance)
            if kind=='removed' and matches_instance:
                self.pnp_removals+=1
                self.detach('windows_instance_removed')
        reads = [self.sample(i) for i in range(4)]
        now = time.perf_counter()
        if self.last_sample is not None:
            self.max_sample_gap_ms = max(self.max_sample_gap_ms,1000*(now-self.last_sample))
        self.last_sample = now
        self.samples+=1
        codes = tuple(result for result,_ in reads)
        if codes!=self.slot_codes:
            self.xinput_transitions+=1
            self.slot_codes = codes
            self.emit('xinput_slots',codes=codes)
        if self.slot is not None and not reads[self.slot][0] and reads[self.slot][1]!=ZERO:
            self.non_neutral_samples+=1
        if self.pad.connected and self.slot is not None and codes[self.slot]!=0:
            self.detach('xinput_slot_lost')

    def watch(self):
        while not self.done.wait(.005):
            with self.lock:
                try:
                    self.service_tick()
                    self.poll()
                except Exception as exc:
                    self.emit('watch_fault',type=type(exc).__name__)
                    self.detach('watch_fault')
                    self.done.set()

    def status(self):
        return dict(pid=os.getpid(),service_id=self.identity,created=self.created,slot=self.slot,
                    instance_ids=self.instances,connected=self.pad.connected,
                    inhibited=self.inhibited,neutral=self.value==NEUTRAL,lease=self.owner,
                    creates=self.creates,detaches=self.detaches,clients=self.clients,
                    acquires=self.acquires,samples=self.samples,xinput_codes=self.slot_codes,
                    xinput_transitions=self.xinput_transitions,pnp_removals=self.pnp_removals,
                    non_neutral_samples=self.non_neutral_samples,
                    non_neutral_writes=self.non_neutral_writes,
                    max_sample_gap_ms=round(self.max_sample_gap_ms,2))

    def dispatch(self, client, row):
        op = row.get('op')
        self.service_tick()
        if op=='status':
            return self.status()
        if op=='hint_observation':
            hint,scene = row.get('hint'),row.get('scene')
            if hint not in ('xbox','keyboard','unknown') or scene not in ('pause','menu','unknown'):
                raise ValueError('invalid visual hint')
            if (hint,scene)!=self.last_hint:
                self.last_hint=(hint,scene)
                self.emit('visual_input_hint',hint=hint,scene=scene,
                          service_id=self.identity,slot=self.slot,connected=self.pad.connected)
            return dict(ok=True)
        if op=='lock':
            self.inhibited=True
            self.release('manual_output_lock')
            return self.status()
        if op=='shutdown':
            self.detach('manual_shutdown')
            self.done.set()
            return self.status()
        if op=='estop':
            LATCH.parent.mkdir(parents=True,exist_ok=True)
            LATCH.touch()
            self.detach('manual_estop')
            return self.status()
        if op=='unlock':
            if LATCH.exists() or emergency() or self.owner or not self.pad.connected:
                raise ValueError('cannot unlock while latched, leased or disconnected')
            self.inhibited = False
            self.emit('output_enabled')
            return self.status()
        if op=='acquire':
            if self.owner not in (None,client) or not self.pad.connected:
                raise ValueError('device unavailable or lease busy')
            audit = row.get('audit') is True
            if audit != self.inhibited or (audit and row.get('hwnd') is not None):
                raise ValueError('controller mode does not grant this lease')
            if not audit:
                target = Target(row['hwnd'],row.get('fixture'))
                if not target.foreground():
                    raise ValueError('target is not foreground')
                self.target = target
            if self.owner is None:
                self.acquires+=1
                self.emit('lease_acquire',client=client,audit=audit)
            self.owner = client
            self.watch_deadline = time.perf_counter()+HEARTBEAT
            return dict(slot=self.slot,service_id=self.identity)
        if op in ('release','neutral'):
            if self.owner==client:
                if op=='release':
                    self.release('client_release')
                else:
                    self.neutral('client_neutral')
            return dict(neutral=self.value==NEUTRAL)
        if self.owner!=client:
            raise ValueError('controller lease revoked')
        if op=='heartbeat':
            self.watch_deadline = time.perf_counter()+HEARTBEAT
            return dict(ok=True)
        if op!='state':
            raise ValueError('unknown operation')
        if self.inhibited or not self.target or not self.target.foreground():
            raise ValueError('output locked')
        now = time.perf_counter_ns()
        issued = row.get('issued')
        deadline = row.get('deadline')
        if (type(issued) is not int or not self.last_issued<issued<=now
                or now-issued>60_000_000 or type(deadline) is not int
                or not now<deadline):
            raise ValueError('stale controller state')
        value = decode_state(row)
        if emergency() or LATCH.exists() or not self.target.foreground():
            self.service_tick()
            raise ValueError('output locked')
        self.last_issued = issued
        self.action_deadline = min(deadline,issued+MAX_STATE_NS)
        if value!=self.value:
            try:
                self.pad.write(value)
            except Exception:
                self.detach('device_write_failed')
                raise
            self.value = value
            self.non_neutral_writes+=int(value!=NEUTRAL)
        self.watch_deadline = time.perf_counter()+HEARTBEAT
        return dict(ok=True)


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
        self.connection.settimeout(2)
        client = None
        controller = self.server.owner
        try:
            first = message(self.rfile)
            if first.get('op')!='hello' or not matches(self.server.proof,first.get('proof')):
                return
            client = uuid4().hex
            with controller.lock:
                controller.clients+=1
                controller.emit('client_connect',client=client)
            self.connection.settimeout(None)
            self.wfile.write(encode(dict(client=client)))
            while not controller.done.is_set():
                row = message(self.rfile)
                with controller.lock:
                    try:
                        reply = controller.dispatch(client,row)
                    except (ValueError, KeyError, OSError, psutil.Error, win32api.error) as exc:
                        reply = dict(error=str(exc))
                self.wfile.write(encode(reply))
        except (OSError, ValueError, EOFError):
            pass
        finally:
            if client:
                with controller.lock:
                    if controller.owner==client:
                        controller.release('client_disconnect')
                    controller.emit('client_disconnect',client=client)


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    block_on_close = False
    timeout = .15


def serve(locked):
    with only_service() as held:
        if not held:
            return
        DIRECTORY.mkdir(parents=True,exist_ok=True)
        timestamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
        path = DIRECTORY/f'service-{timestamp}.jsonl'
        log_lock = threading.Lock()
        with path.open('x',encoding='utf8',buffering=1) as log, DeviceEvents() as devices, \
                Server(('127.0.0.1',0),Handler) as server:
            def emit(event,**fields):
                with log_lock:
                    log.write(json.dumps(dict(at=datetime.now().astimezone().isoformat(),
                                              event=event,**fields),ensure_ascii=False)+'\n')
            owner = Owner(locked,emit,devices)
            server.owner = owner
            secret = secrets.token_bytes(32)
            server.proof = secret.hex()
            publisher = ADDRESS.with_suffix('.pending')
            worker = None
            try:
                owner.attach()
                owner.poll()
                proof = win32crypt.CryptProtectData(secret,'Detroit controller IPC',None,None,None,1)
                publisher.write_text(json.dumps(dict(port=server.server_address[1],proof=proof.hex(),
                                                     log=path.name)),encoding='utf8')
                publisher.replace(ADDRESS)
                worker = threading.Thread(target=owner.watch,name='controller-watchdog')
                worker.start()
                emit('service_ready',**owner.status())
                while not owner.done.is_set():
                    server.handle_request()
            except BaseException as exc:
                emit('service_fault',type=type(exc).__name__,message=str(exc))
                raise
            finally:
                owner.done.set()
                if worker:
                    worker.join()
                with owner.lock:
                    owner.detach('service_exit')
                    # Capture asynchronous Windows removal after the explicit close.
                    for _ in range(25):
                        owner.poll()
                        time.sleep(.01)
                    emit('service_end',**owner.status())
                ADDRESS.unlink(missing_ok=True)
                publisher.unlink(missing_ok=True)


def status():
    with Client() as client:
        return client.request('status')


def start(locked):
    try:
        existing = status()
    except (OSError, EOFError, ValueError, win32api.error):
        existing = None
    if existing is not None:
        return existing
    if LATCH.exists() or emergency():
        raise RuntimeError('F12 仍锁定。需要明确复位后再启动。')
    exe = Path(sys.executable).with_name('pythonw.exe')
    argv = [str(exe),'-X','utf8','-m','controller.pad_service','serve']
    if locked:
        argv.append('--locked')
    subprocess.Popen(argv,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL,creationflags=subprocess.DETACHED_PROCESS |
                     subprocess.CREATE_NEW_PROCESS_GROUP)
    for _ in range(70):
        try:
            return status()
        except (OSError, EOFError, ValueError, win32api.error):
            time.sleep(.10)
    raise RuntimeError(f'未取得手柄服务响应。请检查 {DIRECTORY} 的服务日志。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=('start','serve','status','estop','stop','lock','unlock','reset'))
    parser.add_argument('--locked',action='store_true')
    args = parser.parse_args()
    if args.command=='serve':
        serve(args.locked)
        return
    if args.command=='start':
        result = start(args.locked)
    elif args.command=='reset':
        with only_service() as held:
            if not held or emergency():
                raise RuntimeError('先关闭手柄服务，且必须松开 F12')
            LATCH.unlink(missing_ok=True)
            result = dict(reset=True)
    else:
        with Client() as client:
            result = client.request('shutdown' if args.command=='stop' else args.command)
    print(json.dumps(result,ensure_ascii=False))


if __name__=='__main__':
    main()

