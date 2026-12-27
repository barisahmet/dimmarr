"""HTTP server: the single-page UI, the login page and the JSON API (/api/v1, X-Api-Key or session)."""
import base64, hashlib, hmac, ipaddress, json, logging, mimetypes, os, re, secrets, shutil, tempfile, threading, time, urllib.parse, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__, engine, languages as L, logs
from .app import PRIO_UNDO
from .integrations import friendly, map_path

log = logging.getLogger("dimmarr.web")
STATIC = os.path.realpath(os.path.join(os.path.dirname(__file__), "web"))
SESSION_DAYS = 30
ASSET_V = hashlib.sha1("|".join(f"{f}:{os.path.getmtime(os.path.join(STATIC, f))}" for f in sorted(os.listdir(STATIC)))
                       .encode()).hexdigest()[:10]   # cache-busting for app.js / app.css

def write_backup(app, stage):
    """Pin each original while taking the SQLite snapshot. Compress without holding the worker lock."""
    archive = os.path.join(stage, "backup.zip")
    files = {name: os.path.join(stage, name) for name in ("config.json", "dimmarr.db")}
    with app.cfg.lock:
        shutil.copyfile(app.cfg.path, files["config.json"])
    with app.db.lock:
        app.db.c.execute("vacuum into ?", (files["dimmarr.db"],))
        required = {os.path.relpath(path, app.config_dir): (json.loads(meta or "null") or {}).get("originalHash")
                    for path, meta in app.db.q("select backup,meta from backups")}
        for folder, _, names in os.walk(os.path.join(app.config_dir, "backups")):
            for name in names:
                src = os.path.join(folder, name)
                if name.endswith(".tmp") or os.path.islink(src):
                    continue
                rel = os.path.relpath(src, app.config_dir)
                dest = os.path.join(stage, rel)
                os.makedirs(os.path.dirname(dest), exist_ok=True)
                try:
                    os.link(src, dest)
                except OSError:
                    shutil.copyfile(src, dest)
                files[rel] = dest
        if required.keys() - files.keys():
            raise Api(409, "An original subtitle backup is missing. Check the backup folder before exporting.")

    manifest = {}
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as z:
        for name, path in files.items():
            manifest[name] = engine.file_hash(path)
            if required.get(name) and manifest[name] != required[name]:
                raise Api(409, "An original subtitle backup is damaged. Check the backup folder before exporting.")
            z.write(path, name)
        z.writestr("manifest.json", json.dumps({"sha1": manifest}, sort_keys=True))
    with zipfile.ZipFile(archive) as z:
        if json.loads(z.read("manifest.json"))["sha1"] != manifest:
            raise Api(500, "Backup manifest verification failed")
        for name, digest in manifest.items():
            with z.open(name) as f:
                h = hashlib.sha1()
                for block in iter(lambda: f.read(1 << 20), b""):
                    h.update(block)
                if h.hexdigest() != digest:
                    raise Api(500, "Backup verification failed")
    return archive


def hash_password(pw):
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 240000)
    return "pbkdf2$240000$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(h).decode()

def check_password(pw, stored):
    try:
        _, it, salt, h = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), base64.b64decode(salt), int(it))
        return hmac.compare_digest(got, base64.b64decode(h))
    except Exception:
        return False

def is_local(ip):
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
        if a.version == 6 and a.ipv4_mapped:
            a = a.ipv4_mapped
        return a.is_private or a.is_loopback or a.is_link_local
    except ValueError:
        return False

def is_home_name(host):
    """an address or a name that only a home network can hand out. A website can point its own (public) name at
    this server, and the browser of someone at home then lets that site read what it finds here."""
    host = (host or "").strip().lower()
    host = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    host = host.rstrip(".")
    try:
        ipaddress.ip_address(host.split("%")[0])
        return True
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".home", ".internal", ".localdomain", ".home.arpa",
                                                 ".localhost"))

def local_path(to):
    """where to go after signing in: a path on this server, never another site"""
    ok = to and to.startswith("/") and not to.startswith("//") and "\\" not in to and to.isprintable()
    return to if ok else "/"

class Api(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def make_handler(app):
    cfg = app.cfg
    base = cfg["urlBase"].rstrip("/")
    if base and not base.startswith("/"):
        base = "/" + base
    login_fail = {}            # ip -> [timestamps]
    login_lock = threading.Lock()

    def session_token(user):
        exp = int(time.time()) + SESSION_DAYS * 86400
        msg = f"{user}|{exp}|{cfg['passwordHash'][-16:]}"
        sig = hmac.new(cfg["sessionSecret"].encode(), msg.encode(), hashlib.sha256).hexdigest()
        return base64.urlsafe_b64encode(f"{user}|{exp}|{sig}".encode()).decode()

    def session_ok(tok):
        try:
            user, exp, sig = base64.urlsafe_b64decode(tok.encode()).decode().rsplit("|", 2)
            msg = f"{user}|{exp}|{cfg['passwordHash'][-16:]}"
            good = hmac.new(cfg["sessionSecret"].encode(), msg.encode(), hashlib.sha256).hexdigest()
            return hmac.compare_digest(sig, good) and int(exp) > time.time() and user == cfg["username"]
        except Exception:
            return False

    class H(BaseHTTPRequestHandler):
        server_version = f"Dimmarr/{__version__}"
        protocol_version = "HTTP/1.1"
        timeout = 60                       # idle / slow clients do not hold a thread forever

        def log_request(self, code="-", size="-"):
            # The default handler logs the raw request line, including webhook credentials.
            path = getattr(self, "path", "").partition("?")[0]
            log.debug("%s %s %s %s", self.client_address[0], self.command, path, code)

        def log_message(self, fmt, *args):
            # Even malformed request lines and client errors can include query parameters.
            log.debug("%s HTTP handler message", self.client_address[0])

        # ---------------- helpers
        def ip(self):
            return self.client_address[0]

        def cookies(self):
            out = {}
            for part in (self.headers.get("Cookie") or "").split(";"):
                if "=" in part:
                    k, v = part.strip().split("=", 1)
                    out[k] = v
            return out

        def ui_authed(self):
            if cfg["authMethod"] != "forms":
                return True
            if cfg["authRequired"] == "local" and is_local(self.ip()) and is_home_name(self.headers.get("Host")):
                return True
            return session_ok(self.cookies().get("dimmarr_session", ""))

        def api_authed(self, qs):
            key = self.headers.get("X-Api-Key") or (qs.get("apikey") or [""])[0]
            if key and hmac.compare_digest(key, cfg["apiKey"]):
                return True
            return cfg["authMethod"] == "forms" and self.ui_authed() and \
                self.headers.get("X-Requested-With") == "Dimmarr"

        def send(self, status, body=b"", ctype="application/json", headers=None):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "same-origin")
            if ctype.startswith("text/html"):
                self.send_header("X-Frame-Options", "SAMEORIGIN")
                self.send_header("Cache-Control", "no-store")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def send_file(self, path, ctype, headers=None):
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(os.path.getsize(path)))
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (headers or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                with open(path, "rb") as f:
                    shutil.copyfileobj(f, self.wfile, 1 << 20)

        def secure(self):
            """'; Secure' for cookies when the visitor came over https (through a reverse proxy)"""
            return "; Secure" if self.headers.get("X-Forwarded-Proto", "").split(",")[0].strip().lower() == "https" else ""

        def redirect(self, to, headers=None):
            h = {"Location": re.sub(r"[\x00-\x1f\x7f]", "", to)}
            h.update(headers or {})
            self.send(302, b"", "text/plain", h)

        def read_body(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n < 0 or n > 20 * 1024 * 1024:
                self.close_connection = True
                raise Api(413 if n > 0 else 400, "Invalid request size")
            self._raw = self.rfile.read(n) if n else b""

        def body(self):
            raw = getattr(self, "_raw", b"")
            ctype = self.headers.get("Content-Type", "")
            if "application/x-www-form-urlencoded" in ctype:
                return {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode()).items()}
            if not raw.strip():
                return {}
            try:
                return json.loads(raw)
            except ValueError:
                raise Api(400, "Invalid JSON")

        def static(self, rel):
            p = os.path.normpath(os.path.join(STATIC, rel))
            if not p.startswith(STATIC + os.sep) or not os.path.isfile(p):
                return self.send(404, {"error": "Not found"})
            ctype = mimetypes.guess_type(p)[0] or "application/octet-stream"
            if p.endswith(".js"):
                ctype = "text/javascript"
            data = engine.slurp(p, "rb")
            self.send(200, data, ctype + ("; charset=utf-8" if ctype.startswith("text") else ""),
                      {"Cache-Control": "public, max-age=3600"})

        def page(self, name):
            html = engine.slurp(os.path.join(STATIC, name)).replace("__URL_BASE__", base).replace("__VERSION__", __version__) \
                .replace("__ASSET__", ASSET_V)
            if "__BOOTSTRAP__" in html:
                # the API key goes into the page itself: another site can include a script from here and read it,
                # but it cannot read this HTML (same-origin policy, no CORS, no framing)
                boot = json.dumps({"apiKey": cfg["apiKey"], "urlBase": base, "version": __version__,
                                   "auth": cfg["authMethod"]}).replace("</", "<\\/")
                html = html.replace("__BOOTSTRAP__", boot)
            self.send(200, html, "text/html; charset=utf-8")

        # ---------------- dispatch
        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            self.route("GET")

        def do_POST(self):
            self.route("POST")

        def do_PUT(self):
            self.route("PUT")

        def do_DELETE(self):
            self.route("DELETE")

        def route(self, method):
            try:
                self._raw = b""
                if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
                    self.close_connection = True
                    raise Api(411, "Content-Length required")
                self.read_body()
                u = urllib.parse.urlparse(self.path)
                path = u.path
                if base:
                    if path == base:
                        return self.redirect(base + "/")
                    if not path.startswith(base + "/"):
                        return self.send(404, {"error": "Not found"})
                    path = path[len(base):]
                qs = urllib.parse.parse_qs(u.query)
                if path.startswith("/api/"):
                    return self.api(method, path, qs)
                if path.startswith("/static/"):
                    return self.static(path[len("/static/"):])
                if path == "/favicon.ico":
                    return self.static("logo.svg")
                if path == "/login":
                    if method == "POST":
                        return self.login()
                    if cfg["authMethod"] != "forms":
                        return self.redirect(base + "/")
                    return self.page("login.html")
                if path == "/logout":
                    return self.redirect(base + "/login", {"Set-Cookie": "dimmarr_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"})
                if method != "GET" and method != "HEAD":
                    return self.send(405, {"error": "Method not allowed"})
                if not self.ui_authed():
                    return self.redirect(base + "/login?returnUrl=" + urllib.parse.quote(path))
                return self.page("index.html")
            except Api as e:
                self.send(e.status, {"error": str(e)})
            except BrokenPipeError:
                pass
            except Exception as e:
                log.error("%s %s: %s", method, self.path.split("?")[0], e, exc_info=True)
                try:
                    self.send(500, {"error": str(e)})
                except Exception:
                    pass

        def login(self):
            ip = self.ip()
            now = time.time()
            with login_lock:               # counted before the (slow) check, so many at once don't slip through
                fails = [t for t in login_fail.get(ip, []) if now - t < 300]
                locked = len(fails) >= 10
                if not locked:
                    login_fail[ip] = fails + [now]
            if locked:
                log.warning("Login blocked for %s (too many attempts)", ip)
                return self.redirect(base + "/login?error=locked")
            b = self.body()
            user, pw = b.get("username", ""), b.get("password", "")
            if cfg["authMethod"] == "forms" and user == cfg["username"] and check_password(pw, cfg["passwordHash"]):
                with login_lock:
                    login_fail.pop(ip, None)
                age = SESSION_DAYS * 86400 if b.get("rememberMe") else None
                cookie = f"dimmarr_session={session_token(user)}; Path=/; HttpOnly; SameSite=Lax" + \
                         (f"; Max-Age={age}" if age else "") + self.secure()
                log.info("Login: %s from %s", user, ip)
                return self.redirect(base + local_path(b.get("returnUrl")), {"Set-Cookie": cookie})
            log.warning("Failed login for '%s' from %s", user, ip)
            return self.redirect(base + "/login?error=1")

        # ---------------- API
        def api(self, method, path, qs):
            parts = [p for p in path.split("/") if p][2:] if path.startswith("/api/v1/") else None
            if parts is None:
                raise Api(404, "Use /api/v1")
            if parts == ["ping"]:
                return self.send(200, {"status": "OK"})
            if not self.api_authed(qs):
                raise Api(401, "Unauthorized")
            q = lambda k, d=None: (qs.get(k) or [d])[0]
            r = parts[0] if parts else ""
            A = app

            if r == "system":
                sub = parts[1] if len(parts) > 1 else ""
                if sub == "status":
                    return self.send(200, A.status())
                if sub == "health":
                    return self.send(200, A.health())
                if sub == "tasks":
                    if method == "POST" and len(parts) > 2:
                        A.run_task(urllib.parse.unquote(parts[2]))
                        return self.send(200, {"ok": True})
                    return self.send(200, A.task_list())
                if sub == "logs":
                    if method == "POST" and len(parts) > 2 and parts[2] == "clear":
                        logs.RING.clear(); log.info("Log view cleared")
                        return self.send(200, {"ok": True})
                    return self.send(200, {"records": logs.RING.query(q("level", "info"), q("component"), q("search"),
                                                                       int(q("after", 0) or 0), int(q("limit", 500))),
                                           "components": logs.RING.components()})
                if sub == "logfiles":
                    if len(parts) > 2:
                        name = os.path.basename(urllib.parse.unquote(parts[2]))
                        p = os.path.join(A.config_dir, "logs", name)
                        if not name.startswith("dimmarr.txt") or not os.path.isfile(p):
                            raise Api(404, "Not found")
                        return self.send(200, engine.slurp(p, "rb"), "text/plain; charset=utf-8",
                                         {"Content-Disposition": f'attachment; filename="{name}"'})
                    return self.send(200, logs.log_files(A.config_dir))
                if sub == "backup":
                    # written to a file and sent in pieces: with many overwritten subtitles it would not fit
                    # comfortably in the memory of a small machine
                    tmp = os.path.join(A.config_dir, "tmp"); os.makedirs(tmp, exist_ok=True)
                    with tempfile.TemporaryDirectory(prefix="export-", dir=tmp) as stage:
                        zpath = write_backup(A, stage)
                        name = time.strftime("dimmarr_backup_%Y.%m.%d_%H.%M.%S.zip")
                        log.info("Backup downloaded")
                        return self.send_file(zpath, "application/zip",
                                              {"Content-Disposition": f'attachment; filename="{name}"'})
                if sub == "updates":
                    if method == "POST":
                        A.check_update()
                    return self.send(200, A.update_info or {"latest": __version__, "available": False, "releases": []})
                if sub == "restart" and method == "POST":
                    log.warning("Restart requested from the UI")
                    threading.Timer(1.0, lambda: os._exit(0)).start()
                    return self.send(200, {"ok": True})
                raise Api(404, "Unknown system endpoint")

            if r == "settings":
                if method == "GET":
                    return self.send(200, {"values": cfg.public(), "schema": cfg.schema(), "languages": L.all_languages(),
                                           "styleFingerprint": cfg.style_fingerprint(), "derived": A.derived_settings()})
                if method == "PUT":
                    try:
                        cfg.update(self.body(), hash_password)
                    except ValueError as e:
                        raise Api(400, str(e))
                    return self.send(200, {"values": cfg.public(), "styleFingerprint": cfg.style_fingerprint()})
                if method == "POST" and parts[1:] == ["apikey"]:
                    k = cfg.regenerate_api_key()
                    log.warning("API key regenerated")
                    return self.send(200, {"apiKey": k})
                raise Api(404, "Unknown settings endpoint")

            if r == "connections":
                b = self.body() if method == "POST" else {}
                if parts[1:] == ["test"]:
                    kind = b.get("kind")
                    if kind not in cfg.schema()["connections"]:
                        raise Api(400, "Unknown connection")
                    conf = dict(cfg.conn(kind)); conf.update(b.get("values") or {})
                    ok, msg = A.test_connection(kind, conf)
                    return self.send(200, {"ok": ok, "message": msg})
                if len(parts) == 3 and parts[2] == "webhook" and method == "POST":
                    kind = parts[1]
                    if kind not in ("sonarr", "radarr"):
                        raise Api(400, "Webhooks are for Sonarr and Radarr")
                    try:
                        conf = dict(cfg.conn(kind)); conf.update(b.get("values") or {})
                        if not b.get("url", "").startswith(("http://", "https://")):
                            raise Api(400, "Enter the address Sonarr/Radarr can reach Dimmarr at (http://...)")
                        res = A.connection(kind, conf).add_webhook(b.get("url"), cfg["apiKey"])
                    except Api:
                        raise
                    except Exception as e:
                        raise Api(502, friendly(e))
                    log.info("%s webhook %s", kind.title(), res)
                    return self.send(200, {"ok": True, "message": res})
                if parts[1:] == ["state"]:
                    return self.send(200, A.conn_state)
                raise Api(404, "Unknown connections endpoint")

            if r == "library":
                if parts[1:] == ["files"]:
                    folder = q("path", "")
                    if not A.in_library(folder):
                        raise Api(400, "Not inside a library folder")
                    return self.send(200, A.item_files(folder))
                return self.send(200, A.library(q("kind", "series")))

            if r == "poster" and len(parts) == 3:
                if parts[1] not in ("sonarr", "radarr"):
                    raise Api(404, "Not found")
                try:
                    return self.send(200, A.poster(parts[1], parts[2]), "image/jpeg", {"Cache-Control": "max-age=86400"})
                except Exception:
                    raise Api(404, "No poster")

            if r == "languages":
                return self.send(200, A.language_stats())

            if r == "filesystem" and method == "GET":        # folder picker (folders only, like Sonarr's)
                p = os.path.abspath(q("path") or "/")
                while not os.path.isdir(p) and p != os.path.dirname(p):
                    p = os.path.dirname(p)
                dirs, err = [], None
                try:
                    with os.scandir(p) as it:
                        for e in it:
                            try:
                                if e.is_dir() and not e.name.startswith((".", "@")) and e.name != "#recycle":
                                    dirs.append(e.name)
                            except OSError:
                                pass
                except OSError as e:
                    err = e.strerror
                dirs.sort(key=str.lower)
                parent = os.path.dirname(p) if p != os.path.dirname(p) else None
                return self.send(200, {"path": p, "parent": parent, "error": err,
                                       "dirs": [{"name": n, "path": os.path.join(p, n)} for n in dirs[:3000]]})

            if r == "command" and method == "POST":
                b = self.body()
                name = b.get("name", "").lower()
                output = b.get("output") or None
                if output not in (None,) + engine.OUTPUTS:
                    raise Api(400, "output must be " + ", ".join(engine.OUTPUTS))
                if name == "process":
                    paths = b.get("paths") or []
                    langs = b.get("languages") or None
                    n = sum(A.enqueue(p, "manual", 1, langs, bool(b.get("force", True)), output) for p in paths)
                    return self.send(200, {"queued": n})
                if name == "undo":
                    paths = b.get("paths") or []
                    langs = b.get("languages") or None
                    n = sum(A.enqueue(p, "undo", PRIO_UNDO, langs, False, "undo") for p in paths)
                    return self.send(200, {"queued": n})
                if name in ("massapply", "masspreview"):
                    langs = b.get("languages") or ["all"]
                    mode = b.get("mode", "missing")
                    if mode not in ("missing", "outdated", "all", "undo"):
                        raise Api(400, "mode must be missing, outdated, all or undo")
                    selection = (langs, b.get("scope"), mode, b.get("kinds"), output)
                    if name == "masspreview":
                        plan, _, token = A.mass_plan(*selection)
                        return self.send(200, {"count": len(plan), "previewToken": token})
                    if self.headers.get("X-Requested-With") == "Dimmarr" and not b.get("previewToken"):
                        raise Api(409, "Refresh the Mass Apply preview before queuing.")
                    try:
                        queued = A.mass_apply(*selection, preview_token=b.get("previewToken"))
                    except ValueError as e:
                        raise Api(409, str(e))
                    return self.send(200, {"queued": queued})
                if name == "scan":
                    A.run_task("Library Scan")
                    return self.send(200, {"ok": True})
                raise Api(400, "Unknown command")

            if r == "queue":
                if method == "GET":
                    return self.send(200, A.queue_view(int(q("limit", 500))))
                if method == "DELETE":
                    ids = [int(x) for x in (q("ids", "") or "").split(",") if x.strip().isdigit()]
                    A.db.remove_queued(ids)
                    log.info("Removed %d items from the queue", len(ids))
                    return self.send(200, {"ok": True})
                if parts[1:] == ["clear"]:
                    A.db.queue_clear(bulk_only=bool(self.body().get("bulkOnly", True)))
                    log.info("Queue cleared")
                    return self.send(200, {"ok": True})
                if parts[1:] in (["pause"], ["resume"]):
                    A.db.kv_set("bulkPaused", parts[1] == "pause")
                    log.info("Bulk work %s", "paused" if parts[1] == "pause" else "resumed")
                    A.wake.set()
                    return self.send(200, {"ok": True})
                raise Api(404, "Unknown queue endpoint")

            if r == "history":
                page, size = max(1, int(q("page", 1))), min(500, int(q("pageSize", 50)))
                total, rows = A.db.history(size, (page - 1) * size, q("event"), q("path"))
                titles = A.titles(r["path"] for r in rows)
                for r in rows:
                    r["title"] = titles.get(r["path"])
                return self.send(200, {"total": total, "page": page, "pageSize": size, "records": rows})

            if r == "preview":
                p = q("path", "")
                if not A.in_library(p):
                    raise Api(400, "Not inside a library folder")
                try:
                    return self.send(200, engine.preview(p, q("lang"), A.effective_settings(), A.db, A.config_dir))
                except engine.Skip as e:
                    raise Api(409, str(e))

            if r == "webhook" and method == "POST" and len(parts) == 2:
                kind = parts[1]
                b = self.body()
                if kind in ("sonarr", "radarr"):
                    ev = b.get("eventType", "")
                    if ev == "Test":
                        log.info("%s webhook test received", kind.title())
                        return self.send(200, {"ok": True})
                    conn = A.connection(kind)
                    if kind == "sonarr":             # its episode names may have changed
                        A._episodes.pop((b.get("series") or {}).get("id"), None)
                    if ev.endswith("Delete"):
                        gone, folders = conn.deleted_from_webhook(b)
                        log.info("%s webhook (%s): %d files, %d folders", kind.title(), ev, len(gone), len(folders))
                        if gone or folders:      # Sonarr/Radarr may still be deleting: look a little later
                            threading.Timer(60, A.forget_deleted, args=(gone, folders)).start()
                        return self.send(200, {"ok": True})
                    for old, new in conn.renames_from_webhook(b):
                        A.moved(old, new)
                    files = conn.files_from_webhook(b)
                    log.info("%s webhook (%s): %d files", kind.title(), ev, len(files))
                    n = sum(A.enqueue(f, kind, 1) for f in files)
                    return self.send(200, {"queued": n})
                if kind == "bazarr":
                    bc = cfg.conn("bazarr")
                    video = b.get("video") or q("video")
                    if not video:
                        raise Api(400, "video is required")
                    video = map_path(video, bc["pathMappings"])
                    log.info("Bazarr post-processing: %s", video)
                    return self.send(200, {"queued": int(A.enqueue(video, "bazarr", 1, None, True))})
                raise Api(404, "Unknown webhook")

            raise Api(404, "Unknown endpoint")

    return H


def serve(app):
    cfg = app.cfg
    host = "" if cfg["bindAddress"] in ("*", "") else cfg["bindAddress"]
    port = int(os.environ.get("DIMMARR_PORT") or cfg["port"])
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer.allow_reuse_address = True
    srv = ThreadingHTTPServer((host, port), make_handler(app))
    log.info("Web UI on http://%s:%d%s", host or "*", port, cfg["urlBase"])
    srv.serve_forever()
