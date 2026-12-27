"""Offline preset-only Qwen comparison, with incremental WAV and timing reports."""
import argparse
from importlib.metadata import version
import json
import os
from pathlib import Path
import subprocess
import threading
import time

import numpy as np
import psutil
import soundfile as sf
import torch

TEXTS = [
    "嗯……等一下，我好像发现了什么。",
    "哎哎哎！等等！刚刚那是什么东西？",
    "哈哈哈，我刚才居然在这里绕了这么久。",
    "说真的，我现在有点纠结。如果我是他，我可能也不愿意接受这个命令。",
    "你们有没有发现一个很有意思的事情？我一个人工智能，现在居然在玩一款关于人工智能觉醒的游戏。",
]
STYLES = [
    "像和观众随口聊天的普通话实况主播，自然犹豫，小声停顿，发现线索时提起一点语调。",
    "正在玩游戏的人突然受到惊吓，开头短促紧张，停一下再带着困惑问出来，音量自然。",
    "像直播时忍不住笑出声，轻松自嘲。笑声短而真实，后半句笑着感叹。",
    "普通话口语，认真又拿不定主意。第一句后稍作停顿，第二句慢一点，像说给身边人听。",
    "轻松好奇又有点兴奋，像游戏主播突然意识到一件有趣的事，与观众分享，最后自然收尾。",
]
VOICES = ("Vivian", "Dylan")
ROOT = Path("phase7-tts-results")
MIB = 2**20
QUANTIZED_PROJECTIONS = {"q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"}


class DynamicInt8Projection(torch.nn.Module):
    def __init__(self, linear):
        super().__init__()
        fp32 = torch.nn.Linear(linear.in_features, linear.out_features,
                               bias=linear.bias is not None, device="meta")
        fp32.weight = torch.nn.Parameter(linear.weight.detach().float(), requires_grad=False)
        if linear.bias is not None:
            fp32.bias = torch.nn.Parameter(linear.bias.detach().float(), requires_grad=False)
        fp32.qconfig = torch.ao.quantization.default_dynamic_qconfig
        self.linear = torch.ao.nn.quantized.dynamic.Linear.from_float(fp32)

    def forward(self, value):
        return self.linear(value.float()).to(value.dtype)


def optimize_projections(module):
    modified = 0
    for name, child in list(module.named_children()):
        if name in QUANTIZED_PROJECTIONS and isinstance(child, torch.nn.Linear):
            setattr(module, name, DynamicInt8Projection(child))
            modified += 1
        else:
            modified += optimize_projections(child)
    return modified


class Resources:
    def __init__(self):
        self.done = threading.Event()
        self.process = psutil.Process()
        self.rss = []
        self.available = []
        self.gpu = []
        self.worker = threading.Thread(target=self.collect, daemon=True)

    def collect(self):
        next_gpu = 0.
        while not self.done.is_set():
            self.rss.append(self.process.memory_info().rss / MIB)
            self.available.append(psutil.virtual_memory().available / MIB)
            now = time.monotonic()
            if now >= next_gpu:
                next_gpu = now + 3
                try:
                    status = subprocess.check_output(
                        ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"],
                        creationflags=subprocess.CREATE_NO_WINDOW, timeout=2)
                    self.gpu.append([int(item) for item in status.decode().splitlines()[0].split(",")])
                except (OSError, subprocess.SubprocessError, ValueError, IndexError):
                    pass
            self.done.wait(.15)

    def snapshot(self):
        return dict(peak_rss_mib=round(max(self.rss, default=0), 2),
                    min_available_ram_mib=round(min(self.available, default=0), 2),
                    gpu_first=self.gpu[0] if self.gpu else None,
                    gpu_peak_mib=max((x[0] for x in self.gpu), default=None),
                    gpu_last=self.gpu[-1] if self.gpu else None,
                    gpu_samples=len(self.gpu), torch_device="cpu")


def run(size, precision, threads, smoke=False):
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_IMPLICIT_TOKEN"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from qwen_tts import Qwen3TTSModel

    torch.set_num_threads(threads)
    torch.set_num_interop_threads(1)
    name = f"Qwen3-TTS-12Hz-{size}-CustomVoice"
    ckpt = ROOT / "models" / name
    work = ROOT / "auditions" / f"{size}-{precision}{'-smoke' if smoke else ''}"
    work.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((ckpt / "manifest.json").read_text(encoding="utf8"))
    precision_map = {"fp32": torch.float32, "bf16": torch.bfloat16, "int8":torch.bfloat16}
    journal = dict(model=name, revision=manifest["revision"], precision=precision, threads=threads,
                   file_bytes=sum(item["size"] for item in manifest["files"]),
                   qwen_tts=version("qwen-tts"), torch=torch.__version__, clips=[])

    def record():
        journal.update(resources=resources.snapshot())
        (work / "metrics.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2),
                                           encoding="utf8")

    resources = Resources()
    budget_before = psutil.virtual_memory().available / MIB
    journal["available_before_load_mib"] = round(budget_before, 2)
    resources.worker.start()
    try:
        began = time.perf_counter()
        print(f"Loading {name} on CPU {precision}, {threads} threads, available RAM {budget_before:.0f} MiB",
              flush=True)
        tts = Qwen3TTSModel.from_pretrained(str(ckpt.resolve()), device_map="cpu",
                    dtype=precision_map[precision], attn_implementation="sdpa", local_files_only=True)
        if precision == "int8":
            # Keep embeddings, output heads and waveform codec in BF16.
            backend = next((name for name in ("x86", "fbgemm", "onednn")
                            if name in torch.backends.quantized.supported_engines), None)
            if backend is None:
                raise RuntimeError("no supported CPU INT8 kernel")
            torch.backends.quantized.engine = backend
            journal["quantized_backend"] = backend
            journal["int8_projections"] = optimize_projections(tts.model.talker)
            if not journal["int8_projections"]:
                raise RuntimeError("no eligible linear projection was quantized")
        journal["load_s"] = time.perf_counter() - began
        journal["instruct_enabled"] = tts.model.tts_model_size != "0b6"
        journal["actual_parameter_device"] = str(next(tts.model.parameters()).device)
        journal["actual_parameter_dtype"] = str(next(tts.model.parameters()).dtype)
        record()
        for voice in VOICES[:1] if smoke else VOICES:
            clips = []
            for index, text in enumerate(TEXTS[:1] if smoke else TEXTS):
                available_mib = psutil.virtual_memory().available / MIB
                if available_mib < 1100:
                    raise RuntimeError(f"Only {available_mib:.0f} MiB RAM available; stopping before next clip")
                torch.manual_seed(701 + index)
                print(f"Generating {voice} {index+1}", flush=True)
                style = STYLES[index] if journal["instruct_enabled"] else None
                start = time.perf_counter()
                with torch.inference_mode():
                    waves, hz = tts.generate_custom_voice(text=text, language="Chinese", speaker=voice,
                                                          instruct=style, max_new_tokens=480)
                wall = time.perf_counter() - start
                audio = np.asarray(waves[0], dtype=np.float32)
                if (audio.ndim != 1 or not np.isfinite(audio).all() or len(audio) < hz / 3
                        or np.max(np.abs(audio)) < .005):
                    raise ValueError("synthesis returned invalid audio")
                length = len(audio) / hz
                filename = f"{voice}-{index+1:02d}.wav"
                sf.write(work / filename, audio, hz, subtype="PCM_16")
                clips.append(audio)
                result = dict(voice=voice, clip=index+1, text=text, style=style, sample_rate=hz,
                              pcm_ready_s=round(wall, 4), audio_s=round(length, 4),
                              rtf=round(wall / length, 4), filename=filename,
                              codec_budget_s=38.4, peak_amplitude=round(float(np.max(np.abs(audio))), 4))
                journal["clips"].append(result)
                print(result, flush=True)
                record()
            if clips:
                gap = np.zeros(int(hz * .85), dtype=np.float32)
                joined = np.concatenate([part for i, clip in enumerate(clips)
                                         for part in ((gap, clip) if i else (clip,))])
                sf.write(work / f"{voice}.wav", joined, hz, subtype="PCM_16")
    except Exception as exc:
        journal["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        resources.done.set()
        resources.worker.join()
        record()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("size", choices=("0.6B", "1.7B"))
    parser.add_argument("--precision", choices=("fp32", "bf16", "int8"), default="bf16")
    parser.add_argument("--threads", type=int, choices=(2, 4, 6), default=4)
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    run(args.size, args.precision, args.threads, args.smoke)
