"""Export separate continuous and edited listening tracks from local PCM only."""
import json
import wave
from contextlib import ExitStack

import numpy as np

from commentary.reactions import load_bank
from commentary.vivian import OUT, RATE, ROOT, Resident, wav
from .broadcast import LIVE, STORY
from qte.bench import stats

BASE = ROOT/'auditions/0.6B-native-q8-gguf-vivian-1-2-3-4-5'


def read(path):
    with wave.open(str(path),'rb') as src:
        assert (src.getnchannels(),src.getsampwidth(),src.getframerate())==(1,2,RATE)
        return np.frombuffer(src.readframes(src.getnframes()),'<i2')


def export(name, parts):
    v = np.concatenate(parts)
    wav(OUT/(name+'.wav'),v.tobytes())
    print(name,len(v)/RATE)
    return len(v)/RATE


def compare():
    rows = {}
    for folder in sorted(OUT.glob('*/run.json')):
        info = json.loads(folder.read_text(encoding='utf8'))
        clips = info['clips']
        if not clips:
            continue
        match = [read(folder.parent/f'{i}.wav').tobytes()==read(BASE/f'Vivian-{i+1:02}.wav').tobytes()
                 for i in range(len(clips))]
        rows[folder.parent.name] = dict(rtf=sum(c['elapsed'] for c in clips)/sum(c['audio'] for c in clips),
             start=info['ready'],first=[round(c['first'],3) for c in clips],match=match,
             cpu=np.mean([r[3] for r in info['resources']]),rss=max(r[1] for r in info['resources']))
    for name, row in rows.items():
        print(name,round(row['rtf'],4),row['first'],row['match'],round(row['cpu'],2))
    (OUT/'comparison.json').write_text(json.dumps(rows,indent=2))
    for name,paths in (('before',[BASE/f'Vivian-{i+1:02}.wav' for i in range(5)]),
                       ('after',[OUT/'8-2-5'/f'{i}.wav' for i in range(5)])):
        track = []
        for path in paths:
            if track:
                track.append(np.zeros(int(RATE*.85),dtype='<i2'))
            track.append(read(path))
        export(name,track)


def summarize(data, folder=LIVE):
    gen = data['dynamic']
    proc = np.array(data['service'])
    load = np.array(data['load'])
    report = dict(duration=data['elapsed'],events=len(data['events']),submitted=sum(e['admitted'] for e in data['events']),
        generated=len(gen),rtf=sum(r[1] for r in gen)/sum(r[2] for r in gen),
        inference=stats([r[1] for r in gen]),audio=stats([r[2] for r in gen]),stats=data['stats'],
        cpu_avg=proc[:,3].mean(),cpu_peak=proc[:,3].max(),rss=proc[:,1].max(),free=proc[:,2].min(),
        sim_cpu=load[:,2].mean(),sim_rss=load[:,1].max(),pending_max=load[:,3].max(),
        waiting_fraction=load[:,4].mean(),busy_fraction=load[:,5].mean(),gpu=stats([r[1] for r in data['gpu']]))
    for key in ('baseline','concurrent'):
        rows = data[key]
        qte = [r['qte_ms'] for r in rows if r['qte_ms'] is not None]
        report[key] = dict(n=len(rows),arrived=sum(r['arrived'] for r in rows),
                           wall=stats([r['wall_ms'] for r in rows]),qte_n=len(qte),qte=stats(qte),
                           unsafe=sum(r['unauthorized']+r['expired'] for r in rows))
    for typ in ['cache','dynamic']:
        rows = [r for r in data['output'] if (r['origin']=='dynamic')==(typ=='dynamic')]
        report[typ] = dict(started=len(rows),done=sum(r['complete'] for r in rows),
                           latency_ms=stats([r['lag']*1000 for r in rows]))
    print(json.dumps(report,ensure_ascii=True))
    (folder/'summary.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf8')


def assemble():
    compare()
    gentle = OUT/'gentle'
    if (gentle/'results.json').exists():
        summarize(json.loads((gentle/'results.json').read_text(encoding='utf8')),gentle)
    data = json.loads((LIVE/'results.json').read_text(encoding='utf8'))
    summarize(data)
    source = {}
    realtime = np.zeros(round(RATE*data['elapsed']),dtype='<i2')
    for i,row in enumerate(data['output']):
        audio = read(LIVE/f'output-{i:02d}.wav')
        n = round(row['start']*RATE)
        cut = min(len(audio),len(realtime)-n,round((row['end']-row['start'])*RATE))
        realtime[n:n+cut] = audio[:cut]
        if row['origin']=='dynamic':
            source[row['text']] = audio
    export('wall-clock',[realtime])
    clips = load_bank()
    export('reaction-preview',[a for group in clips.values() for _,s in group for a in
                               ((s*32767).astype('<i2'),np.zeros(7800,'<i2'))])
    track, chapters, edited = [], [], []
    with ExitStack() as stack:
        synth = None
        for i,(fact,kind,text) in enumerate(STORY):
            chapters.append(dict(time=sum(map(len,track))/RATE,fact=fact,kind=kind,text=text))
            if kind:
                _,response = clips[kind].pop(0)
                track.extend([(response*32767).astype('<i2'),np.zeros(round(.21*RATE),'<i2')])
            if text not in source:
                path = LIVE/f'extra-{i}.wav'
                if not path.exists():
                    if synth is None:
                        synth = stack.enter_context(Resident(8))
                    wav(path,synth.generate(text)[0])
                source[text] = read(path)
                edited.append(i)
            track.extend([source[text],np.zeros(round((1.1 if i in {2,5,8,10,13,14} else .52)*RATE),'<i2')])
    seconds = export('tide-post-office',track)
    assert seconds>=120
    (OUT/'show.json').write_text(json.dumps(dict(seconds=seconds,offline_additions=edited,chapters=chapters),
                                          ensure_ascii=False,indent=2),encoding='utf8')


if __name__ == '__main__':
    assemble()
