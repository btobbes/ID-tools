from __future__ import annotations

from datetime import date

from idv.mrz import parse_mrz
from idv.mrz_document import check_printed, is_mrz_document, printed_dates

TODAY = date(2026, 11, 30)
TD3 = (
    "P<UTOERIKSSON<<ANNA<MARIA<<<<<<<<<<<<<<<<<<<",
    "L898902C36UTO7408122F1204159ZE184226B<<<<<10",
)
FIELDS = {"surname": "ERIKSSON", "date_of_birth": "1974-08-12", "expiration_date": "2012-04-15"}


def _mrz(lines, valid=True, state="UTO"):
    return {"present": True, "check_digits_valid": valid, "lines": list(lines),
            "fields": {"issuing_state": state}}


def test_passport_and_foreign_id_are_mrz_documents() -> None:
    assert is_mrz_document(_mrz(TD3))
    assert is_mrz_document(_mrz(["I<UTOD23145890", "", ""], state="UTO"))


def test_us_enhanced_licence_is_not_an_mrz_document() -> None:
    # A US enhanced licence carries a TD1 MRZ but still has a PDF417.
    assert not is_mrz_document(_mrz(["IDUSAASD4567898", "", ""], state="USA"))


def test_invalid_check_digits_are_not_trusted() -> None:
    assert not is_mrz_document(_mrz(TD3, valid=False))
    assert not is_mrz_document({"present": False})


def test_printed_dates_reads_passport_layouts() -> None:
    texts = ["DOB 12 AUG/AOÛT 1974 issued 16.04.2002", "expiry 15 04 2012",
             "23 APR /APR 56", "20 JUIL/ JUL 30", "15 8/AUG 1988", "1505 1975"]
    assert printed_dates(texts) >= {(12, 8, 74), (16, 4, 2), (15, 4, 12), (23, 4, 56),
                                    (20, 7, 30), (15, 8, 88), (15, 5, 75)}


def test_printed_dates_ignores_digits_inside_longer_numbers() -> None:
    assert printed_dates(["KM00000006BGR9508015F36042709508010133"]) == set()


def test_matching_page_passes() -> None:
    found = check_printed(FIELDS, ["ERIKSSON ANNA MARIA 12 AUG 1974 16 APR 2002 15 APR 2012"])
    assert found.status == "pass"


def test_edited_date_of_birth_fails() -> None:
    # The page shows a birth date that is not the MRZ one and is not an issue date.
    found = check_printed(FIELDS, ["ERIKSSON 05 05 1980 16 APR 2002 15 APR 2012"])
    assert found.status == "fail"
    assert found.data["date_of_birth_printed"] is False
    assert found.data["unexplained_dates"] == 1


def test_issue_date_is_not_mistaken_for_an_edited_birth_date() -> None:
    # Issued the day after the expiry's day, ten years earlier: explained.
    found = check_printed(FIELDS, ["ERIKSSON 16 04 2002 15 04 2012"])
    assert found.status == "warn"


def test_nothing_read_is_a_warning_not_a_failure() -> None:
    assert check_printed(FIELDS, [""]).status == "warn"


def test_filler_read_as_k_is_dropped_from_names() -> None:
    lines = ("P<UTOERIKSSON<<ANNA<K<KKKK<KKKKKKKKKKKKKKKKK",
             "L898902C36UTO7408122F1204159ZE184226B<<<<<10")
    assert parse_mrz(lines, today=TODAY).given_names == "ANNA"


def test_single_initial_k_is_kept() -> None:
    lines = ("P<UTOERIKSSON<<ANNA<K<<<<<<<<<<<<<<<<<<<<<<<",
             "L898902C36UTO7408122F1204159ZE184226B<<<<<10")
    assert parse_mrz(lines, today=TODAY).given_names == "ANNA K"
