"""The work itself: find original subtitles per language, measure scene brightness, write dimmed subtitles
(embedded track or external file). The library file is only ever replaced atomically after verification."""
import array, errno, hashlib, json, logging, math, os, re, secrets, shutil, statistics, subprocess, tempfile, threading, time, zlib

from . import languages as L, mkv, pgs

log = logging.getLogger("dimmarr.engine")

TEXT_CODECS = {"subrip", "srt", "ass", "ssa", "mov_text", "webvtt", "text"}
PICTURE_CODEC = "hdmv_pgs_subtitle"     # PGS, the picture subtitles of Blu-ray discs (see pgs.py)
SUB_EXTS = (".srt", ".ass", ".ssa", ".vtt")
# videos Dimmarr handles: MKV can take an added track; the others get external files (or an overwritten original)
VIDEO_EXTS = (".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".mts", ".wmv", ".webm", ".mpg", ".mpeg")
FLAG_TOKENS = {"forced", "hi", "sdh", "cc", "default", "foreign", "full"}
MARK_TAG = "DIMMARR"
OUTPUTS = ("embedded", "external", "overwrite")

_tl = threading.local()     # .low = True in bulk threads -> idle CPU/IO priority for ffmpeg
LOW_PRIO = (["nice", "-n", "19"] if shutil.which("nice") else []) + (["ionice", "-c", "3"] if shutil.which("ionice") else [])

class Skip(Exception):
    """nothing to do for a file, with a reason for the history"""

def run(cmd, **kw):
    if getattr(_tl, "low", False):
        cmd = LOW_PRIO + cmd
    return subprocess.run(cmd, capture_output=True, text=True, **kw)

def sync(path):
    """have a file (or folder) really on the disk before something else is deleted for it: after a power cut, a
    file that was only just written can be empty"""
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as e:                   # file systems that cannot do this, mostly for folders
        if e.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EACCES, errno.EPERM, errno.EISDIR, errno.EBADF):
            raise

def sig(path):
    try:
        st = os.stat(path)
        return f"{st.st_size}:{int(st.st_mtime)}:{st.st_ino}:{st.st_dev}:{st.st_mtime_ns}"
    except (FileNotFoundError, TypeError):
        return None

def content_changed(path, digest, change_time):
    """Check bytes when a sidecar's metadata changed, even if its size and mtime stayed the same."""
    return bool(digest and os.stat(path).st_ctime_ns != change_time and file_hash(path) != digest)

def matches_sig(saved, current):
    """Read old three-field cache keys without invalidating the library on upgrade.
    Never use the compatibility comparison to authorize a file replacement."""
    return saved == current or bool(saved and current and saved.removeprefix("emb:").count(":") == 2
                                    and current.startswith(saved + ":"))

def _check_write(video, expected, is_playing):
    if is_playing(video):
        raise Skip("defer:playing")
    if sig(video) != expected:
        raise RuntimeError("video changed during processing")

def slurp(path, mode="r"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        return f.read()

def spit(path, data, mode="w"):
    with open(path, mode, **({} if "b" in mode else {"encoding": "utf-8"})) as f:
        f.write(data)

# ---------------------------------------------------------------- probing
def probe(path):
    r = run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path], timeout=300)
    if r.returncode:
        raise RuntimeError("ffprobe: " + r.stderr.strip()[-300:])
    return json.loads(r.stdout)

def video_stream(info):
    for s in info["streams"]:
        if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic"):
            return s
    raise RuntimeError("no video stream")

def tags(s):
    return {k.lower(): v for k, v in s.get("tags", {}).items()}

def luma_kind(v):
    for sd in v.get("side_data_list", []):
        if sd.get("dv_profile") == 5:
            return "pq_full"       # DV profile 5: IPT-PQ, full range
    trc = v.get("color_transfer", "")
    if trc == "smpte2084":
        return "pq"
    if trc == "arib-std-b67":
        return "hlg"
    return "sdr"

KIND_LABEL = {"pq": "HDR10", "pq_full": "Dolby Vision", "hlg": "HLG", "sdr": "SDR"}

def video_label(v):
    dv = [sd.get("dv_profile") for sd in v.get("side_data_list", []) if "dv_profile" in sd]
    k = luma_kind(v)
    label = f"DV P{dv[0]}" if dv else KIND_LABEL[k]
    return f"{v.get('height', '?')}p {v.get('codec_name', '?').upper()} {label}"

# ---------------------------------------------------------------- what subtitles a file has
def is_ours(s, cfg):
    """Dimmarr's own tracks carry the DIMMARR tag; titles only count when listed as legacy titles
    (tracks from an earlier tool), so an original track that happens to share the title is never dropped"""
    t = tags(s)
    if t.get(MARK_TAG.lower()):
        return True
    return bool(t.get("title")) and t["title"] in set(cfg["legacyTitles"]) and s.get("codec_name") in TEXT_CODECS

def render_title(cfg, lang):
    return cfg["trackTitle"].replace("{language}", L.name(lang)) if cfg["trackTitle"] else "Dimmed"

def is_hi(s):
    t = tags(s)
    return bool(s.get("disposition", {}).get("hearing_impaired")) or bool(re.search(r"\b(sdh|cc|hi)\b", t.get("title", ""), re.I))

def subtitle_dirs(video, cfg, extra=()):
    d = os.path.dirname(video)
    dirs = [d]
    for x in list(cfg.get("subtitleFolders", [])) + list(extra):
        p = x if os.path.isabs(x) else os.path.join(d, x)
        if p not in dirs and os.path.isdir(p):
            dirs.append(p)
    return dirs

def sidecars(video, cfg, extra_dirs=()):
    """external subtitle files for the video: [{path, lang, forced, hi, ours}]; ours only next to the video"""
    base = os.path.splitext(os.path.basename(video))[0]
    out = []
    for d in subtitle_dirs(video, cfg, extra_dirs):
        try:
            names = os.listdir(d)
        except (FileNotFoundError, NotADirectoryError, PermissionError):
            continue
        for f in names:
            x = _sidecar(d, f, base, cfg)
            if x and not (x["ours"] and d != os.path.dirname(video)):
                out.append(x)
    return sorted(out, key=lambda x: (os.path.dirname(x["path"]) != os.path.dirname(video), x["path"]))

def _sidecar(d, f, base, cfg):
    if not f.startswith(base + ".") or not f.lower().endswith(SUB_EXTS):
        return None
    ext = os.path.splitext(f)[1]
    toks = [t for t in f[len(base):len(f) - len(ext)].lower().split(".") if t]
    ours = bool(cfg["externalSuffix"] and toks and cfg["externalSuffix"].lower() == toks[-1])
    # grammar: <video>[.<language>][.<flags>...][.<our tag>].<ext>
    suffix = cfg["externalSuffix"].lower()
    if toks and toks[0] == "hi":                     # first token = Hindi, after a language = hearing impaired
        toks[0] = "hindi"
    lang = None
    if toks and toks[0] not in FLAG_TOKENS and toks[0] != suffix:
        lang = "und" if toks[0] == "und" else L.normalize(toks[0])
        if not lang:
            return None          # "Movie.Extended.en.srt" belongs to "Movie.Extended.mkv", not "Movie.mkv"
        toks = toks[1:]
    if any(t not in FLAG_TOKENS and t != suffix for t in toks):
        return None              # "Movie.Full.en.srt": a flag before the language = another video's name
    flags = set(toks)
    return {"path": os.path.join(d, f), "lang": lang, "forced": "forced" in flags,
            "hi": bool(flags & {"hi", "sdh", "cc"}), "ours": ours}

def embedded(info, cfg):
    out = []
    for s in info["streams"]:
        if s.get("codec_type") != "subtitle":
            continue
        t = tags(s)
        out.append({"index": s["index"], "lang": L.normalize(t.get("language")), "codec": s.get("codec_name"),
                    "text": s.get("codec_name") in TEXT_CODECS, "picture": s.get("codec_name") == PICTURE_CODEC,
                    "forced": bool(s.get("disposition", {}).get("forced")),
                    "hi": is_hi(s), "default": bool(s.get("disposition", {}).get("default")),
                    "ours": is_ours(s, cfg), "title": t.get("title", ""),
                    "backupId": t.get("dimmarr_backup"), "added": t.get("dimmarr_mode") == "added",
                    "wasDefault": t.get("dimmarr_default") == "1"})
    return out

def _original(x, cfg, mkv):
    """is this track inside the video something Dimmarr makes a dimmed copy of? Picture subtitles only in an
    MKV: the dimmed pictures have to go back into the video, media servers do not read them from a file."""
    if x["ours"] or (x["forced"] and cfg["skipForced"]) or not (x["lang"] or cfg["includeUndetermined"]):
        return False
    return x["text"] or (x["picture"] and mkv and bool(cfg.get("pictureSubtitles")))

def available(video, info, cfg):
    """languages that could be dimmed: {lang: {"ext": [...], "emb": [...]}} (originals only)"""
    res = {}
    for x in sidecars(video, cfg):
        if x["ours"] or (x["forced"] and cfg["skipForced"]):
            continue
        if x["lang"] not in (None, "und") or cfg["includeUndetermined"]:
            res.setdefault(x["lang"] or "und", {"ext": [], "emb": []})["ext"].append(x)
    for x in embedded(info, cfg) if info else []:
        if _original(x, cfg, video.lower().endswith(".mkv")):
            res.setdefault(x["lang"] or "und", {"ext": [], "emb": []})["emb"].append(x)
    return res

def pick_source(cands, cfg):
    """('ext', sidecar) or ('emb', stream) for one language, following the source preference. Text always comes
    before pictures: it is dimmed line by line with the exact color, and it costs next to nothing."""
    def best(lst):
        if not lst:
            return None
        if cfg["preferNonHI"]:
            normal = [x for x in lst if not x["hi"]]
            if normal:
                return normal[0]
        return lst[0]
    ext, emb = best(cands["ext"]), best([x for x in cands["emb"] if x["text"]])
    order = {"external_first": [("ext", ext), ("emb", emb)], "embedded_first": [("emb", emb), ("ext", ext)],
             "external_only": [("ext", ext)], "embedded_only": [("emb", emb)]}[cfg["sources"]]
    if cfg["sources"] != "external_only":
        order.append(("emb", best([x for x in cands["emb"] if x["picture"]])))
    for kind, x in order:
        if x:
            return kind, x
    return None

def wanted(lang, cfg, job_langs):
    auto = cfg["languageMode"] == "all" or lang in cfg["preferredLanguages"]
    if job_langs:                       # Mass Apply / manual choice ("auto" = the automatic languages as well)
        return lang in job_langs or "all" in job_langs or ("auto" in job_langs and auto)
    return auto

# ---------------------------------------------------------------- luminance
def to_nits(y8, kind):
    e = y8 / 255.0 if kind == "pq_full" else (y8 - 16) / 219.0
    e = min(max(e, 0.0), 1.0)
    if kind in ("pq", "pq_full"):
        m1, m2, c1, c2, c3 = 0.1593017578125, 78.84375, 0.8359375, 18.8515625, 18.6875
        p = e ** (1 / m2)
        return 10000.0 * (max(p - c1, 0.0) / (c2 - c3 * p)) ** (1 / m1)
    if kind == "hlg":
        a, b, c = 0.17883277, 0.28466892, 0.55991073
        s = e * e / 3 if e <= 0.5 else (math.exp((e - c) / a) + b) / 12
        return 1000.0 * s ** 1.2
    return 100.0 * e ** 2.4

GPU_STATE = {"fallbacks": 0, "last_fallback": None, "mode": None, "distrusted": None}

def _have_nvidia():
    return os.path.exists("/dev/nvidiactl") or os.path.exists("/dev/nvidia0")

# containers with an index: seeking to a part of the video is exact and instant
SEEKABLE = (".mkv", ".mp4", ".m4v", ".mov", ".webm")
PART_MIN_SECONDS = 300          # shorter videos are not worth splitting

def _have_vaapi(cfg):
    dev = cfg.get("vaapiDevice") or ""
    return os.path.exists(dev) and os.access(dev, os.R_OK | os.W_OK)

HW_CHECKED = {}     # (decoder, codec, pixel format, transfer) -> does it measure the same as software decoding?

def _hw_key(mode, v):
    return (mode, (v or {}).get("codec_name"), (v or {}).get("pix_fmt"), (v or {}).get("color_transfer"))

def measure_modes(cfg, v=None):
    """the decoders to try, in order. Automatic: an NVIDIA card, else Intel/AMD graphics (VAAPI), else the CPU.
    A hardware decoder that was found to measure this kind of video wrongly is left out."""
    mode = cfg["gpu"]
    if mode == "nvidia" or (mode == "auto" and _have_nvidia()):
        hw = ["nvidia"]
    elif mode == "vaapi" or (mode == "auto" and _have_vaapi(cfg)):
        hw = ["vaapi"]
    else:
        hw = []
    return [m for m in hw if HW_CHECKED.get(_hw_key(m, v)) is not False] + ["cpu"]

def measure_how(cfg, v=None):
    """how the brightness is measured:
      full      four frames of every second (exact; fast with a hardware decoder)
      quick     key frames only, one every few seconds: about ten times less work
      balanced  key frames, then a closer look only where a subtitle line sits at a jump in brightness
    Automatic is full with a hardware decoder and balanced without one: decoding every frame of a 4K video
    on a small CPU takes hours."""
    how = cfg.get("measureMode", "auto")
    if how == "auto":
        return "balanced" if measure_modes(cfg, v)[0] == "cpu" else "full"
    return how

def quick_measuring(cfg, v=None):
    """does the measurement start from key frames only?"""
    return measure_how(cfg, v) != "full"

def _verify_hw(mode, path, cfg, duration, v):
    """the first time a hardware decoder meets a kind of video, a few seconds are measured with it and with
    software decoding. Drivers differ, and a decoder that quietly returns other brightness values (a wrong
    pixel format, a tone-mapped picture) would color every subtitle wrongly."""
    key = _hw_key(mode, v)
    if key in HW_CHECKED or duration < 120 or not path.lower().endswith(SEEKABLE):
        return HW_CHECKED.get(key, True)
    part = [(math.floor(duration * 0.3), 8.0)]
    hw, _ = _measure_parts(mode, path, cfg, part, skip=None)
    if hw is None:
        return True                    # it cannot decode this file at all: the normal fallback deals with that
    sw, _ = _measure_parts("cpu", path, cfg, part, skip=None)
    if not sw:
        return True                    # nothing to compare with
    a, b = dict(hw), dict(sw)
    both = [abs(a[t] - b[t]) for t in a if t in b]
    ok = len(both) >= len(sw) // 2 and statistics.fmean(both) <= 4.0
    HW_CHECKED[key] = ok
    if not ok:
        diff = statistics.fmean(both) if both else float("nan")
        GPU_STATE["distrusted"] = f"{mode} for {key[1]} {key[2]}"
        log.warning("measure: %s decoding gives other brightness values than software decoding for %s %s videos "
                    "(off by %.1f of 255); using the CPU for those", mode, key[1], key[2], diff)
    return ok

def _cpu_threads():
    return max(1, min(4, (os.cpu_count() or 2) // 2))      # leave half of a small machine to everything else

def _measure_cmd(mode, path, cfg, start=None, length=None, skip="noref"):
    """ffmpeg command that prints the average brightness of sampleFps frames per second. The numbers go to
    standard output, never to a file: when the picture format changes in the middle of a video (another
    resolution or color description for the last seconds, say), ffmpeg builds its filters again, and a file
    would be started again from nothing, leaving only what came after the change.
    skip: which frames the decoder leaves out.
      noref  frames no other frame is built from: about half the work for most videos, and the frame next to a
             skipped one is just as good for an average
      nokey  everything but key frames (quick measuring)
      None   nothing"""
    fps, width = int(cfg["sampleFps"]), int(cfg["sampleWidth"])
    # eof_action=pass: the last frame counts too. With key frames only, that is everything after the last key
    # frame, which would otherwise take the brightness of the scene before.
    tail = "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-"
    cmd = ["ffmpeg", "-v", "error", "-nostdin"] + (["-skip_frame", skip] if skip else [])
    if mode == "nvidia":
        cmd += ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda"]
        vf = f"fps={fps}:eof_action=pass,scale_cuda={width}:-2:format=yuv420p,hwdownload,format=yuv420p,"
    elif mode == "vaapi":
        cmd += ["-hwaccel", "vaapi", "-hwaccel_device", cfg["vaapiDevice"], "-hwaccel_output_format", "vaapi"]
        vf = f"fps={fps}:eof_action=pass,scale_vaapi=w={width}:h=-2:format=nv12,hwdownload,format=nv12,"
    else:
        cmd += ["-threads", str(_cpu_threads())]
        vf = f"fps={fps}:eof_action=pass,scale={width}:-2,format=yuv420p,"
    if start is not None:
        cmd += ["-ss", f"{start:.3f}", "-t", f"{length:.3f}"]
    return cmd + ["-i", path, "-map", "0:v:0", "-vf", vf + tail, "-f", "null", "-"]

def _read_samples(text, offset=0.0):
    """[(seconds, average luma)] from ffmpeg's metadata=print output"""
    t, samples = None, []
    for line in text.splitlines():
        m = re.search(r"pts_time:([\d.]+)", line)
        if m:
            t = float(m.group(1)); continue
        m = re.search(r"YAVG=([\d.]+)", line)
        if m and t is not None:
            samples.append((offset + t, float(m.group(1))))
    return samples

def _measure_parts(mode, path, cfg, parts, skip="noref"):
    """run one ffmpeg per part at the same time; returns (samples, None) or (None, error)"""
    prefix = LOW_PRIO if getattr(_tl, "low", False) else []      # threads below do not inherit the thread-local
    results = [None] * len(parts)
    def one(i):
        start, length = parts[i]
        try:
            r = subprocess.run(prefix + _measure_cmd(mode, path, cfg, start, length, skip), capture_output=True,
                               text=True, timeout=6 * 3600)
            samples = [] if r.returncode else _read_samples(r.stdout, start or 0.0)
            results[i] = samples or r.stderr.strip()[-300:] or "no output"
        except Exception as e:
            results[i] = f"{type(e).__name__}: {e}"
    threads = [threading.Thread(target=one, args=(i,), daemon=True) for i in range(len(parts))]
    for t in threads: t.start()
    for t in threads: t.join()
    err = next((r for r in results if isinstance(r, str)), None)
    if err is not None:
        return None, err
    return [x for r in results for x in r], None

def measure(path, cfg, duration=0.0, v=None, how=None, start=0.0):
    """brightness timeline of a video: (t0, step, [average luma per sample]). start: the time the video itself
    begins at (ffmpeg counts from there; subtitles count in the video's own times, so the timeline begins at it).
    With a hardware decoder, long videos are measured in several parts at once (Parallel Decoders): a GPU
    decodes one stream only so fast, but several at the same time."""
    step = 1.0 / int(cfg["sampleFps"])
    quick = (how or measure_how(cfg, v)) != "full"     # how: decided by the caller together with the cache name
    skip = "nokey" if quick else "noref"
    n_parts = max(1, int(cfg.get("decoders", 1)))
    whole = [(None, None)]
    parts = whole
    if n_parts > 1 and duration >= PART_MIN_SECONDS * 2 and path.lower().endswith(SEEKABLE):
        n_parts = min(n_parts, int(duration // PART_MIN_SECONDS))
        size = math.ceil(duration / n_parts / step) * step          # parts start on the sample grid
        parts = [(i * size, size) for i in range(n_parts)]
    modes = [m for m in measure_modes(cfg, v) if m == "cpu" or _verify_hw(m, path, cfg, duration, v)]
    samples = err = None
    for i, m in enumerate(modes):
        pt = whole if m == "cpu" else parts            # the CPU is already busy with one
        samples, err = _measure_parts(m, path, cfg, pt, skip)
        if samples is None and pt is not whole:         # e.g. not enough GPU memory for several at once
            samples, err = _measure_parts(m, path, cfg, whole, skip)
        if samples is not None:
            break
        if i < len(modes) - 1:
            GPU_STATE["fallbacks"] += 1
            GPU_STATE["last_fallback"] = {"path": path, "mode": m, "error": err, "ts": time.time()}
            log.warning("measure: %s decoding failed, trying %s: %s", m, modes[i + 1], (err or "")[-200:])
    def partial(got):
        """most of the video is missing: the holes filled in below are for a damaged spot, the time between two
        key frames or a picture that ends before the sound does, not for most of a film"""
        return duration and (min(t for t, _ in got) > max(60, 0.1 * duration) or
                             max(t for t, _ in got) < 0.5 * duration - 60)
    if samples is None or (not quick and len(samples) < 0.9 * duration / step) or partial(samples):
        # nothing, or far fewer samples than the video is long (a file that seeks badly, a codec that skipped too
        # much, a video with next to no key frames): once more the plain way, in one piece and with every frame
        log.debug("measure: %s samples for %.0f s, measuring again without shortcuts", len(samples or []), duration)
        plain, err2 = _measure_parts(m, path, cfg, whole, skip=None)
        if plain is not None and len(plain) > len(samples or []):
            samples = plain
        err = err or err2
    if not samples:
        raise RuntimeError("brightness measurement failed: " + (err or "no brightness samples")[-200:])
    if partial(samples):               # no dimmed subtitle is better than one colored from a few seconds
        raise RuntimeError("brightness measurement failed: it only covers %.0f to %.0f s of %.0f s" %
                           (min(t for t, _ in samples), max(t for t, _ in samples), duration))
    GPU_STATE["mode"] = m
    # every sample goes to its place on the time grid; holes (a damaged spot, a late start) take the value before
    ys = [None] * (max(round(t / step) for t, _ in samples) + 1)
    for t, y in samples:
        ys[round(t / step)] = y
    last = next(y for y in ys if y is not None)
    for i, y in enumerate(ys):
        if y is None:
            ys[i] = last
        else:
            last = y
    return start, step, ys

def _luma_variant(v, cfg, how=None):
    """what a measurement depends on besides the file: the picture format and how it was measured"""
    ident = "|".join(str(x) for x in (v.get("codec_name"), v.get("width"), v.get("height"), v.get("pix_fmt")))
    if int(cfg["sampleFps"]) != 4 or int(cfg["sampleWidth"]) != 480:
        ident += f"|{cfg['sampleFps']}|{cfg['sampleWidth']}"
    if (how or measure_how(cfg, v)) != "full":
        ident += "|keys"               # a quick measurement is not reused when thorough measuring is asked for
    return ident

def luma_key(path, v, cfg, how=None):
    return hashlib.sha1(f"{path}|{_luma_variant(v, cfg, how)}".encode()).hexdigest()

def _luma_file(path, v, cfg, state_dir, how=None):
    d = os.path.join(state_dir, "luma"); os.makedirs(d, exist_ok=True)
    return os.path.join(d, luma_key(path, v, cfg, how) + ".bin")

def _luma_link(v, cfg, state_dir, vsig, how=None):
    """a note 'the file with this identity was measured under that name': a renamed video (same size, time and
    inode) finds its measurement again instead of being measured a second time"""
    d = os.path.join(state_dir, "luma", "by-file"); os.makedirs(d, exist_ok=True)
    return os.path.join(d, hashlib.sha1(f"{vsig}|{_luma_variant(v, cfg, how)}".encode()).hexdigest())

def _fingerprint(path):
    """a quick check that two paths hold the same video: the first and the last 64 KB (size, time and inode can
    match by accident on different disks)"""
    try:
        with open(path, "rb") as f:
            head = f.read(65536)
            f.seek(max(0, os.path.getsize(path) - 65536))
            return hashlib.sha1(head + f.read(65536)).hexdigest()
    except OSError:
        return None

def _luma_read(f):
    hdr, body = zlib.decompress(slurp(f, "rb")).split(b"\n", 1)
    h = json.loads(hdr)
    if (not isinstance(h, dict) or not isinstance(h.get("sigs"), list) or
            not all(isinstance(s, str) for s in h["sigs"]) or
            not isinstance(h.get("step"), (int, float)) or not 0 < h["step"] <= 1 or
            not body or len(body) % 2):
        raise ValueError("invalid brightness cache")
    return h, body

def _cached_luma(f):
    try:
        return _luma_read(f)
    except FileNotFoundError:
        return None
    except (ValueError, zlib.error):
        log.warning("Invalid brightness measurement, measuring again: %s", f)
        try:
            os.replace(f, f + ".bad")
        except OSError:
            pass
        return None

def _luma_write(f, h, body):
    tmp = f"{f}.{threading.get_ident()}.tmp"
    spit(tmp, zlib.compress(json.dumps(h).encode() + b"\n" + body), "wb")
    os.replace(tmp, f)

def video_start(info):
    """the time a video's own clock starts at (not always zero); subtitle times are on that clock"""
    return float(info["format"].get("start_time") or 0)

def load_or_measure(path, v, cfg, state_dir, vsig, measure_ok=True, duration=0.0, start=0.0):
    """brightness timeline; the cache is only used for the exact file it was measured on (or Dimmarr's remuxes of
    it), so a replaced video (an upgrade with the same resolution) is measured again. start: video_start(); the
    stored samples count from the first frame, whatever time that frame carries."""
    how = measure_how(cfg, v)          # once: another worker may find a hardware decoder untrustworthy meanwhile
    f = _luma_file(path, v, cfg, state_dir, how)
    link = _luma_link(v, cfg, state_dir, vsig, how) if vsig else None
    if not os.path.exists(f) and link and os.path.exists(link):
        try:
            old = os.path.join(os.path.dirname(f), slurp(link).strip() + ".bin")
            h, body = _luma_read(old)
            if any(matches_sig(s, vsig) for s in h["sigs"]) and h.get("fp") and h["fp"] == _fingerprint(path):
                _luma_write(f, dict(h, path=path), body)
                spit(link, os.path.basename(f)[:-4])
                log.info("  the video was renamed; its brightness measurement is kept")
                os.remove(old)
        except (OSError, ValueError, zlib.error):
            pass                       # gone meanwhile (another worker took it) or unreadable: measure
    cached = _cached_luma(f)
    if cached:
        h, body = cached
        ys = array.array("H"); ys.frombytes(body)
        if not any(matches_sig(s, vsig) for s in h["sigs"]):
            log.info("  video was replaced since it was measured, measuring again")
        elif not h.get("whole") and len(ys) >= 40 and len(set(ys[:len(ys) // 10])) == 1:
            # versions before 0.2.1 could lose everything before a change of picture format and fill the hole
            # with one value: a measurement that starts like that is not kept
            log.info("  the stored measurement is missing the start of the video, measuring again")
        else:
            return start, h["step"], [y / 100 for y in ys], True
    if not measure_ok:
        return None
    t = time.time()
    s0, step, ys = measure(path, cfg, duration, v, how, start)
    a = array.array("H", [min(65535, round(y * 100)) for y in ys])
    ys = [y / 100 for y in a]          # exactly what the cache returns -> same colors next time
    _luma_write(f, {"t0": s0, "step": step, "kind": luma_kind(v), "path": path, "sigs": [vsig],
                    "fp": _fingerprint(path), "whole": True}, a.tobytes())
    if link:
        spit(link, os.path.basename(f)[:-4])
    log.info("  measured %d samples in %.0fs", len(ys), time.time() - t)
    return s0, step, ys, False

def luma_add_sig(path, v, cfg, state_dir, new_sig):
    """our own remux keeps the picture: the measurement stays valid for the new file"""
    f = _luma_file(path, v, cfg, state_dir)
    cached = _cached_luma(f)
    if cached and new_sig:
        h, body = cached
        h["sigs"] = (h.get("sigs", []) + [new_sig])[-10:]
        h["fp"] = _fingerprint(path)       # our remux changed the file's first and last bytes
        _luma_write(f, h, body)
        spit(_luma_link(v, cfg, state_dir, new_sig), os.path.basename(f)[:-4])

REFINE_WINDOW = 1.0     # seconds around a line in which the key frames are compared
REFINE_LEVELS = 24      # ... and how far apart their colors must be for a closer look
REFINE_JOIN = 2.0       # spans closer than this are decoded in one go

def _merge(spans, gap=0.0):
    out = []
    for a, b in sorted(spans):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out

def _uncovered(spans, done):
    """the parts of spans that done does not cover"""
    out = []
    for a, b in spans:
        for c, d in done:
            if d <= a or c >= b:
                continue
            if c > a:
                out.append([a, c])
            a = max(a, d)
            if a >= b:
                break
        if a < b:
            out.append([a, b])
    return out

def _jumpy(cues, t0, step, ys, kind, cfg):
    """time spans of the lines around which the brightness changes a lot. With key frames only, nobody knows
    where between two key frames the change happens, so the color of such a line is a guess."""
    spans = []
    for a, b, _ in cues:
        i0 = max(0, int((a - REFINE_WINDOW - t0) / step))
        i1 = min(len(ys) - 1, int((b + REFINE_WINDOW - t0) / step) + 1)
        w = ys[i0:i1 + 1]
        if w and level(to_nits(max(w), kind), cfg) - level(to_nits(min(w), kind), cfg) > REFINE_LEVELS:
            spans.append([max(0.0, math.floor((a - t0) / step) * step + t0), b + step])
    return spans

def refine(video, v, cfg, state_dir, luma, cues, kind, duration=0.0):
    """balanced measuring: decode the video for real where a line sits at a jump in brightness, and keep the
    result in the measurement. Returns (the improved timeline, seconds of video that were decoded).
    The closer look depends on which lines are asked about, so a language that is dimmed later can sharpen a
    spot an earlier language was colored from; that one gets the better color the next time it is redone."""
    t0, step, ys, cached = luma
    f = _luma_file(video, v, cfg, state_dir)
    if not os.path.exists(f):
        return luma, 0.0
    h, _ = _luma_read(f)
    done = h.get("refined", [])
    ys = list(ys)
    modes = [m for m in measure_modes(cfg, v) if m == "cpu" or _verify_hw(m, video, cfg, duration, v)]
    at_once = max(1, int(cfg.get("decoders", 1))) if modes[0] != "cpu" else 1
    decoded = 0.0
    for _ in range(20):                 # real samples can show a jump the key frames hid: look again until
                                        # nothing new turns up, so that a second run finds nothing to do
        todo = _uncovered(_merge(_jumpy(cues, t0, step, ys, kind, cfg), REFINE_JOIN), done)
        if not todo:
            break
        ok = []
        for i in range(0, len(todo), at_once):
            chunk = todo[i:i + at_once]
            parts = [(max(0.0, a - t0), b - a) for a, b in chunk]       # ffmpeg counts from the video's start
            samples = None
            for m in modes:
                samples, err = _measure_parts(m, video, cfg, parts)
                if samples is not None:
                    break
            if samples is None:
                log.debug("  closer look failed at %.0f s: %s", chunk[0][0], (err or "")[-150:])
                continue
            for t, y in samples:
                k = round(t / step)
                if 0 <= k < len(ys):
                    ys[k] = min(65535, round(y * 100)) / 100
            ok += chunk
        if not ok:
            break
        decoded += sum(b - a for a, b in ok)
        done = _merge(done + ok)
    if decoded:
        _luma_write(f, dict(h, refined=done), array.array("H", [min(65535, round(y * 100)) for y in ys]).tobytes())
        log.info("  looked closer at %.0f s of the video where lines sit at a jump in brightness", decoded)
    return (t0, step, ys, cached), decoded

def luma_tidy(state_dir, gone, keep_days=30):
    """housekeeping: measurements of videos that are gone (gone(path) says so - a share that is merely not
    mounted must not count) and were not used for a while are deleted, and so are notes that lead nowhere.
    Returns how many measurements were removed."""
    d = os.path.join(state_dir, "luma")
    notes = os.path.join(d, "by-file")
    removed = 0
    if not os.path.isdir(d):
        return 0
    for name in os.listdir(d):
        f = os.path.join(d, name)
        if not name.endswith(".bin"):
            continue
        try:
            h, _ = _luma_read(f)
            if h.get("path") and time.time() - os.path.getmtime(f) > keep_days * 86400 and gone(h["path"]):
                os.remove(f); removed += 1
        except Exception:
            continue
    if os.path.isdir(notes):
        for name in os.listdir(notes):
            n = os.path.join(notes, name)
            try:
                if not os.path.exists(os.path.join(d, slurp(n).strip() + ".bin")):
                    os.remove(n)
            except OSError:
                pass
    return removed

# ---------------------------------------------------------------- subtitle text
def read_text(path, encodings, lang=None):
    """a subtitle file as text: UTF-8 (or UTF-16 with a mark), else the encodings from the settings, else the
    one files in that language used to be written in"""
    raw = slurp(path, "rb")
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encodings = ["utf-16"]
    for enc in list(encodings) + [LEGACY_ENCODING.get(lang, "cp1252"), "cp1252", "latin-1"]:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            pass

# what subtitle files in a language were written in before UTF-8 (tried after the encodings in the settings)
LEGACY_ENCODING = {l: enc for enc, langs in {
    "cp1250": "pl cs sk hu sl hr bs ro sq", "cp1251": "ru uk bg be sr mk", "cp1253": "el", "cp1254": "tr az",
    "cp1255": "he", "cp1256": "ar fa ur", "cp1257": "et lv lt", "cp1258": "vi", "cp874": "th",
    "cp932": "ja", "cp949": "ko", "gb18030": "zh"}.items() for l in langs.split()}

TS = re.compile(r"(\d+)[:.](\d+)[:.](\d+)[,.](\d+)\s*-->\s*(\d+)[:.](\d+)[:.](\d+)[,.](\d+)")
def parse_srt(text):
    """read the way ffmpeg does: every timestamp line starts a line of its own, even with no blank line before it;
    a number right before a timestamp is that line's count; blank lines inside a line are dropped"""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").strip().split("\n")
    starts = [(i, m) for i, m in ((i, TS.search(l)) for i, l in enumerate(lines)) if m]
    cues = []
    for k, (i, m) in enumerate(starts):
        body = lines[i + 1:starts[k + 1][0] if k + 1 < len(starts) else len(lines)]
        if k + 1 < len(starts) and body and body[-1].strip().isdigit():
            body = body[:-1]
        g = [int(x) for x in m.groups()]
        a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 10 ** len(m.group(4))
        b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 10 ** len(m.group(8))
        cues.append((a, b, "\n".join(l for l in body if l.strip())))
    return cues

STRICT_TS = re.compile(r"\d+:\d+:\d+[,.]\d+\s*-->\s*\d+:\d+:\d+[,.]\d+")
def loose_srt(text):
    """True for an SRT not laid out the strict way (blank line, count, timestamp, text) that Dimmarr 0.3.3 and
    earlier read wrong: they split at blank lines only, so they merged lines with no blank line between them,
    dropped text after a blank line and skipped timestamps written with dots"""
    blocks = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n").strip())
    for k, block in enumerate(blocks):
        lines = block.split("\n")
        ts = [i for i, l in enumerate(lines) if TS.search(l)]
        if len(ts) != 1 or not STRICT_TS.search(lines[ts[0]]):
            return True
        if k and lines[:ts[0]] not in ([], [lines[0]] if lines[0].strip().isdigit() else None):
            return True
    return False

def load_cues(src_file, cfg, tmpdir, lang=None):
    """any subtitle file -> [(start, end, srt-style text)]; lang helps to read files that are not UTF-8.
    Picture subtitles (.sup) have no text: one entry per picture."""
    if src_file.lower().endswith(".sup"):
        return pgs.cues(slurp(src_file, "rb"))
    if src_file.lower().endswith((".ass", ".ssa", ".vtt")):
        # ffmpeg drops the lines it cannot read as UTF-8, without an error: it gets the text in UTF-8
        conv = os.path.join(tmpdir, f"conv-{threading.get_ident()}")
        plain, srt = conv + os.path.splitext(src_file)[1].lower(), conv + ".srt"
        try:
            spit(plain, read_text(src_file, cfg["encodings"], lang).lstrip("\ufeff"))
            r = run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", plain, "-c:s", "srt", srt], timeout=600)
            if r.returncode:
                raise RuntimeError("subtitle conversion failed: " + r.stderr.strip()[-200:])
            text = slurp(srt)
        finally:
            for f in (plain, srt):
                if os.path.exists(f):
                    os.remove(f)
    else:
        text = read_text(src_file, cfg["encodings"], lang)
    return parse_srt(text)

def clean_text(text, cfg):
    if cfg["stripColors"]:
        text = re.sub(r"</?font[^>]*>", "", text, flags=re.I)
        # only color overrides; position tags like {\an8} must stay
        text = re.sub(r"\\[1-4]?c&H[0-9A-Fa-f]+&?", "", text)
        text = re.sub(r"\{\}", "", text)
    if not cfg["keepItalics"]:
        text = re.sub(r"</?i>", "", text, flags=re.I)
    return text

# ---------------------------------------------------------------- colors
def _rgb(h):
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)

def level_range(cfg):
    lo = max(_rgb(cfg["darkColor"]))
    return (0 if 255 - lo < 16 else lo), 255

def level(nits, cfg):
    lo, hi = level_range(cfg)
    dn, bn = cfg["darkNits"], cfg["brightNits"]
    if nits >= bn: return hi
    if nits <= dn: return lo
    if cfg["curve"] == "linear":
        f = (nits - dn) / (bn - dn)
    else:
        f = (math.log(nits) - math.log(dn)) / (math.log(bn) - math.log(dn))
        if cfg["curve"] == "gamma":
            f = f ** max(0.05, cfg["gamma"])
    return round(lo + f * (hi - lo))

def color_for(lvl, cfg):
    lo, hi = level_range(cfg)
    t = 1.0 if hi == lo else (lvl - lo) / (hi - lo)
    d, b = _rgb(cfg["darkColor"]), _rgb(cfg["brightColor"])
    return "#" + "".join(f"{round(d[i] + t * (b[i] - d[i])):02X}" for i in range(3))

def cue_levels(cues, t0, step, ys, kind, cfg):
    rows = []
    tol = float(cfg.get("timingTolerance") or 0)
    def brightness(a, b):
        i0 = max(0, int(math.ceil((a - t0) / step)))
        i1 = min(len(ys) - 1, int(math.floor((b - t0) / step)))
        vals = ys[i0:i1 + 1] if i1 >= i0 else [ys[min(max(0, round((a - t0) / step)), len(ys) - 1)]]
        return to_nits(statistics.fmean(vals), kind)
    for a, b, text in cues:
        nits = brightness(a, b)
        if tol > 0:
            # a subtitle that is a little early or late can sit over the next shot: when the scene around the line
            # is brighter than the line's own time span, go with the brighter one (too dark to read is worse)
            nits = max(nits, brightness(a - tol, b + tol))
        rows.append([a, b, text, level(nits, cfg), nits])
    gap, mx = cfg["smoothGap"], int(cfg["smoothStep"])
    for i in range(1, len(rows)):
        if rows[i][0] - rows[i - 1][1] < gap:
            p = rows[i - 1][3]; rows[i][3] = max(p - mx, min(p + mx, rows[i][3]))
    return rows

def srt_time(s):
    ms = max(0, round(s * 1000)); h, ms = divmod(ms, 3600000); m, ms = divmod(ms, 60000); sec, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{sec:02},{ms:03}"

def render_srt(rows, cfg):
    out = []
    for n, (a, b, text, lvl, _) in enumerate(rows, 1):
        text = clean_text(text, cfg)
        if text.strip():         # wrap the whole cue once so tags inside it stay well nested
            if cfg["bold"]:
                text = f"<b>{text}</b>"
            c = color_for(lvl, cfg)
            if c != "#FFFFFF":
                text = f'<font color="{c}">{text}</font>'
        out.append(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n")
    return "\n".join(out)          # keep this output stable: a different byte means every file is rewritten

def render_vtt(rows, cfg):
    classes, body = {}, []
    for a, b, text, lvl, _ in rows:
        text = clean_text(text, cfg)
        text = re.sub(r"</?font[^>]*>", "", text, flags=re.I)
        text = text.replace("&", "&amp;").replace("<i>", "\0i").replace("</i>", "\0/i").replace("<b>", "\0b") \
                   .replace("</b>", "\0/b").replace("<", "&lt;").replace(">", "&gt;").replace("\0", "<")
        text = re.sub(r"<(/?[ib])", r"<\1", text).replace("<i", "<i>").replace("</i", "</i>") \
                   .replace("<b", "<b>").replace("</b", "</b>").replace(">>", ">")
        if text.strip():
            if cfg["bold"]:
                text = f"<b>{text}</b>"
            c = color_for(lvl, cfg)
            if c != "#FFFFFF":
                cls = "c" + c[1:].lower(); classes[cls] = c
                text = f"<c.{cls}>{text}</c>"
        body.append(f"{srt_time(a).replace(',', '.')} --> {srt_time(b).replace(',', '.')}\n{text}\n")
    style = "".join(f"::cue(.{k}) {{ color: {v}; }}\n" for k, v in sorted(classes.items()))
    return "WEBVTT\n\n" + (f"STYLE\n{style}\n" if style else "") + "\n".join(body) + "\n"

def ass_time(s):
    cs = max(0, round(s * 100)); h, cs = divmod(cs, 360000); m, cs = divmod(cs, 6000); sec, cs = divmod(cs, 100)
    return f"{h}:{m:02}:{sec:02}.{cs:02}"

def render_ass(rows, cfg):
    hdr = ("[Script Info]\nTitle: Dimmarr\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
           "PlayResX: 1920\nPlayResY: 1080\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, "
           "SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, "
           "Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
           f"Style: Default,{cfg['assFont']},{cfg['assSize']},&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,"
           f"{-1 if cfg['bold'] else 0},0,0,0,100,100,0,0,1,{cfg['assOutline']},{cfg['assShadow']},2,60,60,"
           f"{cfg['assMarginV']},1\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, "
           "Effect, Text\n")
    out = [hdr]
    for a, b, text, lvl, _ in rows:
        text = clean_text(text, cfg).replace("{", "(").replace("}", ")")
        text = re.sub(r"<i>", r"{\\i1}", text, flags=re.I); text = re.sub(r"</i>", r"{\\i0}", text, flags=re.I)
        text = re.sub(r"<b>", r"{\\b1}", text, flags=re.I); text = re.sub(r"</b>", r"{\\b0}", text, flags=re.I)
        text = re.sub(r"<[^>]+>", "", text).replace("\n", r"\N")
        r, g, bl = _rgb(color_for(lvl, cfg))
        out.append(f"Dialogue: 0,{ass_time(a)},{ass_time(b)},Default,,0,0,0,,{{\\c&H{bl:02X}{g:02X}{r:02X}&}}{text}\n")
    return "".join(out)

RENDER = {"srt": render_srt, "vtt": render_vtt, "ass": render_ass}

def colorize(cues, t0, step, ys, kind, cfg, pictures=None):
    """the dimmed subtitle and the rows it was made from. pictures: the .sup file the cues came from; the result
    is then that file with the palette of every picture multiplied by the color a text line would get (white
    text ends up the very same color)."""
    rows = cue_levels(cues, t0, step, ys, kind, cfg)
    if pictures is not None:
        return pgs.dim(pictures, [[c / 255 for c in _rgb(color_for(r[3], cfg))] for r in rows]), rows
    return RENDER[cfg["outputFormat"]](rows, cfg), rows

# ---------------------------------------------------------------- processing one file
class Result:
    def __init__(self):
        self.events = []        # (lang, event, detail)
        self.remuxed = False
        self.select = []        # languages whose dimmed track is new (Plex selection)
        self.targets = {}       # lang -> {"title": ...} (embedded track) or {"file": basename} (external file)

def ext_out_path(video, lang, cfg):
    return f"{os.path.splitext(video)[0]}.{lang}.{cfg['externalSuffix']}.{cfg['outputFormat']}"

def previous_output(video, lang, cfg, track):
    """Locate a recorded sidecar, including after a change of format or file tag."""
    stats = track.get("stats") or {}
    if stats.get("output") != "external" or not track.get("colored_hash"):
        return None
    name = stats.get("outputFile")
    stem = os.path.splitext(os.path.basename(video))[0]
    if name and os.path.basename(name) == name and name.startswith(f"{stem}.{lang}."):
        return os.path.join(os.path.dirname(video), name)
    # Older records predate outputFile. Only accept an exact match to our rendered bytes.
    for fmt in RENDER:
        path = ext_out_path(video, lang, dict(cfg, outputFormat=fmt))
        if os.path.isfile(path) and file_hash(path) == track["colored_hash"]:
            return path
    return ext_out_path(video, lang, cfg)

def adopt_output(video, lang, cfg, track, db):
    """the record of a dimmed file next to the video that has none (see DB.put_output), else the record as it is"""
    if track.get("colored_hash") and (track.get("stats") or {}).get("output") == "external":
        return track
    path = ext_out_path(video, lang, cfg)
    if os.path.islink(path) or not os.path.isfile(path):
        return track
    digest = file_hash(path)
    if not db.is_output(digest, lang):
        return track                       # written or edited by someone else
    return dict(track, colored_hash=digest, stats={"output": "external", "outputFile": os.path.basename(path)})

def _check_output(path, expected):
    if os.path.lexists(path) and (not expected or os.path.islink(path) or file_hash(path) != expected):
        raise RuntimeError(f"Subtitle already exists or was edited, leaving it alone: {os.path.basename(path)}")

def ext_format(path):
    """subtitle format of a file name: srt / ass / vtt"""
    e = os.path.splitext(path)[1].lower().lstrip(".")
    return "ass" if e in ("ass", "ssa") else e if e in ("srt", "vtt") else "srt"

def backup_dir(state_dir, video):
    return os.path.join(state_dir, "backups", hashlib.sha1(video.encode()).hexdigest()[:20])

def _delete_backup_file(path):
    if not path:
        return
    try:
        os.remove(path)
        os.rmdir(os.path.dirname(path))
    except OSError:
        pass

def _drop_copy(pl):
    """delete the copy of a file that was going to be overwritten and was not. It stays when that file is no longer
    there as it was: this could be the last copy."""
    try:
        if file_hash(pl["src_file"]) == pl["sourceHash"]:
            _delete_backup_file(pl["new_backup"])
    except OSError:
        pass

def remove_backup(db, video, b):
    """A housekeeping snapshot may be stale after a move or a replacement."""
    with db.lock:
        current = db.backups(video).get(b["lang"])
        if current and current["backup"] == b["backup"] and current["orphaned"] == b["orphaned"]:
            db.drop_backup(video, b["lang"])
            _delete_backup_file(b["backup"])

def file_hash(path):
    """A read error is never proof that another file has taken the original's place."""
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()

def verify_backup(b):
    path = b["backup"]
    try:
        digest = file_hash(path) if path else None
    except OSError as e:
        raise RuntimeError(f"[{b['lang']}] original subtitle backup unavailable, keeping current subtitle") from e
    if not digest or digest != (b["meta"] or {}).get("originalHash", digest):
        raise RuntimeError(f"[{b['lang']}] original subtitle backup damaged, keeping current subtitle")
    return digest

def _ours_now(path, b):
    """is the file at path still the dimmed file Dimmarr wrote for backup b (same file, or a copy of it)?"""
    meta = b["meta"] or {}
    cur = sig(path)
    if not cur:
        return None
    if not meta.get("whash"):              # records without a content hash: the file identity only
        return cur if any(matches_sig(s, cur) for s in (b["written"], meta.get("prevWritten"))) else None
    h = file_hash(path)                    # the content decides: an edit in the same second is not ours
    return cur if h and h in (meta.get("whash"), meta.get("prevWhash")) else None

def live_backups(video, db, ours_by_lang, is_mkv, replaced=None):
    """Only retire superseded originals after the replacement is safely backed up."""
    live = {}
    for lang, b in db.backups(video).items():
        if b.get("orphaned"):
            continue
        verify_backup(b)
        if b["kind"] == "ext":
            if not (b["orig"] and os.path.exists(b["orig"])):
                continue                   # moved or deleted: kept until the video is deleted (can be relinked)
            cur = _ours_now(b["orig"], b)
            if cur:
                if cur != b["written"]:    # copied/moved by another tool: remember its new identity
                    db.put_backup(video, lang, "ext", b["orig"], b["backup"], b["meta"], cur)
                    if db.tracks(video).get(lang, {}).get("ssig") in (b["written"], (b["meta"] or {}).get("prevWritten")):
                        db.put_track(video, lang, ssig=cur)
                    b = dict(b, written=cur)
                live[lang] = b
                continue
            if replaced is not None:
                replaced.add(lang)
            log.info("  [%s] external subtitle changed, retaining the backup until the next successful write", lang)
        elif is_mkv and ours_by_lang.get(lang):
            ids = {x["backupId"] for x in ours_by_lang[lang] if x["backupId"]}
            saved_id = (b["meta"] or {}).get("id")
            if (ids and ids != {saved_id}) or any(x["added"] for x in ours_by_lang[lang]):
                raise RuntimeError(f"[{lang}] embedded replacement does not match its backup")
            live[lang] = b
    return live

def _legacy_hashes(video, stream, lang, state_dir):
    """FFmpeg writes an extra blank line after the last SRT cue on extraction."""
    with tempfile.TemporaryDirectory(dir=state_dir) as tmp:
        src = _extract_track(video, stream, lang, tmp, [])
        data = slurp(src, "rb")
        hashes = {hashlib.sha1(data).hexdigest()}
        if src.endswith(".srt"):
            hashes.add(hashlib.sha1(data.rstrip(b"\r\n") + b"\n").hexdigest())
        return hashes

def _legacy_backup(video, streams, lang, current, db, state_dir):
    """A pre-ID backup can follow a rename only with matching file identity and subtitle bytes."""
    if len(streams) != 1 or streams[0]["added"]:
        return None
    if current and not current["orphaned"]:
        if current["kind"] != "emb":
            return None
        track = db.tracks(video).get(lang, {})
        meta = current["meta"] or {}
        expected = track.get("colored_hash") or meta.get("outputHash")
        if not meta.get("id") and matches_sig((track.get("stats") or {}).get("vsig"), sig(video)):
            return current
        if expected and expected in _legacy_hashes(video, streams[0], lang, state_dir):
            return current
        raise RuntimeError(f"[{lang}] could not verify the older replacement track")
    candidates = [b for b in db.embedded_backups(lang) if not (b["meta"] or {}).get("id")
                  and matches_sig((b["meta"] or {}).get("videoSig"), sig(video))]
    if not candidates:
        return None
    hashes = _legacy_hashes(video, streams[0], lang, state_dir)
    matches = [b for b in candidates if b["meta"].get("outputHash") in hashes]
    if len(matches) != 1:
        raise RuntimeError(f"[{lang}] no unique matching original for the older track")
    return matches[0]

def relink_backups(video, avail, ours_by_lang, db, state_dir):
    """Dimmarr's own overwritten files must never be taken for originals. A subtitle whose content is one Dimmarr
    wrote takes that backup along (file moved to Subs, folder moved outside Sonarr/Radarr, video back at its path);
    an embedded replacement must match the ID stored in the MKV. File size alone is ambiguous."""
    have = db.backups(video)
    for lang, xs in list(avail.items()):
        for x in list(xs["ext"]):
            h = file_hash(x["path"])
            match = [b for b in db.backups_by_hash(h) if b["kind"] == "ext"] if h else []
            if not match:
                continue
            b = next((m for m in match if m["path"] == video and m["lang"] == lang), None)
            if not b:
                if len({verify_backup(m) for m in match}) != 1:
                    raise RuntimeError(f"[{lang}] several different originals match this file")
                b = match[0]
            cur = have.get(lang)
            if b["path"] == video and b["lang"] == lang and not b["orphaned"] and b["orig"] == x["path"]:
                continue                   # its own, already in place
            if cur and cur is not b and not cur["orphaned"] and cur["backup"] != b["backup"] and \
                    cur["orig"] and os.path.exists(cur["orig"]) and cur["orig"] != x["path"]:
                xs["ext"].remove(x)        # another file of this language is the overwritten one: ignore this copy
                continue
            with db.lock:
                verify_backup(b)
                if not b["orphaned"] and b["path"] != video and b["orig"] and os.path.exists(b["orig"]):
                    bk = _store_backup(state_dir, video, lang, b["backup"], os.path.basename(x["path"]))
                else:
                    db.drop_backup(b["path"], b["lang"])
                    bk = b["backup"]
                db.put_backup(video, lang, "ext", x["path"], bk, b["meta"], sig(x["path"]))
            have[lang] = db.backups(video)[lang]
            log.info("  [%s] %s is a file Dimmarr dimmed; its original is in the backups", lang, os.path.basename(x["path"]))
    # A size alone can identify several films. A replacement has its own ID inside the MKV.
    for lang, streams in ours_by_lang.items():
        ids = {x["backupId"] for x in streams if x["backupId"]}
        cur = have.get(lang)
        if ids:
            if cur and not cur["orphaned"] and ids == {(cur["meta"] or {}).get("id")}:
                continue
            if len(ids) != 1 or (cur and not cur["orphaned"]):
                raise RuntimeError(f"[{lang}] conflicting embedded backup identities")
            matches = [b for b in db.embedded_backups(lang) if (b["meta"] or {}).get("id") in ids]
            if not matches or len({b["meta"].get("originalHash") for b in matches}) != 1:
                raise RuntimeError(f"[{lang}] embedded replacement has no matching original backup")
            b = matches[0]
        else:
            b = _legacy_backup(video, streams, lang, cur, db, state_dir)
            if not b or (b is cur and not b["orphaned"]):
                continue
        with db.lock:
            if b != db.backups(b["path"]).get(lang):
                raise Skip("defer:backup moved during processing")
            verify_backup(b)
            bk = b["backup"]
            if b["path"] != video and os.path.exists(b["path"]):
                bk = _store_backup(state_dir, video, lang, bk, "track." + b["meta"]["format"])
            else:
                db.drop_backup(b["path"], lang)
            db.put_backup(video, lang, "emb", None, bk, b["meta"], None)


def _store_backup(state_dir, video, lang, src, name):
    d = backup_dir(state_dir, video)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f"{lang}-", suffix=".tmp", dir=d)
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        sync(tmp)
        dst = tmp[:-4] + "-" + name
        os.rename(tmp, dst)
        sync(d)
        return dst
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)

def _ours_by_lang(emb):
    """Dimmarr's own tracks inside the video, per language"""
    out = {}
    for x in emb:
        if x["ours"]:
            out.setdefault(x["lang"] or "und", []).append(x)
    return out

def _track_format(x):
    return "sup" if x["picture"] else "ass" if x["codec"] in ("ass", "ssa") else "srt"

def _extract_track(video, x, lang, tmpdir, temp_files):
    """a track inside the video as a temporary file (ASS stays ASS, pictures stay pictures, other text becomes SRT)"""
    fmt = _track_format(x)
    f = os.path.join(tmpdir, f"orig-{threading.get_ident()}-{lang}.{fmt}")
    temp_files.append(f)
    r = run(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", video, "-map", f"0:{x['index']}",
             "-c:s", "srt" if fmt == "srt" else "copy"] + SUB_TIMES + [f], timeout=3600)
    if r.returncode or not os.path.exists(f) or not os.path.getsize(f):
        raise RuntimeError(f"[{lang}] could not read embedded subtitle: " + r.stderr.strip()[-200:])
    return f

def _save(path, colored):
    spit(path, colored, "wb" if isinstance(colored, bytes) else "w")

def _write_beside(target, text, st, mode, temp_files):
    """text as a new private file next to target, owned like st; the caller moves it into place"""
    tmp = tmp_beside(target, ".dimmarr.tmp")
    temp_files.append(tmp)
    _save(tmp, text)
    _own(tmp, st, mode)
    sync(tmp)
    return tmp

# -copyts: every input keeps its own times. Without it ffmpeg moves each input to start at zero, and a subtitle
# added to a video that starts later than zero would be that much late.
# -f: the output's name does not say that it is an MKV (see tmp_beside).
MUX_ARGS = ["-c", "copy", "-copy_unknown", "-map_metadata", "0", "-map_chapters", "0", "-max_muxing_queue_size", "9999",
            "-copyts", "-f", "matroska"]

# Subtitle packets do not always sit in a video in the order they are shown: some discs deliver a picture
# subtitle ahead of its time, and MKV files made from them keep that order. ffmpeg insists on a decode time that
# never goes back and moves such packets to the time of the one before; the line then flashes by, or two lines
# are lost. When a single track is taken out of a video this is avoided by giving every packet a decode time
# ten minutes behind the latest display time seen (never going back, never after its own display time, which is
# the one that gets written). That filter holds every packet back until the next one of its track arrives, so
# it must not be used when a whole video is written: the packets would end up far from their place in the file.
SUB_TIMES = ["-copyts", "-bsf:s", r"setts=dts=max(PREV_OUTDTS\,min(PTS\,max(st(0\,max(ld(0)\,PTS))-600/TB\,0)))"]

class CannotRewrite(RuntimeError):
    """ffmpeg cannot write this video again without changing the timing of a subtitle track in it"""

class SubtitleChanged(RuntimeError):
    """a subtitle was replaced while its lines were on their way into the video"""

def _check_sources(plan):
    """Bazarr saves a download, syncs it and saves it again. A track made from the first version would keep the old
    times, and nothing about the video would show it."""
    for pl in plan:
        try:
            same = file_hash(pl["src_file"]) == pl["sourceHash"]
        except FileNotFoundError:
            same = False
        if not same:
            raise SubtitleChanged(f"[{pl['lang']}] subtitle changed while processing")

def _mux(cmd):
    """write a video again with ffmpeg (cmd ends with the output file); anything but an exact copy of the
    subtitle timing is a failure"""
    r = run(cmd, timeout=6 * 3600)
    if r.returncode:
        raise RuntimeError("remux failed: " + r.stderr.strip()[-300:])
    # "[sost#0:7/copy @ ...] Non-monotonic DTS; previous: ..., changing to ..." (older versions: "... in output
    # stream 0:7"), also "Invalid DTS: ... replacing by guess". Video and sound with such spots are left to ffmpeg.
    moved = [l for l in r.stderr.splitlines() if "Non-monotonic DTS" in l or "Invalid DTS" in l]
    if moved:
        subs = {s["index"] for s in probe(cmd[-1])["streams"] if s.get("codec_type") == "subtitle"}
        for l in moved:
            m = re.search(r"(?:ost#|output stream )\d+:(\d+)", l)
            if not m or int(m.group(1)) in subs:
                raise CannotRewrite("a subtitle track of this video is not stored in the order it is shown, and "
                                    "ffmpeg cannot copy it without changing its timing (" + l.strip()[-110:] + ")")

def _sub_input(path, fmt):
    """ffmpeg input arguments for a subtitle file Dimmarr wrote (always UTF-8)"""
    return (["-sub_charenc", "UTF-8", "-f", "srt"] if fmt == "srt" else []) + ["-i", path]

# ffmpeg reads the inputs of a remux side by side and always goes on with the one whose track is furthest behind.
# A subtitle track in the video with long pauses (a forced track with four lines in an hour) keeps the whole video
# "behind": ffmpeg goes on reading the video and lets a subtitle file added to it wait until that track has its next
# line. The added lines then land in one block far after their time, and a player that reads the file in order
# shows none of them. So the video's own subtitle tracks are read from a second opening of the same file, which
# runs ahead on its own and never holds anything back; picture and sound come from the first.
def _remux_cmd(video, info, drop, sub_files, pictures=()):
    """the ffmpeg command (without the output) that copies every stream of video but those in drop, in their
    order, and adds the subtitle files [(path, format)] after them, and the pictures [(stream, file)] of
    _read_pictures in place of those streams, as attachments"""
    skip = set(drop) | {s["index"] for s, _ in pictures}
    keep = [s for s in info["streams"] if s["index"] not in skip]
    second = any(s.get("codec_type") == "subtitle" for s in keep)
    inputs = ["-i", video] + (["-i", video] if second else [])
    maps = []
    for s in keep:
        maps += ["-map", f"{1 if second and s.get('codec_type') == 'subtitle' else 0}:{s['index']}"]
    first = len(inputs) // 2
    for n, (path, fmt) in enumerate(sub_files):
        inputs += _sub_input(path, fmt)
        maps += ["-map", str(first + n)]
    for n, (s, path) in enumerate(pictures):
        o, t = len(keep) + len(sub_files) + n, tags(s)        # attachments come after the streams
        mime = t.get("mimetype") or PICTURE_TYPES.get(s.get("codec_name"), "image/" + str(s.get("codec_name")))
        maps += ["-attach", path, f"-metadata:s:{o}", f"mimetype={mime}",
                 f"-metadata:s:{o}", "filename=" + (t.get("filename") or "cover." + mime.split("/")[-1])]
        if t.get("title"):
            maps += [f"-metadata:s:{o}", "title=" + t["title"]]
    return ["ffmpeg", "-v", "warning", "-nostdin", "-y"] + inputs + maps + MUX_ARGS

# A cover attached to a video is shown by ffmpeg as a picture "track" with one frame at the start. Copied like a
# track it stays behind for good: ffmpeg read the whole video before any subtitle file added to it, every line of
# those (and of the video's own tracks) ended up at the end of the file, and the cover came out a picture track
# instead of an attachment. So covers are read out first and attached to the new video again.
PICTURE_TYPES = {"mjpeg": "image/jpeg", "png": "image/png", "bmp": "image/bmp", "webp": "image/webp"}

def _pictures(info):
    """the attached pictures of a video: attachments ffmpeg shows as picture tracks, and the picture tracks
    Dimmarr 0.3.4 and earlier made of them (they kept the attachment's file name and type)"""
    return [s for s in info["streams"] if s.get("codec_type") == "video" and
            (s.get("disposition", {}).get("attached_pic") or tags(s).get("mimetype", "").startswith("image/"))]

PICTURE_MAGIC = {"mjpeg": b"\xff\xd8", "png": b"\x89PNG", "bmp": b"BM", "webp": b"RIFF"}

def _read_pictures(video, info, tmpdir, temp_files):
    """[(stream, file)]: every attached picture of an MKV, as a file. Read from the MKV's attachments, or from the
    first frame of a picture track, without going through the video; ffmpeg reads the rest (it goes through the
    whole video for them)."""
    pics = _pictures(info)
    if not pics:
        return []
    files = [os.path.join(tmpdir, f"pic-{threading.get_ident()}-{s['index']}") for s in pics]
    temp_files += files
    try:
        atts = mkv.attachments(video)
    except (OSError, ValueError, EOFError):
        atts = []
    slow = []
    for s, path in zip(pics, files):
        t, where = tags(s), None
        try:
            if s.get("disposition", {}).get("attached_pic"):
                a = next((a for a in atts if (a[0], a[1]) == (t.get("filename", ""), t.get("mimetype", ""))), None)
                if a:
                    atts.remove(a)
                    where = a[2:]
            else:
                where = mkv.first_frame(video, s["index"])
        except (OSError, ValueError, EOFError):
            pass
        data = b""
        if where:
            with open(video, "rb") as f:
                f.seek(where[0]); data = f.read(where[1])
        if data and data.startswith(PICTURE_MAGIC.get(s.get("codec_name"), b"")):
            spit(path, data, "wb")
        else:
            slow.append((s, path))
    if slow:
        cmd = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", video]
        for s, path in slow:
            cmd += ["-map", f"0:{s['index']}", "-c", "copy", "-frames:v", "1", "-f", "image2", "-update", "1", path]
        r = run(cmd, timeout=3600)
        if r.returncode or not all(os.path.exists(f) and os.path.getsize(f) for _, f in slow):
            raise RuntimeError("could not read the video's cover: " + r.stderr.strip()[-200:])
    return list(zip(pics, files))

def _in_place(path):
    """a written MKV must store every subtitle line near its moment, or players stop showing them: else the
    remux failed (the video in the library is left as it is)"""
    try:
        lags = mkv.subtitle_lags(path)
    except (OSError, ValueError):
        return
    if lags and max(lags) > MISPLACED_SECONDS:
        raise RuntimeError(f"verify: a subtitle track would be stored {max(lags):.0f} s behind its moments")

MISPLACED_SECONDS = 2.0      # a track in place is within half a second; 0.3.1 and earlier left some minutes behind

def misplaced(video, info, cfg):
    """languages whose dimmed track inside this MKV is stored far behind its moments in the file (written before
    _remux_cmd was fixed): they need the video written again even when their lines did not change"""
    if not video.lower().endswith(".mkv"):
        return set()
    try:
        lags = mkv.subtitle_lags(video)
    except (OSError, ValueError):
        return set()
    subs = [s["index"] for s in info["streams"] if s.get("codec_type") == "subtitle"]
    if not lags or len(lags) != len(subs) or max(lags) <= MISPLACED_SECONDS:
        return set()
    lag = dict(zip(subs, lags))
    return {x["lang"] or "und" for x in embedded(info, cfg) if x["ours"] and lag[x["index"]] > MISPLACED_SECONDS}

def source_identity(avail, lang, cfg, vsig):
    pick = pick_source(avail[lang], cfg) if lang in avail else None
    if not pick:
        return None
    kind, x = pick
    return "emb:" + vsig if kind == "emb" else "ext:" + file_hash(x["path"])

def still_undone(track, avail, lang, cfg, vsig, own_sig):
    if track.get("status") != "undone":
        return False
    previous = (track.get("stats") or {}).get("undoSource")
    now = source_identity(avail, lang, cfg, vsig)
    if not now or now == previous:
        return True
    if previous is None and "undoSource" not in (track.get("stats") or {}):
        return True                       # older Undo records had no source identity
    return now.startswith("emb:") and matches_sig(own_sig, vsig)

def process(video, cfg, db, state_dir, **kw):
    """returns Result; raises Skip (nothing to do / not now) or RuntimeError (failed, library untouched).
    job_langs: only these languages; force: also what looks up to date; style_fp: the style settings' fingerprint
    output: embedded / external / overwrite for languages without a dimmed subtitle yet (default: outputMode);
    a language that already has one is updated in the form it has, so there are never two.
    settle: wait while the video changed a moment ago (found by a scan: it may still be copying). Not for files
    Sonarr/Radarr/Bazarr announced or the user started: those are complete."""
    for tries_left in (2, 1, 0):
        try:
            try:
                return _process(video, cfg, db, state_dir, **kw)
            except CannotRewrite as e:
                # noted for this file by _process: from now on it is treated like a video that cannot hold a new track
                log.warning("  %s. The video is left as it is; dimmed subtitles are written next to it.", e)
                return _process(video, cfg, db, state_dir, **kw)
        except SubtitleChanged as e:
            if not tries_left:
                raise Skip("defer:the subtitle keeps changing") from e
            log.info("  %s: starting over with the new one", e)

def _process(video, cfg, db, state_dir, job_langs=None, force=False, is_playing=lambda p: False, style_fp="",
             output=None, settle=True, automatic=False, excluded=()):
    res = Result()
    if not os.path.exists(video):
        raise Skip("file not found")
    st = os.stat(video)
    vsig0 = sig(video)
    known = db.file(video)
    own_sig = ((known or {}).get("info") or {}).get("ownSig")
    own_sig = vsig0 if matches_sig(own_sig, vsig0) else None
    age = time.time() - st.st_mtime          # negative = mtime in the future (some libraries have those)
    if settle and 0 <= age < cfg["settleSeconds"] and own_sig != vsig0:
        raise Skip("defer:recently modified")
    if is_playing(video):
        raise Skip("defer:playing")

    info = probe(video)
    v = video_stream(info)
    kind = luma_kind(v)
    avail = available(video, info, cfg)
    is_mkv = video.lower().endswith(".mkv")
    # can a track be added or replaced? Not in an MKV that ffmpeg could not copy exactly the last time (see _mux)
    no_rewrite = matches_sig(((known or {}).get("info") or {}).get("noRewrite"), vsig0)
    rewritable = is_mkv and not no_rewrite
    finfo = {"video": video_label(v), "duration": float(info["format"].get("duration") or 0),
             "ownSig": own_sig, "embLangs": emb_langs(video, info, cfg), "pictureOnly": picture_only(video, info, cfg),
             "embFor": emb_rules(cfg), "noRewrite": vsig0 if no_rewrite else None}
    req_mode = output or cfg["outputMode"]
    if req_mode not in OUTPUTS:
        raise RuntimeError(f"unknown output {req_mode!r}")
    if req_mode == "embedded" and not rewritable:
        req_mode = "external"
    emb = embedded(info, cfg)
    ours_by_lang = _ours_by_lang(emb)
    replaced = set()
    relink_backups(video, avail, ours_by_lang, db, state_dir)
    bks = live_backups(video, db, ours_by_lang, is_mkv, replaced)
    for lang, b in bks.items():          # an overwritten file looks like an original: it is not one
        if b["kind"] == "ext" and lang in avail:
            avail[lang]["ext"] = [x for x in avail[lang]["ext"] if x["path"] != b["orig"]]
            if not avail[lang]["ext"] and not avail[lang]["emb"]:
                del avail[lang]
    db.put_file(video, vsig0, finfo, sorted(set(avail) | set(bks)))
    langs = [l for l in set(avail) | set(bks) if l not in excluded and wanted(l, cfg, job_langs)]
    if not langs:
        raise Skip("no subtitles in the selected languages")
    ext_cfg = dict(cfg)
    emb_cfg = dict(cfg, outputFormat="srt" if cfg["outputFormat"] == "vtt" else cfg["outputFormat"])

    prev = db.tracks(video)
    tmpdir = os.path.join(state_dir, "tmp"); os.makedirs(tmpdir, exist_ok=True)
    plan = []
    luma = None
    measure_s = None
    temp_files = []
    # the brightness is measured in the background as soon as it is clear that there is work to do: reading a
    # subtitle track out of a big video can take a minute on hard disks, and the two do not have to wait for
    # each other
    how = measure_how(cfg, v)
    measuring = {}
    misplaced_langs = None        # read once, and only when a dimmed track inside the video looks up to date
    low = getattr(_tl, "low", False)
    def measure_now():
        _tl.low = low
        tm = time.time()
        try:
            measuring["luma"] = load_or_measure(video, v, cfg, state_dir, vsig0, duration=finfo["duration"],
                                                start=video_start(info))
        except BaseException as e:
            measuring["error"] = e
        measuring["seconds"] = round(time.time() - tm, 1)
    current_lang = None
    publishing = False            # True once files start to be replaced, one language after the other
    try:
        for lang in sorted(langs):
            current_lang = lang
            p = prev.get(lang, {})
            if automatic and still_undone(p, avail, lang, cfg, vsig0, own_sig):
                continue
            p = prev[lang] = adopt_output(video, lang, cfg, p, db)
            old_out = previous_output(video, lang, cfg, p)
            if old_out:
                _check_output(old_out, p.get("colored_hash"))
            b = bks.get(lang)
            ow = None                  # overwrite: {"kind": "ext", "orig"} or {"kind": "emb", "meta"}
            extract_to = None
            emb_index = None
            pic = False                # a picture subtitle: its dimmed copy can only live inside the video
            if b:                      # overwritten before: the backup is the original
                mode, src_file = "overwrite", b["backup"]
                if b["kind"] == "ext":
                    ssig, desc = b["written"], "external"
                    ow = {"kind": "ext", "orig": b["orig"]}
                else:
                    ssig, desc = f"emb:{vsig0}", "embedded"
                    ow = {"kind": "emb", "meta": b["meta"]}
                hi = bool((b["meta"] or {}).get("hi"))
                src_default = False
                pic = b["kind"] == "emb" and (b["meta"] or {}).get("format") == "sup"
            else:
                pick = pick_source(avail[lang], cfg) if lang in avail else None
                if not pick:
                    continue
                kind_src, x = pick
                hi = x["hi"]
                src_default = kind_src == "emb" and x.get("default", False)
                if kind_src == "ext":
                    src_file, ssig, desc = x["path"], sig(x["path"]), "external"
                else:
                    pic = x["picture"]
                    src_file = None            # read out of the video below, only if this language needs work
                    ssig, desc = f"emb:{vsig0}", f"embedded #{x['index']}"
                    emb_index = x["index"]
                if rewritable and ours_by_lang.get(lang):
                    mode = "embedded"
                elif old_out or os.path.lexists(ext_out_path(video, lang, ext_cfg)):
                    mode = "external"
                elif lang in replaced:
                    mode = "overwrite"
                else:
                    mode = req_mode
                if mode == "overwrite":
                    if kind_src == "ext":
                        ow = {"kind": "ext", "orig": x["path"]}
                    elif rewritable and cfg.get("overwriteEmbedded") == "replace":
                        ow = {"kind": "emb", "meta": {"title": x["title"], "default": x["default"],
                                                      "forced": x["forced"], "hi": x["hi"],
                                                      "format": _track_format(x)}}
                    else:
                        mode = "external"          # video left untouched (setting), or it cannot be written again
                if pic and mode == "external":
                    mode = "embedded"              # no media server reads picture subtitles from a file
                if kind_src == "emb" and mode == "embedded" and cfg["originalHandling"] == "extract" and not pic:
                    extract_to = (f"{os.path.splitext(video)[0]}.{lang}{'.sdh' if x['hi'] else ''}"
                                  f"{'.forced' if x['forced'] else ''}.{_track_format(x)}")
                    if os.path.exists(extract_to):
                        extract_to = None       # an external file of that name already exists: keep embedded
            if mode == "overwrite":
                fmt = ext_format(ow["orig"]) if ow["kind"] == "ext" else ow["meta"].get("format", "srt")
                lcfg = dict(cfg, outputFormat=fmt)
            else:
                lcfg = emb_cfg if mode == "embedded" else ext_cfg
            if pic:
                lcfg = dict(cfg, outputFormat="sup")
                if not rewritable:
                    why = "picture subtitles can only be dimmed inside the video, and this video cannot be written again"
                    res.events.append((lang, "skipped", {"reason": why, "source": desc}))
                    db.put_track(video, lang, src=desc, ssig=ssig, status="skipped", style=style_fp, err=why)
                    continue
            if mode == "embedded":
                have_out = bool(ours_by_lang.get(lang))
                title_ok = any(o["title"] == render_title(cfg, lang) for o in ours_by_lang.get(lang, []))
            elif mode == "external":
                target = ext_out_path(video, lang, lcfg)
                _check_output(target, p.get("colored_hash") if old_out == target else None)
                have_out = title_ok = os.path.exists(target)
            else:
                have_out = title_ok = b is not None
            recorded = p.get("stats") or {}
            same_video = matches_sig(recorded.get("vsig"), vsig0)
            if (not force and not extract_to and have_out and title_ok and matches_sig(p.get("ssig"), ssig)
                    and p.get("style") == style_fp and p.get("status") == "done" and same_video
                    and not (src_file and content_changed(src_file, recorded.get("sourceHash"), recorded.get("sourceChange")))):
                continue
            if src_file is None:
                if "thread" not in measuring:
                    measuring["thread"] = threading.Thread(target=measure_now, daemon=True)
                    measuring["thread"].start()
                src_file = _extract_track(video, x, lang, tmpdir, temp_files)
            source_hash = file_hash(src_file)
            cues = load_cues(src_file, cfg, tmpdir, lang)
            if b:
                count = (b["meta"] or {}).get("cueCount", (p.get("stats") or {}).get("lines"))
                # with its hash checked, a backup is whole: older versions lost lines of ASS files while counting
                if count is not None and count != len(cues) and not (b["meta"] or {}).get("originalHash"):
                    raise RuntimeError(f"[{lang}] backup cue count changed")
            if len(cues) < cfg["minCues"]:
                res.events.append((lang, "skipped", {"reason": f"only {len(cues)} lines", "source": desc}))
                db.put_track(video, lang, src=desc, ssig=ssig, status="skipped", style=style_fp,
                             err=f"only {len(cues)} lines")
                continue
            if luma is None:
                if "thread" in measuring:
                    measuring["thread"].join()
                else:
                    measure_now()
                if "error" in measuring:
                    raise measuring["error"]
                luma, measure_s = measuring["luma"], measuring["seconds"]
            if how == "balanced":
                tm = time.time()
                luma, looked = refine(video, v, cfg, state_dir, luma, cues, kind, finfo["duration"])
                if looked:
                    measure_s = round((measure_s or 0) + time.time() - tm, 1)
            t0, step, ys, cached = luma
            colored, rows = colorize(cues, t0, step, ys, kind, lcfg, slurp(src_file, "rb") if pic else None)
            chash = hashlib.sha1(colored if pic else colored.encode()).hexdigest()
            lv = [r_[3] for r_ in rows]
            lo, hi_ = level_range(cfg)
            stats = {"lines": len(rows), "bright": sum(l_ == hi_ for l_ in lv), "darkest": sum(l_ <= lo + 5 for l_ in lv),
                     "source": desc, "kind": kind, "cached": cached, "last_end": max(b_ for _, b_, _ in cues), "vsig": vsig0,
                     "output": mode, "duration": finfo["duration"], "measureSeconds": None if cached else measure_s}
            if mode == "external":
                stats["outputFile"] = os.path.basename(target)
                if have_out:
                    stats["outputChange"] = os.stat(target).st_ctime_ns
            if desc == "external" and mode != "overwrite":
                stats["sourceHash"] = source_hash
                stats["sourceChange"] = os.stat(src_file).st_ctime_ns
            unchanged = have_out and title_ok and p.get("colored_hash") == chash and not extract_to
            if unchanged and (mode == "embedded" or (ow or {}).get("kind") == "emb"):     # a track inside the video
                if misplaced_langs is None:
                    misplaced_langs = misplaced(video, info, cfg)
                if lang in misplaced_langs:
                    log.info("  [%s] the dimmed track is stored far from its place in the file: writing it again", lang)
                    unchanged = False
            if unchanged:
                db.put_track(video, lang, src=desc, ssig=ssig, status="done", colored_hash=chash, style=style_fp,
                             stats=stats, err=None)
                res.events.append((lang, "unchanged", stats))
                continue
            plan.append({"lang": lang, "mode": mode, "ow": ow, "backup": b, "fmt": lcfg["outputFormat"],
                         "colored": colored, "chash": chash, "ssig": ssig, "desc": desc, "stats": stats,
                         "src_file": src_file, "sourceHash": source_hash, "old_out": old_out,
                         "extract_src": src_file if extract_to else None, "extract_to": extract_to,
                         "emb_index": emb_index, "hi": hi, "src_default": src_default})
        current_lang = None
        if not plan:
            if not res.events:
                raise Skip("up to date")
            return res
        if sig(video) != vsig0:
            raise RuntimeError("video changed during processing")
        emb_plan = [pl for pl in plan if pl["mode"] == "embedded" or (pl["ow"] or {}).get("kind") == "emb"]
        _check_sources(emb_plan)               # a big video is not written for lines already known to be old
        # Preserve the original before committing a replacement. Roll back prepared records on failure.
        for pl in plan:
            if pl["mode"] == "overwrite" and not pl["backup"]:
                o = pl["ow"]
                name = os.path.basename(o["orig"]) if o["kind"] == "ext" else f"track.{o['meta'].get('format', 'srt')}"
                pl["new_backup"] = _store_backup(state_dir, video, pl["lang"], pl["src_file"], name)
                if file_hash(pl["new_backup"]) != pl["sourceHash"]:
                    raise RuntimeError(f"[{pl['lang']}] original changed while backing up")
                if o["kind"] == "emb":
                    o["meta"].update(id=secrets.token_hex(16), originalHash=pl["sourceHash"],
                                     cueCount=pl["stats"]["lines"])
                    pl["prior"] = db.backups(video).get(pl["lang"])
                    db.put_backup(video, pl["lang"], "emb", None, pl["new_backup"], o["meta"], None)
            elif pl["backup"] and pl["ow"]["kind"] == "emb" and not pl["ow"]["meta"].get("id"):
                # Upgrade a legacy backup the next time its track actually needs rewriting.
                pl["prior"] = pl["backup"]
                meta = pl["ow"]["meta"] = dict(pl["backup"]["meta"] or {})
                meta.update(id=secrets.token_hex(16), originalHash=pl["sourceHash"], cueCount=pl["stats"]["lines"])
                db.put_backup(video, pl["lang"], "emb", None, pl["backup"]["backup"], meta, None)
        if emb_plan:
            try:
                out_sig = _remux(video, info, emb, emb_plan, ours_by_lang, cfg, st, vsig0, tmpdir, temp_files, is_playing)
            except Exception as e:
                if isinstance(e, CannotRewrite):
                    db.put_file(video, vsig0, dict(finfo, noRewrite=vsig0), sorted(set(avail) | set(bks)))
                raise
            res.remuxed = True
            vsize = int(out_sig.split(":")[0])
            for b in db.backups(video).values():
                if b["kind"] == "emb" and not b["orphaned"]:
                    db.put_backup(video, b["lang"], "emb", None, b["backup"], dict(b["meta"] or {}, vsize=vsize), None)
        expected_video = out_sig if res.remuxed else vsig0
        publishing = True
        for pl in plan:
            current_lang = lang = pl["lang"]
            old_out = pl["old_out"]
            previous_hash = prev.get(lang, {}).get("colored_hash")
            if pl["mode"] == "external":
                outp = ext_out_path(video, lang, ext_cfg)
                if file_hash(pl["src_file"]) != pl["sourceHash"]:
                    raise RuntimeError(f"[{lang}] subtitle changed while processing")
                tmp = _write_beside(outp, pl["colored"], st, 0o644, temp_files)
                _check_write(video, expected_video, is_playing)
                db.put_output(pl["chash"], lang)
                existed = os.path.lexists(outp)
                if existed and outp == old_out:
                    commit(tmp, outp, (sig(outp), previous_hash))
                elif not publish_new(tmp, outp):
                    raise RuntimeError(f"[{lang}] another file appeared at the subtitle path")
                if sig(video) != expected_video:
                    # Only retract the copy we just published. Never remove a concurrent edit.
                    if not existed:
                        commit(None, outp, (sig(outp), pl["chash"]))
                    raise RuntimeError("video changed while publishing its subtitle")
                pl["stats"]["outputChange"] = os.stat(outp).st_ctime_ns
                res.targets[lang] = {"file": os.path.basename(outp), "new": not existed}
            elif pl["mode"] == "overwrite" and pl["ow"]["kind"] == "ext":
                orig = pl["ow"]["orig"]
                ost = os.stat(orig)
                tmp = _write_beside(orig, pl["colored"], ost, ost.st_mode & 0o777, temp_files)
                written, whash = sig(tmp), file_hash(tmp)      # a rename keeps inode, size and mtime
                old = pl["backup"]
                meta = dict((old or {}).get("meta") or {"hi": pl["hi"]}, whash=whash,
                            originalHash=pl["sourceHash"], cueCount=pl["stats"]["lines"])
                if old:                    # until the swap is done, the file there is still the previous output
                    meta.update(prevWritten=old["written"], prevWhash=(old["meta"] or {}).get("whash"))
                backup = old["backup"] if old else pl["new_backup"]
                if file_hash(backup) != pl["sourceHash"]:
                    raise RuntimeError(f"[{lang}] original backup changed while processing")
                _check_write(video, expected_video, is_playing)
                prior = db.backups(video).get(lang)
                db.put_backup(video, lang, "ext", orig, backup, meta, written)
                try:
                    digest = (old["meta"] or {}).get("whash") if old else pl["sourceHash"]
                    commit(tmp, orig, (pl["ssig"], digest))
                except Exception:
                    if prior:
                        db.put_backup(video, lang, prior["kind"], prior["orig"], prior["backup"],
                                      prior["meta"], prior["written"])
                    else:
                        db.drop_backup(video, lang)
                    raise
                if prior and prior["backup"] != backup:
                    with db.lock:
                        _delete_backup_file(prior["backup"])
                pl["written"] = written
                res.targets[lang] = {"file": os.path.basename(orig)}
            elif pl["mode"] == "embedded":
                res.targets[lang] = {"title": render_title(cfg, lang)}
            if old_out and os.path.lexists(old_out) and (pl["mode"] != "external" or old_out != outp):
                _check_write(video, expected_video, is_playing)
                commit(None, old_out, (sig(old_out), previous_hash))
        current_lang = None
        new_sig = sig(video)
        if new_sig != expected_video:
            raise RuntimeError("video was replaced during processing, check again")
        if res.remuxed:
            luma_add_sig(video, v, cfg, state_dir, new_sig)
            info2 = probe(video)
            finfo.update(ownSig=new_sig, embLangs=emb_langs(video, info2, cfg), pictureOnly=picture_only(video, info2, cfg))
            avail2 = available(video, info2, cfg)
            db.put_file(video, new_sig, finfo, sorted(set(avail2) | set(bks) |
                                                     {pl["lang"] for pl in plan if pl["mode"] == "overwrite"}))
            for pl in emb_plan:
                if pl["mode"] == "overwrite":
                    idx = [s["index"] for s in info2["streams"] if s.get("codec_type") == "subtitle"
                           and tags(s).get(MARK_TAG.lower()) and L.normalize(tags(s).get("language")) == pl["lang"]]
                    if idx:
                        res.targets[pl["lang"]] = {"index": idx[-1]}
        for pl in plan:
            lang = pl["lang"]
            if pl["mode"] == "overwrite":
                o = pl["ow"]
                ssig = pl["written"] if o["kind"] == "ext" else f"emb:{new_sig}"
                src = "external" if o["kind"] == "ext" else "embedded"
            else:
                ssig = sig(pl["extract_to"]) if pl["extract_to"] else \
                    (f"emb:{new_sig}" if pl["ssig"].startswith("emb:") else pl["ssig"])
                src = "external" if pl["extract_to"] else pl["desc"]
            stats = dict(pl["stats"], vsig=new_sig)
            db.put_track(video, lang, src=src, ssig=ssig, status="done", colored_hash=pl["chash"], style=style_fp,
                         stats=stats, err=None)
            res.events.append((lang, "processed", pl["stats"]))
            res.select.append(lang)
        return res
    except Exception as e:
        if current_lang and hasattr(e, "__dict__"):
            e.dimmarr_lang = current_lang
        if not publishing:
            for pl in plan:
                if "prior" not in pl and pl.get("new_backup"):
                    _drop_copy(pl)
        # Only roll back a prepared embedded backup if the old MKV is still in place.
        if not res.remuxed and sig(video) == vsig0:
            with db.lock:
                for pl in plan:
                    if "prior" not in pl:
                        continue
                    prior = pl["prior"]
                    if prior:
                        db.put_backup(video, pl["lang"], prior["kind"], prior["orig"], prior["backup"],
                                      prior["meta"], prior["written"])
                    else:
                        db.drop_backup(video, pl["lang"])
                    if pl.get("new_backup"):
                        _delete_backup_file(pl["new_backup"])
        raise
    finally:
        if "thread" in measuring:
            measuring["thread"].join()         # never leave a measurement running behind a finished job
        for f in temp_files:
            if f and os.path.exists(f):
                os.remove(f)

def undo(video, cfg, db, state_dir, job_langs=None, is_playing=lambda p: False, excluded=()):
    """take Dimmarr's work out of one video: dimmed files and tracks are removed, overwritten originals restored.
    Originals that embedded mode moved to external files stay where they are (they are the untouched originals)."""
    res = Result()
    if not os.path.exists(video):
        raise Skip("file not found")
    if is_playing(video):
        raise Skip("defer:playing")
    st = os.stat(video)
    vsig0 = sig(video)
    info = probe(video)
    v = video_stream(info)
    is_mkv = video.lower().endswith(".mkv")
    def mine(lang):
        return lang not in excluded and (not job_langs or "all" in job_langs or lang in job_langs)
    emb = embedded(info, cfg)
    ours_by_lang = _ours_by_lang(emb)
    avail = available(video, info, cfg)
    relink_backups(video, avail, ours_by_lang, db, state_dir)
    bks = {l: b for l, b in live_backups(video, db, ours_by_lang, is_mkv).items() if mine(l)}
    tracks = db.tracks(video)
    for lang, xs in ours_by_lang.items():
        if not mine(lang) or (bks.get(lang) or {}).get("kind") == "emb":
            continue
        mode = (tracks.get(lang, {}).get("stats") or {}).get("output")
        if (any(x["backupId"] for x in xs) or mode == "overwrite" or
                (not all(x["added"] for x in xs) and lang not in avail and mode != "embedded")):
            raise RuntimeError(f"[{lang}] no verified original for this track, leaving it alone")
    for lang in set(avail) - set(tracks):
        found = adopt_output(video, lang, cfg, {}, db)
        if found:
            tracks[lang] = found
    # never take away the only subtitle in a language: whatever the settings say about which ones to dim
    originals_of = set(bks) | set(available(video, info, dict(cfg, skipForced=False, includeUndetermined=True,
                                                             pictureSubtitles=True)))
    alone = {l for l in set(ours_by_lang) | {l for l, t in tracks.items() if previous_output(video, l, cfg, t) and
                                            os.path.lexists(previous_output(video, l, cfg, t))}
             if mine(l) and l not in originals_of}
    if alone:
        log.warning("  the original %s subtitle is gone: keeping the dimmed one", ", ".join(L.name(l) for l in sorted(alone)))
        wanted_too = mine
        def mine(lang):
            return lang not in alone and wanted_too(lang)
    files = {}
    for lang, track in tracks.items():
        if mine(lang):
            path = previous_output(video, lang, cfg, track)
            if path and os.path.lexists(path):
                _check_output(path, track["colored_hash"])
                files[lang] = (path, sig(path), track["colored_hash"])
    done = set()
    # embedded: drop Dimmarr's tracks, put overwritten originals back
    drop = [x["index"] for l, xs in ours_by_lang.items() if mine(l) for x in xs]
    adds = [b for b in bks.values() if b["kind"] == "emb"]
    tmpdir = os.path.join(state_dir, "tmp"); os.makedirs(tmpdir, exist_ok=True)
    temp_files = []
    try:
        if drop and is_mkv:
            last_end = 0.0
            originals = {}
            for b in adds:
                cues = load_cues(b["backup"], cfg, tmpdir, b["lang"])
                recorded = (tracks.get(b["lang"], {}).get("stats") or {}).get("lines")
                count = (b["meta"] or {}).get("cueCount", recorded)
                if not cues or (count is not None and len(cues) != count):
                    raise RuntimeError(f"[{b['lang']}] incomplete original backup")
                originals[b["lang"]] = cues
                last_end = max([last_end] + [e for _, e, _ in cues])
            out = tmp_beside(video, ".dimmarr.tmp")
            temp_files.append(out)
            cmd = _remux_cmd(video, info, drop, [(b["backup"], (b["meta"] or {}).get("format", "srt")) for b in adds],
                             _read_pictures(video, info, tmpdir, temp_files))
            kept = [x for x in emb if x["index"] not in drop]
            first_new = len(kept)
            if not any(x["ours"] and x["default"] for x in kept):
                for oi, x in enumerate(kept):
                    if x["wasDefault"]:
                        cmd += [f"-disposition:s:{oi}", "+default", f"-metadata:s:s:{oi}", "DIMMARR_DEFAULT="]
            for k, b in enumerate(adds):
                oi, meta = first_new + k, b["meta"] or {}
                cmd += [f"-metadata:s:s:{oi}", f"language={L.code3(b['lang'])}",
                        f"-metadata:s:s:{oi}", f"title={meta.get('title', '')}"]
                flags = [f for f in ("default", "forced") if meta.get(f)] + (["hearing_impaired"] if meta.get("hi") else [])
                cmd += [f"-disposition:s:{oi}", "+".join(flags) or "0"]
            cmd.append(out)
            _mux(cmd)
            restored = probe(out)
            verify(info, restored, len(drop), len(adds), last_end)
            _in_place(out)
            for b, stream in zip(adds, embedded(restored, cfg)[first_new:]):
                lang = b["lang"]
                f = _extract_track(out, stream, lang, tmpdir, temp_files)
                actual = load_cues(f, cfg, tmpdir, lang)
                expected = originals[lang]
                if ((stream["lang"] or "und") != lang or len(actual) != len(expected) or
                        any(abs(a - x) > .011 or abs(z - y) > .011 or text != body
                            for (a, z, text), (x, y, body) in zip(expected, actual))):
                    raise RuntimeError(f"[{lang}] restored subtitle differs from the original")
                verify_backup(b)
            _check_write(video, vsig0, is_playing)
            _own(out, st, st.st_mode & 0o7777)
            out_sig = sig(out)
            commit(out, video, vsig0)
            res.remuxed = True
            if sig(video) != out_sig:
                raise RuntimeError("video changed during undo")
            vsig0 = out_sig
            info = restored
            for l in ours_by_lang:
                if mine(l):
                    done.add(l)
                    res.events.append((l, "undone", {"what": "dimmed track removed" +
                                                     (", original track restored" if l in {b["lang"] for b in adds} else "")}))
            for b in adds:
                remove_backup(db, video, b)
            for b in db.backups(video).values():      # the other languages' backups: the file size changed
                if b["kind"] == "emb" and not b["orphaned"]:
                    db.put_backup(video, b["lang"], "emb", None, b["backup"],
                                  dict(b["meta"] or {}, vsize=int(out_sig.split(":")[0])), None)
            new_sig = sig(video)
            if new_sig == out_sig:
                luma_add_sig(video, v, cfg, state_dir, new_sig)
                info2 = probe(video)
                f = db.file(video) or {}
                finfo = dict(f.get("info") or {}, ownSig=new_sig, embLangs=emb_langs(video, info2, cfg),
                             pictureOnly=picture_only(video, info2, cfg), embFor=emb_rules(cfg))
                db.put_file(video, new_sig, finfo, sorted(set(available(video, info2, cfg)) | set(db.backups(video))))
        # external: remove dimmed files, restore overwritten ones
        for lang, (path, oldsig, digest) in files.items():
            _check_write(video, vsig0, is_playing)
            commit(None, path, (oldsig, digest))
            done.add(lang)
            res.events.append((lang, "undone", {"what": "dimmed file removed"}))
        for b in bks.values():
            if b["kind"] != "ext":
                continue
            orig = b["orig"]
            ost = os.stat(orig)
            tmp = tmp_beside(orig, ".dimmarr.tmp")
            temp_files.append(tmp)
            shutil.copyfile(b["backup"], tmp)
            if file_hash(tmp) != verify_backup(b):
                raise RuntimeError("backup changed during undo")
            _own(tmp, ost, ost.st_mode & 0o777)
            _check_write(video, vsig0, is_playing)
            try:
                commit(tmp, orig, (b["written"], (b["meta"] or {}).get("whash")))
            except RuntimeError:
                raise RuntimeError(f"{os.path.basename(orig)} changed during undo")
            remove_backup(db, video, b)
            done.add(b["lang"])
            res.events.append((b["lang"], "undone", {"what": "original subtitle restored"}))
    finally:
        for f in temp_files:
            if f and os.path.exists(f):
                os.remove(f)
    if not done:
        if alone:
            raise RuntimeError("the original subtitle is gone, so the dimmed one is the only one left "
                               f"({', '.join(L.name(l) for l in sorted(alone))}): not removed")
        raise Skip("nothing to undo")
    avail = available(video, info, cfg)
    for l in done:
        stats = dict(tracks.get(l, {}).get("stats") or {}, undoSource=source_identity(avail, l, cfg, vsig0))
        db.put_track(video, l, status="undone", stats=stats, colored_hash=None, err=None)
        res.select.append(l)
        res.targets[l] = {"any": True}
    return res

def emb_langs(video, info, cfg):
    """languages of the originals inside the video (for the library index; sidecars are listed on every scan)"""
    mkv = video.lower().endswith(".mkv")
    return sorted({x["lang"] or "und" for x in embedded(info, cfg) if _original(x, cfg, mkv)})

def picture_only(video, info, cfg):
    """Keep enough detail in the index to prefer external text over embedded pictures."""
    if not cfg.get("pictureSubtitles"):
        return []
    text = {x["lang"] or "und" for x in embedded(info, cfg) if x["text"] and _original(x, cfg, True)}
    return sorted(set(emb_langs(video, info, cfg)) - text)

def emb_rules(cfg):
    """the settings emb_langs() depends on: the index entry of a file is made again when they change"""
    return [bool(cfg["skipForced"]), bool(cfg["includeUndetermined"]), bool(cfg.get("pictureSubtitles"))]

def tmp_beside(path, suffix):
    """a new, private temporary file next to path (exclusive create: never an existing file or symlink).
    suffix: never that of a video. Sonarr and Radarr take every video file in the folder, hidden ones too, so a scan
    during a remux would put the unfinished file in the episode's place."""
    d, n = os.path.split(path)
    fd, tmp = tempfile.mkstemp(prefix="." + n + ".", suffix=suffix, dir=d)
    os.close(fd)
    return tmp

_RENAME_NOREPLACE = None

def _rename_noreplace(src, target):
    """Linux renameat2(RENAME_NOREPLACE): atomic, never replaces. None when not available here."""
    global _RENAME_NOREPLACE
    if _RENAME_NOREPLACE is False:
        return None
    import ctypes, ctypes.util
    try:
        if _RENAME_NOREPLACE is None:
            libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
            fn = libc.renameat2
            fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
            _RENAME_NOREPLACE = fn
        r = _RENAME_NOREPLACE(-100, os.fsencode(src), -100, os.fsencode(target), 1)   # AT_FDCWD, NOREPLACE
    except (AttributeError, OSError):
        _RENAME_NOREPLACE = False
        return None
    if r == 0:
        return True
    if ctypes.get_errno() == 17:          # EEXIST
        return False
    return None                           # not supported by this filesystem / kernel

def publish_new(src, target):
    """move src to target only if target does not exist yet (no clobber); False when it does"""
    r = _rename_noreplace(src, target)
    if r is not None:
        return r
    try:
        os.link(src, target)
    except FileExistsError:
        return False
    except OSError as e:
        # A separate exists() check followed by rename() can overwrite a newly arrived file.
        raise RuntimeError(f"cannot safely create {target}: {e}") from e
    if not os.path.samefile(src, target):
        raise RuntimeError(f"{src} changed while moving it. Both files have been kept for review.")
    os.unlink(src)
    return True

def add_sidecar(video, name, data):
    """a new subtitle file next to video, owned like the video. Never replaces a file: None when one by that name
    is already there."""
    target = os.path.join(os.path.dirname(video), name)
    if os.path.lexists(target):
        return None
    st = os.stat(video)
    tmp = tmp_beside(target, ".dimmarr.tmp")
    try:
        _save(tmp, data)
        _own(tmp, st, st.st_mode & 0o666)
        sync(tmp)
        return target if publish_new(tmp, target) else None
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)

def commit(out, video, vsig0):
    """replace video with out - but never a file other than the one that was read and verified
    (e.g. a Radarr upgrade that lands in the same second)"""
    old = os.path.join(os.path.dirname(video), "." + os.path.basename(video) + ".dimmarr.old")
    if os.path.lexists(old):
        raise RuntimeError(f"a previous run left {old}; check it and remove it")
    expected = None
    if isinstance(vsig0, tuple):
        vsig0, expected = vsig0
    if out is not None:
        sync(out)
    if not publish_new(video, old):
        raise RuntimeError(f"a previous run left {old}")
    try:
        if os.path.islink(old) or sig(old) != vsig0 or (expected and file_hash(old) != expected):
            raise RuntimeError("file changed during processing")
        if out is None:                  # checked removal of a generated sidecar
            os.unlink(old)
            return
        if not publish_new(out, video):
            raise RuntimeError("video replaced during processing")
    except BaseException:
        if not publish_new(old, video):
            log.error("Could not restore %s (kept as %s)", video, old)
        raise
    sync(os.path.dirname(video))
    # from here on the old file is not needed: under this name the next start deletes it if this one is interrupted
    done = old[:-len(".dimmarr.old")] + ".dimmarr.done"
    os.rename(old, done)
    os.unlink(done)

def _own(path, st, mode):
    try:
        os.chown(path, st.st_uid, st.st_gid)
    except PermissionError:
        pass
    os.chmod(path, mode)

def _remux(video, info, emb, plan, ours_by_lang, cfg, st, vsig0, tmpdir, temp_files, is_playing):
    tid = threading.get_ident()
    langs_new = {pl["lang"] for pl in plan}
    drop = []
    for lang in langs_new:
        drop += [x["index"] for x in ours_by_lang.get(lang, [])]
    drop += [pl["emb_index"] for pl in plan if pl["extract_to"] or (pl["ow"] and pl["emb_index"] is not None)]
    subs = [x for x in emb if x["index"] not in drop]
    sub_files = []
    for pl in plan:
        cp = os.path.join(tmpdir, f"col-{tid}-{pl['lang']}.{pl['fmt']}")
        _save(cp, pl["colored"]); temp_files.append(cp)
        sub_files.append((cp, pl["fmt"]))
    out = tmp_beside(video, ".dimmarr.tmp")
    temp_files.append(out)
    cmd = _remux_cmd(video, info, drop, sub_files, _read_pictures(video, info, tmpdir, temp_files))
    # subtitle output order: kept tracks (input order), then new ones (plan order)
    out_subs = [("old", x) for x in subs] + [("new", pl) for pl in plan]
    dimmed_langs = {x["lang"] for x in subs if x["ours"]} | langs_new
    default_lang = None
    if cfg["defaultTrack"] == "preferred":
        default_lang = next((l for l in cfg["preferredLanguages"] if l in dimmed_langs), None)
    elif cfg["defaultTrack"] == "inherit":
        cur = next((x for x in emb if x["default"]), None)
        if cur and cur["lang"] in dimmed_langs:
            default_lang = cur["lang"]
    for oi, (kind, x) in enumerate(out_subs):
        if kind == "new":
            meta = x["ow"]["meta"] if x["ow"] else None          # overwrite: looks like the original it replaces
            title = meta.get("title", "") if meta else render_title(cfg, x["lang"])
            cmd += [f"-metadata:s:s:{oi}", f"language={L.code3(x['lang'])}",
                    f"-metadata:s:s:{oi}", f"title={title}",
                    f"-metadata:s:s:{oi}", f"{MARK_TAG}=1"]
            if meta:
                cmd += [f"-metadata:s:s:{oi}", "DIMMARR_BACKUP=" + meta["id"]]
            else:
                cmd += [f"-metadata:s:s:{oi}", "DIMMARR_MODE=added"]
            if default_lang is not None:
                is_target = x["lang"] == default_lang
            else:                          # "Don't change": keep the default of the track it replaces / stands for
                is_target = any(o["default"] for o in ours_by_lang.get(x["lang"], [])) or \
                    (x["src_default"] and x["extract_to"] is not None) or bool(meta and meta.get("default"))
            flags = (["default"] if is_target else []) + (["forced"] if meta and meta.get("forced") else []) + \
                (["hearing_impaired"] if x["hi"] else [])
            cmd += [f"-disposition:s:{oi}", "+".join(flags) or "0"]
        elif default_lang:
            is_target = x["ours"] and x["lang"] == default_lang and default_lang not in langs_new
            if is_target and not x["default"]:
                cmd += [f"-disposition:s:{oi}", "+default"]
            elif x["default"] and not is_target:
                cmd += [f"-disposition:s:{oi}", "-default"]     # other flags (forced, SDH) stay
                if not x["ours"]:
                    cmd += [f"-metadata:s:s:{oi}", "DIMMARR_DEFAULT=1"]
    cmd.append(out)
    t = time.time()
    _mux(cmd)
    last_end = max(pl["stats"]["last_end"] for pl in plan)
    checked = probe(out)
    verify(info, checked, len(drop), len(plan), last_end)
    for pl, stream in zip(plan, embedded(checked, cfg)[len(subs):]):
        if pl["ow"]:
            meta = pl["ow"]["meta"]
            backup = pl.get("new_backup") or pl["backup"]["backup"]
            if stream["backupId"] != meta["id"] or file_hash(backup) != meta["originalHash"]:
                raise RuntimeError(f"[{pl['lang']}] replacement or backup verification failed")
        elif not stream["added"]:
            raise RuntimeError(f"[{pl['lang']}] could not verify added track")
    _in_place(out)
    sync(out)                             # takes a while for a big video: the last checks come after it
    _check_write(video, vsig0, is_playing)
    _check_sources(plan)
    for pl in plan:                       # originals go next to the video only once the new MKV is good
        if pl["extract_to"]:
            tmp = tmp_beside(pl["extract_to"], ".dimmarr.tmp")
            temp_files.append(tmp)
            shutil.copyfile(pl["extract_src"], tmp)
            _own(tmp, st, 0o644)
            sync(tmp)
            _check_write(video, vsig0, is_playing)
            if not publish_new(tmp, pl["extract_to"]):
                raise Skip(f"defer:a subtitle file appeared ({os.path.basename(pl['extract_to'])})")
    _own(out, st, st.st_mode & 0o7777)
    out_sig = sig(out)                    # rename/link keep inode, size and mtime
    _check_write(video, vsig0, is_playing)
    if not any(pl["extract_to"] for pl in plan):      # an original was moved out: too late to start over
        _check_sources(plan)
    commit(out, video, vsig0)
    log.info("  remuxed in %.0fs", time.time() - t)
    return out_sig

def verify(before, after, dropped, added, last_cue_end=0.0):
    def count(i, t): return sum(1 for s in i["streams"] if s.get("codec_type") == t)
    for t in ("video", "audio", "attachment"):
        if count(before, t) != count(after, t):
            raise RuntimeError(f"verify: {t} stream count changed")
    if count(after, "subtitle") != count(before, "subtitle") - dropped + added:
        raise RuntimeError("verify: subtitle count wrong")
    d0, d1 = float(before["format"]["duration"]), float(after["format"]["duration"])
    if d1 < d0 - 2 or d1 > max(d0, last_cue_end) + 2:
        raise RuntimeError(f"verify: duration {d0} -> {d1}")
    if int(after["format"]["size"]) < 0.97 * int(before["format"]["size"]):
        raise RuntimeError("verify: output much smaller")
    v0, v1 = video_stream(before), video_stream(after)
    for k in ("codec_name", "width", "height", "pix_fmt", "color_transfer"):
        if v0.get(k) != v1.get(k):
            raise RuntimeError(f"verify: video {k} changed")
    def dv(v): return [sd.get("dv_profile") for sd in v.get("side_data_list", []) if "dv_profile" in sd]
    if dv(v0) != dv(v1):
        raise RuntimeError(f"verify: Dolby Vision config changed {dv(v0)} -> {dv(v1)}")

def preview(video, lang, cfg, db, state_dir):
    """data for the UI chart: brightness over time and the color of every line (no measuring)"""
    info = probe(video)
    v = video_stream(info)
    avail = available(video, info, cfg)
    bk = db.backups(video).get(lang)       # overwritten: the original is in the backup
    if bk and (bk.get("orphaned") or not os.path.exists(bk["backup"] or "")):
        bk = None
    if lang not in avail and not bk:
        raise Skip("no subtitle in that language")
    luma = load_or_measure(video, v, cfg, state_dir, sig(video), measure_ok=False, start=video_start(info))
    if not luma:
        raise Skip("not measured yet - process the file first")
    t0, step, ys, _ = luma
    kind = luma_kind(v)
    tmpdir = os.path.join(state_dir, "tmp"); os.makedirs(tmpdir, exist_ok=True)
    selected = ("bk", {"path": bk["backup"]}) if bk else pick_source(avail[lang], cfg)
    if not selected:
        raise Skip("no eligible subtitle in that language with the current source settings")
    kind_src, x = selected
    temp = []
    try:
        cues = load_cues(x["path"] if kind_src in ("ext", "bk") else _extract_track(video, x, lang, tmpdir, temp),
                         cfg, tmpdir, lang)
    finally:
        for f in temp:
            if os.path.exists(f):
                os.remove(f)
    rows = cue_levels(cues, t0, step, ys, kind, cfg)
    per = max(1, int(round(2.0 / step)))     # one point per ~2 s
    curve = []
    for i in range(0, len(ys), per):
        chunk = ys[i:i + per]
        curve.append([round(t0 + i * step, 1), round(to_nits(statistics.fmean(chunk), kind), 3)])
    return {"kind": KIND_LABEL[kind], "curve": curve, "darkNits": cfg["darkNits"], "brightNits": cfg["brightNits"],
            "lines": [[round(a, 2), round(b, 2), re.sub(r"<[^>]+>", "", t)[:120] or "(picture)", color_for(l_, cfg), round(n, 3)]
                      for a, b, t, l_, n in rows]}
