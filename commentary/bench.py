"""Original narrative fixtures plus phase-6 vision, navigation and QTE workload."""
import argparse
import json
import random
import threading
import time
from collections import Counter
from pathlib import Path

import psutil

from navlab.evaluate import Trial
from qte.bench import monitor, stats
from vision.capture import emergency
from .events import ChatSchedule, Dialogue, EventReader
from .memory import Memory, recover
from .queue import Line, SpeechQueue
from .speech import Kokoro, WindowsSpeech, WavePlayer, sentences, wav_bytes

OUT = Path("phase7-results")
SAMPLES = {
    "chat": "这地方挺安静的。我先转一圈，看看门外是不是还有路。",
    "tense": "等一下，有动静！先稳住。好，刚才那一下差点没按上。",
    "humor": "我又回到这张桌子了。都说人工智能记性好，看来我得先认个门。",
    "reflect": "她把钥匙交给了我。我当时以为那是信任，现在想想，也可能只是她别无选择。",
}
STORY = (
    ("explore", "墙上的灯还亮着。这个档案馆可能还在值班，我先往里看看。"),
    ("dialogue", "门后是备份间，请等指示灯熄灭。"),
    ("clue", "门牌和便签上的号码对上了。这张便签应该不是随手扔在这儿的。"),
    ("failure", "刚刚那一步迈早了。先退回来，别和这张桌子较劲。"),
    ("lost", "两扇门长得一模一样。刚才那边有盏矮灯，我拿它当路标。"),
    ("escaped", "好，绕出来了。我刚才还真被一个柜子给难住了。"),
    ("choice", "我选先征求她的同意。这些档案里有她的名字，她应该知道我打算做什么。"),
    ("chapter_end", "这一段先到这里。便签是谁留的，还得找机会问问。"),
)


def samples(synth):
    root = OUT / "samples"
    root.mkdir(parents=True, exist_ok=True)
    times = []
    import numpy as np
    for voice in synth.voices:
        parts = []
        for name, text in SAMPLES.items():
            start = time.perf_counter()
            chunks = []
            for part in sentences(text):
                audio, rate = synth.synthesize(part, voice, 1.)
                chunks.append(audio)
            times.append((voice, name, time.perf_counter() - start))
            parts.extend(chunks + [np.zeros(int(rate * .45))])
        (root / f"{voice}.wav").write_bytes(wav_bytes(np.concatenate(parts), rate, .86))
    engine = type(synth).__name__.lower()
    (root / f"{engine}-synthesis.json").write_text(json.dumps(times), encoding="utf8")


def entry(key, category, kind, text, confidence=1.):
    return dict(key=key, category=category, kind=kind, text=text, confidence=confidence)


def run_trial(seed, receive=lambda trial, events: None):
    reader = EventReader()
    trial = Trial(seed, True)
    try:
        while True:
            done = trial.step()
            events = reader.drain(trial.pilot)
            receive(trial, events)
            if done:
                return trial.qte_delay
    finally:
        trial.close()


def benchmark(duration, audible=False, engine="kokoro"):
    OUT.mkdir(exist_ok=True)
    run_id = str(time.time_ns())
    stem = "simulation" if engine == "kokoro" else "windows-simulation"
    path = OUT / f"{stem}.sqlite3"
    db = Memory(path, run_id)
    samples_tts = Kokoro() if engine == "kokoro" else WindowsSpeech()
    baseline = {}
    seeds = list(range(76000, 76016))
    for seed in seeds:
        baseline[seed] = run_trial(seed)
    scene = "灯塔档案馆"
    checkpoint = {"goal": "查清便签的来历", "chapter": "值班室"}
    db.save([entry("guide", "relationship", "fact", "值班员明确说她负责备份间"),
             entry("goal", "goal", "fact", checkpoint["goal"]),
             entry("note", "clue", "unverified", "留下便签的人尚不清楚", .4)],
            scene, "simulator", "opening", checkpoint)

    def record(line):
        played = Memory(path, run_id)
        try:
            played.save([entry(str(time.time_ns()), "commentary", "fact", line.text)],
                        line.scene, "observation", "playback_completed")
        finally:
            played.close()

    def store(reading, index):
        kind, text = reading
        book = {
            "chapter_end": entry("chapter", "chapter", "fact", "值班室结束，便签来源仍未知"),
            "choice": entry("choice", "choice", "fact", "征求同意后，值班员允许查看备份间"),
            "clue": entry("clue", "clue", "fact", "便签号码与门牌号码相同"),
        }
        if kind in book:
            db.save([book[kind]], scene, "simulator", f"story-{index}", checkpoint)

    with_audio = []
    gpu = []
    finished = threading.Event()
    threading.Thread(target=monitor, args=(finished, gpu), daemon=True).start()
    process = psutil.Process()
    process.cpu_percent()
    peak_rss = process.memory_info().rss
    speech = SpeechQueue(samples_tts, WavePlayer(OUT, audible), emergency, record)
    speech.voice = next(iter(samples_tts.voices))
    dialogue = Dialogue()
    scheduler = ChatSchedule()
    events_seen = Counter()
    randomizer = random.Random(7)
    start = time.monotonic()
    next_beat = start
    next_story = start
    next_backup = start + 60
    scene_visits = 0
    index = 0
    blocked_until = -1

    def on_frame(trial, events):
        for event in events:
            events_seen[event["kind"]] += 1
        if events and any(event["kind"] == "sudden" for event in events):
            now = time.monotonic()
            speech.submit(Line("刚才的提示来得真突然。", "urgent", scene, now + 4, "紧张"))
        if not trial.engine.armed and trial.engine.reason == "F12":
            speech.stop()
        if speech.dialogue:
            with speech.cv:
                if speech.current is not None and time.monotonic() > blocked_until + .06:
                    # The audio worker may still be in inference. An invalidated generation
                    # must never begin audible playback after that inference returns.
                    events_seen["dialogue_overlap_worker"] += 1

    try:
        while time.monotonic() < start + duration and not speech.stopped:
            now = time.monotonic()
            if now >= next_story:
                kind, text = STORY[index % len(STORY)]
                if kind in ("dialogue", "choice"):
                    blocked_until = now + 3
                store((kind, text), index)
                rank = {"clue": "clue", "failure": "urgent", "choice": "choice",
                        "chapter_end": "choice", "explore": "chat"}.get(kind, "explore")
                active = dialogue.update(scene, {"subtitles": [text] if kind == "dialogue" else [],
                                                  "ui": kind if kind == "choice" else None}, now)
                speech.context(scene, active)
                if kind == "choice":
                    speech.submit(Line(text, rank, scene, now + 12, "沉思"))
                elif kind != "dialogue" and scheduler.admit(now, str(index), True,
                        len(speech.status()["pending"]), active, speech.density, rank):
                    speech.submit(Line(text, rank, scene, now + (6 if rank == "chat" else 10)))
                    scheduler.finish(3.)
                index += 1
                next_story = now + randomizer.uniform(5, 9)
            active = dialogue.update(scene, {"ui": "dialogue" if now < blocked_until else None}, now)
            speech.context(scene, active)
            if now >= next_beat:
                seed = seeds[scene_visits % len(seeds)]
                value = run_trial(seed, on_frame)
                if value is not None:
                    with_audio.append((seed, value))
                scene_visits += 1
                peak_rss = max(peak_rss, process.memory_info().rss)
                next_beat = now + 2
            if now >= next_backup:
                db.backup(OUT / f"{stem}.backup.sqlite3")
                (OUT / f"{stem}.summary.json").write_text(
                    json.dumps(db.restore(), ensure_ascii=False, indent=2), encoding="utf8")
                next_backup = now + 60
            time.sleep(.015)
    finally:
        speech.close()
        finished.set()
    elapsed = time.monotonic() - start
    expected = db.restore()
    db.backup(OUT / f"{stem}.backup.sqlite3")
    db.close()
    restored = Memory(path, run_id)
    reopened = restored.restore() == expected
    restored.close()
    restored_path = OUT / f"recovered-{run_id}.sqlite3"
    recover(OUT / f"{stem}.backup.sqlite3", restored_path)
    restored = Memory(restored_path, run_id)
    recovered = restored.restore() == expected
    restored.close()
    result = dict(run=run_id, requested_s=duration, elapsed_s=elapsed, trials=scene_visits,
                  story_events=index, game_event_counts=events_seen,
                  playback="Windows speakers" if audible else "paced null output",
                  resource_cpu_one_core=process.cpu_percent(),
                  resource_peak_rss_mib=round(peak_rss / 2**20, 2), gpu=gpu,
                  qte_baseline_ms=stats([x for x in baseline.values() if x is not None]),
                  qte_concurrent_ms=stats([x for _, x in with_audio]), qte_trials=len(with_audio),
                  qte_paired_delta_ms=stats([x-baseline[s] for s,x in with_audio if baseline[s] is not None]),
                  audio_first_ms=stats([x*1000 for x in speech.latency]),
                  audio_segment_synthesis_ms=stats([x*1000 for x in speech.synthesis]),
                  audio=speech.status(), reopened=reopened, recovered=recovered,
                  restored_records=len(expected["entries"]))
    result["engine"] = engine
    suffix = "" if engine == "kokoro" else "-windows"
    (OUT / f"bench-{duration}{suffix}.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=0)
    parser.add_argument("--samples", action="store_true")
    parser.add_argument("--audible", action="store_true")
    parser.add_argument("--engine", choices=("kokoro","windows"), default="kokoro")
    args = parser.parse_args()
    if args.samples:
        samples(Kokoro() if args.engine == "kokoro" else WindowsSpeech())
    if args.seconds > 0:
        benchmark(args.seconds, args.audible, args.engine)
