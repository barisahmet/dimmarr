"""ISO 639 language codes. Subtitles are matched by any of a language's codes or its English name,
so `movie.tr.srt`, `movie.tur.srt`, `movie.turkish.srt` and an embedded track tagged `tur` are all Turkish."""

# code2, ISO 639-2 codes (B first, then T if different), English name
_TABLE = """
af afr Afrikaans
sq alb,sqi Albanian
am amh Amharic
ar ara Arabic
hy arm,hye Armenian
az aze Azerbaijani
eu baq,eus Basque
be bel Belarusian
bn ben Bengali
bs bos Bosnian
bg bul Bulgarian
my bur,mya Burmese
ca cat Catalan
zh chi,zho Chinese
hr hrv Croatian
cs cze,ces Czech
da dan Danish
nl dut,nld Dutch
en eng English
eo epo Esperanto
et est Estonian
fo fao Faroese
fa per,fas Persian
fi fin Finnish
fr fre,fra French
gl glg Galician
ka geo,kat Georgian
de ger,deu German
el gre,ell Greek
gu guj Gujarati
he heb Hebrew
hi hin Hindi
hu hun Hungarian
is ice,isl Icelandic
id ind Indonesian
ga gle Irish
it ita Italian
ja jpn Japanese
kn kan Kannada
kk kaz Kazakh
km khm Khmer
ko kor Korean
ku kur Kurdish
ky kir Kyrgyz
lo lao Lao
lv lav Latvian
lt lit Lithuanian
lb ltz Luxembourgish
mk mac,mkd Macedonian
ms may,msa Malay
ml mal Malayalam
mt mlt Maltese
mr mar Marathi
mn mon Mongolian
ne nep Nepali
no nor Norwegian
nb nob Norwegian Bokmal
nn nno Norwegian Nynorsk
pa pan Punjabi
pl pol Polish
pt por Portuguese
ro rum,ron Romanian
ru rus Russian
sr srp Serbian
si sin Sinhala
sk slo,slk Slovak
sl slv Slovenian
so som Somali
es spa Spanish
sw swa Swahili
sv swe Swedish
tl tgl Tagalog
tg tgk Tajik
ta tam Tamil
te tel Telugu
th tha Thai
tr tur Turkish
tk tuk Turkmen
uk ukr Ukrainian
ur urd Urdu
uz uzb Uzbek
vi vie Vietnamese
cy wel,cym Welsh
yi yid Yiddish
zu zul Zulu
"""

LANGS = {}      # code2 -> {"code2", "code3", "codes", "name"}
_INDEX = {}     # any code / lowercase name -> code2

for _line in _TABLE.strip().splitlines():
    _c2, _c3, _name = _line.split(" ", 2)
    _c3s = _c3.split(",")
    LANGS[_c2] = {"code2": _c2, "code3": _c3s[0], "codes": [_c2] + _c3s, "name": _name}
    for _k in [_c2] + _c3s + [_name.lower()]:
        _INDEX[_k] = _c2
# common extras used by downloaders / muxers
_INDEX.update({"pt-br": "pt", "pob": "pt", "pb": "pt", "zh-cn": "zh", "zh-tw": "zh", "zht": "zh", "zhs": "zh",
               "chs": "zh", "cht": "zh", "es-419": "es", "ea": "es", "spl": "es", "iw": "he", "in": "id",
               "fil": "tl", "gr": "el", "jp": "ja", "kr": "ko", "ua": "uk", "cn": "zh", "dk": "da",
               "fr-ca": "fr", "en-us": "en", "en-gb": "en", "scc": "sr", "scr": "hr"})

def normalize(code):
    """'tur' / 'TR' / 'Turkish' / 'pt-BR' -> 'tr' / 'pt'; unknown -> None"""
    if not code:
        return None
    c = str(code).strip().lower().replace("_", "-")
    return _INDEX.get(c) or _INDEX.get(c.split("-")[0])

def name(code2):
    return LANGS.get(code2, {}).get("name", code2 or "Unknown")

def code3(code2):
    return LANGS.get(code2, {}).get("code3", code2 or "und")

def all_languages():
    return [{"code": c, "name": v["name"]} for c, v in sorted(LANGS.items(), key=lambda kv: kv[1]["name"])]
