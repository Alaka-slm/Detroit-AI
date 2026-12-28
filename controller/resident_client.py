"""Local JSON client and backend adapter for the resident controller."""
import hmac
import json
import socket
import time
from pathlib import Path

import win32crypt

from .actions import NEUTRAL

ROOT = Path(__file__).resolve().parents[1]
DIRECTORY = ROOT / 'private-local' / 'controller-service'
ADDRESS = DIRECTORY / 'endpoint.json'
LIMIT = 4096


def encode(obj):
    return json.dumps(obj, allow_nan=False, separators=(',', ':')).encode() + b'\n'


def message(stream):
    data = stream.readline(LIMIT + 1)
    if not data or len(data) > LIMIT or not data.endswith(b'\n'):
        raise EOFError('invalid or closed controller connection')
    obj = json.loads(data)
    if not isinstance(obj, dict):
        raise ValueError('controller message must be an object')
    return obj


def matches(key, supplied):
    return isinstance(supplied, str) and hmac.compare_digest(key, supplied)


def require_ready():
    try:
        with Client() as client:
            current = client.request('status')
    except (OSError, EOFError, ValueError) as exc:
        raise RuntimeError('请先启动常驻手柄服务') from exc
    if not current['connected']:
        raise RuntimeError('常驻手柄已断开，检查急停或设备故障')
    if current['inhibited']:
        raise RuntimeError('常驻手柄输出已锁定')
    return current


class Client:
    def __init__(self):
        endpoint = json.loads(ADDRESS.read_text(encoding='utf8'))
        key = win32crypt.CryptUnprotectData(bytes.fromhex(endpoint['proof']), None, None, None, 1)[1]
        self.socket = socket.create_connection(('127.0.0.1', endpoint['port']), .3)
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.stream = self.socket.makefile('rb')
        try:
            self.request('hello', proof=key.hex())
        except BaseException:
            self.close()
            raise

    def request(self, op, **values):
        packet = encode(dict(op=op, **values))
        if len(packet) > LIMIT:
            raise ValueError('request too large')
        self.socket.sendall(packet)
        reply = message(self.stream)
        if 'error' in reply:
            raise ValueError(reply['error'])
        return reply

    def close(self):
        self.stream.close()
        self.socket.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class ResidentXbox:
    """Engine backend. Opening acquires control. Closing leaves the device attached."""
    name = 'Xbox 360 / 常驻服务'
    resident = True

    def __init__(self, output_allowed, *, hwnd, fixture=None):
        self.output_allowed = output_allowed
        self.hwnd, self.fixture = hwnd, fixture
        self.client = None
        self.slot = None
        self.last_sent = 0
        self.last = NEUTRAL
        self.deadline = None

    @property
    def connected(self):
        return self.client is not None

    def acquire(self):
        response = self.client.request('acquire', hwnd=self.hwnd, fixture=self.fixture)
        self.slot = response['slot']

    def open(self):
        self.client = Client()
        try:
            self.acquire()
        except BaseException:
            self.close()
            raise

    def write(self, value):
        if self.client is None:
            raise RuntimeError('controller service lease is closed')
        if value == NEUTRAL:
            self.neutral()
            return
        if not self.output_allowed():
            raise RuntimeError('output interlock')
        self.client.request('state', issued=time.perf_counter_ns(), deadline=self.deadline,
                            buttons=sorted(value.buttons), left=value.left,
                            right=value.right, lt=value.lt, rt=value.rt)
        self.last = value
        self.last_sent = time.perf_counter()

    def neutral(self):
        if self.client is not None:
            self.client.request('neutral')
        self.last = NEUTRAL

    def pulse(self, expires):
        """Refresh short-lived remote state only from a live local engine tick."""
        now = time.perf_counter()
        if self.client is None or now-self.last_sent < .027:
            return
        if self.last != NEUTRAL:
            if self.output_allowed() and expires is not None and now < expires:
                self.client.request('state', issued=time.perf_counter_ns(), deadline=int(expires*1e9),
                    buttons=sorted(self.last.buttons), left=self.last.left, right=self.last.right,
                    lt=self.last.lt, rt=self.last.rt)
            else:
                self.neutral()
        elif self.output_allowed():
            self.client.request('heartbeat')
        self.last_sent = now

    def prepare(self, expires):
        self.deadline = int(expires*1e9) if expires is not None else None

    def release(self):
        if self.client is not None:
            self.client.request('release')
        self.last = NEUTRAL

    def close(self):
        if self.client is not None:
            try:
                self.release()
            except (OSError, EOFError, ValueError):
                pass
            finally:
                self.client.close()
                self.client = None
                self.last = NEUTRAL

