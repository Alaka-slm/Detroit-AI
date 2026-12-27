"""Generate a fixed, auditable, original 30-clip reaction bank."""
import hashlib
import json
import sys

import numpy as np

from commentary.reactions import CACHE, load_bank, records
from commentary.vivian import Resident, wav


def build(threads):
    CACHE.mkdir(exist_ok=True, parents=True)
    path = CACHE/'manifest.json'
    manifest = json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
    with Resident(threads) as service:
        for i,(key,kind,text) in enumerate(records()):
            dest = CACHE/(key+'.wav')
            if key in manifest and manifest[key]['text']==text and dest.exists() and (
                    hashlib.sha256(dest.read_bytes()).hexdigest() == manifest[key]['sha256']):
                continue
            for attempt in range(3):
                pcm, row = service.generate(text, 1700+i+attempt*100)
                samples = np.frombuffer(pcm,'<i2').astype('f')/32768
                if .35 <= row['audio'] <= 5 and abs(samples).max() >= .01:
                    break
            else:
                raise ValueError(key)
            wav(dest, pcm)
            manifest[key] = dict(**row, voice='Vivian', kind=kind, threads=threads,
                                 sha256=hashlib.sha256(dest.read_bytes()).hexdigest())
            path.with_suffix('.pending').write_text(json.dumps(manifest, ensure_ascii=False, indent=2),encoding='utf8')
            path.with_suffix('.pending').replace(path)
            print(key, round(row['audio'],2),round(row['rtf'],2),flush=True)
        (CACHE/'resources.json').write_text(json.dumps(service.resources))
    assert sum(map(len,load_bank().values())) == 30


if __name__ == '__main__':
    build(int(sys.argv[1]))
