"""Comparing payer names across Latin and Ge'ez spellings.

Three answers: 'exact' (the same name, allowing for script and the usual
spelling habits), 'close' (a letter or two off), or None. Only 'exact' counts
as strong evidence; 'close' always ends in a question to the owner.
"""

import re

from .nlu import normalize

_CONSONANTS = {
    0x1200: "h", 0x1208: "l", 0x1218: "m", 0x1228: "r", 0x1230: "s", 0x1238: "sh", 0x1240: "k", 0x1260: "b",
    0x1268: "v", 0x1270: "t", 0x1278: "ch", 0x1290: "n", 0x1298: "ny", 0x12A0: "", 0x12A8: "k", 0x12C8: "w",
    0x12D8: "z", 0x12E0: "zh", 0x12E8: "y", 0x12F0: "d", 0x1300: "j", 0x1308: "g", 0x1320: "t", 0x1328: "ch",
    0x1330: "p", 0x1338: "ts", 0x1348: "f", 0x1350: "p",
}
_VOWELS = ["e", "u", "i", "a", "e", "", "o"]
_TITLES = set("ato wro weizero w dr mr mrs ms eng haji sheik sheikh አቶ ወሮ ወይዘሮ ዶር ኢንጂነር".split())
_COMPANY = set("plc pvt ltd private limited company co sc".split())
_BANKS = re.compile(
    r"^(?:(?:the )?commercial bank of ethiopia|cbe(?: birr)?|tele ?birr.*|.*\bbank\b.*|.*\bbirr\b|.*\bwallet\b|.*ባንክ.*|ቴሌ ?ብር)$")


def only_a_bank(name: str | None) -> bool:
    """'Zemen Bank' says how the money travelled, not who sent it."""
    return not name or not name.strip() or bool(_BANKS.match(normalize(name)))


def _latin(word: str) -> str:
    """One canonical Latin spelling."""
    w = word
    if re.search(r"[\u1200-\u137f]", w):
        out = ""
        for ch in w:
            row, order = ord(ch) & ~7, ord(ch) & 7
            if row in _CONSONANTS and order < 7:
                vowel = _VOWELS[order]
                if row in (0x1200, 0x12A0) and order == 0:
                    vowel = "a"  # ሀ is "ha", አ is "a"
                out += _CONSONANTS[row] + (vowel or "'")
        # A sixth-order letter is a bare consonant or a short vowel: ት = t / ti.
        w = re.sub(r"'$", "", out)
    w = re.sub(r"[^a-z']", "", w)
    w = w.replace("ph", "f").replace("q", "k").replace("gn", "ny").replace("tz", "ts").replace("ck", "k")
    w = re.sub(r"ie|ye(?=.)", "e", w) if not w.startswith("ye") else w
    w = re.sub(r"[aeiou]y(?=$|[^aeiou])", lambda m: m[0][0] + "i", w)
    return re.sub(r"(.)\1+", r"\1", w)


def tokens(name: str) -> list[str]:
    words = re.split(r"[\s./,&()-]+", normalize(name))
    raw = [w for w in words if w and w not in _TITLES and w not in _COMPANY]
    return [t for t in (_latin(w) for w in raw) if t]


def key(name: str) -> str:
    """What an alias is stored as."""
    return " ".join(tokens(name))


def _same(a: str, b: str) -> bool:
    if a == b:
        return True
    # An apostrophe marks an unwritten short vowel in Ge'ez.
    for x, y in ((a, b), (b, a)):
        if "'" in x and re.fullmatch(x.replace("'", "[ie]?"), y.replace("'", "")):
            return True
    return False


def _near(a: str, b: str) -> bool:
    a, b = a.replace("'", ""), b.replace("'", "")
    if min(len(a), len(b)) < 4:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) <= 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    s, t = sorted((a, b), key=len)
    return len(t) - len(s) == 1 and any(t[:i] + t[i + 1:] == s for i in range(len(t)))


def compare(payer: str | None, known: str | None) -> str | None:
    """Ethiopian names are own name + father's name (+ grandfather's), and
    banks and shops give two or three of them, so the shorter name must match
    the start of the longer one. One shared name alone says nothing."""
    a, b = tokens(payer or ""), tokens(known or "")
    if not a or not b:
        return None
    if min(len(a), len(b)) == 1:
        # A first name alone is never strong evidence: many people share it.
        return "close" if len(a) == len(b) and _same(a[0], b[0]) else None
    pairs = list(zip(a, b))
    if all(_same(x, y) for x, y in pairs):
        return "exact"
    if all(_same(x, y) or _near(x, y) for x, y in pairs):
        return "close"
    return None
