"""Transactional, playthrough-scoped memory independent of game saves."""
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

CATEGORIES = frozenset(("story", "relationship", "clue", "choice", "goal", "space",
                        "stance", "impression", "commentary", "chapter"))
KINDS = frozenset(("fact", "inference", "unverified", "corrected"))
SCHEMA = """
CREATE TABLE IF NOT EXISTS memory (
 run TEXT, key TEXT, category TEXT, kind TEXT, text TEXT, source TEXT,
 scene TEXT, confidence REAL, event TEXT, updated REAL,
 PRIMARY KEY (run,key)
);
CREATE TABLE IF NOT EXISTS revision (
 id INTEGER PRIMARY KEY, run TEXT, key TEXT, snapshot TEXT, at REAL
);
CREATE TABLE IF NOT EXISTS checkpoint (
 run TEXT PRIMARY KEY, scene TEXT, context TEXT, at REAL
);
"""


class Memory:
    def __init__(self, path, run):
        self.path, self.run = Path(path), run
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path)
        try:
            self.db.row_factory = sqlite3.Row
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=FULL")
            self.db.executescript(SCHEMA)
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def save(self, entries, scene, source, event, checkpoint=None):
        if not all(isinstance(value, str) and value for value in (scene, source, event)):
            raise ValueError("missing provenance")
        now = time.time()
        with self.db:
            for entry in entries:
                key, category, kind, value, confidence = (entry[k] for k in
                    ("key", "category", "kind", "text", "confidence"))
                if (category not in CATEGORIES or kind not in KINDS
                        or type(confidence) not in (int, float) or not 0 <= confidence <= 1
                        or not isinstance(key, str) or not 1 <= len(key) <= 128
                        or not isinstance(value, str) or not 1 <= len(value.strip()) <= 1500):
                    raise ValueError("invalid memory")
                old = self.db.execute("SELECT * FROM memory WHERE run=? AND key=?",
                                      (self.run, key)).fetchone()
                if kind in ("fact", "corrected") and source not in ("observation", "user", "simulator"):
                    raise ValueError("fact requires direct evidence")
                if old and old["category"] != category:
                    raise ValueError("category cannot change")
                if old and old["kind"] == "fact" and kind not in ("fact", "corrected"):
                    raise ValueError("inference cannot overwrite fact")
                if kind == "corrected" and old is None:
                    raise ValueError("correction requires original entry")
                if old and tuple(old)[2:9] == (category, kind, value, source, scene, confidence, event):
                    continue
                if old:
                    self.db.execute("INSERT INTO revision(run,key,snapshot,at) VALUES(?,?,?,?)",
                                    (self.run, key, json.dumps(dict(old), ensure_ascii=False), now))
                self.db.execute("INSERT OR REPLACE INTO memory VALUES(?,?,?,?,?,?,?,?,?,?)",
                                (self.run, key, category, kind, value, source, scene, confidence, event, now))
            if checkpoint is not None:
                if not isinstance(checkpoint, dict):
                    raise ValueError("checkpoint must be an object")
                existing = self.db.execute("SELECT scene,context FROM checkpoint WHERE run=?",
                                           (self.run,)).fetchone()
                if existing and existing["scene"] == scene:
                    checkpoint = {**json.loads(existing["context"]), **checkpoint}
                self.db.execute("INSERT OR REPLACE INTO checkpoint VALUES(?,?,?,?)",
                                (self.run, scene, json.dumps(checkpoint, ensure_ascii=False,
                                                            allow_nan=False), now))

    def restore(self):
        checkpoint = self.db.execute("SELECT * FROM checkpoint WHERE run=?", (self.run,)).fetchone()
        # Give each category room even after an extended stream of new remarks.
        entries = []
        for category in sorted(CATEGORIES):
            rows = self.db.execute("""SELECT key,category,kind,text,source,scene,confidence,event,updated
                FROM memory WHERE run=? AND category=?
                ORDER BY updated DESC, key LIMIT ?""",
                (self.run, category, 12 if category == "relationship" else 4))
            entries.extend(dict(row) for row in rows)
        return dict(run=self.run, scene=checkpoint["scene"] if checkpoint else None,
                    checkpoint=json.loads(checkpoint["context"]) if checkpoint else {},
                    entries=entries)

    def history(self, key):
        rows = self.db.execute("SELECT snapshot FROM revision WHERE run=? AND key=? ORDER BY id",
                               (self.run, key))
        return [json.loads(row[0]) for row in rows]

    def backup(self, destination):
        destination = Path(destination)
        if destination.resolve() == self.path.resolve():
            raise ValueError("backup must be separate")
        work = destination.with_suffix(".pending")
        with closing(sqlite3.connect(work)) as target:
            self.db.backup(target)
            if target.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("backup failed integrity check")
            target.execute("PRAGMA journal_mode=DELETE")
        work.replace(destination)


def recover(backup, destination):
    """Restore to a new path, preserving the original database for diagnosis."""
    backup, destination = Path(backup).resolve(), Path(destination)
    with closing(sqlite3.connect(backup.as_uri() + "?mode=ro", uri=True)) as source:
        if source.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("backup failed integrity check")
        with destination.open("xb"):
            pass
        try:
            with closing(sqlite3.connect(destination)) as target:
                source.backup(target)
                target.execute("PRAGMA journal_mode=DELETE")
        except BaseException:
            destination.unlink(missing_ok=True)
            raise


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Inspect or recover a project memory database")
    subparsers = parser.add_subparsers(dest="operation", required=True)
    inspect = subparsers.add_parser("inspect")
    inspect.add_argument("database", type=Path)
    inspect.add_argument("run")
    restore = subparsers.add_parser("recover")
    restore.add_argument("backup", type=Path)
    restore.add_argument("destination", type=Path)
    args = parser.parse_args()
    if args.operation == "recover":
        recover(args.backup, args.destination)
    else:
        if not args.database.is_file():
            parser.error("database does not exist")
        db = Memory(args.database, args.run)
        try:
            print(json.dumps(db.restore(), ensure_ascii=True, indent=2))
        finally:
            db.close()


if __name__ == "__main__":
    main()
