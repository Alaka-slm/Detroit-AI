"""Per-turn usage and evidence. No prompts, images, credentials or account details."""
from collections import deque
from datetime import datetime
import time
import threading

FIELDS=('inputTokens','cachedInputTokens','outputTokens','reasoningOutputTokens')


def normalized(data):
    data=data if isinstance(data,dict) else {}
    return {k:v if type(v) is int and v>=0 else None for k in FIELDS for v in [data.get(k)]}


def usage_delta(event,previous):
    """Prefer last. Subtract totals only between consecutive measured turns."""
    last=normalized(event.get('last'))
    total=normalized(event.get('total'))
    if previous is not None:
        for k in FIELDS:
            a,b=previous.get(k),total[k]
            if last[k] is None and a is not None and b is not None and b>=a:
                last[k]=b-a
    for sub,key in ((FIELDS[1],FIELDS[0]),(FIELDS[3],FIELDS[2])):
        if last[sub] is not None and last[key] is not None and last[sub]>last[key]:
            last[sub]=None
    return last,total


def price(usage):
    i,c,o=(usage.get(k) for k in FIELDS[:3])
    if None in (i,c,o):
        return None
    return (i-c+.05*c+5*o)/1_000_000


class Meter:
    def __init__(self,emit,clock=time.monotonic):
        self.emit,self.clock=emit,clock
        self.lock=threading.RLock()
        self.start=clock()
        self.calls=deque()
        self.n=self.unknown=self.tokens=self.failed=self.assessed=0
        self.usd=self.moving=0.
        self.pending={}
        self.last_ui=-1e9

    def logger(self,reason,mode):
        def log(kind,**kw):
            with self.lock:
                update(kind,**kw)
        def update(kind,**kw):
            n=kw['n']
            if kind=='request':
                if n in self.pending:
                    return
                self.n+=1
                self.calls.append(self.clock())
                row=dict(turn=n,requested=datetime.now().astimezone().isoformat(),
                         model=kw['model'],effort=kw['effort'],reason=reason,mode=mode,
                         screenshot=mode!='json',latency=None,**normalized(None))
                self.pending[n]=row
                self.emit(event='model_request',**row)
            elif kind in ('reply','failure') and n in self.pending:
                row=self.pending[n]
                if row['latency'] is not None:
                    return
                usage=normalized(kw.get('usage'))
                amount=price(usage)
                row.update(usage,latency=round(kw['elapsed'],4),usd=amount,
                           response=kind,action=(kw.get('answer') or {}).get('action'))
                if amount is not None:
                    self.usd+=amount
                else:
                    self.unknown+=1
                if None not in (usage['inputTokens'],usage['outputTokens']):
                    self.tokens+=usage['inputTokens']+usage['outputTokens']
                self.emit(event='model_response',**row)
                if kind=='failure':
                    self.finish(n,False,False,kw.get('error','failure'))
            self.display(True)
        return log

    def finish(self,n,executed,progress,evidence):
        row=self.pending.pop(n,None)
        if row is None:
            return
        if progress is not None:
            self.assessed+=1
            self.failed+=int(not progress)
        self.emit(event='model_outcome',**row,executed=executed,progress=progress,evidence=evidence)
        self.display(True)

    def close(self):
        for n in list(self.pending):
            self.finish(n,None,None,'interrupted_before_verification')
        self.display(True)

    def display(self,force=False):
        with self.lock:
            self._display(force)

    def _display(self,force):
        now=self.clock()
        if not force and now-self.last_ui<1:
            return
        self.last_ui=now
        while self.calls and now-self.calls[0]>=60:
            self.calls.popleft()
        elapsed=max(.001,now-self.start)
        missing=self.unknown+sum(v['latency'] is None for v in self.pending.values())
        cost='未知' if missing else f'${self.usd*3600/elapsed:.4f}'
        ratio=f'{self.failed/self.assessed:.1%}' if self.assessed else '待确认'
        partial=f'（{missing} 轮用量不全）' if missing else ''
        self.emit(cost=f'已知 {self.tokens:,} Token{partial} · 近60秒 {len(self.calls)} 次 · 等效 {cost}/小时',
                  efficiency=f'无进展 {ratio} · 视觉估计移动 {min(1,self.moving/elapsed):.1%}')

