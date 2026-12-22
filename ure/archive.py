"""Private, immutable reports shared between independent Vercel invocations."""
import gzip
import hashlib
import hmac
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor


class Archive:
    def __init__(self, settings, store=None):
        if store is None:
            from vercel.blob import sync as store
        self.store = store
        self.secret = settings.secret.encode()
        self.retention = settings.retention_days * 86400

    def prefix(self, uid):
        # Do not store browser cookies or question text in object names.
        return "ure/" + hmac.new(self.secret, uid.encode(), hashlib.sha256).hexdigest() + "/"

    def save(self, run, events):
        info = {k: v for k, v in run.items() if k not in {"uid", "stats"}}
        info["events"] = events
        body = gzip.compress(json.dumps(info, ensure_ascii=False).encode(), compresslevel=4)
        self.store.put_blob(self.prefix(run["uid"]) + run["id"], body, access="private",
                            content_type="application/octet-stream", add_random_suffix=False)

    def read(self, uid, rid):
        if not re.fullmatch(r"[A-Za-z0-9_-]{16}", rid):
            return None
        # Private downloads may be cached for a short time after deletion.
        # Check the storage catalog before allowing a direct report or export.
        path = self.prefix(uid) + rid
        if not any(item.pathname == path for item in self.store.query_blobs(prefix=path)):
            return None
        return self._download(uid, rid)

    def _download(self, uid, rid):
        try:
            raw = self.store.get_blob(self.prefix(uid) + rid, access="private")
        except self.store.BlobNotFoundError:
            return None
        row = json.loads(gzip.decompress(raw.body))
        if row["id"] != rid or row["created"] < time.time() - self.retention:
            return None
        return dict(row, uid=uid)

    def _paths(self, uid):
        prefix = self.prefix(uid)
        return [obj for obj in self.store.query_blobs(prefix=prefix) if obj.pathname.startswith(prefix)]

    def list_runs(self, uid, limit=100):
        objects = sorted(self._paths(uid), key=lambda obj: obj.uploaded_at, reverse=True)
        def summary(obj):
            row = self._download(uid, obj.pathname.rsplit("/", 1)[1])
            if row:
                return {k: row.get(k) for k in ("id", "parent_id", "mode", "created", "query", "status", "finished")}
        if not objects:
            return []
        with ThreadPoolExecutor(max_workers=min(len(objects), 6)) as pool:
            return [r for r in pool.map(summary, objects[:limit]) if r]

    def delete_run(self, rid, uid):
        if not self.read(uid, rid):
            return False
        self.store.delete_blob(self.prefix(uid) + rid)
        return True

    def prune(self):
        cutoff = time.time() - self.retention
        keys = [obj.pathname for obj in self.store.query_blobs(prefix="ure/")
                if obj.pathname.startswith("ure/") and obj.uploaded_at.timestamp() < cutoff]
        self._remove(keys)
        return len(keys)

    def delete_all(self, uid):
        self._remove([obj.pathname for obj in self._paths(uid)])

    def _remove(self, keys):
        for offset in range(0, len(keys), 1000):
            self.store.delete_blob(keys[offset:offset+1000])
