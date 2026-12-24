"""Text helpers shared by indexing and search: clean-up, size estimates and word splitting."""
from __future__ import annotations

import re
import threading
import unicodedata

HANGUL = re.compile(r"[\uac00-\ud7a3]")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")
_WORD = re.compile(r"[\uac00-\ud7a3]+|[\u3040-\u30ff\u3400-\u9fff]+|[^\W_]+(?:[.\-/][^\W_]+)*", re.UNICODE)
_CTRL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u2028-\u202e\ufeff\ufffe\uffff]")

_STOP = set("a an the of to in on at is are was were be been it its this that these those and or for with as by from "
            "do does did how what when where which who whom why can could should would will shall may i we you he she they "
            "me my our your their there here about into not no if than then so such".split())


def clean(s: str) -> str:
    s = unicodedata.normalize("NFC", s or "").replace("\r\n", "\n").replace("\r", "\n").replace("\u00a0", " ").replace("\u00ad", "")
    s = _CTRL.sub("", s)
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r" ?\n ?", "\n", s)
    return re.sub(r"\n{3,}", "\n\n", s).strip()


def tokens(s: str) -> int:
    """Close estimate of model tokens, without loading a model."""
    h = len(HANGUL.findall(s))
    c = len(_CJK.findall(s))
    digits = sum(ch.isdigit() for ch in s)
    return int(h * 0.62 + c * 0.8 + digits * 0.9 + (len(s) - h - c - digits) / 3.7) + 1


def language(s: str) -> str:
    h = len(HANGUL.findall(s))
    latin = len(re.findall(r"[A-Za-z]", s))
    if h and h * 2 >= latin * 0.5:
        return "ko"
    if len(re.findall(r"[\u3040-\u30ff]", s)) > 5:
        return "ja"
    if len(_CJK.findall(s)) > latin * 0.3:
        return "zh"
    return "en"


LANGUAGE_NAMES = {"ko": "Korean", "en": "English", "ja": "Japanese", "zh": "Chinese"}

_kiwi = None
_kiwi_lock = threading.Lock()
_KEEP = ("NNG", "NNP", "NNB", "NR", "NP", "VV", "VA", "XR", "SL", "SN", "SH", "MAG", "XPN", "W_")


def _morphemes(s: str) -> list[str]:
    """Korean words carry endings, so they are split into dictionary forms before matching."""
    global _kiwi
    with _kiwi_lock:
        if _kiwi is None:
            from kiwipiepy import Kiwi
            _kiwi = Kiwi(num_workers=1)
        return [t.form.lower() for t in _kiwi.tokenize(s) if t.tag.startswith(_KEEP)]


def _stem(w: str) -> str:
    if len(w) > 4 and w.isascii() and w.isalpha():
        if w.endswith("ies"):
            return w[:-3] + "y"
        if w.endswith("es") and w[-3] in "sxz":
            return w[:-2]
        if w.endswith("s") and not w.endswith(("ss", "us", "is")):
            return w[:-1]
    return w


def search_terms(s: str, query=False) -> list[str]:
    """Words for the keyword index."""
    s = unicodedata.normalize("NFKC", s).lower()
    out: list[str] = []
    if HANGUL.search(s):
        out += _morphemes(" ".join(re.findall(r"[\uac00-\ud7a3 ]+", s)))
    for w in _WORD.findall(s):
        if HANGUL.match(w):
            # Pairs of letters also match compound words that are written without spaces.
            out += [w[i:i + 2] for i in range(len(w) - 1)] if len(w) > 2 else [w]
        elif _CJK.match(w):
            out += [w[i:i + 2] for i in range(len(w) - 1)] or [w]
        else:
            if query and w in _STOP:
                continue
            out.append(_stem(w))
            if re.search(r"[.\-/]", w):  # AB-123 is found as a whole and by its parts
                out += [_stem(p) for p in re.split(r"[.\-/]", w) if p]
    return out
