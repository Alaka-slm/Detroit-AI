"""Restart the same simulation after a quota stop, without a subscription call."""
import json
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import patch
from .main import Run,Mock,ROOT,Pause


def test():
    folder=ROOT/('resume-'+str(time.time_ns()))
    for step in ['first','second']:
        subprocess.run([sys.executable,'-m','play.resume_probe',str(folder),step],check=True,timeout=40)
    rows=[json.loads(line) for line in (folder/'events.jsonl').read_text(encoding='utf8').splitlines()]
    sessions=[r for r in rows if r['kind']=='resume_check']
    assert [r['view']['round'] for r in sessions]==[1,2,2,3]
    assert sessions[1]['view']['screen']==sessions[2]['view']['screen']
    assert sessions[2]['view']['previous_goal']=='保留上次的判断'
    assert [r['key'] for r in rows if r['kind']=='press']==['A','B']
    assert len({r['event'] for r in rows if r['kind']=='press'})==2
    print('restart passed',folder)


def run(folder,step):
    def decide(self,view,deadline,log):
        log('resume_check',view=view)
        if view['round']>=(2 if step=='first' else 3):
            raise Pause('quota_reserve')
        return dict(action='A' if step=='first' else 'B',goal='保留上次的判断',
                    memory='记住当前观察',commentary=''),0.
    with patch.object(Mock,'decide',decide):
        assert Run(folder=folder,pace=.1).execute()=='quota_reserve'


if __name__=='__main__':
    if len(sys.argv)==1:
        test()
    else:
        run(Path(sys.argv[1]),sys.argv[2])
