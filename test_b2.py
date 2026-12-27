"""Offline checks only. No device creation or game access."""
import unittest
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
import cv2
import numpy as np
from adapt import saves, menu, pad


class B2(unittest.TestCase):
    def test_deny_sensitive(self):
        for w in ('是否返回','覆盖','购买','冲突','未保存','退出','确认','取消','警告','丢失'):
            text='返回桌面|继续|新故事|选项|特别收录|'+w
            scene=menu.classify(text)
            self.assertFalse(pad.permits('options','main','选项',text))
            self.assertEqual(scene,'sensitive')
            for op in pad.PLANS:
                self.assertFalse(pad.permits(op,scene,'选项',text))
        for scene in ('unknown','loading','pause','sensitive','story'):
            for op in pad.PLANS:
                self.assertFalse(pad.permits(op,scene,'选项','选项|返回桌面'))

    def test_main_whitelist(self):
        for sel in (*menu.MAIN,None):
            for op,(scene,key) in pad.PLANS.items():
                if key=='A':
                    self.assertEqual(pad.permits(op,'main',sel,'选项|返回桌面'),
                                     sel=='选项' and op=='options')
        self.assertFalse(pad.permits('options','main','选项','选项'))
        self.assertFalse(pad.permits('controls','options','难度','选择'))
        self.assertTrue(pad.permits('controls','options','操作方式','选择'))
        self.assertFalse(pad.permits('next_tab','options','操作方式','选择'))

    def test_controls_label(self):
        self.assertEqual(menu.classify('操作方式|暂停选单|切换视角|震动'),'controls')
        self.assertEqual(menu.classify('暂停|继续|主选单|流程图'),'pause')
        self.assertEqual(menu.classify('正在载入|选项|继续|新故事|返回桌面'),'loading')
        self.assertEqual(menu.classify('SHADECOMPILATIONPROCESS98％'),'loading')
        self.assertEqual(menu.classify('鼠标及键盘设定|按键绑定'),'keyboard')

    def test_highlight_and_motion(self):
        a=np.zeros((540,960,3),np.uint8)
        self.assertIsNone(menu.highlight(a))
        b=a.copy()
        b[410:440,580:730]=[120,70,10]
        self.assertEqual(menu.highlight(b),'选项')
        b[410:440,55:205]=[120,70,10]
        self.assertIsNone(menu.highlight(b))
        self.assertTrue(pad.changed(pad.signature(a),pad.signature(255-a)))
        self.assertFalse(pad.changed(pad.signature(a),pad.signature(a)))

    def test_identity_and_stop(self):
        for kind in ('focus','F12','invalid'):
            class Source:
                def valid(self): return kind!='invalid'
                def focused(self): return kind!='focus'
            with patch.object(menu,'emergency',return_value=kind=='F12'):
                with self.assertRaises(RuntimeError):
                    menu.frame(Source())

    def test_dry_run(self):
        with TemporaryDirectory(dir=saves.ROOT) as tmp, patch.object(saves,'PRIVATE',Path(tmp)),patch.object(
                saves,'active',return_value=dict(game=False,steam=True)),patch.object(saves,'verify') as verify:
            verify.return_value=dict(dirs=['x'],files={'x/f.qdsav':dict(size=3)})
            self.assertEqual(saves.dry_run(Path(tmp))['writes'],0)
            verify.return_value=dict(dirs=['../escape'],files={})
            with self.assertRaises(ValueError):
                saves.dry_run(Path(tmp))
            self.assertEqual(list(Path(tmp).iterdir()),[])

    @unittest.skipUnless((menu.OUT/'settings.png').exists(),'private menu evidence absent')
    def test_local_evidence(self):
        settings=cv2.imread(str(menu.OUT/'settings.png'))
        self.assertEqual(set(menu.buttons(settings)),{'A','B'})
        self.assertFalse(menu.buttons(cv2.imread(str(menu.OUT/'afterback.png'))))
        for name in ('bench720.png','bench1080.png'):
            self.assertEqual(menu.highlight(cv2.imread(str(menu.OUT/name))),'选项')


if __name__=='__main__':
    unittest.main()
