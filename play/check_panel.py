"""No desktop capture or user input: exercise the hidden console with synthetic data."""
import tkinter as tk
import numpy as np
from .panel import Console


def smoke():
    root=tk.Tk()
    root.withdraw()
    panel=Console(root)
    panel.latency=None
    panel.update(meta={'model':'模拟','effort':'无','quota':{}},vision='合成面板检查',
                 image=np.zeros((920,960,3),np.uint8),reason='测试',action='观察')
    panel.tick()
    assert panel.text['action'].get()=='观察'
    panel.stop()
    assert panel.latched and not panel.busy()
    print('hidden console', panel.text['status'].get(),root.winfo_reqwidth(),root.winfo_reqheight())
    root.destroy()


if __name__=='__main__':
    smoke()
