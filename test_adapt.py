import json
import time
import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import cv2
from adapt import isolation,saves
from adapt.keyframes import normalize
from adapt.tracking import Screen,Tracker,correction
from adapt.review import Review
from navlab.interior import Room


class Offline(unittest.TestCase):
    def test_isolation(self):
        with TemporaryDirectory(dir=saves.ROOT) as root,patch.object(isolation,'PRIVATE',Path(root)):
            ids={k:isolation.fresh(k) for k in isolation.DOMAINS}
            for k in isolation.DOMAINS[:3]:
                with isolation.scoped(k,ids[k]) as m:
                    m.save([dict(category='goal',key='x',text=k,kind='inference',confidence=.6)],
                           'demo','simulator','test',{'p':k})
                with self.assertRaises(FileNotFoundError):
                    with isolation.scoped('formal',ids[k]):
                        self.fail()
            with isolation.scoped('formal',ids['formal']) as m:
                self.assertEqual(m.restore()['entries'],[])
                self.assertEqual(m.restore()['checkpoint'],{})
                self.assertEqual(m.history('x'),[])
            with self.assertRaises(ValueError):
                isolation.fresh('../formal')
            with self.assertRaises(ValueError):
                with isolation.scoped('formal','../'+ids['simulation']):
                    self.fail()

    def test_snapshot_fixture(self):
        with TemporaryDirectory(dir=saves.ROOT) as tmp:
            a=Path(tmp)/'a'
            b=Path(tmp)/'b'
            (a/'nested').mkdir(parents=True)
            p=a/'nested'/'fake.qdsav'
            p.write_bytes(b'fixture')
            before=saves.scan(a)
            self.assertEqual(saves.content(before),saves.content(saves.copy_new(a,b,before)))
            with self.assertRaises(FileExistsError):
                saves.copy_new(a,b,before)
            p.write_bytes(b'changed')
            self.assertNotEqual(before,saves.scan(a))
            self.assertEqual(saves.content(before),saves.content(saves.scan(b)))

    def test_coordinates(self):
        s=Screen(1920,1080,120,(20,40))
        self.assertEqual(s.logical((.5,.5)),(784.,464.))
        self.assertEqual(s.normalized((784.,464.)),(.5,.5))
        self.assertEqual(s.pixel((1,1)),(1919,1079))
        with self.assertRaises(ValueError):
            s.pixel((1.01,0))

    def test_unknown(self):
        a=dict(box=[],center=[],confidence=.1,review=False)
        normalize(dict(targets=[a]))
        self.assertTrue(a['review'])
        for box in ([1,1,0,2],[-2,1,200,200],[0,0,1,float('nan')]):
            with self.assertRaises(ValueError):
                normalize(dict(targets=[dict(a,box=box)]))

    def test_tracker(self):
        room=Room()
        im=room.observe()
        t=Tracker()
        obj=dict(box=[.658,.592,.782,.773],confidence=.96,review=False)
        self.assertFalse(t.seed(im,0,dict(obj,confidence=.3)))
        self.assertTrue(t.seed(im,0,obj))
        room.cover=True
        state=t.update(room.observe(),1)
        self.assertEqual(correction(state,.16),(0.,0.))
        self.assertFalse(t.seed(im,0,obj))
        self.assertTrue(t.lost)
        with self.assertRaises(ValueError):
            t.update(im,1)

    def test_worker(self):
        im=Room().observe()
        t=Tracker()
        obj=dict(box=[.658,.592,.782,.773],confidence=.96,review=False)
        r=Review(t,lambda pixels:dict(review=False,targets=[obj]),lambda v:v['targets'][0])
        try:
            t.update(im,0)
            self.assertEqual(r.poll(),'requested')
            r.job.result(timeout=1)
            self.assertEqual(r.poll(),'reacquired')
            for i in range(1,6):
                state=t.update(im,i,True)
            self.assertTrue(state['review'])
            self.assertEqual(r.poll(),'requested')
            t.update(np.zeros_like(im),6)
            r.job.result(timeout=1)
            self.assertEqual(r.poll(),'stale')
            self.assertTrue(t.lost)
        finally:
            r.close()

    def test_no_fixture_import(self):
        import ast
        for module in ('tracking','review','keyframes','nano','isolation'):
            code=ast.parse((saves.ROOT/'adapt'/(module+'.py')).read_text(encoding='utf8'))
            for node in ast.walk(code):
                if isinstance(node,(ast.Import,ast.ImportFrom)):
                    names=[node.module or ''] if isinstance(node,ast.ImportFrom) else [v.name for v in node.names]
                    self.assertFalse(any(n.split('.')[0] in ('navigation','navlab','controller','qte') for n in names))

    def test_approved_replay(self):
        from adapt.keyframes import FOLDER,authorized_provider
        paths=[FOLDER/(k+'.png') for k in 'ab']
        if not all(p.with_suffix('.json').exists() for p in paths):
            self.skipTest('private test recordings unavailable')
        t=Tracker()
        provider=authorized_provider(paths)
        r=Review(t,provider,lambda view:next(x for x in view['targets'] if x['kind']=='door'))
        try:
            for i,p in enumerate(paths):
                im=cv2.imread(str(p))
                self.assertTrue(t.update(im,2*i)['review'])
                self.assertEqual(r.poll(),'requested')
                r.job.result(timeout=2)
                self.assertEqual(r.poll(),'reacquired')
                self.assertEqual(t.update(im,2*i+1)['status'],'tracked')
            self.assertTrue(provider(np.zeros_like(im))['review'])
        finally:
            r.close()
