"""Formal-only durable checkpoints. Pending inputs are never replayed."""
import contextlib
import json
import sqlite3
from pathlib import Path

from adapt.isolation import directory, fresh, scoped
from adapt.menu import OUT
from adapt.saves import PRIVATE, plain, digest, dry_run
from play.subscription import Server, MODEL, guard, Pause

BACKUP_ID = '20261228-045231-009167+0800'
BACKUP_SHA = '7f83fa9689f48e89b305821116f653e857b44b0f049182e4e4b83fe55668874e'
PERSONA = Path(__file__).with_name('formal_player.md').read_text(encoding='utf8')
LATCH = OUT/'F12.lock'
PLAYER = PRIVATE/'formal/active.json'


def backup_check():
    root = plain(PRIVATE/'backups'/BACKUP_ID)
    if digest(plain(root/'manifest.json'))!=BACKUP_SHA:
        raise RuntimeError('final backup manifest changed')
    return dry_run(root)


def memory_counts():
    counts = [0,0,0]
    for path in directory('formal').glob('*/memory.sqlite3'):
        with contextlib.closing(sqlite3.connect(plain(path).as_uri()+'?mode=ro',uri=True)) as db:
            for i,table in enumerate(('memory','revision','checkpoint')):
                counts[i] += db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
    return counts


def session_id():
    if not PLAYER.exists():
        return None
    return json.loads(plain(PLAYER).read_text(encoding='utf8'))['session']


def select(mode):
    uid = session_id()
    if mode=='resume' and uid:
        return uid
    if mode!='first' or uid or any(memory_counts()):
        raise RuntimeError('first/resume mismatch')
    uid = fresh('formal')
    with plain(PLAYER).open('x',encoding='utf8') as file:
        json.dump({'session':uid},file)
    return uid


def quota_status(stop):
    with Server(stop,workspace=plain(PRIVATE/'adaptation/b3/empty-player')) as server:
        detail=server.rpc('account/rateLimits/read',{'excludeResetCreditDetails':False})
        limits=(detail.get('rateLimitsByLimitId') or {}).get('codex') or detail.get('rateLimits') or {}
        credits=limits.get('credits') or {}
        snapshot=dict(server.meta['quota'])
        if type(credits.get('hasCredits')) is bool:
            snapshot['credits_available']=credits['hasCredits']
        listed = server.rpc('model/list',dict(limit=100,includeHidden=True))['data']
        low = any(r['reasoningEffort']=='low' for model in listed if model['model']==MODEL
                  for r in model['supportedReasoningEfforts'])
        return snapshot, low


@contextlib.contextmanager
def connect(uid,stop):
    cwd = plain(directory('formal')/uid/'empty-player')
    with scoped('formal',uid) as mem, Server(stop,workspace=cwd) as server:
        guard(server.meta['quota'])
        server.start(PERSONA,('low',))
        yield Journal(mem),server


class Journal:
    def __init__(self,mem):
        self.mem = mem
        self.data = mem.restore()['checkpoint']
        self.data.setdefault('adaptation',{})
        self.data.setdefault('actions',{})
        self.data.setdefault('turn',0)

    def save(self, **values):
        updated = self.data | values
        self.mem.save([], 'formal', 'observation', 'checkpoint', updated)
        self.data = updated

    def reserve(self):
        turn = self.data['turn']+1
        self.save(turn=turn)
        return turn

    def begin_action(self, action_id):
        if action_id in self.data['actions']:
            raise RuntimeError('action already attempted')
        self.save(actions=self.data['actions'] | {action_id: 'pending_reobserve'})

    def feedback(self, report):
        if self.data['actions'].get(report.action_id) not in ('pending_reobserve','unconfirmed'):
            raise RuntimeError('unknown or complete action')
        self.save(actions=self.data['actions'] | {
            report.action_id: 'confirmed' if report.visible else 'unconfirmed'})

    def template(self, key, png, meaning, verified):
        import hashlib
        if verified is not True or not key.isascii() or not key.isalnum() or len(key)>32:
            raise ValueError('template requires verified generic hint')
        root = plain(directory('formal')/self.mem.run.split('/')[-1]/'icons')
        root.mkdir(exist_ok=True)
        digest = hashlib.sha256(png).hexdigest()
        path = plain(root/(digest+'.png'))
        if not path.exists():
            with path.open('xb') as file:
                file.write(png)
        self.save(adaptation=self.data['adaptation'] | {key: {'icon':digest,'meaning':meaning}})

    def restore_view(self):
        return {k:self.data[k] for k in ('goal','last_decision','pending','adaptation') if k in self.data}
