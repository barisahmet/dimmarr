"""Unit tests: no media, no GPU, no network. python3 -m unittest discover -s tests -p 'test_unit.py'"""
import subprocess, json, re, logging, os, shutil, sys, tempfile, threading, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dimmarr import config as C, db as DBM, engine as E, integrations as I, languages as L, logs as LG, web as W

def rd(p):
    with open(p, encoding="utf-8") as f:
        return f.read()

def wr(p, s):
    with open(p, "w", encoding="utf-8") as f:
        f.write(s)


def cfg(**kw):
    d = C.defaults()
    d.update(kw)
    return d

class Languages(unittest.TestCase):
    def test_normalize(self):
        for x, want in [("tr", "tr"), ("TUR", "tr"), ("Turkish", "tr"), ("ger", "de"), ("deu", "de"), ("pt-BR", "pt"),
                        ("pob", "pt"), ("es-419", "es"), ("chi", "zh"), ("zh-TW", "zh"), ("fre", "fr"), ("und", None),
                        ("xx", None), ("", None), (None, None)]:
            self.assertEqual(L.normalize(x), want, x)
    def test_code3_is_bibliographic(self):
        self.assertEqual(L.code3("de"), "ger"); self.assertEqual(L.code3("fr"), "fre"); self.assertEqual(L.code3("tr"), "tur")
    def test_names(self):
        self.assertEqual(L.name("es"), "Spanish")
        self.assertTrue(any(x["code"] == "tr" for x in L.all_languages()))

class Sidecars(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.v = os.path.join(self.d, "Show - S01E01.mkv")
        wr(self.v, "")
    def tearDown(self):
        shutil.rmtree(self.d)
    def touch(self, name, sub=None):
        p = os.path.join(self.d, sub, name) if sub else os.path.join(self.d, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        wr(p, "")
        return p
    def test_parsing(self):
        for n in ["Show - S01E01.tr.srt", "Show - S01E01.en.hi.srt", "Show - S01E01.es.forced.srt", "Show - S01E01.ger.ass",
                  "Show - S01E01.hi.srt", "Show - S01E01.Turkish.srt", "Show - S01E01.tr.dimmed.srt", "Show - S01E01.srt",
                  "Show - S01E01.pt-BR.vtt", "Other.tr.srt", "Show - S01E01.nfo", "Show - S01E01.Extended.en.srt", "Show - S01E01.Full.en.srt"]:
            self.touch(n)
        got = {os.path.basename(x["path"]): x for x in E.sidecars(self.v, cfg())}
        self.assertEqual(got["Show - S01E01.tr.srt"]["lang"], "tr")
        self.assertTrue(got["Show - S01E01.en.hi.srt"]["hi"]); self.assertEqual(got["Show - S01E01.en.hi.srt"]["lang"], "en")
        self.assertTrue(got["Show - S01E01.es.forced.srt"]["forced"])
        self.assertEqual(got["Show - S01E01.ger.ass"]["lang"], "de")
        self.assertEqual(got["Show - S01E01.hi.srt"]["lang"], "hi", "lone .hi. is Hindi")
        self.assertEqual(got["Show - S01E01.Turkish.srt"]["lang"], "tr")
        self.assertTrue(got["Show - S01E01.tr.dimmed.srt"]["ours"])
        self.assertIsNone(got["Show - S01E01.srt"]["lang"])
        self.assertEqual(got["Show - S01E01.pt-BR.vtt"]["lang"], "pt")
        self.assertNotIn("Other.tr.srt", got); self.assertNotIn("Show - S01E01.nfo", got)
        self.assertNotIn("Show - S01E01.Extended.en.srt", got, "belongs to another video")
        self.assertNotIn("Show - S01E01.Full.en.srt", got, "a flag before the language = another video's name")
    def test_subfolders_and_absolute(self):
        self.touch("Show - S01E01.fr.srt", "Subs")
        absdir = tempfile.mkdtemp()
        try:
            open(os.path.join(absdir, "Show - S01E01.it.srt"), "w").close()
            c = cfg(subtitleFolders=["Subs", absdir])
            langs = {x["lang"] for x in E.sidecars(self.v, c)}
            self.assertEqual(langs, {"fr", "it"})
            self.assertEqual({x["lang"] for x in E.sidecars(self.v, cfg(subtitleFolders=[]))}, set())
            # our own output is only recognised next to the video
            open(os.path.join(absdir, "Show - S01E01.it.dimmed.srt"), "w").close()
            self.assertFalse(any(x["ours"] for x in E.sidecars(self.v, c)))
        finally:
            shutil.rmtree(absdir)
    def test_available_and_pick(self):
        for n in ["Show - S01E01.tr.srt", "Show - S01E01.tr.hi.srt", "Show - S01E01.en.forced.srt"]:
            self.touch(n)
        info = {"streams": [
            {"index": 0, "codec_type": "video"},
            {"index": 2, "codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "eng"}},
            {"index": 3, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle", "tags": {"language": "spa"}},
            {"index": 4, "codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "tur", "title": "Dimmed", "DIMMARR": "1"}},
            {"index": 5, "codec_type": "subtitle", "codec_name": "ass", "tags": {"language": "fre"}, "disposition": {"forced": 1}},
            {"index": 6, "codec_type": "subtitle", "codec_name": "subrip", "tags": {"language": "tur"}},
        ]}
        c = cfg()
        av = E.available(self.v, info, c)
        self.assertEqual(sorted(av), ["en", "tr"], "PGS, forced and our own tracks are not originals")
        kind, x = E.pick_source(av["tr"], c)
        self.assertEqual((kind, os.path.basename(x["path"])), ("ext", "Show - S01E01.tr.srt"), "external, non-SDH first")
        self.assertEqual(E.pick_source(av["tr"], cfg(sources="embedded_first"))[1]["index"], 6)
        self.assertIsNone(E.pick_source({"ext": [], "emb": av["tr"]["emb"]}, cfg(sources="external_only")))
        self.assertIn("fr", E.available(self.v, info, cfg(skipForced=False)))
    def test_wanted(self):
        self.assertTrue(E.wanted("es", cfg(), None))
        c = cfg(languageMode="preferred", preferredLanguages=["tr"])
        self.assertTrue(E.wanted("tr", c, None)); self.assertFalse(E.wanted("es", c, None))
        self.assertTrue(E.wanted("es", c, ["es"]), "Mass Apply choice overrides")
        self.assertTrue(E.wanted("es", c, ["all"]))
    def test_is_ours(self):
        c = cfg(trackTitle="Colored", legacyTitles=["Colored"])
        self.assertTrue(E.is_ours({"codec_name": "subrip", "tags": {"title": "Colored", "language": "tur"}}, c), "legacy title")
        self.assertFalse(E.is_ours({"codec_name": "hdmv_pgs_subtitle", "tags": {"title": "Colored"}}, c), "never an image track")
        self.assertTrue(E.is_ours({"tags": {"DIMMARR": "1"}}, c))
        self.assertFalse(E.is_ours({"codec_name": "subrip", "tags": {"title": "English SDH"}}, c))
        c2 = cfg(trackTitle="{language}")
        self.assertFalse(E.is_ours({"codec_name": "subrip", "tags": {"title": "English", "language": "eng"}}, c2),
                         "an original that happens to have our title is not ours")

SRT = "1\n00:00:01,000 --> 00:00:02,500\nMerhaba\n\n2\n00:00:03,000 --> 00:00:04,000\n<i>İki</i>\nsatır\n\n"

class Text(unittest.TestCase):
    def test_parse(self):
        c = E.parse_srt(SRT)
        self.assertEqual(c[0], (1.0, 2.5, "Merhaba")); self.assertEqual(c[1][2], "<i>İki</i>\nsatır")
        t = "﻿1\r\n00:00:01.5 --> 00:00:02.25\r\nA\r\n\r\n2\r\n00:01:00,000 --> 00:01:01,000\r\nB\r\n"
        self.assertEqual([(round(a, 3), round(b, 3), x) for a, b, x in E.parse_srt(t)], [(1.5, 2.25, "A"), (60.0, 61.0, "B")])
    def test_parse_loose(self):
        """read like ffmpeg (and the players built on it): every timestamp line starts a line of its own"""
        t = ("1\n00:00:01,000 --> 00:00:02,000\nLine one\n\nLine two\n\n2\n00:00:03,000 --> 00:00:04,000\nB\n"
             "00:00:05,000 --> 00:00:06,000\nC\n00:00:07,000 --> 00:00:08,000\nD\n   \njunk\n3\n"
             "00:00:09,000 --> 00:00:10,000\nE\n\n4\n00.00.11,000 --> 00:00:12,000\n\nF\n\n5\n"
             "00:00:13,000 --> 00:00:14,000\nG\t\t\n\n")
        self.assertEqual(E.parse_srt(t), [(1.0, 2.0, "Line one\nLine two"), (3.0, 4.0, "B"), (5.0, 6.0, "C"),
                                          (7.0, 8.0, "D\njunk"), (9.0, 10.0, "E"), (11.0, 12.0, "F"), (13.0, 14.0, "G")])
        out = E.render_srt([(a, b, x, 0.5, None) for a, b, x in E.parse_srt(t)], cfg(bold=False, stripColors=True))
        self.assertEqual(len(re.split(r"\n\s*\n", out.strip())), 7, "the dimmed file is well formed")
        self.assertTrue(E.loose_srt(t))
        self.assertFalse(E.loose_srt(SRT)); self.assertFalse(E.loose_srt("﻿" + SRT + "\n\n\t\n"))
        self.assertFalse(E.loose_srt(out), "what Dimmarr writes is strict")
        for bad in ("1\n00:00:01,000 --> 00:00:02,000\nA\n2\n00:00:03,000 --> 00:00:04,000\nB",   # no blank line
                    "1\n00:00:01,000 --> 00:00:02,000\n\nA\n\n2\n00:00:03,000 --> 00:00:04,000\nB",  # blank before the text
                    "1\n00:00:01,000 --> 00:00:02,000\nA\n\n2\n00.00.03,000 --> 00:00:04,000\nB",    # dots
                    "1\n00:00:01,000 --> 00:00:02,000\nA\n\nx\n2\n00:00:03,000 --> 00:00:04,000\nB"):  # text before a count
            self.assertTrue(E.loose_srt(bad), bad)
            self.assertFalse(E.loose_srt(E.render_srt([(a, b, x, 0.5, None) for a, b, x in E.parse_srt(bad)], cfg())))
    def test_encodings(self):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".srt") as f:
            f.write("ğüşıöç ĞÜŞİÖÇ".encode("cp1254"))
        try:
            enc = cfg()["encodings"]
            self.assertEqual(E.read_text(f.name, enc, "tr"), "ğüşıöç ĞÜŞİÖÇ", "the language says which old encoding")
            self.assertEqual(E.read_text(f.name, ["cp1254"]), "ğüşıöç ĞÜŞİÖÇ", "an encoding from the settings goes first")
            self.assertNotEqual(E.read_text(f.name, enc, "en"), "ğüşıöç ĞÜŞİÖÇ")
            for text, codec, lang in (("Привет, мир", "cp1251", "ru"), ("Γειά σου", "cp1253", "el"), ("こんにちは", "cp932", "ja"),
                                      ("Zażółć gęślą", "cp1250", "pl"), ("naïve café", "cp1252", "fr"), ("ğüş", "utf-16", "tr"),
                                      ("ğüş", "utf-8-sig", "en")):
                with open(f.name, "wb") as g:
                    g.write(text.encode(codec))
                self.assertEqual(E.read_text(f.name, enc, lang), text, codec)
        finally:
            os.remove(f.name)
    def test_clean(self):
        c = cfg()
        self.assertEqual(E.clean_text('<font color="#ff0000">a</font> {\\an8}b', c), "a {\\an8}b", "position tags stay")
        self.assertEqual(E.clean_text('{\\c&H00FF00&}a{\\an8\\1c&HFFFFFF&}b', c), "a{\\an8}b")
        self.assertEqual(E.clean_text("<i>x</i>", cfg(keepItalics=False)), "x")
        self.assertEqual(E.clean_text('<font color="red">a</font>', cfg(stripColors=False)), '<font color="red">a</font>')

class Colors(unittest.TestCase):
    def test_nits(self):
        self.assertAlmostEqual(E.to_nits(16, "sdr"), 0.0); self.assertAlmostEqual(E.to_nits(235, "sdr"), 100.0)
        self.assertAlmostEqual(E.to_nits(235, "pq"), 10000.0, delta=1)
        self.assertTrue(80 < E.to_nits(128, "pq") < 120)
        self.assertTrue(E.to_nits(100, "hlg") < E.to_nits(200, "hlg"))
    def test_level_and_color_defaults(self):
        c = cfg()
        self.assertEqual(E.level(0.01, c), 0x48); self.assertEqual(E.level(100, c), 255)
        self.assertEqual(E.color_for(0x48, c), "#484848"); self.assertEqual(E.color_for(255, c), "#FFFFFF")
        mid = E.level(1.0, c)
        self.assertTrue(0x48 < mid < 255)
        self.assertEqual(E.color_for(mid, c), "#" + f"{mid:02X}" * 3, "gray stays gray, per channel = level")
    def test_curves(self):
        lin, log_ = E.level(1.0, cfg(curve="linear")), E.level(1.0, cfg())
        self.assertLess(lin, log_)
        self.assertLess(E.level(1.0, cfg(curve="gamma", gamma=2.0)), E.level(1.0, cfg(curve="gamma", gamma=0.5)))
    def test_tinted(self):
        c = cfg(darkColor="#30405A", brightColor="#FFF4E0")
        self.assertEqual(E.color_for(E.level(0.01, c), c), "#30405A")
        self.assertEqual(E.color_for(255, c), "#FFF4E0")
    def test_render_srt_stable(self):
        # the exact output format: if a byte of it changes, every dimmed file is rewritten on the next run
        rows = [[1.0, 2.5, "Merhaba", 255, 50.0], [3.0, 4.0, "<i>İki</i>\nsatır", 0x60, 0.1]]
        out = E.render_srt(rows, cfg())
        self.assertEqual(out, "1\n00:00:01,000 --> 00:00:02,500\n<b>Merhaba</b>\n\n2\n00:00:03,000 --> 00:00:04,000\n"
                              '<font color="#606060"><b><i>İki</i>\nsatır</b></font>\n')
    def test_flicker_limit(self):
        cues = [(0.0, 1.0, "a"), (1.2, 2.0, "b"), (5.0, 6.0, "c")]
        ys = [235.0] * 4 + [16.0] * 30          # bright, then black (sdr, step .25)
        rows = E.cue_levels(cues, 0.0, 0.25, ys, "sdr", cfg())
        self.assertEqual(rows[0][3], 255)
        self.assertEqual(rows[1][3], 255 - 40, "close lines change by at most 40")
        self.assertEqual(rows[2][3], 0x48, "after a gap the full change is allowed")
    def test_vtt_and_ass(self):
        rows = [[1.0, 2.0, "<i>a</i> & <b>b</b>", 0x48, 0.01], [3.0, 4.0, "c", 255, 50]]
        v = E.render_vtt(rows, cfg())
        self.assertTrue(v.startswith("WEBVTT"))
        self.assertIn("::cue(.c484848) { color: #484848; }", v)
        self.assertIn("<c.c484848><b><i>a</i> &amp; <b>b</b></b></c>", v)
        self.assertIn("00:00:01.000 --> 00:00:02.000", v)
        a = E.render_ass(rows, cfg(assFont="Verdana", assSize=70))
        self.assertIn("Style: Default,Verdana,70,", a)
        self.assertIn("{\\c&H484848&}{\\i1}a{\\i0} & {\\b1}b{\\b0}", a)

class Config(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
    def tearDown(self):
        shutil.rmtree(self.d)
    def test_defaults_and_keys(self):
        c = C.Config(os.path.join(self.d, "config.json"))
        self.assertEqual(len(c["apiKey"]), 32)
        self.assertEqual(oct(os.stat(c.path).st_mode & 0o777), "0o600")
        self.assertNotIn("passwordHash", c.public()); self.assertNotIn("sessionSecret", c.public())
        c2 = C.Config(c.path)
        self.assertEqual(c2["apiKey"], c["apiKey"], "stable across restarts")
    def test_every_setting_documented(self):
        for sec in C.SECTIONS:
            for f in sec["fields"]:
                self.assertTrue(f.get("details"), f["key"])
                self.assertTrue(0 < len(f["help"]) <= 60, (f["key"], f["help"]))
        for kind, c in C.CONNECTIONS.items():
            for f in (c["fields"] if isinstance(c, dict) and "fields" in c else c):
                self.assertTrue(f.get("help"), f"{kind}.{f['key']}")

    def test_retired_settings_dropped(self):
        p = os.path.join(self.d, "old.json")
        with open(p, "w") as f:
            json.dump({"videoExtensions": [".mkv"], "outputMode": "external"}, f)
        c = C.Config(p)
        self.assertNotIn("videoExtensions", c.data); self.assertEqual(c["outputMode"], "external")
        with open(p) as f:
            self.assertNotIn("videoExtensions", json.load(f))

    def test_validation(self):
        c = C.Config(os.path.join(self.d, "config.json"))
        with self.assertRaises(ValueError):
            c.update({"authMethod": "forms"}, W.hash_password)        # no user/password
        with self.assertRaises(ValueError):
            c.update({"darkNits": 10, "brightNits": 5}, W.hash_password)
        c.update({"outputFormat": "vtt"}, W.hash_password)             # external files; embedded tracks fall back to SRT
        c.update({"outputFormat": "srt"}, W.hash_password)
        with self.assertRaises(ValueError):
            c.update({"darkColor": "gray"}, W.hash_password)
        with self.assertRaises(ValueError):
            c.update({"curve": "cubic"}, W.hash_password)
        ch = c.update({"workers": "99", "port": 0, "darkColor": "#aabbcc", "preferredLanguages": "tr, es"}, W.hash_password)
        self.assertEqual((c["workers"], c["port"], c["darkColor"], c["preferredLanguages"]), (8, 1, "#CCCCCC", ["tr", "es"]),
                         "the darkest color is a gray: a tint is dropped, the brightness kept")
        c.update({"brightColor": "#eeddaa"}, W.hash_password)
        self.assertEqual(c["brightColor"], "#EEEEEE", "and so is the brightest")
        self.assertEqual(set(ch), {"workers", "port", "darkColor", "preferredLanguages"})
        c.update({"username": "me", "password": "pw", "authMethod": "forms"}, W.hash_password)
        self.assertTrue(W.check_password("pw", c["passwordHash"])); self.assertFalse(W.check_password("x", c["passwordHash"]))
        c.update({"password": "********"}, W.hash_password)          # masked value from the UI keeps the password
        self.assertTrue(W.check_password("pw", c["passwordHash"]))
    def test_style_fingerprint(self):
        c = C.Config(os.path.join(self.d, "config.json"))
        fp = c.style_fingerprint()
        c.update({"port": 8000}, W.hash_password); self.assertEqual(c.style_fingerprint(), fp)
        c.update({"darkNits": 0.2}, W.hash_password); self.assertNotEqual(c.style_fingerprint(), fp)
    def test_connections(self):
        c = C.Config(os.path.join(self.d, "config.json"))
        c.update({"connections": {"sonarr": {"enabled": True, "url": "http://s:8989", "apiKey": "k",
                                             "pathMappings": [{"remote": "/tv", "local": "/data/tv"}, {"remote": "", "local": "x"}]},
                                  "bogus": {"x": 1}}}, W.hash_password)
        self.assertEqual(c.conn("sonarr")["pathMappings"], [{"remote": "/tv", "local": "/data/tv"}])

class Database(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(); self.db = DBM.DB(os.path.join(self.d, "x.db"))
    def tearDown(self):
        self.db.c.close(); shutil.rmtree(self.d)
    def test_queue_order_dedupe_postpone(self):
        self.assertTrue(self.db.enqueue("/a", None, "mass", 9))
        self.assertFalse(self.db.enqueue("/a", None, "mass", 9))
        self.db.enqueue("/b", ["tr"], "bazarr", 1, True)
        self.assertEqual(self.db.next_job()["path"], "/b")
        self.assertEqual(self.db.next_job(min_prio=5)["path"], "/a")
        self.assertIsNone(self.db.next_job(max_prio=4, skip=[self.db.next_job()["id"]]))
        j = self.db.next_job(); self.db.postpone(j["id"], 600)
        self.assertEqual(self.db.next_job()["path"], "/a", "postponed job waits")
        self.assertEqual(self.db.enqueue_many(["/a", "/c", "/d"], "mass", 9, False, ["all"]), 2)
        self.db.queue_clear(bulk_only=True)
        self.assertEqual([x["path"] for x in self.db.queue_list()], ["/b"])
    def test_old_queue_preserves_delays_and_holds_ambiguous_mass_jobs(self):
        self.db.x("drop table queue")
        self.db.x("create table queue(id integer primary key autoincrement, path text, langs text, source text,"
                  "prio int, force int, added real, notbefore real, rerun int, output text, unique(path, prio))")
        self.db.x("insert into queue values(1,'/v','[\"tr\"]','manual',1,1,1,0,0,'external')")
        self.db.x("insert into queue values(2,'/m','[\"all\"]','mass apply',9,0,1,0,0,'overwrite')")
        later = time.time() + 900
        self.db.x("insert into queue values(3,'/d',null,'scan',5,0,1,?,0,null)", (later,))
        self.db.c.close()
        self.db = DBM.DB(os.path.join(self.d, "x.db"))
        self.assertEqual(self.db.next_job()["id"], 1)
        self.db.finish(1)
        self.assertIsNone(self.db.next_job())
        self.assertEqual(self.db.queue_list()[0]["notbefore"], later)
        self.assertEqual(self.db.queue_list()[1]["mode"], "review")
        self.db.enqueue("/m", ["tr"], "mass apply", 9, False, "external", "missing")
        self.assertEqual(self.db.next_job()["langs"], ["tr"])

    def test_postponed_duplicate_and_partial_cancellation(self):
        self.db.enqueue("/v", ["tr", "es"], "manual", 1, True, "external")
        job = self.db.next_job()
        self.db.postpone(job["id"], 600)
        self.assertFalse(self.db.enqueue("/v", ["es"], "manual", 1, True, "external"))
        self.assertIsNone(self.db.next_job())
        self.db.cancel_opposite("/v", True, langs=["es"], output="undo")
        self.assertEqual(self.db.queue_list()[0]["langs"], ["tr"])
        self.assertFalse(self.db.finish(job["id"]))
        self.db.enqueue("/v", ["all"], "undo", 2, output="undo")
        self.db.cancel_opposite("/v", False, langs=["tr"], output="external")
        self.assertEqual(self.db.next_job()["excluded"], ["tr"])

    def test_cancelled_job_is_not_retried_if_deferred(self):
        self.db.enqueue("/v", ["tr"], "manual", 1, True, "overwrite")
        job = self.db.next_job()
        self.db.cancel_opposite("/v", True, langs=["tr"], output="undo")
        self.db.postpone(job["id"], 10)
        self.assertEqual(self.db.queue_count(), 0)

    def test_tracks_history(self):
        self.db.put_track("/v", "tr", status="done", colored_hash="h", stats={"lines": 3})
        self.db.put_track("/v", "tr", err=None)
        self.assertEqual(self.db.tracks("/v")["tr"]["colored_hash"], "h")
        self.db.add_history("/x/v", "tr", "processed", "manual", {"lines": 3})
        total, rows = self.db.history(path_prefix="/x")
        self.assertEqual((total, rows[0]["detail"]["lines"]), (1, 3))

class ReviewFixes(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
    def tearDown(self):
        shutil.rmtree(self.d)
    def test_queue_merge_and_rerun(self):
        db = DBM.DB(os.path.join(self.d, "q.db"))
        try:
            db.enqueue("/v", ["tr"], "bazarr", 1, False)
            j = db.next_job()
            self.assertFalse(db.enqueue("/v", ["es"], "bazarr", 1, True), "merged into the running entry")
            self.assertTrue(db.finish(j["id"]), "runs once more")
            j2 = db.next_job()
            self.assertEqual((j2["langs"], j2["force"]), (["es", "tr"], True))
            self.assertFalse(db.finish(j2["id"])); self.assertIsNone(db.next_job())
            db.enqueue("/a", None, "x", 1); db.enqueue("/b", None, "x", 1)
            self.assertEqual(db.next_job(skip_paths=["/a"])["path"], "/b", "a busy path never blocks the others")
            db.enqueue("/b", ["tr"], "x", 1)
            self.assertEqual(db.next_job(skip_paths=["/a"])["langs"], ["auto", "tr"], "automatic plus the explicit one")
            self.assertTrue(E.wanted("tr", cfg(languageMode="preferred", preferredLanguages=["en"]), ["auto", "tr"]))
            self.assertTrue(E.wanted("en", cfg(languageMode="preferred", preferredLanguages=["en"]), ["auto", "tr"]))
            self.assertFalse(E.wanted("es", cfg(languageMode="preferred", preferredLanguages=["en"]), ["auto", "tr"]))
        finally:
            db.c.close()
    def test_publish_new_never_clobbers(self):
        a, t = os.path.join(self.d, "a"), os.path.join(self.d, "t")
        wr(a, "new"); wr(t, "bazarr")
        self.assertFalse(E.publish_new(a, t)); self.assertEqual(rd(t), "bazarr")
        os.remove(t)
        self.assertTrue(E.publish_new(a, t)); self.assertEqual(rd(t), "new"); self.assertFalse(os.path.exists(a))
    def test_a_downloaded_subtitle_never_replaces_a_file(self):
        v = os.path.join(self.d, "Movie.mkv"); wr(v, "video")
        os.chmod(v, 0o640)
        t = E.add_sidecar(v, "Movie.tr.srt", b"1\n00:00:01,000 --> 00:00:02,000\nSatir\n")
        self.assertEqual(t, os.path.join(self.d, "Movie.tr.srt")); self.assertEqual(oct(os.stat(t).st_mode & 0o777), oct(0o640))
        self.assertIsNone(E.add_sidecar(v, "Movie.tr.srt", b"other")); self.assertIn("Satir", rd(t))
        self.assertEqual(sorted(os.listdir(self.d)), ["Movie.mkv", "Movie.tr.srt"], "no temporary file left")
        self.assertEqual(E._sidecar(self.d, "Movie.tr.sdh.srt", "Movie", cfg())["hi"], True)
    def test_tmp_beside_is_exclusive(self):
        v = os.path.join(self.d, "Movie.mkv"); wr(v, "video")
        t1, t2 = E.tmp_beside(v, ".dimmarr.tmp"), E.tmp_beside(v, ".dimmarr.tmp")
        self.assertNotEqual(t1, t2)
        self.assertTrue(os.path.basename(t1).startswith(".Movie.mkv.") and t1.endswith(".dimmarr.tmp"))
    def test_commit_refuses_a_replaced_video(self):
        v, out = os.path.join(self.d, "M.mkv"), os.path.join(self.d, "out")
        wr(v, "original"); s0 = E.sig(v)
        wr(out, "dimmed")
        E.commit(out, v, s0)
        self.assertEqual(rd(v), "dimmed")
        self.assertEqual(sorted(os.listdir(self.d)), ["M.mkv"])
        # Radarr replaced the file after we read it
        s1 = E.sig(v)
        os.remove(v); wr(v, "radarr upgrade, longer"); wr(out, "dimmed2")
        with self.assertRaises(RuntimeError):
            E.commit(out, v, s1)
        self.assertEqual(rd(v), "radarr upgrade, longer")
        self.assertFalse(os.path.exists(os.path.join(self.d, ".M.mkv.dimmarr.old")))
    def test_settings_validation(self):
        c = C.Config(os.path.join(self.d, "c.json"))
        for bad in ({"externalSuffix": ""}, {"externalSuffix": "full"}, {"externalSuffix": "my.dimmed"}, {"externalSuffix": "en"},
                    {"externalSuffix": "forced"}, {"trackTitle": "English"}):
            with self.assertRaises(ValueError, msg=str(bad)):
                c.update(bad, W.hash_password)
        c.update({"externalSuffix": "dim2", "trackTitle": "{language} Dimmed"}, W.hash_password)
    def test_luma_cache_bound_to_file(self):
        v = {"codec_name": "h264", "width": 1920, "height": 1080, "pix_fmt": "yuv420p"}
        c = cfg()
        f = E._luma_file("/x.mkv", v, c, self.d)
        import array
        E._luma_write(f, {"t0": 0, "step": .25, "kind": "sdr", "path": "/x.mkv", "sigs": ["A"]}, array.array("H", [100, 200]).tobytes())
        self.assertEqual(E.load_or_measure("/x.mkv", v, c, self.d, "A")[2], [1.0, 2.0])
        self.assertIsNone(E.load_or_measure("/x.mkv", v, c, self.d, "B", measure_ok=False), "replaced video: not reused")
        E.luma_add_sig("/x.mkv", v, c, self.d, "B")
        self.assertEqual(E.load_or_measure("/x.mkv", v, c, self.d, "B")[2], [1.0, 2.0], "our own remux keeps it")
        # a measurement from before 0.2.1 that lost the start of the film (one value where it should be) is redone
        cut = E._luma_file("/cut.mkv", v, c, self.d)
        E._luma_write(cut, {"t0": 0, "step": .25, "kind": "sdr", "path": "/cut.mkv", "sigs": ["A"]},
                      array.array("H", [1600] * 4000 + [1700, 2600]).tobytes())
        self.assertIsNone(E.load_or_measure("/cut.mkv", v, c, self.d, "A", measure_ok=False))
        E._luma_write(cut, {"t0": 0, "step": .25, "kind": "sdr", "path": "/cut.mkv", "sigs": ["A"], "whole": True},
                      array.array("H", [1600] * 4000 + [1700, 2600]).tobytes())
        self.assertEqual(len(E.load_or_measure("/cut.mkv", v, c, self.d, "A", measure_ok=False)[2]), 4002,
                         "a film that really starts black, measured by a version that checks: kept")
        # renamed by Sonarr/Radarr: the same file (same identity, same content) under a new path keeps its measurement
        a, b2, other = (os.path.join(self.d, n) for n in ("a.mkv", "renamed.mkv", "other.mkv"))
        with open(a, "wb") as fh: fh.write(b"video" * 1000)
        with open(other, "wb") as fh: fh.write(b"OTHER" * 1000)
        fa = E._luma_file(a, v, c, self.d)
        E._luma_write(fa, {"t0": 0, "step": .25, "kind": "sdr", "path": a, "sigs": ["S"], "fp": E._fingerprint(a)},
                      array.array("H", [100, 200]).tobytes())
        E.spit(E._luma_link(v, c, self.d, "S"), os.path.basename(fa)[:-4])
        self.assertIsNone(E.load_or_measure(other, v, c, self.d, "S", measure_ok=False),
                          "same size, time and inode by accident (another disk), other content: not taken")
        os.rename(a, b2)
        self.assertEqual(E.load_or_measure(b2, v, c, self.d, "S", measure_ok=False)[2], [1.0, 2.0])
        self.assertFalse(os.path.exists(fa), "moved to the new name, not copied")
        self.assertIsNone(E.load_or_measure(b2, dict(v, width=1280), c, self.d, "S", measure_ok=False),
                          "another picture format: nothing")
        f2 = E._luma_file(b2, v, c, self.d)
        # housekeeping: only measurements of videos that are really gone, and only old ones
        self.assertEqual(E.luma_tidy(self.d, lambda p: p == b2), 0, "fresh: kept")
        old = time.time() - 40 * 86400; os.utime(f2, (old, old))
        self.assertEqual(E.luma_tidy(self.d, lambda p: False), 0, "the share is only unmounted: kept")
        self.assertEqual(E.luma_tidy(self.d, lambda p: p == b2), 1)
        self.assertFalse(os.path.exists(E._luma_link(v, c, self.d, "S")), "notes that lead nowhere are removed")
    def test_timing_tolerance(self):
        ys = [16.0] * 40 + [235.0] * 40                    # dark for 10 s, then bright (4 samples per second)
        cues = [(8.0, 9.5, "ends just before the cut"), (2.0, 3.0, "deep in the dark part")]
        plain = E.cue_levels(cues, 0.0, .25, ys, "sdr", cfg(smoothStep=255))
        tol = E.cue_levels(cues, 0.0, .25, ys, "sdr", cfg(smoothStep=255, timingTolerance=1.0))
        self.assertEqual(plain[0][3], plain[1][3], "without tolerance both are dark")
        self.assertGreater(tol[0][3], plain[0][3], "near the cut: the brighter side counts")
        self.assertEqual(tol[1][3], plain[1][3], "away from the cut nothing changes")
        c = C.Config(os.path.join(self.d, "c.json"))
        fp = c.style_fingerprint()
        c.update({"timingTolerance": 0.5}, W.hash_password)
        self.assertNotEqual(c.style_fingerprint(), fp)
        c.update({"timingTolerance": 0}, W.hash_password)
        self.assertEqual(c.style_fingerprint(), fp, "off = files dimmed before the setting existed stay up to date")

class Measuring(unittest.TestCase):
    """measure(): which parts of a video are decoded at once, and how the samples become one timeline"""
    def setUp(self):
        self.calls, self.skips = [], []
        self.orig = E._measure_parts
        self.have, self.verify = E._have_nvidia, E._verify_hw
        E._have_nvidia = lambda: False
        E._verify_hw = lambda *a: True
        E.HW_CHECKED.clear()
    def tearDown(self):
        E._measure_parts, E._have_nvidia, E._verify_hw = self.orig, self.have, self.verify
        E.HW_CHECKED.clear(); E.GPU_STATE["distrusted"] = None
    def fake(self, answer):
        def f(mode, path, cfg, parts, skip="noref"):
            self.calls.append((mode, list(parts)))
            self.skips.append(skip)
            return answer(mode, parts)
        E._measure_parts = f
    def test_long_video_is_measured_in_parts(self):
        self.fake(lambda mode, parts: ([(s + i * 0.25, 10.0) for s, n in parts for i in range(int(n * 4))], None))
        t0, step, ys = E.measure("/x.mkv", cfg(decoders=3, gpu="nvidia"), duration=1800.0)
        self.assertEqual(self.calls, [("nvidia", [(0.0, 600.0), (600.0, 600.0), (1200.0, 600.0)])])
        self.calls.clear()
        self.fake(lambda mode, parts: ([(i * 0.25, 10.0) for i in range(7200)], None))
        E.measure("/x.mkv", cfg(decoders=3, gpu="cpu"), duration=1800.0)
        self.assertEqual(self.calls, [("cpu", [(None, None)])], "the processor measures one piece at a time")
        self.assertEqual(self.skips[-1], "nokey", "and only key frames, unless thorough measuring is chosen")
        E.measure("/x.mkv", cfg(decoders=3, gpu="cpu", measureMode="full"), duration=1800.0)
        self.assertEqual(self.skips[-1], "noref")
        v = {"codec_name": "hevc", "width": 3840, "height": 2160, "pix_fmt": "yuv420p10le"}
        self.assertNotEqual(E.luma_key("/x.mkv", v, cfg(gpu="cpu")), E.luma_key("/x.mkv", v, cfg(gpu="cpu", measureMode="full")),
                            "a quick measurement is not taken for a thorough one")
        self.assertEqual((t0, step, len(ys)), (0.0, 0.25, 7200))
    def test_short_or_unindexed_video_in_one_go(self):
        self.fake(lambda mode, parts: ([(i * 0.25, 1.0) for i in range(20000)], None))
        E.measure("/x.mkv", cfg(decoders=4, gpu="nvidia"), duration=500.0)
        E.measure("/x.avi", cfg(decoders=4, gpu="nvidia"), duration=5000.0)
        E.measure("/x.mkv", cfg(decoders=1, gpu="nvidia"), duration=5000.0)
        self.assertEqual([c[1] for c in self.calls], [[(None, None)]] * 3)
    def test_parts_that_miss_some_of_the_video_are_not_trusted(self):
        some = [(i * 0.25, 5.0) for i in range(5800)]                           # 1450 of 1800 seconds
        self.fake(lambda mode, parts: (some, None))
        t0, step, ys = E.measure("/x.mkv", cfg(decoders=2, gpu="nvidia"), duration=1800.0)
        self.assertEqual([len(c[1]) for c in self.calls], [2, 1], "measured again in one piece")
        self.assertEqual(self.skips, ["noref", None], "and with every frame")
        self.assertEqual(len(ys), 5800, "most of the video: the rest takes the last value")
    def test_a_measurement_of_a_fraction_of_the_video_is_refused(self):
        # what a change of picture format near the end left behind before 0.2.1: only the last seconds
        for samples in ([(1795.0 + i * 0.25, 16.0) for i in range(20)], [(0.0, 5.0), (0.25, 6.0)]):
            self.fake(lambda mode, parts: (samples, None))
            with self.assertRaisesRegex(RuntimeError, "only covers"):
                E.measure("/x.mkv", cfg(gpu="cpu", measureMode="full"), duration=1800.0)
        # a picture that ends before the sound does, or key frames far apart in a short clip, is not that
        self.fake(lambda mode, parts: ([(i * 0.25, 5.0) for i in range(4000)], None))
        self.assertEqual(len(E.measure("/x.mkv", cfg(gpu="cpu", measureMode="full"), duration=1800.0)[2]), 4000)
        self.fake(lambda mode, parts: ([(0.0, 5.0), (10.0, 9.0)], None))
        self.assertEqual(len(E.measure("/x.mkv", cfg(gpu="cpu"), duration=20.0)[2]), 41)
        # a video with next to no key frames cannot be measured quickly: every frame is looked at instead
        self.skips.clear()
        self.fake(lambda mode, parts: ([(0.0, 5.0)] if self.skips[-1] == "nokey" else [(i * 0.25, 7.0) for i in range(720)], None))
        self.assertEqual(len(E.measure("/x.mkv", cfg(gpu="cpu"), duration=180.0)[2]), 720)
        self.assertEqual(self.skips, ["nokey", None])
    def test_a_rewrite_that_moved_a_subtitle_is_refused(self):
        keep = E.run, E.probe
        E.probe = lambda p: {"streams": [{"index": 0, "codec_type": "video"}, {"index": 1, "codec_type": "audio"},
                                         {"index": 2, "codec_type": "subtitle"}]}
        def said(text):
            E.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", text)
            return E._mux(["ffmpeg", "out.mkv"])
        try:
            said("[in#0/matroska] Could not find codec parameters for stream 7 (Subtitle: hdmv_pgs_subtitle)\n")
            said("[aost#0:1/copy @ 0x1] Non-monotonic DTS; previous: 9, current: 8; changing to 9. This may result in ...\n")
            for line in ("[sost#0:2/copy @ 0x1] Non-monotonic DTS; previous: 68943, current: 65148; changing to 68943.",
                         "[matroska @ 0x1] Non-monotonic DTS in output stream 0:2; previous: 68943, current: 65148; changing",
                         "[matroska @ 0x1] Invalid DTS: 120000 PTS: 20000 in output stream 0:2, replacing by guess",
                         "Non-monotonic DTS somewhere, said in a way Dimmarr does not know"):
                with self.assertRaisesRegex(E.CannotRewrite, "cannot copy it", msg=line):
                    said(line + "\n")
        finally:
            E.run, E.probe = keep
    def test_samples_are_read_from_ffmpegs_output(self):
        text = ("frame:0    pts:0       pts_time:0\nlavfi.signalstats.YAVG=16.0056\n"
                "frame:1    pts:250     pts_time:0.25\nlavfi.signalstats.YAVG=235.5\n")
        self.assertEqual(E._read_samples(text, 600.0), [(600.0, 16.0056), (600.25, 235.5)])
        cmd = E._measure_cmd("cpu", "/x.mkv", cfg(), 600.0, 30.0)
        self.assertIn("file=-", cmd[cmd.index("-vf") + 1], "to standard output: a file is emptied when the picture format changes")
    def test_holes_and_fallback_to_cpu(self):
        E.GPU_STATE.update(fallbacks=0, last_fallback=None, mode=None)
        self.fake(lambda mode, parts: (None, "no device") if mode == "nvidia" else ([(0.5, 7.0), (1.25, 9.0)], None))
        t0, step, ys = E.measure("/x.mkv", cfg(gpu="nvidia"))
        self.assertEqual([c[0] for c in self.calls], ["nvidia", "cpu"])
        self.assertEqual((E.GPU_STATE["fallbacks"], E.GPU_STATE["mode"]), (1, "cpu"))
        self.assertEqual(ys, [7.0, 7.0, 7.0, 7.0, 7.0, 9.0], "a late start and a gap take the nearest value before")
        E.GPU_STATE.update(fallbacks=0, last_fallback=None)
        self.calls.clear()
        self.fake(lambda mode, parts: (None, "broken file"))
        with self.assertRaises(RuntimeError):
            E.measure("/x.mkv", cfg(gpu="cpu"))
        self.assertEqual(len(self.calls), 2, "tried once more with every frame before giving up")

    def test_hardware_decoder_is_checked_against_software(self):
        E._verify_hw = self.verify
        v = {"codec_name": "hevc", "pix_fmt": "yuv420p10le", "color_transfer": "smpte2084"}
        good = [(540.0 + i * 0.25, 60.0 + i) for i in range(32)]
        self.fake(lambda mode, parts: (good, None))
        self.assertTrue(E._verify_hw("vaapi", "/x.mkv", cfg(), 1800.0, v))
        self.assertEqual([c[0] for c in self.calls], ["vaapi", "cpu"]); self.assertEqual(self.calls[0][1], [(540, 8.0)])
        self.assertTrue(E._verify_hw("vaapi", "/x.mkv", cfg(), 1800.0, v)); self.assertEqual(len(self.calls), 2, "once per kind")
        # a decoder that returns other values (e.g. a tone-mapped picture) is not used for that kind of video
        v2 = dict(v, codec_name="av1")
        self.fake(lambda mode, parts: ([(t, y + (30 if mode == "vaapi" else 0)) for t, y in good], None))
        with self.assertLogs("dimmarr.engine", "WARNING"):
            self.assertFalse(E._verify_hw("vaapi", "/x.mkv", cfg(), 1800.0, v2))
        c = cfg(gpu="vaapi")
        self.assertEqual(E.measure_modes(c, v2), ["cpu"]); self.assertEqual(E.measure_modes(c, v), ["vaapi", "cpu"])
        self.assertTrue(E.quick_measuring(c, v2)); self.assertFalse(E.quick_measuring(c, v))
        self.assertIn("vaapi for av1", E.GPU_STATE["distrusted"])
        # a decoder that cannot read the file at all is the normal fallback's business
        self.fake(lambda mode, parts: (None, "no device") if mode == "nvidia" else (good, None))
        self.assertTrue(E._verify_hw("nvidia", "/x.mkv", cfg(), 1800.0, v))
    def test_automatic_picks_intel_or_amd_graphics(self):
        keep = E._have_vaapi
        try:
            E._have_vaapi = lambda c: True
            self.assertEqual(E.measure_modes(cfg()), ["vaapi", "cpu"])
            self.assertFalse(E.quick_measuring(cfg()), "thorough with a graphics card")
            E._have_nvidia = lambda: True
            self.assertEqual(E.measure_modes(cfg()), ["nvidia", "cpu"], "NVIDIA first")
            self.assertEqual(E.measure_modes(cfg(gpu="cpu")), ["cpu"])
        finally:
            E._have_vaapi = keep

    def test_balanced_looks_closer_only_at_jumps(self):
        d = tempfile.mkdtemp()
        try:
            v = {"codec_name": "hevc", "width": 3840, "height": 2160, "pix_fmt": "yuv420p10le"}
            c = cfg(gpu="cpu", smoothStep=255)
            self.assertEqual((E.measure_how(c), E.measure_how(cfg(gpu="nvidia")), E.measure_how(cfg(gpu="cpu", measureMode="quick"))),
                             ("balanced", "full", "quick"))
            # key frames every 4 s: black until 12 s, then white; in reality the cut is at 10 s
            keys = [16.0] * 48 + [235.0] * 32
            real = [16.0] * 40 + [235.0] * 40
            import array
            f = E._luma_file("/x.mkv", v, c, d)
            E._luma_write(f, {"t0": 0.0, "step": .25, "kind": "sdr", "path": "/x.mkv", "sigs": ["A"], "whole": True},
                          array.array("H", [round(y * 100) for y in keys]).tobytes())
            self.fake(lambda mode, parts: ([(a + i * .25, real[round((a + i * .25) / .25)]) for a, n in parts
                                            for i in range(int(n / .25)) if round((a + i * .25) / .25) < len(real)], None))
            cues = [(2.0, 3.0, "far from any change"), (10.5, 11.5, "right after the cut"), (15.0, 16.0, "in the bright part")]
            luma = E.load_or_measure("/x.mkv", v, c, d, "A", measure_ok=False)
            before = E.cue_levels(cues, 0.0, .25, luma[2], "sdr", c)
            luma2, looked = E.refine("/x.mkv", v, c, d, luma, cues, "sdr")
            after = E.cue_levels(cues, 0.0, .25, luma2[2], "sdr", c)
            truth = E.cue_levels(cues, 0.0, .25, real, "sdr", c)
            self.assertNotEqual(before[1][3], truth[1][3], "key frames alone get the line at the cut wrong")
            self.assertEqual([r[3] for r in after], [r[3] for r in truth])
            self.assertEqual(len(self.calls), 1, "one piece of the video, not all of it")
            self.assertLess(looked, 8.0)
            # kept in the measurement: the next run gets the same colors without decoding again
            self.calls.clear()
            luma3 = E.load_or_measure("/x.mkv", v, c, d, "A", measure_ok=False)
            luma4, looked = E.refine("/x.mkv", v, c, d, luma3, cues, "sdr")
            self.assertEqual((self.calls, looked), ([], 0.0)); self.assertEqual(luma4[2], luma2[2])
            # a video whose clock starts at 3 s: the lines are 3 s later, ffmpeg still counts from the first frame
            E._luma_write(f, {"t0": 0.0, "step": .25, "kind": "sdr", "path": "/x.mkv", "sigs": ["A"], "whole": True},
                          array.array("H", [round(y * 100) for y in keys]).tobytes())
            late = E.load_or_measure("/x.mkv", v, c, d, "A", measure_ok=False, start=3.0)
            self.assertEqual(late[0], 3.0)
            late2, looked = E.refine("/x.mkv", v, c, d, late, [(a + 3, b + 3, t) for a, b, t in cues], "sdr")
            self.assertEqual(late2[2], luma2[2], "the same spots of the video were looked at")
            self.assertEqual([r[3] for r in E.cue_levels([(a + 3, b + 3, t) for a, b, t in cues], *late2[:3], "sdr", c)],
                             [r[3] for r in truth])
        finally:
            shutil.rmtree(d)
        self.assertEqual(E._merge([[5, 6], [1, 2], [2.5, 3]], 1.0), [[1, 3], [5, 6]])
        self.assertEqual(E._uncovered([[0, 10]], [[2, 3], [5, 7]]), [[0, 2], [3, 5], [7, 10]])
        self.assertEqual(E._uncovered([[2, 3]], [[0, 10]]), [])

class Logs(unittest.TestCase):
    def test_level_filter_includes_more_severe(self):
        ring = LG.Ring(100)
        lg = logging.getLogger("dimmarr.unittest")
        lg.addHandler(ring); lg.setLevel(logging.DEBUG)
        try:
            lg.debug("d"); lg.info("i"); lg.warning("w"); lg.error("e")
        finally:
            lg.removeHandler(ring)
        self.assertEqual([r["message"] for r in ring.query("warning")], ["e", "w"])
        self.assertEqual([r["message"] for r in ring.query("error")], ["e"])
        self.assertEqual(len(ring.query("debug")), 4)
        self.assertEqual(ring.query("debug", search="W")[0]["message"], "w")
        self.assertEqual(ring.components(), ["Unittest"])

class Connections(unittest.TestCase):
    def test_map_path(self):
        m = [{"remote": "/tv", "local": "/data/tv"}, {"remote": "/tv/kids", "local": "/kids"}]
        self.assertEqual(I.map_path("/tv/A/b.mkv", m), "/data/tv/A/b.mkv")
        self.assertEqual(I.map_path("/tv/kids/x.mkv", m), "/kids/x.mkv", "longest prefix")
        self.assertEqual(I.map_path("/tvshows/x.mkv", m), "/tvshows/x.mkv", "prefix must end at a /")
        self.assertEqual(I.map_path("/data/tv/A.mkv", m, to_local=False), "/tv/A.mkv")
    def test_webhook_payloads(self):
        s = I.Arr("sonarr", {"url": "x", "apiKey": "k", "pathMappings": [{"remote": "/tv", "local": "/data/tv"}]})
        p = {"eventType": "Download", "series": {"path": "/tv/Show"},
             "episodeFile": {"relativePath": "Season 1/Show - S01E01.mkv", "path": "/tv/Show/Season 1/Show - S01E01.mkv"}}
        self.assertEqual(s.files_from_webhook(p), ["/data/tv/Show/Season 1/Show - S01E01.mkv"])
        p2 = {"eventType": "Download", "series": {"path": "/tv/Show"}, "episodeFiles": [{"relativePath": "S1/a.mkv"}, {"relativePath": "S1/b.mkv"}]}
        self.assertEqual(s.files_from_webhook(p2), ["/data/tv/Show/S1/a.mkv", "/data/tv/Show/S1/b.mkv"])
        r = I.Arr("radarr", {"url": "x", "apiKey": "k", "pathMappings": []})
        self.assertEqual(r.files_from_webhook({"movie": {"folderPath": "/m/F"}, "movieFile": {"relativePath": "F.mkv"}}), ["/m/F/F.mkv"])
    def test_plex_calls_with_path_parameter(self):
        # refresh sends a "path" query parameter: it must not collide with the method's own arguments
        p = I.Plex({"url": "http://x", "token": "t", "pathMappings": [{"remote": "/tv", "local": "/data/tv"}]})
        seen = []
        orig = I.http
        I.http = lambda method, url, headers=None, params=None, **kw: seen.append((method, url, params)) or b"<MediaContainer/>"
        try:
            p._sections = (time.time(), [{"key": "3", "type": "show", "path": "/tv"}])
            p.refresh("/data/tv/Show/Season 1/e.mkv")
            self.assertEqual(seen[-1][1], "http://x/library/sections/3/refresh")
            self.assertEqual(seen[-1][2], {"path": "/tv/Show/Season 1"})
            b = I.Bazarr({"url": "http://b", "apiKey": "k", "pathMappings": []})
            I.http = lambda method, url, headers=None, params=None, **kw: seen.append((url, params)) or {"data": [{"path": "/v.mkv"}]}
            self.assertEqual(b.video_for({"kind": "episodes", "id": 5}), "/v.mkv")
        finally:
            I.http = orig

    def test_plex_finds_a_file_with_a_comma_in_its_name(self):
        # Plex reads a comma in the search as "or" and answers with every video that has one of the pieces
        p = I.Plex({"url": "http://x", "token": "t", "pathMappings": []})
        p._sections = (time.time(), [{"key": "3", "type": "show", "path": "/tv"}])
        names = {"1": "/tv/S/S - E1 - Tape 1, Side A.mkv", "2": "/tv/S/S - E3 - Tape 2, Side A.mkv"}
        def req(method, path, token=None, **kw):
            keys = [path.rsplit("/", 1)[1]] if path.startswith("/library/metadata/") else ["1", "2"]
            return I.ElementTree.fromstring("<MediaContainer>" + "".join(
                f'<Video ratingKey="{k}"><Media><Part id="{k}0" file="/tv/S/other version.mkv"/></Media>'
                f'<Media><Part id="{k}1" file="{names[k]}"><Stream id="7" streamType="3" index="2"/></Part></Media></Video>'
                for k in keys) + "</MediaContainer>")
        p.req = req
        self.assertEqual(p.item(names["1"])[:2], ("1", "11"))
        self.assertEqual(p.item(names["2"])[:2], ("2", "21"), "not just the first answer")
        self.assertIsNone(p.item("/tv/S/S - E5 - Tape 3, Side A.mkv"), "never another video")

    def test_sign_in_page_stays_on_this_server(self):
        from dimmarr import web as W
        self.assertEqual([W.local_path(x) for x in ("/library?a=1", "", None, "x", "//evil.example", "/\\evil.example",
                                                    "/x\r\nSet-Cookie: a=b", "https://evil.example")],
                         ["/library?a=1"] + ["/"] * 7)
        for home in ("192.168.1.5:7979", "[fe80::1]:7979", "::1", "localhost:7979", "nas", "docker.lan:7979", "nas.local", "10.0.0.1"):
            self.assertTrue(W.is_home_name(home), home)
        for public in ("evil.example", "dimmarr.example.com:443", "lan.evil.example", "192.168.1.5.evil.example"):
            self.assertFalse(W.is_home_name(public), public)

    def test_plex_list_against_the_file(self):
        track = lambda i, lang, title="", ours=False, hi=False, forced=False: \
            {"index": i, "lang": lang, "title": title, "ours": ours, "hi": hi, "forced": forced}
        same = I.Plex.lists_tracks
        fr, tr = {"index": "2", "languageCode": "fra"}, {"index": "3", "languageCode": "tur", "title": "dimmed"}
        self.assertTrue(same([fr, tr], [track(2, "fr"), track(3, "tr", "dimmed", True)], {"tr"}))
        self.assertFalse(same([dict(fr, languageCode="tur"), dict(tr, languageCode="fra")],
                              [track(2, "fr"), track(3, "tr", "dimmed", True)], {"tr"}))
        self.assertTrue(same([dict(fr, title="Français"), tr, {"key": "/k", "languageCode": "tur"}],
                             [track(2, None), track(3, "tr", "dimmed", True)], {"tr"}), "only what Dimmarr worked on")
        # overwritten: no title, and the SDH track took the place of the regular one
        self.assertFalse(same([{"index": "2", "languageCode": "tur"}, {"index": "3", "languageCode": "tur", "hearingImpaired": "1"}],
                              [track(2, "tr", hi=True), track(3, "tr", ours=True)], {"tr"}))

    def test_plex_choice_after_reading_again(self):
        p = I.Plex({"url": "http://x", "token": "t", "pathMappings": []})
        s = lambda id, index, lang, **kw: dict({"id": id, "index": index, "languageCode": lang}, **kw)
        old = [s("1", "2", "tur"), s("2", "3", "fra"), s("3", "4", "zho")]
        new = [s("1", "2", "fra"), s("2", "3", "zho"), s("3", "4", "tur", title="dimmed"),
               {"id": "9", "key": "/k", "languageCode": "tur"}]
        def go(chosen, now, dimmed=True, later=False, subs=new, ours=("4",)):
            calls = []
            p.item = lambda local, token=None: ("10", "20", [dict(x, selected="1") if x["id"] == now else x for x in subs])
            p.req = lambda m, path, token=None, **kw: calls.append(kw["subtitleStreamID"])
            p.restore_choice("/v", chosen, set(ours), dimmed, later=later)
            return calls
        self.assertEqual(go(old[0], "1"), ["3"], "Turkish: the dimmed one")
        self.assertEqual(go(old[0], "1", dimmed=False), ["9"], "Turkish for someone who keeps the original")
        self.assertEqual(go(old[1], "2"), ["1"], "French, which Dimmarr never worked on")
        self.assertEqual(go(old[2], "3"), [], "the dimmed one went by the name of Chinese")
        self.assertEqual(go(new[3], "9"), [], "the original file next to the video, chosen on purpose")
        self.assertEqual(go(old[0], "1", later=True), ["3"])
        self.assertEqual(go(old[0], "2", later=True), [], "a new choice since then")
        undone = [s("1", "2", "fra"), s("2", "3", "tur")]
        self.assertEqual(go(old[0], "1", subs=undone, ours=()), ["2"], "nothing dimmed any more: the original")
        self.assertEqual(go(old[0], "1", subs=undone[:1], ours=()), [], "no Turkish left")
        both = [s("1", "2", "fra"), s("5", "5", "tur", forced="1"), s("6", "4", "tur", title="dimmed")]
        self.assertEqual(go(s("1", "2", "tur", forced="1"), "1", subs=both), ["5"], "forced stays forced")

    def test_plex_select_logic(self):
        p = I.Plex({"url": "http://x", "token": "t", "pathMappings": []})
        subs = [{"id": "1", "languageCode": "tur", "title": "", "selected": "1"},
                {"id": "2", "languageCode": "tur", "title": "Colored"}, {"id": "3", "languageCode": "eng", "title": "Colored"}]
        calls = []
        p.item = lambda local, token=None: ("10", "20", subs)
        p.req = lambda m, path, token=None, **kw: calls.append((m, path, kw) + ((token,) if token else ()))
        R = {"tr": {"title": "Colored"}, "en": {"title": "Colored"}}
        self.assertEqual(p.select_dimmed("/v", R, "auto", "tr", ["en"], attempts=1, wait=0), "tr")
        self.assertEqual(calls[-1], ("PUT", "/library/parts/20", {"subtitleStreamID": "2", "allParts": 1}))
        calls.clear()
        self.assertEqual(p.select_dimmed("/v", R, "auto", "", ["en", "tr"], attempts=1, wait=0), "en")
        self.assertIsNone(p.select_dimmed("/v", {"tr": R["tr"]}, "auto", "fr", ["tr"], attempts=1, wait=0),
                          "another language was chosen on purpose: leave it")
        self.assertIsNone(p.select_dimmed("/v", {"tr": R["tr"]}, "same_language", "", ["tr"], attempts=1, wait=0))
        calls.clear()                        # another account: its own token, only the language it had selected
        self.assertEqual(p.select_dimmed("/v", {"tr": R["tr"]}, "same_language", "tr", [], attempts=1, wait=0, token="friend"), "tr")
        self.assertEqual(calls[-1], ("PUT", "/library/parts/20", {"subtitleStreamID": "2", "allParts": 1}, "friend"))

    def test_people_i_share_with_stay_on_the_original(self):
        from dimmarr.app import App
        c = cfg(legacyTitles=["Renkli"], trackTitle="{language} Dimmed")
        is_dimmed = App._dimmed_stream(c)
        orig_file = {"id": "1", "key": "/library/streams/1", "file": "/m/X/X.tr.srt", "languageCode": "tur"}
        dim_file = {"id": "2", "key": "/library/streams/2", "file": "/m/X/X.tr.dimmed.srt", "languageCode": "tur"}
        nameless = {"id": "3", "key": "/library/streams/3", "languageCode": "tur"}
        orig_track = {"id": "4", "index": "3", "languageCode": "tur", "title": "Turkish"}
        sdh_track = {"id": "5", "index": "4", "languageCode": "tur", "title": "SDH", "hearingImpaired": "1"}
        dim_track = {"id": "6", "index": "5", "languageCode": "tur", "title": "Turkish Dimmed"}
        old_track = {"id": "7", "index": "6", "languageCode": "tur", "title": "Renkli"}
        self.assertEqual([is_dimmed(x) for x in (orig_file, dim_file, nameless, orig_track, dim_track, old_track)],
                         [False, True, None, False, True, True])
        self.assertFalse(App._dimmed_stream(cfg(externalSuffix="hdr"))({"key": "/k", "file": "/m/X/X.HDR.2160p.tr.srt"}),
                         "the tag only counts where Dimmarr puts it: right before the ending")
        p = I.Plex({"url": "http://x", "token": "t", "pathMappings": []})
        calls = []
        p.req = lambda m, path, token=None, **kw: calls.append((path, kw["subtitleStreamID"], token))
        def seen(subs, selected):
            p.item = lambda local, token=None: ("10", "20", [dict(x, selected="1") if x is selected else x for x in subs])
            calls.clear()
            return p.keep_original("/v", is_dimmed, "friend"), calls[:]
        self.assertEqual(seen([orig_file, dim_file], dim_file), ("tr", [("/library/parts/20", "1", "friend")]))
        self.assertEqual(seen([sdh_track, orig_track, dim_track], dim_track)[1][0][1], "4", "the regular one, not SDH")
        self.assertEqual(seen([orig_track, old_track], old_track)[1][0][1], "4")
        self.assertEqual(seen([orig_file, dim_file], orig_file), (None, []), "already on the original")
        self.assertEqual(seen([orig_file, dim_file], None), (None, []), "subtitles off stay off")
        self.assertEqual(seen([dim_file], dim_file), (None, []), "nothing to go back to (overwritten original)")
        self.assertEqual(seen([nameless, dim_file], dim_file), (None, []), "Plex does not say which file it is: left alone")
        self.assertEqual(seen([orig_file, dim_file, {"id": "9", "languageCode": "eng", "title": "English Dimmed"}],
                              dim_file)[1][0][1], "1", "never another language")
        self.assertEqual(seen([{"id": "8", "index": "9", "title": "Renkli"}, {"id": "9", "index": "8"}],
                              None)[0], None)
        p.item = lambda local, token=None: ("10", "20", [{"id": "8", "index": "9", "title": "Renkli", "selected": "1"},
                                                        {"id": "9", "index": "8", "title": "something"}])
        self.assertIsNone(p.keep_original("/v", is_dimmed, "friend"), "no language: never guessed")
        self.assertEqual(calls, [])
        # right after dimming, Plex may still show the old list: an English dimmed subtitle from before is not
        # the Turkish one that was just written
        eng = {"id": "9", "languageCode": "eng", "title": "English Dimmed", "selected": "1"}
        p.item = lambda local, token=None: ("10", "20", [orig_file, eng])
        self.assertIsNone(p.keep_original("/v", is_dimmed, "friend", new=["tr"], attempts=2, wait=0))
        self.assertEqual(calls, [], "waited for the Turkish one instead of deciding on the old list")
        p.item = lambda local, token=None: None
        self.assertIsNone(p.keep_original("/v", is_dimmed, "friend"), "an account that cannot see the library")
        # the on/off switch of 0.2 and 0.3 becomes the new choice
        d = tempfile.mkdtemp()
        try:
            f = os.path.join(d, "c.json")
            with open(f, "w") as fh:
                json.dump({"connections": {"plex": {"allUsers": True, "token": "t"}}}, fh)
            self.assertEqual(C.Config(f).conn("plex")["others"], "dimmed")
            with open(f) as fh:
                self.assertNotIn("allUsers", json.load(fh)["connections"]["plex"])
            with open(f) as fh:
                keep = json.load(fh)
            keep["connections"]["plex"] = {"allUsers": False}
            with open(f, "w") as fh:
                json.dump(keep, fh)
            self.assertEqual(C.Config(f).conn("plex")["others"], "leave")
            with open(f) as fh:
                self.assertNotIn("allUsers", json.load(fh)["connections"]["plex"])
        finally:
            shutil.rmtree(d)

    def test_stream_matching_and_delete_events(self):
        from dimmarr.integrations import Plex, Arr
        ext = {"file": "/movies/X/X.tr.dimmed.srt", "languageCode": "tur"}
        emb = {"index": "3", "title": "Colored", "languageCode": "tur"}
        self.assertTrue(Plex.stream_matches(ext, {"file": "X.tr.dimmed.srt"}))
        self.assertFalse(Plex.stream_matches(ext, {"file": "X.tr.srt"}))
        self.assertFalse(Plex.stream_matches(ext, {"title": "Colored"}))
        self.assertTrue(Plex.stream_matches(emb, {"index": 3}))
        self.assertTrue(Plex.stream_matches(emb, {"title": "Colored"}))
        self.assertTrue(Plex.stream_matches(emb, {"any": True}))
        self.assertFalse(Plex.stream_matches(dict(emb, forced="1"), {"any": True}))
        p = Plex({"url": "http://x", "token": "t", "pathMappings": []})
        no_file = [{"id": "5", "key": "/library/streams/5", "languageCode": "tur"},
                   {"id": "9", "key": "/library/streams/9", "languageCode": "tur"},
                   {"id": "3", "index": "2", "languageCode": "tur", "selected": "1"}]
        calls = []
        p.item = lambda local, token=None: ("1", "20", no_file)
        p.req = lambda m, path, token=None, **kw: calls.append(kw)
        self.assertEqual(p.select_dimmed("/v", {"tr": {"file": "v.tr.dimmed.srt", "new": True}}, "auto", "tr", ["tr"],
                                         attempts=1, wait=0, before=[no_file[0], no_file[2]]), "tr")
        self.assertEqual(calls, [{"subtitleStreamID": "9", "allParts": 1}], "no file attribute: the newest external one")
        self.assertIsNone(p.select_dimmed("/v", {"tr": {"file": "v.tr.srt"}}, "auto", "tr", ["tr"], attempts=1, wait=0),
                          "an overwritten file is not guessed")
        r = Arr("radarr", {"url": "http://x", "apiKey": "k", "pathMappings": [{"remote": "/movies", "local": "/m"}]})
        self.assertEqual(r.deleted_from_webhook({"eventType": "MovieDelete", "movie": {"folderPath": "/movies/X (2000)"}}),
                         ([], ["/m/X (2000)"]))
        self.assertEqual(r.deleted_from_webhook({"eventType": "MovieFileDelete", "deleteReason": "upgrade",
                                                 "movieFile": {"path": "/movies/X/x.mkv"}}), ([], []))
        self.assertEqual(r.deleted_from_webhook({"eventType": "MovieFileDelete", "deleteReason": "manual",
                                                 "movie": {"folderPath": "/movies/X"}, "movieFile": {"relativePath": "x.mkv"}}),
                         (["/m/X/x.mkv"], []))
        from dimmarr.integrations import Bazarr
        bz = Bazarr({"url": "http://x", "apiKey": "k", "pathMappings": [{"remote": "/subs", "local": "/mnt/subs"}]})
        for g, want in [({"subfolder": "current", "subfolder_custom": ""}, ("current", [])),
                        ({"subfolder": "relative", "subfolder_custom": "Subs/"}, ("relative", ["Subs"])),
                        ({"subfolder": "absolute", "subfolder_custom": "/subs/all/"}, ("absolute", ["/mnt/subs/all"]))]:
            bz.get = lambda endpoint, g=g: {"general": g}
            self.assertEqual(bz.subtitle_folders(), want)
        s_ = Arr("sonarr", {"url": "http://x", "apiKey": "k", "pathMappings": []})
        self.assertEqual(s_.deleted_from_webhook({"eventType": "SeriesDelete", "series": {"path": "/tv/S"}}), ([], ["/tv/S"]))

    def test_subtitles_downloaded_in_plex(self):
        dl = {"id": "7", "key": "/library/streams/7", "streamType": "3", "languageCode": "tur", "format": "srt",
              "providerTitle": "OpenSubtitles", "sourceKey": "/library/streams/1"}
        self.assertTrue(I.Plex.is_download(dl))
        self.assertFalse(I.Plex.is_download(dict(dl, file="/m/X/X.tr.srt")), "a file next to the video")
        self.assertFalse(I.Plex.is_download({"id": "3", "streamType": "3", "index": "2", "languageCode": "tur"}), "a track")
        self.assertFalse(I.Plex.is_download({"id": "5", "key": "/library/streams/5", "streamType": "3", "languageCode": "tur"}),
                         "a file Plex does not name (older versions): not a download")
        self.assertFalse(I.Plex.is_download(dict(dl, streamType="2")), "audio")
        p = I.Plex({"url": "http://x", "token": "t", "pathMappings": []})
        asked = []
        def req(method, path, token=None, **kw):
            asked.append(path)
            return I.ElementTree.fromstring('<MediaContainer><Video ratingKey="1"><Media><Part file="/m/A.mkv">'
                                          '<Stream id="7" key="/library/streams/7" streamType="3" providerTitle="OpenSubtitles"/>'
                                          '<Stream id="8" streamType="3" index="3"/></Part></Media></Video></MediaContainer>')
        p.req = req
        self.assertEqual(p.downloads(["1", "2", "3", None], batch=2), [("1", "/m/A.mkv", {"id": "7", "key": "/library/streams/7",
                         "streamType": "3", "providerTitle": "OpenSubtitles"})] * 2)
        self.assertEqual(asked, ["/library/metadata/1,2", "/library/metadata/3"], "many videos in one request")

class MediaServers(unittest.TestCase):
    """Jellyfin and Emby: the calls were tried against real servers (Jellyfin 12.4, Emby 4.10); this pins them down"""
    def setUp(self):
        self.calls, self.http = [], I.http
        def fake(method, url, headers=None, params=None, body=None, **kw):
            self.calls.append((method, url.split("//", 1)[1].split("/", 1)[1], params or {}, body))
            if url.endswith("System/Info"):
                return {"Version": "1.2.3", "ServerName": "nas"}
            if url.endswith("/Sessions"):
                return [{"NowPlayingItem": {"Path": "/media/movies/A/A.mkv"}}, {"UserName": "idle"}]
            if url.endswith("ScheduledTasks"):
                return [{"State": "Idle"}, {"State": "Running"}]
            if url.endswith("/Items"):
                return {"Items": [{"Id": "42"}]}
        I.http = fake
    def tearDown(self):
        I.http = self.http
    def test_calls(self):
        conf = {"url": "http://nas:8096/", "apiKey": "k", "pathMappings": [{"remote": "/media", "local": "/data"}]}
        j, e = I.MediaServer("jellyfin", conf), I.MediaServer("emby", conf)
        self.assertEqual((j.test(), e.test()), ("Jellyfin 1.2.3 (nas)", "Emby 1.2.3 (nas)"))
        self.assertEqual(self.calls[-1][1], "emby/System/Info")
        self.assertEqual(j.playing(), {"/data/movies/A/A.mkv"}, "as Dimmarr sees the path")
        self.assertTrue(j.busy())
        self.calls.clear()
        self.assertEqual(j.refresh("/data/movies/A/A.mkv"), "told")
        self.assertEqual(self.calls, [("POST", "Library/Media/Updated", {},
                                      {"Updates": [{"Path": "/media/movies/A/A.mkv", "UpdateType": "Modified"}]})])
        self.calls.clear()
        self.assertEqual(e.refresh("/data/movies/A/A.mkv"), "refreshed")
        self.assertEqual([(c[0], c[1]) for c in self.calls], [("GET", "emby/Items"), ("POST", "emby/Items/42/Refresh")])
        self.assertEqual(self.calls[0][2]["Path"], "/media/movies/A/A.mkv")

class Web(unittest.TestCase):
    def test_local_addresses(self):
        for ip in ["127.0.0.1", "192.168.1.5", "10.0.0.2", "172.16.4.4", "::1", "::ffff:192.168.1.5", "fe80::1"]:
            self.assertTrue(W.is_local(ip), ip)
        for ip in ["8.8.8.8", "2001:4860::8888", "garbage"]:
            self.assertFalse(W.is_local(ip), ip)

if __name__ == "__main__":
    unittest.main()
