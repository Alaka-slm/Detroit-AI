"""Exercise the dashboard without displaying a window, taking focus or sending input."""
import win32gui
from unittest.mock import patch
from controller.actions import NEUTRAL
from .panel import Panel


def main():
    panel = Panel()
    panel.root.withdraw()
    try:
        panel.root.update_idletasks()
        with patch("navlab.panel.random.randrange",return_value=1011), \
                patch("navlab.panel.win32gui.GetForegroundWindow") as active:
            active.return_value = win32gui.GetAncestor(panel.root.winfo_id(),2)
            panel.start()
            t = panel.trial
            for _ in range(18):
                assert not t.step()
                panel.display()
                panel.root.update_idletasks()
            assert t.pilot.view.tracks>0 and "候选" in panel.detail.get()
            active.return_value = -1
            assert t.step() and t.engine.reason=="focus_lost"
            assert t.engine.state==NEUTRAL and not t.engine.backend.connected
            print("hidden dashboard, frame updates, injected focus loss and neutral state passed")
    finally:
        panel.close()


if __name__=="__main__":
    main()
