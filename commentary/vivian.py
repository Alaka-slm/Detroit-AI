"""Local Vivian-only CPU service. No external endpoints or automatic fallback."""
import http.client
import io
import json
import socket
import subprocess
import threading
import time
import wave
from pathlib import Path

import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[1] / 'phase7-tts-results'
OUT = ROOT / 'vivian-7b'
EXE = ROOT / 'audiocpp/audiocpp_server.exe'
MODEL = ROOT / 'models/audiocpp-0.6B/customvoice-q8.gguf'
HOST = '127.0.0.1'
RATE = 24000
LIVE_THREADS = 6
LIVE_OPTIONS = ('conv_weight_type=f16','kv_cache_type=f16','voice_prompt_cache_slots=0',
                'speech_decoder_weight_type=q8_0')


def wav(path, data):
    with wave.open(str(path), 'wb') as f:
        f.setparams((1, 2, RATE, 0, 'NONE', ''))
        f.writeframes(data)


class Resident:
    voices = ('Vivian',)

    def __init__(self, threads=8, streaming=False, options=(), *, gentle=False):
        self.gentle = gentle
        self.threads = threads
        self.streaming = streaming
        self.options = options
        self.done = threading.Event()
        self.resources = []
        self.reason = ''
        self.lock = threading.Lock()

    def __enter__(self):
        OUT.mkdir(parents=True, exist_ok=True)
        with socket.socket() as s:
            s.bind((HOST, 0))
            self.port = s.getsockname()[1]
        if psutil.virtual_memory().available < 3600 * 2**20:
            raise MemoryError("Vivian postponed: insufficient free RAM")
        self.start = time.perf_counter()
        with (OUT / f'server-{self.port}.log').open('wb') as log:
            self.p = subprocess.Popen([str(EXE), '--no-ui', '--host', HOST, '--port', str(self.port),
                '--backend','cpu','--threads',str(self.threads),'--model',str(MODEL),
                '--family','qwen3_tts','--task','tts','--model-id','vivian',
                '--mode','streaming' if self.streaming else 'offline',
                *[arg for opt in self.options for arg in ('--session-option','qwen3_tts.'+opt)],
                '--max-loaded-models','1',
                '--busy-timeout-ms','2000'], stdout=log, stderr=log, creationflags=(
                    subprocess.CREATE_NO_WINDOW | (subprocess.BELOW_NORMAL_PRIORITY_CLASS if self.gentle else 0)))
        self.monitor = threading.Thread(target=self.watch, daemon=True)
        self.monitor.start()
        try:
            for _ in range(200):
                if self.p.poll() is not None:
                    break
                con = http.client.HTTPConnection(HOST, self.port, timeout=.4)
                try:
                    con.request('GET','/health')
                    if con.getresponse().status == 200:
                        self.ready = time.perf_counter() - self.start
                        return self
                except OSError:
                    pass
                finally:
                    con.close()
                time.sleep(.05)
            raise RuntimeError(f'Local service unavailable, see server-{self.port}.log')
        except BaseException:
            self.close()
            raise

    def watch(self):
        try:
            proc = psutil.Process(self.p.pid)
            low = 0
            while not self.done.wait(.2):
                free = psutil.virtual_memory().available / 2**20
                self.resources.append((time.perf_counter()-self.start, proc.memory_info().rss/2**20,
                                       free, proc.cpu_percent()/psutil.cpu_count()))
                if len(self.resources) > 6000:
                    del self.resources[:1000]
                low = low+1 if free < 850 else 0
                if low >= 4:
                    self.reason = 'available RAM below guard'
                    self.p.terminate()
                    return
        except (psutil.Error, OSError):
            return

    def generate(self, text, seed=701, chunk=None, *, max_tokens=320):
        with self.lock:
            if self.done.is_set() or self.p.poll() is not None:
                raise RuntimeError(self.reason or 'Vivian offline')
            if chunk and not self.streaming:
                raise ValueError("PCM callbacks require streaming")
            if type(max_tokens) is not int or not 1<=max_tokens<=320:
                raise ValueError('invalid speech token limit')
            return self._request(text, seed, chunk,max_tokens)

    def _request(self, text, seed, chunk, max_tokens):
        body = dict(model='vivian', input=text, voice='Vivian', language='zh', seed=seed,
                    response_format='pcm', options=dict(speaker='Vivian', max_tokens=str(max_tokens)))
        if self.streaming:
            body.update(stream_format='audio', stream=True)
        con = http.client.HTTPConnection(HOST, self.port, timeout=65)
        start = time.perf_counter()
        pcm = bytearray()
        marks = []
        try:
            con.request('POST','/v1/audio/speech', json.dumps(body, ensure_ascii=False).encode(),
                        {'Content-Type':'application/json'})
            res = con.getresponse()
            if res.status != 200:
                raise RuntimeError(str(res.status) + ' '+res.read(1024).decode(errors='replace'))
            while data := res.read1(65536):
                pcm.extend(data)
                marks.append((time.perf_counter()-start, len(pcm)))
                if chunk:
                    chunk(data)
        finally:
            con.close()
        elapsed = time.perf_counter()-start
        if pcm.startswith(b'RIFF'):
            with wave.open(io.BytesIO(pcm), 'rb') as f:
                if (f.getframerate(), f.getsampwidth(), f.getnchannels()) != (RATE,2,1):
                    raise ValueError(f.getparams())
                pcm = f.readframes(f.getnframes())
        duration = len(pcm)/(RATE*2)
        if duration < .2 or len(pcm)%2 or pcm.startswith((b'RIFF',b'{',b'data:')):
            raise ValueError((duration, pcm[:32]))
        return bytes(pcm), dict(text=text, seed=seed, elapsed=elapsed, audio=duration,
                                first=marks[0][0], rtf=elapsed/duration, packets=marks)

    def synthesize(self, text, voice, speed):
        if voice != 'Vivian':
            raise ValueError('Vivian only')
        return np.frombuffer(self.generate(text)[0], '<i2').astype('f')/32768, RATE

    def close(self):
        self.done.set()
        if self.p.poll() is None:
            self.p.terminate()
        self.p.wait(5)
        self.monitor.join(1)

    def __exit__(self, *args):
        self.close()
