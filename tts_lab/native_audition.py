"""Run official audio.cpp CPU binary on Qwen CustomVoice presets, offline."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import time

import numpy as np
import psutil
import soundfile as sf

from .fixtures import MIB, ROOT, STYLES, TEXTS, VOICES


def run(size, smoke=False, selected_voice=None, selected_indices=(), gguf=None):
    binary = (ROOT / "audiocpp/audiocpp_cli.exe").resolve()
    checkpoint = (ROOT / ("models/Qwen3-TTS-12Hz-0.6B-CustomVoice" if size == "0.6B"
                         else "models/audiocpp-1.7B/qwen3-tts-12hz-1.7b-customvoice-q8_0.gguf")).resolve()
    if gguf:
        checkpoint = gguf.resolve()
    if not checkpoint.exists():
        raise FileNotFoundError(checkpoint)
    suffix = "-gguf" if gguf else ""
    suffix += "-smoke" if smoke else ""
    if selected_voice:
        suffix += "-" + selected_voice.lower() + "-" + "-".join(str(i) for i in selected_indices)
    work = (ROOT / "auditions" / f"{size}-native-q8{suffix}").resolve()
    work.mkdir(parents=True, exist_ok=True)
    requests = []
    voices = (selected_voice,) if selected_voice else (VOICES[:1] if smoke else VOICES)
    for voice in voices:
        for index, text in enumerate(TEXTS[:1] if smoke else TEXTS):
            if selected_indices and index + 1 not in selected_indices:
                continue
            style = STYLES[index] if size == "1.7B" else ""
            request = {"id":f"{voice}-{index+1:02d}","text":text,"language":"zh",
                       "seed":701+index,"speaker":voice,"instruct":style,"max_tokens":320,
                       "options":{"speaker":voice,"instruct":style,"max_tokens":"320"}}
            requests.append(request)
    request_file = work / "requests.json"
    request_file.write_text(json.dumps({"requests":requests}, ensure_ascii=False, indent=2), encoding="utf8")

    argv = [str(binary), "--task","tts", "--family","qwen3_tts", "--model",str(checkpoint),
            "--backend","cpu", "--threads","4",
            "--request-sequence",str(request_file), "--out-dir",str(work),
            "--metrics", "--session-option","qwen3_tts.mem_saver=true",
            "--batch-manifest-out",str(work / "batch.json")]
    if size == "0.6B" and not gguf:
        argv.extend(["--session-option","qwen3_tts.weight_type=q8_0"])
    rss, gpu, available, arrivals = [], [], [], {}
    start = time.perf_counter()
    detail = {}
    min_ram_guard_mib = 740
    samples_in_guard = 0
    stop_reason = None
    timeout = 140 if smoke else 850
    with (work/"stdout.log").open("wb") as stdout, (work/"stderr.log").open("wb") as stderr:
        process = subprocess.Popen(argv, stdout=stdout, stderr=stderr, creationflags=subprocess.CREATE_NO_WINDOW)
        observed = psutil.Process(process.pid)
        next_gpu = 0.
        try:
            while process.poll() is None:
                now = time.perf_counter()
                try:
                    rss.append(observed.memory_info().rss / MIB)
                except psutil.NoSuchProcess:
                    break
                available.append(psutil.virtual_memory().available / MIB)
                samples_in_guard = samples_in_guard + 1 if available[-1] < min_ram_guard_mib else 0
                if now >= next_gpu:
                    next_gpu = now + 3
                    try:
                        result = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.used",
                            "--format=csv,noheader,nounits"], timeout=2,
                            creationflags=subprocess.CREATE_NO_WINDOW)
                        gpu.append(int(result.decode().splitlines()[0]))
                    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
                        pass
                for req in requests:
                    filename = work / f"{req['id']}.wav"
                    if filename.exists() and filename.stat().st_size > 44:
                        arrivals.setdefault(req["id"], round((now - start)*1000, 2))
                if now - start > timeout or samples_in_guard >= 8:
                    stop_reason = "time budget" if now - start > timeout else "available RAM floor"
                    process.terminate()
                    break
                time.sleep(.12)
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(5)
    console = (work/"stdout.log").read_text(encoding="utf8", errors="replace")
    for name, key, value in re.findall(r"metrics\[([^]]+)\]\.([a-z_]+)[=:]\s*([0-9.e+-]+)", console):
        detail.setdefault(name, {})[key] = float(value)
    clips = []
    for voice in VOICES:
        group = []
        rate = None
        for request in requests:
            name = request["id"]
            file = work / f"{name}.wav"
            if not name.startswith(voice + "-") or not file.exists():
                continue
            audio, rate = sf.read(file, dtype="float32")
            if audio.ndim != 1 or audio.size < rate / 3 or not np.isfinite(audio).all() or np.abs(audio).max() < .005:
                continue
            group.append(audio)
            clips.append({**request, "audio_s":round(len(audio)/rate, 4), "rate_hz":rate,
                          "wav_disk_ready_from_run_ms":arrivals.get(name), **detail.get(name, {})})
        if group:
            gap = np.zeros(int(.85 * rate), dtype=np.float32)
            sf.write(work / f"{voice}.wav", np.concatenate([item for index, audio in enumerate(group)
                     for item in ((gap,audio) if index else (audio,))]),rate,subtype="PCM_16")
    summary = dict(size=size, runtime="audio.cpp 0.9.9 CPU", code=process.returncode,
                   process_elapsed_s=round(time.perf_counter()-start, 4),
                   model_bytes=(checkpoint.stat().st_size if checkpoint.is_file() else
                                sum(p.stat().st_size for p in checkpoint.rglob("*") if p.is_file())),
                   peak_rss_mib=round(max(rss,default=0),2),
                   min_available_mib=round(min(available,default=0),2),
                   gpu_samples_mib=gpu, stop_reason=stop_reason, clips=clips)
    (work/"metrics.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(summary, ensure_ascii=True), flush=True)
    if len(clips) != len(requests) or process.returncode:
        raise RuntimeError(f"native synthesis incomplete; see {work}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("size", choices=("0.6B","1.7B"))
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--voice", choices=VOICES)
    parser.add_argument("--clips", type=int, nargs="+", choices=range(1,6))
    parser.add_argument("--gguf", type=Path)
    args = parser.parse_args()
    if bool(args.voice) != bool(args.clips):
        parser.error("--voice and --clips must be supplied together")
    run(args.size, args.smoke, args.voice, tuple(args.clips or ()), args.gguf)
