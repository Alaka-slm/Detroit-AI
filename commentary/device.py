"""Windows PCM output, local gain only, no capture."""
import ctypes as c
import time
import numpy as np
from .vivian import RATE

U = c.c_uint32
P = c.c_void_p
W = c.c_uint16


class Header(c.Structure):
    _fields_ = [('data',P),('length',U),('recorded',U),('user',P),('flags',U),
                ('loops',U),('next',P),('reserved',P)]


class Format(c.Structure):
    _pack_ = 1
    _fields_ = [('tag',W),('channels',W),('rate',U),('bps',U),('align',W),('bits',W),('extra',W)]


def check(code):
    if code:
        raise OSError(f'waveOut error {code}')



class Device:
    def __init__(self, on_start=lambda:None):
        self.on_start = on_start
        self.api = c.WinDLL('winmm')
        fmt = Format(1,1,RATE,2*RATE,2,16,0)
        self.handle = P()
        check(self.api.waveOutOpen(c.byref(self.handle),-1,c.byref(fmt),0,0,0))

    def play(self, samples, rate, gain, cancelled):
        if rate != RATE or not 0 <= gain <= 1:
            raise ValueError('invalid PCM settings')
        pcm = (np.clip(samples*gain,-1.,1.)*32767).astype('<i2')
        head = Header(pcm.ctypes.data,pcm.nbytes)
        api, out = self.api, self.handle
        check(api.waveOutPrepareHeader(out,c.byref(head),c.sizeof(head)))
        try:
            if cancelled():
                return False
            check(api.waveOutWrite(out,c.byref(head),c.sizeof(head)))
            self.on_start()
            deadline = time.monotonic()+len(samples)/rate+2.
            while not head.flags & 1:
                if cancelled():
                    return False
                if time.monotonic()>deadline:
                    raise TimeoutError("waveOut stalled")
                time.sleep(.004)
            return True
        finally:
            if not head.flags & 1:
                check(api.waveOutReset(out))
            check(api.waveOutUnprepareHeader(out,c.byref(head),c.sizeof(head)))

    def close(self):
        check(self.api.waveOutClose(self.handle))
