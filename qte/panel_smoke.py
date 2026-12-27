"""Hidden GUI smoke test, with injected synthetic focus only."""
import time
from unittest.mock import patch
from .panel import Dashboard


def main():
    app = Dashboard()
    app.root.withdraw()
    try:
        with patch("qte.panel.win32gui.GetForegroundWindow") as foreground:
            import win32gui
            app.root.update_idletasks()
            foreground.return_value = win32gui.GetAncestor(app.root.winfo_id(),2)
            app.start()
            if not app.rig:
                raise RuntimeError(app.status.get())
            start = time.perf_counter()
            while time.perf_counter()-start < 3.:
                app.root.update()
                time.sleep(.01)
            rig = app.rig
            assert rig and rig.sent and rig.reports,app.status.get()
            assert any(e["kind"]=="success" for e in rig.reflex.events)
            foreground.return_value = -1
            assert rig.stop.wait(1) and rig.failure=="focus_lost", rig.failure
            app.update()
            assert not rig.pad.connected
            print("hidden panel, simulated reader, success event, injected focus loss and release passed")
    finally:
        app.close()


if __name__=="__main__":
    main()
