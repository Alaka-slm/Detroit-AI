"""Check recent, independent evidence before reporting player progress."""
from collections import deque
from datetime import datetime
import json
from pathlib import Path
import time

import psutil

from adapt.saves import PRIVATE, plain


def timestamp(row):
    return datetime.strptime(row['at'], '%Y%m%d-%H%M%S-%f%z').timestamp()


def check(rows, now):
    end = next((r for r in reversed(rows) if r.get('error') or r.get('event')=='exit'), None)
    if end:
        reason = next((r['reason'] for r in reversed(rows) if r.get('error')), '进程结束')
        return dict(state='已停止',reason=reason)
    beats = [r for r in rows if r.get('event')=='heartbeat']
    if len(beats)<2:
        return dict(state='尚无连续心跳')
    last = beats[-1]
    pid = last['pid']
    info = dict(pid=pid, frame=last['frame'], turn=last['turn'], age=round(now-timestamp(last),2))
    try:
        proc = psutil.Process(pid)
        if not proc.is_running() or proc.create_time()>timestamp(last):
            return dict(state='原进程已退出',**info)
    except psutil.Error:
        return dict(state='无法核实进程',**info)
    if not last['foreground']:
        return dict(state='等待游戏回到前台',**info)
    valid = (0<=info['age']<5 and last['enabled'] and last['connected'] and last['server']
             and last['controller']=='armed' and last['age_ms'] is not None and last['age_ms']<200
             and beats[-2]['frame']<last['frame'] and beats[-2]['pid']==pid)
    decisions = [r for r in rows if 'decision' in r and now-timestamp(r)<40]
    recent = any(r.get('event') in ('observation','input','tutorial') and now-timestamp(r)<35 for r in rows)
    if valid and recent and len(decisions)>=2 and decisions[-1]['turn']>decisions[-2]['turn']:
        return dict(state='正在自主运行',last_action=decisions[-1]['status'],**info)
    return dict(state='持续运行尚未确认',**info)


def status():
    root = PRIVATE/'formal'
    log = Path(json.loads(plain(root/'handoff-status.json').read_text(encoding='utf8'))['log'])
    if log.parent!=root:
        raise ValueError('unexpected log path')
    with plain(log).open(encoding='utf8') as stream:
        rows = [json.loads(line) for line in deque(stream, maxlen=150) if line.endswith('\n')]
    return check(rows,time.time())


if __name__=='__main__':
    print(json.dumps(status(),ensure_ascii=False))
