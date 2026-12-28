"""The player chooses intent. Only reversible, scoped locomotion is delegated here."""
import time
from .formal_actions import DIRECTIONS, SKILLS, blocked
from .decision_events import urgent
from .spatial import Topology, PASSAGES
from .locomotion import MIN_WALK
from .tutorial import identity, query_objectives, query_trigger, extra_instruction

MOTION=('EXPLORE','WALK','APPROACH','LOOK')
LABEL=dict(zip(SKILLS,('连续走','转向','观察','脱困','找通道','接近目标','穿过通道','探索','回访','读任务')))


def compatible(d,mode):
    return (mode!='crop' and d['scene']=='explore' and d['button']=='NONE'
            and d.get('armed','NONE')=='NONE' and d['action'] in (*MOTION,'OBSERVE'))


def angle_gap(x,y):
    return abs((DIRECTIONS[x]-DIRECTIONS[y]+180)%360-180)


class Skills:
    def __init__(self,folder,nav,emit):
        self.map=Topology(folder,emit)
        self.nav=nav
        self.emit=emit
        self.retry=None

    def cancel(self):
        self.retry=None

    def read(self,card,source,pad,ocr,journal,stop):
        state=self.nav.tutorials
        key=identity(card)
        if not query_trigger(card) or key in state.seen or stop() or journal.data.get('unresolved'):
            return False
        self.cancel()
        self.map.skill='ReadObjective'
        self.map.target='查看任务目标'
        self.map.publish()
        self.emit(event='skill_start',skill='ReadObjective',key=key)
        result=query_objectives(card,source,pad,ocr,journal,stop,self.emit)
        if result:
            state.seen.add(key)
            if result=='read':
                state.done.add(key)
        else:
            state.last=''
        self.emit(event='skill_end',skill='ReadObjective',status=result or 'not_sent')
        self.map.skill='待命'
        self.map.next='观察任务与环境'
        if result!='read':
            self.map.failure='任务未能确认'
        self.map.publish()
        return bool(result)

    def observe(self,f,d,mode='full'):
        if mode=='full' and d['scene']=='explore':
            self.map.observe(f.image,d,self.nav.revision)
            self.map.publish()

    def compile(self,d,mode='full',*,local=False):
        """No hardware calls. Validate again on the worker's fresh foreground frame."""
        if not compatible(d,mode) or not self.map.current:
            return None
        n=self.map.node
        requested=d.get('skill','AUTO')
        act=d['action']
        direction=d['direction']
        conf=d['confidence']
        if (conf<.40 or requested=='ReadObjective' or mode=='json' and (act in ('APPROACH','OBSERVE') or conf<.7) or
                act=='OBSERVE' and (d['category']!='space' or conf<.65)):
            return None
        if act=='WALK' and conf<.70 and not (d.get('candidates') or d.get('landmarks')):
            return None
        direct=direction in DIRECTIONS
        def make(skill,action,direction,*,seconds=None,box=None,candidate=None,probe=False,**kw):
            if direction not in DIRECTIONS:
                return None
            probe=probe or conf<.70
            if probe and action!='LOOK':
                seconds=MIN_WALK
            return dict(d,skill=skill,action=action,direction=direction,spatial=True,
                        box=box or [],target=candidate,seconds=seconds,probe=probe,**kw)
        def bad(k):
            return n['blocked'].get(k,0) or n['failures'].get(k,0)>=2
        def look():
            available=['L','R']
            which=min(available,key=lambda k:(n['looks'].get(k,0),k!=direction))
            if n['looks'].get(which,0)>=2:
                return None
            return make('LookAround','LOOK',which,seconds=.95)
        if act=='LOOK' and direct and n['looks'].get(direction,0)<1:
            return make('LookAround','LOOK',direction,seconds=.95)
        if act=='APPROACH' and mode=='full' and d['box'] and conf>=.7:
            x=(d['box'][0]+d['box'][2])/2
            k=direction if direct else 'UL' if x<.36 else 'UR' if x>.64 else 'U'
            if not bad(k) and n['failures'].get(k,0)<1 and requested in ('AUTO','ApproachTarget'):
                return make('ApproachTarget','APPROACH',k,box=d['box'])
        if requested=='Turn' and direct and not bad(direction):
            return make('Turn','EXPLORE',direction,seconds=MIN_WALK,probe=True)
        if (act=='WALK' and direct and not bad(direction) and requested in ('Walk','AUTO')
                and not d.get('candidates') and n['attempts'].get(direction,0)<2):
            return make('Walk','WALK',direction)
        ranked=self.map.rank(act=='APPROACH' and requested=='ApproachTarget') if mode=='full' else []
        viable=[c for c in ranked if not bad(c['direction']) and
                n['failures'].get(c['direction'],0)<1 and c['confidence']>=.4]
        # A return needs a confirmed outgoing edge AND a current matching visual cue.
        if requested=='Backtrack' or not viable or n['visits']>2:
            for v,k in reversed(list(n['neighbors'].items())):
                cue=next((c for c in viable if c['direction']==k and c['source']=='model'
                          and c['confidence']>=.72 and c['name'] in self.map.nodes[v]['landmarks']),None)
                if cue:
                    return make('Backtrack','APPROACH',k,box=cue['box'],candidate=cue,return_to=v)
        if requested=='PassThrough' and mode=='full' and conf>=.8 and not local:
            portal=next((c for c in viable if c['type'] in PASSAGES and c['confidence']>=.8
                         and c['direction']==direction),None)
            if portal:
                return make('PassThrough','APPROACH',direction,box=portal['box'],candidate=portal,seconds=4.6)
        if requested=='Unstuck' or local and self.map.events and self.map.events[-1]['recovery']:
            avoid=self.map.events[-1]['direction'] if self.map.events else direction
            detours=[c for c in viable if avoid not in DIRECTIONS or angle_gap(c['direction'],avoid)>=45]
            if detours:
                alt=detours[0]
                return make('Unstuck','EXPLORE',alt['direction'],candidate=alt,probe=True)
            return look()
        if requested=='FindPassage':
            viable.sort(key=lambda c:c['type'] not in PASSAGES)
        if viable:
            c=viable[0]
            # A directed exploration can be probed without treating a texture as a door.
            if (c['source']=='local' and direct and not bad(direction) and
                    act=='EXPLORE' and not n['attempts'].get(direction) and not local
                    and c['direction']!=direction):
                return make('ExploreRoom','EXPLORE',direction,seconds=4.5)
            k=c['direction']
            skill=('FindPassage' if requested=='FindPassage' else
                   'ExploreRoom' if requested=='ExploreRoom' else 'ApproachTarget')
            return make(skill,'APPROACH',k,candidate=c,box=c['box'],
                        probe=c['source']=='local' or c['confidence']<.7)
        if direct and not bad(direction) and not n['attempts'].get(direction) and act=='EXPLORE' and not local:
            return make('ExploreRoom','EXPLORE',direction,seconds=4.5)
        if act=='APPROACH' and not d['box'] and not viable:
            return None
        return look()

    def start(self,plan,f,uid,bank=None):
        self.retry=None
        plan.setdefault('valid_until',f.start+18)
        plan.setdefault('camera',self.nav.revision)
        self.map.skill=plan['skill']
        self.map.target=(plan.get('target') or {}).get('name') or plan['goal']
        self.map.next='检查受阻、视野变化与目标跟踪'
        self.map.publish()
        self.emit(event='skill_start',skill=plan['skill'],node=self.map.current,
                  id='nav-'+str(uid),direction=plan['direction'],target=plan.get('target'),
                  probe=plan['probe'],box=plan['box'])
        self.nav.start(plan,f,uid,bank,seconds=plan['seconds'])

    def finish(self,plan,r):
        m=self.map
        skill=plan['skill']
        moved=m.record(plan,r)
        why=r['reason']
        ok=r['xinput_read'] and why in ('expired','near','turned','passage_probe')
        if skill=='LookAround':
            ok=ok and r['change']>8
        elif skill=='Turn':
            ok=ok and r.get('turning',0)>=2
        elif skill=='ApproachTarget':
            ok=ok and why=='near' and r.get('tracked',0)>=2
        elif skill in ('FindPassage','PassThrough','Backtrack'):
            ok=ok and moved and r.get('tracked',0)>=2
        else:
            ok=ok and moved
        status='visual_candidate' if ok else 'unconfirmed'
        if not ok:
            m.failure=why
        self.emit(event='skill_end',skill=skill,status=status,node=m.current,
                  reason=why,executed=r['xinput_read'],progress=moved)
        m.skill='待命'
        m.next='复核目标与地标'
        if why in ('stalled','recovery_scan','revisited','target_lost','lost_features','expired','turned'):
            if (not ok or skill in ('LookAround','ExploreRoom','Unstuck','Turn')) and not r.get('steered'):
                self.retry=plan
                m.next='优先改换观察点或回访已通行节点'
        m.publish()
        return bool(ok or moved)

    def fallback(self,f,words,card):
        """One short local follow-up per original intent, no replays or independent choices."""
        old=self.retry
        self.cancel()
        if (not old or old.get('local') or self.nav.alert or blocked(words) or urgent(words)
                or extra_instruction(words,card,self.nav.tutorials.texts())
                or card and not self.nav.tutorials.benign(card) and self.nav.tutorials.status not in ('persistent','casual')
                or self.nav.stop() or old.get('valid_until',0)-time.perf_counter()<MIN_WALK+.3
                or old.get('camera')!=self.nav.revision):
            return None
        d=dict(old,action='EXPLORE',direction='NONE',skill='AUTO',box=[],candidates=[],
               landmarks=[],memory='',prior='unknown',transition='unknown',local=True)
        self.observe(f,d)
        p=self.compile(d,local=True)
        if p:
            p.update(probe=True,seconds=.95 if p['action']=='LOOK' else MIN_WALK)
        return p
