from datetime import date

from veriq.mrz import MRZResult
from veriq.services.doc_checks import document_fingerprint, mrz_logic_checks, pinfl_checks

TODAY = date(2026, 12, 2)


def mrz(**kw) -> MRZResult:
    base = dict(
        format="TD3", document_type="P", issuing_country="UZB", surname="TOSHMATOV", given_names="ALISHER",
        document_number="AA1234567", nationality="UZB", birth_date=date(1995, 7, 15), sex="M",
        expiry_date=date(2030, 1, 1), personal_number="31507951234567", raw=[], checks={"all": True},
    )
    base.update(kw)
    return MRZResult(**base)


def test_pinfl_matches():
    assert pinfl_checks(mrz()) == []


def test_pinfl_female_2000s():
    assert pinfl_checks(mrz(personal_number="60103051234567", birth_date=date(2005, 3, 1), sex="F")) == []


def test_pinfl_birth_mismatch():
    assert pinfl_checks(mrz(birth_date=date(1995, 7, 16))) == ["pinfl_birth_date_mismatch"]


def test_pinfl_century_mismatch():
    # digit 5 = born in the 2000s, but the MRZ says 1995
    assert pinfl_checks(mrz(personal_number="51507951234567")) == ["pinfl_birth_date_mismatch"]


def test_pinfl_sex_mismatch():
    assert pinfl_checks(mrz(sex="F")) == ["pinfl_sex_mismatch"]


def test_pinfl_invalid_century():
    assert pinfl_checks(mrz(personal_number="91507951234567")) == ["pinfl_invalid"]


def test_pinfl_invalid_date():
    assert pinfl_checks(mrz(personal_number="33213951234567")) == ["pinfl_invalid"]


def test_pinfl_skipped_for_other_countries():
    assert pinfl_checks(mrz(issuing_country="KAZ", personal_number="91507951234567")) == []


def test_pinfl_skipped_when_missing():
    assert pinfl_checks(mrz(personal_number="")) == []


def test_logic_ok():
    assert mrz_logic_checks(mrz(), TODAY) == []


def test_logic_future_birth():
    assert "birth_date_in_future" in mrz_logic_checks(mrz(birth_date=date(2027, 1, 1)), TODAY)


def test_logic_implausible_age_and_expiry():
    r = mrz_logic_checks(mrz(birth_date=date(1890, 1, 1), expiry_date=date(2060, 1, 1)), TODAY)
    assert "birth_date_implausible" in r and "expiry_implausible" in r


def test_uz_document_number_format():
    assert "document_number_format" not in mrz_logic_checks(mrz(document_number="AD1234567"), TODAY)
    assert "document_number_format" in mrz_logic_checks(mrz(document_number="A12345678"), TODAY)
    # other countries have their own formats: not checked
    assert "document_number_format" not in mrz_logic_checks(mrz(issuing_country="DEU", document_number="C01X00T47"), TODAY)


def test_fingerprint_stable_and_keyed():
    k1, k2 = b"k" * 32, b"j" * 32
    assert document_fingerprint(mrz(), k1) == document_fingerprint(mrz(surname="OTHER"), k1)
    assert len(document_fingerprint(mrz(), k1)) == 64
    assert document_fingerprint(mrz(), k1) != document_fingerprint(mrz(), k2)
    assert document_fingerprint(mrz(document_number=""), k1) is None


def test_country_not_accepted_flagged():
    """Audit V11: the country code has no check digit; changing UZB skipped every UZ check."""
    from veriq.services.doc_checks import country_checks
    m = mrz(issuing_country="KAZ", nationality="KAZ")
    assert country_checks(m, ["UZB"], "passport") == ["country_not_accepted"]
    assert country_checks(mrz(), ["UZB"], "passport") == []
    assert country_checks(m, None, "passport") == []  # no list configured: any country


def test_id_card_nationality_must_match_issuer():
    from veriq.services.doc_checks import country_checks
    assert country_checks(mrz(nationality="RUS"), None, "id_card") == ["nationality_mismatch"]
    assert country_checks(mrz(nationality="RUS"), None, "residence_permit") == []
