"""Hidden panel and OCR-to-dialogue integration smoke tests on original fixtures."""
import json
import time
import tkinter as tk

from vision.analysis import Fusion
from vision.ocr import LocalOCR
from vision.samples import fixture
from .bench import OUT
from .events import Dialogue
from .panel import Panel


def run():
    root = tk.Tk()
    root.withdraw()
    panel = Panel(root)
    try:
        limit = time.monotonic() + 3
        while panel.audio is None and time.monotonic() < limit:
            root.update()
            time.sleep(.01)
        assert panel.audio is not None, panel.error
        panel.settings()
        assert panel.audio.voice == "Huihui"
        panel.voice.set("Kokoro 男声 · zm_010")
        panel.rate.set(1.17)
        panel.gain.set(.38)
        panel.density.set("安静型")
        panel.settings()
        assert panel.audio.voice == "zm_010"
        assert panel.audio.speed == 1.17 and panel.audio.gain == .38
        assert panel.audio.density == "安静型"
        panel.mute()
        assert not panel.audio.enabled
        panel.stop()
        assert panel.audio.stopped
        panel.arm()
        assert not panel.audio.stopped and panel.enabled.get()
    finally:
        panel.close()

    ocr = LocalOCR()
    fusion = Fusion()
    gate = Dialogue()
    first = fixture(2)
    items, ms = ocr.read(first)
    observed = fusion.update(first, items)
    assert observed["subtitles"] and gate.update("fixture", observed, 1), observed
    # Real Fusion output drives the first observation; test the end with an
    # independent menu fixture instead of manually clearing recognized text.
    menu = fixture(0)
    items, menu_ms = ocr.read(menu)
    cleared = fusion.update(menu, items)
    assert not cleared["subtitles"] and gate.update("fixture", cleared, 1.5)
    assert not gate.update("fixture", cleared, 2.3)
    result = dict(hidden_panel=True, subtitle_count=len(observed["subtitles"]),
                  dialogue_gate=True, grace_s=gate.grace, ocr_ms=[ms, menu_ms])
    OUT.mkdir(exist_ok=True)
    (OUT / "smoke.json").write_text(json.dumps(result), encoding="utf8")
    print(result)


if __name__ == "__main__":
    run()
