"""Bounded calibration in the current game. Never loads or edits a save."""
import argparse
import math
from pathlib import Path
import time

import cv2
import numpy as np

from adapt.menu import Source, emergency, frame
from adapt.saves import PRIVATE, plain
from adapt.tracking import gray, motion
from controller.actions import State, NEUTRAL
from controller.backends import xbox_values
from play.formal_control import Controller
from play.formal_policy import Kind
from play.formal_state import LATCH


def measure(before, after):
    a,b = [cv2.resize(x.image,(768,432)) for x in (before,after)]
    zones = {'player':(170,65,400,390),'right_background':(475,185,700,345),
             'left_background':(10,65,155,380),'tutorial':(555,35,745,180)}
    result={}
    for name,(x,y,r,d) in zones.items():
        first,last=a[y:d,x:r],b[y:d,x:r]
        matrix,inliers=motion(gray(first),gray(last))
        result[name]=dict(diff=round(cv2.absdiff(first,last).mean(),2),inliers=inliers,
                          translation=None if matrix is None else matrix[:,2].round(2).tolist())
    return np.vstack((a,b)),result


def run(output, mailbox):
    until=time.monotonic()+300
    seen=set()
    with Source(30) as source:
        frame(source)
        controller=Controller(source,emergency,LATCH)
        print('before', [controller.read(i)[0] for i in range(4)],flush=True)
        with controller:
            print('ready',controller.slot,flush=True)
            while time.monotonic()<until and controller.valid() and not controller.stopped():
                request=mailbox.read_text(encoding='utf-8-sig').strip() if mailbox.exists() else ''
                if not request:
                    time.sleep(.035)
                    continue
                ident, operation, *args = request.split()
                if not ident.isascii() or not ident.isalnum():
                    raise ValueError('invalid calibration request identifier')
                if ident in seen:
                    time.sleep(.035)
                    continue
                seen.add(ident)
                if operation=='done':
                    return
                if operation=='look':
                    current=frame(source)
                    cv2.imwrite(str(output/(ident+'.jpg')),cv2.resize(current.image,(960,540)))
                    print(ident,'observed',flush=True)
                    continue
                current=frame(source)
                if operation=='toggle':
                    state=State(buttons=frozenset({'START'}))
                    report=controller.send(ident,state,Kind.PAUSE,'calibration',current,controller.valid)
                elif operation in ('menu_right','menu_confirm'):
                    button='RIGHT' if operation=='menu_right' else 'A'
                    state=State(buttons=frozenset({button}))
                    report=controller.send(ident,state,Kind.CONFIRM,'menu',current,controller.valid)
                elif operation in ('left','right'):
                    x,y,ms=float(args[0]),float(args[1]),int(args[2])
                    if math.hypot(x,y)>1.001:
                        raise ValueError('invalid stick')
                    state=State(**{operation:(x,y)})
                    report=controller.calibration_pulse(ident,state,current,controller.valid,ms)
                else:
                    raise ValueError('invalid calibration request')
                last_active=0
                while controller.valid() and time.perf_counter()-report.sent_at<1.2:
                    with controller.lock:
                        if controller.engine.active is None:
                            break
                        reading=controller.read(controller.slot)
                        if reading==(0,xbox_values(state)):
                            last_active=time.perf_counter()-report.sent_at
                    time.sleep(.005)
                controller.neutral()
                if not controller.valid():
                    raise RuntimeError('foreground or emergency stop')
                time.sleep(.13)
                after=frame(source,current.start)
                pair,summary=measure(current,after)
                cv2.imwrite(str(output/(ident+'.jpg')),pair)
                print(ident, 'axes', xbox_values(state),'read',report.xinput_read,
                      'last_observed_ms',round(last_active*1000),
                      'neutral', controller.read(controller.slot)==(0,xbox_values(NEUTRAL)),
                      'visual',summary,flush=True)
        print('closed',controller.engine.reason, [controller.read(i)[0] for i in range(4)],flush=True)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    output=plain(args.output.resolve())
    if not output.is_relative_to(PRIVATE/'calibration'):
        parser.error('output must be inside the private calibration folder')
    output.mkdir(parents=True,exist_ok=False)
    run(output,output/'request.txt')


if __name__=='__main__':
    main()
