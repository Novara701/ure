"""SQLite storage. One connection per thread, WAL mode, no ORM."""
import json
import secrets
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, uid TEXT NOT NULL, parent_id TEXT, query TEXT NOT NULL, mode TEXT NOT NULL,
    status TEXT NOT NULL, stage TEXT, created REAL NOT NULL, finished REAL, error TEXT,
    plan TEXT, report TEXT, exclude TEXT, stats TEXT
);
CREATE INDEX IF NOT EXISTS runs_uid ON runs (uid, created);
CREATE TABLE IF NOT EXISTS sources (
    run_id TEXT NOT NULL, sid TEXT NOT NULL, data TEXT NOT NULL, PRIMARY KEY (run_id, sid)
);
CREATE TABLE IF NOT EXISTS events (
    run_id TEXT NOT NULL, seq INTEGER NOT NULL, ts REAL NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE TABLE IF NOT EXISTS cache (key TEXT PRIMARY KEY, ts REAL NOT NULL, body TEXT NOT NULL);
"""


class DB:
    def __init__(self, path):
        self.path = str(path)
        self._local = threading.local()
        c = self.conn()
        c.executescript(SCHEMA)

    def conn(self):
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            c.execute("PRAGMA busy_timeout=8000")
            self._local.c = c
        return c

    # runs
    def create_run(self, uid, query, mode, parent_id=None, exclude=None):
        run_id = secrets.token_urlsafe(12)
        self.conn().execute(
            "INSERT INTO runs (id, uid, parent_id, query, mode, status, stage, created, exclude) VALUES (?,?,?,?,?,?,?,?,?)",
            (run_id, uid, parent_id, query, mode, "queued", "Waiting for a free slot", time.time(), json.dumps(exclude or [])),
        )
        return run_id

    def get_run(self, run_id):
        row = self.conn().execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return self._run(row)

    @staticmethod
    def _run(row):
        if row is None:
            return None
        d = dict(row)
        for k in ("plan", "report", "exclude", "stats"):
            d[k] = json.loads(d[k]) if d.get(k) else None
        return d

    def set_status(self, run_id, status, stage=None, error=None):
        finished = time.time() if status in ("done", "error") else None
        self.conn().execute(
            "UPDATE runs SET status=?, stage=COALESCE(?, stage), error=COALESCE(?, error), finished=COALESCE(?, finished) WHERE id=?",
            (status, stage, error, finished, run_id),
        )

    def set_plan(self, run_id, plan):
        self.conn().execute("UPDATE runs SET plan=? WHERE id=?", (json.dumps(plan), run_id))

    def save_report(self, run_id, report, stats):
        self.conn().execute(
            "UPDATE runs SET report=?, stats=? WHERE id=?", (json.dumps(report), json.dumps(stats), run_id)
        )

    def recent_report(self, row):
        """Reuse only a visitor's own completed work. Deleting the run deletes this cache too."""
        saved = self.conn().execute(
            "SELECT report FROM runs WHERE uid=? AND query=? AND mode=? AND status='done' "
            "AND finished>? AND report IS NOT NULL ORDER BY finished DESC LIMIT 1",
            (row["uid"], row["query"], row["mode"], time.time() - 3600),
        ).fetchone()
        return json.loads(saved["report"]) if saved else None

    def list_runs(self, uid, limit=100):
        rows = self.conn().execute(
            "SELECT id, parent_id, query, mode, status, created, finished FROM runs WHERE uid=? ORDER BY created DESC LIMIT ?",
            (uid, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    def children(self, run_id, uid):
        rows = self.conn().execute(
            "SELECT id, query, mode, status, created FROM runs WHERE parent_id=? AND uid=? ORDER BY created", (run_id, uid)
        ).fetchall()
        return [dict(r) for r in rows]

    def delete_run(self, run_id, uid):
        c = self.conn()
        row = c.execute("SELECT id FROM runs WHERE id=? AND uid=?", (run_id, uid)).fetchone()
        if not row:
            return False
        for table in ("events", "sources"):
            c.execute(f"DELETE FROM {table} WHERE run_id=?", (run_id,))
        c.execute("DELETE FROM runs WHERE id=?", (run_id,))
        c.execute("UPDATE runs SET parent_id=NULL WHERE parent_id=?", (run_id,))
        return True

    def delete_all(self, uid):
        ids = [r["id"] for r in self.conn().execute("SELECT id FROM runs WHERE uid=?", (uid,)).fetchall()]
        for i in ids:
            self.delete_run(i, uid)
        return len(ids)

    def prune(self, retention_days, cache_days=14):
        c = self.conn()
        cutoff = time.time() - retention_days * 86400
        for r in c.execute("SELECT id, uid FROM runs WHERE created < ?", (cutoff,)).fetchall():
            self.delete_run(r["id"], r["uid"])
        c.execute("DELETE FROM cache WHERE ts < ?", (time.time() - cache_days * 86400,))

    def recover_orphans(self):
        self.conn().execute(
            "UPDATE runs SET status='error', error='The server restarted while this research was running. Start it again.', finished=? "
            "WHERE status IN ('queued','running')",
            (time.time(),),
        )

    # sources
    def save_source(self, run_id, sid, data):
        self.conn().execute(
            "INSERT INTO sources (run_id, sid, data) VALUES (?,?,?) ON CONFLICT(run_id, sid) DO UPDATE SET data=excluded.data",
            (run_id, sid, json.dumps(data)),
        )

    def get_sources(self, run_id):
        rows = self.conn().execute("SELECT sid, data FROM sources WHERE run_id=?", (run_id,)).fetchall()
        out = [json.loads(r["data"]) for r in rows]
        out.sort(key=lambda s: int(s["sid"][1:]))
        return out

    # events
    def add_event(self, run_id, kind, payload):
        c = self.conn()
        for attempt in range(5):
            try:
                c.execute(
                    "INSERT INTO events (run_id, seq, ts, kind, payload) "
                    "SELECT ?, COALESCE(MAX(seq), 0) + 1, ?, ?, ? FROM events WHERE run_id=?",
                    (run_id, time.time(), kind, json.dumps(payload), run_id),
                )
                return
            except sqlite3.IntegrityError:
                time.sleep(0.01 * (attempt + 1))
        raise RuntimeError("could not record event")

    def events_after(self, run_id, seq=0):
        rows = self.conn().execute(
            "SELECT seq, ts, kind, payload FROM events WHERE run_id=? AND seq>? ORDER BY seq", (run_id, seq)
        ).fetchall()
        return [{"seq": r["seq"], "ts": r["ts"], "kind": r["kind"], "payload": json.loads(r["payload"])} for r in rows]

    # cache
    def cache_get(self, key, ttl):
        row = self.conn().execute("SELECT ts, body FROM cache WHERE key=?", (key,)).fetchone()
        if row and time.time() - row["ts"] < ttl:
            return row["body"]
        return None

    def cache_put(self, key, body):
        self.conn().execute(
            "INSERT INTO cache (key, ts, body) VALUES (?,?,?) ON CONFLICT(key) DO UPDATE SET ts=excluded.ts, body=excluded.body",
            (key, time.time(), body),
        )
