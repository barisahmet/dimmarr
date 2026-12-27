"""SQLite state: per-file index, per-(file, language) results, persistent queue and history."""
import json, sqlite3, threading, time

QUEUE_SCHEMA = """
create table if not exists queue(
    id integer primary key autoincrement, path text, langs text, source text, prio int, force int,
    added real, notbefore real default 0, rerun int default 0, output text, mode text, excluded text);
"""

SCHEMA = QUEUE_SCHEMA + """
create table if not exists files(
    path text primary key, vsig text, info text, langs text, scanned real);
create table if not exists tracks(
    path text, lang text, src text, ssig text, status text, colored_hash text, style text,
    stats text, err text, updated real, primary key(path, lang));
create table if not exists failures(path text primary key, message text, ts real);
create table if not exists history(
    id integer primary key autoincrement, ts real, path text, lang text, event text, source text, detail text);
create index if not exists history_ts on history(ts);
create index if not exists tracks_status on tracks(status);
create table if not exists kv(k text primary key, v text);
create table if not exists backups(
    path text, lang text, kind text, orig text, backup text, meta text, written text, created real,
    whash text, orphaned real, primary key(path, lang));
create index if not exists backups_whash on backups(whash);
create table if not exists outputs(hash text, lang text, primary key(hash, lang)) without rowid;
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
        # Previous queues had UNIQUE(path, prio), which merged incompatible output choices.
        if "mode" not in {r[1] for r in self.c.execute("pragma table_info(queue)")}:
            self.c.executescript("""
                begin immediate;
                alter table queue rename to old_queue;
            """ + QUEUE_SCHEMA + """
                insert into queue(id,path,langs,source,prio,force,added,notbefore,rerun,output)
                    select id,path,langs,source,prio,force,added,notbefore,0,output from old_queue;
                -- Older Mass Apply requests did not record whether to target missing or outdated tracks.
                -- Keep ambiguous requests visible for review, but never broaden their scope on restart.
                update queue set mode='review' where source='mass apply' and force=0;
                update queue set mode='all' where source='mass apply' and force=1;
                update queue set mode='undo' where source='mass undo';
                drop table old_queue;
                commit;
            """)
        self.c.execute("create index if not exists queue_path on queue(path,prio)")
        self.lock = threading.RLock()
        self.claimed = set()
        # subtitle files written before their contents were noted on their own (see put_output)
        self.x("insert or ignore into outputs select colored_hash, lang from tracks where colored_hash is not null "
               "and stats like '%\"output\": \"external\"%'")
        # Retain evidence for pre-ID embedded replacements before orphan cleanup removes their old tracks.
        for path, lang, meta, digest, stats in self.q(
                "select path,lang,meta,colored_hash,stats from backups join tracks using(path,lang) "
                "where kind='emb' and status='done' and colored_hash is not null"):
            meta = json.loads(meta or "null") or {}
            if not meta.get("id") and "outputHash" not in meta:
                stats = json.loads(stats or "null") or {}
                meta.update(outputHash=digest, videoSig=stats.get("vsig"), cueCount=stats.get("lines"))
                self.x("update backups set meta=? where path=? and lang=?", (json.dumps(meta), path, lang))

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
            self.c.execute("delete from failures where path=?", (path,))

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

    def embedded_backups(self, lang):
        return [self._bk(r) for r in self.q(f"select {self.COLS} from backups where kind='emb' and lang=?", (lang,))]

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

    def put_output(self, digest, lang):
        """the contents of a dimmed subtitle file, noted before it is written. It is still known as Dimmarr's when
        its record is missing: after an interrupted job, or in a folder that was renamed."""
        self.x("insert or ignore into outputs values(?,?)", (digest, lang))

    def is_output(self, digest, lang):
        return bool(self.q("select 1 from outputs where hash=? and lang=?", (digest, lang)))

    def move_tracks(self, old, new):
        """a renamed video keeps its records, unless there are some for the new name already"""
        with self.lock:
            if not self.q("select 1 from tracks where path=? limit 1", (new,)):
                self.x("update tracks set path=? where path=?", (new, old))

    def put_track(self, path, lang, **kw):
        with self.lock:
            cur = self.tracks(path).get(lang, {})
            cur.update(kw)
            self.x("insert or replace into tracks values(?,?,?,?,?,?,?,?,?,?)",
                   (path, lang, cur.get("src"), cur.get("ssig"), cur.get("status"), cur.get("colored_hash"),
                    cur.get("style"), json.dumps(cur.get("stats")), cur.get("err"), time.time()))

    # ---- queue
    def enqueue(self, path, langs=None, source="manual", prio=5, force=False, output=None, mode=None):
        """Merge compatible work only. A pending duplicate keeps its delay and runs just once."""
        with self.lock:
            rows = self.q("select id,langs,source,output,mode,excluded from queue where path=? and prio=?",
                          (path, prio))
            for i, raw, src, prior, policy, excluded in rows:
                if (prior, policy, src) != (output, mode, source) or json.loads(excluded or "[]"):
                    continue
                merged = merge_langs(json.loads(raw or "null"), langs)
                self.c.execute("update queue set langs=?,force=max(force,?),rerun=? where id=?",
                               (json.dumps(merged), int(force), int(i in self.claimed), i))
                return False
            self.c.execute("insert into queue(path,langs,source,prio,force,added,output,mode) "
                           "values(?,?,?,?,?,?,?,?)", (path, json.dumps(langs), source, prio, int(force),
                                                      time.time(), output, mode))
            return True

    def enqueue_many(self, items, source, prio, force, langs, output=None, mode=None, running=()):
        n = 0
        with self.lock:
            self.c.execute("begin")
            try:
                for p in items:
                    selected = items[p] if isinstance(items, dict) else langs
                    if mode:
                        self.cancel_opposite(p, mode == "undo", running, selected, output)
                    n += self.enqueue(p, selected, source, prio, force, output, mode)
                self.c.execute("commit")
            except BaseException:
                self.c.execute("rollback")
                raise
        return n

    def next_job(self, max_prio=None, min_prio=None, skip=(), skip_paths=(), claim=True):
        sql = "select id,path,langs,source,prio,force,output,mode,excluded from queue where notbefore<=? and mode is not 'review'"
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
        with self.lock:
            r = self.q(sql, args)
            if not r:
                return None
            i, p, langs, src, prio, force, output, mode, excluded = r[0]
            if claim:
                self.claimed.add(i)
            return {"id": i, "path": p, "langs": json.loads(langs or "null"), "source": src, "prio": prio,
                    "force": bool(force), "output": output, "mode": mode, "excluded": json.loads(excluded or "[]")}

    def cancel_opposite(self, path, undo, running=(), langs=None, output=None):
        """Supersede only overlapping languages. Wildcard requests remember exclusions."""
        removed = 0
        selected = set(langs or ["all"])
        with self.lock:
            for i, raw, prior, excluded, mode in self.q("select id,langs,output,excluded,mode from queue where path=?", (path,)):
                if mode != "review" and (prior == "undo") == undo and (undo or output is None or output == prior):
                    continue
                old = set(json.loads(raw or "null") or ["all"])
                if "all" not in selected:
                    if old & {"all", "auto"}:
                        omit = sorted(set(json.loads(excluded or "[]")) | selected)
                        self.x("update queue set excluded=? where id=?", (json.dumps(omit), i))
                        continue
                    if not old & selected:
                        continue
                    left = old - selected
                    if left:
                        self.x("update queue set langs=? where id=?", (json.dumps(sorted(left)), i))
                        continue
                if i in running or i in self.claimed:
                    # The current pass may already be writing. Never retry it if it is deferred.
                    self.x("update queue set rerun=0, excluded='[\"all\"]' where id=?", (i,))
                else:
                    self.c.execute("delete from queue where id=?", (i,))
                    removed += 1
        return removed

    def dequeue(self, job_id):
        with self.lock:
            self.claimed.discard(job_id)
            self.x("delete from queue where id=?", (job_id,))

    def finish(self, job_id):
        """done: remove the entry unless another request came in meanwhile (then it runs once more)"""
        with self.lock:
            self.claimed.discard(job_id)
            if self.c.execute("delete from queue where id=? and rerun=0", (job_id,)).rowcount:
                return False
            self.c.execute("update queue set rerun=0 where id=?", (job_id,))
            return True

    def postpone(self, job_id, seconds):
        with self.lock:
            self.claimed.discard(job_id)
            self.x("delete from queue where id=? and excluded='[\"all\"]'", (job_id,))
            self.x("update queue set notbefore=?,rerun=0 where id=?", (time.time() + seconds, job_id))

    def remove_queued(self, ids):
        with self.lock:
            for i in ids:
                self.dequeue(i)

    def queue_list(self, limit=200, offset=0):
        rows = self.q("select id, path, langs, source, prio, force, added, notbefore, output, mode, excluded from queue order by prio, id "
                      "limit ? offset ?", (limit, offset))
        return [{"id": r[0], "path": r[1], "langs": json.loads(r[2] or "null"), "source": r[3], "prio": r[4],
                 "force": bool(r[5]), "added": r[6], "notbefore": r[7], "output": r[8], "mode": r[9],
                 "excluded": json.loads(r[10] or "[]")} for r in rows]

    def queue_count(self):
        return self.q("select count(*) from queue")[0][0]

    def queue_clear(self, bulk_only=True):
        with self.lock:
            self.x("delete from queue where prio>=?", (5 if bulk_only else 0,))
            self.claimed.intersection_update(i for i, in self.q("select id from queue"))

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
