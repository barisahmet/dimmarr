"""SQLite state: per-file index, per-(file, language) results, persistent queue and history."""
import json, sqlite3, threading, time

SCHEMA = """
create table if not exists files(
    path text primary key, vsig text, info text, langs text, scanned real);
create table if not exists tracks(
    path text, lang text, src text, ssig text, status text, colored_hash text, style text,
    stats text, err text, updated real, primary key(path, lang));
create table if not exists queue(
    id integer primary key autoincrement, path text, langs text, source text, prio int, force int,
    added real, notbefore real default 0, rerun int default 0, output text, unique(path, prio));
    -- output: embedded / external / overwrite / undo; null = the setting for that kind of job
create table if not exists history(
    id integer primary key autoincrement, ts real, path text, lang text, event text, source text, detail text);
create index if not exists history_ts on history(ts);
create index if not exists tracks_status on tracks(status);
create table if not exists kv(k text primary key, v text);
create table if not exists backups(
    path text, lang text, kind text, orig text, backup text, meta text, written text, created real,
    whash text, orphaned real, primary key(path, lang));
create index if not exists backups_whash on backups(whash);
"""

def merge_langs(a, b):
    """job languages: None = the automatic languages; a list may contain "auto" for "automatic plus these" """
    if a is None and b is None:
        return None
    sa = {"auto"} if a is None else set(a)
    sb = {"auto"} if b is None else set(b)
    return sorted(sa | sb)

class DB:
    def __init__(self, path):
        self.c = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=30)
        self.c.execute("pragma journal_mode=wal")
        self.c.executescript(SCHEMA)
        self.lock = threading.RLock()

    def q(self, sql, args=()):
        with self.lock:
            return self.c.execute(sql, args).fetchall()

    def x(self, sql, args=()):
        with self.lock:
            cur = self.c.execute(sql, args)
            return cur.lastrowid

    # ---- kv
    def kv_get(self, k, default=None):
        r = self.q("select v from kv where k=?", (k,))
        return json.loads(r[0][0]) if r else default

    def kv_set(self, k, v):
        self.x("insert or replace into kv values(?,?)", (k, json.dumps(v)))

    # ---- files index
    def file(self, path):
        r = self.q("select vsig, info, langs, scanned from files where path=?", (path,))
        if not r:
            return None
        vsig, info, langs, scanned = r[0]
        return {"vsig": vsig, "info": json.loads(info or "null"), "langs": json.loads(langs or "[]"), "scanned": scanned}

    def put_file(self, path, vsig, info, langs):
        self.x("insert or replace into files values(?,?,?,?,?)",
               (path, vsig, json.dumps(info), json.dumps(langs), time.time()))

    def drop_file(self, path):
        """forget a video; its backups are dropped or orphaned by the caller first"""
        with self.lock:
            self.c.execute("delete from files where path=?", (path,))
            self.c.execute("delete from tracks where path=?", (path,))

    # ---- originals replaced by "overwrite" (kind ext: the subtitle file at orig; kind emb: a track in the video)
    COLS = "path, lang, kind, orig, backup, meta, written, created, orphaned"

    def _bk(self, r):
        return {"path": r[0], "lang": r[1], "kind": r[2], "orig": r[3], "backup": r[4], "meta": json.loads(r[5] or "null"),
                "written": r[6], "created": r[7], "orphaned": r[8]}

    def backups(self, path):
        return {r[1]: self._bk(r) for r in self.q(f"select {self.COLS} from backups where path=?", (path,))}

    def put_backup(self, path, lang, kind, orig, backup, meta, written):
        self.x("insert or replace into backups(path, lang, kind, orig, backup, meta, written, created, whash, orphaned) "
               "values(?,?,?,?,?,?,?,?,?,null)",
               (path, lang, kind, orig, backup, json.dumps(meta), written, time.time(), (meta or {}).get("whash")))

    def orphan_backups(self, path):
        self.x("update backups set orphaned=? where path=? and orphaned is null", (time.time(), path))

    def backups_by_hash(self, whash):
        return [self._bk(r) for r in self.q(f"select {self.COLS} from backups where whash=?", (whash,))]

    def orphaned_count(self):
        return self.q("select count(*) from backups where orphaned is not null")[0][0]

    def orphaned_backups(self, whash=None, older_than=None):
        sql, args = f"select {self.COLS} from backups where orphaned is not null", []
        if whash is not None:
            sql += " and whash=?"; args.append(whash)
        if older_than is not None:
            sql += " and orphaned<?"; args.append(older_than)
        return [self._bk(r) for r in self.q(sql, args)]

    def drop_backup(self, path, lang):
        self.x("delete from backups where path=? and lang=?", (path, lang))

    def backup_paths(self):
        return [r[0] for r in self.q("select distinct path from backups where orphaned is null")]

    # ---- tracks
    def tracks(self, path):
        rows = self.q("select lang, src, ssig, status, colored_hash, style, stats, err, updated from tracks where path=?",
                      (path,))
        return {r[0]: {"src": r[1], "ssig": r[2], "status": r[3], "colored_hash": r[4], "style": r[5],
                       "stats": json.loads(r[6] or "null"), "err": r[7], "updated": r[8]} for r in rows}

    def dimmed_paths(self):
        return [r[0] for r in self.q("select distinct path from tracks where status='done' order by path")]

    def put_track(self, path, lang, **kw):
        cur = self.tracks(path).get(lang, {})
        cur.update(kw)
        self.x("insert or replace into tracks values(?,?,?,?,?,?,?,?,?,?)",
               (path, lang, cur.get("src"), cur.get("ssig"), cur.get("status"), cur.get("colored_hash"),
                cur.get("style"), json.dumps(cur.get("stats")), cur.get("err"), time.time()))

    # ---- queue
    def enqueue(self, path, langs=None, source="manual", prio=5, force=False, output=None):
        """returns True when added. One entry per path and priority: a second request is merged into the existing
        one (languages, force; the newest explicit output wins) and marks it to run again if it is already
        running, so nothing is lost."""
        with self.lock:
            cur = self.c.execute("insert or ignore into queue(path, langs, source, prio, force, added, output) "
                                 "values(?,?,?,?,?,?,?)",
                                 (path, json.dumps(langs), source, prio, int(force), time.time(), output))
            if cur.rowcount > 0:
                return True
            r = self.c.execute("select langs from queue where path=? and prio=?", (path, prio)).fetchone()
            old = json.loads(r[0] or "null") if r else None
            merged = merge_langs(old, langs)
            self.c.execute("update queue set langs=?, force=max(force, ?), rerun=1, notbefore=0, "
                           "output=coalesce(?, output) where path=? and prio=?",
                           (json.dumps(merged), int(force), output, path, prio))
            return False

    def enqueue_many(self, items, source, prio, force, langs, output=None):
        n = 0
        with self.lock:
            self.c.execute("begin")
            try:
                for p in items:
                    n += self.enqueue(p, langs, source, prio, force, output)
            finally:
                self.c.execute("commit")
        return n

    def next_job(self, max_prio=None, min_prio=None, skip=(), skip_paths=()):
        sql = "select id, path, langs, source, prio, force, output from queue where notbefore<=?"
        args = [time.time()]
        if skip_paths:
            sql += f" and path not in ({','.join('?' * len(skip_paths))})"; args += list(skip_paths)
        if max_prio is not None:
            sql += " and prio<=?"; args.append(max_prio)
        if min_prio is not None:
            sql += " and prio>=?"; args.append(min_prio)
        if skip:
            sql += f" and id not in ({','.join('?' * len(skip))})"; args += list(skip)
        sql += " order by prio, id limit 1"
        r = self.q(sql, args)
        if not r:
            return None
        i, p, langs, src, prio, force, output = r[0]
        return {"id": i, "path": p, "langs": json.loads(langs or "null"), "source": src, "prio": prio, "force": bool(force),
                "output": output}

    def cancel_opposite(self, path, undo, running=()):
        """remove queued requests of the other kind for path (processing vs undo), except running ones"""
        cond = "path=? and " + ("coalesce(output, '')!='undo'" if undo else "output='undo'")
        args = [path]
        with self.lock:
            if running:                    # a running one finishes, but must not run once more afterwards
                ph = ",".join("?" * len(running))
                self.c.execute(f"update queue set rerun=0 where {cond} and id in ({ph})", args + list(running))
                cond += f" and id not in ({ph})"; args += list(running)
            return self.c.execute(f"delete from queue where {cond}", args).rowcount

    def dequeue(self, job_id):
        self.x("delete from queue where id=?", (job_id,))

    def finish(self, job_id):
        """done: remove the entry unless another request came in meanwhile (then it runs once more)"""
        with self.lock:
            if self.c.execute("delete from queue where id=? and rerun=0", (job_id,)).rowcount:
                return False
            self.c.execute("update queue set rerun=0 where id=?", (job_id,))
            return True

    def postpone(self, job_id, seconds):
        self.x("update queue set notbefore=? where id=?", (time.time() + seconds, job_id))

    def remove_queued(self, ids):
        with self.lock:
            for i in ids:
                self.c.execute("delete from queue where id=?", (i,))

    def queue_list(self, limit=200, offset=0):
        rows = self.q("select id, path, langs, source, prio, force, added, notbefore, output from queue order by prio, id "
                      "limit ? offset ?", (limit, offset))
        return [{"id": r[0], "path": r[1], "langs": json.loads(r[2] or "null"), "source": r[3], "prio": r[4],
                 "force": bool(r[5]), "added": r[6], "notbefore": r[7], "output": r[8]} for r in rows]

    def queue_count(self):
        return self.q("select count(*) from queue")[0][0]

    def queue_clear(self, bulk_only=True):
        self.x("delete from queue where prio>=?", (5 if bulk_only else 0,))

    # ---- history
    def add_history(self, path, lang, event, source, detail=None):
        self.x("insert into history(ts, path, lang, event, source, detail) values(?,?,?,?,?,?)",
               (time.time(), path, lang, event, source, json.dumps(detail or {})))

    def history(self, limit=50, offset=0, event=None, path_prefix=None):
        where, args = " where 1=1", []
        if event:
            where += " and h.event=?"; args.append(event)
        if path_prefix:
            prefix = path_prefix.rstrip("/") + "/"           # not LIKE: folder names contain % and _
            where += " and substr(h.path, 1, ?) = ?"; args += [len(prefix), prefix]
        total = self.q("select count(*) from history h" + where, args)[0][0]
        rows = self.q("select h.id, h.ts, h.path, h.lang, h.event, h.source, h.detail, f.info from history h "
                      "left join files f on f.path=h.path" + where + " order by h.id desc limit ? offset ?",
                      args + [limit, offset])
        out = []
        for r in rows:
            d = json.loads(r[6] or "{}")
            if d.get("duration") is None and r[7]:         # older records: the video length from the index
                d["duration"] = (json.loads(r[7]) or {}).get("duration")
            out.append({"id": r[0], "ts": r[1], "path": r[2], "lang": r[3], "event": r[4], "source": r[5], "detail": d})
        return total, out

    def prune_history(self, keep_days=90):
        self.x("delete from history where ts<?", (time.time() - keep_days * 86400,))

    # ---- stats
    def status_counts(self):
        return dict(self.q("select status, count(*) from tracks group by 1"))

    def done_last_hour(self):
        return self.q("select count(*) from history where event='processed' and ts>?", (time.time() - 3600,))[0][0]
