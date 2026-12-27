"""Sonarr, Radarr, Bazarr and Plex over their HTTP APIs (API key / token), standard library only."""
import json, logging, os, re, ssl, time, urllib.error, urllib.parse, urllib.request
from xml.etree import ElementTree

from . import languages as L

log = logging.getLogger("dimmarr.connections")
UA = "Dimmarr"

def http(method, url, headers=None, params=None, body=None, timeout=20, raw=False, verify=True, text=None):
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, doseq=True)
    data = None
    h = {"User-Agent": UA, "Accept": "application/json"}
    h.update(headers or {})
    if body is not None:
        data = json.dumps(body).encode(); h["Content-Type"] = "application/json"
    elif text is not None:
        data = text.encode(); h["Content-Type"] = "text/plain; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    ctx = None
    if url.startswith("https") and not verify:
        ctx = ssl._create_unverified_context()      # explicitly allowed per connection (self-signed)
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
        b = r.read()
        return b if raw else (json.loads(b) if b.strip() else None)

def map_path(p, mappings, to_local=True):
    """remote (what the app sees) <-> local (what Dimmarr sees), longest prefix wins"""
    if not p:
        return p
    pairs = [(m["remote"], m["local"]) if to_local else (m["local"], m["remote"]) for m in mappings or []]
    for a, b in sorted(pairs, key=lambda x: -len(x[0])):
        a_ = a.rstrip("/")
        if p == a_ or p.startswith(a_ + "/"):
            return b.rstrip("/") + p[len(a_):]
    return p

def friendly(e):
    if isinstance(e, urllib.error.HTTPError):
        return {401: "Unauthorized - check the API key", 403: "Forbidden - check the API key",
                404: "Not found - check the URL"}.get(e.code, f"HTTP {e.code}")
    if isinstance(e, urllib.error.URLError):
        return f"Cannot connect: {e.reason}"
    return str(e)


class Arr:
    """Sonarr (v3 API) and Radarr (v3 API)"""
    def __init__(self, kind, conf):
        self.kind, self.c = kind, conf
        self.base = conf["url"].rstrip("/")

    def get(self, endpoint, **params):
        return http("GET", f"{self.base}/api/v3/{endpoint}", {"X-Api-Key": self.c["apiKey"]}, params,
                    verify=self.c.get("verifySsl", True))

    def test(self):
        s = self.get("system/status")
        app = s.get("appName", "").lower()
        if app and app != self.kind:
            raise RuntimeError(f"That is {s.get('appName')}, not {self.kind.title()}")
        return f"{s.get('appName', self.kind.title())} {s.get('version', '')}"

    def root_folders(self):
        return [map_path(r["path"].rstrip("/"), self.c["pathMappings"]) for r in self.get("rootfolder")]

    def items(self):
        """series / movies: [{id, title, year, path, poster}]"""
        data = self.get("series" if self.kind == "sonarr" else "movie")
        out = []
        for x in data:
            p = x.get("path")
            if not p:
                continue
            out.append({"id": x["id"], "title": x.get("title", ""), "sortTitle": x.get("sortTitle") or x.get("title", ""),
                        "year": x.get("year"), "path": map_path(p.rstrip("/"), self.c["pathMappings"]),
                        "status": x.get("status", ""), "network": x.get("network") or x.get("studio") or ""})
        return out

    def episodes(self, series_id):
        """{video path: "S01E02 · Episode Title"} for the files of one series (Sonarr)"""
        eps = {}
        for e in self.get("episode", seriesId=series_id):
            if e.get("episodeFileId"):
                eps.setdefault(e["episodeFileId"], []).append(e)
        out = {}
        for f in self.get("episodefile", seriesId=series_id):
            es = sorted(eps.get(f.get("id"), []), key=lambda e: (e.get("seasonNumber", 0), e.get("episodeNumber", 0)))
            if not es or not f.get("path"):
                continue
            num = f"S{es[0].get('seasonNumber', 0):02}E{es[0].get('episodeNumber', 0):02}" + \
                (f"-E{es[-1].get('episodeNumber', 0):02}" if len(es) > 1 else "")
            names = " / ".join(dict.fromkeys(e["title"] for e in es if e.get("title")))
            out[map_path(f["path"], self.c["pathMappings"])] = num + (f" · {names}" if names else "")
        return out

    def poster(self, item_id):
        return http("GET", f"{self.base}/api/v3/mediacover/{item_id}/poster-250.jpg", {"X-Api-Key": self.c["apiKey"]},
                    raw=True, timeout=30, verify=self.c.get("verifySsl", True))

    def webhook_events(self):
        """the events Dimmarr listens to: new/upgraded/renamed files, and deletions (to drop backups)"""
        if self.kind == "sonarr":
            return {"onDownload", "onUpgrade", "onRename", "onEpisodeFileDelete", "onSeriesDelete"}
        return {"onDownload", "onUpgrade", "onRename", "onMovieFileDelete", "onMovieDelete"}

    def webhook_installed(self, url_prefix):
        return next((n for n in self.get("notification") if any(
            f.get("name") == "url" and str(f.get("value", "")).split("?", 1)[0] == url_prefix for f in n.get("fields", []))), None)

    def add_webhook(self, dimmarr_url, api_key):
        url = f"{dimmarr_url.rstrip('/')}/api/v1/webhook/{self.kind}?apikey={api_key}"
        cur = self.webhook_installed(f"{dimmarr_url.rstrip('/')}/api/v1/webhook/{self.kind}")
        if cur:
            missing = [k for k in self.webhook_events() if k in cur and not cur[k]]
            field = next(f for f in cur["fields"] if f["name"] == "url")
            if not missing and field.get("value") == url:
                return "already installed"
            field["value"] = url
            for k in missing:
                cur[k] = True
            http("PUT", f"{self.base}/api/v3/notification/{cur['id']}", {"X-Api-Key": self.c["apiKey"]}, body=cur,
                 verify=self.c.get("verifySsl", True))
            return "updated"
        schema = next(s for s in self.get("notification/schema") if s["implementation"] == "Webhook")
        for f in schema["fields"]:
            if f["name"] == "url":
                f["value"] = url
            elif f["name"] == "method":
                f["value"] = 1          # POST
        body = dict(schema, name="Dimmarr", tags=[])
        for k in list(body):
            if k.startswith("on") and isinstance(body[k], bool):
                body[k] = k in self.webhook_events()
        http("POST", f"{self.base}/api/v3/notification", {"X-Api-Key": self.c["apiKey"]}, body=body,
             verify=self.c.get("verifySsl", True))
        return "installed"

    def deleted_from_webhook(self, payload):
        """(files, folders) a Sonarr/Radarr delete event removed; upgrades are handled as downloads"""
        ev = payload.get("eventType", "")
        files, folders = [], []
        if ev in ("EpisodeFileDelete", "MovieFileDelete"):
            if payload.get("deleteReason", "").lower() == "upgrade":
                return [], []
            f = payload.get("episodeFile") or payload.get("movieFile") or {}
            base = (payload.get("series") or {}).get("path") or (payload.get("movie") or {}).get("folderPath", "")
            p = f.get("path") or (os.path.join(base, f["relativePath"]) if f.get("relativePath") and base else None)
            if p:
                files.append(p)
        elif ev in ("SeriesDelete", "MovieDelete"):
            d = (payload.get("series") or {}).get("path") or (payload.get("movie") or {}).get("folderPath")
            if d:
                folders.append(d)
        m = self.c["pathMappings"]
        return [map_path(p, m) for p in files], [map_path(p, m) for p in folders]

    def renames_from_webhook(self, payload):
        """[(old, new)] video paths of a Rename event"""
        out = []
        for f in payload.get("renamedEpisodeFiles") or payload.get("renamedMovieFiles") or []:
            if f.get("previousPath") and f.get("path"):
                out.append((map_path(f["previousPath"], self.c["pathMappings"]), map_path(f["path"], self.c["pathMappings"])))
        return out

    def files_from_webhook(self, payload):
        """video paths in a Sonarr/Radarr webhook payload (Download/Upgrade/Rename)"""
        out = []
        if self.kind == "sonarr":
            series = payload.get("series", {})
            for f in payload.get("episodeFiles") or ([payload["episodeFile"]] if payload.get("episodeFile") else []):
                p = f.get("path") or (os.path.join(series.get("path", ""), f["relativePath"]) if f.get("relativePath") else None)
                if p:
                    out.append(p)
            for f in payload.get("renamedEpisodeFiles", []):
                if f.get("path"):
                    out.append(f["path"])
        else:
            movie = payload.get("movie", {})
            f = payload.get("movieFile") or {}
            p = f.get("path") or (os.path.join(movie.get("folderPath", ""), f["relativePath"]) if f.get("relativePath") else None)
            if p:
                out.append(p)
            for f in payload.get("renamedMovieFiles", []):
                if f.get("path"):
                    out.append(f["path"])
        return [map_path(p, self.c["pathMappings"]) for p in out]


class Bazarr:
    def __init__(self, conf):
        self.c = conf
        self.base = conf["url"].rstrip("/")

    def get(self, endpoint, **params):
        return http("GET", f"{self.base}/api/{endpoint}", {"X-API-KEY": self.c["apiKey"]}, params,
                    verify=self.c.get("verifySsl", True))

    def test(self):
        d = self.get("system/status")["data"]
        return f"Bazarr {d.get('bazarr_version', '')}"

    def recent(self, length=50, feeds=("episodes", "movies")):
        """newest subtitle events: [{key, video, subtitle, lang, ts, description}]"""
        out = []
        for kind in feeds:
            data = self.get(f"{kind}/history", start=0, length=length)["data"]
            for h in data:
                sub = h.get("subtitles_path")
                if not sub:
                    continue
                key = f"{kind}|{h.get('sonarrEpisodeId') or h.get('radarrId')}|{sub}|{h.get('parsed_timestamp')}|{h.get('action')}"
                out.append({"key": key, "kind": kind, "id": h.get("sonarrEpisodeId") or h.get("radarrId"),
                            "subtitle": map_path(sub, self.c["pathMappings"]),
                            "lang": L.normalize((h.get("language") or {}).get("code2")),
                            "description": h.get("description", "")})
        return out

    def subtitle_folders(self):
        """where Bazarr saves subtitles: (mode, [folders as Dimmarr sees them])
        current = next to the video, relative = a folder name inside the video's folder, absolute = one path"""
        g = self.get("system/settings").get("general", {})
        mode, custom = g.get("subfolder") or "current", (g.get("subfolder_custom") or "").strip()
        if mode == "relative" and custom:
            return mode, [custom.strip("/")]
        if mode == "absolute" and custom:
            return mode, [map_path(custom.rstrip("/"), self.c["pathMappings"])]
        return "current", []

    def video_for(self, ev):
        """the video file a history event belongs to (works for any Bazarr subtitle folder setting)"""
        try:
            if ev["kind"] == "episodes":
                d = self.get("episodes", **{"episodeid[]": ev["id"]})["data"]
            else:
                d = self.get("movies", **{"radarrid[]": ev["id"]})["data"]
            if d and d[0].get("path"):
                return map_path(d[0]["path"], self.c["pathMappings"])
        except Exception as e:
            log.debug("bazarr lookup: %s", e)
        return None


class MediaServer:
    """Jellyfin and Emby (they share this part of their API): tell the server about a changed file, see what is
    being played, see whether it is busy"""
    def __init__(self, kind, conf):
        self.kind, self.c = kind, conf
        self.base = conf["url"].rstrip("/") + ("/emby" if kind == "emby" and not conf["url"].rstrip("/").endswith("/emby") else "")

    def req(self, method, endpoint, body=None, **params):
        key = self.c["apiKey"]
        return http(method, f"{self.base}/{endpoint}", {"X-Emby-Token": key, "Authorization": f'MediaBrowser Token="{key}"'},
                    params, body, verify=self.c.get("verifySsl", True), raw=method != "GET")

    def test(self):
        s = self.req("GET", "System/Info")
        return f"{'Emby' if self.kind == 'emby' else 'Jellyfin'} {s.get('Version', '')} ({s.get('ServerName', '')})"

    def refresh(self, local):
        """Emby finds the item by its path and refreshes it at once. Jellyfin has no search by path; it is told
        that the file changed and looks at it about a minute later (its own delay for file changes)."""
        path = map_path(local, self.c["pathMappings"], to_local=False)
        if self.kind == "emby":
            items = (self.req("GET", "Items", Path=path, Recursive="true") or {}).get("Items") or []
            if items:
                self.req("POST", f"Items/{items[0]['Id']}/Refresh", Recursive="true", MetadataRefreshMode="Default",
                         ImageRefreshMode="Default", ReplaceAllMetadata="false", ReplaceAllImages="false")
                return "refreshed"
        self.req("POST", "Library/Media/Updated", {"Updates": [{"Path": path, "UpdateType": "Modified"}]})
        return "told"

    def playing(self):
        out = set()
        for s in self.req("GET", "Sessions") or []:
            p = (s.get("NowPlayingItem") or {}).get("Path")
            if p:
                out.add(map_path(p, self.c["pathMappings"]))
        return out

    def busy(self):
        """is the server scanning or analysing (any of its scheduled tasks running)?"""
        return any(t.get("State") == "Running" for t in self.req("GET", "ScheduledTasks", isHidden="false") or [])


class Notifier:
    """messages to Discord, ntfy or any address that takes JSON"""
    def __init__(self, conf):
        self.c = conf

    def send(self, title, message):
        url, kind = self.c["url"].strip(), self.c.get("service", "discord")
        verify = self.c.get("verifySsl", True)
        if kind == "discord":
            http("POST", url, body={"content": f"**{title}**\n{message}"[:1990]}, raw=True, verify=verify)
        elif kind == "ntfy":
            http("POST", url, text=f"{title}\n{message}", raw=True, verify=verify)
        else:
            http("POST", url, body={"app": "Dimmarr", "title": title, "message": message}, raw=True, verify=verify)

    def test(self):
        self.send("Dimmarr", "This is a test. Notifications work.")
        return "Test message sent"


class Plex:
    def __init__(self, conf):
        self.c = conf
        self.base = conf["url"].rstrip("/")
        self._sections = (0, [])
        self._users = (0, {})

    def req(self, method, endpoint, token=None, **params):
        b = http(method, f"{self.base}{endpoint}", {"X-Plex-Token": token or self.c["token"], "Accept": "application/xml"},
                 params, raw=True, verify=self.c.get("verifySsl", True))
        return ElementTree.fromstring(b) if b and b.strip() else None

    def user_tokens(self):
        """{name: token} of the people this server is shared with (family and friends). Plex keeps every
        account's own subtitle choice, and a choice can only be changed with that account's token. The list
        comes from plex.tv, where the owner's token is allowed to read it."""
        if time.time() - self._users[0] > 3600:
            users = {}
            mid = self.req("GET", "/identity").get("machineIdentifier")
            b = http("GET", f"https://plex.tv/api/servers/{mid}/shared_servers",
                     {"X-Plex-Token": self.c["token"], "Accept": "application/xml"}, raw=True)
            for s in ElementTree.fromstring(b).findall("SharedServer"):
                if s.get("accessToken") and s.get("pending") != "1":
                    users[s.get("username") or s.get("userID") or "?"] = s.get("accessToken")
            self._users = (time.time(), users)
        return self._users[1]

    def test(self):
        x = self.req("GET", "/identity")
        y = self.req("GET", "/")
        return f"Plex Media Server {x.get('version', '')} ({y.get('friendlyName', '')})"

    def sections(self):
        if time.time() - self._sections[0] > 300:
            out = []
            for d in self.req("GET", "/library/sections").findall("Directory"):
                for loc in d.findall("Location"):
                    out.append({"key": d.get("key"), "type": d.get("type"), "path": loc.get("path").rstrip("/")})
            self._sections = (time.time(), out)
        return self._sections[1]

    def plex_path(self, local):
        return map_path(local, self.c["pathMappings"], to_local=False)

    def section_for(self, plex_path):
        for s in self.sections():
            if plex_path.startswith(s["path"] + "/"):
                return s
        return None

    def item(self, local, token=None):
        """(ratingKey, part id, [subtitle streams]) for a local file, or None; token: as another account sees it"""
        pp = self.plex_path(local)
        sec = self.section_for(pp)
        if not sec:
            return None
        t = {"show": 4, "movie": 1}.get(sec["type"])
        if not t:
            return None
        x = self.req("GET", f"/library/sections/{sec['key']}/all", token, type=t, file=pp)
        # a comma in the name means "or" to Plex, escaped or not: the answer can hold other videos too
        v = next((v for v in x.findall("Video") if any(part.get("file") == pp for part in v.iter("Part"))), None) \
            if x is not None else None
        if v is None:
            return None
        meta = self.req("GET", f"/library/metadata/{v.get('ratingKey')}", token)
        for part in meta.iter("Part"):
            if part.get("file") == pp:
                subs = [s.attrib for s in part.findall("Stream") if s.get("streamType") == "3"]
                return v.get("ratingKey"), part.get("id"), subs
        return None

    def refresh(self, local):
        pp = self.plex_path(local)
        sec = self.section_for(pp)
        if sec:
            self.req("GET", f"/library/sections/{sec['key']}/refresh", path=os.path.dirname(pp))

    def analyze(self, key):
        """have Plex read the tracks of this video again"""
        self.req("PUT", f"/library/metadata/{key}/analyze")

    @staticmethod
    def lists_tracks(subs, tracks, langs):
        """does Plex's list of subtitles match the file? tracks: the ones in the video (engine.embedded). Only the
        languages Dimmarr worked on are compared, and only Dimmarr's own tracks by title and kind."""
        listed = {s["index"]: s for s in subs if s.get("index") and not s.get("key") and not s.get("file")
                  and (L.normalize(s.get("languageCode")) or "und") in langs}
        want = {str(x["index"]): x for x in tracks if (x["lang"] or "und") in langs}
        def same(s, x):
            return (s.get("title") or "") == x["title"] and (s.get("forced") == "1") == x["forced"] and \
                (s.get("hearingImpaired") == "1") == x["hi"]
        return listed.keys() == want.keys() and all(same(listed[i], x) for i, x in want.items() if x["ours"])

    def restore_choice(self, local, chosen, ours, dimmed, token=None, later=False):
        """after Plex read a video's tracks again: a choice stays with its place in the list, where another language
        can be now. Go back to the language that was chosen. chosen: the stream as it was listed before; ours: the
        indexes of Dimmarr's tracks; dimmed: whether this account gets the dimmed one; later: not right after it,
        so the viewer may have made a new choice meanwhile. Returns True when the choice was changed."""
        lang = L.normalize(chosen.get("languageCode"))
        if not lang or (chosen.get("index") in ours and not chosen.get("key")):
            return False                   # the dimmed one, which only went by another name
        it = self.item(local, token)
        if not it:
            return False
        now = next((s for s in it[2] if s.get("selected") == "1"), {})
        if L.normalize(now.get("languageCode")) == lang or (later and now.get("id") != chosen.get("id")):
            return False
        same = [s for s in it[2] if L.normalize(s.get("languageCode")) == lang]
        if not same:
            return False
        def differs(s):
            return (s.get("forced") != chosen.get("forced"), (not s.get("key") and s.get("index") in ours) != dimmed,
                    (s.get("title") or "") != (chosen.get("title") or ""),
                    s.get("hearingImpaired") != chosen.get("hearingImpaired"))
        self.req("PUT", f"/library/parts/{it[1]}", token, subtitleStreamID=min(same, key=differs).get("id"))
        return True

    def selection(self, local, token=None):
        it = self.item(local, token)
        if not it:
            return None, None
        sel = next((s for s in it[2] if s.get("selected") == "1"), None)
        return (L.normalize(sel.get("languageCode")) if sel else ""), it[2]

    def selected_language(self, local, token=None):
        return self.selection(local, token)[0]

    @staticmethod
    def stream_matches(s, t):
        """t: {"file": basename} external file, {"index": n} / {"title": t} embedded track, {"any": True} any normal one"""
        if "file" in t:
            return os.path.basename(s.get("file") or "") == t["file"]
        if "index" in t:
            return not s.get("file") and s.get("index") == str(t["index"])
        if "title" in t:
            return not s.get("file") and s.get("title") == t["title"]
        return s.get("forced") != "1"

    def select_dimmed(self, local, targets, mode, prev_lang, preferred, attempts=12, wait=10, token=None,
                      before=None, is_dimmed=None):
        """after a refresh: point an account's subtitle choice at the dimmed track (targets: lang -> match);
        token: another account's (default: the owner's)"""
        previous = {s.get("id") for s in before or ()}
        initial = next((s.get("id") for s in before or () if s.get("selected") == "1"), None)
        for _ in range(attempts):
            time.sleep(wait)
            it = self.item(local, token)
            if not it:
                continue
            _, part, subs = it
            selected = next((s for s in subs if s.get("selected") == "1"), None)
            if selected and prev_lang and L.normalize(selected.get("languageCode")) != prev_lang:
                return None
            if before is not None and (selected or {}).get("id") != initial:
                # A viewer made a new choice while the server was indexing.
                if selected or any(s.get("id") == initial for s in subs):
                    return None
            dimmed = {}
            for s in subs:                 # last wins (Dimmarr's tracks are appended)
                l = L.normalize(s.get("languageCode"))
                if l not in targets or not self.stream_matches(s, targets[l]):
                    continue
                if targets[l].get("any"):
                    if self.is_download(s) or (is_dimmed and is_dimmed(s) is not False):
                        continue
                    if not is_dimmed and s.get("title") == "Dimmed":
                        continue
                dimmed[l] = s
            for l, t in targets.items():   # Plex versions that do not list the file of an external subtitle:
                if l not in dimmed and t.get("new") and before is not None:
                    ext = [s for s in subs if L.normalize(s.get("languageCode")) == l and s.get("key")
                           and s.get("id") and s.get("id") not in previous and not self.is_download(s)
                           and not s.get("file") and s.get("forced") != "1"]
                    if len(ext) == 1:
                        dimmed[l] = ext[0]
            if not dimmed or (prev_lang in targets and prev_lang not in dimmed):
                continue
            target = None
            if prev_lang and prev_lang in dimmed:
                target = prev_lang
            elif mode == "auto" and not prev_lang:
                target = next((l for l in preferred if l in dimmed), None) or \
                    (next(iter(dimmed)) if len(dimmed) == 1 else None)
            if not target:
                return None
            s = dimmed[target]
            if s.get("selected") != "1":
                self.req("PUT", f"/library/parts/{part}", token, subtitleStreamID=s.get("id"), allParts=1)
            return target
        return None

    def keep_original(self, local, is_dimmed, token, new=(), attempts=1, wait=10):
        """for another account: where its selected subtitle is a dimmed one, select the original in that language.
        is_dimmed(stream) -> True, False, or None when Plex does not say enough to tell. Returns the language
        that was moved back, else None. new: languages that were dimmed a moment ago; waits (attempts) until
        Plex lists a dimmed subtitle for each of them."""
        for n in range(attempts):
            if n:
                time.sleep(wait)
            it = self.item(local, token)
            if not it:
                return None                # an account that cannot see this library
            _, part, subs = it
            there = {L.normalize(s.get("languageCode")) for s in subs if is_dimmed(s)}
            if not set(new) <= there:
                continue                   # Plex has not read the new subtitle yet
            sel = next((s for s in subs if s.get("selected") == "1"), None)
            lang = L.normalize(sel.get("languageCode")) if sel else None
            if not lang or not is_dimmed(sel):
                return None                # subtitles off (never turned on for anyone), or not on a dimmed one
            same = [s for s in subs if L.normalize(s.get("languageCode")) == lang and s.get("forced") != "1"]
            if any(is_dimmed(s) is None for s in same):
                return None                # cannot tell the two apart: better left alone
            orig = [s for s in same if not is_dimmed(s)]
            if not orig:
                return None                # no original to go back to (it was overwritten)
            best = min(orig, key=lambda s: s.get("hearingImpaired") == "1")
            self.req("PUT", f"/library/parts/{part}", token, subtitleStreamID=best.get("id"))    # this file only
            return lang
        return None

    def videos(self):
        """the ratingKeys of every movie and episode"""
        keys, done = [], set()
        for s in self.sections():
            t = {"show": 4, "movie": 1}.get(s["type"])
            if t and s["key"] not in done:
                done.add(s["key"])
                x = self.req("GET", f"/library/sections/{s['key']}/all", type=t)
                keys += [v.get("ratingKey") for v in x.findall("Video")] if x is not None else []
        return keys

    def playing_videos(self):
        """the ratingKeys of what is being watched right now"""
        x = self.req("GET", "/status/sessions")
        return [v.get("ratingKey") for v in x.findall("Video")] if x is not None else []

    @staticmethod
    def is_download(s):
        """a subtitle Plex found itself (OpenSubtitles, from Plex Web or the player): it is kept in Plex's own
        folder, not next to the video, so nothing but Plex can read it. A subtitle file next to the video names
        its file, a track in the video its index; a download names the place it came from."""
        return s.get("streamType", "3") == "3" and bool(s.get("key")) and not s.get("file") and \
            not s.get("index") and bool(s.get("providerTitle") or s.get("sourceKey"))

    def downloads(self, keys, batch=100):
        """[(ratingKey, Plex's path of the video, the downloaded subtitle stream)] for these ratingKeys"""
        out, keys = [], [k for k in keys if k]
        for i in range(0, len(keys), batch):
            x = self.req("GET", "/library/metadata/" + ",".join(keys[i:i + batch]))
            for v in x.findall("Video") if x is not None else ():
                for part in v.iter("Part"):
                    out += [(v.get("ratingKey"), part.get("file"), s.attrib)
                            for s in part.findall("Stream") if self.is_download(s.attrib)]
        return out

    def fetch(self, key, limit=20 << 20):
        b = http("GET", f"{self.base}{key}", {"X-Plex-Token": self.c["token"]}, raw=True,
                 verify=self.c.get("verifySsl", True), timeout=60)
        if not b or len(b) > limit:
            raise RuntimeError(f"Plex sent {len(b or b'')} bytes for {key}")
        return b

    def busy(self):
        x = self.req("GET", "/activities")
        return any(a.get("type", "").startswith(("media.", "library.")) for a in x.findall("Activity"))

    def playing(self):
        x = self.req("GET", "/status/sessions")
        return {map_path(p.get("file"), self.c["pathMappings"]) for p in x.iter("Part") if p.get("file")}
