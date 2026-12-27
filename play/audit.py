"""Post-run evaluator. Never imported by main, panel, player or runtime."""
import json
import sqlite3
from pathlib import Path

from .harbor import page

ROOT=Path(__file__).resolve().parents[1]/'phase8-results'/'player'


def audit():
    records=[json.loads(line) for line in (ROOT/'events.jsonl').read_text(encoding='utf8').splitlines()]
    assert records[-1]['kind']=='closed'
    def rows(kind):
        return [row for row in records if row['kind']==kind]
    history=json.loads((ROOT/'sim-private.json').read_text(encoding='utf8'))['history']
    press,reply,requests,ocr=map(rows,('press','reply','request','ocr'))
    assert len(press)==len(reply)==len(requests)==len(history)==10 and len(ocr)==11
    for i,outcome in enumerate(history):
        previous,question,options=page(history[:i],0)
        shown=requests[i]['view']
        assert shown['screen'][1:]==[previous,question]
        assert shown['options']==dict(zip('ABX',options))
        assert press[i]['key']==reply[i]['answer']['action']==outcome['key']
        assert press[i]['option']==shown['options'][outcome['key']]
        assert ocr[i+1]['lines'][1]==outcome['result']
    gates=rows('gate')
    spoken=rows('speech')
    assert all(s['gain']>0 for s in spoken)
    overlap=sum(s['at']<g['at']+g['quiet_for'] and s['at']+s['seconds']>g['at']
                for s in spoken for g in gates if g['quiet_for']>0)
    db=sqlite3.connect((ROOT/'memory.sqlite3').as_uri()+'?mode=ro',uri=True)
    try:
        assert db.execute('PRAGMA integrity_check').fetchone()[0]=='ok'
        assert db.execute("SELECT count(*) FROM memory WHERE category='choice'").fetchone()[0]==10
        assert db.execute("SELECT count(*) FROM memory WHERE category='commentary'").fetchone()[0]==len(spoken)
    finally:
        db.close()
    result=dict(turns=len(reply),observed_results=len(history),speech=len(spoken),gate_overlap=overlap)
    (ROOT/'audit.json').write_text(json.dumps(result,indent=2))
    print(result)


if __name__=='__main__':
    audit()
