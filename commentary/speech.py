"""CPU speech synthesis and interruptible Windows WAV playback."""
import asyncio
import io
import re
import tempfile
import time
import wave
import winsound
from pathlib import Path

import numpy as np

MODEL = Path(__file__).resolve().parents[1] / "phase7-models" / "kokoro-int8-multi-lang-v1_1"
VOICES = {"zf_001": 3, "zm_010": 59}
WINDOWS_VOICES = {"Huihui": "Huihui", "Kangkang": "Kangkang"}


def sentences(text):
    for part in re.split(r"(?<=[。！？；!?])", text):
        part = part.strip()
        while len(part) > 52:
            cut = max(part.rfind(mark, 18, 52) for mark in "，、, ")
            cut = cut + 1 if cut >= 0 else 52
            yield part[:cut]
            part = part[cut:].strip()
        if part:
            yield part


class Kokoro:
    voices = VOICES

    def __init__(self, directory=MODEL):
        import sherpa_onnx
        config = sherpa_onnx.OfflineTtsConfig(
            model=sherpa_onnx.OfflineTtsModelConfig(
                kokoro=sherpa_onnx.OfflineTtsKokoroModelConfig(
                    model=str(directory / "model.int8.onnx"),
                    voices=str(directory / "voices.bin"),
                    tokens=str(directory / "tokens.txt"),
                    lexicon=",".join(str(directory / filename) for filename in
                                     ("lexicon-us-en.txt", "lexicon-zh.txt"))),
                num_threads=1, provider="cpu"),
            rule_fsts=",".join(str(directory / filename) for filename in
                              ("phone-zh.fst", "date-zh.fst", "number-zh.fst")),
        )
        if not config.validate():
            raise ValueError("Kokoro model files missing or invalid")
        self.tts = sherpa_onnx.OfflineTts(config)

    def synthesize(self, text, voice, speed):
        audio = self.tts.generate(text, sid=VOICES[voice], speed=speed)
        if not len(audio.samples):
            raise ValueError("TTS returned no audio")
        return np.asarray(audio.samples), audio.sample_rate


class WindowsSpeech:
    """Installed WinRT voices. No registry changes or network calls."""
    def __init__(self):
        from winrt.windows.media.speechsynthesis import SpeechSynthesizer

        self.voices = {key: voice for voice in SpeechSynthesizer.all_voices
                       for key, name in WINDOWS_VOICES.items()
                       if voice.language.lower() == "zh-cn" and name in voice.display_name}
        if not self.voices:
            raise ValueError("No supported Mandarin voice installed")

    async def read(self, text, voice, speed):
        from winrt.windows.media.speechsynthesis import SpeechSynthesizer
        from winrt.windows.storage.streams import DataReader

        with SpeechSynthesizer() as synth:
            synth.voice = self.voices[voice]
            synth.options.speaking_rate = speed
            stream = await synth.synthesize_text_to_stream_async(text)
            with stream, DataReader(stream) as reader:
                loaded = await reader.load_async(stream.size)
                data = bytearray(loaded)
                reader.read_bytes(data)
        with wave.open(io.BytesIO(data)) as raw:
            if raw.getsampwidth() != 2 or raw.getnchannels() != 1:
                raise ValueError("Expected mono 16-bit PCM from Windows")
            return np.frombuffer(raw.readframes(raw.getnframes()), dtype="<i2") / 32768, raw.getframerate()

    def synthesize(self, text, voice, speed):
        async def bounded():
            return await asyncio.wait_for(self.read(text, voice, speed), timeout=8)

        return asyncio.run(bounded())


class LocalVoices:
    """Load the selected engine on demand, on the audio thread."""
    def __init__(self):
        self.windows = None
        self.kokoro = None

    def synthesize(self, text, voice, speed):
        if voice in WINDOWS_VOICES:
            if self.windows is None:
                self.windows = WindowsSpeech()
            return self.windows.synthesize(text, voice, speed)
        if voice in VOICES:
            if self.kokoro is None:
                self.kokoro = Kokoro()
            return self.kokoro.synthesize(text, voice, speed)
        raise ValueError("Unknown local voice")


def wav_bytes(samples, rate, gain=1):
    data = io.BytesIO()
    with wave.open(data, "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes((np.clip(np.asarray(samples) * gain, -1, 1) * 32767)
                        .astype("<i2").tobytes())
    return data.getvalue()


class WavePlayer:
    def __init__(self, directory, audible=True):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.audible = audible

    def play(self, samples, rate, gain, cancelled):
        if cancelled():
            return False
        temp = None
        started = False
        try:
            if self.audible:
                temp = tempfile.NamedTemporaryFile(dir=self.directory, suffix=".wav", delete=False)
                with temp:
                    temp.write(wav_bytes(samples, rate, gain))
                if cancelled():
                    return False
                winsound.PlaySound(temp.name, winsound.SND_FILENAME | winsound.SND_ASYNC |
                                   winsound.SND_NODEFAULT)
                started = True
            end = time.monotonic() + len(samples) / rate
            while True:
                if cancelled():
                    return False
                left = end - time.monotonic()
                if left <= 0:
                    return True
                time.sleep(min(.01, left))
        finally:
            if started:
                winsound.PlaySound(None, 0)
            if temp is not None:
                Path(temp.name).unlink(missing_ok=True)
