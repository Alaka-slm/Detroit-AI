"""Assemble validated batches into one audition per preset."""
import json
from pathlib import Path

import numpy as np
import soundfile as sf

from .fixtures import ROOT, VOICES


def assemble():
    auditions = ROOT / "auditions"
    batches = sorted(auditions.glob("0.6B-native-q8*/metrics.json"))
    output = auditions / "Qwen3-TTS-0.6B"
    output.mkdir(exist_ok=True)
    selected = {}
    for path in batches:
        data = json.loads(path.read_text(encoding="utf8"))
        for item in data.get("clips", []):
            filename = path.parent / f"{item['id']}.wav"
            if filename.is_file():
                selected[item["id"]] = filename, item, path
    manifest = []
    for voice in VOICES:
        audio_parts = []
        complete = True
        rate = None
        for index in range(1,6):
            name = f"{voice}-{index:02d}"
            if name not in selected:
                print(f"Missing {name}")
                complete = False
                continue
            filename, item, metrics = selected[name]
            samples, hz = sf.read(filename, dtype="float32")
            if samples.ndim != 1 or len(samples) < hz / 3 or not np.isfinite(samples).all():
                raise ValueError(f"Invalid audio: {filename}")
            if rate is not None and rate != hz:
                raise ValueError(f"Inconsistent sample rate: {filename}")
            rate = hz
            audio_parts.append(samples)
            manifest.append({**item,"source":str(filename),"metrics":str(metrics)})
        if complete:
            gap = np.zeros(int(.85 * rate), dtype=np.float32)
            combined = np.concatenate([segment for index,samples in enumerate(audio_parts)
                                       for segment in ((gap,samples) if index else (samples,))])
            sf.write(output / f"{voice}.wav", combined, rate, subtype="PCM_16")
            print(f"{voice}: {len(combined)/rate:.2f} s, five clips")
    (output / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                          encoding="utf8")
    if len(manifest) != 10:
        raise SystemExit(1)


if __name__ == "__main__":
    assemble()
