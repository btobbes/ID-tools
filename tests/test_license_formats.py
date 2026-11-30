"""Tests for idv.license_formats.

Every name, date and number here is made up. Expected numbers are derived by
hand from the documented algorithms (Morse / De Smet tables), with the
arithmetic in comments.
"""

from datetime import date

import pytest

from idv.license_formats import STATE_PATTERNS, check_license_number, normalise_number, soundex

US_STATES_AND_DC = set(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH "
    "NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)


def checks_by_name(result):
    return {c.name: c for c in result.encoded_checks}


# --------------------------------------------------------------------------- coverage


def test_all_states_and_dc_covered_and_regexes_compile():
    assert US_STATES_AND_DC <= set(STATE_PATTERNS)
    assert len(US_STATES_AND_DC) == 51
    import re

    for state, patterns in STATE_PATTERNS.items():
        assert patterns, state
        for rx, desc in patterns:
            re.compile(rx)
            assert desc


# --------------------------------------------------------------------------- shapes


@pytest.mark.parametrize(
    "state, good, bad",
    [
        ("CA", "A1234567", "A123456"),  # 1 letter + 7 digits
        ("CA", "B7654321", "12345678"),
        ("NY", "123456789", "12345678A"),  # 9 digits
        ("TX", "12345678", "123456"),  # 8 digits (7 also accepted)
        ("FL", "B653835884237", "B65383588423"),  # letter + 12 digits; letter + 11 fails
        ("IL", "O23691392660", "O2369139266"),  # letter + 11 digits; letter + 10 fails
        ("WI", "P4009407000512", "P400940700051"),  # letter + 13 digits
        ("PA", "12345678", "1234567"),  # 8 digits
        ("ID", "AB123456C", "AB1234567"),  # 2 letters + 6 digits + 1 letter
        ("IA", "123AB4567", "12AB34567"),  # 3 digits + 2 letters + 4 digits
        ("NJ", "K12340477453804", "K1234047745380"),  # letter + 14 digits
        ("MD", "MD12345678900", "MD1234567890"),  # MD ID: MD + 11
        ("VT", "1234567A", "1234567B"),  # 8 digits or 7 digits + A
    ],
)
def test_shape_pass_and_fail(state, good, bad):
    ok = check_license_number(state, good)
    assert ok.known_state and ok.shape_ok is True and ok.matched_pattern
    ko = check_license_number(state, bad)
    assert ko.known_state and ko.shape_ok is False and ko.matched_pattern is None
    assert any("does not match" in n for n in ko.notes)


def test_washington_old_and_new_formats():
    new = check_license_number("WA", "WDLAB12C34DE")
    assert new.shape_ok and new.matched_pattern.startswith("WDL")
    assert new.encoded_checks == ()
    legacy = check_license_number("WA", "SAMPLJQ168DZ")
    assert legacy.shape_ok and legacy.matched_pattern.startswith("legacy")
    padded = check_license_number("WA", "LEE**JQ168DZ")  # asterisks are stripped
    assert padded.number == "LEEJQ168DZ" and padded.shape_ok
    assert check_license_number("WA", "12345").shape_ok is False


def test_normalisation_of_spaces_hyphens_case():
    assert normalise_number(" a123-45 67 ") == "A1234567"
    r = check_license_number("ca", "a123 45-67")
    assert r.state == "CA" and r.number == "A1234567" and r.shape_ok
    r = check_license_number("NY", "123 456 789")
    assert r.number == "123456789" and r.shape_ok


def test_unknown_state():
    for st in ("ZZ", "VI", ""):
        r = check_license_number(st, "A1234567")
        assert r.known_state is False
        assert r.shape_ok is None
        assert r.matched_pattern is None
        assert r.encoded_checks == ()
        assert r.notes


def test_single_source_pattern_is_flagged():
    r = check_license_number("DC", "12345678")  # 8 digits: StarPoint only
    assert r.shape_ok and "single source" in r.matched_pattern
    assert any("only one source" in n for n in r.notes)
    pr = check_license_number("PR", "123456789")
    assert pr.shape_ok and any("single source" in n for n in pr.notes)


# --------------------------------------------------------------------------- Soundex


@pytest.mark.parametrize(
    "name, code",
    [
        ("Ashcraft", "A261"),  # H between S and C: C not coded (NARA)
        ("Tymczak", "T522"),  # vowel between C and Z: both coded (NARA)
        ("Pfister", "P236"),  # F has P's code: suppressed
        ("Jackson", "J250"),
        ("Lee", "L000"),
        ("Gutierrez", "G362"),
        ("O'Brien", "O165"),  # non-letters dropped
    ],
)
def test_soundex_reference_values(name, code):
    assert soundex(name) == code


# --------------------------------------------------------------------------- Florida

# Made-up: Thomas Quill Brandywine, male, born 23 Nov 1988.
# Soundex BRANDYWINE: B; R=6; A resets; N=5; D=3; Y resets; W skipped; I; N=5 -> B653(5) -> B653
# FFF: "Thomas" is in the name table = 820; middle initial Q = 15 -> 835
# YY = 88
# DDD (FL/WI): (month-1)*40 + day = 10*40 + 23 = 423 (male, no +500)
# Layout SSSS-FFF-YY-DDD-N; N is not encoded, use 7.
FL_NUMBER = "B653-835-88-423-7"
FL_PERSON = dict(last_name="Brandywine", first_name="Thomas", middle_name="Quill", date_of_birth=date(1988, 11, 23), sex="M")


def test_florida_encoded_pass():
    r = check_license_number("FL", FL_NUMBER, **FL_PERSON, issue_date=date(2022, 5, 1))
    assert r.number == "B653835884237" and r.shape_ok
    c = checks_by_name(r)
    assert c["soundex_surname"].expected == "B653" and c["soundex_surname"].ok
    assert c["first_middle_code"].expected == "835" and c["first_middle_code"].ok
    assert c["birth_year"].ok and c["birth_month_day_sex"].expected == "423" and c["birth_month_day_sex"].ok
    assert all(x.ok for x in r.encoded_checks)


def test_florida_wrong_surname_flips_soundex_with_note():
    r = check_license_number("FL", FL_NUMBER, **(FL_PERSON | {"last_name": "Smith"}))
    c = checks_by_name(r)
    assert c["soundex_surname"].expected == "S530" and c["soundex_surname"].ok is False
    assert c["birth_year"].ok  # the rest still agree
    assert any("31 July 2024" in n for n in r.notes)


def test_florida_female_offset_and_wrong_sex():
    # Same person recorded as female: DDD would be 423 + 500 = 923, so 423 fails.
    r = check_license_number("FL", FL_NUMBER, **(FL_PERSON | {"sex": "F"}))
    c = checks_by_name(r)
    assert c["birth_month_day_sex"].expected == "923" and c["birth_month_day_sex"].ok is False


def test_florida_stands_down_after_randomisation():
    r = check_license_number("FL", FL_NUMBER, **(FL_PERSON | {"last_name": "Smith"}), issue_date=date(2024, 9, 1))
    assert r.encoded_checks and all(c.ok is None for c in r.encoded_checks)
    assert any("stand down" in n for n in r.notes)


def test_missing_inputs_give_none():
    r = check_license_number("FL", FL_NUMBER)
    c = checks_by_name(r)
    assert c["soundex_surname"].ok is None and c["soundex_surname"].expected is None
    assert c["birth_year"].ok is None and c["birth_month_day_sex"].ok is None
    assert c["soundex_valid"].ok is True  # needs no input
    assert c["date_code_valid"].ok is True


# --------------------------------------------------------------------------- Illinois

# Made-up: Wanda Mae Ostrowski, female, born 29 Feb 1992.
# Soundex OSTROWSKI: O; S=2; T=3; R=6 -> O236
# FFF: "Wanda" = 900; middle initial M = 13 -> 913
# DDD (IL): (month-1)*31 + day + 600 (female) = 1*31 + 29 + 600 = 660
# Layout SSSS-FFFY-YDDD with YY = 92 split across the dash.
IL_NUMBER = "O236-9139-2660"
IL_PERSON = dict(last_name="Ostrowski", first_name="Wanda", middle_name="Mae", date_of_birth=date(1992, 2, 29), sex="F")


def test_illinois_encoded_pass_and_wrong_surname():
    r = check_license_number("IL", IL_NUMBER, **IL_PERSON)
    assert r.number == "O23691392660" and r.shape_ok
    c = checks_by_name(r)
    assert c["soundex_surname"].expected == "O236"
    assert c["first_middle_code"].expected == "913"
    assert c["birth_month_day_sex"].expected == "660"
    assert all(x.ok for x in r.encoded_checks)

    bad = checks_by_name(check_license_number("IL", IL_NUMBER, **(IL_PERSON | {"last_name": "Ostler"})))
    assert bad["soundex_surname"].expected == "O234"  # O; S=2; T=3; L=4
    assert bad["soundex_surname"].ok is False


def test_illinois_unknown_sex_accepts_either():
    r = check_license_number("IL", IL_NUMBER, **(IL_PERSON | {"sex": None}))
    c = checks_by_name(r)
    # male would be 1*31 + 29 = 060, female 660
    assert c["birth_month_day_sex"].expected == "060 or 660" and c["birth_month_day_sex"].ok


# --------------------------------------------------------------------------- Wisconsin

# Made-up: Xavier Pell, no middle name, male, born 5 Jan 1970.
# Soundex PELL: P; E resets; L=4; second L same code -> P4 -> P400
# FFF: "Xavier" not in the name table -> initial X = 940; no middle name = 0 -> 940
# DDD (FL/WI): 0*40 + 5 = 005
# Layout SSSS-FFFY-YDDD-NN with YY = 70; NN not encoded, use 12.
WI_NUMBER = "P400-9407-0005-12"
WI_PERSON = dict(last_name="Pell", first_name="Xavier", middle_name="", date_of_birth=date(1970, 1, 5), sex="M")


def test_wisconsin_encoded_pass_and_wrong_surname():
    r = check_license_number("WI", WI_NUMBER, **WI_PERSON)
    assert r.number == "P4009407000512" and r.shape_ok
    c = checks_by_name(r)
    assert c["soundex_surname"].expected == "P400"
    assert c["first_middle_code"].expected == "940"
    assert c["birth_month_day_sex"].expected == "005"
    assert all(x.ok for x in r.encoded_checks)

    bad = check_license_number("WI", WI_NUMBER, **(WI_PERSON | {"last_name": "Bell"}))
    assert checks_by_name(bad)["soundex_surname"].ok is False  # B400 vs P400
    assert any("Review flag" in n for n in bad.notes)


def test_middle_name_unknown_checks_first_name_part_only():
    r = check_license_number("FL", FL_NUMBER, **(FL_PERSON | {"middle_name": None}))
    c = checks_by_name(r)
    # 835 - (835 mod 20 = 15) = 820 = "Thomas"
    assert c["first_name_code"].actual == "820" and c["first_name_code"].ok


# --------------------------------------------------------------------------- Michigan / Minnesota

# Made-up: Robert Allen Testerman, born 4 July (year not encoded).
# T236; "robert" table code 745; "allen" longest prefix "all" = 051; 0704 = 528 (dltables.js).
MI_NUMBER = "T236 745 051 528"


def test_michigan_encoded_pass():
    r = check_license_number("MI", MI_NUMBER, last_name="Testerman", first_name="Robert", middle_name="Allen", date_of_birth=date(1975, 7, 4))
    c = checks_by_name(r)
    assert (c["first_name_code"].expected, c["middle_name_code"].expected, c["birth_month_day"].expected) == ("745", "051", "528")
    assert all(x.ok for x in r.encoded_checks)


def test_michigan_900_series_not_evaluated():
    r = check_license_number("MI", "A900000123456", last_name="Testerman")
    assert r.shape_ok
    assert all(c.ok is None for c in r.encoded_checks)
    assert any("900-series" in n for n in r.notes)


def test_minnesota_mismatch_stands_down_after_2004():
    kwargs = dict(last_name="Smith", first_name="Robert", middle_name="Allen", date_of_birth=date(1975, 7, 4))
    old = check_license_number("MN", MI_NUMBER, **kwargs)
    assert checks_by_name(old)["soundex_surname"].ok is False
    assert any("2004" in n for n in old.notes)
    new = check_license_number("MN", MI_NUMBER, **kwargs, issue_date=date(2015, 1, 1))
    c = checks_by_name(new)
    assert c["soundex_surname"].ok is None  # stood down
    assert c["first_name_code"].ok is True  # passing checks kept


# --------------------------------------------------------------------------- other encoded states


def test_new_jersey():
    # Made-up Anna M. Kestrel, female, March 1980, blue eyes:
    # K + 4 unknown digits (1234) + ANNA 047 + M 74 + month 03+50 = 53 + 80 + eye 4
    r = check_license_number("NJ", "K1234-04774-53804", last_name="Kestrel", first_name="Anna", middle_name="M", date_of_birth=date(1980, 3, 2), sex="F")
    assert r.shape_ok and all(c.ok for c in r.encoded_checks)
    r2 = check_license_number("NJ", "K12340477453804", last_name="Kestrel", first_name="Anna", middle_name="M", date_of_birth=date(1980, 3, 2), sex="M")
    assert checks_by_name(r2)["birth_month_sex"].ok is False  # male would be 03


def test_washington_legacy_encoding():
    # Made-up Jane Q Sample, 9 March 1984 (worked example in the research notes):
    # SAMPL J Q, 100-84 = 16, March = D, day 9 = Z; check = (2-1+4-7+3-1+8-1+6-4+9) mod 10 = 8
    r = check_license_number("WA", "SAMPLJQ168DZ", last_name="Sample", first_name="Jane", middle_name="Q", date_of_birth=date(1984, 3, 9))
    assert all(c.ok for c in r.encoded_checks)
    bad = check_license_number("WA", "SAMPLJQ158DZ")  # changed year digit, check digit now wrong
    assert checks_by_name(bad)["check_digit"].ok is False


def test_new_hampshire_legacy():
    # Made-up Eli Tannen, 4 July 1985: 07 + T,N + E + 85 + 04 + duplicate digit 1
    r = check_license_number("NH", "07TNE85041", last_name="Tannen", first_name="Eli", date_of_birth=date(1985, 7, 4))
    assert r.shape_ok and all(c.ok for c in r.encoded_checks)


def test_montana_current_three_letter_shape_is_accepted():
    result = check_license_number("MT", "AAB0000000000")
    assert result.shape_ok is True
    assert "3 letters + 10 digits" in result.matched_pattern
    assert result.encoded_checks == ()
