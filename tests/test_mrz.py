from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

from idv.mrz import MrzError, check_digit, find_mrz_lines, parse_mrz, read_mrz

TODAY = date(2026, 11, 30)

# ICAO 9303 specimen MRZs (Utopia, Anna Maria Eriksson). Check digits verified below.
TD3 = (
    "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
    "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
)
TD1 = (
    "I<UTOD231458907<<<<<<<<<<<<<<<",
    "7408122F1204159UTO<<<<<<<<<<<6",
    "ERIKSSON<<ANNA<MARIA<<<<<<<<<<",
)
TD2 = (
    "I<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<",
    "D231458907UTO7408122F1204159<<<<<<<6",
)


def _replace(line: str, index: int, char: str) -> str:
    return line[:index] + char + line[index + 1 :]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        ("L898902C3", "6"),
        ("740812", "2"),
        ("120415", "9"),
        ("ZE184226B<<<<<", "1"),
        ("D23145890", "7"),
        ("<<<<<<", "0"),
        ("L898902C3674081221204159ZE184226B<<<<<1", "0"),
    ],
)
def test_check_digit_known_values(data: str, expected: str) -> None:
    assert check_digit(data) == expected


def test_check_digit_rejects_bad_character() -> None:
    with pytest.raises(MrzError):
        check_digit("AB-12")


def test_td3_specimen() -> None:
    result = parse_mrz(TD3, today=TODAY)
    assert result.format == "TD3"
    assert result.valid
    assert set(result.check_digits) == {
        "document_number",
        "date_of_birth",
        "expiration_date",
        "optional_data",
        "composite",
    }
    assert result.document_code == "P"
    assert result.issuing_state == "UTO"
    assert result.surname == "ERIKSSON"
    assert result.given_names == "ANNA MARIA"
    assert result.document_number == "L898902C3"
    assert result.nationality == "UTO"
    assert result.date_of_birth == "1974-08-12"
    assert result.sex == "F"
    assert result.expiration_date == "2012-04-15"
    assert result.optional_data == "ZE184226B"
    assert result.lines == TD3


def test_td1_specimen() -> None:
    result = parse_mrz(TD1, today=TODAY)
    assert result.format == "TD1"
    assert result.valid
    assert set(result.check_digits) == {
        "document_number",
        "date_of_birth",
        "expiration_date",
        "composite",
    }
    assert result.document_code == "I"
    assert result.issuing_state == "UTO"
    assert result.document_number == "D23145890"
    assert result.surname == "ERIKSSON"
    assert result.given_names == "ANNA MARIA"
    assert result.date_of_birth == "1974-08-12"
    assert result.expiration_date == "2012-04-15"
    assert result.sex == "F"
    assert result.nationality == "UTO"
    assert result.optional_data == ""


def test_td2_specimen() -> None:
    result = parse_mrz(TD2, today=TODAY)
    assert result.format == "TD2"
    assert result.valid
    assert result.document_code == "I"
    assert result.document_number == "D23145890"
    assert result.surname == "ERIKSSON"
    assert result.given_names == "ANNA MARIA"
    assert result.date_of_birth == "1974-08-12"
    assert result.expiration_date == "2012-04-15"
    assert result.nationality == "UTO"
    assert result.sex == "F"


@pytest.mark.parametrize(
    ("lines", "line", "index", "char", "failing"),
    [
        (TD3, 1, 3, "9", {"document_number", "composite"}),
        (TD3, 1, 16, "9", {"date_of_birth", "composite"}),
        (TD3, 1, 24, "6", {"expiration_date", "composite"}),
        (TD3, 1, 30, "3", {"optional_data", "composite"}),
        (TD3, 1, 43, "1", {"composite"}),
        (TD1, 0, 8, "2", {"document_number", "composite"}),
        (TD1, 1, 3, "9", {"date_of_birth", "composite"}),
        (TD1, 1, 11, "5", {"expiration_date", "composite"}),
        (TD2, 1, 2, "4", {"document_number", "composite"}),
        (TD2, 1, 35, "5", {"composite"}),
    ],
)
def test_altered_digit_fails_relevant_checks(
    lines: tuple[str, ...], line: int, index: int, char: str, failing: set[str]
) -> None:
    altered = list(lines)
    assert altered[line][index] != char
    altered[line] = _replace(altered[line], index, char)
    result = parse_mrz(altered, today=TODAY)
    assert not result.valid
    assert {key for key, ok in result.check_digits.items() if not ok} == failing


def test_repairs_letters_in_numeric_positions() -> None:
    # OCR read the "0" of the birth month as "O" and the "1" of the expiry year as "I".
    line2 = _replace(_replace(TD3[1], 15, "O"), 21, "I")
    result = parse_mrz((TD3[0], line2), today=TODAY)
    assert result.date_of_birth == "1974-08-12"
    assert result.valid
    assert result.lines[1] == TD3[1]


def test_repairs_digits_in_alpha_positions_only() -> None:
    # A "0" in the nationality becomes "O". The document number is alphanumeric, so
    # a "0" there is left alone even though it breaks the check digit.
    line2 = _replace(_replace(TD3[1], 12, "0"), 1, "0")
    result = parse_mrz((TD3[0], line2), today=TODAY)
    assert result.nationality == "UTO"
    assert result.document_number == "L098902C3"
    assert not result.check_digits["document_number"]


def test_two_digit_year_rules() -> None:
    # A birth year is placed in today's century unless that is in the future.
    result = parse_mrz(TD3, today=date(1980, 1, 1))
    assert result.date_of_birth == "1974-08-12"
    born_2010 = _replace(_replace(TD3[1], 13, "1"), 14, "0")
    assert parse_mrz((TD3[0], born_2010), today=TODAY).date_of_birth == "2010-08-12"
    expires_95 = _replace(_replace(TD3[1], 21, "9"), 22, "5")
    assert parse_mrz((TD3[0], expires_95), today=TODAY).expiration_date == "1995-04-15"


def test_invalid_date_is_none() -> None:
    bad_month = _replace(TD3[1], 15, "1")  # month 18
    result = parse_mrz((TD3[0], _replace(bad_month, 16, "8")), today=TODAY)
    assert result.date_of_birth is None


def test_filler_sex_is_x() -> None:
    result = parse_mrz((TD3[0], _replace(TD3[1], 20, "<")), today=TODAY)
    assert result.sex == "X"


def test_td1_long_document_number_does_not_crash() -> None:
    # 12-character number: 9 in the number field, "<" at the check position, then
    # the remaining 3 characters plus the check digit in the optional data.
    number = "D23145890123"
    digit = check_digit(number)
    line1 = f"I<UTO{number[:9]}<{number[9:]}{digit}".ljust(30, "<")
    composite = check_digit(line1[5:30] + TD1[1][0:7] + TD1[1][8:15] + TD1[1][18:29])
    line2 = TD1[1][:29] + composite
    result = parse_mrz((line1, line2, TD1[2]), today=TODAY)
    assert result.document_number == number
    assert result.valid


@pytest.mark.parametrize(
    "lines",
    [
        [],
        [TD3[0]],
        [TD3[0], TD3[1][:-1]],
        [TD3[0], TD2[1]],
        list(TD1[:2]),
        [*TD3, TD3[1]],
        [TD3[0], TD3[1][:-1] + "-"],
    ],
)
def test_wrong_shape_raises(lines: list[str]) -> None:
    with pytest.raises(MrzError):
        parse_mrz(lines, today=TODAY)


def test_single_string_raises() -> None:
    with pytest.raises(MrzError):
        parse_mrz("\n".join(TD3), today=TODAY)


def test_find_mrz_lines_in_noisy_ocr() -> None:
    text = "\n".join(
        [
            "UTOPIA PASSPORT  PASSEPORT",
            "Surname / Nom",
            "ERIKSSON",
            "Given names  ANNA MARIA",
            "123 MAIN STREET APT 4 SPRINGFIELD IL 62701",
            "",
            "P«UTOERIKSSON«ANNA<MARIA <<<<<<<<<<<<<<<<<<<",  # one filler lost: 43 chars
            "L898902C36UTO7408122F1204159ZE184226B <<<<< 10 |",
            "",
        ]
    )
    lines = find_mrz_lines(text)
    assert lines is not None
    assert lines[1] == TD3[1]
    assert len(lines[0]) == 44
    result = parse_mrz(lines, today=TODAY)
    assert result.document_number == "L898902C3"
    assert result.valid


def test_find_mrz_lines_td1_with_surrounding_text() -> None:
    text = "ENHANCED DRIVER LICENSE\nDL 123456789\n" + "\n".join(
        f"  {line[:15]} {line[15:]}  " for line in TD1
    ) + "\nORGAN DONOR"
    assert find_mrz_lines(text) == TD1


def test_find_mrz_lines_rejects_address_text() -> None:
    text = "\n".join(
        [
            "DRIVER LICENSE  USA  CLASS C",
            "4d DLN 123456789012345678",
            "1 SAMPLE 2 ANDREW JASON",
            "8 123 MAIN STREET APT 4 SPRINGFIELD IL",
            "8 456 OAK AVENUE UNIT 12 SPRINGFIELD IL",
            "3 DOB 08/12/1974  4b EXP 04/15/2030",
            "PASSENGER VEHICLES ONLY << RESTRICTED >>",
        ]
    )
    assert find_mrz_lines(text) is None
    assert find_mrz_lines("") is None


def _menlo() -> ImageFont.FreeTypeFont:
    for path in ("/System/Library/Fonts/Menlo.ttc", "/System/Library/Fonts/Courier.ttc"):
        try:
            return ImageFont.truetype(path, 28)
        except OSError:
            continue
    pytest.skip("no monospace TrueType font available")


def _require_tesseract() -> None:
    pytest.importorskip("pytesseract")
    if not (shutil.which("tesseract") or Path("/opt/homebrew/bin/tesseract").exists()):
        pytest.skip("tesseract binary not available")


@pytest.mark.parametrize("rotation", [0, 90])
def test_read_mrz_end_to_end(tmp_path: Path, rotation: int) -> None:
    _require_tesseract()
    font = _menlo()
    image = Image.new("RGB", (900, 500), "white")
    draw = ImageDraw.Draw(image)
    draw.text((40, 60), "PASSPORT  UTOPIA", font=font, fill="black")
    draw.text((40, 110), "ERIKSSON, ANNA MARIA", font=font, fill="black")
    for row, line in enumerate(TD3):
        draw.text((40, 380 + row * 45), line, font=font, fill="black")
    path = tmp_path / "td3.png"
    image.rotate(rotation, expand=True).save(path)

    result = read_mrz(path, today=TODAY)
    assert result is not None
    assert result.document_number == "L898902C3"
    assert result.date_of_birth == "1974-08-12"
    assert result.expiration_date == "2012-04-15"


def test_read_mrz_blank_image_returns_none(tmp_path: Path) -> None:
    _require_tesseract()
    path = tmp_path / "blank.png"
    Image.new("RGB", (300, 200), "white").save(path)
    assert read_mrz(path, today=TODAY) is None
