"""Reading dates and amounts out of customer replies, in code.

The model only quotes the words ("half", "ከእሁድ በኋላ"); this module turns them
into santim and calendar dates in Addis Ababa time. Anything it can't read for
certain is None, and the customer is asked instead.

Handles English, Amharic (Ge'ez script) and Amharic typed in Latin letters.
Dates are Gregorian. A bare day ("on the 15th", "በ15") is not resolved, since
the customer may mean the Ethiopian calendar.
"""

import re
from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta

# Letters that sound the same and are used interchangeably, by consonant row.
_ROWS = {0x1210: 0x1200, 0x1280: 0x1200, 0x1220: 0x1230, 0x12D0: 0x12A0, 0x1340: 0x1338}


def normalize(text: str) -> str:
    out = []
    for ch in text:
        row, order = ord(ch) & ~7, ord(ch) & 7
        if row in _ROWS and order < 7:
            # ሀ and ሃ, አ and ኣ are said the same.
            row = _ROWS[row]
            ch = chr(row + order)
        if ch in "ሃኣ":
            ch = {"ሃ": "ሀ", "ኣ": "አ"}[ch]
        out.append(ch)
    return re.sub(r"\s+", " ", "".join(out)).strip().lower()


def language_of(text: str) -> str:
    """'am' for Ge'ez script, 'am-latn' for Amharic in Latin letters, else 'en'."""
    if re.search(r"[\u1200-\u137f]", text):
        return "am"
    words = set(re.findall(r"[a-z]+", text.lower()))
    # Endings only Amharic verbs have: ekefil-alehu, aldereseg-nim, yaleb-ign.
    verb = any(re.search(r"(?:al+ehu|eg?nim|kum|ebi?gn|achihu)$", w) for w in words)
    return "am-latn" if verb or len(words & _LATIN_AMHARIC) > len(words & _ENGLISH) else "en"


_LATIN_AMHARIC = set(
    """ekefilalehu ikefilalehu ekeflalehu ikeflalehu kefilalehu ekefilalew kefya kifya kifiya kefilealehu kefyalehu
    kefiyalehu nege zare ahun arb hamus rob erob segno maksegno kidame qidame ehud samint samnt behuala behwala
    gimash gmash birr ishi eshi beka selam ebakih ebakish ebakachihu min sint yihe yhe ayidelem aydelem algebagnim
    alkebelkum kerewn qerewn kerew yeqerewn yekerewn mulu genzeb yelegnim yelenim gize tinish tinsh sitotalachihu
    lakulign lakilign lakullign amist shi shih hulet sost arat wer mecheresha tewugn atilaku atlakulign enem
    ena gin new naw yikirta yikerta ameseginalehu lay ken wede bank lakalehu lakehu alehu""".split())
_ENGLISH = set("""the i will pay you on is my of and please can this next for to have not what how we it was
    already tomorrow half rest week friday monday""".split())

_WEEKDAYS = [  # Monday = 0. Longer names first where one contains another.
    (1, "ማክሰኞ", r"maks[ea]g?n[yi]?o|maksenyo|tue(?:s(?:day)?)?"),
    (0, "ሰኞ", r"segn[yi]?o|senyo|mon(?:day)?"),
    (2, "ረቡእ|እሮብ|ሮብ", r"e?rob|rebu|wed(?:nesday)?"),
    (3, "ሀሙስ", r"hamus|thu(?:r(?:s(?:day)?)?)?"),
    (4, "አርብ", r"arb|fri(?:day)?"),
    (5, "ቅዳሜ", r"[kq]i?dame|sat(?:urday)?"),
    (6, "እሁድ", r"e?hud|sun(?:day)?"),
]
_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_MONTH_RE = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_AFTER = r"በኋላ|በሁዋላ|በሀላ|behu?w?ala|\bafter\b"
_NEXT = r"\bnext\b|የሚቀጥለው|በሚቀጥለው|ሚቀጥለው|ቀጣይ|(?:ye|be|ke)?mi?[kq]et[ie]?l(?:ew|aw)"
_WEEK = r"week|ሳምንት|sami?nt"
_MONTH = r"month|ወር|\bwer\b"
_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "አንድ": 1, "ሁለት": 2, "ሶስት": 3, "አራት": 4, "አምስት": 5, "ስድስት": 6, "ሰባት": 7, "ስምንት": 8, "ዘጠኝ": 9, "አስር": 10,
    "and": 1, "hulet": 2, "sost": 3, "arat": 4, "amist": 5, "sidist": 6, "sebat": 7, "simint": 8, "zetegn": 9, "asir": 10,
}
_NUM_WORD = "|".join(sorted(_NUMBERS, key=len, reverse=True))
_THOUSAND = r"(?:k\b|thousand|ሺህ|ሺ|shih?\b)"
_DAYS = r"(?:days?|ቀናት|ቀን|ken\b|qen\b)"
# Where a figure or code starts and ends. Not \b: Amharic glues its prefixes
# and endings on ("በ25/12/2026", "የBC-1018"), and \b sees one word there.
START, END = r"(?<![0-9a-z_])", r"(?![0-9a-z_])"


def _num(s: str) -> int | None:
    return int(s) if s.isdigit() else _NUMBERS.get(s)


def resolve_date(text: str, today: date) -> date | None:
    """The one date these words mean, or None."""
    found = _dates(normalize(text), today)
    return found[0][1] if len({d for _, d in found}) == 1 else None


def _dates(s: str, today: date) -> list[tuple[tuple[int, int], date]]:
    """Every date expression with where it stands. `s` must be normalized."""
    out: list[tuple[tuple[int, int], date]] = []
    taken = [False] * (len(s) + 1)

    def add(m: re.Match, d: date | None):
        if d is not None and not any(taken[m.start():m.end()]):
            out.append((m.span(), d))
            for i in range(*m.span()):
                taken[i] = True

    for m in re.finditer(rf"{START}(\d{{4}})-(\d\d)-(\d\d){END}", s):
        add(m, _safe(int(m[1]), int(m[2]), int(m[3])))
    for m in re.finditer(rf"{START}(\d{{1,2}})/(\d{{1,2}})(?:/(\d{{4}}|\d\d))?{END}", s):  # day first, as Ethiopian banks write it
        add(m, _upcoming(int(m[1]), int(m[2]), m[3], today))
    for m in re.finditer(rf"{START}(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? {_MONTH_RE}\b(?:,? (\d{{4}}))?", s):
        add(m, _upcoming(int(m[1]), _MONTHS[m[2]], m[3], today))
    for m in re.finditer(rf"\b{_MONTH_RE} (\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? (\d{{4}}))?", s):
        add(m, _upcoming(int(m[2]), _MONTHS[m[1]], m[3], today))
    # "in 3 days", "after two weeks", "ከ3 ቀን በኋላ", "ke 3 ken behuala"
    for m in re.finditer(rf"(?:\bin |\bafter |\bwithin |ከ ?|\bke ?|በ ?|\bbe ?)(\d{{1,2}}|{_NUM_WORD}|a) ?({_DAYS}|(?:{_WEEK})s?)(?: ?(?:{_AFTER}))?", s):
        n = 1 if m[1] == "a" else _num(m[1])
        add(m, today + timedelta(days=n * (7 if re.match(_WEEK, m[2]) else 1)))
    for m in re.finditer(r"day after tomorrow|ከነገ ወዲያ|ከነገወዲያ|kenege ?wedi?ya|kenege ?wedia", s):
        add(m, today + timedelta(days=2))
    for m in re.finditer(r"\btomorr?ow\b|ነገ(?!ር)|\b(?:le|be)?nege\b", s):
        add(m, today + timedelta(days=1))
    for m in re.finditer(r"\btoday\b|\bnow\b|\bright away\b|ዛሬ|አሁን|\bzare\b|\bahun\b", s):
        add(m, today)
    for m in re.finditer(rf"(?:end of (?:the |this )?month|month end|(?:{_MONTH}) (?:መጨረሻ|mecheresha))", s):
        add(m, today.replace(day=monthrange(today.year, today.month)[1]))
    # Weekdays, with "next" in front or "after" around them.
    # Only at the start of a word: "ደረሰኞች" (invoices) has "ሰኞ" (Monday) inside.
    for num, geez, latin in _WEEKDAYS:
        pat = rf"(?P<nx>(?:{_NEXT}) )?(?P<af>\bafter )?(?:(?<!\w)(?:እስከ|[በከለየ])?(?:{geez})|\b(?:be|ke|le|ye|b)?(?:{latin})\b)(?P<af2> ?(?:{_AFTER}))?"
        for m in re.finditer(pat, s):
            d = today + timedelta(days=(num - today.weekday() - 1) % 7 + 1)
            if m["nx"] and d.isocalendar()[1] == today.isocalendar()[1]:
                d += timedelta(days=7)  # "next Friday" while this Friday is still ahead
            if m["af"] or m["af2"]:
                d += timedelta(days=1)
            add(m, d)
    for m in re.finditer(rf"(?:{_NEXT}) (?:{_WEEK})", s):
        # "Friday next week": the weekday already says which day.
        near = [i for i, (_, d) in enumerate(out) if 0 < (d - today).days <= 7]
        if near:
            span, d = out[near[-1]]
            monday = today - timedelta(days=today.weekday()) + timedelta(days=7)
            out[near[-1]] = (span, monday + timedelta(days=d.weekday()))
        else:
            add(m, today + timedelta(days=7))
    return sorted(out)


def _safe(y: int, m: int, d: int) -> date | None:
    try:
        return date(y, m, d)
    except ValueError:
        return None


def _upcoming(d: int, m: int, y: str | None, today: date) -> date | None:
    if y:
        return _safe(int(y) + (2000 if len(y) == 2 else 0), m, d)
    this = _safe(today.year, m, d)
    # "25 Dec" said on 28 Dec is a past date; "5 Jan" said in December is next year.
    return _safe(today.year + 1, m, d) if this and (today - this).days > 180 else this


_HALF = r"\bhalf\b|\b50 ?%|ግማሽ|ግማሹ|\bgi?mash(?:un)?\b"
_REST = r"\brest\b|\bremaining\b|\bremainder\b|\bbalance\b|\bother half\b|ቀሪ|የቀረው|\b(?:ye|be)?[kq]ere?w?n?\b|\b[kq]eriw?n?\b"
_ALL = r"\ball of it\b|\ball\b|\bfull(?:y)?\b|\bwhole\b|ሙሉ|ሁሉንም|\bmulu(?:wn|n)?\b|\bhulunm\b"


def amounts(text: str, balance: int, today: date) -> list[int]:
    """Amounts named in the text, in santim, with dates and codes left out."""
    s = normalize(text)
    for (a, b), _ in _dates(s, today):
        s = s[:a] + " " * (b - a) + s[b:]
    s = re.sub(rf"{START}bc-?\d+{END}", " ", s)
    s = re.sub(r"\b\d{9,}\b", " ", s)  # phone and account numbers
    found = []
    for m in re.finditer(rf"(?<![\w.])(\d{{1,3}}(?:,\d{{3}})+|\d+)(\.\d{{1,2}})?\s?({_THOUSAND})?(?!\s?{_DAYS})(?!\d|st\b|nd\b|rd\b|th\b|%)", s):
        value = int(m[1].replace(",", "")) * 100 + int((m[2] or ".0")[1:].ljust(2, "0"))
        found.append((m.start(), value * (1000 if m[3] else 1)))
    for m in re.finditer(rf"(?<!\w)({_NUM_WORD}) ?{_THOUSAND}", s):
        found.append((m.start(), _NUMBERS[m[1]] * 1000_00))
    if m := re.search(_HALF, s):
        found.append((m.start(), half(balance)))
    elif m := re.search(_ALL, s):
        found.append((m.start(), balance))
    return [v for _, v in sorted(found)]


def half(balance: int) -> int:
    """Half, rounded up to a whole birr when the balance allows it."""
    return min(balance, -(-balance // 200) * 100)


def resolve_amount(text: str, balance: int, today: date) -> int | None:
    """The one amount these words mean, or None if there is none or several."""
    found = set(amounts(text, balance, today))
    return found.pop() if len(found) == 1 else None


@dataclass
class Part:
    amount: int
    due: date


def split_parts(text: str, balance: int, today: date) -> list[Part] | None:
    """'half now, rest next week' -> two parts that add up to the balance, or None."""
    s = normalize(text)
    dates = _dates(s, today)
    if len(dates) < 2:
        # "half now and the rest later": no date for the rest, so ask.
        return None
    # Each date closes a clause; the amount is looked for inside it.
    parts, start, left = [], 0, balance
    for n, ((_, end), due) in enumerate(dates):
        stop = dates[n + 1][0][0] if n + 1 < len(dates) else len(s)
        clause = s[start:end]
        named = amounts(clause, balance, today) or (amounts(s[end:stop], balance, today)[:1] if n == 0 else [])
        last = n == len(dates) - 1
        if re.search(_REST, clause) or (last and not named):
            amount = left
        elif len(set(named)) == 1:
            amount = named[0]
        else:
            return None
        parts.append(Part(amount, due))
        left -= amount
        start = end
    ok = left == 0 and all(p.amount > 0 for p in parts) and all(a.due < b.due for a, b in zip(parts, parts[1:]))
    return parts if ok else None


# ── Deterministic reply reading: the fake model, and the STOP check ─────────

INTENTS = ("promise", "plan_request", "says_paid", "dispute", "question", "stop", "other")


def is_stop(text: str) -> bool:
    """Checked in code before any model sees the message."""
    s = normalize(text).strip(" .!")
    return bool(re.fullmatch(r"stop|unsubscribe|አቁም|አቁሙ|akum|akumu|stop (?:it|messaging me|sending(?: me)? messages?)", s)
                or re.search(r"(?:stop|don'?t) (?:messag|text|contact|send)\w*(?: me)?|መልእክት አትላኩ|አትላኩልኝ|mel[ie]kt atilaku|atilakuli?gn", s))


def is_start(text: str) -> bool:
    return normalize(text).strip(" .!") in ("start", "ጀምር", "jemir")


_DISPUTE = r"never (?:received|got|ordered)|not (?:received|delivered|mine|correct|right|what)|did ?n[o']t (?:receive|get|order)|wrong|damaged|broken|spoiled|expired|missing|incorrect|dispute|አልደረሰ|አልተቀበል|ስህተት|ተበላሽ|የተበላሸ|አይደለም|አልደረሰን|aldere[s]+e|algebagni?m|aydelem|ayidelem|sih?tet|sihtet|tebelash"
_PAID = r"\b(?:i|we)(?:'ve| have)? ?(?:already )?(?:paid|sent|transfer+ed|deposited)\b|already paid|payment (?:is )?(?:sent|done)|ከፍያለሁ|ከፍለናል|ከፈልኩ|ልኬያለሁ|አስገብቻለሁ|\bkef(?:i|e)?y?al+ehu\b|\bkefilenal\b|\bkefelku\b|\bla[kq]i?yal+ehu\b|\bli?k(?:e|i)yal+ehu\b|\bk?asgebi?chal+ehu\b"
_SPLIT = r"install?ment|in (?:two|three|\d) (?:parts|payments)|split|little by little|በክፍ|ከፋፍ|bekifi?ya|kefafi"
_TIME = r"more time|extra time|extend|extension|can'?t pay|cannot pay|no money|give me (?:some )?time|ጊዜ ስጡ|ተጨማሪ ጊዜ|ገንዘብ የለ|gize sit|tinish gize|genzeb yele"
_PAY = r"\bpay\b|\bsend\b|\btransfer\b|\bsettle\b|\bdeposit\b|እከፍላለ|እከፍል|እንከፍል|እልካለ|አስገባለ|\b[ei]?kef[ie]?l\w*|\blakalehu\b|\bilk\w*alehu\b"
_QUESTION = r"\?|፧|how much|how (?:do|can) i|what is|which invoice|send me the (?:link|invoice)|ስንት|የትኛው|እንዴት|\bsint\b|\byet(?:i)?gnaw\b|\bendet\b"


def read_reply(text: str, balance: int, today: date) -> dict:
    """Rule-based reading of a reply. Stands in for Gemini in fake mode."""
    s = normalize(text)
    lang = language_of(text)
    out: dict = {"intent": "other", "language": lang}
    dates = _dates(s, today)
    if is_stop(text):
        out["intent"] = "stop"
    elif re.search(_DISPUTE, s):
        out["intent"] = "dispute"
    elif re.search(_PAID, s):
        out["intent"] = "says_paid"
    elif re.search(_SPLIT, s) or len(dates) > 1 or (re.search(_HALF, s) and re.search(_REST, s)):
        out["intent"] = "plan_request"
        out["parts"] = split_parts(text, balance, today)
    elif re.search(_TIME, s) and not dates:
        out["intent"] = "plan_request"
        out["parts"] = None
    elif dates and "?" not in s and (re.search(_PAY, s) or len(s.split()) <= 4 or amounts(text, balance, today)):
        out["intent"] = "promise"
        out["date"] = resolve_date(text, today)
        out["amount"] = resolve_amount(text, balance, today) or (balance if not amounts(text, balance, today) else None)
    elif re.search(_QUESTION, s):
        out["intent"] = "question"
    return out
