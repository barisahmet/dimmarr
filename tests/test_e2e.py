"""End-to-end tests on small synthetic videos (needs ffmpeg/ffprobe; CPU decoding).
A 20 s clip: black for 10 s, white for 10 s; one subtitle line in each half."""
import http.cookiejar, json, os, shutil, subprocess, sys, tempfile, threading, time, unittest, urllib.error, urllib.parse, urllib.request
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from pathlib import Path
from unittest.mock import Mock, patch
from dimmarr import config as C, engine as E, integrations as I, mkv as M, pgs as P, web as W
from dimmarr.app import App, PLACEMENT_CHECK
from dimmarr.db import DB
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

def rd(p):
    with open(p, encoding="utf-8") as f:
        return f.read()

def wr(p, s):
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


TMP = tempfile.mkdtemp(prefix="dimmarr-e2e-")
SRC = os.path.join(TMP, "src")

def sh(*cmd):
    subprocess.run(cmd, check=True, capture_output=True)

def srt(lines):
    return "".join(f"{i}\n{a} --> {b}\n{t}\n\n" for i, (a, b, t) in enumerate(lines, 1))

TR = srt([("00:00:01,000", "00:00:03,000", "Karanlıkta bir satır"), ("00:00:04,000", "00:00:05,000", "İkinci"),
          ("00:00:06,000", "00:00:07,000", "Üçüncü"), ("00:00:12,000", "00:00:14,000", "Aydınlıkta bir satır"),
          ("00:00:15,000", "00:00:16,000", "Son")])
ES = srt([("00:00:01,000", "00:00:03,000", "Una línea oscura"), ("00:00:04,000", "00:00:05,000", "dos"),
          ("00:00:06,000", "00:00:07,000", "tres"), ("00:00:12,000", "00:00:14,000", "Una línea clara"), ("00:00:15,000", "00:00:16,000", "fin")])

# TR after a sync: every line a second and a half later, still in the same half of the clip
TR_SYNCED = srt([("00:00:02,500", "00:00:04,500", "Karanlıkta bir satır"), ("00:00:05,500", "00:00:06,500", "İkinci"),
                 ("00:00:07,500", "00:00:08,500", "Üçüncü"), ("00:00:13,500", "00:00:15,500", "Aydınlıkta bir satır"),
                 ("00:00:16,500", "00:00:17,500", "Son")])

def setUpModule():
    os.makedirs(SRC)
    with open(f"{SRC}/es.srt", "w") as f:
        f.write(ES)
    with open(f"{SRC}/tr.srt", "w") as f:
        f.write(TR)
    sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=320x180:r=25:d=10", "-f", "lavfi",
       "-i", "color=c=white:s=320x180:r=25:d=10", "-f", "lavfi", "-i", "sine=f=440:d=20",
       "-filter_complex", "[0][1]concat=n=2:v=1[v]", "-map", "[v]", "-map", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
       "-c:a", "aac", f"{SRC}/plain.mkv")
    sh("ffmpeg", "-v", "error", "-i", f"{SRC}/plain.mkv", "-i", f"{SRC}/es.srt", "-map", "0", "-map", "1", "-c", "copy",
       "-c:s", "srt", "-metadata:s:s:0", "language=spa", "-disposition:s:0", "default", f"{SRC}/emb_es.mkv")
    sh("ffmpeg", "-v", "error", "-i", f"{SRC}/plain.mkv", "-c", "copy", f"{SRC}/plain.mp4")

def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)

def probe(p):
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", p],
                                     capture_output=True, text=True, check=True).stdout)

def subs(p):
    return [s for s in probe(p)["streams"] if s["codec_type"] == "subtitle"]

def tg(s):
    return {k.lower(): v for k, v in s.get("tags", {}).items()}

def extract(p, idx, ext="srt"):
    out = os.path.join(TMP, "x." + ext)
    sh("ffmpeg", "-v", "error", "-y", "-i", p, "-map", f"0:{idx}", "-c:s", "copy", out)
    with open(out, encoding="utf-8") as f:
        return f.read()


def write_sup(path, sets):
    """a tiny picture subtitle file (PGS). sets: [(seconds, shown, brightness of the text 16..235)] in file order;
    a shown set draws an 8x4 block, the others clear the screen. Brightness None: a "normal" set without a palette
    (the picture on screen changes and keeps its colors); negative: a "normal" set that sends only the text color;
    a fourth value "again": an acquisition point (the whole picture once more, for players that jump in)."""
    import struct
    out = bytearray()
    def seg(t, kind, payload):
        out.extend(b"PG" + struct.pack(">IIBH", round(t * 90000), 0, kind, len(payload)) + payload)
    for n, (t, shown, y, *how) in enumerate(sets):
        obj = struct.pack(">HBBHH", 0, 0, 0, 100, 150) if shown else b""
        fresh = shown and y is not None and y > 0
        seg(t, 0x16, struct.pack(">HHBHBBBB", 320, 180, 0x10, n, (0x40 if how else 0x80) if fresh else 0, 0, 0, 1 if shown else 0) + obj)
        seg(t, 0x17, struct.pack(">BBHHHH", 1, 0, 100, 150, 8, 4))
        if fresh:
            seg(t, 0x14, bytes([0, 0, 0, 16, 128, 128, 0, 1, y, 128, 128, 255, 2, 16, 128, 128, 255]))   # clear, text, outline
        elif y is not None and y < 0:
            seg(t, 0x14, bytes([0, 1, 1, -y, 128, 128, 255]))
        if shown:
            rle = bytes([0, 0x88, 1, 0, 0]) * 4                                  # four lines of eight pixels of color 1
            seg(t, 0x15, struct.pack(">HBB", 0, 0, 0xC0) + (len(rle) + 4).to_bytes(3, "big") + struct.pack(">HH", 8, 4) + rle)
        seg(t, 0x80, b"")
    with open(path, "wb") as f:
        f.write(out)

def packets(p, stream):
    """[(time, size)] of one stream's packets, in the order they sit in the file"""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", str(stream), "-show_entries", "packet=pts_time,size",
                        "-of", "csv=p=0", p], capture_output=True, text=True, check=True)
    return [tuple(l.split(",")[:2]) for l in r.stdout.split()]


def pictures(p, stream):
    """[(seconds, brightness of the text, of the outline, how solid the text is)] of the pictures in a PGS track"""
    out = os.path.join(TMP, "x.sup")
    sh("ffmpeg", "-v", "error", "-y", "-i", p, "-map", f"0:{stream}", "-c", "copy", *E.SUB_TIMES, out)
    with open(out, "rb") as f:
        data = f.read()
    return [(round(t, 2), data[pals[0][0] + 6], data[pals[0][0] + 11], data[pals[0][0] + 9])
            for t, shown, fresh, pals in P._sets(data) if shown and fresh]

# pictures like the lines of TR: three over the black half of the clip, two over the white half
PICS = [(0, False, 0), (1, True, 235), (3, False, 0), (4, True, 235), (5, False, 0), (6, True, 235), (7, False, 0),
        (12, True, 235), (14, False, 0), (15, True, 235), (16, False, 0)]
DARK = 16 + round(219 * 0x48 / 255)        # white text times the darkest color (#484848)


def places(p, stream):
    """[(time of a packet, time of the last picture packet before it in the file)]: where a track's packets sit"""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "packet=stream_index,pts_time,pos", "-of", "csv=p=0", p],
                       capture_output=True, text=True, check=True)
    rows = sorted((int(pos), int(i), float(t)) for i, t, pos in (l.split(",")[:3] for l in r.stdout.split()) if t != "N/A")
    out, last = [], 0.0
    for _, i, t in rows:
        if i == 0:
            last = t
        elif i == stream:
            out.append((t, last))
    return out


class Engine(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(dir=TMP)
        self.state = os.path.join(self.d, "state")
        self.lib = os.path.join(self.d, "lib", "Show", "Season 1")
        os.makedirs(self.lib); os.makedirs(self.state)
        self.db = DB(os.path.join(self.state, "db"))
        self.cfg = C.defaults()
        self.cfg.update(settleSeconds=0, gpu="cpu", outputMode="embedded", measureMode="full")

    def tearDown(self):
        self.db.c.close()

    def video(self, src="plain.mkv", name="Show - S01E01.mkv", tr=True):
        v = os.path.join(self.lib, name)
        shutil.copy(f"{SRC}/{src}", v)
        if tr:
            shutil.copy(f"{SRC}/tr.srt", os.path.splitext(v)[0] + ".tr.srt")
        return v

    def run_(self, v, **kw):
        return E.process(v, self.cfg, self.db, self.state, style_fp="fp", **kw)

    def pic_video(self, sets=PICS, name="Movie (2020).mkv", lang="eng", tr=False):
        """a video with one picture subtitle track"""
        sup, v = os.path.join(self.d, "pic.sup"), os.path.join(self.lib, name)
        write_sup(sup, sets)
        sh("ffmpeg", "-v", "error", "-y", "-i", f"{SRC}/plain.mkv", "-i", sup, "-map", "0", "-map", "1", "-c", "copy",
           *E.SUB_TIMES, "-metadata:s:s:0", f"language={lang}", "-metadata:s:s:0", "title=Disc", v)
        if tr:
            shutil.copy(f"{SRC}/tr.srt", os.path.splitext(v)[0] + ".tr.srt")
        return v

    def test_01_external_to_embedded(self):
        v = self.video()
        a0 = [s for s in probe(v)["streams"] if s["codec_type"] == "audio"]
        res = self.run_(v)
        self.assertTrue(res.remuxed)
        self.assertEqual([e[:2] for e in res.events], [("tr", "processed")])
        s = subs(v)
        self.assertEqual(len(s), 1)
        self.assertEqual((tg(s[0])["language"], tg(s[0])["title"], tg(s[0])["dimmarr"]), ("tur", "Dimmed", "1"))
        self.assertFalse(s[0]["disposition"]["default"], "inherit: nothing was default before")
        txt = extract(v, s[0]["index"])
        self.assertIn('<font color="#484848"><b>Karanlıkta bir satır</b></font>', txt)
        self.assertIn("<b>Aydınlıkta bir satır</b>", txt)
        self.assertNotIn("font", txt.split("Aydınlıkta")[1].split("\n")[0])
        self.assertEqual(len([x for x in probe(v)["streams"] if x["codec_type"] == "audio"]), len(a0))
        self.assertTrue(os.path.exists(os.path.splitext(v)[0] + ".tr.srt"), "original stays")
        self.assertEqual([f for f in os.listdir(self.lib) if f.startswith(".")], [], "no temp files left")
        # unchanged -> nothing to do, file untouched
        sig = E.sig(v)
        with self.assertRaises(E.Skip):
            self.run_(v)
        self.assertEqual(E.sig(v), sig)
        # a re-downloaded subtitle with the same text: checked, but not remuxed
        os.utime(os.path.splitext(v)[0] + ".tr.srt")
        res = self.run_(v, force=True)
        self.assertFalse(res.remuxed); self.assertEqual(res.events[0][1], "unchanged"); self.assertEqual(E.sig(v), sig)
        # a different subtitle: the dimmed track is replaced, never duplicated
        with open(os.path.splitext(v)[0] + ".tr.srt", "w") as f:
            f.write(TR.replace("Son", "Bitti"))
        res = self.run_(v, force=True)
        self.assertTrue(res.remuxed)
        s = subs(v)
        self.assertEqual(len(s), 1)
        self.assertIn("Bitti", extract(v, s[0]["index"]))

    def test_02_all_languages_default_and_extract(self):
        v = self.video("emb_es.mkv")
        self.cfg.update(defaultTrack="preferred", preferredLanguages=["tr", "es"], originalHandling="extract",
                        trackTitle="{language} Dimmed")
        res = self.run_(v)
        self.assertEqual(sorted(e[0] for e in res.events), ["es", "tr"])
        s = subs(v)
        titles = {tg(x)["title"]: x for x in s}
        self.assertEqual(set(titles), {"Spanish Dimmed", "Turkish Dimmed"}, "embedded Spanish original moved out")
        self.assertTrue(titles["Turkish Dimmed"]["disposition"]["default"])
        self.assertFalse(titles["Spanish Dimmed"]["disposition"]["default"], "the old Spanish default was moved")
        ext = os.path.splitext(v)[0] + ".es.srt"
        self.assertTrue(os.path.exists(ext))
        self.assertIn("Una línea oscura", rd(ext))
        self.assertNotIn("font", rd(ext), "the extracted original is the original")
        # second run: the extracted file is now the source, same text -> no remux
        with self.assertRaises(E.Skip):
            self.run_(v)

    def test_03_preferred_only_and_job_override(self):
        v = self.video("emb_es.mkv")
        self.cfg.update(languageMode="preferred", preferredLanguages=["tr"])
        res = self.run_(v)
        self.assertEqual([e[0] for e in res.events], ["tr"])
        self.assertEqual(len(subs(v)), 2, "Spanish original kept, Turkish dimmed added")
        res = self.run_(v, job_langs=["es"])
        self.assertEqual([e[0] for e in res.events], ["es"])
        s = subs(v)
        self.assertEqual(len(s), 3)
        self.assertEqual(sorted(tg(x)["language"] for x in s if tg(x).get("dimmarr")), ["spa", "tur"], "Turkish kept")
        self.assertTrue(next(x for x in s if tg(x).get("dimmarr") is None)["disposition"]["default"] is not None)

    def test_04_inherit_default(self):
        v = self.video("emb_es.mkv", tr=False)
        res = self.run_(v)
        self.assertEqual([e[0] for e in res.events], ["es"])
        d = {tg(x).get("title", ""): x["disposition"]["default"] for x in subs(v)}
        self.assertEqual(d, {"": 0, "Dimmed": 1}, "default moves from the Spanish original to its dimmed version")

    def test_05_external_output(self):
        v = self.video()
        self.cfg.update(outputMode="external")
        sig = E.sig(v)
        res = self.run_(v)
        self.assertFalse(res.remuxed)
        self.assertEqual(E.sig(v), sig, "video untouched")
        out = os.path.splitext(v)[0] + ".tr.dimmed.srt"
        self.assertIn('<font color="#484848">', rd(out))
        self.assertFalse(any(x["lang"] == "tr" and x["ours"] is False and x["path"] == out for x in E.sidecars(v, self.cfg)))
        with self.assertRaises(E.Skip):
            self.run_(v)
        self.cfg.update(outputFormat="vtt")
        self.run_(v, force=True)
        self.assertTrue(rd(os.path.splitext(v)[0] + ".tr.dimmed.vtt").startswith("WEBVTT"))

    def test_06_mp4_gets_external(self):
        v = self.video("plain.mp4", "Movie.mp4")
        sig = E.sig(v)
        res = self.run_(v)
        self.assertFalse(res.remuxed); self.assertEqual(E.sig(v), sig)
        self.assertTrue(os.path.exists(os.path.splitext(v)[0] + ".tr.dimmed.srt"))

    def test_07_ass_output(self):
        v = self.video()
        self.cfg.update(outputFormat="ass", assFont="Verdana")
        self.run_(v)
        s = subs(v)
        self.assertEqual(s[0]["codec_name"], "ass")
        self.assertIn("Style: Default,Verdana", extract(v, s[0]["index"], "ass"))

    def test_08_failure_leaves_library_untouched(self):
        v = self.video()
        sig = E.sig(v)
        orig = E.verify
        E.verify = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("verify: simulated"))
        try:
            with self.assertRaises(RuntimeError):
                self.run_(v)
        finally:
            E.verify = orig
        self.assertEqual(E.sig(v), sig)
        self.assertEqual([f for f in os.listdir(self.lib) if f.startswith(".")], [])
        self.assertEqual(os.listdir(os.path.join(self.state, "tmp")), [])

    def test_09_defer_rules(self):
        v = self.video()
        c = dict(self.cfg, settleSeconds=300)
        with self.assertRaisesRegex(E.Skip, "defer:recently"):
            E.process(v, c, self.db, self.state)
        os.utime(v, (4070908800, 4070908800))           # mtime in 2099: treated as settled
        E.process(v, c, self.db, self.state)
        with self.assertRaisesRegex(E.Skip, "defer:playing"):
            E.process(v, self.cfg, self.db, self.state, force=True, is_playing=lambda p: True)

    def test_10_subfolder_and_minimum(self):
        v = self.video(tr=False)
        os.makedirs(os.path.join(self.lib, "Subs"))
        shutil.copy(f"{SRC}/tr.srt", os.path.join(self.lib, "Subs", "Show - S01E01.tr.srt"))
        res = self.run_(v)
        self.assertEqual([e[:2] for e in res.events], [("tr", "processed")])
        v2 = self.video(name="Show - S01E02.mkv", tr=False)
        with open(os.path.splitext(v2)[0] + ".tr.srt", "w") as f:
            f.write(srt([("00:00:01,000", "00:00:02,000", "tek")]))
        res = self.run_(v2)
        self.assertEqual(res.events[0][1], "skipped")
        self.assertEqual(subs(v2), [])

    def test_11_luma_cache_reused(self):
        v = self.video()
        res = self.run_(v)
        self.assertFalse(res.events[0][2]["cached"])
        with open(os.path.splitext(v)[0] + ".tr.srt", "w") as f:
            f.write(TR.replace("Son", "Yeni"))
        res = self.run_(v, force=True)
        self.assertTrue(res.events[0][2]["cached"], "brightness measured once per video")

    def test_13_flags_kept_when_default_moves(self):
        v = os.path.join(self.lib, "Flags.mkv")
        sh("ffmpeg", "-v", "error", "-i", f"{SRC}/plain.mkv", "-i", f"{SRC}/es.srt", "-i", f"{SRC}/tr.srt", "-map", "0",
           "-map", "1", "-map", "2", "-c", "copy", "-c:s", "srt", "-metadata:s:s:0", "language=spa", "-metadata:s:s:1",
           "language=eng", "-disposition:s:0", "default", "-disposition:s:1", "forced+hearing_impaired", v)
        self.cfg.update(defaultTrack="preferred", preferredLanguages=["es"], skipForced=True)
        self.run_(v)
        d = {(tg(x)["language"], tg(x).get("title", "")): x["disposition"] for x in subs(v)}
        self.assertEqual(d[("spa", "Dimmed")]["default"], 1)
        self.assertEqual(d[("spa", "")]["default"], 0)
        self.assertEqual((d[("eng", "")]["forced"], d[("eng", "")]["hearing_impaired"]), (1, 1), "other flags untouched")
        self.assertNotIn(("eng", "Dimmed"), d, "forced subtitles are skipped")

    def test_14_job_output_and_existing_form(self):
        v = self.video()
        res = self.run_(v, output="external")
        self.assertFalse(res.remuxed)
        out = os.path.splitext(v)[0] + ".tr.dimmed.srt"
        self.assertTrue(os.path.exists(out)); self.assertEqual(subs(v), [])
        self.assertEqual(res.targets, {"tr": {"file": os.path.basename(out), "new": True}})
        res = self.run_(v, output="embedded", force=True)          # already dimmed as a file: updated there
        self.assertFalse(res.remuxed); self.assertEqual(subs(v), [])
        v2 = self.video(name="Show - S01E02.mkv")
        self.run_(v2, output="embedded")
        res = self.run_(v2, output="external", force=True)         # already a track: stays a track
        self.assertFalse(os.path.exists(os.path.splitext(v2)[0] + ".tr.dimmed.srt"))
        self.assertEqual(len([s for s in subs(v2) if tg(s).get("dimmarr")]), 1)

    def test_15_overwrite_file_and_undo(self):
        v = self.video()
        orig = os.path.splitext(v)[0] + ".tr.srt"
        sig_v = E.sig(v)
        res = self.run_(v, output="overwrite")
        self.assertFalse(res.remuxed); self.assertEqual(E.sig(v), sig_v, "the video is not touched")
        self.assertEqual(sorted(os.listdir(self.lib)), ["Show - S01E01.mkv", "Show - S01E01.tr.srt"], "only one subtitle")
        self.assertIn('<font color="#484848">', rd(orig))
        b = self.db.backups(v)["tr"]
        self.assertEqual(rd(b["backup"]), TR); self.assertTrue(b["backup"].startswith(self.state))
        self.assertEqual(res.targets, {"tr": {"file": os.path.basename(orig)}})
        with self.assertRaises(E.Skip):                           # the overwritten file is not taken for a new original
            self.run_(v)
        self.run_(v, force=True)                                   # redone from the backup, not from the dimmed text
        self.assertNotIn("<font color=\"#484848\"><b><font", rd(orig))
        # Bazarr downloads a better subtitle: that is the new original
        wr(orig, TR.replace("Son", "Bitti"))
        self.run_(v)
        self.assertIn("Bitti", rd(self.db.backups(v)["tr"]["backup"]))
        self.assertIn("<b>Bitti</b>", rd(orig))
        res = E.undo(v, self.cfg, self.db, self.state)
        self.assertEqual(rd(orig), TR.replace("Son", "Bitti"))
        self.assertEqual(self.db.backups(v), {})
        self.assertEqual(os.listdir(os.path.join(self.state, "backups")), [])
        self.assertEqual(self.db.tracks(v)["tr"]["status"], "undone")
        with self.assertRaises(E.Skip):
            E.undo(v, self.cfg, self.db, self.state)

    def test_16_overwrite_track_and_undo(self):
        self.cfg.update(overwriteEmbedded="replace")
        v = self.video("emb_es.mkv", tr=False)
        self.cfg.update(languageMode="all")
        res = self.run_(v, output="overwrite")
        self.assertTrue(res.remuxed)
        s = subs(v)
        self.assertEqual(len(s), 1, "the original track is replaced, not joined")
        self.assertEqual((tg(s[0])["language"], tg(s[0]).get("dimmarr"), tg(s[0]).get("title", "")), ("spa", "1", ""))
        self.assertTrue(s[0]["disposition"]["default"], "keeps the original's default flag")
        self.assertIn("<font", extract(v, s[0]["index"]))
        self.assertEqual(res.targets, {"es": {"index": s[0]["index"]}})
        self.assertEqual(os.listdir(self.lib), ["Show - S01E01.mkv"])
        b = self.db.backups(v)["es"]
        self.assertIn("Una línea oscura", rd(b["backup"])); self.assertNotIn("<font", rd(b["backup"]))
        with self.assertRaises(E.Skip):
            self.run_(v)
        self.run_(v, force=True)                                   # from the backup: still one track
        self.assertEqual(len(subs(v)), 1)
        res = E.undo(v, self.cfg, self.db, self.state)
        self.assertTrue(res.remuxed)
        s = subs(v)
        self.assertEqual(len(s), 1); self.assertIsNone(tg(s[0]).get("dimmarr"))
        self.assertEqual(tg(s[0])["language"], "spa"); self.assertTrue(s[0]["disposition"]["default"])
        self.assertNotIn("<font", extract(v, s[0]["index"]))
        self.assertEqual(self.db.backups(v), {})

    def test_16b_overwrite_leaves_video_by_default(self):
        v = self.video("emb_es.mkv", tr=False)
        self.cfg.update(languageMode="all")
        s0 = E.sig(v)
        res = self.run_(v, output="overwrite")
        self.assertFalse(res.remuxed); self.assertEqual(E.sig(v), s0)
        self.assertTrue(os.path.exists(os.path.splitext(v)[0] + ".es.dimmed.srt"))
        self.assertEqual(self.db.backups(v), {})

    def test_17_undo_embedded_and_external(self):
        v = self.video()
        self.run_(v, output="embedded")
        res = E.undo(v, self.cfg, self.db, self.state)
        self.assertTrue(res.remuxed); self.assertEqual(subs(v), [])
        self.assertTrue(os.path.exists(os.path.splitext(v)[0] + ".tr.srt"), "the original stays")
        v2 = self.video(name="Show - S01E02.mkv")
        self.run_(v2, output="external")
        res = E.undo(v2, self.cfg, self.db, self.state)
        self.assertFalse(res.remuxed)
        self.assertFalse(os.path.exists(os.path.splitext(v2)[0] + ".tr.dimmed.srt"))

    def test_18_overwrite_survives_copies_moves_and_keeps_preview(self):
        v = self.video()
        orig = os.path.splitext(v)[0] + ".tr.srt"
        self.run_(v, output="overwrite")
        dimmed = rd(orig)
        shutil.copy(orig, orig + ".x"); os.remove(orig); os.rename(orig + ".x", orig)   # new inode, same content
        os.utime(orig, (1, 1))
        with self.assertRaises(E.Skip):
            self.run_(v)                                           # still recognised as Dimmarr's file
        self.assertIn("tr", self.db.backups(v))
        self.assertEqual(rd(orig), dimmed)
        os.rename(orig, orig + ".away")                           # missing for a while: the backup is kept
        try:
            self.run_(v)
        except E.Skip:
            pass
        self.assertIn("tr", self.db.backups(v))
        os.rename(orig + ".away", orig)
        d = E.preview(v, "tr", self.cfg, self.db, self.state)
        self.assertEqual(len(d["lines"]), 5); self.assertNotIn("font", d["lines"][0][2])
        v2 = self.video("emb_es.mkv", name="Show - S01E02.mkv", tr=False)
        self.cfg.update(languageMode="all")
        self.run_(v2, output="overwrite")
        self.assertEqual(len(E.preview(v2, "es", self.cfg, self.db, self.state)["lines"]), 5)

    def test_19_failed_overwrite_keeps_original(self):
        v = self.video()
        orig = os.path.splitext(v)[0] + ".tr.srt"
        real = E.commit
        def boom(out, target, s0):
            if target == orig:
                wr(orig, TR.replace("Son", "Bazarr"))             # Bazarr writes a new file at the last moment
            return real(out, target, s0)
        E.commit = boom
        try:
            with self.assertRaises(RuntimeError):
                self.run_(v, output="overwrite")
        finally:
            E.commit = real
        self.assertIn("Bazarr", rd(orig), "Bazarr's file is never overwritten")
        self.assertNotIn("<font", rd(orig))
        self.run_(v, output="overwrite")                           # now that one is the original
        self.assertIn("Bazarr", rd(self.db.backups(v)["tr"]["backup"]))

    def test_20_moved_into_subs_and_same_second_edit(self):
        v = self.video()
        orig = os.path.splitext(v)[0] + ".tr.srt"
        self.run_(v, output="overwrite")
        first = self.db.backups(v)["tr"]["backup"]
        os.makedirs(os.path.join(self.lib, "Subs"))
        moved = os.path.join(self.lib, "Subs", os.path.basename(orig))
        os.rename(orig, moved)                                     # Bazarr/user moves it into Subs
        try:
            self.run_(v, output="overwrite")
        except E.Skip:
            pass
        b = self.db.backups(v)["tr"]
        self.assertEqual((b["orig"], b["backup"]), (moved, first), "the dimmed file is not taken for an original")
        self.assertEqual(rd(first), TR)
        st = os.stat(moved)                    # Bazarr writes a new original in place: same size, same second
        new = TR.replace("Son", "Sox")
        new += " " * (st.st_size - len(new.encode()))
        with open(moved, "r+", encoding="utf-8") as f:
            f.write(new)
        os.utime(moved, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertEqual(E.sig(moved), self.db.backups(v)["tr"]["written"], "looks identical by size/time/inode")
        self.run_(v, output="overwrite")
        self.assertEqual(rd(self.db.backups(v)["tr"]["backup"]), new, "the content shows it is a new original")

    def test_23_measuring_in_parts_gives_the_same_timeline(self):
        v = self.video()
        whole = E.measure(v, dict(self.cfg, decoders=1), 20.0)
        keep = E.PART_MIN_SECONDS
        E.PART_MIN_SECONDS = 2
        try:
            parts = E.measure(v, dict(self.cfg, decoders=3), 20.0)
        finally:
            E.PART_MIN_SECONDS = keep
        self.assertEqual(len(parts[2]), len(whole[2]))
        self.assertIn(len(whole[2]), (80, 81), "20 seconds at 4 samples per second (older ffmpeg adds the very last frame)")
        self.assertLess(max(abs(a - b) for a, b in zip(parts[2], whole[2])), 1.0)
        self.assertLess(whole[2][8], 30); self.assertGreater(whole[2][60], 200)      # black, then white

    def test_27_picture_format_changes_in_the_middle(self):
        # the last seconds of a film can have another size or color description (a tacked-on logo); ffmpeg then
        # builds its filters again, which used to empty the measurement
        a, b, both, v = (os.path.join(self.d, n) for n in ("a.ts", "b.ts", "both.ts", "changing.mkv"))
        sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=white:s=320x180:r=25:d=16", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", "-f", "mpegts", a)
        sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:r=25:d=4", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", "-output_ts_offset", "16", "-f", "mpegts", b)
        with open(both, "wb") as f:
            for part in (a, b):
                with open(part, "rb") as g:
                    f.write(g.read())
        sh("ffmpeg", "-v", "error", "-i", both, "-c", "copy", v)
        t0, step, ys = E.measure(v, dict(self.cfg, measureMode="full"), 20.0)
        self.assertGreater(len(ys), 70, "both parts are there")
        self.assertGreater(ys[8], 200); self.assertLess(ys[-2], 30)                 # white, then black

    def test_28_video_with_subtitle_packets_out_of_order_is_not_rewritten(self):
        # some discs deliver a picture subtitle ahead of its time and MKV files made from them keep that order;
        # ffmpeg cannot copy such a track without moving the lines that follow the early one
        sup, v = os.path.join(self.d, "pic.sup"), self.video()
        write_sup(sup, [(0, False, 0), (1, True, 235), (3, False, 0), (12, True, 235), (4, True, 235), (5, False, 0),
                        (6, True, 235), (7, False, 0), (14, False, 0), (15, True, 235), (16, False, 0)])   # 12 s sits early
        sh("ffmpeg", "-v", "error", "-y", "-i", f"{SRC}/plain.mkv", "-i", sup, "-map", "0", "-map", "1", "-c", "copy",
           *E.SUB_TIMES, "-metadata:s:s:0", "language=eng", v)
        pic = subs(v)[0]["index"]
        before = packets(v, pic)
        self.assertEqual([float(t) for t, _ in before], [0, 1, 3, 12, 4, 5, 6, 7, 14, 15, 16], "the test video is as described")
        plain = os.path.join(self.d, "plain-copy.mkv")
        sh("ffmpeg", "-v", "error", "-i", v, "-map", "0", "-c", "copy", plain)
        self.assertNotEqual(packets(plain, pic), before, "what ffmpeg does to it")
        with self.assertRaises(E.CannotRewrite):
            E._mux(["ffmpeg", "-v", "warning", "-nostdin", "-y", "-i", v, "-map", "0", "-c", "copy", plain])
        sig = E.sig(v)
        with self.assertLogs("dimmarr.engine", "WARNING"):
            res = self.run_(v)                              # asked for a track inside the video
        self.assertFalse(res.remuxed)
        self.assertEqual(E.sig(v), sig, "the video is left alone")
        out = os.path.splitext(v)[0] + ".tr.dimmed.srt"
        self.assertIn("Karanlıkta", rd(out), "the dimmed subtitle is a file next to it instead")
        self.assertEqual(res.events[0][2]["output"], "external")
        self.assertEqual([f for f in os.listdir(self.lib) if f.startswith(".")], [], "no temp files left")
        with self.assertNoLogs("dimmarr.engine", "WARNING"):   # remembered: no second try at writing the video
            with self.assertRaises(E.Skip):
                self.run_(v)
            wr(os.path.splitext(v)[0] + ".tr.srt", TR.replace("Son", "Sonuncu"))
            self.assertFalse(self.run_(v).remuxed)
        self.assertIn("Sonuncu", rd(out))
        # taking a track out of such a video keeps the times (what a dimmed copy is made from)
        x = os.path.join(self.d, "x.sup")
        sh("ffmpeg", "-v", "error", "-y", "-i", v, "-map", f"0:{pic}", "-c", "copy", *E.SUB_TIMES, x)
        times = [float(t) for t, _ in packets(x, 0)]        # (in a .sup file every part of a picture is a packet)
        self.assertEqual([t for n, t in enumerate(times) if n == 0 or t != times[n - 1]], [float(t) for t, _ in before])

    def test_29_video_that_does_not_start_at_zero(self):
        v = self.video(tr=False)
        sh("ffmpeg", "-v", "error", "-y", "-i", f"{SRC}/plain.mkv", "-c", "copy", "-output_ts_offset", "3", v)
        first = float(packets(v, 0)[0][0])                  # 3 s, give or take what the ffmpeg at hand adds for the sound
        self.assertAlmostEqual(first, 3.0, delta=0.1, msg="the test video is as described")
        # in the file's own time the picture is black until 13 s (counted from its first frame: until 10 s)
        wr(os.path.splitext(v)[0] + ".tr.srt", srt([("00:00:04,000", "00:00:05,000", "bir"), ("00:00:06,000", "00:00:07,000", "iki"),
                                                    ("00:00:08,000", "00:00:09,000", "üç"), ("00:00:10,500", "00:00:12,500", "hâlâ karanlık"),
                                                    ("00:00:15,000", "00:00:16,000", "aydınlık")]))
        self.run_(v)
        track = subs(v)[0]["index"]
        self.assertEqual((float(packets(v, 0)[0][0]), float(packets(v, track)[0][0])), (first, 4.0),
                         "picture and subtitle both stay where they were")
        out = os.path.join(self.d, "dimmed.srt")
        sh("ffmpeg", "-v", "error", "-y", "-i", v, "-map", f"0:{track}", "-c", "copy", *E.SUB_TIMES, out)
        self.assertIn('00:00:10,500 --> 00:00:12,500\n<font color="#484848"><b>hâlâ karanlık</b></font>', rd(out),
                      "colored for the scene it is shown over")
        self.assertIn("\n<b>aydınlık</b>", rd(out))
        v2 = self.video(name="Show - S01E02.mkv", tr=False)         # the same with the original inside the video
        sh("ffmpeg", "-v", "error", "-y", "-i", f"{SRC}/emb_es.mkv", "-map", "0", "-c", "copy", "-output_ts_offset", "3", v2)
        self.cfg["originalHandling"] = "keep"
        E.process(v2, self.cfg, self.db, self.state, job_langs=["es"], style_fp="fp")
        a, b = subs(v2)
        self.assertEqual([t for t, _ in packets(v2, b["index"])], [t for t, _ in packets(v2, a["index"])],
                         "the dimmed track has the times of the track it was made from")

    def test_30_picture_subtitles(self):
        v = self.pic_video()
        with self.assertRaises(E.Skip, msg="off unless asked for"):
            self.run_(v)
        self.cfg["pictureSubtitles"] = True
        orig = subs(v)[0]["index"]
        before = packets(v, orig)
        res = self.run_(v)
        self.assertTrue(res.remuxed)
        self.assertEqual([e[:2] for e in res.events], [("en", "processed")])
        a, b = subs(v)
        self.assertEqual((a["codec_name"], b["codec_name"]), ("hdmv_pgs_subtitle",) * 2)
        self.assertEqual((tg(b)["language"], tg(b)["title"], tg(b)["dimmarr"], tg(a)["title"]), ("eng", "Dimmed", "1", "Disc"))
        self.assertEqual(packets(v, a["index"]), before, "the original track is exactly as it was")
        self.assertEqual(pictures(v, a["index"]), [(t, 235, 16, 255) for t in (1, 4, 6, 12, 15)])
        self.assertEqual(pictures(v, b["index"]), [(1, DARK, 16, 255), (4, DARK, 16, 255), (6, DARK, 16, 255),
                                                   (12, 235, 16, 255), (15, 235, 16, 255)],
                         "dark scene: darker text; outline and transparency untouched; bright scene: as it was")
        self.assertEqual([p[0] for p in packets(v, b["index"])], [p[0] for p in before], "and at the same times")
        self.assertEqual(res.events[0][2]["lines"], 5)
        with self.assertRaises(E.Skip):
            self.run_(v)                                   # up to date
        self.assertEqual(E.preview(v, "en", self.cfg, self.db, self.state)["lines"][0][2:4], ["(picture)", "#484848"])
        self.assertTrue(E.undo(v, self.cfg, self.db, self.state).remuxed)
        self.assertEqual(len(subs(v)), 1)
        self.assertEqual(packets(v, subs(v)[0]["index"]), before)

    def test_31_text_comes_before_pictures(self):
        self.cfg["pictureSubtitles"] = True
        v = self.pic_video(lang="tur", tr=True)             # Turkish as pictures and as a text file
        self.run_(v)
        self.assertEqual([x["codec_name"] for x in subs(v)], ["hdmv_pgs_subtitle", "subrip"], "the text was dimmed")
        v2 = self.pic_video(name="Other (2021).mkv", tr=True)      # English pictures, Turkish text: both in one go
        res = self.run_(v2)
        self.assertEqual(sorted(e[0] for e in res.events), ["en", "tr"])
        self.assertEqual(sorted((tg(x)["language"], x["codec_name"]) for x in subs(v2) if tg(x).get("dimmarr")),
                         [("eng", "hdmv_pgs_subtitle"), ("tur", "subrip")])
        mp4 = os.path.join(self.lib, "Clip.mp4")            # not an MKV: nowhere to put dimmed pictures
        shutil.copy(f"{SRC}/plain.mp4", mp4)
        self.assertEqual(E.emb_langs(mp4, {"streams": [{"index": 2, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle",
                                                        "tags": {"language": "eng"}}]}, self.cfg), [])

    def test_32_pictures_replace_the_original_track(self):
        self.cfg.update(pictureSubtitles=True, overwriteEmbedded="replace")
        v = self.pic_video()
        before = packets(v, subs(v)[0]["index"])
        self.run_(v, output="overwrite")
        only, = subs(v)
        self.assertEqual((tg(only)["title"], tg(only)["dimmarr"]), ("Disc", "1"), "looks like the track it replaced")
        self.assertEqual([p[1] for p in pictures(v, only["index"])], [DARK] * 3 + [235] * 2)
        bk = self.db.backups(v)["en"]
        self.assertTrue(bk["backup"].endswith(".sup"))
        with self.assertRaises(E.Skip):
            self.run_(v, output="overwrite")
        self.cfg["darkColor"] = "#808080"                   # a new style: dimmed again from the backup
        E.process(v, self.cfg, self.db, self.state, style_fp="another style", output="overwrite")
        self.assertEqual(pictures(v, subs(v)[0]["index"])[0][1], 16 + round(219 * 0x80 / 255))
        E.undo(v, self.cfg, self.db, self.state)
        only, = subs(v)
        self.assertNotIn("dimmarr", tg(only))
        self.assertEqual([p[1] for p in pictures(v, only["index"])], [235] * 5, "the original pictures are back")
        self.assertEqual([p[0] for p in packets(v, only["index"])], [p[0] for p in before])

    def test_33_pictures_stored_ahead_of_time(self):
        self.cfg["pictureSubtitles"] = True
        early = PICS[:3] + [PICS[7]] + PICS[3:7] + PICS[8:]        # the bright one at 12 s sits before the one at 4 s
        v = self.pic_video(early, tr=True)
        sig = E.sig(v)
        self.assertEqual([float(t) for t, _ in packets(v, subs(v)[0]["index"])], [0, 1, 3, 12, 4, 5, 6, 7, 14, 15, 16])
        with self.assertLogs("dimmarr.engine", "WARNING"):
            res = self.run_(v)
        self.assertEqual(E.sig(v), sig, "a video ffmpeg cannot copy exactly is not written again")
        self.assertEqual(sorted((e[0], e[1]) for e in res.events), [("en", "skipped"), ("tr", "processed")],
                         "the text subtitle becomes a file; the pictures have nowhere to go")
        self.assertIn("cannot be written again", self.db.tracks(v)["en"]["err"])
        # read out of such a video, the pictures still come with their real times
        self.assertEqual([p[0] for p in pictures(v, subs(v)[0]["index"])], [1, 4, 6, 12, 15])

    def test_34_reading_picture_subtitles(self):
        f = os.path.join(self.d, "x.sup")
        # a second line joins the first (no palette of its own), a fade that sends only the text color, a picture
        # that is never cleared
        write_sup(f, [(1, True, 200), (2, True, None), (3, False, 0), (10, True, 200), (11, True, -180), (12, False, 0),
                      (20, True, 235)])
        with open(f, "rb") as fh:
            data = fh.read()
        self.assertEqual(P.cues(data), [(1.0, 3.0, ""), (10.0, 12.0, ""), (20.0, 25.0, "")])
        self.assertEqual(P.cues(data[:-7]), P.cues(data), "a file that ends in the middle of a segment")
        self.assertEqual(P.dim(data, [(1, 1, 1)] * 3), data, "nothing to darken: the same file")
        half = P.dim(data, [(.5, .5, .5), (.5, .5, .5), (.5, 1, 1)])
        self.assertEqual(len(half), len(data))
        self.assertEqual([i for i in range(len(data)) if (data[i:i + 2] == b"PG") != (half[i:i + 2] == b"PG")], [])
        self.assertEqual(P.cues(half), P.cues(data))
        ys = [half[pals[0][0] + (1 if size == 5 else 6)] for _, _, _, pals in P._sets(half) for _, size in pals[:1]]
        self.assertEqual(ys[:3], [16 + 92, 16 + 92, 16 + 82], "the fade's color is dimmed like the picture it belongs to")
        y, cr, cb = P._times(235, 128, 128, (.5, 1, 1))     # white times a color = that color
        self.assertLess(y, 235); self.assertLess(cr, 128); self.assertGreater(cb, 128)
        early = [(0, False, 0), (12, True, 235), (4, True, 200), (5, False, 0), (14, False, 0)]      # 12 s sits early
        write_sup(f, early)
        with open(f, "rb") as fh:
            data = fh.read()
        self.assertEqual(P.cues(data), [(4.0, 5.0, ""), (12.0, 14.0, "")], "in the order of display")
        out = P.dim(data, [(.5, .5, .5), (1, 1, 1)])
        self.assertEqual([round(t) for t, shown, _, _ in P._sets(out)], [0, 4, 5, 12, 14])
        first = out.index(b"PG", 1)
        self.assertEqual(out[:first], data[:first]); self.assertEqual(len(out), len(data))
        self.assertEqual([x != y for x, y in zip(out, data)].count(True), 1, "only the one text color of the 4 s picture")
        # a picture repeated while it is on screen is no new picture; one that appears on an empty screen is.
        # A color sent while the screen is empty belongs to the picture before, like every later change.
        write_sup(f, [(1, True, 200), (2, True, 200, "again"), (3, False, 0), (4, True, 200, "again"), (5, False, -180),
                      (6, True, None), (7, False, 0)])
        with open(f, "rb") as fh:
            data = fh.read()
        self.assertEqual(P.cues(data), [(1.0, 3.0, ""), (4.0, 5.0, "")])
        out = P.dim(data, [(.5, .5, .5), (.25, .25, .25)])
        ys = [out[pals[0][0] + (1 if size == 5 else 6)] for _, _, _, pals in P._sets(out) for _, size in pals[:1]]
        self.assertEqual(ys, [16 + 92, 16 + 92, 16 + 46, 16 + 41])
        with self.assertRaises(ValueError):
            P.cues(b"not a subtitle at all")

    def test_35_pictures_take_over_from_a_text_file_that_is_gone(self):
        self.cfg.update(pictureSubtitles=True, outputMode="external")
        v = self.pic_video(lang="tur", tr=True)
        self.run_(v)
        old = os.path.splitext(v)[0] + ".tr.dimmed.srt"
        self.assertTrue(os.path.exists(old)); self.assertEqual(len(subs(v)), 1, "the text file was dimmed, as a file")
        os.remove(os.path.splitext(v)[0] + ".tr.srt")       # Bazarr took the text subtitle away again
        res = self.run_(v)
        self.assertTrue(res.remuxed, "pictures go into the video, whatever the output setting says")
        self.assertEqual([tg(x).get("dimmarr") for x in subs(v)], [None, "1"])
        self.assertFalse(os.path.exists(old), "never two dimmed subtitles for a language")

    def test_36_tracks_keep_their_place_in_the_file(self):
        # a player reads a file front to back: a line stored far behind its moment is shown late or not at all
        v = self.video("emb_es.mkv")
        es = subs(v)[0]["index"]
        before = places(v, es)
        self.assertEqual([t for t, _ in before], [1, 4, 6, 12, 15])
        self.assertTrue(self.run_(v).remuxed)
        for (t, near), (t0, near0) in zip(places(v, es), before, strict=True):
            self.assertEqual(t, t0)
            self.assertLess(abs(near - near0), 0.5, f"the line at {t} s moved in the file")
        new = [x["index"] for x in subs(v) if tg(x).get("dimmarr")][0]
        for t, near in places(v, new):
            self.assertLess(abs(near - t), 1.5, f"the dimmed line at {t} s is not stored near its moment")

    def test_37_a_track_with_long_pauses_does_not_hold_the_new_one_back(self):
        # a forced track with a line at the start and one near the end: ffmpeg used to keep reading the video while
        # it waited for that track, and wrote every dimmed line after 1 s in one block next to the 18 s mark
        forced = os.path.join(self.d, "forced.srt")
        wr(forced, srt([("00:00:00,500", "00:00:00,900", "Kapı"), ("00:00:18,000", "00:00:19,000", "Son")]))
        v = os.path.join(self.lib, "Show - S01E01.mkv")
        sh("ffmpeg", "-v", "error", "-i", f"{SRC}/emb_es.mkv", "-i", forced, "-map", "0", "-map", "1", "-c", "copy",
           "-c:s", "srt", "-metadata:s:s:1", "language=por", "-disposition:s:1", "forced", v)
        shutil.copy(f"{SRC}/tr.srt", os.path.splitext(v)[0] + ".tr.srt")
        self.assertTrue(self.run_(v).remuxed)
        tracks = subs(v)
        self.assertEqual([(tg(x)["language"], tg(x).get("dimmarr")) for x in tracks][:2], [("spa", None), ("por", None)],
                         "tracks keep their order")
        self.assertIn(("tur", "1"), [(tg(x)["language"], tg(x).get("dimmarr")) for x in tracks])
        for x in tracks:
            for t, near in places(v, x["index"]):
                self.assertLess(abs(near - t), 1.5, f"track {x['index']}: the line at {t} s is stored near {near} s")
        s, p = probe(f"{SRC}/emb_es.mkv"), probe(v)
        self.assertEqual([x["codec_type"] for x in p["streams"]],
                         [x["codec_type"] for x in s["streams"]] + ["subtitle"] * (len(tracks) - 1), "streams keep their order")
        # taking the dimmed track out again goes the same way
        E.undo(v, self.cfg, self.db, self.state)
        self.assertEqual([tg(x)["language"] for x in subs(v)], ["spa", "por"], "only the originals are left")
        for x in subs(v):
            for t, near in places(v, x["index"]):
                self.assertLess(abs(near - t), 1.5, f"after undo, track {x['index']}: {t} s stored near {near} s")

    def sparse_video(self, tr=True):
        """emb_es.mkv plus a forced track with a line at the start and one near the end, and a key frame every
        second (the index only knows where those are, and so how far behind a line is stored)"""
        forced = os.path.join(self.d, "forced.srt")
        wr(forced, srt([("00:00:00,500", "00:00:00,900", "Kapı"), ("00:00:18,000", "00:00:19,000", "Son")]))
        v = os.path.join(self.lib, "Show - S01E01.mkv")
        sh("ffmpeg", "-v", "error", "-i", f"{SRC}/emb_es.mkv", "-i", forced, "-map", "0", "-map", "1", "-c", "copy",
           "-c:v", "libx264", "-g", "25", "-c:s", "srt", "-metadata:s:s:1", "language=por", "-disposition:s:1", "forced", v)
        if tr:
            shutil.copy(f"{SRC}/tr.srt", os.path.splitext(v)[0] + ".tr.srt")
        return v

    def misplace(self, v, lang3):
        """write v again the way 0.3.1 did: Dimmarr's track in lang3 added from a file, next to the forced track"""
        x = [s_ for s_ in subs(v) if tg(s_).get("language") == lang3 and tg(s_).get("dimmarr")][0]
        ours, broken = os.path.join(self.d, "ours.srt"), os.path.join(self.d, "broken.mkv")
        sh("ffmpeg", "-v", "error", "-y", "-i", v, "-map", f"0:{x['index']}", "-c", "copy", ours)
        n = len(subs(v)) - 1
        sh("ffmpeg", "-v", "error", "-y", "-i", v, "-i", ours, "-map", "0", "-map", f"-0:{x['index']}", "-map", "1",
           "-c", "copy", "-copyts", f"-metadata:s:s:{n}", f"language={lang3}",
           f"-metadata:s:s:{n}", f"title={tg(x).get('title', '')}", f"-metadata:s:s:{n}", "DIMMARR=1", broken)
        os.replace(broken, v)
        lags = M.subtitle_lags(v)
        self.assertGreater(lags[-1], E.MISPLACED_SECONDS, "the old way of writing really stores it out of place")
        self.assertLess(max(lags[:-1]), 1)

    def test_38_a_dimmed_track_stored_out_of_place_is_repaired(self):
        v = self.sparse_video()
        self.assertTrue(self.run_(v).remuxed)
        self.assertEqual(E.misplaced(v, E.probe(v), self.cfg), set())
        self.assertLess(max(M.subtitle_lags(v)), 1)
        self.misplace(v, "tur")
        self.assertEqual(E.misplaced(v, E.probe(v), self.cfg), {"tr"})
        self.assertEqual(E.misplaced(f"{SRC}/plain.mp4", probe(f"{SRC}/plain.mp4"), self.cfg), set(), "only MKVs are read")
        # the repair task finds it and queues it
        cfgdir = os.path.join(self.d, "config"); os.makedirs(cfgdir)
        wr(os.path.join(cfgdir, "config.json"), json.dumps({"rootFolders": [{"path": os.path.join(self.d, "lib"), "type": "series"}]}))
        app = App(cfgdir)
        try:
            for p in (v, f"{SRC}/emb_es.mkv"):
                app.db.put_track(p, "tr", status="done")
            app.repair()
            self.assertEqual([(j["path"], j["langs"], j["force"], j["source"]) for j in app.db.queue_list()],
                             [(v, ["tr"], True, "repair")])
            self.assertEqual(app.db.kv_get("placementChecked"), PLACEMENT_CHECK)
            # once checked, the run after the next update leaves it to the new checks; a run by hand checks again
            app.db.x("delete from queue")
            app.repair(full=False)
            self.assertEqual(app.db.queue_list(), [])
            app.db.kv_set("placementChecked", True)               # checked by 0.3.3 / 0.3.4: looks again
            app.repair(full=False)
            self.assertEqual([j["path"] for j in app.db.queue_list()], [v])
            app.db.x("delete from queue")
            app.repair()
            self.assertEqual([j["path"] for j in app.db.queue_list()], [v])
        finally:
            app.db.c.close()
        # processing it again writes the video again although the lines are the same
        res = self.run_(v, force=True)
        self.assertTrue(res.remuxed)
        self.assertEqual([e[:2] for e in res.events if e[0] == "tr"], [("tr", "processed")])
        self.assertLess(max(M.subtitle_lags(v)), 1)
        self.assertEqual([tg(x).get("language") for x in subs(v) if tg(x).get("dimmarr")].count("tur"), 1, "one dimmed track")
        res = self.run_(v, force=True)
        self.assertFalse(res.remuxed, "in place now: nothing to write")

    def test_39_an_overwritten_track_stored_out_of_place_is_repaired(self):
        v = self.sparse_video(tr=False)
        self.cfg.update(overwriteEmbedded="replace")
        self.assertTrue(self.run_(v, output="overwrite").remuxed)
        self.assertEqual(set(self.db.backups(v)), {"es"})
        self.misplace(v, "spa")
        self.assertEqual(E.misplaced(v, E.probe(v), self.cfg), {"es"})
        res = self.run_(v, force=True)
        self.assertTrue(res.remuxed)
        self.assertLess(max(M.subtitle_lags(v)), 1)
        self.assertEqual([tg(x).get("language") for x in subs(v)].count("spa"), 1, "still one Spanish track")
        self.assertEqual(set(self.db.backups(v)), {"es"}, "the original stays in its backup")

    def test_40_a_loosely_written_srt_keeps_every_line(self):
        loose = TR.replace("\n\n", "\n").replace("\n2\n", "\n").replace("\n4\n", "\n") \
                  .replace("00:00:15,000 --> 00:00:16,000\n", "00:00:15,000 --> 00:00:16,000\n\n")
        self.assertTrue(E.loose_srt(loose)); self.assertFalse(E.loose_srt(TR))
        v = self.video(tr=False)
        wr(os.path.splitext(v)[0] + ".tr.srt", loose)
        self.run_(v, output="external")
        out = rd(E.ext_out_path(v, "tr", dict(self.cfg, outputFormat="srt")))
        self.assertFalse(E.loose_srt(out))
        self.assertEqual([(a, b) for a, b, _ in E.parse_srt(out)], [(a, b) for a, b, _ in E.parse_srt(TR)])
        self.assertEqual([x for _, _, x in E.parse_srt(out)].count(""), 0, "no line lost its text")
        self.assertIn('<font color="#484848"><b>Karanlıkta bir satır</b></font>', out)
        self.assertNotIn("-->", "".join(x for _, _, x in E.parse_srt(out)))
        # the repair task finds the videos made from such a file, also when the original was kept aside
        v2 = self.video(name="Show - S01E02.mkv")
        kept = os.path.join(self.d, "kept.srt"); wr(kept, loose)
        cfgdir = os.path.join(self.d, "config"); os.makedirs(cfgdir)
        wr(os.path.join(cfgdir, "config.json"), json.dumps({"rootFolders": [{"path": os.path.join(self.d, "lib"), "type": "series"}]}))
        app = App(cfgdir)
        try:
            for p in (v, v2):
                app.db.put_track(p, "tr", status="done", src="external")
            self.assertEqual(app.loose_sources(v), {"tr"})
            self.assertEqual(app.loose_sources(v2), set())
            app.db.put_backup(v2, "tr", "ext", os.path.splitext(v2)[0] + ".tr.srt", kept, None, "x")
            self.assertEqual(app.loose_sources(v2), {"tr"})
            app.repair()
            self.assertEqual(sorted((j["path"], j["langs"], j["force"], j["source"]) for j in app.db.queue_list()),
                             [(v, ["tr"], True, "repair"), (v2, ["tr"], True, "repair")])
            self.assertTrue(app.db.kv_get("srtChecked"))
        finally:
            app.db.c.close()

    def cover(self, v):
        """[(filename, mimetype, bytes)] of the pictures attached to v (a cover, say)"""
        out = []
        for s_ in probe(v)["streams"]:
            if s_.get("disposition", {}).get("attached_pic") or tg(s_).get("mimetype", "").startswith("image/"):
                pic = os.path.join(self.d, "pic.out")
                sh("ffmpeg", "-v", "error", "-y", "-i", v, "-map", f"0:{s_['index']}", "-c", "copy", "-frames:v", "1",
                   "-f", "image2", "-update", "1", pic)
                with open(pic, "rb") as f:
                    out.append((tg(s_).get("filename"), tg(s_).get("mimetype"), bool(s_["disposition"]["attached_pic"]), f.read()))
        return out

    def test_41_a_cover_picture_does_not_hold_the_tracks_back(self):
        # a cover attached to the video is a picture "track" with one frame: ffmpeg kept reading the video while it
        # waited for that track's next frame, and wrote every subtitle line at the end of the file
        jpg = os.path.join(self.d, "cover.jpg")
        sh("ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x64", "-frames:v", "1", jpg)
        with open(jpg, "rb") as f:
            want = [("cover.jpg", "image/jpeg", True, f.read())]
        v = self.sparse_video()
        with_cover = os.path.join(self.d, "with_cover.mkv")
        sh("ffmpeg", "-v", "error", "-i", v, "-map", "0", "-c", "copy", "-attach", jpg,
           "-metadata:s:t:0", "mimetype=image/jpeg", "-metadata:s:t:0", "filename=cover.jpg", with_cover)
        os.replace(with_cover, v)
        self.assertEqual(self.cover(v), want)
        self.assertLess(max(M.subtitle_lags(v)), 1)
        calls, orig = [], E.run
        E.run = lambda cmd, **kw: (calls.append(cmd), orig(cmd, **kw))[1]
        self.addCleanup(setattr, E, "run", orig)
        self.assertTrue(self.run_(v).remuxed)
        self.assertLess(max(M.subtitle_lags(v)), 1, "every track stays in place")
        self.assertEqual(self.cover(v), want, "the cover stays the same attached picture")
        # 0.3.4 wrote such a video with the cover turned into a picture track and every line at the end
        broken = os.path.join(self.d, "broken.mkv")
        x = [s_ for s_ in subs(v) if tg(s_).get("dimmarr")][0]
        ours = os.path.join(self.d, "ours.srt")
        sh("ffmpeg", "-v", "error", "-y", "-i", v, "-map", f"0:{x['index']}", "-c", "copy", ours)
        sh("ffmpeg", "-v", "error", "-y", "-i", v, "-i", ours, "-map", "0", "-map", f"-0:{x['index']}", "-map", "1",
           "-c", "copy", "-copyts", f"-metadata:s:s:{len(subs(v)) - 1}", "language=tur",
           f"-metadata:s:s:{len(subs(v)) - 1}", "DIMMARR=1", broken)
        os.replace(broken, v)
        self.assertEqual([c[2] for c in self.cover(v)], [False], "a picture track now")
        self.assertGreater(M.subtitle_lags(v)[-1], E.MISPLACED_SECONDS)
        self.assertEqual(E.misplaced(v, E.probe(v), self.cfg), {"tr"})
        self.assertTrue(self.run_(v, force=True).remuxed)
        self.assertLess(max(M.subtitle_lags(v)), 1)
        self.assertEqual(self.cover(v), want, "an attached picture again")
        # taking the dimmed track out goes the same way
        E.undo(v, self.cfg, self.db, self.state)
        self.assertEqual([tg(s_).get("dimmarr") for s_ in subs(v)], [None, None])
        self.assertLess(max(M.subtitle_lags(v)), 1)
        self.assertEqual(self.cover(v), want)
        self.assertEqual([c for c in calls if "image2" in c], [], "covers are read without going through the video")

    def test_42_an_unfinished_video_does_not_look_like_a_video(self):
        # Sonarr and Radarr take every video file in the folder for an episode or a film, hidden ones too. A scan
        # during a remux put the unfinished file in the episode's place, and Bazarr went on looking for it.
        v = self.video()
        seen, real = [], E._mux
        def mux(cmd):
            real(cmd)
            seen.append([f for f in os.listdir(self.lib) if f.lower().endswith(E.VIDEO_EXTS)])
        with patch.object(E, "_mux", mux):
            self.run_(v)
            E.undo(v, self.cfg, self.db, self.state)
        self.assertEqual(seen, [["Show - S01E01.mkv"], ["Show - S01E01.mkv"]])

    def replaced_during(self, step, v, *versions):
        """every time E.<step> has run, the next version of the Turkish subtitle arrives the way Bazarr delivers a
        synced one: a new file, moved over the old one. Returns a list with one entry per call of the step."""
        real, calls, left = getattr(E, step), [], list(versions)
        def wrapped(*a, **k):
            out = real(*a, **k)
            calls.append(step)
            if left:
                new = os.path.join(self.d, "synced.srt")
                wr(new, left.pop(0))
                os.replace(new, os.path.splitext(v)[0] + ".tr.srt")
            return out
        p = patch.object(E, step, wrapped)
        p.start(); self.addCleanup(p.stop)
        return calls

    def first_line(self, v):
        """the second at which the Turkish track inside the video starts, as stored there: extracted times count from
        the start of the video, which older versions of ffmpeg put some milliseconds off zero"""
        track = [x for x in subs(v) if tg(x)["language"] == "tur"][0]
        return round(float(packets(v, track["index"])[0][0]), 3)

    def test_43_a_subtitle_replaced_during_the_remux_is_read_again(self):
        # Bazarr saves a download, syncs it, and saves it again: the video kept the lines at their old times
        v = self.video()
        self.replaced_during("_mux", v, TR_SYNCED)
        res = self.run_(v)
        self.assertEqual([e[:2] for e in res.events], [("tr", "processed")])
        s = subs(v)
        self.assertEqual(len(s), 1)
        self.assertEqual(self.first_line(v), 2.5)
        self.assertEqual([f for f in os.listdir(self.lib) if f.startswith(".")], [], "no temp files left")
        with self.assertRaisesRegex(E.Skip, "up to date"):
            self.run_(v)

    def test_44_a_subtitle_replaced_while_measuring_costs_no_extra_remux(self):
        v = self.video()
        self.replaced_during("load_or_measure", v, TR_SYNCED)
        remuxes = self.replaced_during("_mux", v)
        self.run_(v)
        self.assertEqual(self.first_line(v), 2.5)
        self.assertEqual(len(remuxes), 1, "a big video is written for minutes: not for lines already known to be old")

    def test_45_a_subtitle_that_keeps_changing_is_left_for_later(self):
        v = self.video()
        before = E.sig(v)
        self.replaced_during("_mux", v, *[TR.replace("Son", f"Son {n}") for n in range(20)])
        with self.assertRaisesRegex(E.Skip, "^defer:"):
            self.run_(v)
        self.assertEqual(E.sig(v), before, "the video is as it was")
        self.assertEqual([f for f in os.listdir(self.lib) if f.startswith(".")], [], "no temp files left")

    def test_46_a_subtitle_deleted_during_the_remux_is_not_put_into_the_video(self):
        v = self.video()
        before, real = E.sig(v), E._mux
        def mux(cmd):
            real(cmd)
            os.remove(os.path.splitext(v)[0] + ".tr.srt")
        with patch.object(E, "_mux", mux), self.assertRaisesRegex(E.Skip, "no subtitles"):
            self.run_(v)
        self.assertEqual(E.sig(v), before, "the video is as it was")

    def test_47_starting_over_still_moves_the_other_original_out(self):
        # the Spanish original goes into a file; done before starting over, it would stay in the video as well
        v = self.video("emb_es.mkv")
        self.cfg.update(originalHandling="extract")
        self.replaced_during("_mux", v, TR_SYNCED)
        self.run_(v)
        self.assertEqual([tg(x).get("dimmarr") for x in subs(v)], ["1", "1"], "only the two dimmed tracks")
        self.assertEqual(self.first_line(v), 2.5)
        self.assertIn("Una línea oscura", rd(os.path.splitext(v)[0] + ".es.srt"))

    def test_48_starting_over_keeps_one_original_of_a_replaced_track(self):
        # the Spanish original is put aside before the video is written: not lost and not kept twice
        v = self.video("emb_es.mkv")
        original = extract(v, subs(v)[0]["index"])
        self.run_(v, job_langs=["tr"])
        wr(os.path.splitext(v)[0] + ".tr.srt", TR.replace("Son", "Bitti"))
        self.cfg["overwriteEmbedded"] = "replace"
        remuxes = self.replaced_during("_mux", v, TR_SYNCED)
        self.run_(v, output="overwrite")
        self.assertEqual(len(remuxes), 2, "started over once")
        backups = self.db.backups(v)
        self.assertEqual(list(backups), ["es"])
        self.assertEqual(len(os.listdir(os.path.dirname(backups["es"]["backup"]))), 1)
        E.undo(v, self.cfg, self.db, self.state)
        self.assertEqual([tg(x).get("dimmarr") for x in subs(v)], [None])
        self.assertEqual(extract(v, subs(v)[0]["index"]), original)

    def dimmed_turkish_and_a_spanish_file(self):
        """a video that has its dimmed Turkish track, a newer Turkish subtitle, and a Spanish one to overwrite"""
        v = self.video()
        self.run_(v)
        base = os.path.splitext(v)[0]
        wr(base + ".tr.srt", TR.replace("Son", "Bitti"))
        wr(base + ".es.srt", ES)
        return v, base + ".es.srt"

    def test_49_starting_over_keeps_one_original_of_an_overwritten_file(self):
        v, es = self.dimmed_turkish_and_a_spanish_file()
        remuxes = self.replaced_during("_mux", v, TR_SYNCED)
        self.run_(v, output="overwrite")
        self.assertEqual(len(remuxes), 2, "started over once")
        self.assertIn("<font", rd(es))
        self.assertEqual(len(os.listdir(os.path.dirname(self.db.backups(v)["es"]["backup"]))), 1)
        E.undo(v, self.cfg, self.db, self.state)
        self.assertEqual(rd(es), ES)

    def test_50_a_job_put_off_before_anything_was_overwritten_leaves_no_copies(self):
        v, es = self.dimmed_turkish_and_a_spanish_file()
        self.replaced_during("_mux", v, *[TR.replace("Son", f"Son {n}") for n in range(20)])
        with self.assertRaisesRegex(E.Skip, "^defer:"):
            self.run_(v, output="overwrite")
        self.assertEqual(rd(es), ES)
        self.assertEqual(self.db.backups(v), {})
        self.assertEqual([f for _, _, files in os.walk(os.path.join(self.state, "backups")) for f in files], [])

    def test_51_a_failure_after_one_file_was_overwritten_keeps_its_original(self):
        v = self.video()
        es = os.path.splitext(v)[0] + ".es.srt"
        wr(es, ES)
        real = E.commit
        def commit(out, target, expected):
            if target.endswith(".tr.srt"):
                raise RuntimeError("the disk is full")
            return real(out, target, expected)
        with patch.object(E, "commit", commit), self.assertRaisesRegex(RuntimeError, "the disk is full"):
            self.run_(v, output="overwrite")
        self.assertIn("<font", rd(es), "Spanish comes first and was overwritten")
        E.undo(v, self.cfg, self.db, self.state)
        self.assertEqual(rd(es), ES)

    def test_52_the_copy_of_an_original_that_has_gone_meanwhile_is_kept(self):
        v, es = self.dimmed_turkish_and_a_spanish_file()
        self.replaced_during("_mux", v, TR_SYNCED)
        real = E._mux
        def mux(cmd):
            real(cmd)
            if os.path.exists(es):
                os.remove(es)
        with patch.object(E, "_mux", mux):
            self.assertEqual([e[:2] for e in self.run_(v, output="overwrite").events], [("tr", "processed")])
        copies = [os.path.join(d, f) for d, _, files in os.walk(os.path.join(self.state, "backups")) for f in files]
        self.assertEqual([rd(f) for f in copies], [ES])

    def test_53_a_failure_never_takes_a_backup_that_is_in_use(self):
        # files that an earlier installation dimmed: without bold, dimming them again changes nothing, byte for byte
        self.cfg["bold"] = False
        v = self.video()
        es = os.path.splitext(v)[0] + ".es.srt"
        wr(es, ES)
        self.run_(v, output="overwrite")
        dimmed = rd(es)
        self.db.c.close()
        shutil.rmtree(self.state)
        os.makedirs(self.state)
        self.db = DB(os.path.join(self.state, "db"))
        real = E.commit
        def commit(out, target, expected):
            if target.endswith(".tr.srt"):
                raise RuntimeError("the disk is full")
            return real(out, target, expected)
        with patch.object(E, "commit", commit), self.assertRaisesRegex(RuntimeError, "the disk is full"):
            self.run_(v, output="overwrite")
        self.assertEqual(rd(es), dimmed)
        self.assertEqual(rd(self.db.backups(v)["es"]["backup"]), dimmed)
        self.assertEqual([e[:2] for e in self.run_(v, output="overwrite").events if e[0] == "tr"], [("tr", "processed")])

    def test_54_a_subtitle_replaced_while_the_media_server_answers(self):
        # Plex is asked whether the video is being watched, the last time right before it is replaced
        for n in (1, 2, 3):
            with self.subTest(question=n):
                v = self.video(name=f"Show - S01E0{n}.mkv")
                asked = []
                def is_playing(_):
                    asked.append(1)
                    if len(asked) == n:
                        wr(os.path.splitext(v)[0] + ".tr.srt", TR_SYNCED)
                    return False
                self.run_(v, is_playing=is_playing)
                self.assertGreaterEqual(len(asked), n)
                self.assertEqual(self.first_line(v), 2.5)

    def test_55_a_subtitle_replaced_while_the_new_video_goes_to_the_disk(self):
        v = self.video()
        self.replaced_during("sync", v, TR_SYNCED)
        self.run_(v)
        self.assertEqual(self.first_line(v), 2.5)

    def test_24_embedded_track_is_only_read_when_there_is_work(self):
        v = self.video("emb_es.mkv", tr=False)
        calls = []
        orig = E._extract_track
        E._extract_track = lambda *a: (calls.append(a[2]), orig(*a))[1]
        try:
            self.run_(v)
            self.assertEqual(calls, ["es"])
            with self.assertRaises(E.Skip):
                self.run_(v)
            self.assertEqual(calls, ["es"], "up to date: the track is not read out of the video again")
            failed = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no decoder"))
            keep, E.load_or_measure = E.load_or_measure, failed
            try:
                with self.assertRaises(RuntimeError) as e:
                    self.run_(v, force=True)
                self.assertIn("no decoder", str(e.exception), "an error while measuring in the background is reported")
            finally:
                E.load_or_measure = keep
        finally:
            E._extract_track = orig
        self.assertEqual(os.listdir(os.path.join(self.state, "tmp")), [], "no temporary files left")

    def test_25_out_of_the_box(self):
        """a fresh install with nothing changed: an external file, the video untouched, quick measuring without a GPU"""
        v = self.video()
        cfg = C.defaults()
        self.assertEqual((cfg["outputMode"], cfg["massOutputMode"], cfg["preferredLanguages"]), ("external", "external", ["en"]))
        with self.assertRaises(E.Skip) as e:
            E.process(v, cfg, self.db, self.state, style_fp="fp")
        self.assertEqual(str(e.exception), "defer:recently modified", "a file a scan found may still be copying")
        s0 = E.sig(v)
        res = E.process(v, cfg, self.db, self.state, style_fp="fp", settle=False)      # announced by Sonarr/Radarr
        self.assertEqual([e[:2] for e in res.events], [("tr", "processed")])
        self.assertFalse(res.remuxed); self.assertEqual(E.sig(v), s0, "the video is not touched")
        txt = rd(os.path.splitext(v)[0] + ".tr.dimmed.srt")
        self.assertIn('<font color="#484848"><b>Karanlıkta bir satır</b></font>', txt)
        self.assertIn("\n<b>Aydınlıkta bir satır</b>", txt, "white: the part after the last key frame is measured too")
        self.assertIn("\n<b>Son</b>", txt)

    def test_26_old_encoding_by_language(self):
        v = self.video(tr=False)
        with open(os.path.splitext(v)[0] + ".tr.srt", "wb") as f:
            f.write(TR.encode("cp1254"))
        self.cfg.update(outputMode="external")
        self.run_(v)
        self.assertIn("Karanlıkta bir satır", rd(os.path.splitext(v)[0] + ".tr.dimmed.srt"))

    def test_21_moved_mkv_finds_its_track_backup(self):
        self.cfg.update(overwriteEmbedded="replace")
        v = self.video("emb_es.mkv", tr=False)
        self.cfg.update(languageMode="all")
        self.run_(v, output="overwrite")
        n = os.path.join(os.path.dirname(self.lib), "Season 2", "moved.mkv")
        os.makedirs(os.path.dirname(n)); shutil.move(v, n)
        self.db.orphan_backups(v); self.db.drop_file(v)
        try:
            self.run_(n)
        except E.Skip:
            pass
        self.assertIn("es", self.db.backups(n))
        E.undo(n, self.cfg, self.db, self.state)
        s = subs(n)
        self.assertEqual(len(s), 1); self.assertNotIn("<font", extract(n, s[0]["index"]))

    def test_22_copied_folder_and_undo_after_move(self):
        v = self.video()
        self.run_(v, output="overwrite")
        d2 = os.path.join(os.path.dirname(self.lib), "Copy"); shutil.copytree(self.lib, d2)
        v2 = os.path.join(d2, os.path.basename(v))
        os.utime(v2, (time.time() - 3600,) * 2)
        try:
            self.run_(v2)
        except E.Skip:
            pass
        b1, b2 = self.db.backups(v)["tr"], self.db.backups(v2)["tr"]
        self.assertNotEqual(b1["backup"], b2["backup"], "each copy has its own backup")
        self.assertEqual(rd(b1["backup"]), TR); self.assertEqual(rd(b2["backup"]), TR)
        # an overwritten MKV moved without Sonarr, then Undo right away
        m = self.video("emb_es.mkv", name="Show - S01E05.mkv", tr=False)
        self.cfg.update(languageMode="all")
        self.cfg.update(overwriteEmbedded="replace")
        self.run_(m, output="overwrite")
        m2 = os.path.join(d2, "elsewhere.mkv"); shutil.move(m, m2)
        self.db.orphan_backups(m); self.db.drop_file(m)
        E.undo(m2, self.cfg, self.db, self.state)
        s_ = subs(m2)
        self.assertEqual(len(s_), 1, "the original track is back, not just the dimmed one removed")
        self.assertNotIn("<font", extract(m2, s_[0]["index"]))

    @unittest.skipUnless(shutil.which("ionice"), "ionice not available")
    def test_12_low_priority(self):
        v = self.video()
        seen, real = [], subprocess.run
        def rec(cmd, **kw):
            seen.append(cmd); return real(cmd, **kw)
        E.subprocess.run = rec; E._tl.low = True
        try:
            self.run_(v)
        finally:
            E._tl.low = False; E.subprocess.run = real
        self.assertTrue(seen and all(c[:len(E.LOW_PRIO)] == E.LOW_PRIO for c in seen))
        self.assertEqual(len(subs(v)), 1)


class Regressions(unittest.TestCase):
    def setUp(self):
        x = self.x = Engine()
        x.setUp()
        self.addCleanup(x.tearDown)
        with patch("dimmarr.app.logs.setup"):
            self.app = App(x.state)
        self.app.db.c.close()
        self.app.db = x.db
        self.app.cfg.data.update(
            settleSeconds=0, gpu="cpu", measureMode="full",
            rootFolders=[{"path": str(Path(x.lib).parents[1]), "type": "series"}],
        )
        self.cfg = self.app.cfg.data
        self.db = x.db

    def overwrite_spanish(self):
        v = self.x.video("emb_es.mkv", tr=False)
        self.cfg["overwriteEmbedded"] = "replace"
        E.process(v, self.cfg, self.db, self.x.state, output="overwrite")
        return v, Path(self.db.backups(v)["es"]["backup"])

    def undo_attempt(self, video):
        try:
            E.undo(video, self.cfg, self.db, self.x.state)
        except (E.Skip, RuntimeError, OSError):
            pass  # Refusing a destructive action is fine. Check the resulting files.

    def test_01_missing_backup_preserves_the_only_track(self):
        v, backup = self.overwrite_spanish()
        backup.rename(backup.with_suffix(".offline"))
        self.undo_attempt(v)
        self.assertEqual(len(subs(v)), 1, "Undo removed the last Spanish subtitle")

    def test_02_short_backup_cannot_replace_complete_track(self):
        v, backup = self.overwrite_spanish()
        wr(backup, rd(backup).split("\n\n")[0] + "\n\n")
        self.undo_attempt(v)
        cues = E.parse_srt(extract(v, subs(v)[0]["index"]))
        self.assertEqual(len(cues), 5, "A partial backup replaced a complete track")

    def test_03_read_error_preserves_external_backup(self):
        v = self.x.video()
        self.x.run_(v, output="overwrite")
        b = self.db.backups(v)["tr"]
        real_open = open

        def sometimes_unreadable(path, *args, **kwargs):
            if path == b["orig"]:
                raise OSError("temporary read error")
            return real_open(path, *args, **kwargs)

        with patch("builtins.open", sometimes_unreadable):
            self.undo_attempt(v)
        self.assertTrue(Path(b["backup"]).exists(), "The original backup was deleted")
        self.assertIn("tr", self.db.backups(v))

    def test_04_ambiguous_move_never_restores_other_dialogue(self):
        self.cfg["overwriteEmbedded"] = "replace"
        for i, word in enumerate(("Una", "Dos")):
            v = str(Path(self.x.lib) / f"Test{i}.mkv")
            sub = str(Path(self.x.d) / f"es{i}.srt")
            wr(sub, ES.replace("Una", word))
            sh("ffmpeg", "-v", "error", "-i", SRC + "/plain.mkv", "-i", sub,
                  "-map", "0", "-map", "1", "-c", "copy", "-c:s", "srt", "-metadata:s:s:0",
                  "language=spa", "-disposition:s:0", "default", v)
            E.process(v, self.cfg, self.db, self.x.state, output="overwrite")
            os.rename(v, v + ".moved.mkv")
            self.db.orphan_backups(v)
            self.db.drop_file(v)
        missing = self.db.orphaned_backups()
        v = missing[1]["path"] + ".moved.mkv"
        before = extract(v, subs(v)[0]["index"])
        E.undo(v, self.cfg, self.db, self.x.state)
        self.assertTrue(subs(v), "Ambiguous restore removed the only track")
        after = extract(v, subs(v)[0]["index"])
        self.assertEqual("Una" in after, "Una" in before, "Restored the other movie's dialogue")

    def test_05_same_size_edit_while_overwriting_survives(self):
        v = self.x.video()
        f = str(Path(v).with_suffix(".tr.srt"))
        second = int(os.stat(f).st_mtime)
        os.utime(f, (second, second))
        real_commit = E.commit

        def late_edit(out, target, expected, *args, **kwargs):
            wr(target, TR.replace("Son", "NEW"))
            os.utime(target, (second, second))
            return real_commit(out, target, expected, *args, **kwargs)

        with patch.object(E, "commit", late_edit):
            try:
                self.x.run_(v, output="overwrite")
            except (E.Skip, RuntimeError):
                pass
        self.assertTrue("NEW" in rd(f), "The last-second edit disappeared")

    def test_06_style_update_is_limited_to_already_dimmed_languages(self):
        v = self.x.video("emb_es.mkv")
        self.cfg.update(languageMode="preferred", preferredLanguages=["tr"],
                        massOutputMode="overwrite", overwriteEmbedded="replace")
        E.process(v, self.cfg, self.db, self.x.state, output="external",
                  job_langs=["tr"], style_fp=self.app.cfg.style_fingerprint())
        self.app.cfg.update({"darkColor":"#545454"}, None)
        self.app.mass_apply(["all"], mode="outdated")
        self.app._run_job(self.db.next_job())
        self.assertNotIn("es", list(self.db.tracks(v)), "Updating Turkish also processed Spanish")
        self.assertFalse(tg(subs(v)[0]).get("dimmarr"))

    def test_07_output_choices_remain_per_language(self):
        v = self.x.video("emb_es.mkv")
        self.app.enqueue(v, "manual", 1, ["tr"], True, "external")
        self.app.enqueue(v, "manual", 1, ["es"], True, "overwrite")
        for _ in range(4):
            job = self.db.next_job()
            if not job:
                break
            self.app._run_job(job)
        self.assertEqual(self.db.tracks(v)["tr"]["stats"]["output"], "external")

    def test_08_playback_started_during_remux_preserves_video(self):
        v = self.x.video()
        playing = set()
        before = E.sig(v)
        real_mux = E._mux

        def start_watching(*args, **kwargs):
            real_mux(*args, **kwargs)
            playing.add(v)

        with patch.object(E, "_mux", start_watching):
            try:
                self.x.run_(v, output="embedded", is_playing=playing.__contains__)
            except (E.Skip, RuntimeError):
                pass
        self.assertIn(v, playing)
        self.assertEqual(before, E.sig(v), "Replaced the video during playback")

    def test_09_undo_restores_the_original_default(self):
        v = self.x.video("emb_es.mkv", tr=False)
        self.assertEqual(subs(v)[0]["disposition"]["default"], 1)
        self.x.run_(v, output="embedded")
        E.undo(v, self.x.cfg, self.db, self.x.state)
        self.assertEqual(subs(v)[0]["disposition"]["default"], 1)

    def test_10_rotating_key_updates_existing_webhook(self):
        client = I.Arr("sonarr", self.cfg["connections"]["sonarr"])
        url = "http://local.invalid/api/v1/webhook/sonarr?apikey="
        existing = dict(id=1, fields=[dict(name="url", value=url + "before")],
                        **{k: True for k in client.webhook_events()})
        client.get = Mock(return_value=[existing])
        with patch.object(I, "http") as send:
            client.add_webhook("http://local.invalid", "after")
        self.assertTrue(send.called, "The webhook with the old key was left in place")
        self.assertIn(url + "after", str(send.call_args))

    def test_11_no_early_success_on_plex_download(self):
        plex = I.Plex(self.cfg["connections"]["plex"])
        old = dict(id="10", languageCode="tur", key="/10", providerTitle="OpenSubtitles",
                   streamType="3", selected="1")
        new = dict(id="11", languageCode="tur", key="/11", file="x.tr.dimmed.srt", streamType="3")
        plex.item = Mock(side_effect=[("1","1",[old]), ("1","1",[old,new])])
        plex.req = Mock()
        plex.select_dimmed("x", {"tr":{"file":"x.tr.dimmed.srt","new":True}},
                           "auto", "tr", ["tr"], attempts=2, wait=0)
        self.assertTrue(plex.req.called, "Plex selection ended on the existing download")
        self.assertEqual(plex.req.call_args.kwargs["subtitleStreamID"], "11")

    def test_12_deleted_output_is_eligible_for_repair(self):
        v = self.x.video()
        self.x.run_(v, output="external")
        Path(v).with_suffix(".tr.dimmed.srt").unlink()
        self.app.scan()
        eligible = v in self.app.mass_candidates(["tr"], mode="missing")
        self.assertTrue(eligible, "Deleted subtitle is still marked done")

    def test_sidecar_ownership_and_format_change(self):
        v = self.x.video()
        old = Path(v).with_suffix(".tr.dimmed.srt")
        old.write_text("user file")
        with self.assertRaises(RuntimeError):
            self.x.run_(v, output="external")
        self.assertEqual(old.read_text(), "user file")
        old.unlink()
        self.x.run_(v, output="external")
        self.x.cfg["outputFormat"] = "ass"
        self.x.run_(v, output="external", force=True)
        new = old.with_suffix(".ass")
        self.assertTrue(new.exists())
        self.assertFalse(old.exists())
        time.sleep(0.02)                  # Linux records changes in steps of 4 ms: an edit in the same step goes unseen
        new.write_text("edited subtitle")
        self.app.scan()
        self.assertEqual(self.db.tracks(v)["tr"]["status"], "conflict")
        with self.assertRaises(RuntimeError):
            self.x.run_(v, output="external", force=True)
        self.undo_attempt(v)
        self.assertEqual(new.read_text(), "edited subtitle")

    def test_video_replaced_while_publishing_sidecar(self):
        v = self.x.video()
        publish = E.publish_new

        def replace(out, target):
            result = publish(out, target)
            if target.endswith(".dimmed.srt"):
                shutil.copy(f"{SRC}/emb_es.mkv", v + ".new")
                os.replace(v + ".new", v)
            return result
        with patch.object(E, "publish_new", replace), self.assertRaises(RuntimeError):
            self.x.run_(v, output="external")
        self.assertFalse(Path(v).with_suffix(".tr.dimmed.srt").exists())
        self.assertNotIn("tr", self.db.tracks(v))

    def test_hindi_and_unlabelled_round_trip(self):
        v = self.x.video(tr=False)
        self.cfg.update(includeUndetermined=True, autoProcessNew=True)
        self.db.kv_set("installed", 0)
        for suffix in (".hi.srt", ".srt"):
            Path(v).with_suffix(suffix).write_text(TR)
        self.app.scan()
        self.assertEqual(self.db.queue_list()[0]["langs"], ["hi", "und"])
        E.process(v, self.cfg, self.db, self.x.state, output="external")
        self.assertEqual(set(self.db.tracks(v)), {"hi", "und"})
        E.undo(v, self.cfg, self.db, self.x.state)
        for lang in ("hi", "und"):
            self.assertFalse(Path(v).with_suffix(f".{lang}.dimmed.srt").exists())

    def test_automatic_jobs_respect_undo_and_new_languages(self):
        v = self.x.video()
        self.cfg.update(autoProcessNew=True, outputMode="external")
        self.db.kv_set("installed", 0)
        self.x.run_(v, output="external")
        E.undo(v, self.cfg, self.db, self.x.state, job_langs=["tr"])
        Path(v).with_suffix(".es.srt").write_text(ES)
        self.app.scan()
        self.assertEqual(self.db.queue_list()[0]["langs"], ["es"])
        self.app._run_job(self.db.next_job())
        self.app.enqueue(v, "bazarr", force=True)
        self.app._run_job(self.db.next_job())
        self.assertEqual(self.db.tracks(v)["tr"]["status"], "undone")
        self.assertEqual(self.db.tracks(v)["es"]["status"], "done")
        Path(v).with_suffix(".tr.srt").write_text(TR.replace("Son", "New"))
        self.app.scan()
        self.assertEqual(self.db.queue_list()[0]["langs"], ["tr"])

    def test_scan_uses_one_preferred_source_and_obeys_source_filter(self):
        v = self.x.video()
        self.cfg.update(autoProcessNew=True, preferNonHI=True)
        self.db.kv_set("installed", 0)
        Path(v).with_suffix(".tr.sdh.srt").write_text(TR)
        self.x.run_(v, output="external")
        self.app.scan()
        self.app.scan()
        self.assertEqual(self.db.queue_count(), 0)
        self.cfg["sources"] = "embedded_only"
        Path(v).with_suffix(".es.srt").write_text(ES)
        self.app.scan()
        self.assertEqual(self.db.queue_count(), 0)

    def test_automatic_failure_visible_without_losing_a_successful_language(self):
        v = self.x.video("emb_es.mkv")
        self.x.run_(v, job_langs=["tr"], output="external")
        self.app.enqueue(v, "bazarr", force=True)
        with patch.object(E, "_extract_track", side_effect=RuntimeError("cannot extract Spanish")):
            self.app._run_job(self.db.next_job())
        self.assertEqual(self.db.tracks(v)["tr"]["status"], "done")
        self.assertEqual(self.db.tracks(v)["es"]["status"], "failed")
        self.assertEqual(self.app.status()["failed"], 1)
        folder = os.path.dirname(self.x.lib)
        stats = self.app._folder_stats()[folder]
        self.assertEqual((stats["failed"], stats["complete"]), (1, 0))
        self.assertIn("Spanish", self.app.item_files(folder)[0]["error"])

    def test_repair_retries_offline_and_unreadable_files_only(self):
        a = self.x.video()
        b = self.x.video(name="second.mkv")
        self.db.put_track(a, "tr", status="done")
        self.db.put_track(b, "tr", status="done")
        os.rename(b, b + ".offline")
        self.app.repair(full=False)
        self.assertFalse(self.db.kv_get("srtChecked"))
        self.assertEqual(self.db.kv_get("repairPending"), [b])
        os.rename(b + ".offline", b)
        with patch.object(self.app, "loose_sources", side_effect=OSError("offline")) as read:
            self.app.repair(full=False)
            read.assert_called_once_with(b)
        self.assertEqual(self.db.kv_get("repairPending"), [b])
        self.app.repair(full=False)
        self.assertTrue(self.db.kv_get("srtChecked"))
        self.assertEqual(self.db.kv_get("repairPending"), [])

    def test_a_short_subtitle_does_not_measure_the_video(self):
        v = self.x.video()
        Path(v).with_suffix(".tr.srt").write_text(TR.split("\n\n")[0] + "\n")
        with patch.object(E, "load_or_measure") as measure:
            self.x.run_(v, output="external")
            measure.assert_not_called()

    def test_measurement_cache_recovers(self):
        v = self.x.video()
        self.x.run_(v, output="external")
        cache = Path(E._luma_file(v, E.video_stream(probe(v)), self.x.cfg, self.x.state))
        cache.write_bytes(b"bad cache")
        with self.assertRaisesRegex(E.Skip, "not measured"):
            E.preview(v, "tr", self.x.cfg, self.db, self.x.state)
        self.assertTrue(Path(str(cache) + ".bad").exists())
        self.x.run_(v, output="external", force=True)
        self.assertTrue(E.preview(v, "tr", self.x.cfg, self.db, self.x.state))

    def test_pending_undo_prevents_automatic_reprocessing(self):
        v = self.x.video()
        self.x.run_(v, output="external")
        self.app.enqueue(v, "undo", 8, ["tr"], output="undo")
        self.app.enqueue(v, "bazarr", 1, force=True)
        with patch.object(E, "load_or_measure") as measure:
            self.app._run_job(self.db.next_job())
            measure.assert_not_called()
        self.app._run_job(self.db.next_job())
        self.assertEqual(self.db.tracks(v)["tr"]["status"], "undone")

    def test_backup_works_even_when_the_original_is_removed_during_export(self):
        import zipfile
        v, original = self.overwrite_spanish()
        b = self.db.backups(v)["es"]
        write = zipfile.ZipFile.write

        def concurrent_delete(z, *args, **kwargs):
            if original.exists():
                E.remove_backup(self.db, v, b)
            return write(z, *args, **kwargs)

        with tempfile.TemporaryDirectory(dir=self.x.state) as stage:
            with patch.object(zipfile.ZipFile, "write", concurrent_delete):
                archive = W.write_backup(self.app, stage)
            self.assertFalse(original.exists())
            with zipfile.ZipFile(archive) as z:
                self.assertIsNone(z.testzip())
                self.assertIn(str(original.relative_to(self.x.state)), json.loads(z.read("manifest.json"))["sha1"])
                z.extractall(self.x.state)
        restored = DB(os.path.join(self.x.state, "dimmarr.db"))
        self.addCleanup(restored.c.close)
        self.assertEqual(E.verify_backup(restored.backups(v)["es"]), b["meta"]["originalHash"])
        E.undo(v, self.cfg, restored, self.x.state)
        self.assertIn("Una", extract(v, subs(v)[0]["index"]))

    def test_backup_export_rejects_missing_and_corrupt_originals(self):
        v, original = self.overwrite_spanish()
        original.write_text("corrupt")
        for missing in (False, True):
            if missing:
                original.unlink()
            with tempfile.TemporaryDirectory(dir=self.x.state) as stage, self.assertRaises(W.Api) as e:
                W.write_backup(self.app, stage)
            self.assertEqual(e.exception.status, 409)
            self.assertIn("es", self.db.backups(v))

    def test_failed_settings_save_is_atomic(self):
        listener = Mock()
        self.app.cfg.listeners.append(listener)
        old = self.app.cfg.public()
        with patch.object(self.app.cfg, "save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.app.cfg.update({"outputMode": "overwrite"}, None)
            with self.assertRaises(OSError):
                self.app.cfg.regenerate_api_key()
        listener.assert_not_called()
        self.assertEqual(old, self.app.cfg.public())

    def test_preview_token_binds_exact_languages_and_worker_rechecks(self):
        v = self.x.video()
        self.db.put_file(v, E.sig(v), {}, ["tr"])
        plan, output, token = self.app.mass_plan(["all"])
        self.assertEqual(plan, {v: ["tr"]})
        self.db.put_file(v, E.sig(v), {}, ["es"])
        with self.assertRaises(ValueError):
            self.app.mass_apply(["all"], preview_token=token)
        self.assertEqual(self.db.queue_count(), 0)
        self.db.put_file(v, E.sig(v), {}, ["tr"])
        self.app.mass_apply(["all"], preview_token=token)
        self.db.put_track(v, "tr", status="undone")
        with patch.object(E, "process") as run:
            self.app._run_job(self.db.next_job())
            run.assert_not_called()

    def test_failed_bazarr_feed_does_not_replay_history(self):
        v = self.x.video()
        old = {"key": "old", "lang": "tr", "subtitle": str(Path(v).with_suffix(".tr.srt"))}
        b = Mock()
        b.recent.side_effect = [OSError("offline"), [], [old], [], [dict(old, key="new"), old], []]
        b.video_for.return_value = v
        self.app.connection = lambda kind: b
        self.app.enabled = lambda kind: kind == "bazarr"
        self.app.poll_bazarr()
        self.assertEqual(self.db.kv_get("bazarrFeeds"), ["movies"])
        self.app.poll_bazarr()
        self.assertEqual(self.db.queue_count(), 0)
        self.app.poll_bazarr()
        self.assertEqual(self.db.queue_count(), 1)
        b.video_for.assert_called_once_with(dict(old, key="new"))

    def test_learned_folders_used_for_repair_and_preview(self):
        v = self.x.video(tr=False)
        d = Path(self.x.lib) / "Learned"
        d.mkdir()
        (d / Path(v).with_suffix(".tr.srt").name).write_text(TR.replace("\n\n", "\n"))
        self.db.kv_set("learnedSubtitleDirs", ["Learned"])
        cfg = self.app.effective_settings()
        E.process(v, cfg, self.db, self.x.state, output="external")
        self.assertEqual(self.app.loose_sources(v), {"tr"})
        self.assertTrue(E.preview(v, "tr", cfg, self.db, self.x.state))
        with self.assertRaisesRegex(E.Skip, "no eligible"):
            E.preview(v, "tr", dict(cfg, sources="embedded_only"), self.db, self.x.state)

    def test_plex_download_rechecks_playback_and_skips_forced_sources(self):
        v = self.x.video(tr=False)
        Path(v).with_suffix(".en.forced.srt").write_text(TR)
        self.cfg["skipForced"] = True
        self.cfg["connections"]["plex"]["downloads"] = True
        self.db.put_file(v, E.sig(v), {}, ["en"])
        plex = Mock(c={"pathMappings": []})
        plex.videos.return_value = ["11"]
        plex.downloads.return_value = [("11", v, {"id": "1", "key": "k", "languageCode": "eng", "codec": "srt"})]
        plex.fetch.return_value = TR.encode()
        self.app.plex = lambda: plex
        self.app.playing = Mock(side_effect=[set(), {v}, set(), set()])
        self.app.poll_plex(full=True)
        target = Path(v).with_suffix(".en.srt")
        self.assertFalse(target.exists())
        self.assertEqual(self.db.kv_get("plexWaiting"), ["11"])
        self.app.poll_plex(full=True)
        self.assertTrue(target.exists())
        self.assertEqual(self.db.queue_list()[0]["langs"], ["en"])

    def test_plex_undo_ignores_stale_dimmed_stream(self):
        plex = I.Plex(self.cfg["connections"]["plex"])
        old = dict(id="10", languageCode="tur", selected="1", key="/10", file="x.tr.dimmed.srt")
        new = dict(id="11", languageCode="tur", key="/11", file="x.tr.srt")
        plex.item = Mock(side_effect=[("1", "1", [old]), ("1", "1", [new, old])])
        plex.req = Mock()
        plex.select_dimmed("x", {"tr": {"any": True}}, "auto", "tr", ["tr"], attempts=2, wait=0,
                           before=[old], is_dimmed=self.app._dimmed_stream(self.cfg))
        self.assertEqual(plex.req.call_args.kwargs["subtitleStreamID"], "11")

    def test_unknown_sessions_defer_writes(self):
        v = self.x.video()
        srv = Mock()
        srv.playing.side_effect = [{v}, OSError("offline"), set()]
        self.app.media_servers = lambda: [("plex", srv)]
        self.assertTrue(self.app.unsafe_to_write(v))
        with self.assertRaisesRegex(E.Skip, "defer:"):
            self.app.unsafe_to_write(v)
        self.assertIn(v, self.app.playing())
        self.assertFalse(self.app.unsafe_to_write(v))

    def test_cleanup_only_removes_generated_temporaries(self):
        v = self.x.video()
        generated = Path(E.tmp_beside(v, ".dimmarr.tmp"))
        older = Path(E.tmp_beside(v, ".dimmarr.tmp.mkv"))              # the name in versions up to 0.3.8
        unrelated = Path(self.x.lib) / ".my.dimmarr.tmp.notes"
        unrelated.write_text("keep")
        self.app.cleanup_leftovers()
        self.assertTrue(unrelated.exists())
        self.assertFalse(generated.exists())
        self.assertFalse(older.exists())

    def test_scan_handles_old_timestamps_and_preserved_modification_time(self):
        v = self.x.video()
        self.x.run_(v, output="external")
        self.cfg.update(autoProcessNew=True, includeUndetermined=True)
        self.db.kv_set("installed", time.time())
        self.app.scan()
        self.assertEqual(self.db.queue_count(), 0)
        original = Path(v).with_suffix(".tr.srt")
        before = original.stat()
        original.write_text(TR.replace("Son", "NOW"))
        os.utime(original, ns=(before.st_atime_ns, before.st_mtime_ns))
        unlabelled = Path(v).with_suffix(".srt")
        unlabelled.write_text(TR)
        os.utime(unlabelled, (1, 1))
        self.app.scan()
        self.assertEqual(self.db.queue_list()[0]["langs"], ["tr", "und"])
        self.x.run_(v, output="external", job_langs=["tr"])
        self.assertIn("NOW", Path(v).with_suffix(".tr.dimmed.srt").read_text())

    def test_undo_rechecks_playback_before_replacing_an_mkv(self):
        v, original = self.overwrite_spanish()
        before = E.sig(v)
        with self.assertRaisesRegex(E.Skip, "defer:playing"):
            E.undo(v, self.cfg, self.db, self.x.state, is_playing=Mock(side_effect=[False, True]))
        self.assertEqual(before, E.sig(v))
        self.assertTrue(original.exists())
        self.assertIn("es", self.db.backups(v))

    def test_failed_embedded_overwrite_does_not_leave_a_false_replacement(self):
        v = self.x.video("emb_es.mkv", tr=False)
        self.cfg["overwriteEmbedded"] = "replace"
        before = E.sig(v)
        with patch.object(E, "_mux", side_effect=RuntimeError("failed")), self.assertRaises(RuntimeError):
            E.process(v, self.cfg, self.db, self.x.state, output="overwrite")
        self.assertEqual(E.sig(v), before)
        self.assertFalse(self.db.backups(v))

    def test_commit_refuses_a_filesystem_without_safe_publication(self):
        target = Path(self.x.lib) / "subtitle.srt"
        new = target.with_suffix(".tmp")
        target.write_text("original")
        new.write_text("new")
        with patch.object(E, "_rename_noreplace", return_value=None), patch.object(os, "link", side_effect=OSError):
            with self.assertRaises(RuntimeError):
                E.commit(str(new), str(target), E.sig(target))
        self.assertEqual(target.read_text(), "original")
        self.assertEqual(new.read_text(), "new")


class KeepsTrack(unittest.TestCase):
    """interrupted jobs, renamed folders, lost originals: nothing is lost and no file is stuck afterwards"""
    def setUp(self):
        self.d = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.lib = os.path.join(self.d, "lib")
        os.makedirs(os.path.join(self.lib, "keep"))
        E.spit(os.path.join(self.lib, "keep", "x.txt"), "x")
        with patch("dimmarr.app.logs.setup"):
            self.app = App(os.path.join(self.d, "config"))
        self.app.cfg.data.update(rootFolders=[{"path": self.lib, "type": "movies"}], gpu="cpu", settleSeconds=0)
        self.app.db.kv_set("installed", time.time() - 3600)
        self.addCleanup(self.app.db.c.close)

    def video(self, folder="Old", src="plain.mkv", **files):
        d = os.path.join(self.lib, folder)
        os.makedirs(d)
        shutil.copy(f"{SRC}/{src}", f"{d}/M.mkv")
        for lang, text in files.items():
            E.spit(f"{d}/M.{lang}.srt", text)
        return f"{d}/M.mkv"

    def run_jobs(self):
        while job := self.app.db.next_job():
            self.app._run_job(job)

    def dim(self, video, **kw):
        self.app.enqueue(video, "manual", 1, None, True, **kw)
        self.run_jobs()

    def statuses(self, video):
        return {l: (t["status"], t["err"]) for l, t in self.app.db.tracks(video).items()}

    def test_a_job_interrupted_between_two_languages(self):
        v = self.video(en=ES, tr=TR)
        asked = []
        def someone_presses_play(path):
            asked.append(path)
            if len(asked) == 3:
                raise E.Skip("defer:playing")
            return False
        self.app.unsafe_to_write = someone_presses_play
        self.dim(v)
        self.assertTrue(os.path.exists(v[:-4] + ".en.dimmed.srt"))
        self.assertFalse(os.path.exists(v[:-4] + ".tr.dimmed.srt"))
        self.app.unsafe_to_write = lambda path: False
        self.app.db.x("update queue set notbefore=0")
        self.run_jobs()
        self.assertEqual(self.statuses(v), {"en": ("done", None), "tr": ("done", None)})
        E.spit(v[:-4] + ".en.dimmed.srt", "mine")
        self.app.db.x("delete from tracks")
        self.dim(v)
        self.assertEqual(rd(v[:-4] + ".en.dimmed.srt"), "mine", "never a file Dimmarr didn't write")

    def test_a_renamed_folder_or_file_keeps_its_dimmed_file(self):
        v = self.video(tr=TR)
        self.dim(v)
        os.rename(os.path.dirname(v), os.path.join(self.lib, "New"))       # nobody told Dimmarr
        n = os.path.join(self.lib, "New", "M.mkv")
        self.app.scan()
        self.run_jobs()
        self.assertEqual(self.statuses(n), {"tr": ("done", None)})
        m = os.path.join(self.lib, "New", "Better Name.mkv")               # Radarr did
        for end in (".mkv", ".tr.srt", ".tr.dimmed.srt"):
            os.rename(n[:-4] + end, m[:-4] + end)
        self.app.moved(n, m)
        self.assertEqual((self.statuses(n), self.statuses(m)), ({}, {"tr": ("done", None)}))
        self.dim(m)
        self.assertEqual(self.statuses(m), {"tr": ("done", None)})
        self.app.db.x("delete from tracks")                                 # undo knows its own file without a record
        E.undo(m, self.app.cfg.data, self.app.db, self.app.config_dir)
        self.assertEqual(sorted(os.listdir(os.path.dirname(m))), ["Better Name.mkv", "Better Name.tr.srt"])

    def later(self):
        from dimmarr.app import BACKUP_GRACE_DAYS
        self.app.db.x("update backups set orphaned=orphaned-?", ((BACKUP_GRACE_DAYS + 1) * 86400,))
        self.app.housekeeping()

    def test_originals_follow_a_renamed_folder(self):
        self.app.cfg.data.update(outputMode="overwrite", overwriteEmbedded="replace", autoProcessNew=False)
        a, b = self.video("A", tr=TR), self.video("B", "emb_es.mkv")
        self.dim(a); self.dim(b)
        for x in "AB":
            os.rename(os.path.join(self.lib, x), os.path.join(self.lib, x + "2"))
        a, b = os.path.join(self.lib, "A2", "M.mkv"), os.path.join(self.lib, "B2", "M.mkv")
        self.app.scan()
        self.later()
        self.assertEqual((list(self.app.db.backups(a)), list(self.app.db.backups(b))), (["tr"], ["es"]))
        for v in (a, b):
            E.undo(v, self.app.cfg.data, self.app.db, self.app.config_dir)
        self.assertEqual(rd(a[:-4] + ".tr.srt"), TR)
        self.assertFalse(any(tg(s).get("dimmarr") for s in subs(b)))

    def test_originals_are_looked_for_before_they_are_deleted(self):
        self.app.cfg.data.update(outputMode="overwrite", overwriteEmbedded="replace", autoProcessNew=False)
        a, b, c = self.video("A", tr=TR), self.video("B", "emb_es.mkv"), self.video("C", tr=TR.replace("Son", "NOW!"))
        for v in (a, b, c):
            self.dim(v)
        for x in "AB":
            os.rename(os.path.join(self.lib, x), os.path.join(self.lib, x + "2"))
        shutil.rmtree(os.path.join(self.lib, "C"))
        relink, self.app._relink = self.app._relink, lambda *a, **kw: None          # indexed by an older version
        self.app.scan()
        self.app._relink = relink
        self.app.cfg.data["rootFolders"].append({"path": os.path.join(self.d, "offline"), "type": "movies"})
        self.later()
        self.assertEqual(self.app.db.orphaned_count(), 3, "the video may be in the folder that is offline")
        self.app.cfg.data["rootFolders"].pop()
        self.app.housekeeping()
        self.assertEqual(self.app.db.orphaned_count(), 0)
        self.assertEqual([list(self.app.db.backups(os.path.join(self.lib, x, "M.mkv"))) for x in ("A2", "B2", "C")],
                         [["tr"], ["es"], []], "only the deleted video's is gone")
        # two originals that look the same once dimmed: which one belongs to the file that's left can't be told
        d, e = self.video("D", tr=TR.replace("Son", "x")), self.video("E", tr=TR.replace("Son", "x") + "\n")
        self.dim(d); self.dim(e)
        os.rename(os.path.dirname(d), os.path.join(self.lib, "D2"))
        shutil.rmtree(os.path.dirname(e))
        self.app.scan()
        self.later()
        self.assertEqual(self.app.db.orphaned_count(), 2, "both are kept")

    def test_undo_keeps_the_only_subtitle(self):
        self.app.cfg.data.update(outputMode="embedded", originalHandling="extract")
        v = self.video("A", "emb_es.mkv")
        self.dim(v)
        E.spit(v[:-4] + ".tr.srt", TR)
        self.dim(v)
        self.assertEqual(len(subs(v)), 2)
        os.remove(v[:-4] + ".es.srt")
        E.undo(v, self.app.cfg.data, self.app.db, self.app.config_dir)
        self.assertEqual([tg(s).get("language") for s in subs(v)], ["spa"], "Turkish has its original, Spanish doesn't")
        with self.assertRaisesRegex(RuntimeError, "only one left"):
            E.undo(v, self.app.cfg.data, self.app.db, self.app.config_dir)
        self.assertEqual(len(subs(v)), 1)

    def test_subtitle_files_in_old_encodings(self):
        lines = ["Merhaba", "Çok güzel şarkı", "Işık söndü", "Son"]
        cfg = self.app.effective_settings()
        head = "[Script Info]\nScriptType: v4.00+\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize\nStyle: Default,Arial,20\n\n" \
               "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        ass = head + "".join(f"Dialogue: 0,0:00:0{2*i}.00,0:00:0{2*i+1}.00,Default,,0,0,0,,{x}\n" for i, x in enumerate(lines))
        vtt = "WEBVTT\n\n" + "".join(f"00:00:0{2*i}.000 --> 00:00:0{2*i+1}.000\n{x}\n\n" for i, x in enumerate(lines))
        for ext, text in (("ass", ass), ("vtt", vtt)):
            for enc in ("cp1254", "utf-8", "utf-8-sig", "utf-16"):
                p = os.path.join(self.d, f"x.{ext}")
                E.spit(p, text.encode(enc), "wb")
                got = [E.re.sub(r"<[^>]*>|\{[^}]*\}", "", c[2]) for c in E.load_cues(p, cfg, self.d, "tr")]
                self.assertEqual(got, lines, (ext, enc))
        self.assertEqual([f for f in os.listdir(self.d) if f.startswith("conv-")], [])

    def test_a_replacement_interrupted_at_its_very_end(self):
        v = self.video(tr=TR)
        new = os.path.join(self.lib, "new"); shutil.copy(v, new)
        unlink = os.unlink
        def power_cut(path, *a, **kw):
            if path.endswith(".dimmarr.done"):
                raise KeyboardInterrupt
            return unlink(path, *a, **kw)
        synced = []
        with patch.object(E, "sync", side_effect=synced.append), patch.object(E.os, "unlink", side_effect=power_cut):
            with self.assertRaises(KeyboardInterrupt):
                E.commit(new, v, E.sig(v))
        self.assertEqual(synced, [new, os.path.dirname(v)], "on the disk before the old one goes")
        left = os.path.join(os.path.dirname(v), ".M.mkv.dimmarr.done")
        self.assertTrue(os.path.exists(left) and os.path.exists(v))
        self.app.cleanup_leftovers()
        self.assertFalse(os.path.exists(left))
        shutil.copy(v, new)
        E.commit(new, v, E.sig(v))
        os.rename(v, left)                 # the video itself is missing: never delete what may be the last copy
        self.app.cleanup_leftovers()
        self.assertTrue(os.path.exists(left))

    def test_a_job_that_breaks_does_not_hold_up_the_queue(self):
        v = self.video(tr=TR)
        self.app.titles = Mock(side_effect=PermissionError(13, "Permission denied"))
        E.spit(v, "not a video")
        self.dim(v)
        self.assertEqual(self.app.db.queue_count(), 0, "a failure, not a crash")
        self.app.enqueue(v, "manual", 1, None, True)
        self.app._run_job = Mock(side_effect=lambda job: self.app.stop.set() or 1 / 0)
        with patch("dimmarr.app.time.sleep"):
            self.app._worker("fast", False)
        self.assertEqual((self.app.db.queue_count(), self.app.db.next_job()), (1, None), "later, after the others")


class Service(unittest.TestCase):
    """the App + web server: scan, Mass Apply, queue workers, API, auth, webhooks"""
    @classmethod
    def setUpClass(cls):
        cls.d = tempfile.mkdtemp(dir=TMP)
        cls.lib = os.path.join(cls.d, "tv")
        for n in ("A", "B"):
            p = os.path.join(cls.lib, f"Show {n}", "Season 1")
            os.makedirs(p)
            shutil.copy(f"{SRC}/emb_es.mkv", f"{p}/Show {n} - S01E01.mkv")
            shutil.copy(f"{SRC}/tr.srt", f"{p}/Show {n} - S01E01.tr.srt")
        old = time.time() - 86400
        for root, _, files in os.walk(cls.lib):
            for f in files:
                os.utime(os.path.join(root, f), (old, old))
        cfgdir = os.path.join(cls.d, "config")
        os.makedirs(cfgdir)
        with open(os.path.join(cfgdir, "config.json"), "w") as f:
            json.dump({"rootFolders": [{"path": cls.lib, "type": "series"}], "gpu": "cpu", "settleSeconds": 0, "outputMode": "embedded", "measureMode": "full",
                       "waitForPlex": False, "scanInterval": 0, "updateCheck": False, "port": 0}, f)
        cls.app = App(cfgdir)
        cls.app.db.kv_set("installed", time.time())       # existing library: only via Mass Apply
        cls.app.start()
        from http.server import ThreadingHTTPServer
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), W.make_handler(cls.app))
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.key = cls.app.cfg["apiKey"]

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown(); cls.srv.server_close()
        cls.app.stop.set()

    def call(self, method, path, body=None, key=True, raw=False):
        req = urllib.request.Request(self.base + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={**({"X-Api-Key": self.key} if key else {}), "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                b = r.read()
                return r.status, (b if raw else json.loads(b or b"null"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"null")

    def wait(self, cond, timeout=120):
        t = time.time()
        while time.time() - t < timeout:
            if cond():
                return True
            time.sleep(0.5)
        return False

    def test_1_api_requires_key(self):
        self.assertEqual(self.call("GET", "/api/v1/ping", key=False)[0], 200)
        self.assertEqual(self.call("GET", "/api/v1/system/status", key=False)[0], 401)
        st, s = self.call("GET", "/api/v1/system/status")
        self.assertEqual(st, 200); self.assertIn("version", s)
        self.assertEqual(self.call("GET", "/api/v1/nothing")[0], 404)

    def test_1_log_omits_query_values(self):
        with self.assertLogs("dimmarr.web", "DEBUG") as logs:
            self.call("GET", "/api/v1/ping?apikey=dummy-secret")
        self.assertIn("/api/v1/ping", str(logs.output))
        self.assertNotIn("dummy-secret", str(logs.output))

    def test_2_scan_mass_apply_and_workers(self):
        self.app.scan()
        st, langs = self.call("GET", "/api/v1/languages")
        self.assertEqual({(l["code"], l["files"]) for l in langs}, {("es", 2), ("tr", 2)})
        self.assertEqual(self.app.db.queue_count(), 0, "the existing library is not queued by a scan")
        st, r = self.call("POST", "/api/v1/command", {"name": "masspreview", "languages": ["tr"], "mode": "missing"})
        self.assertEqual(r["count"], 2)
        self.assertEqual(self.call("POST", "/api/v1/command", {"name": "massapply", "languages": ["es"],
                              "mode": "missing", "previewToken": r["previewToken"]})[0], 409)
        self.assertEqual(self.app.db.queue_count(), 0)
        st, r = self.call("POST", "/api/v1/command", {"name": "massapply", "languages": ["tr"], "mode": "missing",
                                                      "scope": [os.path.join(self.lib, "Show A")], "output": "embedded"})
        self.assertEqual(r["queued"], 1)
        self.assertTrue(self.wait(lambda: self.app.db.queue_count() == 0 and not any(
            v.get("job") for v in self.app.running.values())), "processed by the bulk worker")
        a = os.path.join(self.lib, "Show A", "Season 1", "Show A - S01E01.mkv")
        self.assertEqual(sorted(tg(s).get("language") for s in subs(a)), ["spa", "tur"], "only Turkish dimmed (Mass Apply choice)")
        st, h = self.call("GET", "/api/v1/history?event=processed")
        self.assertEqual(h["total"], 1); self.assertEqual(h["records"][0]["lang"], "tr")
        st, lib = self.call("GET", "/api/v1/library?kind=series")
        self.assertEqual({(x["title"], x["dimmed"], x["withSubs"]) for x in lib}, {("Show A", 1, 1), ("Show B", 0, 1)})
        st, files = self.call("GET", "/api/v1/library/files?path=" + urllib.parse.quote(os.path.join(self.lib, "Show A")))
        self.assertEqual(files[0]["tracks"]["tr"]["status"], "done")
        st, pv = self.call("GET", "/api/v1/preview?lang=tr&path=" + urllib.parse.quote(a))
        self.assertEqual(st, 200); self.assertEqual(pv["lines"][0][3], "#484848"); self.assertEqual(pv["lines"][3][3], "#FFFFFF")
        self.assertEqual(self.call("GET", "/api/v1/library/files?path=/etc")[0], 400, "only library folders")

    def test_3_webhook_new_download(self):
        b = os.path.join(self.lib, "Show B", "Season 1", "Show B - S01E01.mkv")
        st, r = self.call("POST", f"/api/v1/webhook/bazarr?apikey={self.key}", {"video": b}, key=False)
        self.assertEqual(r["queued"], 1)
        self.assertTrue(self.wait(lambda: len([s for s in subs(b) if tg(s).get("dimmarr")]) == 2), "both languages (mode all)")
        self.assertEqual(self.call("POST", "/api/v1/webhook/bazarr?apikey=wrong", {"video": b}, key=False)[0], 401)
        st, r = self.call("POST", f"/api/v1/webhook/sonarr?apikey={self.key}", {"eventType": "Test"}, key=False)
        self.assertEqual(st, 200)

    def test_4_settings_api(self):
        st, s = self.call("GET", "/api/v1/settings")
        self.assertNotIn("passwordHash", s["values"]); self.assertIn("sections", s["schema"])
        st, r = self.call("PUT", "/api/v1/settings", {"darkNits": 50, "brightNits": 10})
        self.assertEqual(st, 400)
        fp = s["styleFingerprint"]
        st, r = self.call("PUT", "/api/v1/settings", {"darkColor": "#404040"})
        self.assertNotEqual(r["styleFingerprint"], fp)
        st, r = self.call("POST", "/api/v1/command", {"name": "masspreview", "languages": ["tr"], "mode": "outdated"})
        self.assertGreaterEqual(r["count"], 1, "files dimmed before the change are 'outdated'")
        self.call("PUT", "/api/v1/settings", {"darkColor": "#484848"})

    def test_5_logs_api(self):
        logging = __import__("logging")
        logging.getLogger("dimmarr.test").warning("a warning for the test")
        logging.getLogger("dimmarr.test").error("an error for the test")
        st, r = self.call("GET", "/api/v1/system/logs?level=warning&component=Test")
        self.assertEqual([x["level"] for x in r["records"]], ["error", "warning"])
        st, r = self.call("GET", "/api/v1/system/logs?level=error&component=Test")
        self.assertEqual([x["message"] for x in r["records"]], ["an error for the test"])

    def test_6_forms_login(self):
        self.app.cfg.update({"username": "admin", "password": "s3cret", "authMethod": "forms"}, W.hash_password)
        try:
            jar = http.cookiejar.CookieJar()
            class NoRedirect(urllib.request.HTTPRedirectHandler):
                def redirect_request(self, *a, **k):
                    return None
            op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect)
            def get(p):
                try:
                    return op.open(self.base + p, timeout=10)
                except urllib.error.HTTPError as e:
                    return e
            r = get("/")
            self.assertEqual(r.code, 302); self.assertIn("/login", r.headers["Location"])
            def login(pw):
                data = urllib.parse.urlencode({"username": "admin", "password": pw, "returnUrl": "/system/status"}).encode()
                try:
                    return op.open(urllib.request.Request(self.base + "/login", data=data), timeout=10)
                except urllib.error.HTTPError as e:
                    return e
            r = login("wrong")
            self.assertIn("error=1", r.headers["Location"])
            r = login("s3cret")
            self.assertEqual(r.headers["Location"], "/system/status")
            r = get("/")
            self.assertEqual(r.code, 200)
            html = r.read().decode()
            self.assertIn(self.key, html, "the key is only inside the logged-in page")
            self.assertIsNone(r.headers.get("Access-Control-Allow-Origin"))
            self.assertEqual(r.headers.get("X-Frame-Options"), "SAMEORIGIN")
            self.assertEqual(get("/login?returnUrl=//evil.com").code, 200)
            r = login("s3cret")
            self.assertTrue(r.headers["Location"].startswith("/"))
        finally:
            self.app.cfg.update({"authMethod": "none"}, W.hash_password)

    def test_8_paths_outside_library_and_keepalive(self):
        evil = urllib.parse.quote(os.path.join(self.lib, "..", "..", "config", "config.json"))
        self.assertEqual(self.call("GET", "/api/v1/preview?lang=tr&path=" + evil)[0], 400)
        self.assertEqual(self.call("GET", "/api/v1/library/files?path=" + urllib.parse.quote(self.lib + "/../")) [0], 400)
        st, r = self.call("POST", "/api/v1/command", {"name": "process", "paths": ["/etc/passwd.mkv", self.lib + "/../x.mkv"]})
        self.assertEqual(r["queued"], 0)
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.srv.server_address[1], timeout=10)
        try:
            for _ in range(3):      # bodies the handler does not use must not break the next request on the connection
                c.request("POST", "/api/v1/queue/resume", body=json.dumps({"x": "y" * 500}),
                          headers={"X-Api-Key": self.key, "Content-Type": "application/json"})
                r1 = c.getresponse(); r1.read()
                c.request("GET", "/api/v1/system/status", headers={"X-Api-Key": self.key})
                r2 = c.getresponse(); body = r2.read()
                self.assertEqual((r1.status, r2.status), (200, 200)); self.assertIn(b"version", body)
        finally:
            c.close()

    def test_9_no_key_in_scripts_and_bad_lengths(self):
        st, js = self.call("GET", "/static/app.js", raw=True)
        self.assertNotIn(self.key.encode(), js)
        import socket
        s = socket.create_connection(("127.0.0.1", self.srv.server_address[1]), timeout=10)
        try:
            s.sendall(b"POST /api/v1/ping HTTP/1.1\r\nHost: x\r\nContent-Length: -1\r\n\r\n")
            self.assertIn(b" 400 ", s.recv(200))
        finally:
            s.close()

    def test_z1_unmounted_library_keeps_records(self):
        self.app.scan()
        n0 = self.app.db.q("select count(*) from files")[0][0]
        t0 = self.app.db.q("select count(*) from tracks")[0][0]
        self.assertGreater(n0, 0)
        moved = self.lib + ".away"
        os.rename(self.lib, moved); os.makedirs(self.lib)          # NAS not mounted: empty folder
        try:
            self.app.scan()
            self.assertEqual(self.app.db.q("select count(*) from files")[0][0], n0, self.app.db.q("select path from files"))
            self.app.forget_if_removed(os.path.join(self.lib, "Show A", "Season 1", "Show A - S01E01.mkv"))
            self.assertEqual(self.app.db.q("select count(*) from files")[0][0], n0, "a job for a missing share keeps it too")
            self.assertEqual(self.app.db.q("select count(*) from tracks")[0][0], t0)
        finally:
            os.rmdir(self.lib); os.rename(moved, self.lib)

    def test_z2_replaced_video_is_redone_by_scan(self):
        self.app.cfg.update({"autoProcessNew": True}, W.hash_password)
        a = os.path.join(self.lib, "Show A", "Season 1", "Show A - S01E01.mkv")
        self.app.scan()
        self.assertTrue(any(tg(s).get("dimmarr") for s in subs(a)))
        shutil.copy(f"{SRC}/emb_es.mkv", a + ".new"); os.replace(a + ".new", a)     # "Sonarr upgrade"
        old = time.time() - 3600
        os.utime(a, (old, old))
        self.app.scan()
        self.assertTrue(self.wait(lambda: self.app.db.queue_count() == 0 and not any(
            v.get("job") for v in self.app.running.values()) and any(tg(s).get("dimmarr") for s in subs(a))))

    def test_z3_overwrite_backup_removed_with_the_video(self):
        d = os.path.join(self.lib, "Show C", "Season 1")
        os.makedirs(d)
        v = os.path.join(d, "Show C - S01E01.mkv")
        shutil.copy(f"{SRC}/plain.mkv", v); shutil.copy(f"{SRC}/tr.srt", os.path.splitext(v)[0] + ".tr.srt")
        cfg = dict(self.app.cfg.data, settleSeconds=0)
        E.process(v, cfg, self.app.db, self.app.config_dir, output="overwrite", style_fp="x")
        bk = self.app.db.backups(v)["tr"]["backup"]
        self.assertTrue(os.path.exists(bk))
        self.assertEqual(self.app.forget_deleted([], [os.path.join(self.lib, "Show C")]), 0, "still there: kept")
        shutil.rmtree(os.path.join(self.lib, "Show C"))           # Sonarr deletes the series
        self.assertEqual(self.app.forget_deleted([], [os.path.join(self.lib, "Show C")]), 1)
        self.assertFalse(os.path.exists(bk)); self.assertEqual(self.app.db.backups(v), {})
        self.assertIsNone(self.app.db.file(v))

    def test_z5_rename_keeps_backup(self):
        d = os.path.join(self.lib, "Show D", "Season 1")
        os.makedirs(d)
        v = os.path.join(d, "Show D - S01E01.mkv")
        shutil.copy(f"{SRC}/plain.mkv", v); shutil.copy(f"{SRC}/tr.srt", os.path.splitext(v)[0] + ".tr.srt")
        E.process(v, dict(self.app.cfg.data, settleSeconds=0), self.app.db, self.app.config_dir, output="overwrite",
                  style_fp="x")
        n = os.path.join(d, "Show D - S01E01 - Pilot.mkv")
        os.rename(v, n); os.rename(os.path.splitext(v)[0] + ".tr.srt", os.path.splitext(n)[0] + ".tr.srt")
        payload = {"eventType": "Rename", "series": {"path": os.path.join(self.lib, "Show D")},
                   "renamedEpisodeFiles": [{"previousPath": v, "path": n}]}
        st, r = self.call("POST", f"/api/v1/webhook/sonarr?apikey={self.key}", payload, key=False)
        self.assertEqual(st, 200)
        b = self.app.db.backups(n)["tr"]
        self.assertEqual(b["orig"], os.path.splitext(n)[0] + ".tr.srt")
        self.app.forget_if_removed(v)
        self.assertTrue(os.path.exists(b["backup"]), "the old path going away does not delete the backup")
        self.assertTrue(self.wait(lambda: self.app.db.queue_count() == 0 and not any(
            x.get("job") for x in self.app.running.values())))
        E.undo(n, dict(self.app.cfg.data), self.app.db, self.app.config_dir)
        self.assertEqual(rd(os.path.splitext(n)[0] + ".tr.srt"), TR)
        shutil.rmtree(os.path.join(self.lib, "Show D"))

    def test_z6_nested_mount_and_moved_folder(self):
        nas = os.path.join(self.lib, "nas")
        d = os.path.join(nas, "Show E", "Season 1")
        os.makedirs(d)
        v = os.path.join(d, "Show E - S01E01.mkv")
        shutil.copy(f"{SRC}/plain.mkv", v); shutil.copy(f"{SRC}/tr.srt", os.path.splitext(v)[0] + ".tr.srt")
        cfg = dict(self.app.cfg.data, settleSeconds=0)
        E.process(v, cfg, self.app.db, self.app.config_dir, output="overwrite", style_fp="x")
        away = nas + ".away"
        os.rename(nas, away); os.makedirs(nas)                     # a share mounted inside the library is missing
        try:
            self.assertFalse(self.app.forget_if_removed(v))
            self.assertIn("tr", self.app.db.backups(v))
        finally:
            os.rmdir(nas); os.rename(away, nas)
        # the series folder is moved outside Sonarr: the old path is forgotten, the backup waits and follows
        d2 = os.path.join(self.lib, "Show E2", "Season 1")
        os.makedirs(os.path.dirname(d2))
        shutil.move(d, d2); shutil.rmtree(nas)
        self.assertTrue(self.app.forget_if_removed(v))
        self.assertEqual(self.app.db.backups(v)["tr"]["orphaned"] is not None, True)
        v2 = os.path.join(d2, "Show E - S01E01.mkv")
        os.utime(v2, (time.time() - 3600,) * 2)
        E.process(v2, cfg, self.app.db, self.app.config_dir, style_fp="x")
        b = self.app.db.backups(v2)["tr"]
        self.assertIsNone(b["orphaned"]); self.assertEqual(rd(b["backup"]), TR)
        self.assertEqual(subs(v2), [], "still overwritten in place, not embedded")
        E.undo(v2, cfg, self.app.db, self.app.config_dir)
        self.assertEqual(rd(os.path.splitext(v2)[0] + ".tr.srt"), TR)
        shutil.rmtree(os.path.join(self.lib, "Show E2"))

    def test_z7_newer_request_wins(self):
        b = os.path.join(self.lib, "Show B", "Season 1", "Show B - S01E01.mkv")
        self.app.db.kv_set("bulkPaused", True)
        try:
            self.app.db.enqueue(b, ["tr"], "mass apply", 9, False, "external")
            self.app.enqueue(b, "undo", 2, None, False, "undo")
            self.assertEqual([(r["prio"], r["output"]) for r in self.app.db.queue_list() if r["path"] == b], [(2, "undo")])
            self.app.db.kv_set("bulkPaused", True)
        finally:
            self.app.db.kv_set("bulkPaused", False)
        self.assertTrue(self.wait(lambda: self.app.db.queue_count() == 0 and not any(
            x.get("job") for x in self.app.running.values())))

    def test_z9_backup_zip_and_rerun_cancel(self):
        import zipfile, io
        bdir = os.path.join(self.app.config_dir, "backups", "x"); os.makedirs(bdir, exist_ok=True)
        wr(os.path.join(bdir, "tr-a.srt"), TR)
        st, raw = self.call("GET", "/api/v1/system/backup", raw=True)
        self.assertIn("backups/x/tr-a.srt", zipfile.ZipFile(io.BytesIO(raw)).namelist())
        shutil.rmtree(bdir)
        db = self.app.db
        db.enqueue("/x/a.mkv", None, "mass apply", 9, False, "external")
        j = db.next_job(); db.enqueue("/x/a.mkv", None, "mass apply", 9, False, "external")   # rerun set while running
        db.cancel_opposite("/x/a.mkv", True, [j["id"]])
        self.assertFalse(db.finish(j["id"]), "the older processing does not run again after a newer Undo")
        self.assertEqual([r for r in db.queue_list() if r["path"] == "/x/a.mkv"], [])

    def test_z4_undo_command_and_mass_output(self):
        b = os.path.join(self.lib, "Show B", "Season 1", "Show B - S01E01.mkv")
        self.app.db.kv_set("bulkPaused", True)
        try:
            st, r = self.call("POST", "/api/v1/command", {"name": "massapply", "languages": ["all"], "mode": "all"})
            st, q = self.call("GET", "/api/v1/queue")
            self.assertTrue(q["items"]); self.assertEqual({x["output"] for x in q["items"]}, {"external"}, "Mass Apply default")
            self.assertEqual(self.call("POST", "/api/v1/command", {"name": "massapply", "languages": ["all"],
                                                                   "output": "sideways"})[0], 400)
        finally:
            self.call("POST", "/api/v1/queue/clear", {"bulkOnly": True})
            self.app.db.kv_set("bulkPaused", False)
        if not any(tg(s).get("dimmarr") for s in subs(b)):
            self.app.enqueue(b, "test", 1, None, True, "embedded")
            self.assertTrue(self.wait(lambda: any(tg(s).get("dimmarr") for s in subs(b))))
        st, r = self.call("POST", "/api/v1/command", {"name": "undo", "paths": [b]})
        self.assertEqual(r["queued"], 1)
        self.assertTrue(self.wait(lambda: not any(tg(s).get("dimmarr") for s in subs(b))))
        self.assertTrue(self.wait(lambda: all(t["status"] == "undone" for t in self.app.db.tracks(b).values())))
        self.assertFalse(self.app._needs_auto(b, None, self.app.cfg.data, 0, True, True), "undone files stay undone")

    def test_z10_bazarr_subtitle_folders(self):
        self.app.db.kv_set("bazarrSubtitleFolders", {"mode": "relative", "folders": ["Altyazi"]})
        self.app.cfg.data["connections"]["bazarr"].update(enabled=True, apiKey="k")
        try:
            self.assertEqual(self.app.subtitle_folders()[-1], "Altyazi")
            st, r = self.call("GET", "/api/v1/settings")
            self.assertEqual(r["derived"]["subtitleFolders"]["bazarr"], ["Altyazi"])
        finally:
            self.app.cfg.data["connections"]["bazarr"].update(enabled=False, apiKey="")
            self.app.db.kv_set("bazarrSubtitleFolders", {})

    def test_z11_root_folders_offered_once(self):
        gone, later = os.path.join(self.d, "downloads"), os.path.join(self.d, "movies")
        class Stub:
            def root_folders(self): return [gone, later]
        orig = self.app.connection
        self.app.connection = lambda kind: Stub()
        try:
            with self.assertLogs("dimmarr.connections", "WARNING") as l:
                self.app._import_root_folders("radarr")
            self.assertEqual(len(l.output), 2, "both invisible roots are reported the first time")
            os.makedirs(gone)
            self.app._import_root_folders("radarr")
            self.assertIn(gone, [r["path"] for r in self.app.cfg["rootFolders"]], "offered once it is visible")
            self.app.cfg.update({"rootFolders": [r for r in self.app.cfg["rootFolders"] if r["path"] != gone]}, None)
            os.rmdir(gone)
            with self.assertLogs("dimmarr.connections", "WARNING") as l:
                self.app._import_root_folders("radarr")
            self.assertEqual(len(l.output), 1, "a removed, offered root is not nagged about again")
            self.assertIn(later, l.output[0])
        finally:
            self.app.connection = orig
            self.app.db.kv_set("importedRoots.radarr", [])

    def test_z12_bulk_work_steps_aside_for_downloads(self):
        self.assertFalse(self.app.downloads_waiting())
        self.app.running["fast"] = {"job": 999, "path": "/x", "source": "sonarr", "started": time.time()}
        try:
            self.assertTrue(self.app.downloads_waiting(), "a download is being dimmed")
        finally:
            self.app.running.pop("fast", None)
        self.app.db.enqueue("/nowhere/x.mkv", None, "sonarr", 1, False)
        try:
            self.assertTrue(self.app.downloads_waiting(), "a download is ready to start")
        finally:
            self.app.db.x("delete from queue where path=?", ("/nowhere/x.mkv",))
        self.app.db.enqueue("/nowhere/y.mkv", None, "mass apply", 9, False)
        try:
            self.assertFalse(self.app.downloads_waiting(), "bulk work does not wait for itself")
        finally:
            self.app.db.x("delete from queue where path=?", ("/nowhere/y.mkv",))

    def test_z13_titles_instead_of_file_names(self):
        a = os.path.join(self.lib, "Show A", "Season 1", "Show A - S01E01.mkv")
        t = self.app.titles([a, os.path.join(self.lib, "Show A", "Season 1", "Show.A.2026-11-30.mkv"),
                             os.path.join(self.lib, "Show A", "extras.mkv"), "/elsewhere/x.mkv"])
        self.assertEqual(t[a], "Show A S01E01")
        self.assertEqual(sorted(t.values()), ["Show A 2026-11-30", "Show A S01E01"], "no guess when the name says nothing")
        self.app.db.kv_set("bulkPaused", True)
        try:
            self.app.db.enqueue(a, None, "mass apply", 9, False)
            st, q = self.call("GET", "/api/v1/queue")
            self.assertEqual([x["title"] for x in q["items"] if x["path"] == a], ["Show A S01E01"])
        finally:
            self.call("POST", "/api/v1/queue/clear", {"bulkOnly": True})
            self.app.db.kv_set("bulkPaused", False)

    def test_z14_notifications_and_episode_names(self):
        got = []
        class Sink(BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.headers.get("Content-Type"), self.rfile.read(int(self.headers["Content-Length"])).decode()))
                self.send_response(204); self.end_headers()
            def log_message(self, *a): pass
        sink = ThreadingHTTPServer(("127.0.0.1", 0), Sink)
        threading.Thread(target=sink.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{sink.server_address[1]}/hook"
        try:
            for service, check in (("discord", lambda b: json.loads(b)["content"].startswith("**Dimmarr**")),
                                   ("ntfy", lambda b: b.startswith("Dimmarr\n")),
                                   ("webhook", lambda b: json.loads(b)["app"] == "Dimmarr")):
                st, r = self.call("POST", "/api/v1/connections/test", {"kind": "notify", "values": {"service": service, "url": url}})
                self.assertTrue(r["ok"], r); self.assertTrue(check(got[-1][1]), got[-1])
            self.app.cfg.update({"connections": {"notify": {"enabled": True, "service": "webhook", "url": url, "onHealth": False}}}, None)
            got.clear()
            for i in range(14):
                self.app.notify("failed", f"Could not dim file {i}")
            self.app.notify("health", "Sonarr can't be reached")          # turned off above
            self.assertEqual(got, [], "collected first")
            self.app._send_notes()
            self.assertEqual(len(got), 1, "one message for many failures")
            msg = json.loads(got[0][1])["message"]
            self.assertIn("file 0", msg); self.assertIn("and 4 more", msg); self.assertNotIn("Sonarr", msg)
        finally:
            sink.shutdown(); sink.server_close()
            self.app.cfg.update({"connections": {"notify": {"enabled": False, "url": ""}}}, None)
        # episode names from Sonarr, with the file name as the fallback
        a = os.path.join(self.lib, "Show A", "Season 1", "Show A - S01E01.mkv")
        folder = os.path.join(self.lib, "Show A")
        class Sonarr:
            def episodes(self, sid): return {a: "S01E01 · Pilot"}
        keep = (self.app.connection, self.app.enabled, self.app._items.get("series"))
        self.app.connection, self.app.enabled = (lambda kind: Sonarr()), (lambda kind: kind == "sonarr")
        self.app._items["series"] = (time.time() + 60, [{"id": 7, "title": "Show A", "path": folder, "year": 2020}])
        try:
            self.assertEqual(self.app.titles([a])[a], "Show A S01E01 · Pilot")
            other = os.path.join(folder, "Season 1", "Show A - S01E09.mkv")
            self.assertEqual(self.app.titles([other])[other], "Show A S01E09", "a file Sonarr does not list")
        finally:
            self.app.connection, self.app.enabled = keep[0], keep[1]
            self.app._items.pop("series", None); self.app._episodes.clear()

    def test_z15_a_subtitle_downloaded_in_plex_is_dimmed(self):
        from xml.etree import ElementTree
        from dimmarr.integrations import Plex
        d = os.path.join(self.lib, "Show P", "Season 1")
        os.makedirs(d)
        p = os.path.join(d, "Show P - S01E01.mkv")
        shutil.copy(f"{SRC}/emb_es.mkv", p)
        old = time.time() - 86400
        os.utime(p, (old, old))
        a = os.path.join(self.lib, "Show A", "Season 1", "Show A - S01E01.mkv")
        a_srt = os.path.join(self.lib, "Show A", "Season 1", "Show A - S01E01.tr.srt")
        before_a = rd(a_srt)
        plex = Plex({"url": "http://plex", "token": "t", "pathMappings": [{"remote": "/tv", "local": self.lib}]})
        def video(key, path, *streams):
            return f'<Video ratingKey="{key}"><Media><Part file="/tv/{path}">' + "".join(
                '<Stream ' + " ".join(f'{k}="{v}"' for k, v in s.items()) + '/>' for s in streams) + '</Part></Media></Video>'
        dl = lambda id, lang, **kw: dict(id=id, key=f"/library/streams/{id}", streamType=3, languageCode=lang, format="srt",
                                         providerTitle="OpenSubtitles", sourceKey="/library/streams/9", transient=1, **kw)
        lib = {"1": video("1", "Show P/Season 1/Show P - S01E01.mkv",
                          dict(id=10, streamType=3, index=2, languageCode="spa", codec="srt"),
                          dl(11, "tur", selected=1), dl(12, "fra")),
               "2": video("2", "Show A/Season 1/Show A - S01E01.mkv", dl(13, "tur")),       # has its own Turkish
               "3": video("3", "Show B/Season 1/Show B - S01E01.mkv",                       # an older Plex: a file
                          dict(id=14, key="/library/streams/14", streamType=3, languageCode="tur", format="srt"))}
        asked = []
        def req(method, path, token=None, **kw):
            keys = path.rsplit("/", 1)[1].split(",")
            return ElementTree.fromstring("<MediaContainer>" + "".join(lib[k] for k in keys if k in lib) + "</MediaContainer>")
        plex.req = req
        plex.videos = lambda: ["1", "2", "3"]
        watching = ["1"]
        plex.playing_videos = lambda: asked.append("playing") or watching[:]
        plex.fetch = lambda key: asked.append(key) or TR.encode("utf-8")
        langs = (self.app.cfg.data["languageMode"], self.app.cfg.data["preferredLanguages"])
        self.app.cfg.data.update(languageMode="preferred", preferredLanguages=["tr"])
        self.app.plex = lambda: plex
        self.app.playing = lambda: {p}
        try:
            self.app.scan()
            self.app.db.kv_set("plexSweep", 0)
            self.app.poll_plex()
            saved = os.path.join(d, "Show P - S01E01.tr.srt")
            self.assertFalse(os.path.exists(saved), "nothing new next to a video that is being watched")
            self.assertEqual(asked, [])
            watching.clear()
            self.app.playing = lambda: set()
            self.app.poll_plex()
            self.assertEqual(asked, ["playing", "/library/streams/11"], "right after it, without waiting for the next sweep")
            asked.remove("playing")
            self.assertEqual(rd(saved), TR, "saved next to the video, under the name Bazarr would give it")
            self.assertEqual(asked, ["/library/streams/11"], "only Turkish (French isn't dimmed), only where it's missing")
            self.assertEqual(rd(a_srt), before_a)
            self.assertTrue(self.wait(lambda: any(tg(s).get("dimmarr") and tg(s).get("language") == "tur" for s in subs(p))),
                            "dimmed like any other subtitle")
            self.assertTrue(self.wait(lambda: self.app.db.queue_count() == 0 and not any(
                v.get("job") for v in self.app.running.values())))
            asked.clear()
            watching.append("1")
            self.app.poll_plex()
            self.assertEqual(asked, ["playing"], "between two looks at the whole library: only what is being watched")
            self.app.poll_plex(full=True)
            self.assertEqual(asked, ["playing"], "a subtitle is fetched once")
            def down(): raise urllib.error.URLError("refused")
            plex.videos = down
            self.app.poll_plex(full=True)                  # Plex can't be reached: a warning, nothing else
        finally:
            del self.app.plex, self.app.playing
            self.app.cfg.data.update(languageMode=langs[0], preferredLanguages=langs[1])
            shutil.rmtree(os.path.join(self.lib, "Show P"))

    def test_z16_plex_kept_the_track_list_from_before(self):
        """Plex can keep listing the tracks a video had before Dimmarr rewrote it: the last one, which is Dimmarr's,
        then goes by the name and language of another"""
        from dimmarr.integrations import Plex
        d = os.path.join(self.lib, "Show Q", "Season 1")
        os.makedirs(d)
        p = os.path.join(d, "Show Q - S01E01.mkv")
        sh("ffmpeg", "-v", "error", "-i", f"{SRC}/plain.mkv", *["-i", f"{SRC}/tr.srt"] * 3, "-map", "0", "-map", "1", "-map", "2",
           "-map", "3", "-c", "copy", "-c:s", "srt", "-metadata:s:s:0", "language=tur", "-metadata:s:s:1", "language=fra",
           "-metadata:s:s:2", "language=chi", "-metadata:s:s:2", "title=Traditional", p)
        def listed():
            return [{"id": str(100 + s["index"]), "index": str(s["index"]), "languageCode": tg(s).get("language"),
                     "title": tg(s).get("title", "")} for s in subs(p)]
        stale = listed()
        old = time.time() - 86400
        os.utime(p, (old, old))
        handling, self.app.cfg.data["originalHandling"] = self.app.cfg.data["originalHandling"], "extract"
        try:
            self.app.enqueue(p, "manual", 1, ["tr"], True)
            self.assertTrue(self.wait(lambda: any(tg(s).get("dimmarr") for s in subs(p)) and self.app.db.queue_count() == 0
                                      and not any(v.get("job") for v in self.app.running.values())))
        finally:
            self.app.cfg.data["originalHandling"] = handling
        fresh = listed()
        self.assertTrue(os.path.exists(p[:-4] + ".tr.srt"), "the original is next to the video now")
        self.assertEqual(([s["index"] for s in fresh], fresh[-1]["languageCode"], stale[-1]["languageCode"]),
                         ([s["index"] for s in stale], "tur", "chi"), "as many tracks as before, in another order")
        original = {"id": "200", "key": "/library/streams/200", "file": p[:-4] + ".tr.srt", "languageCode": "tur"}
        stale.append(original); fresh.append(original)
        plex = Plex({"url": "http://plex", "token": "t", "pathMappings": []})
        chinese, dimmed = stale[-2]["id"], fresh[-2]["id"]       # the same id: Plex keeps it with the place in the list
        seen = {"list": stale, "selected": {None: chinese, "friend": stale[0]["id"]}, "analyzed": 0, "works": True,
                "down": False}
        def item(local, token=None):
            if seen["down"]:
                raise urllib.error.URLError("refused")
            if local != p:
                return None
            return "9", "20", [dict(s, selected="1") if s["id"] == seen["selected"][token] else dict(s) for s in seen["list"]]
        def req(method, path, token=None, **kw):
            if path == "/library/metadata/9/analyze":
                self.assertEqual(method, "PUT")
                seen["analyzed"] += 1
                if seen["works"]:
                    seen["list"] = fresh
            else:
                self.assertEqual((method, path), ("PUT", "/library/parts/20"))
                seen["selected"][token] = kw["subtitleStreamID"]
        plex.item, plex.req, plex.user_tokens = item, req, lambda: {"Friend": "friend"}
        conn = self.app.cfg.data["connections"]["plex"]
        keep = dict(conn)
        conn.update(refresh=True, select="auto", others="original")
        import dimmarr.app as A
        pause, A.PLEX_LIST_PAUSE = A.PLEX_LIST_PAUSE, 0
        self.app.plex = lambda: plex
        self.app.playing = lambda: {p}
        def later(seconds):                # as if the video had been dimmed this long ago
            self.app.db.x("update tracks set updated=? where path=?", (time.time() - seconds, p))
        def check(**kw):
            n = seen["analyzed"]
            self.app.check_plex_lists(**kw)
            return seen["analyzed"] - n
        try:
            self.app.db.kv_set("plexLists", {})
            later(5)
            self.app.playing = lambda: set()
            self.assertEqual(check(), 0, "Plex gets a moment to read the video first")
            later(90)
            self.app.playing = lambda: {p}
            self.assertEqual(check(), 0, "not while it's being watched")
            self.app.playing = lambda: set()
            seen["down"] = True
            self.assertEqual(check(), 0, "Plex can't be reached: tried again later")
            seen["down"] = False
            self.assertEqual(check(), 1)
            self.assertEqual(seen["selected"][None], dimmed, "the dimmed one, now under its own name")
            french = next(s for s in fresh if s["languageCode"] == "fra")
            self.assertEqual(stale[0]["id"], french["id"])
            self.assertEqual(seen["selected"]["friend"], "200", "had the Turkish original, whose place is now French's")
            self.assertEqual(check(), 0, "looked at once per step")
            # the owner had picked the Turkish track of the old list: its place now belongs to French
            seen.update(list=stale, selected={None: stale[0]["id"], "friend": None})
            self.assertEqual(check(full=True), 1)
            self.assertEqual(seen["selected"], {None: dimmed, "friend": None}, "Turkish again; off stays off")
            # another language, chosen on purpose from a correct list
            seen["selected"][None] = french["id"]
            self.assertEqual(check(full=True), 0, "the list is right: nothing to do")
            self.assertEqual(seen["selected"][None], french["id"])
            # Plex doesn't follow: a few tries, then never again
            seen.update(list=stale, works=False)
            self.app.db.kv_set("plexLists", {})
            later(40 * 3600)
            self.assertEqual([check(), check()], [1, 0], "dimmed long ago: one look")
            state = lambda: self.app.db.kv_get("plexLists")[p][1:3]
            self.assertEqual(state(), [3, 1], "still due, after a while")
            def due():
                s = self.app.db.kv_get("plexLists"); s[p][3] = 0
                self.app.db.kv_set("plexLists", s)
            # Plex needed longer than Dimmarr waits: the choices are put back at the next look
            seen.update(list=stale, selected={None: stale[0]["id"], "friend": None})
            due()
            self.assertEqual(check(), 1)
            self.assertEqual(seen["selected"][None], stale[0]["id"])
            seen["list"] = fresh
            due()
            self.assertEqual(check(), 0)
            self.assertEqual((seen["selected"][None], state()), (dimmed, [4, 0]), "Turkish again")
            self.assertEqual(self.app.db.kv_get("plexListChoices"), {})
            # the share isn't there yet, or Plex doesn't know the video: not the only look it gets
            seen["works"] = True
            for broken in ("file", "plex"):
                self.app.db.kv_set("plexLists", {})
                if broken == "file":
                    os.rename(p, p + ".away")
                else:
                    plex.item = lambda local, token=None: None
                try:
                    self.assertEqual(check(), 0)
                    self.assertEqual(state(), [3, 1], broken)
                finally:
                    if broken == "file":
                        os.rename(p + ".away", p)
                    plex.item = item
            # an error about one video doesn't keep the others from being looked at
            asked = []
            def broken_item(local, token=None):
                asked.append(local)
                raise urllib.error.HTTPError("http://plex", 500, "error", {}, None)
            plex.item = broken_item
            check(full=True)
            others = len(asked)
            self.app.db.x("insert into tracks(path, lang, status, stats, updated) select ?, lang, status, stats, updated "
                          "from tracks where path=?", (p + ".copy.mkv", p))
            shutil.copy(p, p + ".copy.mkv")
            asked.clear()
            check(full=True)
            self.assertEqual(len(asked), others + 1)
            self.app.db.x("delete from tracks where path=?", (p + ".copy.mkv",))
            plex.item = item
            # plex.tv can't be reached, and "Never": the owner's choice of language still survives
            def offline(): raise urllib.error.URLError("no internet")
            plex.user_tokens = offline
            conn.update(select="never")
            seen.update(list=stale, selected={None: stale[0]["id"], "friend": None})
            self.assertEqual(check(full=True), 1)
            self.assertEqual(seen["selected"][None], "200", "the original, not the dimmed one")
            conn.update(select="auto")
            # right after dimming: the owner is on the original file, and the dimmed one isn't found in the old list
            seen.update(list=stale, selected={None: "200", "friend": None})
            real = plex.select_dimmed
            plex.select_dimmed = lambda *a, **kw: real(*a, **dict(kw, attempts=1, wait=0))
            plex.refresh = lambda path: None
            self.app._plex_after(p, {"tr": {"title": fresh[-2]["title"]}}, "tr", self.app.cfg.data)
            self.assertEqual(seen["selected"][None], dimmed)
        finally:
            A.PLEX_LIST_PAUSE = pause
            del self.app.plex, self.app.playing
            conn.clear(); conn.update(keep)
            shutil.rmtree(os.path.join(self.lib, "Show Q"))

    def test_z8_folder_picker(self):
        st, d = self.call("GET", "/api/v1/filesystem?path=" + urllib.parse.quote(self.lib))
        self.assertEqual(st, 200); self.assertEqual(d["path"], self.lib)
        self.assertIn("Show A", [x["name"] for x in d["dirs"]]); self.assertEqual(d["parent"], os.path.dirname(self.lib))
        st, d = self.call("GET", "/api/v1/filesystem?path=" + urllib.parse.quote(self.lib + "/nope/deeper"))
        self.assertEqual(d["path"], self.lib, "a missing folder shows its nearest existing parent")
        self.assertEqual(self.call("GET", "/api/v1/filesystem?path=/", key=False)[0], 401)

    def test_7_static_and_traversal(self):
        st, b = self.call("GET", "/static/app.js", raw=True)
        self.assertEqual(st, 200)
        req = urllib.request.Request(self.base + "/static/../../config.py")
        try:
            urllib.request.urlopen(req, timeout=10); code = 200
        except urllib.error.HTTPError as e:
            code = e.code
        self.assertEqual(code, 404)

if __name__ == "__main__":
    unittest.main()
