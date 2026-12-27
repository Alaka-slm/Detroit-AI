"""Post-run analysis. Reads completed logs, never consulted by the player."""
import json
from collections import Counter
from pathlib import Path
import numpy as np
from qte.bench import stats

ROOT=Path(__file__).resolve().parents[1]/'phase8-results'


def summarize(folder):
    rows=[json.loads(s) for s in (folder/'events.jsonl').read_text(encoding='utf8').splitlines()]
    def get(kind):
        return [r for r in rows if r['kind']==kind]
    time=get('finish')[0]['at'] if get('finish') else get('end')[0]['elapsed']
    samples=get('sample')
    walks=get('walk')
    lines=get('speech')
    synth=get('closed')[-1]['synthesis']
    gaps=[b-a for a,b in zip([0]+[l['at']+l['seconds'] for l in lines],
                             [l['at'] for l in lines]+[time])]
    usage=Counter()
    for r in get('reply'):
        usage.update(r.get('usage') or {})
    report=dict(seconds=time,counts=Counter(r['kind'] for r in rows),usage=usage,
         response=stats([r['elapsed'] for r in get('reply')]),navigation=Counter(r['result'] for r in walks),
         qte_ms=stats([v for r in walks for v in r['qte']]),qte_count=sum(len(r['qte']) for r in walks),
         movement_ms=stats([v for r in walks for v in r['latencies']]),
         buttons_ms=stats([r['ms'] for r in get('press')]),ocr_ms=stats([r['ms'] for r in get('ocr')]),
         audio=get('closed')[-1]['stats']['stats'],per_minute=round(60*len(lines)/time,2),
         silence_s=round(max(gaps),2),generation=stats([r[1] for r in synth]),
         rtf=sum(r[1] for r in synth)/sum(r[2] for r in synth) if synth else None,
         frames=(get('end') or samples)[-1]['frames'],rss_delta=samples[-1]['rss']-samples[0]['rss'],
         gpu=stats([r['gpu'][0] for r in samples if r['gpu']]),vram=stats([r['gpu'][1] for r in samples if r['gpu']]),
         volume=sorted({r['gain'] for r in lines}),shutdown_threads=get('closed')[-1]['threads_alive'])
    for name in ['cpu','voice_cpu','threads','voice_threads','rss','voice_rss','handles','voice_handles','free','ocr_q','db_q']:
        vs=[r[name] for r in samples]
        report[name]=[round(x,2) for x in (min(vs),np.mean(vs),max(vs),vs[0],vs[-1])]
    report['cpu_combined']=stats([r['cpu']+r['voice_cpu'] for r in samples])
    (folder/'metrics.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')
    print(folder.name,json.dumps(report,ensure_ascii=False))
    if get('reply'):
        for r,p in zip(get('reply'),get('press')):
            u=r['usage']
            print(r['n'],round(r['elapsed'],3),u['inputTokens'],u['cachedInputTokens'],u['outputTokens'],p['option'],
                  r['answer']['commentary'],any(l['text']==r['answer']['commentary'] for l in lines))
        print([(r['at'],r['origin'],r['seconds']) for r in lines])
        print('progress',[(r['quota']['primary']['usedPercent'],r['quota']['secondary']['usedPercent']) for r in get('request')])


if __name__=='__main__':
    summarize(ROOT/'player')
    summarize(next(ROOT.glob('soak-*/')))
