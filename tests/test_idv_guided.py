import shutil

import pytest

from idv.guided import confirm_on_front, front_text_views

FIELDS = {
    "license_number": "D1234567",
    "date_of_birth": "08291990",
    "expiration_date": "08292031",
    "issue_date": "06202021",
    "last_name": "DOE",
    "first_name": "JANE",
}


def test_no_text_returns_empty():
    assert confirm_on_front([], FIELDS) == {}


def test_licence_number_found_despite_ocr_lookalikes():
    # O read as 0, I read as 1 / l, and the reverse.
    assert confirm_on_front(["DL 0l1Z3456"], {"license_number": "O1I23456"}) == {
        "license_number": True}
    assert confirm_on_front(["LIC NO DI234567"], {"license_number": "D1234567"})[
        "license_number"] is True
    assert confirm_on_front(["DL d123 4567"], {"license_number": "D1234567"})[
        "license_number"] is True


def test_licence_number_not_on_front_is_false():
    found = confirm_on_front(["DL X9999999"], {"license_number": "D1234567"})
    assert found == {"license_number": False}


@pytest.mark.parametrize("text", ["DOB 08/29/1990", "DOB 08-29-1990", "DOB 08291990"])
def test_dates_found_in_printed_forms(text):
    found = confirm_on_front([text], {"date_of_birth": "08291990",
                                      "expiration_date": "08292031"})
    assert found == {"date_of_birth": True, "expiration_date": False}


def test_any_of_several_text_views_can_confirm():
    found = confirm_on_front(["garbled", "EXP 08/29/2031"], {"expiration_date": "08292031"})
    assert found == {"expiration_date": True}


def test_non_mmddccyy_date_is_skipped():
    assert confirm_on_front(["1990-08-29"], {"date_of_birth": "1990-08-29"}) == {}


def test_full_name_requires_both_names():
    assert confirm_on_front(["DOE\nJANE QUINN"], FIELDS)["full_name"] is True
    assert confirm_on_front(["DOE JOHN"], FIELDS)["full_name"] is False
    assert confirm_on_front(["JANE SMITH"], FIELDS)["full_name"] is False


def test_absent_values_are_false_not_missing():
    found = confirm_on_front(["NOTHING USEFUL HERE"], FIELDS)
    assert found == {"license_number": False, "date_of_birth": False,
                     "expiration_date": False, "issue_date": False, "full_name": False}


def test_empty_barcode_values_are_skipped():
    assert confirm_on_front(["D1234567"], {"license_number": "", "last_name": "",
                                           "first_name": None}) == {}


def test_too_short_values_are_not_confirmed():
    # A two-character number would match almost any text.
    assert not confirm_on_front(["AB 12 CD"], {"license_number": "12"}).get("license_number")
    # A two-letter first name is dropped from the requirement; the surname decides.
    assert confirm_on_front(["AL SMITHERS"], {"last_name": "SMITHERS", "first_name": "Al"}) \
        == {"full_name": True}
    assert confirm_on_front(["NOTHING"], {"last_name": "WU", "first_name": "LI"}) == {}


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs the tesseract binary")
def test_front_text_views_feeds_confirm_on_front(tmp_path):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1600, 500), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=72)
    draw.text((60, 60), "DL D1234567", fill="black", font=font)
    draw.text((60, 200), "DOB 08/29/1990", fill="black", font=font)
    draw.text((60, 340), "DOE JANE", fill="black", font=font)
    path = tmp_path / "front.png"
    image.save(path)

    views = front_text_views(path)
    assert views, "tesseract produced no text"
    found = confirm_on_front(views, FIELDS)
    assert found["license_number"] is True
    assert found["date_of_birth"] is True
    assert found["full_name"] is True
    assert found["expiration_date"] is False


def test_front_text_views_of_missing_file_is_empty(tmp_path):
    assert front_text_views(tmp_path / "missing.png") == []


def _rapidocr_front(tmp_path, monkeypatch, fake_read_boxes):
    from PIL import Image

    from aamva_pdf417 import ocr_engine

    monkeypatch.setenv("IDV_OCR_ENGINE", "rapidocr")
    monkeypatch.setattr(ocr_engine, "rapidocr_available", lambda: True)
    monkeypatch.setattr(ocr_engine, "read_boxes", fake_read_boxes)
    path = tmp_path / "front.png"
    Image.new("RGB", (400, 250), "white").save(path)
    return path


def _boxes():
    from aamva_pdf417.ocr_engine import TextBox

    return [
        TextBox("DOB 08/29/1990", 0.9, 120, 80, 300, 100),
        TextBox("DL", 0.9, 20, 20, 60, 40),
        TextBox("D1234567", 0.9, 80, 22, 240, 42),
    ]


def test_front_text_views_rapidocr_returns_two_texts(tmp_path, monkeypatch):
    views = []

    def fake(view):
        views.append(view.shape)
        return _boxes()

    path = _rapidocr_front(tmp_path, monkeypatch, fake)
    texts = front_text_views(path)
    assert texts == ["DL D1234567\nDOB 08/29/1990"] * 2
    # The original picture and its darkest-channel view, both 3-channel.
    assert views == [(250, 400, 3), (250, 400, 3)]
    found = confirm_on_front(texts, FIELDS)
    assert found["license_number"] is True
    assert found["date_of_birth"] is True


def test_front_text_views_rapidocr_skips_a_failed_pass(tmp_path, monkeypatch):
    calls = []

    def fake(view):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("onnx session failed")
        return _boxes()

    path = _rapidocr_front(tmp_path, monkeypatch, fake)
    assert front_text_views(path) == ["DL D1234567\nDOB 08/29/1990"]
    assert len(calls) == 2


def test_front_text_views_unknown_engine_is_empty(tmp_path, monkeypatch):
    path = tmp_path / "front.png"
    from PIL import Image

    Image.new("RGB", (40, 20), "white").save(path)
    monkeypatch.setenv("IDV_OCR_ENGINE", "nonsense")
    assert front_text_views(path) == []


def test_city_found_when_every_word_is_printed():
    assert confirm_on_front(["123 MAIN ST SAN JOSE CA"], {"city": "SAN JOSE"}) == {
        "city": True}
    assert confirm_on_front(["RICHMOND VA 23219"], {"city": "richmond"}) == {"city": True}


def test_city_with_a_missing_word_is_false():
    assert confirm_on_front(["123 MAIN ST SAN CA"], {"city": "SAN JOSE"}) == {"city": False}


def test_city_must_be_whole_words():
    assert confirm_on_front(["JOANNA ST"], {"city": "ANNA"}) == {"city": False}
    assert confirm_on_front(["123 MAIN ST SANJOSE"], {"city": "SAN JOSE"}) == {"city": False}
    # Three letters is too short to look for at all.
    assert "city" not in confirm_on_front(["JOANNA ST"], {"city": "ANN"})


def test_same_after_folding_treats_lookalikes_as_equal():
    from idv.guided import same_after_folding

    assert same_after_folding("16652240", "I6652240")
    assert not same_after_folding("16652241", "I6652240")
    assert not same_after_folding("", "")
