"""Recompute the recorded false stops with the current rules. Reads a log, touches nothing else."""
import json
from datetime import datetime

from adapt.saves import PRIVATE
from .tutorial import Tutorials, extra_instruction, parse, readable

LOG=PRIVATE/'formal'/'handoff-20261228-125807-304678+0800.jsonl'
FALSE_STOP='新教学或界面变化'
# Prompts the character must stop for, whatever was on screen before.
REAL=('教学按住RT查询任务目标','教学按下A互动','教学连按X挣脱','教学用左操作杆移动','教学用右操作杆向下互动',
      '教学快速用右操作杆互动','教学限时按下A躲避','教学用右操作杆互动躲开')


def stamp(row):
    return datetime.strptime(row['at'],'%Y%m%d-%H%M%S-%f%z').timestamp()


def replay(path=LOG,extra=None):
    """Feed the logged readings in time order. extra is a prompt shown 1 s into every walk."""
    rows=[json.loads(line) for line in path.read_text('utf8').splitlines() if line.strip()]
    now=[0.]
    book=Tutorials(clock=lambda:now[0])
    card={}
    walks=[]
    for i,r in enumerate(rows):
        now[0]=stamp(r)
        if r.get('event')=='tutorial_change':
            card=parse(r['card'].get('text',''))
            book.update(card)
        feedback=r.get('feedback') or {}
        if feedback.get('reason')!=FALSE_STOP:
            continue
        # The reading that stopped this walk is the next one the log keeps.
        seen=next(x for x in rows[i:] if x.get('event')=='tutorial_change')
        until=next((stamp(x) for x in rows[rows.index(seen)+1:] if x.get('event')=='tutorial_change'),now[0]+3)
        reading=parse(extra or seen['card'].get('text',''))
        initial=dict(card)
        at,stopped=now[0],None
        # Worst case: the same reading stays for the rest of a shortest walk.
        while now[0]<min(at+3.2,until if not extra else at+3.2):
            if book.changes(initial,reading) or extra_instruction(reading.get('text',''),reading,
                                                                 book.texts() if not extra else
                                                                 [initial.get('text',''),*book.texts()]):
                stopped=round(now[0]-at,2)
                break
            now[0]+=.17
        now[0]=at
        walks.append(dict(turn=feedback['id'],before=initial.get('text',''),reading=reading.get('text',''),
                          readable=readable(reading),stopped_after=stopped))
    return walks


def main():
    for w in replay():
        print(w)
    for text in REAL:
        print(text,[w['stopped_after'] for w in replay(extra=text)])


if __name__=='__main__':
    main()
