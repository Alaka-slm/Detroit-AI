"""One passive HWND probe. No input, foreground activation or desktop fallback."""
import json
import time
import cv2
import numpy as np
import win32con
import win32gui
from vision.capture import Source, user, emergency
from vision.ocr import LocalOCR
from .saves import PRIVATE, plain, stamp

WORDS = ('暂停','继续','返回主菜单','主菜单','选项','设置','退出','返回游戏','恢复游戏',
         'resume','continue','options','quit','mainmenu','pause','back','設定','繼續','暫停','選項','離開')


def menu(frame, ocr):
    items, ms = ocr.read(frame)
    hits = []
    for item in items:
        txt = item['text'].lower().replace(' ','')
        if any(txt.startswith(w) for w in WORDS):
            hits.append(item)
    return hits,ms,len(items)


def probe(folder, out):
    s = Source(fps=1)
    hwnd = s.hwnd
    s.require_focus = False
    def status():
        return dict(iconic=bool(win32gui.IsIconic(hwnd)),foreground=s.focused(),
                    client=win32gui.GetClientRect(hwnd),dpi=user.GetDpiForWindow(hwnd))
    out['initial'] = status()
    ocr = LocalOCR()
    if not s.valid() or emergency():
        return 'abort'
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd,win32con.SW_SHOWNOACTIVATE)
        time.sleep(1)
    out['visible'] = status()
    if win32gui.IsIconic(hwnd) or not s.valid() or emergency():
        return 'unavailable'
    with s:
        end = time.perf_counter()+4
        while not s.latest and not s.closed.is_set() and time.perf_counter()<end and not emergency():
            time.sleep(.01)
        f = s.latest
    if f is None or emergency():
        return 'no_frame'
    hits,ms,n = menu(f,ocr)
    out.update(buffer=f.full_size,ocr_ms=ms,lines=n,hits=hits,sd=float(f.image.std()))
    if len(hits)<2 or not any(any(w in h['text'].lower() for w in
            ('继续','暂停','繼續','暫停','resume','continue','pause','返回游戏','恢复游戏')) for h in hits):
        return 'unconfirmed_stop'
    cv2.imwrite(str(folder/'pause.png'), f.image)
    if not s.valid() or emergency():
        return 'abort'
    sample = Source(fps=30)
    if sample.hwnd != hwnd or sample.pid!=s.pid:
        return 'changed'
    sample.require_focus = False
    ts, copies, prev = [],[],0
    with sample:
        start=time.perf_counter()
        while time.perf_counter()-start < 6:
            if emergency() or not sample.valid() or sample.closed.is_set() or win32gui.IsIconic(hwnd):
                return 'interrupted'
            current=sample.latest
            if current and current.number != prev:
                prev=current.number
                ts.append(current.start)
                copies.append(current.copy_ms)
                if current.full_size!=f.full_size or any(
                        cv2.absdiff(current.image[y:b,x:r], f.image[y:b,x:r]).mean()>24
                        for x,y,r,b in [h['box'] for h in hits]):
                    return 'menu_changed'
            time.sleep(.003)
        duration=time.perf_counter()-start
    if not ts:
        return 'static_no_updates'
    last,ms2,n2=menu(current,ocr)
    out.update(final=status(),final_hits=last,final_ocr_ms=ms2,final_lines=n2,
               duration=duration,callbacks=sample.count,observed=len(ts),fps=sample.count/duration,
               copy_ms=float(np.mean(copies)),copy_p95=float(np.percentile(copies,95)))
    return 'verified_menu' if len(last)>=2 else 'unconfirmed_end'


if __name__=='__main__':
    folder=plain(PRIVATE/'adaptation'/stamp())
    folder.mkdir(parents=True)
    result={'run':folder.name}
    try:
        result['status']=probe(folder,result)
    finally:
        (folder/'probe.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
        print(result)
