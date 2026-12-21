"""Money is integer santim. Floats never touch it."""

import re

_NUM = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?$|^\d+(?:\.\d{1,2})?$")


def parse_birr(text: str) -> int:
    """'1,234.5' -> 123450. Raises ValueError on anything that isn't a plain amount."""
    s = text.strip()
    if not _NUM.match(s):
        raise ValueError(f"not an amount: {text!r}")
    whole, _, frac = s.replace(",", "").partition(".")
    return int(whole) * 100 + int(frac.ljust(2, "0") or 0)


def fmt(santim: int) -> str:
    """123450 -> '1,234.50'; 500000 -> '5,000'."""
    whole, frac = divmod(santim, 100)
    return f"{whole:,}" + (f".{frac:02d}" if frac else "")
