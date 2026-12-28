"""Walking rules, offline only. No game, controller, model or voice."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from controller.actions import NEUTRAL
from play.formal_control import Controller
from play.locomotion import MAX_WALK, MIN_WALK, START_GRACE, Navigator
from play.tutorial import Tutorials, casual, extra_instruction, parse, right_stick, same_prompt
from play.walk_replay import LOG, REAL, replay
from test_formal_loop import sandbox, Offline
from test_player_architecture import Scroll, answer

STICK='教学用右操作杆互动'


class Slow(Scroll):
    """Scenery starts `delay` after the stick is pushed and stops at `wall` seconds of travel."""
    def __init__(self,delay=1.8,wall=None):
        super().__init__()
        self.delay,self.wall=delay,wall
        self.pushed=None

    def write(self,value):
        started=self.speed
        super().write(value)
        if any(value.left) and self.pushed is None:
            self.pushed=time.perf_counter()
        # The parent starts scrolling at once. Here the character sets off later.
        self.speed=started

    def close(self):
        super().close()
        self.trace.append((time.perf_counter(),NEUTRAL))

    @property
    def latest(self):
        if self.pushed and not self.speed and time.perf_counter()>self.pushed+self.delay:
            self.speed=self.pushed+self.delay
        if self.wall and self.speed and time.perf_counter()-self.speed>self.wall:
            return self.freeze()
        return super().latest

    def freeze(self):
        from dataclasses import replace
        with self.lock:
            self.number+=1
            return replace(self.picture,number=self.picture.number+self.number,start=time.perf_counter())


class Screen:
    """OCR stand-in. The reading is whatever the test currently shows."""
    def __init__(self):
        self.prompt=self.line=self.words=''

    def __call__(self,name='windows'):
        return self

    def read(self,picture):
        h,w=picture.image.shape[:2]
        if h<200 and w>1000:
            text=self.line
        elif h<200:
            text=self.prompt
        else:
            text=self.words
        return ([dict(text=text,box=[w*.4,0,w*.6,30],confidence=1.)] if text else []),0


def walk(world,seconds=None,screen=None,thinking=False,during=None,stop=None,direction='U'):
    """Run one walk. during(nav,screen,elapsed) is called about every 20 ms."""
    screen=screen or Screen()
    stop=stop or (lambda:False)
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
        root=Path(tmp)
        with sandbox(root,world,Offline(),[]), Controller(world,stop,root/'stop') as pad:
            nav=Navigator(world,pad,stop,lambda **x:None,ocr_factory=screen)
            if screen.prompt:
                nav.tutorials.update(parse(screen.prompt))
            nav.start(dict(answer(),direction=direction),world.latest,1,seconds=seconds)
            if thinking:
                nav.thinking.set()
            while nav.active():
                if during and nav.started:
                    during(nav,screen,time.perf_counter()-nav.started)
                time.sleep(.02)
            nav.halt()
            neutral=world.state==NEUTRAL
            return nav.result,neutral


def released(world):
    """When the stick was let go for good."""
    last=max(i for i,(t,v) in enumerate(world.trace) if v!=NEUTRAL)
    return world.trace[last+1][0]


class Prompts(unittest.TestCase):
    def test_misreadings_are_one_prompt(self):
        first=parse(STICK)
        for text in ('教学、。“用右操作杆。互动“','用右操作杆互动·','教学-用右操作杆互动','教学用右操作杆互动一','教学用右操作杆互'):
            self.assertTrue(same_prompt(first,parse(text)),text)
        for text in ('教学用左操作杆互动','教学按下A互动','教学用右操作杆向下互动','教学用右操作杆查看'):
            self.assertFalse(same_prompt(first,parse(text)),text)
        self.assertFalse(same_prompt(parse('教学按下A互动'),parse('教学按下B互动')))
        self.assertFalse(same_prompt(parse('教学按住A互动'),parse('教学连按A互动')))

    def test_known_prompt_in_full_screen_text(self):
        card=parse(STICK)
        self.assertFalse(extra_instruction('教学|用右操作杆互动',card))
        self.assertTrue(extra_instruction('教学|用右操作杆互动|按下A跳过',card))

    @unittest.skipUnless(LOG.is_file(),'private log unavailable')
    def test_recorded_false_stops(self):
        walks=replay()
        self.assertEqual(len(walks),4)
        self.assertEqual([w['stopped_after'] for w in walks],[None]*4)
        for text in REAL:
            self.assertEqual([w['stopped_after'] for w in replay(extra=text)],[0.]*4,text)

    def test_returning_button_prompt_is_a_new_request(self):
        now=[0.]
        book=Tutorials(clock=lambda:now[0])
        card=parse('教学按下A互动')
        self.assertTrue(book.changes({},card))
        self.assertEqual(book.update(card),'new')
        self.assertFalse(book.changes({},card))
        book.update({})
        now[0]=5.
        self.assertTrue(book.changes({},card))


class Walks(unittest.TestCase):
    def test_slow_start_is_not_stuck(self):
        result,neutral=walk(Slow(1.9),seconds=5)
        self.assertEqual(result['reason'],'expired')
        self.assertGreater(result['ms'],4700)
        self.assertGreater(result['moving_ms'],1500)
        self.assertTrue(neutral)

    def test_shortest_walk_outlasts_the_start(self):
        result,_=walk(Slow(1.9),seconds=.5)
        self.assertGreater(result['ms'],1000*(MIN_WALK-.2))
        self.assertGreaterEqual(result['moving'],3)

    def test_wall_after_start(self):
        result,neutral=walk(Slow(1.5,wall=2),seconds=7.6,thinking=True)
        self.assertIn(result['reason'],('stalled','lost_features'))
        self.assertLess(result['ms'],1000*(3.5+1.3))
        self.assertTrue(neutral)

    def test_never_moving_is_stuck_after_the_grace(self):
        result,_=walk(Slow(99),seconds=7.6)
        self.assertEqual(result['reason'],'stalled')
        self.assertGreater(result['ms'],1000*START_GRACE-300)
        self.assertLess(result['ms'],1000*START_GRACE+1200)

    def interrupt(self,change):
        at=[]
        def during(nav,screen,elapsed):
            if elapsed>2 and not at:
                at.append(time.perf_counter())
                change(screen)
        world=Slow(.3)
        screen=Screen()
        screen.prompt=STICK
        result,neutral=walk(world,screen=screen,thinking=True,during=during)
        self.assertTrue(neutral)
        return result['reason'],released(world)-at[0]

    def test_events_stop_at_once(self):
        for name,change,why in (
                ('button',lambda s:setattr(s,'prompt','教学按下A互动'),'prompt'),
                ('dialogue',lambda s:setattr(s,'line','我们为什么要浪费时间'),'dialogue'),
                ('choice',lambda s:setattr(s,'words','限时选择'),'prompt')):
            with self.subTest(name):
                reason,delay=self.interrupt(change)
                self.assertEqual(reason,why)
                self.assertLess(delay,.5)

    def test_misread_prompt_keeps_walking(self):
        texts=['用右操作杆互动·','教学一巛围有操作','','教学“用右操作杆，互动“','教学']
        def during(nav,screen,elapsed):
            screen.prompt=texts[int(elapsed/.3)%len(texts)]
        screen=Screen()
        screen.prompt=STICK
        result,_=walk(Slow(.3),seconds=5,screen=screen,during=during)
        self.assertEqual(result['reason'],'expired')

    def test_f12_stops_at_once(self):
        pressed=threading.Event()
        at=[]
        def during(nav,screen,elapsed):
            if elapsed>2 and not at:
                at.append(time.perf_counter())
                pressed.set()
        world=Slow(.3)
        walk(world,thinking=True,during=during,stop=pressed.is_set)
        self.assertEqual(world.state,NEUTRAL)
        self.assertLess(released(world)-at[0],.15)

    def test_answer_extends_without_a_pause(self):
        sent=[]
        world=Slow(.3)
        def during(nav,screen,elapsed):
            if elapsed>3 and not sent:
                sent.append(1)
                nav.renew(2,'UR',world.latest)
        result,_=walk(world,seconds=4,during=during)
        self.assertGreater(result['ms'],9500)
        self.assertLess(result['ms'],1000*MAX_WALK+300)
        inner=[v for t,v in world.trace if t<released(world)]
        self.assertFalse(any(v==NEUTRAL for v in inner[1:]))


class Sorting(unittest.TestCase):
    """Which prompts may be walked past, and which must stop the character."""
    CASUAL=('教学用右操作杆互动','教学右操作杆互动','用右操作杆互动·','教学、。“用右操作杆。互动“','教学用右摇杆互动',
            '教学用鼠标互动','用鼠标|互动','教学甩右操作杆互动')
    URGENT=('教学按下A互动','教学连按X挣脱','教学按住RT瞄准','教学快速用右操作杆互动','教学限时用右操作杆互动',
            '教学用右操作杆向下互动','教学用左操作杆互动','教学用右操作杆互动躲开','教学用右操作杆转动','教学用右操作杆',
            '教学按住鼠标左键互动','教学用鼠标查看','教学一巛围有操作','教学')

    def test_two_kinds(self):
        for text in self.CASUAL:
            self.assertTrue(casual(parse(text)),text)
        for text in self.URGENT:
            self.assertFalse(casual(parse(text)),text)

    def test_mouse_and_stick_are_one_prompt(self):
        self.assertTrue(same_prompt(parse('用鼠标互动'),parse(STICK)))
        self.assertFalse(same_prompt(parse('用鼠标查看'),parse('用右操作杆互动')))

    def test_an_urgent_prompt_is_never_taken_for_the_known_notice(self):
        for text in self.URGENT:
            now=[0.]
            book=Tutorials(clock=lambda:now[0])
            card=parse(text)
            # Walked past the notice first. Scraps get up to 3.5 s as misreadings of it.
            self.assertFalse(book.changes({},parse(STICK)))
            stopped=book.changes(parse(STICK),card)
            now[0]=3.6
            self.assertTrue(stopped or book.changes(parse(STICK),card),text)
            if card.get('keys') or '互动' in text:
                self.assertTrue(stopped,text)

    def test_full_screen_text(self):
        self.assertFalse(extra_instruction('教学|用右操作杆|互动|艾伦队长',{}))
        self.assertFalse(extra_instruction('用鼠标|互动',{}))
        for words in ('快速用右操作杆|互动','X真相|Y冷静','A.躲避','按下|A','用左操作杆|互动'):
            self.assertTrue(extra_instruction(words,parse(STICK),[STICK]),words)
        self.assertTrue(right_stick({},'用右操作杆|艾伦队长'))
        self.assertFalse(right_stick({},'寻找|艾伦队长|ANDROID'))

    def test_the_game_loop_keeps_walking_too(self):
        book=Tutorials()
        for text in ('用鼠标互动',STICK):
            self.assertEqual(book.update(parse(text)),'casual')
        self.assertEqual(book.update(parse('教学按下A互动')),'new')


PICTURES=('walktest-20261228-161709-229808+0800','walktest-20261228-161753-626806+0800')


@unittest.skipUnless(all((LOG.parent/name).is_dir() for name in PICTURES),'private pictures unavailable')
class RealPictures(unittest.TestCase):
    """The two recorded walks again: real screenshots and real text reading, a fake pad."""
    def replay(self,name,extra=None,spot=None):
        import cv2
        import numpy as np
        from PIL import Image, ImageDraw, ImageFont
        from play import walk_test
        from play.locomotion import LocalOCR
        from vision.capture import Frame
        folder=LOG.parent/name
        # Pictures were saved at tick n, about 20 ticks a second. The last is the stop.
        at=[0,.5,1.1,1.75,2.05] if len(list(folder.glob('*.jpg')))==5 else [0,.2]
        files=sorted(folder.glob('*.jpg'),key=lambda p:p.stem.split('-')[2].zfill(5))
        images=[cv2.resize(cv2.imread(str(p)),(1920,1080),interpolation=cv2.INTER_CUBIC) for p in files]
        shown=images[-1].copy()
        if extra:
            pic=Image.fromarray(shown[:,:,::-1])
            draw=ImageDraw.Draw(pic)
            font=ImageFont.truetype('C:/Windows/Fonts/msyh.ttc',36)
            x,y=spot
            draw.rectangle((x-20,y-10,x+340,y+60*len(extra)),fill=(0,0,0))
            for k,line in enumerate(extra):
                draw.text((x,y+56*k),line,font=font,fill=(255,255,255))
            shown=np.array(pic)[:,:,::-1].copy()

        class Film(Slow):
            def picture_at(self,t):
                since=t-self.pushed if self.pushed else -1
                base=images[max(0,sum(since>=a for a in at)-1)]
                if extra and since>2.4:
                    base=shown
                im=base.copy()
                # The saved pictures stand still. Scroll the floor so the walk counts as moving.
                if self.speed:
                    im[480:]=np.roll(base[480:],-int((t-self.speed)*150),axis=1)
                return im

            @property
            def latest(self):
                with self.lock:
                    t=time.perf_counter()
                    if self.pushed and not self.speed and t>self.pushed+self.delay:
                        self.speed=self.pushed+self.delay
                    k=int((t-self.begin)*30)
                    if k!=self.cache:
                        self.cache=k
                        self.picture=Frame(k,0,t,self.picture_at(t),(0,0),(1920,1080),0)
                    return self.picture

        world=Film(.2)
        rows=[]
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root=Path(tmp)
            with sandbox(root,world,Offline(),[]), Controller(world,lambda:False,root/'stop') as pad:
                nav=Navigator(world,pad,lambda:not pad.valid(),lambda **x:None,root/'pictures',ocr_factory=LocalOCR)
                (root/'pictures').mkdir()
                with patch.object(walk_test,'STEPS',walk_test.STEPS[:1] if extra else walk_test.STEPS[:2]):
                    walk_test.exercise(world,pad,nav,lambda:False,lambda text:None,rest=.1,rows=rows)
                kept=[(root/'pictures'/p['file']).stat().st_size for p in rows[0]['passed']]
                self.assertEqual(world.state,NEUTRAL)
        self.assertTrue(all(size>10000 for size in kept))
        print(name[9:24],extra,walk_test.summary(rows),flush=True)
        return rows

    def test_first_recording(self):
        walk,look=self.replay(PICTURES[0])
        self.assertEqual(walk['reason'],'expired')
        self.assertGreater(walk['seconds'],4.7)
        self.assertEqual(len(walk['passed']),1)
        self.assertGreater(walk['passed'][0]['at'],1.5)
        self.assertTrue(look['skipped'])

    def test_second_recording(self):
        walk,look=self.replay(PICTURES[1])
        self.assertEqual(walk['reason'],'expired')
        self.assertGreater(walk['seconds'],4.7)
        self.assertEqual(len(walk['passed']),1)
        self.assertTrue(look['skipped'])

    def urgent(self,extra,spot):
        for name in PICTURES:
            with self.subTest(name):
                walk,=self.replay(name,extra,spot)
                self.assertEqual(walk['reason'],'prompt')
                self.assertLess(walk['seconds'],2.4+.7)

    def test_timed_button_in_the_corner(self):
        self.urgent(('教学','限时 按下 A 躲避'),(1440,100))

    def test_choices_mid_screen(self):
        self.urgent(('对话选项','说出真相','保持冷静'),(500,500))


class Notices(unittest.TestCase):
    def test_walks_past_notes_it_and_does_not_turn(self):
        from play import walk_test
        world,screen=Slow(.3),Screen()
        rows,said=[],[]
        def show():
            screen.prompt='用鼠标互动'
            time.sleep(.6)
            screen.prompt=STICK
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root=Path(tmp)
            with sandbox(root,world,Offline(),[]), Controller(world,lambda:False,root/'stop') as pad:
                nav=Navigator(world,pad,lambda:not pad.valid(),lambda **x:None,ocr_factory=screen)
                nav.prompt_folder=root/'prompts'
                threading.Timer(1.5,show).start()
                self.assertTrue(walk_test.exercise(world,pad,nav,lambda:False,said.append,rest=.1,rows=rows))
                self.assertEqual(len(list((root/'prompts').glob('*.jpg'))),3)  # One for each step.
        self.assertEqual([r['skipped'] for r in rows],[False,True,False])
        self.assertEqual([len(r['passed']) for r in rows],[1,1,1])
        self.assertIn('已跳过',said[1])
        self.assertFalse(any(any(v.right) for _,v in world.trace))

    def test_notice_during_a_turn_stops_the_turn(self):
        screen=Screen()
        world=Slow(.3)
        at=[]
        def show():
            at.append(time.perf_counter())
            screen.prompt=STICK
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root=Path(tmp)
            with sandbox(root,world,Offline(),[]), Controller(world,lambda:False,root/'stop') as pad:
                nav=Navigator(world,pad,lambda:not pad.valid(),lambda **x:None,ocr_factory=screen)
                nav.start(dict(answer(),action='LOOK',direction='R'),world.latest,1,seconds=2.)
                threading.Timer(.6,show).start()
                nav.worker.join()
        self.assertEqual(nav.result['reason'],'look_would_interact')
        self.assertLess(released(world)-at[0],.4)

    def test_wall_is_normal_and_the_second_walk_runs(self):
        from play import walk_test
        rows=[]
        world=Slow(.3,wall=2)
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root=Path(tmp)
            with sandbox(root,world,Offline(),[]), Controller(world,lambda:False,root/'stop') as pad:
                nav=Navigator(world,pad,lambda:not pad.valid(),lambda **x:None,ocr_factory=Screen())
                steps=(walk_test.STEPS[0],('第二次走路','WALK','U',1.))
                with patch.object(walk_test,'STEPS',steps):
                    walk_test.exercise(world,pad,nav,lambda:False,lambda t:None,rest=.1,rows=rows)
        self.assertEqual(rows[0]['reason'],'stalled')
        self.assertIn('正常',rows[0]['why'])
        self.assertEqual(len(rows),2)

    def test_an_output_gap_is_counted(self):
        from play import walk_test
        world=Slow(.3)
        real=Controller.steer
        calls=[0]
        def steer(pad,*args):
            calls[0]+=1
            if calls[0]==20:
                time.sleep(.2)
                raise ValueError('lost stick lease')
            return real(pad,*args)
        with patch.object(Controller,'steer',steer), patch.object(Controller,'can_recover_stick',lambda *a:True):
            result,_=walk(world,seconds=3.2)
        self.assertEqual(result['reason'],'expired')
        self.assertEqual(len(result['outages_ms']),1)
        self.assertGreater(result['outages_ms'][0],200)
        line=walk_test.summary([dict(name='一',action='WALK',seconds=3.,why='',skipped=False,passed=[],outages=[210,160])])[-1]
        self.assertEqual(line,'手柄输出中断：2 次，最长约 0.21 秒')


class ManualTest(unittest.TestCase):
    """The AI-free walking test, on fake pixels and a fake pad."""
    def exercise(self,world,latched=lambda:False):
        from play import walk_test
        said=[]
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root=Path(tmp)
            with sandbox(root,world,Offline(),[]), Controller(world,latched,root/'stop') as pad:
                def lost():
                    return latched() or not pad.valid()
                nav=Navigator(world,pad,lost,lambda **x:None,ocr_factory=Screen())
                try:
                    done=walk_test.exercise(world,pad,nav,lost,said.append,rest=.3)
                finally:
                    self.assertTrue(walk_test.centred(pad))
                    self.assertEqual(world.state,NEUTRAL)
        return done,said

    def test_full_sequence(self):
        world=Slow(1.6)
        done,said=self.exercise(world)
        self.assertTrue(done,said)
        self.assertEqual(len(said),3)
        spans=[(b[0]-a[0],'left' if any(a[1].left) else 'right')
               for a,b in zip(world.trace,world.trace[1:]) if a[1]!=NEUTRAL]
        self.assertEqual([side for _,side in spans],['left','right','left'])
        self.assertGreater(spans[0][0],4.7)
        self.assertGreater(spans[2][0],4.7)

    def test_f12_releases_the_sticks(self):
        begin=time.perf_counter()
        done,_=self.exercise(Slow(.3),latched=lambda:time.perf_counter()-begin>2)
        self.assertFalse(done)

    def test_a_program_error_releases_the_sticks(self):
        with patch('play.locomotion.measure',side_effect=RuntimeError('broken')):
            with self.assertRaisesRegex(RuntimeError,'broken'):
                self.exercise(Slow(.3))


class WindowWatch(unittest.TestCase):
    """The part that watches which window is in front."""
    def test_no_front_window_is_not_an_error(self):
        from play import formal_focus as focus
        with patch.object(focus.win32gui,'GetForegroundWindow',return_value=0):
            self.assertEqual(focus.foreground(),focus.NO_WINDOW)
        # A handle that no longer exists, answered by the real Windows call.
        with patch.object(focus.win32gui,'GetForegroundWindow',return_value=0x7fffffff):
            self.assertEqual(focus.foreground(),focus.NO_WINDOW)
        with patch.object(focus.win32gui,'GetForegroundWindow',return_value=77), \
                patch.object(focus.win32process,'GetWindowThreadProcessId',return_value=(0,-3907472)):
            self.assertEqual(focus.foreground(),focus.NO_WINDOW)

    def test_an_unknown_error_is_not_hidden(self):
        from play import formal_focus as focus
        with patch.object(focus.win32gui,'GetForegroundWindow',return_value=77), \
                patch.object(focus.win32process,'GetWindowThreadProcessId',return_value=(5,-3)):
            with self.assertRaises(ValueError):
                focus.foreground()

    def walk(self,during,latched=lambda:False):
        """A manual test with the real window watcher beside it. during(trace) runs after 1.5 s."""
        from play import formal_focus as focus, walk_test
        world=Slow(.3)
        world.hwnd=77
        said,events,at=[],[],[]
        reply=[lambda:(77,1,1.,'game','Renderer')]
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp, \
                patch.object(focus,'foreground',side_effect=lambda:reply[0]()):
            root=Path(tmp)
            trace=focus.FocusTrace(world,lambda **row:events.append(row))
            error=None
            try:
                with sandbox(root,world,Offline(),[]), trace, Controller(world,latched,root/'stop') as pad:
                    def lost():
                        return latched() or not pad.valid()
                    def act():
                        time.sleep(1.5)
                        at.append(time.perf_counter())
                        during(trace,reply)
                    threading.Thread(target=act,daemon=True).start()
                    nav=Navigator(world,pad,lost,lambda **x:None,ocr_factory=Screen())
                    done=walk_test.exercise(world,pad,nav,lost,said.append,rest=.1,
                                            cause=lambda:'监视窗口的部分出错' if trace.fault else None)
                    self.assertFalse(done)
                    self.assertTrue(walk_test.centred(pad))
            except RuntimeError as exc:
                error=exc
        self.assertEqual(world.state,NEUTRAL)
        return released(world)-at[0],said,events,error

    def test_a_broken_watcher_stops_everything(self):
        def broken():
            raise ValueError('watch broke')
        delay,said,events,error=self.walk(lambda trace,reply:reply.__setitem__(0,broken))
        self.assertLess(delay,.15)
        self.assertIn('监视窗口的部分出错',said[-1])
        self.assertTrue(any(e.get('event')=='focus_watch_fault' for e in events))
        self.assertIn('监视窗口',str(error))
        self.assertIsInstance(error.__cause__,ValueError)

    def test_f12_works_without_the_watcher(self):
        pressed=threading.Event()
        def during(trace,reply):
            # The watcher is gone without a word. F12 must not depend on it.
            trace.done.set()
            trace.worker.join()
            pressed.set()
        delay,_,_,error=self.walk(during,latched=pressed.is_set)
        self.assertLess(delay,.15)
        self.assertIsNone(error)


class Evidence(unittest.TestCase):
    def test_every_stop_keeps_pictures_and_text(self):
        import json
        from play import walk_test
        world,screen=Slow(.3),Screen()
        said,events=[],[]
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
            root=Path(tmp)
            with sandbox(root,world,Offline(),[]), Controller(world,lambda:False,root/'stop') as pad:
                nav=Navigator(world,pad,lambda:not pad.valid(),lambda **x:None,ocr_factory=screen)
                threading.Timer(1.5,lambda:setattr(screen,'prompt','教学按下A互动')).start()
                record=walk_test.Record(root,lambda **row:events.append(row))
                self.assertFalse(walk_test.exercise(world,pad,nav,lambda:False,said.append,record=record))
            for name in ('start','last','stop'):
                self.assertGreater((root/f'step1-{name}.jpg').stat().st_size,10000)
            text=(root/'停下记录.txt').read_text('utf8')
        before,after=text.split('最后一次识字')
        self.assertNotIn('按下A',before.split('起步前')[1])
        self.assertIn('教学按下A互动',after)
        json.dumps(events,default=float)


if __name__=='__main__':
    unittest.main()
