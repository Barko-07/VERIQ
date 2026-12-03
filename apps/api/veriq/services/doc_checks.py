"""Document fraud signals computed from the parsed MRZ.

Every reason here routes the session to manual review, never to decline: OCR can misread
a digit, and a reviewer should look before a customer is refused. See docs/ANTI_FRAUD.md.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from datetime import date

from ..mrz import MRZResult

# PINFL (JSHSHIR), the Uzbek 14-digit personal number:
#   digit 1   : century and sex  (1/2 = 1800s, 3/4 = 1900s, 5/6 = 2000s; odd = male, even = female)
#   digits 2-7: birth date DDMMYY
#   digits 8-14: district code, serial number and check digit (not checked here)
_PINFL = re.compile(r"\d{14}")
_CENTURY = {"1": 1800, "2": 1800, "3": 1900, "4": 1900, "5": 2000, "6": 2000}
_UZ_DOCNUM = re.compile(r"^[A-Z]{2}\d{7}$")  # passports (AA..., FA...) and ID cards (AD...)


def _find_pinfl(m: MRZResult) -> str | None:
    hit = _PINFL.search(m.personal_number or "")
    return hit.group(0) if hit else None


def pinfl_checks(m: MRZResult) -> list[str]:
    if m.issuing_country != "UZB":
        return []
    p = _find_pinfl(m)
    if p is None:
        return []  # not every document carries it; nothing to compare
    century = _CENTURY.get(p[0])
    if century is None:
        return ["pinfl_invalid"]
    try:
        born = date(century + int(p[5:7]), int(p[3:5]), int(p[1:3]))
    except ValueError:
        return ["pinfl_invalid"]
    out: list[str] = []
    if m.birth_date and born != m.birth_date:
        out.append("pinfl_birth_date_mismatch")
    sex = "M" if int(p[0]) % 2 else "F"
    if m.sex in ("M", "F") and sex != m.sex:
        out.append("pinfl_sex_mismatch")
    return out


def mrz_logic_checks(m: MRZResult, today: date) -> list[str]:
    out: list[str] = []
    if m.birth_date:
        if m.birth_date > today:
            out.append("birth_date_in_future")
        elif today.year - m.birth_date.year > 120:
            out.append("birth_date_implausible")
    if m.expiry_date and m.expiry_date > date(today.year + 20, today.month, min(today.day, 28)):
        out.append("expiry_implausible")
    if m.issuing_country == "UZB" and m.document_number and not _UZ_DOCNUM.match(m.document_number):
        out.append("document_number_format")
    return out


def country_checks(m: MRZResult, accepted: list[str] | None, declared_type: str | None) -> list[str]:
    """Issuing country and nationality carry no check digit (audit V11): changing UZB to any
    other code used to skip the PINFL and number-format checks. A tenant that serves only some
    countries lists them in its settings (`accepted_countries`); an ID card's holder is a
    citizen of the issuing state, so a different nationality is suspicious."""
    out: list[str] = []
    if accepted and m.issuing_country not in accepted:
        out.append("country_not_accepted")
    if declared_type == "id_card" and m.nationality and m.issuing_country and m.nationality != m.issuing_country:
        out.append("nationality_mismatch")
    return out


def document_fingerprint(m: MRZResult, key: bytes) -> str | None:
    """Keyed hash so one document can be recognised across sessions without storing its number."""
    if not m.issuing_country or not m.document_number:
        return None
    msg = f"{m.issuing_country}|{m.document_number}".encode()
    return hmac.new(key, msg, hashlib.sha256).hexdigest()
