"""Tests on real media clips (HDR10, Dolby Vision 5/7/8, AV1, VC-1, ASS, forced, cp1254 ...).
Not part of CI: point DIMMARR_REAL_FIXTURES at a folder of short clips, each <name>.mkv with optional
<name>.<lang>.srt next to it. Copies are processed in DIMMARR_REAL_WORK (default: a temp folder)."""
import glob, json, os, re, shutil, subprocess, sys, tempfile, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from dimmarr import config as C, engine as E, languages as L
from dimmarr.db import DB

FX = os.environ.get("DIMMARR_REAL_FIXTURES", "")

def probe(p):
    return json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", p],
                                     capture_output=True, text=True, check=True).stdout)

def tg(s):
    return {k.lower(): v for k, v in s.get("tags", {}).items()}

def count(i, t):
    return sum(1 for s in i["streams"] if s["codec_type"] == t)

def dv(i):
    return [sd.get("dv_profile") for sd in E.video_stream(i).get("side_data_list", []) if "dv_profile" in sd]

def text_of(p, idx, work):
    out = os.path.join(work, "_x.srt")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", p, "-map", f"0:{idx}", "-c:s", "srt", out], check=True)
    t = E.read_text(out, ["utf-8-sig"]); os.remove(out)
    return t

def plain(t):
    return [re.sub(r"<[^>]+>|\{\\[^}]*\}", "", x).strip() for _, _, x in E.parse_srt(t)]

@unittest.skipUnless(FX and os.path.isdir(FX), "DIMMARR_REAL_FIXTURES not set")
class Real(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = os.environ.get("DIMMARR_REAL_WORK") or tempfile.mkdtemp(prefix="dimmarr-real-")
        shutil.rmtree(cls.work, ignore_errors=True); os.makedirs(cls.work)
        for f in glob.glob(os.path.join(FX, "*")):
            shutil.copy2(f, cls.work)
        cls.state = os.path.join(cls.work, ".state"); os.makedirs(cls.state)
        cls.db = DB(os.path.join(cls.state, "db"))
        cls.cfg = C.defaults()
        cls.cfg.update(settleSeconds=0, outputMode="embedded", measureMode="full", languageMode="preferred",
                       preferredLanguages=["tr"], trackTitle="Colored",
                       defaultTrack="preferred", originalHandling="extract")
        cls.names = sorted(os.path.basename(p)[:-4] for p in glob.glob(os.path.join(cls.work, "*.mkv")))
        cls.before = {n: probe(os.path.join(cls.work, n + ".mkv")) for n in cls.names}
        cls.results = {}
        for n in cls.names:
            try:
                cls.results[n] = E.process(os.path.join(cls.work, n + ".mkv"), cls.cfg, cls.db, cls.state, style_fp="fp")
            except E.Skip as s:
                cls.results[n] = s
        print("\n" + "\n".join(f"  {n}: {r if isinstance(r, E.Skip) else [e[:2] for e in r.events]}"
                               for n, r in cls.results.items()), flush=True)

    @classmethod
    def tearDownClass(cls):
        cls.db.c.close()

    def test_1_every_turkish_file_dimmed_safely(self):
        for n in self.names:
            with self.subTest(n):
                v = os.path.join(self.work, n + ".mkv")
                b, a = self.before[n], probe(v)
                has_tr = any(L.normalize(tg(s).get("language")) == "tr" and s.get("codec_name") in E.TEXT_CODECS
                             and not s.get("disposition", {}).get("forced") for s in b["streams"] if s["codec_type"] == "subtitle") \
                    or any(x["lang"] == "tr" and not x["forced"] for x in E.sidecars(v, self.cfg))
                for t in ("video", "audio", "attachment"):
                    self.assertEqual(count(b, t), count(a, t), t)
                self.assertEqual(dv(b), dv(a))
                for k in ("codec_name", "width", "height", "pix_fmt", "color_transfer"):
                    self.assertEqual(E.video_stream(b).get(k), E.video_stream(a).get(k))
                ren = [s for s in a["streams"] if s["codec_type"] == "subtitle" and tg(s).get("title") == "Colored"]
                if not has_tr:
                    self.assertEqual(ren, []); continue
                self.assertEqual(len(ren), 1)
                self.assertEqual(tg(ren[0])["language"], "tur")
                self.assertEqual(ren[0]["disposition"]["default"], 1)
                others = [s for s in a["streams"] if s["codec_type"] == "subtitle" and s is not ren[0]]
                self.assertFalse(any(s["disposition"]["default"] for s in others), "only Colored is default")
                ext = [x for x in E.sidecars(v, self.cfg) if x["lang"] == "tr" and not x["forced"]]
                self.assertTrue(ext, "original Turkish is external")
                src = E.load_cues(ext[0]["path"], self.cfg, self.state, "tr")
                got = plain(text_of(v, ren[0]["index"], self.work))
                self.assertEqual(got, [re.sub(r"<[^>]+>|\{\\[^}]*\}", "", x).strip() for _, _, x in src], "same text as the original")
                emb_tr = [s for s in a["streams"] if s["codec_type"] == "subtitle" and tg(s).get("language") == "tur"
                          and s is not ren[0] and s.get("codec_name") in E.TEXT_CODECS and not s["disposition"].get("forced")]
                self.assertEqual(emb_tr, [], "embedded Turkish original moved out")

    def test_2_gpu_used(self):
        if E._have_nvidia():
            self.assertEqual(E.GPU_STATE["fallbacks"], 0, E.GPU_STATE["last_fallback"])

    def test_3_second_run_does_nothing(self):
        for n in self.names:
            with self.subTest(n):
                v = os.path.join(self.work, n + ".mkv")
                s0 = E.sig(v)
                try:
                    r = E.process(v, self.cfg, self.db, self.state, style_fp="fp")
                    self.assertFalse(r.remuxed)
                except E.Skip:
                    pass
                self.assertEqual(E.sig(v), s0)

    def test_4_all_languages(self):
        c = dict(self.cfg, languageMode="all", originalHandling="keep", trackTitle="{language} Dimmed")
        for n in self.names[:4]:
            with self.subTest(n):
                v = os.path.join(self.work, n + ".mkv")
                try:
                    E.process(v, c, self.db, self.state, style_fp="fp2", force=True)
                except E.Skip:
                    continue
                a = probe(v)
                av = E.available(v, a, c)
                dimmed = {L.normalize(tg(s).get("language")) for s in a["streams"]
                          if s["codec_type"] == "subtitle" and E.is_ours(s, c)}
                self.assertTrue(set(av) <= dimmed | {"und"}, (sorted(av), sorted(dimmed)))

@unittest.skipUnless(os.environ.get("DIMMARR_PLEX_TOKEN") and os.environ.get("DIMMARR_PLEX_SAMPLE"), "no live Plex")
class LivePlex(unittest.TestCase):
    """the exact Plex calls Dimmarr makes, against a live server (refresh is harmless)"""
    def test_calls(self):
        from dimmarr.integrations import Plex
        maps = json.loads(os.environ.get("DIMMARR_PLEX_MAPPINGS", "[]"))
        p = Plex({"url": os.environ.get("DIMMARR_PLEX_URL", "http://127.0.0.1:32400"),
                  "token": os.environ["DIMMARR_PLEX_TOKEN"], "pathMappings": maps})
        v = os.environ["DIMMARR_PLEX_SAMPLE"]
        self.assertIn("Plex Media Server", p.test())
        self.assertTrue(p.sections())
        self.assertIsNotNone(p.item(v), "file found in Plex by path")
        p.refresh(v)
        self.assertIsInstance(p.busy(), bool)
        self.assertIsInstance(p.playing(), set)
        self.assertIsNotNone(p.selected_language(v))

if __name__ == "__main__":
    unittest.main()
