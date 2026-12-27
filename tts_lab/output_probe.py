"""Submit silent-gain copies to Windows waveOut. No system mixer or recording."""
import ctypes as c
import json
import time

import numpy as np
from vision.capture import emergency
from commentary.reactions import load_bank
from commentary.vivian import RATE, OUT
from qte.bench import stats

from commentary.device import Format, Header, P, U, check


def run():
    bank = load_bank()
    api = c.WinDLL('winmm')
    fmt = Format(1,1,RATE,2*RATE,2,16,0)
    output = P()
    rows = []
    check(api.waveOutOpen(c.byref(output),-1,c.byref(fmt),0,0,0))
    try:
        for kind,group in bank.items():
            for i in range(len(group)):
                if emergency():
                    raise InterruptedError('F12')
                begin = time.perf_counter()
                text, audio = bank[kind][i]
                pcm = (audio*0.).astype('<i2')
                head = Header(pcm.ctypes.data,pcm.nbytes)
                check(api.waveOutPrepareHeader(output,c.byref(head),c.sizeof(head)))
                try:
                    check(api.waveOutWrite(output,c.byref(head),c.sizeof(head)))
                    sent = time.perf_counter()-begin
                    pos = (U*3)(2,0,0)
                    while time.perf_counter()-begin < 1:
                        check(api.waveOutGetPosition(output,c.byref(pos),c.sizeof(pos)))
                        if pos[1]:
                            break
                        time.sleep(.001)
                    if not pos[1]:
                        raise TimeoutError('no progress on audio device')
                    elapsed = time.perf_counter()-begin
                    first = np.flatnonzero(abs(audio)>.01)
                    rows.append(dict(text=text,submit=sent*1000,progress=elapsed*1000,
                                     lead=int(first[0])/24,unit=pos[0],position=pos[1]))
                finally:
                    check(api.waveOutReset(output))
                    check(api.waveOutUnprepareHeader(output,c.byref(head),c.sizeof(head)))
    finally:
        check(api.waveOutClose(output))
    summary = {k:stats([r[k] for r in rows]) for k in ('submit','progress','lead')}
    (OUT/'waveout.json').write_text(json.dumps(dict(rows=rows,summary=summary),ensure_ascii=False),encoding='utf8')
    print(summary)


if __name__ == '__main__':
    run()
