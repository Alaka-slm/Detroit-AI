"""Small output-device probe. Uses no recording or loopback APIs."""
import json
import threading
import time
from pathlib import Path

from .bench import OUT
from .queue import Line, SpeechQueue
from .speech import WavePlayer, WindowsSpeech


class MeasuredPlayer(WavePlayer):
    def __init__(self):
        super().__init__(OUT)
        self.started = threading.Event()
        self.results = []

    def play(self, samples, rate, gain, cancelled):
        def check():
            self.started.set()
            return cancelled()

        outcome = super().play(samples, rate, gain, check)
        self.results.append((time.monotonic(), outcome))
        return outcome


def main():
    player = MeasuredPlayer()
    key = threading.Event()
    queue = SpeechQueue(WindowsSpeech(), player, key.is_set)
    queue.voice = "Huihui"
    queue.gain = .14
    queue.context("probe", False)
    try:
        if not queue.submit(Line("这是一段很短的本地试听。","urgent","probe",time.monotonic()+12)):
            raise RuntimeError("playback was not admitted")
        if not player.started.wait(9):
            raise RuntimeError(queue.error or "output timeout")
        time.sleep(.35)
        stopped = time.monotonic()
        key.set()
        end = stopped + 2
        while not player.results and time.monotonic() < end:
            time.sleep(.003)
        if not player.results:
            raise RuntimeError(queue.error or "stop timeout")
        end, played = player.results[-1]
        data = {"output":"winsound default Windows output", "completed":played,
                "injected_f12_stop_ms":round((end-stopped)*1000,3),
                "latched":queue.stopped,"worker_error":queue.error}
        if played or not queue.stopped or queue.error:
            raise RuntimeError(str(data))
        Path(OUT / "playback-probe.json").write_text(json.dumps(data), encoding="utf8")
        print(data)
    finally:
        queue.close()


if __name__ == "__main__":
    main()
