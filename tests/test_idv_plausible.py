import pytest

from idv.plausible import screen


@pytest.mark.parametrize("field, front, barcode", [
    ("eye_color", "End", "BRO"),
    ("eye_color", "uae", "BRO"),
    ("eye_color", "BL", "BLU"),
    ("hair_color", "DD", "BRO"),
    ("state", "DD", "CA"),
    ("issuer_state", "DD", "CA"),
    ("sex", "Q", "F"),
    ("full_name", "om", "JANE QUINN DOE"),
    ("full_name", "Name Date of birth", "JANE QUINN DOE"),
    ("full_name", "O Wy oe ee cal ie i", "JANE QUINN DOE"),
    ("date_of_birth", "49/12/2020", "08291990"),
    ("expiration_date", "DD 1234", "08292031"),
    ("license_number", "D12", "D1234567"),
    ("city", "SF", "SACRAMENTO"),
    ("postal_code", "9450", "94501"),
])
def test_junk_reads_are_unavailable(field, front, barcode):
    assert screen(field, front, barcode) == "unavailable"


@pytest.mark.parametrize("field, front, barcode", [
    ("license_number", "123456", "123456789"),
    ("license_number", "456789", "123456789"),
    ("city", "HASSEE FI", "TALLAHASSEE"),
])
def test_truncated_reads_are_partial_matches(field, front, barcode):
    assert screen(field, front, barcode) == "partial_match"


@pytest.mark.parametrize("field, front, barcode", [
    ("full_name", "IMA GEORGIA SAMPLE", "JANICE SAMPLE"),
    ("date_of_birth", "11/05/1987", "01051987"),
    ("date_of_birth", "11051987", "01051987"),
    ("eye_color", "BRO", "BLU"),
    ("eye_color", "BROWN", "BLU"),
    ("state", "GA", "VA"),
    ("sex", "M", "F"),
    ("license_number", "D7654321", "D1234567"),
    ("city", "RICHMOND", "WINCHESTER"),
    ("postal_code", "22601", "23219"),
])
def test_plausible_different_values_keep_the_mismatch(field, front, barcode):
    assert screen(field, front, barcode) is None


def test_short_licence_prefix_is_not_a_partial_match():
    # Four characters is a value, but too short to call a truncation.
    assert screen("license_number", "1234", "12345678") is None


@pytest.mark.parametrize("front, barcode", [("", "BRO"), (None, "BRO"),
                                            ("End", ""), ("End", None)])
def test_empty_side_keeps_the_row(front, barcode):
    assert screen("eye_color", front, barcode) is None


def test_unknown_field_keeps_the_row():
    assert screen("height", "xx", "066 IN") is None


def test_name_with_a_label_word_is_still_a_name():
    assert screen("full_name", "JOHN CARD", "JANE DOE") is None
    assert screen("full_name", "MARY DRIVER", "JANE DOE") is None


def test_city_sharing_a_whole_word_is_not_a_cut_read():
    assert screen("city", "PORT ANGELES", "LOS ANGELES") is None


@pytest.mark.parametrize("front, barcode", [
    ("LASHONDA s Eves", "LASHONDA HILL"),
    ("ANNIE S EVES", "ANNIE WEST"),
    ("GEORGE ee", "GEORGE TURNER"),
])
def test_name_read_that_ran_into_the_next_label_counts_as_unread(front, barcode):
    assert screen("full_name", front, barcode) == "unavailable"


def test_name_with_a_real_extra_word_stays_a_mismatch():
    assert screen("full_name", "LASHONDA SMITH", "LASHONDA HILL") is None
    assert screen("full_name", "MARIA HILL", "LASHONDA HILL") is None


def test_city_read_with_scraps_counts_as_unread():
    assert screen("city", "Sees P JUNCTION", "APACHE JUNCTION") == "unavailable"
    assert screen("city", "GRAND JUNCTION", "APACHE JUNCTION") is None


def test_licence_number_without_digits_counts_as_unread():
    assert screen("license_number", "LNESPINOZA", "I1600722") == "unavailable"
    assert screen("license_number", "ESPINOZA", "D00649033") == "unavailable"
    assert screen("license_number", "D00649034", "D00649033") is None


@pytest.mark.parametrize("front, barcode, expected", [
    ("4 s 561 MAIN STREET", "561 MAIN STREET", "partial_match"),
    ("60 AVENUE", "60 AVENUE M", "partial_match"),
    ("87 EAST AVENUE", "87 EAST AVENUE Q-14", "partial_match"),
    ("7 ST", "4277 DOBSON ROAD", None),
    ("12 OAK LANE", "561 MAIN STREET", None),
])
def test_street_cut_or_prefixed_reads(front, barcode, expected):
    assert screen("street", front, barcode) == expected


def test_impossible_weight_counts_as_unread():
    assert screen("weight", "000", "122") == "unavailable"
    assert screen("weight", "10", "133") == "unavailable"
    assert screen("weight", "174", "171") is None
