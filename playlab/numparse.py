"""Parse game HUD numbers: 1.2K, 3.4M, 5B, 1e6, 12,345, 1.5Qa, $9.9k, x2.5."""
from __future__ import annotations

import re

SUFFIXES = {
    "": 1.0, "k": 1e3, "m": 1e6, "b": 1e9, "t": 1e12,
    "qa": 1e15, "qd": 1e15, "q": 1e15, "qi": 1e18, "qn": 1e18,
    "sx": 1e21, "sp": 1e24, "oc": 1e27, "no": 1e30, "dc": 1e33, "de": 1e33,
}
_SUFFIX_RE = "|".join(sorted((s for s in SUFFIXES if s), key=len, reverse=True))

# Characters OCR commonly reads in place of digits, applied only inside a number-looking token.
_OCR_DIGIT = str.maketrans({"O": "0", "o": "0", "D": "0", "l": "1", "I": "1", "|": "1", "S": "5", "Z": "2", "B": "8"})

_NUM_RE = re.compile(
    rf"(?<![A-Za-z0-9.])(?P<sign>-)?(?P<num>\d{{1,3}}(?:[,\s]\d{{3}})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    rf"(?:[eE](?P<exp>[+-]?\d+))?\s?(?P<suf>{_SUFFIX_RE})?(?![A-Za-z])",
    re.IGNORECASE,
)


def _clean(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("’", "").replace("'", "")
    # Fix O/l/I/S inside tokens that are otherwise numeric, like "1O.5K" or "l,2OO".
    def fix(m: re.Match) -> str:
        tok = m.group(0)
        if sum(ch.isdigit() for ch in tok) >= max(1, len(tok) // 3):
            head, tail = tok, ""
            sm = re.search(rf"({_SUFFIX_RE})$", tok, re.IGNORECASE)
            if sm and not tok[sm.start() - 1:sm.start()].isalpha():
                head, tail = tok[:sm.start()], tok[sm.start():]
            return head.translate(_OCR_DIGIT) + tail
        return tok

    return re.sub(r"[0-9OolIDSZ|][0-9OolIDSZ|.,]*[0-9OolIDSZ|]?[A-Za-z]{0,2}", fix, text)


_TIME_RE = re.compile(r"(?<!\d)(?:(\d{1,2}):)?(\d{1,2}):(\d{2})(?!\d)")


def parse_time(text: str) -> float | None:
    """Seconds in a timer like 09:06 or 1:02:03, or None."""
    m = _TIME_RE.search(text or "")
    if not m:
        return None
    h = int(m.group(1) or 0)
    return float(h * 3600 + int(m.group(2)) * 60 + int(m.group(3)))


def parse_all(text: str) -> list[float]:
    if not text:
        return []
    text = re.sub(r"(?<![A-Za-z])[xX×](?=\d)", " ", text)  # multipliers like x2.5
    text = re.sub(r"(?<![A-Za-z0-9])[oO](?=\s*[/\s]\s*\d)", "0", text)  # "o / 6,000" read for "0 / 6,000"
    text = _clean(text)
    values: list[float] = []
    for m in _NUM_RE.finditer(text):
        raw = re.sub(r"[,\s]", "", m.group("num"))
        try:
            v = float(raw)
        except ValueError:
            continue
        if m.group("exp"):
            v *= 10 ** int(m.group("exp"))
        suf = (m.group("suf") or "").lower()
        v *= SUFFIXES.get(suf, 1.0)
        if m.group("sign"):
            v = -v
        values.append(v)
    return values


def parse_number(text: str) -> float | None:
    """The most prominent number in text (the first one), or None."""
    vals = parse_all(text)
    return vals[0] if vals else None


def fmt(v: float | None) -> str:
    if v is None:
        return "?"
    for suf, mult in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs(v) >= mult:
            return f"{v / mult:.3g}{suf}"
    return f"{v:.4g}"
