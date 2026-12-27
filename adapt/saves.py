"""Read-only source snapshots. Recovery can only export a new, private staging tree."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import stat
import psutil
import win32gui

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = ROOT/'private-local'
SOURCE = Path.home()/'Saved Games'/'Quantic Dream'/'Detroit Become Human'


def stamp():
    return datetime.now().astimezone().strftime('%Y%m%d-%H%M%S-%f%z')


def plain(p):
    for node in (p, *p.parents):
        if node.is_symlink() or node.is_junction() or (node.exists() and
                getattr(node.lstat(), 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('reparse point')
    return p


def digest(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def scan(root):
    plain(root)
    if not root.is_dir():
        raise ValueError('missing directory')
    files, dirs = {}, []
    def walk(d):
        for f in sorted(d.iterdir()):
            plain(f)
            key = f.relative_to(root).as_posix()
            if f.is_dir():
                dirs.append(key)
                walk(f)
            elif f.is_file():
                before = f.stat()
                sha = digest(f)
                after = f.stat()
                if (before.st_size, before.st_mtime_ns, before.st_ino) != (
                        after.st_size, after.st_mtime_ns, after.st_ino):
                    raise RuntimeError('file changed while hashing')
                files[key] = dict(size=after.st_size, mtime_ns=after.st_mtime_ns,
                                  sha256=sha, identity=after.st_ino)
            else:
                raise ValueError('unsupported file')
    walk(root)
    if not any(k.lower().endswith('.qdsav') for k in files):
        raise ValueError('no save files')
    return dict(files=files, dirs=dirs)


def content(tree):
    return (tree['dirs'], {k:(v['size'], v['mtime_ns'], v['sha256'])
                           for k,v in tree['files'].items()})


def copy_new(src, dest, tree):
    plain(dest).mkdir(parents=True, exist_ok=False)
    for key in tree['dirs']:
        (dest/key).mkdir()
    for key,v in tree['files'].items():
        with plain(src/key).open('rb') as a, plain(dest/key).open('xb') as b:
            shutil.copyfileobj(a, b)
        t = v['mtime_ns']
        import os
        os.utime(dest/key, ns=(t,t))
    return scan(dest)


def active():
    names = {str(p.info['name']).lower() for p in psutil.process_iter(['name'])}
    return dict(game=bool(win32gui.FindWindow(None,'Detroit: Become Human')) or
                'detroitbecomehuman.exe' in names, steam='steam.exe' in names)


def backup():
    run = plain(PRIVATE/'backups'/stamp())
    run.mkdir(parents=True, exist_ok=False)
    start = active()
    a = scan(SOURCE)
    b = copy_new(SOURCE, run/'tree', a)
    c = scan(SOURCE)
    end = active()
    ok = a == c and content(a) == content(b)
    report = dict(begin=start, end=end, finished=stamp(), source=str(SOURCE),
                  stable=a==c, verified=ok, status='provisional' if ok else 'inconsistent',
                  before=a, copied=b, after=c)
    with (run/'manifest.json').open('x', encoding='utf8') as f:
        json.dump(report,f,ensure_ascii=False,indent=2)
    print(run.name, start, end, report['status'], 'unchanged', a==c)
    if not ok:
        raise RuntimeError('retain inconsistent snapshot for inspection only')
    return run


def verify(run, compare=False):
    if run.parent != PRIVATE/'backups' or run.name in ('','..','.'):
        raise ValueError('invalid backup id')
    m = json.loads(plain(run/'manifest.json').read_text(encoding='utf8'))
    tree = scan(run/'tree')
    if (not m['verified'] or m['before'] != m['after'] or
            content(tree) != content(m['copied']) or content(tree) != content(m['before'])):
        raise RuntimeError('verification failed')
    print('verified',run.name,'manifest',digest(run/'manifest.json'))
    for k,v in tree['files'].items():
        print(Path(k).suffix, v['size'],datetime.fromtimestamp(v['mtime_ns']/1e9).astimezone().isoformat(),v['sha256'])
    if compare:
        print('source identical',scan(SOURCE)==m['before'],active())
    return tree


def dry_run(run):
    """Compute a recovery plan in memory. No writes, directory creation or staging."""
    tree=verify(run)
    dest=plain(PRIVATE/'recovery'/stamp()/SOURCE.name)
    if dest.exists():
        raise FileExistsError(dest)
    targets=set()
    for key in tree['dirs']+list(tree['files']):
        target=plain(dest/key).resolve()
        if not target.is_relative_to(dest.resolve()) or target in targets or target.exists():
            raise ValueError('unsafe recovery target')
        targets.add(target)
    size=sum(v['size'] for v in tree['files'].values())
    if shutil.disk_usage(PRIVATE).free < size:
        raise RuntimeError('insufficient staging space')
    return dict(files=len(tree['files']),dirs=len(tree['dirs']),bytes=size,writes=0,
                staging_only=True,active=active())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['backup','verify','compare','stage-recovery','dry-run'])
    parser.add_argument('id',nargs='?')
    args = parser.parse_args()
    if args.action != 'backup' and not args.id:
        parser.error('backup id required')
    run = backup() if args.action=='backup' else PRIVATE/'backups'/args.id
    if args.action=='dry-run':
        print(dry_run(run))
        return
    tree = verify(run,args.action=='compare')
    if args.action=='stage-recovery':
        if any(active().values()):
            raise RuntimeError('close game and Steam before staging')
        dest = PRIVATE/'recovery'/stamp()/SOURCE.name
        if content(copy_new(run/'tree',dest,tree))!=content(tree):
            raise RuntimeError('staging verification failed')
        print('Staged only. Live saves untouched.',dest)


if __name__=='__main__':
    main()
