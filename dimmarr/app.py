"""The service: queue workers, scheduled tasks, connections, health. The web server talks to an App."""
import fcntl, hashlib, json, logging, os, platform, re, shutil, subprocess, sys, threading, time, traceback
import urllib.error, urllib.request

from . import __version__, engine, languages as L, logs
from .config import Config
from .db import DB
from .integrations import Arr, Bazarr, MediaServer, Notifier, Plex, friendly, map_path

log = logging.getLogger("dimmarr.app")
qlog = logging.getLogger("dimmarr.queue")
slog = logging.getLogger("dimmarr.scan")
blog = logging.getLogger("dimmarr.bazarr")
plog = logging.getLogger("dimmarr.plex")

AUTOMATIC_SOURCES = {"scan", "bazarr", "plex", "sonarr", "radarr", "repair"}
PRIO_NEW = 1        # downloads (Bazarr / Sonarr / Radarr / manual "process now")
PRIO_UNDO = 2       # "Undo Dimming" (after any processing of the same file that was asked for first)
PRIO_SCAN = 5       # found by the library scan
PLACEMENT_CHECK = 2  # Repair Dimmed Tracks looks for tracks out of place again when this is newer than the last look
PRIO_MASS_UNDO = 8  # Mass Apply → Undo (its own entries: never merged with processing requests)
PRIO_MASS = 9       # Mass Apply
BACKUP_GRACE_DAYS = 14   # backups of a video that vanished without a Sonarr/Radarr delete event
DEFER_SECONDS = 600
PLEX_SWEEP_SECONDS = 6 * 3600   # how often every video in Plex is looked at for subtitles Plex downloaded
PLEX_LIST_CHECKS = (60, 1800, 6 * 3600, 30 * 3600)   # this long after dimming: does Plex list the right tracks?
PLEX_LIST_PAUSE = 2             # seconds between two looks while Plex reads a video again
PLEX_LIST_TRIES = 8             # when a look isn't possible: again after 5, 10, 20... minutes, this many times

class App:
    def __init__(self, config_dir):
        self.config_dir = config_dir
        os.makedirs(config_dir, exist_ok=True)
        self.cfg = Config(os.path.join(config_dir, "config.json"))
        logs.setup(config_dir, self.cfg["logLevel"], self.cfg["logRetention"])
        self.db = DB(os.path.join(config_dir, "dimmarr.db"))
        self.started = time.time()
        if not self.db.kv_get("installed"):
            self.db.kv_set("installed", time.time())
        self.lock = threading.RLock()
        self.path_locks = {}
        self.running = {}            # worker name -> {path, source, started, stage}
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.tasks = {}
        self.conn_state = {}          # kind -> {"ok": bool, "message": str, "ts": float}
        self._playing = (0, set())
        self._sessions_unknown = False
        self._session_lock = threading.Lock()
        self._items = {}              # kind -> (ts, items)
        self._conns = {}              # kind -> (settings, client): Plex keeps its library sections between calls
        self._episodes = {}           # Sonarr series id -> (valid until, {path: "S01E02 · Title"})
        self._notes = []              # notification lines waiting to be sent together
        self._notes_last = 0.0
        self._notes_timer = None
        self.update_info = None
        self.cfg.listeners.append(self._on_settings)
        self._others_pass = threading.Lock()
        self._plex_lists = threading.Lock()
        self._lock_fd = None

    # ------------------------------------------------------------ lifecycle
    def acquire_lock(self):
        self._lock_fd = os.open(os.path.join(self.config_dir, "dimmarr.lock"), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Dimmarr is already running with this config folder", file=sys.stderr)
            sys.exit(3)

    def start(self):
        log.info("Dimmarr %s starting (Python %s, config %s)", __version__, platform.python_version(), self.config_dir)
        log.info("ffmpeg: %s", self.ffmpeg_version())
        def begin():
            # the clean-up walks the whole library, which can take a while on big or sleeping disks: the web UI
            # is already up meanwhile, but no file is worked on before leftovers of an earlier stop are sorted out
            try:
                n = self.cleanup_leftovers()
                if n:
                    log.info("Removed %d leftover temporary files from an earlier stop", n)
            except Exception:
                log.error("Startup clean-up failed\n%s", traceback.format_exc())
            threading.Thread(target=self._worker, args=("fast", False), daemon=True, name="worker-fast").start()
            for i in range(max(1, int(self.cfg["workers"]))):
                threading.Thread(target=self._worker, args=(f"bulk{i + 1}", True), daemon=True,
                                 name=f"worker-bulk{i + 1}").start()
        threading.Thread(target=begin, daemon=True, name="startup").start()
        self._task("Library Scan", lambda: self.cfg["scanInterval"] * 60, self.scan, first_delay=20)
        self._task("Bazarr Check", lambda: self.cfg.conn("bazarr")["pollSeconds"], self.poll_bazarr, first_delay=10,
                   enabled=lambda: self.cfg.conn("bazarr")["enabled"])
        self._task("Plex Subtitle Check", lambda: 120,
                   lambda: self.poll_plex(full=self.tasks["Plex Subtitle Check"]["manual"]), first_delay=40,
                   enabled=lambda: bool(self.enabled("plex")) and self.cfg.conn("plex")["downloads"])
        self._task("Plex Track List Check", lambda: 300,
                   lambda: self.check_plex_lists(full=self.tasks["Plex Track List Check"]["manual"]), first_delay=90,
                   enabled=lambda: bool(self.enabled("plex")) and self.cfg.conn("plex")["refresh"])
        self._task("Housekeeping", lambda: 86400, self.housekeeping, first_delay=60)
        self._task("Check for Updates", lambda: 86400, self.check_update, first_delay=120,
                   enabled=lambda: self.cfg["updateCheck"])
        self._task("Test Connections", lambda: 900, self.test_all_connections, first_delay=3)
        # once after the update that fixed it, and from then on only when started by hand
        self._task("Repair Dimmed Tracks",
                   lambda: 0 if (self.db.kv_get("placementChecked") == PLACEMENT_CHECK and
                                 self.db.kv_get("srtChecked") and not self.db.kv_get("repairPending")) else 86400,
                   lambda: self.repair(full=self.tasks["Repair Dimmed Tracks"]["manual"]), first_delay=300)

    def _on_settings(self, changed):
        if "logLevel" in changed:
            logs.set_level(self.cfg["logLevel"])
        if changed:
            log.info("Settings saved: %s", ", ".join(c for c in changed if c != "password") or "password")
        if "rootFolders" in changed:
            self._items.clear()
        if any(c.startswith("connections.") for c in changed):
            self._items.clear()
            threading.Thread(target=self.test_all_connections, daemon=True).start()
        if "connections.plex.others" in changed:
            threading.Thread(target=self.keep_originals_everywhere, daemon=True).start()
        self.wake.set()

    # ------------------------------------------------------------ tasks
    def _task(self, name, interval, fn, first_delay=0, enabled=lambda: True):
        t = {"name": name, "interval": interval, "fn": fn, "enabled": enabled, "last": None, "duration": None,
             "next": time.time() + first_delay, "running": False, "trigger": threading.Event(), "manual": False}
        self.tasks[name] = t
        def loop():
            while not self.stop.is_set():
                iv = interval()
                if t["trigger"].is_set() or (iv and enabled() and time.time() >= t["next"]):
                    t["manual"] = t["trigger"].is_set()
                    t["trigger"].clear()
                    t["running"] = True
                    t0 = time.time()
                    try:
                        fn()
                    except Exception as e:
                        logging.getLogger("dimmarr.tasks").error("%s failed: %s", name, e, exc_info=True)
                    t["running"], t["last"], t["duration"] = False, time.time(), time.time() - t0
                    t["next"] = time.time() + (interval() or 10 ** 9)
                t["trigger"].wait(5)
        threading.Thread(target=loop, daemon=True, name=f"task-{name}").start()

    def run_task(self, name):
        if name not in self.tasks:
            raise KeyError(name)
        logging.getLogger("dimmarr.tasks").info("Task started manually: %s", name)
        self.tasks[name]["trigger"].set()

    def task_list(self):
        out = []
        for t in self.tasks.values():
            iv = t["interval"]()
            out.append({"name": t["name"], "interval": iv, "enabled": bool(t["enabled"]() and iv),
                        "last": t["last"], "duration": t["duration"], "next": t["next"] if iv else None,
                        "running": t["running"]})
        return out

    # ------------------------------------------------------------ connections
    def connection(self, kind, conf=None):
        """client for a connected app; conf = settings that are being tested and not saved yet"""
        make = (lambda c: Arr(kind, c)) if kind in ("sonarr", "radarr") else \
            (lambda c: MediaServer(kind, c)) if kind in ("jellyfin", "emby") else \
            {"bazarr": Bazarr, "plex": Plex, "notify": Notifier}[kind]
        if conf is not None:
            return make(conf)
        conf = self.cfg.conn(kind)
        cached = self._conns.get(kind)
        if not cached or cached[0] != conf:
            cached = self._conns[kind] = (conf, make(conf))
        return cached[1]

    def enabled(self, kind):
        c = self.cfg.conn(kind)
        return c["enabled"] and (c.get("apiKey") or c.get("token") or (kind == "notify" and c.get("url")))

    def notify(self, event, line):
        """tell the user (Connections → Notifications). Lines that come close together go out as one message, at
        most one every ten minutes: a library on a share that went away must not send a thousand messages."""
        c = self.cfg.conn("notify")
        if not self.enabled("notify") or not c.get({"failed": "onFailed", "health": "onHealth", "update": "onUpdate"}[event]):
            return
        with self.lock:
            self._notes.append(line)
            if self._notes_timer is None:
                wait = max(5.0, self._notes_last + 600 - time.time())      # 5 s: collect what belongs together
                self._notes_timer = threading.Timer(wait, self._send_notes)
                self._notes_timer.daemon = True
                self._notes_timer.start()

    def _send_notes(self):
        with self.lock:
            lines, self._notes, self._notes_timer = self._notes, [], None
            self._notes_last = time.time()
        if not lines:
            return
        text = "\n".join(lines[:10]) + (f"\n… and {len(lines) - 10} more" if len(lines) > 10 else "")
        try:
            self.connection("notify").send("Dimmarr", text)
        except Exception as e:
            logging.getLogger("dimmarr.connections").warning("Notification not sent: %s", friendly(e))

    def test_connection(self, kind, conf=None):
        try:
            msg = self.connection(kind, conf).test()
            ok = True
        except Exception as e:
            msg, ok = friendly(e), False
        if conf is None:
            prev = self.conn_state.get(kind, {}).get("ok")
            self.conn_state[kind] = {"ok": ok, "message": msg, "ts": time.time()}
            if ok and prev is not True:
                logging.getLogger("dimmarr.connections").info("%s connected: %s", kind.title(), msg)
                if prev is False:
                    self.notify("health", f"{kind.title()} works again.")
            elif not ok and prev is not False:
                logging.getLogger("dimmarr.connections").warning("%s: %s", kind.title(), msg)
                self.notify("health", f"{kind.title()} can't be reached: {msg}")
        return ok, msg

    def test_all_connections(self):
        for kind in ("sonarr", "radarr", "bazarr", "plex", "jellyfin", "emby"):      # not the notifications
            if self.cfg.conn(kind)["enabled"]:
                ok, _ = self.test_connection(kind)
                if ok and kind in ("sonarr", "radarr"):
                    self._import_root_folders(kind)
                if ok and kind == "bazarr":
                    self.read_bazarr_folders()
            else:
                self.conn_state.pop(kind, None)

    def read_bazarr_folders(self):
        """Bazarr's subtitle folder setting: used automatically, shown (locked) under Subtitle Folders"""
        try:
            mode, folders = self.connection("bazarr").subtitle_folders()
        except Exception as e:
            blog.debug("Subtitle folder setting: %s", friendly(e))
            return
        old = self.db.kv_get("bazarrSubtitleFolders", {})
        if old.get("mode") != mode or old.get("folders") != folders:
            blog.info("Bazarr saves subtitles %s", {"current": "next to the video", "relative": f"in '{folders[0] if folders else ''}' inside the video's folder",
                                                    "absolute": f"in {folders[0] if folders else ''}"}.get(mode, mode))
        self.db.kv_set("bazarrSubtitleFolders", {"mode": mode, "folders": folders, "checked": time.time()})

    def subtitle_folders(self):
        """all folders searched for external subtitles: the user's, Bazarr's setting and folders seen in its history"""
        out = list(self.cfg["subtitleFolders"])
        bz = self.db.kv_get("bazarrSubtitleFolders", {}) if self.enabled("bazarr") else {}
        for f in list(bz.get("folders") or []) + self.db.kv_get("learnedSubtitleDirs", []):
            if f not in out:
                out.append(f)
        return out

    def effective_settings(self):
        return dict(self.cfg.data, subtitleFolders=self.subtitle_folders())

    def derived_settings(self):
        """values Dimmarr takes from connected apps (shown read-only in Settings)"""
        bz = self.db.kv_get("bazarrSubtitleFolders", {}) if self.enabled("bazarr") else {}
        return {"subtitleFolders": {"bazarrMode": bz.get("mode"), "bazarr": bz.get("folders") or [],
                                    "learned": self.db.kv_get("learnedSubtitleDirs", [])}}

    def _import_root_folders(self, kind):
        try:
            roots = self.connection(kind).root_folders()
        except Exception as e:
            logging.getLogger("dimmarr.connections").warning("%s root folders: %s", kind.title(), friendly(e))
            return
        have = {r["path"] for r in self.cfg["rootFolders"]}
        imported = set(self.db.kv_get(f"importedRoots.{kind}", []))
        # each root folder is offered once: one the user removed afterwards stays removed
        visible = {p for p in roots if os.path.isdir(p)}          # one snapshot for offering and recording
        add = [{"path": p, "type": "series" if kind == "sonarr" else "movies"} for p in roots
               if p not in have and p not in imported and p in visible]
        # a root Dimmarr can't see yet is offered (and warned about) until it shows up; once offered, the user's
        # choice stands and a later unmount/narrower volume doesn't nag
        self.db.kv_set(f"importedRoots.{kind}", sorted(imported | visible))
        missing = [p for p in roots if p not in visible and p not in imported]
        for p in missing:
            logging.getLogger("dimmarr.connections").warning(
                "%s root folder %s is not visible to Dimmarr - add a path mapping or a volume", kind.title(), p)
        if add:
            self.cfg.update({"rootFolders": self.cfg["rootFolders"] + add}, None)
            logging.getLogger("dimmarr.connections").info("Added %s root folders: %s", kind.title(),
                                                          ", ".join(a["path"] for a in add))

    def plex(self):
        return self.connection("plex") if self.enabled("plex") else None

    def media_servers(self):
        """the connected media servers: Plex, Jellyfin, Emby"""
        return [(k, self.connection(k)) for k in ("plex", "jellyfin", "emby") if self.enabled(k)]

    def playing(self):
        """Cached view for scheduling. A write always asks the servers again."""
        with self._session_lock:
            if time.time() - self._playing[0] > 30:
                files, unknown = set(), False
                for kind, srv in self.media_servers():
                    try:
                        files |= srv.playing()
                    except Exception as e:
                        unknown = True
                        plog.debug("%s sessions: %s", kind, e)
                if unknown:
                    files |= self._playing[1]
                self._sessions_unknown = unknown
                self._playing = (time.time(), files)
            return self._playing[1]

    def unsafe_to_write(self, path):
        with self._session_lock:
            self._playing = (0, self._playing[1])
        playing = self.playing()
        if self._sessions_unknown:
            raise engine.Skip("defer:media server sessions unavailable")
        return path in playing

    # ------------------------------------------------------------ queue
    def output_for(self, job):
        """embedded / external for this job: its own choice, else the setting for new files or for Mass Apply"""
        return job.get("output") or (self.cfg["massOutputMode"] if job["prio"] >= PRIO_MASS_UNDO else self.cfg["outputMode"])

    def enqueue(self, path, source, prio=PRIO_NEW, langs=None, force=False, output=None):
        if not self.in_library(path):
            qlog.warning("Ignored (%s): %s is not inside a library folder (Settings → Media Management, "
                         "or a path mapping)", source, path)
            return False
        if os.path.splitext(path)[1].lower() not in engine.VIDEO_EXTS:
            qlog.debug("Not a video extension Dimmarr handles: %s", path)
            return False
        automatic = source in AUTOMATIC_SOURCES
        with self.db.lock:
            if not automatic:
                output = output or self.cfg["outputMode"]
                scope = langs
                if not langs and output != "undo" and self.cfg["languageMode"] != "all":
                    scope = self.cfg["preferredLanguages"]
                if scope or scope is None:
                    self.db.cancel_opposite(path, output == "undo", self._running_ids(), scope, output)
            added = self.db.enqueue(path, langs, source, prio, force, output)
        if added:
            qlog.info("Queued (%s): %s", source, path)
            self.wake.set()
        return added

    def _running_ids(self):
        return [r["job"] for r in list(self.running.values()) if r.get("job")]

    def _path_lock(self, path):
        with self.lock:
            return self.path_locks.setdefault(path, threading.RLock())

    def bulk_allowed(self):
        """(allowed, reason)"""
        if self.db.kv_get("bulkPaused", False):
            return False, "paused"
        if self.cfg["activeHours"]:
            now = time.strftime("%H:%M")
            a, b = self.cfg["activeFrom"], self.cfg["activeTo"]
            inside = a <= now < b if a <= b else (now >= a or now < b)
            if not inside:
                return False, f"outside active hours ({a}-{b})"
        if self.cfg["pauseWhilePlaying"] and self.playing():
            return False, "someone is watching"
        return True, ""

    def downloads_waiting(self):
        """is a new download (or something the user started by hand) being worked on or ready to start?"""
        return bool(self.running.get("fast", {}).get("job")) or self.db.next_job(max_prio=PRIO_SCAN - 1, claim=False) is not None

    def _worker(self, name, bulk):
        engine._tl.low = bulk and self.cfg["lowPriority"]
        while not self.stop.is_set():
            job = None
            try:
                if bulk:
                    ok, why = self.bulk_allowed()
                    if not ok:
                        self.running[name] = {"waiting": why}
                        self.wake.wait(30); self.wake.clear()
                        continue
                    if self.downloads_waiting():       # bulk work steps aside: it starts no new file meanwhile
                        self.running[name] = {"waiting": "a new download goes first"}
                        self.wake.wait(5); self.wake.clear()
                        continue
                    engine._tl.low = self.cfg["lowPriority"]
                with self.lock:
                    busy = [r["job"] for r in self.running.values() if r.get("job")]
                    paths = [r["path"] for r in self.running.values() if r.get("job")]
                    job = self.db.next_job(min_prio=PRIO_SCAN, skip=busy, skip_paths=paths) if bulk else \
                        self.db.next_job(max_prio=PRIO_SCAN - 1, skip=busy, skip_paths=paths)
                    if job:
                        self.running[name] = {"job": job["id"], "path": job["path"], "source": job["source"],
                                              "started": time.time()}
                if not job:
                    self.running.pop(name, None)
                    self.wake.wait(5 if bulk else 2); self.wake.clear()
                    continue
                remuxed = self._run_job(job)
                self.running.pop(name, None)
                if bulk and remuxed and self.cfg["waitForPlex"] and self.media_servers():
                    self._wait_plex(name)
            except Exception:
                qlog.error("Worker %s: unexpected error\n%s", name, traceback.format_exc())
                if job:                    # not again right away: the other files go first
                    try:
                        self.db.postpone(job["id"], DEFER_SECONDS)
                    except Exception:
                        qlog.error("Could not postpone the job\n%s", traceback.format_exc())
                self.running.pop(name, None)
                time.sleep(5)

    def _wait_plex(self, name, sleep=time.sleep):
        """after a video was rewritten: wait until the media servers are done analysing it"""
        servers = self.media_servers()
        names = " and ".join(k.title() for k, _ in servers)
        self.running[name] = {"waiting": f"{names} is analysing the last file"}
        sleep(60)
        waited, limit = 60, self.cfg["waitMax"] * 60
        def busy():
            for kind, srv in servers:
                try:
                    if srv.busy():
                        return True
                except Exception as e:
                    plog.debug("%s activities: %s", kind, e)
            return False
        while waited < limit and not self.stop.is_set() and busy():
            sleep(30); waited += 30
        if waited >= limit:
            plog.info("%s still busy after %d min, continuing", names, waited // 60)
        else:
            plog.debug("%s idle after %ds", names, waited)
        self.running.pop(name, None)
        return waited

    def _run_job(self, job):
        """returns True when the library file was rewritten"""
        path = job["path"]
        if not self.in_library(path):
            qlog.warning("Dropped from the queue (no longer inside a library folder): %s", path)
            self.db.dequeue(job["id"])
            return False
        lk = self._path_lock(path)
        with lk:
            cfg = self.effective_settings()
            fp = self.cfg.style_fingerprint()
            automatic = job["source"] in AUTOMATIC_SOURCES
            exclude = set(job.get("excluded", []))
            if "all" in exclude:
                self.db.finish(job["id"])
                return False
            if automatic:
                for raw, omitted in self.db.q("select langs,excluded from queue where path=? and output='undo'", (path,)):
                    pending = json.loads(raw or "null") or ["all"]
                    omitted = set(json.loads(omitted or "[]"))
                    if "all" in omitted:
                        continue
                    if "all" in pending:
                        if not omitted:
                            self.db.finish(job["id"])
                            return False
                        allowed = [l for l in omitted if engine.wanted(l, cfg, job["langs"])]
                        if not allowed:
                            self.db.finish(job["id"])
                            return False
                        job = dict(job, langs=allowed)
                    exclude.update(set(pending) - omitted - {"all"})
            if job.get("mode"):
                entry = self.db.file(path)
                eligible = self._mass_languages(path, entry["langs"] if entry else [], job["langs"], job["mode"], fp)
                if not eligible:
                    self.db.finish(job["id"])
                    return False
                job = dict(job, langs=eligible)
            p = self.plex()
            prev_lang = before = None
            others = {}                    # name -> (token, the subtitle language that account had selected)
            output = self.output_for(job)
            if p and self.cfg.conn("plex")["select"] != "never":
                try:
                    prev_lang, before = p.selection(path)
                    if self.cfg.conn("plex").get("others") == "dimmed":
                        for name, tok in p.user_tokens().items():
                            try:
                                lang, streams = p.selection(path, tok)
                            except Exception:
                                continue           # an account that cannot see this library
                            if lang:
                                others[name] = (tok, lang, streams)
                except Exception as e:
                    plog.debug("selection lookup: %s", e)
            t0 = time.time()
            try:
                if output == "undo":
                    qlog.info("Undoing (%s): %s", job["source"], path)
                    res = engine.undo(path, cfg, self.db, self.config_dir, job_langs=job["langs"],
                                      is_playing=self.unsafe_to_write, excluded=exclude)
                else:
                    qlog.info("Processing (%s, %s): %s", job["source"], output, path)
                    res = engine.process(path, cfg, self.db, self.config_dir, job_langs=job["langs"], force=job["force"],
                                         is_playing=self.unsafe_to_write, style_fp=fp, output=output,
                                         automatic=automatic, excluded=exclude,
                                         settle=job["prio"] >= PRIO_SCAN)
            except engine.Skip as s:
                reason = str(s)
                if reason.startswith("defer:"):
                    qlog.info("Later (%s): %s", reason[6:], path)
                    self.db.postpone(job["id"], DEFER_SECONDS)
                    return False
                qlog.info("Nothing to do (%s): %s", reason, path)
                if reason == "file not found":
                    self.forget_if_removed(path)
                if reason == "up to date":
                    self.db.x("delete from failures where path=?", (path,))
                elif job["source"] == "repair":
                    self._retry_repair(path)
                if reason != "up to date":
                    self.db.add_history(path, None, "skipped", job["source"], {"reason": reason})
                self.db.finish(job["id"])
                return False
            except Exception as e:
                msg = str(e) if isinstance(e, RuntimeError) else f"{type(e).__name__}: {e}"
                qlog.error("Failed: %s: %s", path, msg, exc_info=not isinstance(e, RuntimeError))
                try:
                    title = self.titles([path]).get(path)
                except Exception:          # a library folder that can't be read, for example
                    title = None
                self.notify("failed", f"Could not {'undo' if output == 'undo' else 'dim'} "
                                      f"{title or os.path.basename(path)}: {msg[:300]}")
                if job["source"] == "repair":
                    self._retry_repair(path)
                self.db.add_history(path, getattr(e, "dimmarr_lang", None), "failed", job["source"], {"error": msg[:1000]})
                self.db.x("insert or replace into failures values(?,?,?)", (path, msg[:500], time.time()))
                # Preserve successful tracks. A file-level failure may have occurred before a language was chosen.
                lang = getattr(e, "dimmarr_lang", None)
                if lang and output != "undo" and self.db.tracks(path).get(lang, {}).get("status") != "done":
                    self.db.put_track(path, lang, status="failed", err=msg[:500])
                self.db.finish(job["id"])
                return False
            self.db.x("delete from failures where path=?", (path,))
            self.db.finish(job["id"])
            if job["source"] == "repair":
                repaired = sum(event == "processed" for _, event, _ in res.events)
                qlog.info("Repair completed, %d tracks rewritten in %s", repaired, path)
            for lang, event, detail in res.events:
                detail = dict(detail, seconds=round(time.time() - t0, 1))
                self.db.add_history(path, lang, event, job["source"], detail)
                if event == "processed":
                    qlog.info("Dimmed %s (%s → %s): %d lines, %d bright, %d darkest - %s", L.name(lang),
                              detail.get("source"), detail.get("output"), detail.get("lines", 0), detail.get("bright", 0),
                              detail.get("darkest", 0), path)
                elif event == "undone":
                    qlog.info("Undone %s (%s): %s", L.name(lang), detail.get("what"), path)
            if res.select and p:
                threading.Thread(target=self._plex_after, args=(path, res.targets, prev_lang, cfg, others, before),
                                 daemon=True).start()
            if res.select:
                for kind in ("jellyfin", "emby"):
                    if self.enabled(kind) and self.cfg.conn(kind)["refresh"]:
                        threading.Thread(target=self._refresh_server, args=(kind, path), daemon=True).start()
            return res.remuxed

    def _refresh_server(self, kind, path):
        try:
            self.connection(kind).refresh(path)
            plog.debug("%s refresh requested: %s", kind.title(), path)
        except Exception as e:
            plog.warning("%s refresh of %s: %s", kind.title(), path, friendly(e))

    def _plex_after(self, path, targets, prev_lang, cfg, others=None, before=None):
        p = self.plex()
        pc = self.cfg.conn("plex")
        try:
            if pc["refresh"]:
                p.refresh(path)
                plog.debug("Refresh requested: %s", path)
            if pc["select"] != "never" and (pc["select"] != "same_language" or prev_lang):
                got = p.select_dimmed(path, targets, pc["select"], prev_lang, cfg["preferredLanguages"],
                                      before=before, is_dimmed=self._dimmed_stream(cfg))
                if not got and any("title" in t or "index" in t for t in targets.values()) and \
                        self._correct_plex_list(p, path):          # it was looking at the old list
                    got = p.select_dimmed(path, targets, pc["select"], prev_lang, cfg["preferredLanguages"],
                                          attempts=1, wait=0, is_dimmed=self._dimmed_stream(cfg))
                if got:
                    plog.info("Selected the dimmed %s subtitle: %s", L.name(got), path)
                else:
                    plog.debug("Selection unchanged: %s", path)
            if pc.get("others") == "original":
                self._keep_originals(p, path, cfg, new=list(targets), attempts=6)
            # or to the dimmed one: only the language they had selected, never subtitles "on"
            for name, (tok, lang, streams) in (others or {}).items() if pc.get("others") == "dimmed" else ():
                if lang not in targets:
                    continue
                try:
                    if p.select_dimmed(path, {lang: targets[lang]}, "same_language", lang, [], attempts=3, token=tok,
                                       before=streams, is_dimmed=self._dimmed_stream(cfg)):
                        plog.info("Selected the dimmed %s subtitle for %s: %s", L.name(lang), name, path)
                except Exception as e:
                    plog.debug("selection for %s: %s", name, friendly(e))
        except Exception as e:
            plog.warning("After processing %s: %s", path, friendly(e))

    @staticmethod
    def _dimmed_stream(cfg):
        """tells Dimmarr's subtitles apart in Plex's list of a video's subtitles: stream -> True, False, or None
        when Plex does not say enough (a file next to the video without its name)"""
        ends = tuple(f".{cfg['externalSuffix'].lower()}{ext}" for ext in engine.SUB_EXTS)     # Movie.en.dimmed.srt
        titles = set(cfg["legacyTitles"])
        def is_dimmed(s):
            if s.get("key"):                           # a file next to the video
                name = os.path.basename(s.get("file") or "").lower()
                return name.endswith(ends) if name else None
            lang = L.normalize(s.get("languageCode"))
            return bool(s.get("title")) and (s["title"] in titles or (lang and s["title"] == engine.render_title(cfg, lang)))
        return is_dimmed

    def _keep_originals(self, p, path, cfg, new=(), attempts=1):
        """the people the server is shared with go back to the original where Plex has them on a dimmed subtitle"""
        moved = 0
        for name, tok in p.user_tokens().items():
            try:
                lang = p.keep_original(path, self._dimmed_stream(cfg), tok, new, attempts)
                if lang:
                    moved += 1
                    plog.info("Back to the original %s subtitle for %s: %s", L.name(lang), name, path)
            except Exception as e:
                plog.debug("selection for %s: %s", name, friendly(e))
        return moved

    def keep_originals_everywhere(self):
        """once over the library when 'Keep them on the original subtitle' is chosen: videos that were dimmed
        before have the dimmed subtitle selected for some of the people the server is shared with"""
        def wanted():
            p = self.plex()
            return p if p and self.cfg.conn("plex").get("others") == "original" and not self.stop.is_set() else None
        if not wanted() or not self._others_pass.acquire(blocking=False):      # one pass at a time
            return
        try:
            paths = [r[0] for r in self.db.q("select distinct path from tracks where status = 'done' order by path")]
            plog.info("Checking the subtitle choice of the people you share with for %d dimmed videos", len(paths))
            moved = 0
            for path in paths:
                p = wanted()
                if not p:
                    return                 # switched off again, or shutting down
                try:
                    moved += self._keep_originals(p, path, dict(self.cfg.data))
                except Exception as e:
                    plog.warning("Subtitle choices could not be checked: %s", friendly(e))
                    return
            plog.info("Subtitle choices checked: %d moved back to the original", moved)
        finally:
            self._others_pass.release()

    # ------------------------------------------------------------ scan / mass apply
    def roots(self):
        return [r for r in self.cfg["rootFolders"] if os.path.isdir(r["path"])]

    def in_library(self, path):
        """True when path is inside one of the library folders (after resolving .. and symlinks)"""
        if not path:
            return False
        rp = os.path.realpath(path)
        for r in self.cfg["rootFolders"]:
            rr = os.path.realpath(r["path"]).rstrip("/")
            if rp == rr or rp.startswith(rr + "/"):
                return True
        return False

    def forget_if_removed(self, path, confirmed=False):
        """drop the records of a file that is really gone - not of one on a share that is just not mounted, and not
        while Dimmarr itself is swapping it. confirmed: Sonarr/Radarr reported the delete (backups go right away;
        otherwise they are kept for BACKUP_GRACE_DAYS in case the file was only moved)"""
        with self._path_lock(path):
            if not self._gone(path):
                return False
            self.drop_file(path, confirmed)
            return True

    def _gone(self, path):
        try:
            os.lstat(path)
            return False                   # it is there
        except FileNotFoundError:
            pass
        except OSError:
            return False                   # cannot tell (permissions): keep the records
        if os.path.lexists(os.path.join(os.path.dirname(path), "." + os.path.basename(path) + ".dimmarr.old")):
            return False                   # in the middle of a replace
        root = next((r["path"] for r in self.cfg["rootFolders"]
                     if path.startswith(r["path"].rstrip("/") + "/")), None)
        if not root:
            return False
        try:
            if not os.listdir(root):
                return False               # empty library folder: an unmounted share
        except OSError:
            return False                   # library folder missing or unreadable: keep the records
        d = os.path.dirname(path)
        while d != root and not os.path.isdir(d):
            d = os.path.dirname(d)         # the movie/series folder itself may have been deleted
        try:
            if not os.listdir(d):
                return False               # the nearest folder is empty: maybe a share mounted there is missing
        except OSError:
            return False
        return True

    def drop_file(self, path, confirmed=False):
        """forget a video that is gone; the backups of subtitles Dimmarr overwrote for it are deleted when the
        delete is confirmed, otherwise kept a while (an overwritten file that turns up elsewhere takes its backup)"""
        for b in self.db.backups(path).values():
            if confirmed:
                engine.remove_backup(self.db, path, b)
                qlog.info("Removed the backup of the %s subtitle (video deleted): %s", L.name(b["lang"]), path)
        if not confirmed:
            self.db.orphan_backups(path)
        self.db.drop_file(path)

    def moved(self, old, new):
        """Sonarr/Radarr renamed a video: its backups follow it (the overwritten subtitle may have been renamed too)"""
        if old == new:
            return
        ob, nb = os.path.basename(os.path.splitext(old)[0]), os.path.basename(os.path.splitext(new)[0])
        od, nd = os.path.dirname(old), os.path.dirname(new)
        with self._path_lock(old), self._path_lock(new):
            for lang, b in self.db.backups(old).items():
                orig = b["orig"]
                if b["kind"] == "ext" and orig and os.path.basename(orig).startswith(ob + "."):
                    sub = os.path.relpath(os.path.dirname(orig), od)
                    tail = os.path.basename(orig)[len(ob):]
                    for cand in (os.path.normpath(os.path.join(nd, sub, nb + tail)),
                                 os.path.join(os.path.dirname(orig), nb + tail)):
                        if os.path.exists(cand) and not os.path.exists(orig):
                            orig = cand
                            break
                with self.db.lock:
                    self.db.drop_backup(old, lang)
                    self.db.put_backup(new, lang, b["kind"], orig, b["backup"], b["meta"], b["written"])
                qlog.info("Backup of the %s subtitle follows the renamed video: %s", L.name(lang), new)
            if not os.path.exists(old):
                self.db.move_tracks(old, new)
                for lang, t in self.db.tracks(new).items():
                    stats = t.get("stats") or {}
                    name = stats.get("outputFile") or ""
                    if name.startswith(ob + ".") and nb != ob:      # the dimmed file under the video's new name
                        self.db.put_track(new, lang, stats=dict(stats, outputFile=nb + name[len(ob):]))

    def forget_deleted(self, paths, folders=()):
        """Sonarr/Radarr deleted these files or folders: forget them now (after the files are really gone)"""
        known = set(paths)
        for f in folders:
            known |= {p for (p,) in self.db.q("select path from files where substr(path, 1, ?) = ?",
                                              (len(f.rstrip("/")) + 1, f.rstrip("/") + "/"))}
            known |= {p for p in self.db.backup_paths() if p.startswith(f.rstrip("/") + "/")}
        n = sum(self.forget_if_removed(p, confirmed=True) for p in sorted(known))
        if n:
            qlog.info("Forgot %d deleted file(s)", n)
        return n

    def walk_videos(self, walked=None):
        exts = engine.VIDEO_EXTS
        walked = {} if walked is None else walked
        for r in self.cfg["rootFolders"]:
            errors = []
            n = 0
            if not os.path.isdir(r["path"]):
                walked[r["path"]] = (0, True)
                continue
            for d, dirs, files in os.walk(r["path"], onerror=errors.append):
                dirs[:] = [x for x in dirs if not x.startswith(".") and x.lower() not in ("@eadir", "#recycle")]
                for f in files:
                    if f.lower().endswith(exts) and not f.startswith("."):
                        n += 1
                        yield r, os.path.join(d, f)
            walked[r["path"]] = (n, bool(errors))

    def _needs_auto(self, video, vs, cfg, installed, replaced, new_file, avail=None, appeared=()):
        """Return only the languages whose selected source or recorded output needs attention."""
        vs = vs or engine.sig(video)
        info = (self.db.file(video) or {}).get("info") or {}
        if avail is None:
            avail = engine.available(video, None, cfg)
        for lang in info.get("embLangs", []):
            pic = lang in info.get("pictureOnly", [])
            avail.setdefault(lang, {"ext": [], "emb": []})["emb"].append(
                {"text": not pic, "picture": pic, "hi": False})
        tracks = self.db.tracks(video)
        for lang, t in tracks.items():
            stats = t.get("stats") or {}
            if stats.get("output") != "external" or t["status"] not in ("done", "missing", "conflict"):
                continue
            path = engine.previous_output(video, lang, cfg, t)
            if not path:
                continue
            current = engine.sig(path)
            if not current and not os.path.lexists(path):
                status, err = "missing", "Dimmed subtitle is missing"
            elif os.path.islink(path) or engine.content_changed(path, t["colored_hash"], stats.get("outputChange")):
                status, err = "conflict", "Dimmed subtitle was edited outside Dimmarr"
            else:
                status, err = "done", None
            if status != t["status"]:
                self.db.put_track(video, lang, status=status, err=err)
                t["status"] = status

        changed = []
        recent = new_file and os.path.getmtime(video) > installed
        for lang, candidates in avail.items():
            if not engine.wanted(lang, cfg, None):
                continue
            pick = engine.pick_source(candidates, cfg)
            if not pick:
                continue
            kind, x = pick
            t = tracks.get(lang, {})
            if t.get("status") == "conflict" or engine.still_undone(t, avail, lang, cfg, vs, info.get("ownSig")):
                continue
            if replaced or recent or lang in appeared or t.get("status") in ("undone", "missing"):
                changed.append(lang)
            elif kind == "ext":
                if not t or t.get("src") != "external":
                    if os.path.getmtime(x["path"]) > (t.get("updated") or installed):
                        changed.append(lang)
                elif t.get("status") in ("done", "skipped"):
                    stats = t.get("stats") or {}
                    if (not engine.matches_sig(t.get("ssig"), engine.sig(x["path"]))
                            or engine.content_changed(x["path"], stats.get("sourceHash"), stats.get("sourceChange"))):
                        changed.append(lang)
        return sorted(changed)

    def _relink(self, video, cfg, info=None):
        """the originals of overwritten subtitles follow a video that was moved or renamed without a word from
        Sonarr or Radarr. Call with the lock of the path held. False when that could not be sorted out."""
        if not self.db.q("select 1 from backups limit 1"):
            return True
        try:
            info = info or engine.probe(video)
            engine.relink_backups(video, engine.available(video, info, cfg),
                                  engine._ours_by_lang(engine.embedded(info, cfg)), self.db, self.config_dir)
        except (RuntimeError, engine.Skip, OSError) as e:
            slog.warning("Original subtitles of %s: %s", video, e)
            return False
        return True

    def _rescue_backups(self, orphans):
        """before the originals of a video that is gone are deleted: is one of the library's files that video?
        Returns the ones that may still belong to a file: those are kept."""
        def size(b):
            return b["kind"], str((b["meta"] or {}).get("vsize") if b["kind"] == "emb" else (b["written"] or "").split(":")[0])
        sizes, doubt = {size(b) for b in orphans}, set()
        cfg = self.effective_settings()
        for path, vsig in self.db.q("select path, vsig from files"):
            if self.stop.is_set():
                return orphans
            try:
                found = {("emb", (vsig or "").split(":")[0])}
                if any(kind == "ext" for kind, _ in sizes):
                    found |= {("ext", str(os.path.getsize(x["path"]))) for x in engine.sidecars(path, cfg)}
                if found & sizes:
                    with self._path_lock(path):
                        if not self._relink(path, cfg):
                            doubt |= found & sizes
            except OSError as e:
                slog.debug("%s: %s", path, e)
        return [b for b in orphans if size(b) in doubt]

    def _scan_file(self, video, cfg, rules, installed):
        vs = engine.sig(video)
        if not vs:
            return False, False
        known = self.db.file(video)
        info = (known or {}).get("info") or {}
        changed = not known or not engine.matches_sig(known["vsig"], vs)
        replaced = bool(known) and changed and not engine.matches_sig(info.get("ownSig"), vs)
        indexed = (changed or "embLangs" not in info or info.get("embFor", rules[:2] + [False]) != rules
                   or (cfg.get("pictureSubtitles") and "pictureOnly" not in info))
        if indexed:
            pr = engine.probe(video)
            v = engine.video_stream(pr)
            info = {"video": engine.video_label(v), "duration": float(pr["format"].get("duration") or 0),
                    "ownSig": vs if engine.matches_sig(info.get("ownSig"), vs) else None,
                    "noRewrite": vs if engine.matches_sig(info.get("noRewrite"), vs) else None,
                    "embLangs": engine.emb_langs(video, pr, cfg), "embFor": rules,
                    "pictureOnly": engine.picture_only(video, pr, cfg)}
            if replaced:
                present = {x["lang"] or "und" for x in engine.embedded(pr, cfg) if x["ours"]}
                for lang, t in self.db.tracks(video).items():
                    if t["status"] == "done" and (t.get("stats") or {}).get("output") == "embedded" and lang not in present:
                        self.db.put_track(video, lang, status="missing", err="Dimmed track is missing")
        if indexed and changed:
            self._relink(video, cfg, pr)
        avail = engine.available(video, None, cfg)
        langs = sorted(set(info["embLangs"]) | set(avail) | set(self.db.backups(video)))
        if not known or known["vsig"] != vs or known["langs"] != langs or known["info"] != info:
            self.db.put_file(video, vs, info, langs)
        appeared = set(langs) - set(known["langs"]) if known else set()
        target = self._needs_auto(video, vs, cfg, installed, replaced, known is None, avail, appeared)
        queued = bool(cfg["autoProcessNew"] and target and self.enqueue(video, "scan", PRIO_SCAN, target))
        return indexed, queued

    def scan(self):
        """index the library (languages per file) and queue subtitles that appeared since Dimmarr was installed"""
        t0 = time.time()
        installed = self.db.kv_get("installed", time.time())
        cfg = self.effective_settings()
        seen, indexed, queued = set(), 0, 0
        rules = engine.emb_rules(cfg)
        walked = {}                    # root -> (videos found, traversal errors)
        prev_low = getattr(engine._tl, "low", False)
        engine._tl.low = True
        try:
            for root, video in self.walk_videos(walked):
                if self.stop.is_set():
                    return
                seen.add(video)
                lock = self._path_lock(video)
                if not lock.acquire(blocking=False):
                    continue                    # a worker is already updating this file and its index
                try:
                    probed, added = self._scan_file(video, cfg, rules, installed)
                    indexed += probed
                    queued += added
                except Exception as e:
                    slog.warning("Cannot read %s: %s", video, e)
                finally:
                    lock.release()
            gone = []
            for r in self.cfg["rootFolders"]:
                found, failed = walked.get(r["path"], (0, True))
                prefix = r["path"].rstrip("/") + "/"
                rows = self.db.q("select path from files where substr(path, 1, ?) = ?", (len(prefix), prefix))
                if failed or (found == 0 and rows):
                    slog.warning("Library folder %s could not be read completely (or is empty) - keeping its records",
                                 r["path"])
                    continue
                gone += [p for (p,) in rows if p not in seen]
            n_gone = sum(self.forget_if_removed(p) for p in gone)
            slog.info("Library scan: %d files, %d (re)indexed, %d removed, %d queued, %.0fs",
                      len(seen), indexed, n_gone, queued, time.time() - t0)
            if queued:
                self.wake.set()
        finally:
            engine._tl.low = prev_low

    def _mass_languages(self, path, have, langs, mode, fp):
        tr = self.db.tracks(path)
        if mode == "undo":
            have = list(tr)             # an original may have gone away since the output was made
        wanted = set(have) if "all" in langs else set(have).intersection(langs)
        def eligible(l):
            t = tr.get(l, {})
            if mode == "missing":
                return t.get("status") not in ("done", "undone", "conflict")
            if mode == "outdated":
                return t.get("status") == "done" and t.get("style") != fp
            if mode == "undo":
                return t.get("status") == "done"
            return mode == "all"
        return sorted(l for l in wanted if eligible(l))

    def mass_plan(self, langs, scope=None, mode="missing", kinds=None, output=None):
        if output not in (None,) + engine.OUTPUTS:
            raise ValueError("output must be " + ", ".join(engine.OUTPUTS))
        output = "undo" if mode == "undo" else (output or self.cfg["massOutputMode"])
        fp = self.cfg.style_fingerprint()
        roots = {r["path"]: r["type"] for r in self.cfg["rootFolders"]}
        selected = {}
        for path, langs_json in self.db.q("select path, langs from files"):
            rt = next((t for r, t in roots.items() if path.startswith(r.rstrip("/") + "/")), None)
            if not rt or (kinds is not None and rt not in kinds):
                continue
            if scope is not None and not any(path == s or path.startswith(s.rstrip("/") + "/") for s in scope):
                continue
            target = self._mass_languages(path, json.loads(langs_json or "[]"), langs, mode, fp)
            if target:
                selected[path] = target
        # Bind the UI confirmation to this exact set, even if another set has the same count.
        payload = json.dumps([mode, output, fp, selected], sort_keys=True)
        return selected, output, hashlib.sha256(payload.encode()).hexdigest()

    def mass_candidates(self, langs, scope=None, mode="missing", kinds=None):
        return list(self.mass_plan(langs, scope, mode, kinds)[0])

    def mass_apply(self, langs, scope=None, mode="missing", kinds=None, output=None, preview_token=None):
        selected, output, token = self.mass_plan(langs, scope, mode, kinds, output)
        if preview_token is not None and token != preview_token:
            raise ValueError("The selection changed. Check the new preview before queuing.")
        order = self.cfg["order"]
        def mt(p):
            try:
                return os.path.getmtime(p)
            except OSError:
                return 0
        paths = sorted(selected, key=None if order == "name" else mt, reverse=order == "newest")
        jobs = {p: selected[p] for p in paths}
        n = self.db.enqueue_many(jobs, "mass undo" if mode == "undo" else "mass apply",
                                 PRIO_MASS_UNDO if mode == "undo" else PRIO_MASS, mode == "all", None,
                                 output, mode, self._running_ids())
        qlog.info("Mass Apply: %d files queued (languages: %s, %s, %s)", n, ", ".join(langs), mode, output)
        self.wake.set()
        return n

    def language_stats(self):
        counts, done = {}, {}
        for (langs_json,) in self.db.q("select langs from files"):
            for l in json.loads(langs_json or "[]"):
                counts[l] = counts.get(l, 0) + 1
        for lang, n in self.db.q("select lang, count(*) from tracks where status='done' group by 1"):
            done[lang] = n
        fp = self.cfg.style_fingerprint()
        outdated = dict(self.db.q("select lang, count(*) from tracks where status='done' and style!=? group by 1", (fp,)))
        return [{"code": c, "name": L.name(c), "files": n, "dimmed": done.get(c, 0), "outdated": outdated.get(c, 0)}
                for c, n in sorted(counts.items(), key=lambda kv: -kv[1])]

    # ------------------------------------------------------------ Bazarr
    def poll_bazarr(self):
        if not self.enabled("bazarr"):
            return
        b = self.connection("bazarr")
        seen = set(self.db.kv_get("bazarrSeen", []))
        retry = self.db.kv_get("bazarrRetry", {})
        events, new, failed = [], [], set()
        # Older installations have one marker for both feeds. A failed request must not prime a feed.
        primed = set(self.db.kv_get("bazarrFeeds", ["episodes", "movies"] if self.db.kv_get("bazarrPrimed") else []))
        for kind in ("episodes", "movies"):
            try:
                batch = b.recent(feeds=[kind])
            except Exception as e:
                blog.warning("%s history: %s", kind, friendly(e))
                continue
            events.extend(batch)
            if kind in primed:
                new.extend(e for e in batch if e["key"] not in seen)
            else:
                primed.add(kind)
                blog.info("Connected to Bazarr %s history (%d earlier events ignored)", kind, len(batch))
        if new:
            for e in new:
                video = b.video_for(e)
                problem = None
                if not video:
                    problem = f"Could not find the video for {e['subtitle']}"
                elif not os.path.exists(video):
                    problem = f"Video not visible to Dimmarr (check path mappings): {video}"
                elif not self.in_library(video):
                    problem = f"Video is outside the library folders: {video}"
                if problem:
                    n = retry.get(e["key"], 0) + 1
                    if n < 10:
                        failed.add(e["key"]); retry[e["key"]] = n
                        blog.info("%s - will retry", problem)
                    else:
                        retry.pop(e["key"], None)
                        blog.warning("%s - giving up", problem)
                    continue
                retry.pop(e["key"], None)
                sub_dir = os.path.dirname(e["subtitle"])
                if sub_dir != os.path.dirname(video):
                    rel = os.path.relpath(sub_dir, os.path.dirname(video))
                    entry = rel if not rel.startswith("..") else sub_dir     # "Subs" (relative) or an absolute folder
                    learned = self.db.kv_get("learnedSubtitleDirs", [])
                    if entry not in learned and entry not in self.subtitle_folders() and len(learned) < 20:
                        self.db.kv_set("learnedSubtitleDirs", learned + [entry])
                        blog.info("Learned subtitle folder %s", entry)
                blog.info("New %s subtitle: %s", L.name(e["lang"]) if e["lang"] else "", e["subtitle"])
                if not e["lang"] or engine.wanted(e["lang"], self.cfg, None):
                    self.enqueue(video, "bazarr", PRIO_NEW, [e["lang"]] if e["lang"] else None, True)
        keep = [e["key"] for e in events if e["key"] not in failed] + \
            [k for k in self.db.kv_get("bazarrSeen", []) if k not in {x["key"] for x in events}]
        self.db.kv_set("bazarrSeen", keep[:1000])
        self.db.kv_set("bazarrFeeds", sorted(primed))
        self.db.kv_set("bazarrRetry", {k: v for k, v in retry.items() if k in {x["key"] for x in events}})

    def poll_plex(self, full=False):
        """subtitles downloaded in Plex itself live in Plex's own folder: save each one next to its video, the way
        Bazarr would, and dim it. What is being watched is looked at every time, the whole library now and then."""
        p = self.plex()
        if not p or not self.cfg.conn("plex")["downloads"]:
            return
        sweep = full or time.time() - self.db.kv_get("plexSweep", 0) >= PLEX_SWEEP_SECONDS
        waiting = self.db.kv_get("plexWaiting", [])      # downloads for videos that were being watched
        try:
            keys = p.videos() if sweep else list(dict.fromkeys(p.playing_videos() + waiting))
            found = p.downloads(keys) if keys else []
        except Exception as e:
            plog.warning("Subtitles downloaded in Plex: %s", friendly(e))
            return
        if sweep:
            self.db.kv_set("plexSweep", time.time())
        cfg = self.effective_settings()
        seen = self.db.kv_get("plexSeen", [])
        saved, waiting = 0, []
        for key, plex_file, s in found:
            if s.get("id") in seen:
                continue
            video = map_path(plex_file, p.c["pathMappings"])
            lang = L.normalize(s.get("languageCode"))
            forced = s.get("forced") == "1"
            if not lang or not engine.wanted(lang, cfg, None) or (forced and cfg["skipForced"]):
                continue
            known = self.db.file(video)
            if not known or not self.in_library(video) or not os.path.exists(video):
                continue                   # not in the library (yet): the next look tries again
            if cfg["sources"] == "embedded_only":
                continue
            available = engine.available(video, None, cfg)
            embedded = (known.get("info") or {}).get("embLangs", [])
            if (lang in available or (cfg["sources"] != "external_only" and lang in embedded)
                    or lang in self.db.backups(video)):
                continue
            if video in self.playing():
                waiting.append(key)        # nothing new next to a video while it's watched: right after it
                continue
            fmt = (s.get("format") or s.get("codec") or "").lower()
            if "." + fmt not in engine.SUB_EXTS:
                plog.info("Plex downloaded a %s subtitle Dimmarr can't dim (%s): %s", L.name(lang), fmt or "?", video)
                seen.append(s.get("id"))
                continue
            name = "%s.%s%s%s.%s" % (os.path.splitext(os.path.basename(video))[0], lang,
                                      ".sdh" if s.get("hearingImpaired") == "1" else "", ".forced" if forced else "", fmt)
            try:
                identity = engine.sig(video)
                data = p.fetch(s["key"])
                if self.unsafe_to_write(video) or engine.sig(video) != identity:
                    waiting.append(key)
                    continue
                path = engine.add_sidecar(video, name, data)
            except Exception as e:
                plog.warning("Could not save the %s subtitle Plex downloaded for %s: %s", L.name(lang), video, friendly(e))
                waiting.append(key)        # tried again at the next look
                continue
            seen.append(s.get("id"))
            if not path:
                plog.info("Not saving the %s subtitle Plex downloaded: %s is already there", L.name(lang), name)
                continue
            plog.info("Saved the %s subtitle Plex downloaded: %s", L.name(lang), path)
            saved += 1
            self.enqueue(video, "plex", PRIO_NEW, [lang], True)
        self.db.kv_set("plexSeen", seen[-2000:])
        self.db.kv_set("plexWaiting", list(dict.fromkeys(waiting))[:200])
        if sweep:
            plog.info("Subtitles downloaded in Plex: %d videos looked at, %d new subtitle(s) saved", len(keys), saved)

    PLEX_LIST_ROWS = ("select path, group_concat(lang), max(updated) from tracks where status in ('done', 'undone') and "
                      "(stats like '%\"output\": \"embedded\"%' or stats like '%\"output\": \"overwrite\"%')")

    def check_plex_lists(self, full=False):
        """Plex can keep listing the tracks a video had before Dimmarr rewrote it, mostly when both read it at the
        same time. The dimmed subtitle is then shown (and selected) as whatever used to be in its place, such as
        Chinese. Every rewritten video is compared a few times, the last time after Plex's nightly maintenance."""
        p = self.plex()
        if not p or not self.cfg.conn("plex")["refresh"]:
            return
        old, state = self.db.kv_get("plexLists", {}), {}     # path -> [dimmed at, looks done, failed tries, next try]
        due, now = [], time.time()
        for path, langs, updated in self.db.q(self.PLEX_LIST_ROWS + " group by path"):
            passed = sum(now - (updated or 0) >= s for s in PLEX_LIST_CHECKS)
            s = old.get(path)
            if not s or s[0] != updated:
                s = [updated, max(0, passed - 1), 0, 0]      # dimmed long ago: one look
            state[path] = s
            if full or (s[1] < passed and now >= s[3]):
                due.append((path, set(langs.split(",")), max(passed, s[1])))
        fixed = 0
        try:
            for path, langs, looks in due:
                if self.stop.is_set():
                    return
                if path in self.playing():
                    continue               # right after it
                try:
                    result = self._check_plex_list(p, path, langs)
                except Exception as e:
                    if self._unreachable(e):
                        plog.debug("Plex's track lists could not be checked: %s", friendly(e))
                        return             # the rest at the next look
                    plog.debug("Track list of %s: %s", path, friendly(e))
                    result = None
                s = state[path]
                if result is None and s[2] + 1 < PLEX_LIST_TRIES:      # a share that isn't mounted yet, a busy Plex...
                    s[2:] = [s[2] + 1, now + 300 * 2 ** s[2]]
                else:
                    s[1:] = [looks, 0, 0]
                    fixed += result is True
        finally:
            self.db.kv_set("plexLists", state)
            if full or fixed:
                plog.info("Track lists in Plex: %d videos looked at, %d corrected", len(due), fixed)

    @staticmethod
    def _unreachable(e):
        """the server itself doesn't answer (or not to this token), as opposed to an error about one video"""
        if isinstance(e, urllib.error.HTTPError):
            return e.code in (401, 403, 502, 503)
        return isinstance(e, (urllib.error.URLError, ConnectionError))

    def _correct_plex_list(self, p, path):
        """right after dimming, when the new subtitle can't be found in Plex: True when an old list was the reason"""
        try:
            row = self.db.q(self.PLEX_LIST_ROWS + " and path=? group by path", (path,))
            return bool(row) and path not in self.playing() and \
                self._check_plex_list(p, path, set(row[0][1].split(","))) is True
        except Exception as e:
            plog.debug("Track list of %s: %s", path, friendly(e))
            return False

    def _check_plex_list(self, p, path, langs):
        """False: Plex lists the right subtitles for this video. True: it does now. None: can't tell yet"""
        with self._plex_lists:
            tracks = engine.embedded(engine.probe(path), self.cfg.data)
            it = p.item(path)
            if not it:
                return None
            waiting = self.db.kv_get("plexListChoices", {})  # choices to go back to once Plex has read the video
            if p.lists_tracks(it[2], tracks, langs):
                if path not in waiting:
                    return False
                self._restore_choices(p, path, tracks, waiting.pop(path), later=True)
                self.db.kv_set("plexListChoices", waiting)
                return True
            chosen = {}
            for name, tok in self._plex_accounts(p).items():
                try:
                    seen = p.item(path, tok)
                    sel = next((s for s in seen[2] if s.get("selected") == "1"), None) if seen else None
                except Exception as e:
                    plog.debug("selection for %s: %s", name or "the owner", friendly(e))
                    continue
                if sel:
                    chosen[name] = dict(sel)
            waiting[path] = chosen
            self.db.kv_set("plexListChoices", dict(list(waiting.items())[-200:]))
            p.analyze(it[0])
            for _ in range(15):
                if self.stop.wait(PLEX_LIST_PAUSE):
                    return None
                it = p.item(path)
                if it and p.lists_tracks(it[2], tracks, langs):
                    break
            else:
                plog.info("Plex still lists the old subtitles of %s", path)
                return None
            plog.info("Plex listed the old subtitles of this video, corrected: %s", path)
            self._restore_choices(p, path, tracks, chosen)
            waiting.pop(path)
            self.db.kv_set("plexListChoices", waiting)
            return True

    @staticmethod
    def _plex_accounts(p):
        """{name: token}, the owner under "" - without the others when plex.tv, which knows them, can't be reached"""
        try:
            return {"": None, **p.user_tokens()}
        except Exception as e:
            plog.debug("People you share with: %s", friendly(e))
            return {"": None}

    def _restore_choices(self, p, path, tracks, chosen, later=False):
        """reading a video again moves its tracks under the choices people made: put those back"""
        pc = self.cfg.conn("plex")
        ours = {str(x["index"]) for x in tracks if x["ours"]}
        accounts = self._plex_accounts(p) if any(chosen) else {"": None}
        for name, sel in chosen.items():
            if name not in accounts:
                continue
            dimmed = pc["select"] != "never" if name == "" else pc.get("others") == "dimmed"
            try:
                p.restore_choice(path, sel, ours, dimmed, accounts[name], later)
            except Exception as e:
                plog.debug("selection for %s: %s", name or "the owner", friendly(e))
        if pc.get("others") == "original":
            try:
                self._keep_originals(p, path, self.cfg.data)
            except Exception as e:
                plog.debug("People you share with: %s", friendly(e))

    # ------------------------------------------------------------ library (for the UI)
    def _library_items(self, kind):
        """the series or movies: from Sonarr/Radarr when connected, else the folders under the library folders"""
        cached = self._items.get(kind)
        if cached and time.time() < cached[0]:
            return cached[1]
        arr = "sonarr" if kind == "series" else "radarr"
        items, keep = None, 300
        if self.enabled(arr):
            try:
                items = self.connection(arr).items()
            except Exception as e:
                logging.getLogger("dimmarr.connections").warning("%s library: %s", arr.title(), friendly(e))
        if items is None:
            items, keep = [], 60
            for r in self.cfg["rootFolders"]:
                if r["type"] != kind or not os.path.isdir(r["path"]):
                    continue
                for d in sorted(os.listdir(r["path"])):
                    p = os.path.join(r["path"], d)
                    if os.path.isdir(p) and not d.startswith("."):
                        m = re.search(r"\((\d{4})\)", d)
                        items.append({"id": None, "title": re.sub(r"\s*\(\d{4}\)\s*$", "", d), "sortTitle": d.lower(),
                                      "year": int(m.group(1)) if m else None, "path": p, "status": "", "network": ""})
        self._items[kind] = (time.time() + keep, items)
        return items

    def titles(self, paths):
        """what to call videos in lists instead of their file names: {path: "Movie (2019)" or "Show S01E02"}"""
        folders = {it["path"]: (kind, it) for kind in ("series", "movies") for it in self._library_items(kind)}
        out = {}
        budget = [8]                   # series that may be looked up in Sonarr for this list; the rest next time
        for p in set(paths):
            d = os.path.dirname(p)
            while d not in folders and len(d) > 1:
                d = os.path.dirname(d)
            if d not in folders:
                continue
            kind, it = folders[d]
            if kind == "movies":
                out[p] = it["title"] + (f" ({it['year']})" if it.get("year") else "")
                continue
            ep = self._episode_names(it, budget).get(p) if it.get("id") is not None else None
            if ep:
                out[p] = f"{it['title']} {ep}"
                continue
            name = os.path.basename(p)
            m = re.search(r"(?<![A-Za-z0-9])S(\d{1,4})[ ._-]?E(\d{1,4})(?:-?E(\d{1,4}))?", name, re.I)
            day = re.search(r"(?<!\d)(\d{4})[ ._-](\d{2})[ ._-](\d{2})(?!\d)", name)
            if m:
                out[p] = f"{it['title']} S{int(m.group(1)):02}E{int(m.group(2)):02}" + \
                    (f"-E{int(m.group(3)):02}" if m.group(3) else "")
            elif day:
                out[p] = f"{it['title']} {day.group(1)}-{day.group(2)}-{day.group(3)}"
        return out

    def _episode_names(self, series, budget):
        """{path: "S01E02 · Title"} of a Sonarr series, remembered for a few hours"""
        cached = self._episodes.get(series["id"])
        if cached and time.time() < cached[0]:
            return cached[1]
        if budget[0] <= 0 or not self.enabled("sonarr"):
            return cached[1] if cached else {}
        budget[0] -= 1
        try:
            names = self.connection("sonarr").episodes(series["id"])
            self._episodes[series["id"]] = (time.time() + 6 * 3600, names)
        except Exception as e:
            logging.getLogger("dimmarr.connections").debug("Sonarr episodes: %s", friendly(e))
            names = cached[1] if cached else {}
            self._episodes[series["id"]] = (time.time() + 300, names)       # not again right away
        return names

    def library(self, kind):
        """series or movies with what Dimmarr knows about their files"""
        arr = "sonarr" if kind == "series" else "radarr"
        items = self._library_items(kind)
        stats = self._folder_stats()
        out = []
        for it in items:
            s = stats.get(it["path"], {})
            out.append(dict(it, source=arr if it["id"] is not None else "folder", files=s.get("files", 0),
                            withSubs=s.get("withSubs", 0), dimmed=s.get("dimmed", 0),
                            complete=s.get("complete", 0), failed=s.get("failed", 0),
                            languages=sorted(s.get("languages", set()))))
        return sorted(out, key=lambda x: x["sortTitle"].lower())

    def _folder_stats(self):
        cfg = self.cfg.data
        roots = [r["path"] for r in self.cfg["rootFolders"]]
        stats = {}
        def top(p):
            for r in sorted(roots, key=len, reverse=True):       # a library folder inside another one
                if p.startswith(r + "/"):
                    return r + "/" + p[len(r) + 1:].split("/", 1)[0]
            return None
        done = {}
        failed = {p for p, in self.db.q("select path from failures")}
        for path, lang, status in self.db.q("select path, lang, status from tracks"):
            if status == "done":
                done.setdefault(path, set()).add(lang)
            elif status in ("failed", "conflict"):
                failed.add(path)
        for path, langs_json in self.db.q("select path, langs from files"):
            t = top(path)
            if not t:
                continue
            s = stats.setdefault(t, {"files": 0, "withSubs": 0, "dimmed": 0, "complete": 0,
                                     "failed": 0, "languages": set()})
            langs = json.loads(langs_json or "[]")
            wanted = {l for l in langs if engine.wanted(l, cfg, None)}
            s["files"] += 1
            s["withSubs"] += bool(wanted)
            s["dimmed"] += path in done
            s["complete"] += bool(wanted) and wanted.issubset(done.get(path, set()))
            s["failed"] += path in failed
            s["languages"].update(langs)
        return stats

    def item_files(self, folder):
        cfg = self.cfg.data
        fp = self.cfg.style_fingerprint()
        out = []
        prefix = folder.rstrip("/") + "/"
        inside = ("substr(path, 1, ?) = ?", (len(prefix), prefix))       # not LIKE: folder names contain % and _
        queued = {p for (p,) in self.db.q(f"select path from queue where {inside[0]}", inside[1])}
        errors = dict(self.db.q(f"select path,message from failures where {inside[0]}", inside[1]))
        for path, vsig, info, langs in self.db.q(f"select path, vsig, info, langs from files where {inside[0]} order by path",
                                                 inside[1]):
            tr = self.db.tracks(path)
            out.append({"path": path, "name": os.path.basename(path), "rel": path[len(prefix):],
                        "info": json.loads(info or "null"), "languages": json.loads(langs or "[]"),
                        "queued": path in queued, "error": errors.get(path),
                        "tracks": {l: {"status": t["status"], "outdated": t["status"] == "done" and t["style"] != fp,
                                       "stats": t["stats"], "error": t["err"], "updated": t["updated"]}
                                   for l, t in tr.items()}})
        return out

    def poster(self, kind, item_id):
        cache = os.path.join(self.config_dir, "cache", "posters", kind)
        os.makedirs(cache, exist_ok=True)
        f = os.path.join(cache, f"{int(item_id)}.jpg")
        if os.path.exists(f) and time.time() - os.path.getmtime(f) < 7 * 86400:
            return engine.slurp(f, "rb")
        data = self.connection(kind).poster(int(item_id))
        engine.spit(f + ".tmp", data, "wb"); os.replace(f + ".tmp", f)
        return data

    # ------------------------------------------------------------ system
    def ffmpeg_version(self):
        if getattr(self, "_ffv", None):
            return self._ffv
        try:
            r = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True, timeout=10)
            self._ffv = r.stdout.split("\n")[0].replace("ffmpeg version ", "").split(" ")[0]
            return self._ffv
        except Exception as e:
            return f"not found ({e})"

    def gpu_info(self):
        if getattr(self, "_gpu", None) and time.time() - self._gpu[0] < 600:
            return self._gpu[1]
        self._gpu = (time.time(), self._gpu_info())
        return self._gpu[1]

    def _gpu_info(self):
        if engine._have_nvidia():
            try:
                r = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version", "--format=csv,noheader"],
                                   capture_output=True, text=True, timeout=10)
                if r.returncode == 0:
                    return "NVIDIA " + r.stdout.strip().split("\n")[0]
            except Exception:
                pass
            return "NVIDIA"
        if engine._have_vaapi(self.cfg.data):
            return f"Intel/AMD graphics (VAAPI, {self.cfg['vaapiDevice']})"
        return "none (CPU decoding)"

    def status(self):
        def size(p):
            try:
                return os.path.getsize(p)
            except OSError:
                return 0
        luma = os.path.join(self.config_dir, "luma")
        luma_size = sum(size(os.path.join(luma, f)) for f in os.listdir(luma)) if os.path.isdir(luma) else 0
        du = shutil.disk_usage(self.config_dir)
        counts = self.db.status_counts()
        return {"version": __version__, "python": platform.python_version(), "ffmpeg": self.ffmpeg_version(),
                "gpu": self.gpu_info(), "gpuMode": engine.GPU_STATE["mode"], "gpuFallbacks": engine.GPU_STATE["fallbacks"],
                "startTime": self.started, "configDir": self.config_dir, "dbSize": size(os.path.join(self.config_dir, "dimmarr.db")),
                "lumaCache": luma_size, "configFree": du.free, "os": platform.platform(),
                "indexed": self.db.q("select count(*) from files")[0][0],
                "dimmed": counts.get("done", 0), "skipped": counts.get("skipped", 0),
                "failed": self.db.q("select count(*) from (select path from failures union "
                                    "select path from tracks where status in ('failed','conflict'))")[0][0],
                "queued": self.db.queue_count(), "lastHour": self.db.done_last_hour(),
                "bulkPaused": self.db.kv_get("bulkPaused", False), "update": self.update_info}

    def health(self):
        issues = []
        if not self.cfg["rootFolders"]:
            issues.append({"type": "warning", "source": "Library", "message": "No library folders. Connect Sonarr/Radarr "
                           "or add folders in Settings → Media Management.", "link": "/settings/media"})
        for r in self.cfg["rootFolders"]:
            if not os.path.isdir(r["path"]):
                issues.append({"type": "error", "source": "Library", "message": f"Library folder missing: {r['path']}",
                               "link": "/settings/media"})
        for kind, st in self.conn_state.items():
            if not st["ok"]:
                issues.append({"type": "error", "source": kind.title(), "message": st["message"],
                               "link": "/settings/connections"})
        if engine.GPU_STATE["fallbacks"]:
            lf = engine.GPU_STATE["last_fallback"] or {}
            issues.append({"type": "warning", "source": "Decoding", "message":
                           f"Hardware decoding failed {engine.GPU_STATE['fallbacks']} times, CPU was used "
                           f"({lf.get('error', '')[:120]})", "link": "/system/logs"})
        if engine.GPU_STATE["distrusted"]:
            issues.append({"type": "warning", "source": "Decoding", "message":
                           f"Hardware decoding ({engine.GPU_STATE['distrusted']}) measured other brightness values "
                           "than software decoding, so the CPU is used for those videos. Please report this with "
                           "your hardware.", "link": "/system/logs"})
        if self.cfg["gpu"] == "nvidia" and not engine._have_nvidia():
            issues.append({"type": "warning", "source": "Decoding", "message": "NVIDIA selected but no NVIDIA GPU is "
                           "visible in the container (--gpus all / runtime: nvidia)", "link": "/settings/processing"})
        if self.ffmpeg_version().startswith("not found"):
            issues.append({"type": "error", "source": "System", "message": "ffmpeg not found", "link": "/system/status"})
        if shutil.disk_usage(self.config_dir).free < 1 << 30:
            issues.append({"type": "warning", "source": "System", "message": "Less than 1 GB free in the config folder",
                           "link": "/system/status"})
        if self.update_info and self.update_info.get("available"):
            issues.append({"type": "info", "source": "Updates", "message":
                           f"Dimmarr {self.update_info['latest']} is available", "link": "/system/updates"})
        return issues

    def housekeeping(self):
        self.db.prune_history(self.cfg["historyRetention"])
        gone = [p for p in self.db.backup_paths() if not os.path.exists(p)]
        for p in gone:
            self.forget_if_removed(p)
        nb, limit = 0, time.time() - BACKUP_GRACE_DAYS * 86400
        orphans = self.db.orphaned_backups(older_than=limit)
        if orphans and len(self.roots()) < len(self.cfg["rootFolders"]):
            orphans = []                   # a library folder is offline: the video may be there
        if orphans:
            keep = {b["backup"] for b in self._rescue_backups(orphans)}
            orphans = [b for b in self.db.orphaned_backups(older_than=limit) if b["backup"] not in keep]
        for b in orphans:
            engine.remove_backup(self.db, b["path"], b)
            nb += 1
        if nb:
            logging.getLogger("dimmarr.tasks").info("Housekeeping: %d backups of deleted videos removed", nb)
        nl = engine.luma_tidy(self.config_dir, self._gone)
        if nl:
            logging.getLogger("dimmarr.tasks").info("Housekeeping: %d brightness measurements of deleted videos removed", nl)
        poster_dir = os.path.join(self.config_dir, "cache", "posters")
        n = 0
        for d, _, files in os.walk(poster_dir):
            for f in files:
                p = os.path.join(d, f)
                if time.time() - os.path.getmtime(p) > 30 * 86400:
                    os.remove(p); n += 1
        logging.getLogger("dimmarr.tasks").info("Housekeeping: history older than %d days pruned, %d old posters removed",
                                                self.cfg["historyRetention"], n)

    def check_update(self):
        repo = self.cfg["githubRepo"]
        try:
            req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases",
                                         headers={"User-Agent": "Dimmarr", "Accept": "application/vnd.github+json"})
            with urllib.request.urlopen(req, timeout=20) as r:
                rels = [x for x in json.loads(r.read()) if not x.get("draft")]
        except Exception as e:
            logging.getLogger("dimmarr.updates").debug("Update check: %s", e)
            return
        def ver(s):
            return tuple(int(x) for x in re.findall(r"\d+", s)[:3])
        latest = rels[0]["tag_name"].lstrip("v") if rels else __version__
        self.update_info = {"latest": latest, "available": ver(latest) > ver(__version__), "checked": time.time(),
                            "releases": [{"version": x["tag_name"].lstrip("v"), "date": x.get("published_at"),
                                          "notes": x.get("body") or "", "url": x.get("html_url")} for x in rels[:10]]}
        if self.update_info["available"]:
            logging.getLogger("dimmarr.updates").info("Dimmarr %s is available (running %s)", latest, __version__)
            if self.db.kv_get("notifiedVersion") != latest:
                self.db.kv_set("notifiedVersion", latest)
                self.notify("update", f"Dimmarr {latest} is out (you have {__version__}).")

    def _retry_repair(self, path):
        with self.db.lock:
            pending = set(self.db.kv_get("repairPending", []))
            self.db.kv_set("repairPending", sorted(pending | {path}))
        task = self.tasks.get("Repair Dimmed Tracks")
        if task:
            task["next"] = min(task["next"], time.time() + 86400)

    def repair(self, full=True):
        """Check track placement and loose SRT sources. Retry incomplete checks without rereading the library."""
        log = logging.getLogger("dimmarr.tasks")
        pending = set(self.db.kv_get("repairPending", []))
        retry = not full and pending and self.db.kv_get("repairPass") == PLACEMENT_CHECK
        placement = full or retry or self.db.kv_get("placementChecked") != PLACEMENT_CHECK
        srt = full or retry or not self.db.kv_get("srtChecked")
        if not (placement or srt):
            return
        checked = skipped = failed = queued = 0
        paths = set(self.db.dimmed_paths())
        cfg = self.effective_settings()
        left = set()
        for path in sorted(paths & pending if retry else paths):
            if self.stop.is_set():
                return
            if not os.path.isfile(path):
                left.add(path)
                skipped += 1
                continue
            langs = set()
            try:
                if placement and path.lower().endswith(".mkv"):
                    lags = engine.mkv.subtitle_lags(path)
                    if lags and max(lags) > engine.MISPLACED_SECONDS:
                        langs |= engine.misplaced(path, engine.probe(path), cfg)
                if srt:
                    langs |= self.loose_sources(path)
                checked += 1
            except Exception as e:
                log.warning("Could not check %s: %s", path, e)
                left.add(path)
                failed += 1
                continue
            if langs:
                queued += self.enqueue(path, "repair", PRIO_SCAN, sorted(langs), True)
        with self.db.lock:
            left.update(set(self.db.kv_get("repairPending", [])) - pending)
            self.db.kv_set("repairPending", sorted(left))
            self.db.kv_set("repairPass", PLACEMENT_CHECK)
            if not left:
                self.db.kv_set("placementChecked", PLACEMENT_CHECK)
                self.db.kv_set("srtChecked", True)
        log.info("Repair Dimmed Tracks: %d checked, %d offline, %d failed, %d queued, %d pending",
                 checked, skipped, failed, queued, len(left))

    def loose_sources(self, path):
        """languages of a video dimmed from an SRT file that older versions read wrong"""
        cfg = self.effective_settings()
        res, side, bks = set(), None, self.db.backups(path)
        for lang, t in self.db.tracks(path).items():
            if t["status"] != "done" or t["src"] != "external":
                continue
            bk = bks.get(lang)
            if bk and bk["kind"] == "ext" and not bk["orphaned"]:
                src = bk["backup"] if (bk["orig"] or "").lower().endswith(".srt") else None   # the original kept aside
            else:
                if side is None:
                    side = engine.available(path, None, cfg)
                pick = engine.pick_source(side[lang], dict(cfg, sources="external_only")) if lang in side else None
                if not pick:
                    raise FileNotFoundError(f"[{lang}] original subtitle is unavailable")
                src = pick[1]["path"] if pick[1]["path"].lower().endswith(".srt") else None
            if src and engine.loose_srt(engine.read_text(src, cfg["encodings"], lang)):
                res.add(lang)
        return res

    def cleanup_leftovers(self):
        n = 0
        tmp = os.path.join(self.config_dir, "tmp")
        if os.path.isdir(tmp):
            for f in os.listdir(tmp):
                if re.fullmatch(r"export-[a-z0-9_]{8}", f):          # an interrupted backup download: has the settings
                    shutil.rmtree(os.path.join(tmp, f), ignore_errors=True); n += 1
                    continue
                if not re.fullmatch(r"(?:conv-\d+\.(?:srt|ass|ssa|vtt)|(?:col|orig)-\d+-[\w-]+\.(?:srt|ass|sup|vtt)|pic-\d+-\d+|backup-[a-z0-9_]{8}\.zip(?:\.db)?)", f):
                    continue
                try:
                    os.remove(os.path.join(tmp, f)); n += 1
                except OSError:
                    pass
        for r in self.roots():
            for d, dirs, files in os.walk(r["path"]):
                dirs[:] = [x for x in dirs if not x.startswith(".")]
                for f in files:
                    p = os.path.join(d, f)
                    if (f.startswith(".") and f.endswith(".dimmarr.old") and
                            f[:-len(".dimmarr.old")].lower().endswith(engine.VIDEO_EXTS + engine.SUB_EXTS)):
                        video = os.path.join(d, f[1:-len(".dimmarr.old")])
                        if engine.publish_new(p, video):
                            log.warning("Restored %s after an interrupted replace", video)
                        else:
                            log.warning("Found %s next to %s - left alone, please check", f, video)
                    elif (f.startswith(".") and f.endswith(".dimmarr.done") and      # replaced, checked and complete
                          f[:-len(".dimmarr.done")].lower().endswith(engine.VIDEO_EXTS + engine.SUB_EXTS)):
                        try:
                            if os.path.exists(os.path.join(d, f[1:-len(".dimmarr.done")])):
                                os.remove(p); n += 1
                            else:
                                log.warning("Found %s, but not the file that replaced it - left alone, please check", p)
                        except OSError:
                            pass
                    elif re.fullmatch(r"\..+\.[a-z0-9_]{8}\.dimmarr\.tmp(?:\.mkv)?", f):
                        try:
                            os.remove(p); n += 1
                        except OSError:
                            pass
        return n

    def queue_view(self, limit=500):
        items = self.db.queue_list(limit)
        running = {r["job"]: r for r in list(self.running.values()) if r.get("job")}
        titles = self.titles(it["path"] for it in items)
        for it in items:
            it["title"] = titles.get(it["path"])
            r = running.get(it["id"])
            it["state"] = "processing" if r else ("waiting" if it["notbefore"] > time.time() else "queued")
            if it.get("mode") == "review":
                it["state"] = "review"
            it["output"] = self.output_for(it)
            if r:
                it["started"] = r["started"]
        waits = [{"worker": k, "reason": v["waiting"]} for k, v in list(self.running.items()) if v.get("waiting")]
        return {"total": self.db.queue_count(), "items": items, "waiting": waits,
                "bulkPaused": self.db.kv_get("bulkPaused", False)}
