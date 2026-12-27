import json
import sys
from commentary.vivian import Resident, OUT, wav
from .fixtures import TEXTS


def bench(spec):
    threads, stream, count = map(int, spec.split('-'))
    folder = OUT / spec
    folder.mkdir(exist_ok=True, parents=True)
    opts = {0:('mem_saver=true',),1:('mem_saver=true',),2:(),3:('packed_projections=true',),
            4:('stream_decoder=stateful',),5:('conv_weight_type=f16',)}
    with Resident(threads, stream in (1,4), opts[stream]) as service:
        stats = dict(ready=service.ready, port=service.port, resources=service.resources, clips=[])
        try:
            for i in range(count):
                pcm, info = service.generate(TEXTS[i%5], 701+i%5)
                wav(folder / f'{i}.wav', pcm)
                stats['clips'].append(info)
                print(spec, i, *(round(info[k],3) for k in ('elapsed','first','audio','rtf')), flush=True)
        finally:
            stats['reason'] = service.reason
            (folder / 'run.json').write_text(json.dumps(stats, ensure_ascii=False), encoding='utf8')


if __name__ == '__main__':
    for spec in sys.argv[1:]:
        try:
            bench(spec)
        except (RuntimeError, ValueError) as exc:
            print(spec, exc, flush=True)
