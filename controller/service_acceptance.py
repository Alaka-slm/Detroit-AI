"""Real device continuity checks. Requires an inhibited resident service."""
from datetime import datetime
import json
import subprocess
import sys
import time

from .resident_client import Client, DIRECTORY
from .pad_service import status


def wait_released():
    start=time.perf_counter()
    until=start+1.5
    while time.perf_counter()<until:
        if status()['lease'] is None:
            return round((time.perf_counter()-start)*1000,2)
        time.sleep(.025)
    raise AssertionError('audit lease was not revoked')


def verify(current,baseline):
    for k in ('pid','service_id','created','slot','instance_ids','creates','detaches',
              'pnp_removals','non_neutral_writes','non_neutral_samples','xinput_transitions'):
        assert current[k]==baseline[k], (k, baseline[k], current[k])
    assert current['connected'] and current['inhibited'] and current['neutral']


def run():
    baseline=status()
    assert baseline['inhibited'] and baseline['connected'] and baseline['lease'] is None
    tag=datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    trace=DIRECTORY/f'acceptance-{tag}.jsonl'
    reader_path=DIRECTORY/f'xinput-{tag}.jsonl'
    with trace.open('x',encoding='utf8',buffering=1) as log, reader_path.open('x',encoding='utf8') as capture:
        def emit(event,**row):
            line=json.dumps(dict(at=datetime.now().astimezone().isoformat(),event=event,**row),ensure_ascii=False)
            log.write(line+'\n')
            print(line,flush=True)
        emit('baseline',**baseline)
        reader=subprocess.Popen([sys.executable,'-X','utf8','-m','controller.xinput_reader','--seconds','190'],
                                stdout=capture,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            for i in range(10):
                with Client() as c:
                    assert c.request('acquire',audit=True)['service_id']==baseline['service_id']
                    c.request('heartbeat')
                    c.request('release')
                verify(status(),baseline)
            emit('normal_reconnect',count=10)
            for iteration in range(2):
                code=("from controller.resident_client import Client\n"
                      "with Client() as c:\n"
                      " c.request('acquire',audit=True)\n"
                      " c.request('heartbeat')\n"
                      " c.request('release')\n")
                subprocess.run([sys.executable,'-c',code],check=True,
                               creationflags=subprocess.CREATE_NO_WINDOW)
                verify(status(),baseline)
            emit('clean_worker_restart',processes=2)
            with Client() as c, Client() as peer:
                c.request('acquire',audit=True)
                try:
                    peer.request('acquire',audit=True)
                except ValueError:
                    emit('mutual_exclusion_denied')
                else:
                    raise AssertionError('two clients were granted control')
                try:
                    c.request('state',issued=time.perf_counter_ns(),deadline=time.perf_counter_ns()+80_000_000,
                              buttons=['A'],left=[1,0],right=[0,0],lt=1,rt=1)
                except ValueError as err:
                    assert str(err)=='output locked'
                    emit('non_neutral_blocked')
                else:
                    raise AssertionError('non-neutral input allowed')
                for cause in ('planning_failed','planning_failed','model_timeout','low_confidence'):
                    assert c.request('neutral')['neutral']
                    c.request('heartbeat')
                    emit('neutral',scenario=cause)
                wait_ms=wait_released()
                try:
                    c.request('heartbeat')
                except ValueError:
                    emit('heartbeat_expiry',revoke_wait_ms=wait_ms)
                else:
                    raise AssertionError('old lease could be renewed')
            crash=("import os\nfrom controller.resident_client import Client\n"
                   "c=Client()\nc.request('acquire',audit=True)\nos._exit(17)\n")
            proc=subprocess.run([sys.executable,'-c',crash],creationflags=subprocess.CREATE_NO_WINDOW)
            assert proc.returncode==17
            emit('crashed_worker',returncode=proc.returncode,revoke_wait_ms=wait_released())
            began=time.perf_counter()
            while time.perf_counter()-began<180:
                time.sleep(min(5,max(0,180-(time.perf_counter()-began))))
                row=status()
                assert row['lease'] is None
                verify(row,baseline)
            emit('idle_complete',seconds=round(time.perf_counter()-began,3))
            with Client() as c:
                assert c.request('acquire',audit=True)['service_id']==baseline['service_id']
                c.request('heartbeat')
                c.request('release')
            final=status()
            verify(final,baseline)
            emit('final',**final)
            reader.wait(timeout=18)
        finally:
            if reader.poll() is None:
                reader.terminate()
                reader.wait(timeout=3)
    packets=[json.loads(line) for line in reader_path.read_text(encoding='utf8').splitlines()]
    occupied=[p for p in packets if p['slot']==baseline['slot']]
    assert occupied and all(p['code']==0 and not any(p[k] for k in
                           ('buttons','lt','rt','lx','ly','rx','ry')) for p in occupied),occupied
    print(json.dumps(dict(result='passed',trace=str(trace),reader=str(reader_path),
                          xinput_slot_reports=len(occupied)),ensure_ascii=False),flush=True)


if __name__=='__main__':
    run()

