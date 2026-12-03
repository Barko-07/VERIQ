"""ICAO Doc 9303 machine-readable zone (MRZ) parser.

Supports TD1 (ID cards, 3x30), TD2 (2x36) and TD3 (passports, 2x44).
Pure, deterministic code: no ML. Every field that has a check digit is verified.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

_WEIGHTS = (7, 3, 1)
_SHAPES = {(3, 30): "TD1", (2, 36): "TD2", (2, 44): "TD3"}
_MRZ_CHARS = re.compile(r"^[A-Z0-9<]+$")


class MRZError(ValueError):
    pass


def _char_value(c: str) -> int:
    if c.isdigit():
        return int(c)
    if "A" <= c <= "Z":
        return ord(c) - ord("A") + 10
    if c == "<":
        return 0
    raise MRZError(f"invalid MRZ character: {c!r}")


def check_digit(data: str) -> int:
    return sum(_char_value(c) * _WEIGHTS[i % 3] for i, c in enumerate(data)) % 10


def _verify(data: str, digit: str) -> bool:
    return digit.isdigit() and check_digit(data) == int(digit)


def _clean(s: str) -> str:
    return s.replace("<", " ").strip()


def _names(name_field: str) -> tuple[str, str]:
    surname, _, given = name_field.partition("<<")
    return _clean(surname), " ".join(_clean(given).split())


def _date(yymmdd: str, *, kind: str, today: date | None = None) -> date | None:
    if not yymmdd.isdigit():
        return None
    today = today or date.today()
    yy, mm, dd = int(yymmdd[:2]), int(yymmdd[2:4]), int(yymmdd[4:])
    if kind == "birth":
        # Nobody verifying today was born in the future.
        year = 2000 + yy if 2000 + yy <= today.year else 1900 + yy
    else:
        # Expiry dates are at most ~50 years after today in practice.
        year = 2000 + yy if 2000 + yy <= today.year + 50 else 1900 + yy
    try:
        return date(year, mm, dd)
    except ValueError:
        return None


@dataclass
class MRZResult:
    format: str
    document_type: str
    issuing_country: str
    surname: str
    given_names: str
    document_number: str
    nationality: str
    birth_date: date | None
    sex: str
    expiry_date: date | None
    personal_number: str
    raw: list[str]
    checks: dict[str, bool] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return bool(self.checks) and all(self.checks.values())

    def to_dict(self) -> dict:
        return {
            "format": self.format,
            "document_type": self.document_type,
            "issuing_country": self.issuing_country,
            "surname": self.surname,
            "given_names": self.given_names,
            "document_number": self.document_number,
            "nationality": self.nationality,
            "birth_date": self.birth_date.isoformat() if self.birth_date else None,
            "sex": self.sex,
            "expiry_date": self.expiry_date.isoformat() if self.expiry_date else None,
            "personal_number": self.personal_number,
            "checks": self.checks,
            "valid": self.valid,
        }


def _sex(c: str) -> str:
    return c if c in ("M", "F") else "X"


def _parse_td1(l1: str, l2: str, l3: str) -> MRZResult:
    doc_num, doc_cd, opt1 = l1[5:14], l1[14], l1[15:30]
    overflow = opt1.split("<", 1)[0] if doc_cd == "<" else ""
    if overflow:
        # Long document number: overflow in optional data, terminated by its check digit.
        doc_num_full, doc_cd = doc_num + overflow[:-1], overflow[-1]
        opt1_rest = opt1[len(overflow):]
    else:
        doc_num_full, opt1_rest = doc_num, opt1
    surname, given = _names(l3)
    checks = {
        "document_number": _verify(doc_num_full, doc_cd),
        "birth_date": _verify(l2[0:6], l2[6]),
        "expiry_date": _verify(l2[8:14], l2[14]),
        "composite": _verify(l1[5:30] + l2[0:7] + l2[8:15] + l2[18:29], l2[29]),
    }
    return MRZResult(
        format="TD1",
        document_type=_clean(l1[0:2]),
        issuing_country=_clean(l1[2:5]),
        surname=surname,
        given_names=given,
        document_number=_clean(doc_num_full),
        nationality=_clean(l2[15:18]),
        birth_date=_date(l2[0:6], kind="birth"),
        sex=_sex(l2[7]),
        expiry_date=_date(l2[8:14], kind="expiry"),
        # e.g. Uzbek ID cards carry the 14-digit PINFL here
        personal_number=_clean(opt1_rest) or _clean(l2[18:29]),
        raw=[l1, l2, l3],
        checks=checks,
    )


def _parse_td2_td3(l1: str, l2: str, fmt: str) -> MRZResult:
    n = len(l2)
    surname, given = _names(l1[5:])
    checks = {
        "document_number": _verify(l2[0:9], l2[9]),
        "birth_date": _verify(l2[13:19], l2[19]),
        "expiry_date": _verify(l2[21:27], l2[27]),
    }
    if fmt == "TD3":
        personal = l2[28:42]
        # Personal number check digit may be '<' when the field is empty.
        checks["personal_number"] = (
            _verify(personal, l2[42]) if personal.strip("<") or l2[42] != "<" else True
        )
        checks["composite"] = _verify(l2[0:10] + l2[13:20] + l2[21:43], l2[43])
    else:
        personal = l2[28:35]
        checks["composite"] = _verify(l2[0:10] + l2[13:20] + l2[21:35], l2[n - 1])
    return MRZResult(
        format=fmt,
        document_type=_clean(l1[0:2]),
        issuing_country=_clean(l1[2:5]),
        surname=surname,
        given_names=given,
        document_number=_clean(l2[0:9]),
        nationality=_clean(l2[10:13]),
        birth_date=_date(l2[13:19], kind="birth"),
        sex=_sex(l2[20]),
        expiry_date=_date(l2[21:27], kind="expiry"),
        personal_number=_clean(personal),
        raw=[l1, l2],
        checks=checks,
    )


def parse_mrz(lines: list[str]) -> MRZResult:
    lines = [ln.strip() for ln in lines]
    fmt = _SHAPES.get((len(lines), len(lines[0]) if lines else 0))
    if not fmt or any(len(ln) != len(lines[0]) for ln in lines):
        raise MRZError("lines do not match a TD1/TD2/TD3 MRZ shape")
    if not all(_MRZ_CHARS.match(ln) for ln in lines):
        raise MRZError("MRZ contains invalid characters")
    if fmt == "TD1":
        return _parse_td1(*lines)
    return _parse_td2_td3(lines[0], lines[1], fmt)


# --- Extraction from OCR output -------------------------------------------

_OCR_FIXES = str.maketrans({"«": "<<", "‹": "<", "(": "<", "{": "<", "[": "<", ">": "<", "»": "<<"})


def _normalise(line: str) -> str:
    s = line.upper().translate(_OCR_FIXES)
    return re.sub(r"\s+", "", s)


# Field masks (ICAO 9303): A = letters/filler, N = digits/filler, X = alphanumeric, n = name field.
_MASKS = {
    "TD3": ["AAAAA" + "n" * 39, "X" * 9 + "N" + "AAA" + "N" * 7 + "A" + "N" * 7 + "X" * 14 + "NN"],
    "TD2": ["AAAAA" + "n" * 31, "X" * 9 + "N" + "AAA" + "N" * 7 + "A" + "N" * 7 + "X" * 7 + "N"],
    "TD1": ["AAAAA" + "X" * 9 + "N" + "X" * 15, "N" * 7 + "A" + "N" * 7 + "AAA" + "X" * 11 + "N", "n" * 30],
}
_TO_ALPHA = str.maketrans("01245678", "OIZASGTB")
_TO_DIGIT = str.maketrans("OQDIZSBGTA", "0001258674")
_AMBIGUOUS = {"0": "O", "O": "0", "1": "I", "I": "1", "8": "B", "B": "8", "5": "S", "S": "5", "2": "Z", "Z": "2"}


def _repair_name(s: str) -> str:
    """OCR often reads a '<' as 'K'. Repair filler without touching real names ending in K."""
    # A name field never starts with filler: fragments joined in the wrong order.
    lead = len(s) - len(s.lstrip("<"))
    if 0 < lead < len(s):
        s = s[lead:] + "<" * lead
    m = re.search(r"[K<]*$", s)
    start = m.start()
    while start < len(s) and s[start] == "K":
        start += 1
    tail = s[start:]
    if tail.count("<") >= 2 and "K" in tail:
        s = s[:start] + tail.replace("K", "<")
        if start > 0 and s[start - 1] == "K":  # "MARIAK<KK<<" -> the K before the filler was a '<' too
            s = s[: start - 1] + "<" + s[start:]
    # Two or more K's right before the filler are misread chevrons (no name ends in "KK").
    s = re.sub(r"K{2,}(?=<+$)", lambda m: "<" * len(m.group(0)), s)
    if "<<" not in s.rstrip("<")[1:]:  # ICAO requires "<<" between surname and given names
        fixed = re.sub(r"(?<=[A-Z])K<(?=[A-Z])", "<<", s, count=1)
        if fixed == s:  # both chevrons misread: "KOWALSKAKKSAKURA"
            fixed = re.sub(r"(?<=[A-Z])KK(?=[A-Z])", "<<", s, count=1)
        s = fixed
    return s


def _fix_with_check(field: str, digit: str) -> str:
    """Resolve O/0, I/1, B/8, S/5, Z/2 confusion in an alphanumeric field using its check digit."""
    if not digit.isdigit() or check_digit(field) == int(digit):
        return field
    pos = [i for i, c in enumerate(field) if c in _AMBIGUOUS][:8]
    for mask in range(1, 1 << len(pos)):
        cand = list(field)
        for bit, i in enumerate(pos):
            if mask >> bit & 1:
                cand[i] = _AMBIGUOUS[cand[i]]
        cand = "".join(cand)
        if check_digit(cand) == int(digit):
            return cand
    return field


def _repair(block: list[str], fmt: str) -> list[str]:
    out = []
    for line, mask in zip(block, _MASKS[fmt], strict=True):
        chars = list(line)
        for i, kind in enumerate(mask):
            if kind in "An":
                chars[i] = chars[i].translate(_TO_ALPHA)
            elif kind == "N":
                chars[i] = chars[i].translate(_TO_DIGIT)
        line = "".join(chars)
        if "n" in mask:
            i = mask.index("n")
            line = line[:i] + _repair_name(line[i:])
        out.append(line)
    # Sex is only ever M, F or '<'; map common OCR look-alikes (E->F, H/N->M).
    sex_line, sex_pos = (1, 20) if fmt in ("TD2", "TD3") else (1, 7)
    sl = out[sex_line]
    out[sex_line] = sl[:sex_pos] + {"E": "F", "H": "M", "N": "M"}.get(sl[sex_pos], sl[sex_pos]) + sl[sex_pos + 1 :]
    if fmt in ("TD2", "TD3"):
        l2 = out[1]
        l2 = _fix_with_check(l2[0:9], l2[9]) + l2[9:]
        if fmt == "TD3":
            l2 = l2[:28] + _fix_with_check(l2[28:42], l2[42]) + l2[42:]
        out[1] = l2
    else:
        l1 = out[0]
        out[0] = l1[:5] + _fix_with_check(l1[5:14], l1[14]) + l1[14:]
    return out


def find_mrz(ocr_lines: list[str]) -> list[str] | None:
    """Find the MRZ block in a list of OCR text lines (top to bottom).

    Returns the cleaned lines, or None. Prefers a block whose checks pass.
    """
    cand = [_normalise(ln) for ln in ocr_lines]
    # A single MRZ line may legitimately have no '<' (e.g. a full 14-digit PINFL),
    # so only require filler somewhere in the block, not on every line.
    cand = [c for c in cand if len(c) >= 12 and _MRZ_CHARS.match(c)]
    best: list[str] | None = None
    for block in _candidate_blocks(cand):
        try:
            res = parse_mrz(block)
        except MRZError:
            continue
        if res.valid:
            return block
        best = best or block
    return best


def _candidate_blocks(cand: list[str]):
    """Yield repaired and raw MRZ blocks from consecutive OCR lines.

    Upside-down photos: lines can come bottom-to-top, so the reversed order is tried too.
    """
    for (rows, width), fmt in sorted(_SHAPES.items(), key=lambda kv: -kv[0][1]):
        for order in (cand, cand[::-1]):
            # Short lines are accepted only if they contain filler: on sharp images the detector
            # often drops the trailing run of '<' (padding it back is safe; check digits catch the rest).
            usable = [c for c in order if width - 2 <= len(c) <= width + 2 or (len(c) < width - 2 and "<" in c)]
            for i in range(len(usable) - rows + 1):
                window = usable[i : i + rows]
                # At least one line must have this format's natural width, otherwise shorter
                # ID-card lines get padded into a bogus passport.
                if not any(width - 2 <= len(c) <= width + 2 for c in window):
                    continue
                raw = [c[:width].ljust(width, "<") for c in window]
                if any("<" in ln for ln in raw):
                    yield _repair(raw, fmt)
                    yield raw
