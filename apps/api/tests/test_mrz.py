"""MRZ parser tests. Specimens are the official ICAO Doc 9303 examples."""

from datetime import date

import pytest

from veriq.mrz import MRZError, check_digit, find_mrz, parse_mrz

TD3 = [
    "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
    "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
]
TD1 = [
    "I<UTOD231458907<<<<<<<<<<<<<<<",
    "7408122F1204159UTO<<<<<<<<<<<6",
    "ERIKSSON<<ANNA<MARIA<<<<<<<<<<",
]
TD2 = [
    "I<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<",
    "D231458907UTO7408122F1204159<<<<<<<6",
]


def test_check_digit_values():
    assert check_digit("L898902C3") == 6
    assert check_digit("740812") == 2
    assert check_digit("120415") == 9
    assert check_digit("<<<<") == 0


def test_td3_passport():
    r = parse_mrz(TD3)
    assert r.format == "TD3"
    assert r.document_type == "P"
    assert r.issuing_country == "UTO"
    assert r.surname == "ERIKSSON"
    assert r.given_names == "ANNA MARIA"
    assert r.document_number == "L898902C3"
    assert r.nationality == "UTO"
    assert r.birth_date == date(1974, 8, 12)
    assert r.sex == "F"
    assert r.expiry_date == date(2012, 4, 15)
    assert r.personal_number == "ZE184226B"
    assert r.valid is True
    assert all(r.checks.values())


def test_td1_id_card():
    r = parse_mrz(TD1)
    assert r.format == "TD1"
    assert r.document_type == "I"
    assert r.document_number == "D23145890"
    assert r.surname == "ERIKSSON"
    assert r.given_names == "ANNA MARIA"
    assert r.birth_date == date(1974, 8, 12)
    assert r.valid is True


def test_td2():
    r = parse_mrz(TD2)
    assert r.format == "TD2"
    assert r.document_number == "D23145890"
    assert r.valid is True


def test_tampered_birth_date_fails_check():
    bad = [TD3[0], TD3[1].replace("7408122", "7508122")]
    r = parse_mrz(bad)
    assert r.checks["birth_date"] is False
    assert r.valid is False


def test_td1_long_document_number_overflow():
    # Doc number longer than 9 chars: check digit position holds '<',
    # overflow digits + check digit live in optional data 1.
    full = "D23145890AB1"
    cd = check_digit(full)
    line1 = f"I<UTOD23145890<AB1{cd}" + "<" * 11
    line2_body = "7408122F1204159UTO<<<<<<<<<<<"
    composite_src = line1[5:30] + line2_body[0:7] + line2_body[8:15] + line2_body[18:29]
    line2 = line2_body[:29] + str(check_digit(composite_src))
    r = parse_mrz([line1, line2, TD1[2]])
    assert r.document_number == full
    assert r.checks["document_number"] is True
    assert r.valid is True


def test_wrong_shape_raises():
    with pytest.raises(MRZError):
        parse_mrz(["HELLO", "WORLD"])


def test_find_mrz_from_noisy_ocr_lines():
    lines = [
        "REPUBLIC OF UTOPIA",
        "PASSPORT",
        "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
        "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
    ]
    found = find_mrz(lines)
    assert found == TD3


def test_find_mrz_normalises_ocr_noise():
    # OCR often returns spaces, lowercase and « instead of <
    lines = [
        "p<utoeriksson<<anna<maria<<<<<<<<<<<<<<<<<<<",
        "L898902C36UTO7408122F1204159ZE184226B «<<<10",
    ]
    assert find_mrz(lines) == TD3


def _uz_passport_lines():
    # Uzbek passports put the 14-digit PINFL in the personal-number field,
    # so line 2 can contain no '<' filler at all.
    num, dob, exp, pn = "AB1234567", "900115", "340115", "31501900123456"
    l2 = num + str(check_digit(num)) + "UZB" + dob + str(check_digit(dob)) + "M" + exp + str(check_digit(exp))
    l2 += pn + str(check_digit(pn))
    l2 += str(check_digit(l2[0:10] + l2[13:20] + l2[21:43]))
    return ["P<UZBTOSHMATOV<<AZIZ".ljust(44, "<"), l2]


def test_find_mrz_when_line_has_no_filler():
    lines = _uz_passport_lines()
    assert "<" not in lines[1]
    found = find_mrz(["O'ZBEKISTON PASSPORT", *lines])
    assert found == lines
    r = parse_mrz(found)
    assert r.valid and r.personal_number == "31501900123456" and r.nationality == "UZB"


# --- OCR robustness (found by bench/mrz_worldwide.py) -----------------------

def test_find_mrz_maps_reversed_chevrons():
    lines = ["I<UTOD231458907<<<<<<<<<<<<<<<", "7408122F1204159UTO<<<<<<<<<<<6", "ERIKSSON<<ANNA<MARIA>>>>>>>>>>"]
    assert find_mrz(lines) == TD1


def test_find_mrz_repairs_letter_digit_confusion_in_country_codes():
    # O read as 0 in the nationality field: no check digit covers it.
    bad = [TD3[0], TD3[1].replace("UTO", "UT0")]
    found = find_mrz(bad)
    assert found == TD3
    assert parse_mrz(found).nationality == "UTO"


def test_find_mrz_repairs_digit_fields():
    # O read for 0 and I for 1 inside dates
    bad = [TD3[0], TD3[1].replace("7408122F1204159", "74O8122FI204159")]
    assert find_mrz(bad) == TD3


def test_find_mrz_repairs_document_number_using_check_digit():
    # document number L898902C3: OCR reads the 0 as O; the check digit tells which is right
    bad = [TD3[0], TD3[1].replace("L898902C3", "L8989O2C3")]
    assert find_mrz(bad) == TD3


def test_find_mrz_repairs_chevron_read_as_k_in_names():
    bad = ["P<UTOERIKSSONK<ANNA<MARIAK<KK<<<<<<<<<<<<<<<", TD3[1]]
    found = find_mrz(bad)
    assert found == TD3


def test_name_repair_keeps_real_k_names():
    lines = ["P<UTOKOK<<ERIK<<<<<<<<<<<<<<<<<<<<<<<<<<<<<<", TD3[1]]
    r = parse_mrz(find_mrz(lines))
    assert r.surname == "KOK" and r.given_names == "ERIK"


def test_find_mrz_handles_upside_down_line_order():
    # On an upside-down photo the OCR returns the lines bottom-to-top.
    assert find_mrz(list(reversed(TD1))) == TD1


def test_td1_filler_check_digit_with_later_optional_data_does_not_crash():
    # Check-digit position is '<' (misread) and optional data starts with '<' but has
    # content later: there is no overflow number. Must parse as invalid, not raise.
    l1 = "I<UTOD23145890<<<<<12345678901"
    r = parse_mrz([l1, TD1[1], TD1[2]])
    assert r.checks["document_number"] is False
    assert r.valid is False


def test_parser_never_crashes_on_random_mrz_shaped_input():
    import random

    rng = random.Random(42)
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789<<<<<<<<"
    for _ in range(20000):
        rows, width = rng.choice([(3, 30), (2, 36), (2, 44)])
        lines = ["".join(rng.choice(alphabet) for _ in range(width)) for _ in range(rows)]
        try:
            parse_mrz(lines)
        except MRZError:
            pass
        assert find_mrz(lines) is None or isinstance(find_mrz(lines), list)


def test_name_repair_run_of_k_before_filler():
    # "<<<<<<" read as "KKKKKK<<<": no real name ends in a run of K's.
    lines = ["P<UTOERIKSSON<<ANNAKKKKKK<<<<<<<<<<<<<<<<<<<", TD3[1]]
    r = parse_mrz(find_mrz(lines))
    assert r.given_names == "ANNA"


def test_name_repair_leading_filler_moved_to_end():
    # OCR fragments joined in the wrong order put the filler before the name.
    l3 = "<<<<<<<<<<ERIKSSON<<ANNA<MARIA"
    found = find_mrz([TD1[0], TD1[1], l3])
    assert found == TD1


def test_repair_sex_e_read_for_f_and_kk_separator():
    l1 = "P<UTOERIKSSONKKANNA<MARIA<<<<<<<<<<<<<<<<<<<"
    l2 = TD3[1].replace("2F120", "2E120")
    r = parse_mrz(find_mrz([l1, l2]))
    assert r.sex == "F" and r.surname == "ERIKSSON" and r.given_names == "ANNA MARIA"


def test_kk_in_real_names_is_kept_when_separator_present():
    l1 = "P<UTOHAKKINEN<<MIKA<<<<<<<<<<<<<<<<<<<<<<<<<"
    r = parse_mrz(find_mrz([l1, TD3[1]]))
    assert r.surname == "HAKKINEN"


def test_find_mrz_does_not_pad_id_card_lines_into_a_passport():
    # Only two of three TD1 lines were read: must not be "found" as a padded TD3 passport.
    found = find_mrz(TD1[:2])
    assert found is None or len(found[0]) == 30


def test_find_mrz_pads_lines_whose_trailing_filler_was_not_detected():
    # Sharp images: the detector often drops the long run of '<' at the end of the name line.
    assert find_mrz(["P<UTOERIKSSON<<ANNA<MARIA", TD3[1]]) == TD3
    assert find_mrz([TD1[0], TD1[1], "ERIKSSON<<ANNA<MARIA"]) == TD1
