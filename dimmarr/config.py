"""Settings: one JSON file (<config>/config.json). The schema below drives both validation and the
Settings pages of the web UI, so a new option only has to be added here."""
import copy, hashlib, json, os, re, secrets, threading

from . import languages as L

CONFIG_DIR = os.environ.get("DIMMARR_CONFIG", "/config")

def S(key, type, label, default, advanced=False, **kw):
    return dict(key=key, type=type, label=label, default=default, help="", advanced=advanced, **kw)

# what every setting means is written in docs.py (a short line under the field and the "?" tooltip)
SECTIONS = [
    {"id": "media", "title": "Media Management", "fields": [
        S("rootFolders", "folders", "Library Folders", []),
        S("subtitleFolders", "tags", "Subtitle Folders", ["Subs", "Subtitles"]),
        S("scanInterval", "number", "Library Scan Interval", 360, min=0, max=1440, unit="min"),
        S("autoProcessNew", "bool", "Dim New Subtitles Found by a Scan", True),
        S("settleSeconds", "number", "Wait After a File Changes", 300, advanced=True, min=0, max=3600, unit="s"),
    ]},
    {"id": "subtitles", "title": "Subtitles", "fields": [
        S("preferredLanguages", "languages", "Preferred Languages", ["en"]),
        S("languageMode", "select", "Languages to Dim", "all",
          options=[["all", "All languages"], ["preferred", "Only my preferred languages"]]),
        S("sources", "select", "Which Original to Use", "external_first",
          options=[["external_first", "The subtitle file, else the track inside the video"],
                   ["embedded_first", "The track inside the video, else the subtitle file"],
                   ["external_only", "Subtitle files only"], ["embedded_only", "Tracks inside the video only"]]),
        S("skipForced", "bool", "Skip Forced Subtitles", True),
        S("preferNonHI", "bool", "Prefer Regular over SDH", True),
        S("includeUndetermined", "bool", "Dim Tracks Without a Language", False, advanced=True),
        S("pictureSubtitles", "bool", "Dim Picture Subtitles (PGS)", False, experimental=True),
        S("outputMode", "select", "Output for New Downloads", "external",
          options=[["external", "External file (next to the video)"], ["overwrite", "Overwrite original (with backup)"],
                   ["embedded", "Embedded track (inside the MKV)"]]),
        S("massOutputMode", "select", "Output for Mass Apply", "external",
          options=[["external", "External file (next to the video)"], ["overwrite", "Overwrite original (with backup)"],
                   ["embedded", "Embedded track (inside the MKV)"]]),
        S("outputFormat", "select", "Subtitle Format", "srt",
          options=[["srt", "SRT (your player decides size and font)"], ["ass", "ASS (Dimmarr sets the style)"], ["vtt", "WebVTT"]]),
        S("trackTitle", "text", "Track Title", "Dimmed"),
        S("externalSuffix", "text", "External File Tag", "dimmed"),
        S("defaultTrack", "select", "Default Track", "inherit",
          options=[["inherit", "The dimmed version of the current default"],
                   ["preferred", "The dimmed track in my first preferred language"], ["none", "Don't change"]]),
        S("originalHandling", "select", "Embedded Track: the Original", "keep",
          options=[["keep", "Keep it inside the video"], ["extract", "Move it to a file next to the video"]]),
        S("overwriteEmbedded", "select", "Overwrite: Embedded Originals", "external",
          options=[["external", "Write an external file (video untouched)"],
                   ["replace", "Replace the track inside the video"]]),
        S("legacyTitles", "tags", "Old Track Titles", [], advanced=True),
        S("minCues", "number", "Minimum Lines", 5, advanced=True, min=1),
        S("encodings", "tags", "Text Encodings", ["utf-8-sig"], advanced=True),
    ]},
    {"id": "dimming", "title": "Dimming", "fields": [
        S("darkNits", "number", "Dark Scene", 0.15, min=0.01, max=100, step=0.01, unit="nits"),
        S("brightNits", "number", "Bright Scene", 8.0, min=0.1, max=1000, step=0.1, unit="nits"),
        S("darkColor", "color", "Darkest Color", "#484848", mono=True),
        S("brightColor", "color", "Brightest Color", "#FFFFFF", mono=True),
        S("curve", "select", "Curve", "log",
          options=[["log", "Logarithmic (how eyes see brightness)"], ["linear", "Linear"], ["gamma", "Gamma"]]),
        S("gamma", "number", "Gamma", 1.0, showIf={"curve": "gamma"}, min=0.2, max=5, step=0.1, advanced=True),
        S("bold", "bool", "Bold", True),
        S("keepItalics", "bool", "Keep Italics", True),
        S("stripColors", "bool", "Remove Original Colors", True),
        S("smoothStep", "number", "Flicker Limit", 40, min=0, max=255),
        S("smoothGap", "number", "Flicker Gap", 1.0, min=0, max=10, step=0.1, unit="s", advanced=True),
        S("timingTolerance", "number", "Timing Tolerance", 0.0, min=0, max=3, step=0.1, unit="s", advanced=True),
        S("assFont", "text", "Font", "Arial", showIf={"outputFormat": "ass"}),
        S("assSize", "number", "Font Size", 64, showIf={"outputFormat": "ass"}, min=10, max=200),
        S("assOutline", "number", "Outline", 2.5, showIf={"outputFormat": "ass"}, min=0, max=10, step=0.5),
        S("assShadow", "number", "Shadow", 1.0, showIf={"outputFormat": "ass"}, min=0, max=10, step=0.5),
        S("assMarginV", "number", "Bottom Margin", 50, showIf={"outputFormat": "ass"}, min=0, max=500),
    ]},
    {"id": "processing", "title": "Processing", "fields": [
        S("gpu", "select", "Hardware Decoding", "auto",
          options=[["auto", "Automatic"], ["nvidia", "NVIDIA"], ["vaapi", "VAAPI (Intel / AMD, experimental)"],
                   ["cpu", "CPU only"]]),
        S("vaapiDevice", "text", "VAAPI Device", "/dev/dri/renderD128", showIf={"gpu": "vaapi"}, advanced=True,
          experimental=True),
        S("decoders", "number", "Parallel Decoders", 2, min=1, max=8),
        S("measureMode", "select", "Measuring", "auto",
          options=[["auto", "Automatic"], ["full", "Thorough"], ["balanced", "Balanced"], ["quick", "Quick"]]),
        S("workers", "number", "Bulk Workers", 1, min=1, max=8),
        S("lowPriority", "bool", "Low Priority Bulk Work", True),
        S("waitForPlex", "bool", "Wait for the Media Server", True),
        S("waitMax", "number", "Longest Wait", 30, min=1, max=240, unit="min", advanced=True,
          showIf={"waitForPlex": True}),
        S("activeHours", "bool", "Bulk Work Only at Certain Hours", False),
        S("activeFrom", "time", "From", "01:00", showIf={"activeHours": True}),
        S("activeTo", "time", "To", "08:00", showIf={"activeHours": True}),
        S("pauseWhilePlaying", "bool", "Pause Bulk Work While Someone Is Watching", False),
        S("order", "select", "Bulk Order", "newest", options=[["newest", "Newest files first"],
          ["oldest", "Oldest files first"], ["name", "By name"]]),
        S("sampleFps", "number", "Samples per Second", 4, min=1, max=12, advanced=True),
        S("sampleWidth", "number", "Sample Width", 480, min=160, max=1920, unit="px", advanced=True),
    ]},
    {"id": "general", "title": "General", "fields": [
        S("bindAddress", "text", "Bind Address", "*", advanced=True),
        S("port", "number", "Port", 7979, min=1, max=65535),
        S("urlBase", "text", "URL Base", "", advanced=True),
        S("authMethod", "select", "Authentication", "none",
          options=[["none", "None"], ["forms", "Login page"]]),
        S("authRequired", "select", "Authentication Required", "enabled", showIf={"authMethod": "forms"},
          options=[["enabled", "For everyone"], ["local", "Not for devices on my home network"]]),
        S("username", "text", "Username", "", showIf={"authMethod": "forms"}),
        S("password", "password", "Password", "", showIf={"authMethod": "forms"}),
        S("apiKey", "apikey", "API Key", ""),
        S("logLevel", "select", "Log Level", "info",
          options=[["debug", "Debug"], ["info", "Info"], ["warning", "Warning"], ["error", "Error"]]),
        S("logRetention", "number", "Keep Log Files", 7, min=1, max=90, unit="days", advanced=True),
        S("historyRetention", "number", "Keep History", 90, min=7, max=3650, unit="days", advanced=True),
        S("updateCheck", "bool", "Check for Updates", True),
        S("githubRepo", "text", "Update Repository", "barisahmet/dimmarr", advanced=True),
    ]},
    {"id": "ui", "title": "UI", "fields": [
        S("theme", "select", "Theme", "auto", options=[["auto", "Same as my device"], ["dark", "Dark"], ["light", "Light"]]),
        S("libraryView", "select", "Library View", "posters", options=[["posters", "Posters"], ["table", "Table"]]),
        S("showAdvanced", "bool", "Show Advanced Settings", False),
    ]},
]

def _connection(url, key_field, *extra):
    return [S("enabled", "bool", "Enable", False), S("url", "text", "URL", url), key_field, *extra,
            S("pathMappings", "mappings", "Path Mappings", []),
            S("verifySsl", "bool", "Verify HTTPS Certificate", True)]

NOTIFY_EVENTS = [["failed", "A file could not be dimmed"], ["health", "A connection stops or starts working"],
                 ["update", "A new version of Dimmarr is out"]]

CONNECTIONS = {
    "notify": {"title": "Notifications", "fields": [
        S("enabled", "bool", "Enable", False),
        S("service", "select", "Service", "discord",
          options=[["discord", "Discord"], ["ntfy", "ntfy"], ["webhook", "Other (JSON webhook)"]]),
        S("url", "text", "Address", ""),
        S("onFailed", "bool", NOTIFY_EVENTS[0][1], True),
        S("onHealth", "bool", NOTIFY_EVENTS[1][1], True),
        S("onUpdate", "bool", NOTIFY_EVENTS[2][1], True),
        S("verifySsl", "bool", "Verify HTTPS Certificate", True)]},
    "sonarr": {"title": "Sonarr", "fields": _connection("http://localhost:8989", S("apiKey", "text", "API Key", ""))},
    "radarr": {"title": "Radarr", "fields": _connection("http://localhost:7878", S("apiKey", "text", "API Key", ""))},
    "bazarr": {"title": "Bazarr", "fields": _connection(
        "http://localhost:6767", S("apiKey", "text", "API Key", ""),
        S("pollSeconds", "number", "Check Every", 60, min=10, max=3600, unit="s"))},
    "jellyfin": {"title": "Jellyfin", "fields": _connection(
        "http://localhost:8096", S("apiKey", "text", "API Key", ""), S("refresh", "bool", "Refresh Jellyfin", True))},
    "emby": {"title": "Emby", "fields": _connection(
        "http://localhost:8096", S("apiKey", "text", "API Key", ""), S("refresh", "bool", "Refresh Emby", True))},
    "plex": {"title": "Plex", "fields": _connection(
        "http://localhost:32400", S("token", "text", "Token", ""),
        S("refresh", "bool", "Refresh Plex", True),
        S("downloads", "bool", "Dim Subtitles Downloaded in Plex", True),
        S("select", "select", "Select the Dimmed Subtitle", "auto",
          options=[["auto", "Automatically"], ["same_language", "Only if I had that language selected"],
                   ["never", "Never"]]),
        S("others", "select", "People I Share With", "leave",
          options=[["leave", "Leave their subtitle choice alone"], ["original", "Keep them on the original subtitle"],
                   ["dimmed", "Switch them to the dimmed subtitle too"]], experimental=True))},
}

STYLE_KEYS = ["darkNits", "brightNits", "darkColor", "brightColor", "curve", "gamma", "bold", "keepItalics",
              "stripColors", "smoothStep", "smoothGap", "timingTolerance", "outputFormat", "assFont", "assSize", "assOutline",
              "assShadow", "assMarginV", "sampleFps", "sampleWidth"]

from . import docs as _docs
_docs.apply(SECTIONS, CONNECTIONS)       # help texts live in docs.py (short line + "?" tooltip)

def defaults():
    d = {f["key"]: copy.deepcopy(f["default"]) for s in SECTIONS for f in s["fields"]}
    d["connections"] = {k: {f["key"]: copy.deepcopy(f["default"]) for f in c["fields"]} for k, c in CONNECTIONS.items()}
    d["passwordHash"] = ""
    d["sessionSecret"] = ""
    return d

def _fields():
    return {f["key"]: f for s in SECTIONS for f in s["fields"]}

def coerce(field, value):
    t = field["type"]
    if t == "bool":
        if isinstance(value, str):
            return value.lower() in ("1", "true", "yes", "on")
        return bool(value)
    if t == "number":
        v = float(value)
        if "min" in field: v = max(field["min"], v)
        if "max" in field: v = min(field["max"], v)
        return int(v) if float(field["default"]).is_integer() and "step" not in field else v
    if t == "select":
        opts = [o[0] for o in field["options"]]
        if value not in opts:
            raise ValueError(f"{field['label']}: must be one of {opts}")
        return value
    if t in ("tags", "languages"):
        if isinstance(value, str):
            value = [x.strip() for x in value.split(",")]
        return [str(x).strip() for x in value if str(x).strip()]
    if t == "color":
        v = str(value).strip().upper()
        if not (len(v) == 7 and v[0] == "#" and all(c in "0123456789ABCDEF" for c in v[1:])):
            raise ValueError(f"{field['label']}: use #RRGGBB")
        if field.get("mono"):              # a gray: dimming changes how bright a line is, not its color
            v = "#" + max(v[1:3], v[3:5], v[5:7]) * 3
        return v
    if t == "time":
        h, m = str(value).split(":")
        if not (0 <= int(h) < 24 and 0 <= int(m) < 60):
            raise ValueError(f"{field['label']}: use HH:MM")
        return f"{int(h):02}:{int(m):02}"
    if t == "folders":
        out = []
        for x in value or []:
            p = str(x.get("path", "")).rstrip("/")
            if p:
                out.append({"path": p, "type": "movies" if x.get("type") == "movies" else "series"})
        return out
    if t == "mappings":
        return [{"remote": str(x.get("remote", "")).strip(), "local": str(x.get("local", "")).strip()}
                for x in value or [] if str(x.get("remote", "")).strip() and str(x.get("local", "")).strip()]
    return "" if value is None else str(value)


class Config:
    def __init__(self, path=None):
        self.path = path or os.path.join(CONFIG_DIR, "config.json")
        self.lock = threading.RLock()
        self.data = defaults()
        self.listeners = []
        changed = False
        if os.path.exists(self.path):
            with open(self.path, encoding="utf-8") as f:
                saved = json.load(f)
            for k, v in saved.items():
                if k not in self.data:              # a setting from an older version that no longer exists
                    changed = True
                elif k == "connections":
                    for ck, cv in v.items():
                        if ck in self.data["connections"]:
                            if ck == "plex" and "allUsers" in cv:    # the on/off switch of 0.2 and 0.3
                                if cv.pop("allUsers") and "others" not in cv:
                                    cv["others"] = "dimmed"
                                changed = True
                            self.data["connections"][ck].update(cv)
                else:
                    self.data[k] = v
        for f in _fields().values():        # a color with a tint, saved before 0.3.1, becomes its gray
            if f.get("mono") and coerce(f, self.data[f["key"]]) != self.data[f["key"]]:
                self.data[f["key"]] = coerce(f, self.data[f["key"]]); changed = True
        if not self.data.get("apiKey"):
            self.data["apiKey"] = secrets.token_hex(16); changed = True
        if not self.data.get("sessionSecret"):
            self.data["sessionSecret"] = secrets.token_hex(32); changed = True
        if changed or not os.path.exists(self.path):
            self.save()

    def __getitem__(self, k):
        with self.lock:
            return self.data[k]

    def get(self, k, default=None):
        with self.lock:
            return self.data.get(k, default)

    def conn(self, kind):
        with self.lock:
            return dict(self.data["connections"][kind])

    def save(self, candidate=None):
        with self.lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data if candidate is None else candidate, f, indent=2, sort_keys=True)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)

    def public(self):
        """settings for the UI: never the password hash or session secret"""
        with self.lock:
            d = copy.deepcopy(self.data)
        d.pop("passwordHash", None); d.pop("sessionSecret", None)
        d["password"] = "********" if self.data.get("passwordHash") else ""
        return d

    def update(self, values, hash_password):
        """validate and store a partial settings dict; returns list of changed keys"""
        fields = _fields()
        changed = []
        with self.lock:
            new = copy.deepcopy(self.data)
            for k, v in values.items():
                if k == "connections":
                    for ck, cv in v.items():
                        if ck not in CONNECTIONS:
                            continue
                        cf = {f["key"]: f for f in CONNECTIONS[ck]["fields"]}
                        for fk, fv in cv.items():
                            if fk in cf:
                                nv = coerce(cf[fk], fv)
                                if new["connections"][ck].get(fk) != nv:
                                    new["connections"][ck][fk] = nv; changed.append(f"connections.{ck}.{fk}")
                    continue
                if k not in fields or fields[k]["type"] == "apikey":
                    continue
                if k == "password":
                    if v and v != "********":
                        new["passwordHash"] = hash_password(v); changed.append("password")
                    continue
                nv = coerce(fields[k], v)
                if new.get(k) != nv:
                    new[k] = nv; changed.append(k)
            if new["authMethod"] == "forms" and (not new.get("username") or not new.get("passwordHash")):
                raise ValueError("Forms authentication needs a username and a password")
            if new["brightNits"] <= new["darkNits"]:
                raise ValueError("Bright Scene must be brighter than Dark Scene")
            suf = new["externalSuffix"]
            if not re.fullmatch(r"[a-z0-9_-]{2,20}", suf or "") or L.normalize(suf) or \
                    suf in ("forced", "hi", "sdh", "cc", "default", "foreign", "full"):
                raise ValueError("External File Tag: 2-20 lowercase letters/digits, not a language code")
            if new["trackTitle"].strip().lower() in {x["name"].lower() for x in L.all_languages()}:
                raise ValueError("Track Title: use a word that is not a language name (e.g. Dimmed)")
            self.save(new)
            self.data = new
        for fn in self.listeners:
            fn(changed)
        return changed

    def regenerate_api_key(self):
        with self.lock:
            new = dict(self.data, apiKey=secrets.token_hex(16))
            self.save(new)
            self.data = new
            return self.data["apiKey"]

    def style_fingerprint(self):
        with self.lock:
            s = {k: self.data[k] for k in STYLE_KEYS}
        if not s["timingTolerance"]:
            del s["timingTolerance"]       # off = the colors of files dimmed before this setting existed
        return hashlib.sha1(json.dumps(s, sort_keys=True).encode()).hexdigest()[:12]

    def schema(self):
        return {"sections": SECTIONS, "connections": CONNECTIONS}
