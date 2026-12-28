"""Read-only observer for on-screen device prompts, independent of hardware events."""
import argparse
import time
import cv2

from adapt.menu import Source, LocalOCR, buttons, frame, identify, read
from .resident_client import Client, DIRECTORY


def sample_hints(seconds, snapshot=False):
    ocr=LocalOCR('windows')
    until=time.monotonic()+seconds
    last=None
    with Source(8) as source, Client() as client:
        while time.monotonic()<until:
            if not source.focused():
                time.sleep(.15)
                continue
            try:
                current=frame(source,timeout=.3)
            except (RuntimeError,TimeoutError):
                if not source.valid() or source.closed.is_set():
                    break
                time.sleep(.15)
                continue
            scene,_,_=identify(ocr,current)
            confirmed_pause=scene=='pause'
            words=read(ocr,current,'hint')[0].upper()
            if 'ESC' in words:
                hint='keyboard'
            elif buttons(current.image) or scene in ('pause','main') and ('A选择' in words or 'B返回' in words):
                hint='xbox'
            else:
                hint='unknown'
            evidence=(hint,'pause' if confirmed_pause else 'menu' if scene!='unknown' else 'unknown')
            if evidence!=last:
                client.request('hint_observation',hint=evidence[0],scene=evidence[1])
                print('hint',evidence,'ocr',words[:80],flush=True)
                if snapshot and confirmed_pause:
                    cv2.imwrite(str(DIRECTORY/'verified-pause.jpg'),cv2.resize(current.image,(960,540)))
                last=evidence
            time.sleep(.4)
    return last


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--seconds',type=int,default=10,choices=range(1,601),metavar='1–600')
    parser.add_argument('--snapshot',action='store_true')
    args=parser.parse_args()
    sample_hints(args.seconds,args.snapshot)

