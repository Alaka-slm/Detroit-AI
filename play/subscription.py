"""Bounded, tool-free player via official Codex App Server stdio protocol."""
import json
import math
from pathlib import Path
import queue
import sqlite3
import subprocess
import threading
import time

from commentary.codex_probe import subscription_environment
from .ownership import bind
from .player_cost import usage_delta

ROOT = Path(__file__).resolve().parents[1]/'phase8-results'
PERSONA = Path(__file__).with_name('player.md').read_text(encoding='utf8')
MODEL = 'gpt-6.1-terra'
RESERVE = 5
CAP = 10
FIELDS = ('action','goal','memory','commentary')


def validate(text,options):
    try:
        data=json.loads(text)
    except (ValueError,TypeError):
        raise Pause('invalid_json') from None
    if (not isinstance(data,dict) or set(data)!=set(FIELDS) or
            any(not isinstance(v,str) or len(v)>130 for v in data.values()) or
            data['action'] not in options or not data['goal'].strip() or len(data['commentary'])>60):
        raise Pause('invalid_response')
    return data


class Pause(RuntimeError):
    """No new turn or action until explicitly resumed."""


def quota(snapshot):
    limits = (snapshot.get('rateLimitsByLimitId') or {}).get('codex') or snapshot.get('rateLimits') or {}
    out = {'ordinary':snapshot.get('ordinaryUsageAllowed')}
    credits = limits.get('credits') or {}
    out['credits_available'] = credits.get('hasCredits')
    out['rate_limit_reached_type'] = limits.get('rateLimitReachedType')
    out['spend_control_reached'] = limits.get('spendControlReached')
    for k in ('primary','secondary'):
        window = limits.get(k)
        if window is not None:
            if not isinstance(window,dict):
                raise Pause('quota_unknown')
            out[k] = {key:window.get(key) for key in ('usedPercent','windowDurationMins','resetsAt')}
    return out


def remaining(window):
    used = window.get('usedPercent') if isinstance(window,dict) else None
    if type(used) not in (int,float) or not math.isfinite(used) or not 0<=used<=100:
        raise Pause('quota_unknown')
    return 100-used


def guard(q):
    if not all(k in q for k in ('primary','secondary')):
        raise Pause('quota_unknown')
    primary,weekly = (remaining(q[k]) for k in ('primary','secondary'))
    if weekly <= RESERVE:
        raise Pause('quota_reserve')
    if primary >= RESERVE and q.get('ordinary') is True:
        return
    if 0 < primary < RESERVE:
        raise Pause('quota_reserve')
    if (primary == 0 and q.get('ordinary') is False and
            q.get('rate_limit_reached_type') == 'rate_limit_reached' and
            q.get('credits_available') is True and q.get('spend_control_reached') is False):
        return
    raise Pause('quota_unknown')


def allocate(path,cap=CAP):
    path.parent.mkdir(exist_ok=True,parents=True)
    db=sqlite3.connect(path,timeout=3)
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS turns (n INTEGER PRIMARY KEY, started REAL)')
            db.execute('BEGIN IMMEDIATE')
            n = db.execute('SELECT COUNT(*) FROM turns').fetchone()[0]+1
            if n>min(cap,CAP):
                raise Pause('call_cap')
            db.execute('INSERT INTO turns VALUES (?,?)',(n,time.time()))
        return n
    finally:
        db.close()


class Server:
    def __init__(self,stop=lambda:False,*,workspace=None):
        self.stop=stop
        self.workspace=workspace
        self.seq=0
        self.inbox=queue.Queue(256)
        self.meta={'quota':{}}
        self.proc=None
        self.thread=None
        self.previous_usage=None
        self.interrupt=threading.Event()
        self.active_turn=None
        self.interrupt_sent=False

    def __enter__(self):
        cli,env=subscription_environment()
        cwd=self.workspace or ROOT/'empty-player'
        cwd.mkdir(exist_ok=True,parents=True)
        if any(cwd.iterdir()):
            raise Pause('player_directory_not_empty')
        self.cwd=str(cwd)
        argv=[cli,'app-server','--stdio']
        for name in ('shell_tool','view_image','apps','plugins','memories','multi_agent'):
            argv.extend(['-c',f'features.{name}=false'])
        argv.extend(['-c','web_search="disabled"','-c','project_doc_max_bytes=0',
                     '-c','model_provider="openai"','-c','forced_login_method="chatgpt"',
                     '-c','mcp_servers={}','-c','approval_policy="never"','-c','sandbox_mode="read-only"'])
        self.proc=subprocess.Popen(argv,env=env,cwd=cwd,stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
        self.reader=threading.Thread(target=self.read,daemon=True)
        self.reader.start()
        try:
            self.job=bind(self.proc)
            self.rpc('initialize',dict(clientInfo=dict(name='local_spectator',version='0.8.1',
                     title='Local Spectator'),capabilities={'experimentalApi':False}))
            self.send(dict(method='initialized'))
            account=self.rpc('account/read',{'refreshToken':False}).get('account') or {}
            if account.get('type')!='chatgpt':
                raise Pause('subscription_not_verified')
            self.meta.update(auth='chatgpt',plan=account.get('planType'))
            self.refresh()
            return self
        except BaseException:
            self.close()
            raise

    def read(self):
        try:
            for line in self.proc.stdout:
                self.inbox.put(json.loads(line),timeout=2)
        except (OSError,ValueError,queue.Full):
            pass
        finally:
            try:
                self.inbox.put(None,timeout=1)
            except queue.Full:
                pass

    def send(self,obj):
        self.proc.stdin.write((json.dumps(obj,ensure_ascii=False)+'\n').encode())
        self.proc.stdin.flush()

    def recv(self,deadline):
        while time.perf_counter()<deadline:
            if self.stop():
                raise Pause('cancelled')
            if self.active_turn and self.interrupt.is_set() and not self.interrupt_sent:
                self.seq+=1
                self.send(dict(method='turn/interrupt',id=self.seq,
                               params=dict(threadId=self.thread,turnId=self.active_turn)))
                self.interrupt_sent=True
            try:
                m=self.inbox.get(timeout=.1)
            except queue.Empty:
                continue
            if m is None:
                raise Pause('server_disconnected')
            if 'method' in m and 'id' in m:
                self.send(dict(id=m['id'],error=dict(code=-32601,message='No player tools')))
                raise Pause('server_request_refused')
            if m.get('method')=='account/rateLimits/updated':
                q=quota(m['params'])
                self.meta['quota'].update({k:v for k,v in q.items() if v is not None})
            if m.get('method')=='item/started':
                kind=m['params']['item']['type']
                if kind not in ('userMessage','agentMessage','reasoning','contextCompaction'):
                    raise Pause('tool_refused_'+kind)
            return m
        raise Pause('timeout')

    def rpc(self,method,params,deadline=None):
        self.seq+=1
        self.send(dict(method=method,params=params,id=self.seq))
        end=deadline or time.perf_counter()+18
        while True:
            m=self.recv(end)
            if m.get('id')==self.seq:
                if 'error' in m:
                    raise Pause(method+'_failed_'+str(m['error'].get('code')))
                return m['result']

    def refresh(self,deadline=None):
        self.meta['quota']=quota(self.rpc('account/rateLimits/read',{'excludeResetCreditDetails':False},deadline))
        return self.meta['quota']

    def start(self, instructions=PERSONA, efforts=('none','low')):
        guard(self.meta['quota'])
        listed=self.rpc('model/list',dict(limit=100,includeHidden=True))['data']
        target=next((m for m in listed if m['model']==MODEL or m['id']==MODEL),None)
        if not target:
            raise Pause('Terra_not_listed')
        levels=[r['reasoningEffort'] for r in target['supportedReasoningEfforts']]
        self.effort=next((x for x in efforts if x in levels),None)
        if not self.effort:
            raise Pause('effort_unavailable')
        result=self.rpc('thread/start',dict(cwd=self.cwd,model=MODEL,modelProvider='openai',
             sandbox='read-only',approvalPolicy='never',ephemeral=True,baseInstructions=instructions,
             config={'model_reasoning_effort':self.effort,'web_search':'disabled'}))
        self.thread=result['thread']['id']
        self.previous_usage=None
        self.meta.update(model=result['model'],provider=result['modelProvider'],
                         effort=result.get('reasoningEffort'),sandbox=result['sandbox']['type'],
                         effortOptions=levels,requested=self.effort)
        if (result['model']!=MODEL or result['modelProvider']!='openai' or result['sandbox']['type']!='readOnly'
                or result.get('reasoningEffort')!=self.effort):
            raise Pause('thread_configuration_mismatch')

    def decide(self,view,deadline,log,*,reserve=None,image=None,contract=None):
        end=min(deadline,time.perf_counter()+30)
        guard(self.refresh(end))
        if self.interrupt.is_set():
            raise Pause('superseded')
        if self.stop() or end-time.perf_counter()<.4:
            raise Pause('expired')
        schema=dict(type='object',required=list(FIELDS),additionalProperties=False,
                    properties={k:{'type':'string'} for k in FIELDS})
        schema['properties']['action']['enum']=list(view['options'])
        if contract is not None:
            schema=contract.schema
        n=allocate(ROOT/'stage8a-budget.sqlite3') if reserve is None else reserve()
        start=time.perf_counter()
        log('request',n=n,model=MODEL,effort=self.effort,quota=self.meta['quota'],view=view)
        self.usage_event={}
        self.interrupt_sent=False
        try:
            answer,p=self._turn(view,image,schema,end,contract)
        except Exception as exc:
            usage,self.previous_usage=usage_delta(self.usage_event,self.previous_usage)
            log('failure',n=n,elapsed=time.perf_counter()-start,usage=usage,error=type(exc).__name__)
            raise
        finally:
            self.active_turn=None
        elapsed=time.perf_counter()-start
        usage,self.previous_usage=usage_delta(self.usage_event,self.previous_usage)
        log('reply',n=n,elapsed=elapsed,usage=usage,answer=answer,quota=self.meta['quota'],
            model=MODEL,effort=self.effort,server_ms=p['turn'].get('durationMs'))
        guard(self.meta['quota'])
        return answer,elapsed

    def _turn(self,view,image,schema,end,contract):
        inputs=[dict(type='text',text=json.dumps(view,ensure_ascii=False,separators=(',',':')))]
        if image is not None:
            inputs.append(dict(type='localImage',path=str(image)))
        turn=self.rpc('turn/start',dict(threadId=self.thread,model=MODEL,effort=self.effort,
                      approvalPolicy='never',outputSchema=schema,input=inputs),end)['turn']['id']
        msg=None
        self.active_turn=turn
        while True:
            m=self.recv(end)
            event=m.get('method')
            p=m.get('params') or {}
            if p.get('threadId',self.thread)!=self.thread or p.get('turnId',turn)!=turn:
                continue
            if event=='model/rerouted':
                raise Pause('model_rerouted')
            if event=='thread/tokenUsage/updated':
                if p.get('turnId')==turn and isinstance(p.get('tokenUsage'),dict):
                    self.usage_event=p['tokenUsage']
            if event=='item/completed' and p['item']['type']=='agentMessage':
                msg=p['item']['text']
            if event=='error' and not p.get('willRetry'):
                raise Pause('subscription_or_network_error')
            if event=='turn/completed' and p['turn']['id']==turn:
                if self.interrupt_sent and p['turn']['status'] in ('interrupted','completed'):
                    raise Pause('superseded')
                if p['turn']['status']!='completed':
                    raise Pause('turn_'+p['turn']['status'])
                break
        answer=contract.parse(msg) if contract is not None else validate(msg,view['options'])
        return answer,p

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def close(self):
        if self.proc:
            try:
                self.proc.stdin.close()
            except OSError:
                pass
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                self.proc.wait(5)
            self.reader.join(2)
            self.proc.stdout.close()
            if getattr(self,'job',None):
                self.job.Close()

    def __exit__(self,*args):
        self.close()


if __name__=='__main__':
    with Server() as srv:
        print(srv.meta,flush=True)
        srv.start()
        print(srv.meta,flush=True)
