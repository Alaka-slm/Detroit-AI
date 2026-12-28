"""Event annotations are supplied by observers. Never infer story from a sound."""
import hashlib
import json
import wave

import numpy as np

from .vivian import OUT, RATE

BANK = {
    'sudden': ('哎，等一下！','哇，吓我一跳！','哎哟，来得好突然！'),
    'near_timeout': ('快快快！','稳住，稳住！','哎，还来得及吗？'),
    'confused': ('嗯？怎么回事？','这就奇怪了。','欸，不太对啊。'),
    'thinking': ('让我捋一捋。','嗯，我想想。'),
    'funny': ('哈哈，这也行？','好嘛，给我整笑了。','哈哈，有点意思。'),
    'lost': ('我这是走哪儿了？','等等，我好像迷路了。','方向感又下线了。'),
    'new_clue': ('嗯？有线索。','哎，这个得记一下。','等等，有发现！'),
    'failure': ('哎，失误了。','糟糕，没弄好。','这下尴尬了。'),
    'escaped': ('呼，总算出来了。','好，脱困了！','哎哟，可算绕出来了。'),
    'hesitant': ('呃，先等等。','这可有点难选。'),
    'impressed': ('哇，真没想到！','哇哦，厉害了。'),
}
CACHE = OUT / 'cache'


def cue(samples):
    """Drop only the low-level lead-in, retaining a 45 ms consonant guard."""
    frames = samples[:len(samples)//120*120].reshape(-1,120)
    active = np.flatnonzero(np.mean(frames**2, axis=1) > .002**2)
    if not len(active):
        raise ValueError("empty reaction")
    return samples[max(0, int(active[0])-9)*120:]


def records():
    for kind, lines in BANK.items():
        for index, text in enumerate(lines):
            yield f'{kind}-{index}', kind, text


def cached_pcm(text, folder=CACHE):
    """Read only a clip whose words match the current commentary exactly."""
    key=next((key for key,_,line in records() if line==text.strip()),None)
    if key is None:
        return None
    try:
        path=folder/(key+'.wav')
        if not 44<=path.stat().st_size<=RATE*2*5+1024:
            return None
        data=path.read_bytes()
        row=json.loads((folder/'manifest.json').read_text(encoding='utf8'))[key]
        if (row['text'],row['voice'],row['sha256'])!=(text.strip(),'Vivian',hashlib.sha256(data).hexdigest()):
            return None
        import io
        with wave.open(io.BytesIO(data)) as f:
            if (f.getframerate(),f.getsampwidth(),f.getnchannels())==(RATE,2,1):
                return f.readframes(f.getnframes())
    except (OSError,ValueError,KeyError,wave.Error):
        return None
    return None


def load_bank(folder=CACHE):
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf8'))
    bank = {}
    for key, kind, text in records():
        path = folder / (key+'.wav')
        row = manifest[key]
        if (row['text'], row['voice'], row['sha256']) != (
                text, 'Vivian', hashlib.sha256(path.read_bytes()).hexdigest()):
            raise ValueError(f'invalid Vivian cache {key}')
        with wave.open(str(path), 'rb') as f:
            if (f.getframerate(), f.getsampwidth(), f.getnchannels()) != (RATE,2,1):
                raise ValueError(f'wrong cache format {key}')
            data = np.frombuffer(f.readframes(f.getnframes()),'<i2').astype('f')/32768
        if not .35 <= len(data)/RATE <= 5 or abs(data).max() < .01:
            raise ValueError(f'check clip {key}')
        bank.setdefault(kind, []).append((text, cue(data)))
    return bank
