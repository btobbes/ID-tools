"""Tests for the OCR engine switch and the RapidOCR adapter.

Almost everything here builds TextBox lists by hand and fakes
``ocr_engine.read_boxes``, so the model only runs in the one smoke test.
"""

import pytest
from PIL import Image, ImageDraw, ImageFont

from aamva_pdf417 import front_ocr, ocr_engine
from aamva_pdf417.ocr_engine import TextBox


def box(text, left, top, right, bottom, score=0.9, slope=0.0):
    return TextBox(text, score, float(left), float(top), float(right), float(bottom), slope)


def texts(rows):
    return [[b.text for b in row] for row in rows]


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("IDV_OCR_ENGINE", raising=False)
    monkeypatch.delenv("IDV_OCR_THREADS", raising=False)


# resolve


def test_resolve_explicit_name_beats_env(monkeypatch):
    monkeypatch.setenv("IDV_OCR_ENGINE", "rapidocr")
    monkeypatch.setattr(ocr_engine, "rapidocr_available", lambda: True)
    assert ocr_engine.resolve("tesseract") == "tesseract"


def test_resolve_honours_env(monkeypatch):
    monkeypatch.setattr(ocr_engine, "rapidocr_available", lambda: True)
    monkeypatch.setenv("IDV_OCR_ENGINE", "tesseract")
    assert ocr_engine.resolve() == "tesseract"
    monkeypatch.setenv("IDV_OCR_ENGINE", "rapidocr")
    assert ocr_engine.resolve() == "rapidocr"


@pytest.mark.parametrize("available, expected", [(True, "rapidocr"), (False, "tesseract")])
def test_resolve_auto_depends_on_rapidocr(monkeypatch, available, expected):
    monkeypatch.setattr(ocr_engine, "rapidocr_available", lambda: available)
    assert ocr_engine.resolve("auto") == expected
    # No argument and no env also means auto.
    assert ocr_engine.resolve() == expected
    monkeypatch.setenv("IDV_OCR_ENGINE", "auto")
    assert ocr_engine.resolve() == expected


def test_resolve_unknown_name_raises(monkeypatch):
    with pytest.raises(ocr_engine.OcrEngineError):
        ocr_engine.resolve("easyocr")
    monkeypatch.setenv("IDV_OCR_ENGINE", "nonsense")
    with pytest.raises(ocr_engine.OcrEngineError):
        ocr_engine.resolve()


def test_resolve_rapidocr_unavailable_raises(monkeypatch):
    monkeypatch.setattr(ocr_engine, "rapidocr_available", lambda: False)
    with pytest.raises(ocr_engine.OcrEngineError):
        ocr_engine.resolve("rapidocr")


def test_resolve_tolerates_case_and_whitespace(monkeypatch):
    monkeypatch.setattr(ocr_engine, "rapidocr_available", lambda: True)
    assert ocr_engine.resolve("  RapidOCR \n") == "rapidocr"
    assert ocr_engine.resolve("TESSERACT") == "tesseract"
    monkeypatch.setenv("IDV_OCR_ENGINE", " Tesseract ")
    assert ocr_engine.resolve() == "tesseract"


# group_rows


def test_group_rows_empty():
    assert ocr_engine.group_rows([]) == []


def test_small_label_shares_row_with_taller_value():
    boxes = [
        box("1", 50, 200, 62, 212),
        box("NELSON", 70, 187, 250, 212),
        box("DENNIS", 70, 216, 240, 236),
        box("2", 50, 226, 62, 238),
    ]
    assert texts(ocr_engine.group_rows(boxes)) == [["1", "NELSON"], ["2", "DENNIS"]]


def test_rows_top_to_bottom_and_boxes_left_to_right_regardless_of_order():
    boxes = [
        box("C2", 500, 120, 600, 150),
        box("A1", 10, 20, 100, 50),
        box("B2", 200, 118, 300, 148),
        box("B1", 200, 22, 300, 52),
        box("A2", 10, 121, 100, 151),
        box("C1", 500, 19, 600, 49),
    ]
    assert texts(ocr_engine.group_rows(boxes)) == [["A1", "B1", "C1"], ["A2", "B2", "C2"]]


def test_two_columns_on_one_printed_line_merge():
    boxes = [
        box("4b EXP 06/13/2026", 520, 302, 900, 334),
        box("08/08/1967", 200, 300, 420, 332),
        box("3 DOB", 40, 304, 160, 330),
    ]
    rows = ocr_engine.group_rows(boxes)
    assert texts(rows) == [["3 DOB", "08/08/1967", "4b EXP 06/13/2026"]]


LEVEL_CARD = [
    box("4d LIC. NO", 300, 100, 460, 130),
    box("40058868", 480, 98, 680, 132),
    box("4a ISS 06/13/2021", 720, 100, 980, 130),
    box("3 DOB", 300, 150, 400, 180),
    box("08/08/1967", 420, 148, 620, 182),
    box("4b EXP 06/13/2026", 720, 150, 980, 180),
    box("1", 300, 205, 315, 225),
    box("SAMPLE", 330, 198, 520, 228),
    box("2", 300, 255, 315, 275),
    box("JANE", 330, 248, 460, 278),
    box("8", 300, 305, 315, 325),
    box("924 CEDAR STREET", 330, 298, 640, 328),
    box("YANKTON, SD 57078", 330, 348, 660, 378),
    box("16 HGT 6'-02\"", 300, 400, 520, 430),
    box("17 WGT 122 lb", 560, 400, 760, 430),
]


def test_tilted_card_groups_like_the_level_one():
    slope = 0.05
    tilted = [
        TextBox(b.text, b.score, b.left, b.top + slope * (b.left + b.right) / 2,
                b.right, b.bottom + slope * (b.left + b.right) / 2, slope)
        for b in LEVEL_CARD
    ]
    level_rows = texts(ocr_engine.group_rows(LEVEL_CARD))
    assert len(level_rows) == 7
    # Without the slope correction the right end of each row would sit in
    # the next one down (0.05 * 980 is 49 px, rows are 50 px apart).
    assert texts(ocr_engine.group_rows(tilted)) == level_rows


@pytest.mark.parametrize("slope", [0.05, -0.05, 0.1])
def test_tilted_boxes_that_also_grow_taller_still_group(slope):
    # A rotated run's axis-aligned box is taller by slope * width.
    def tilt(b):
        rise_left, rise_right = slope * b.left, slope * b.right
        return TextBox(b.text, b.score, b.left, b.top + min(rise_left, rise_right),
                       b.right, b.bottom + max(rise_left, rise_right), slope)

    level_rows = texts(ocr_engine.group_rows(LEVEL_CARD))
    assert texts(ocr_engine.group_rows([tilt(b) for b in LEVEL_CARD])) == level_rows


# boxes_to_data


DATA_KEYS = {"text", "conf", "block_num", "par_num", "line_num", "left", "top", "width", "height"}


def test_boxes_to_data_shape():
    data = ocr_engine.boxes_to_data(LEVEL_CARD)
    assert set(data) == DATA_KEYS
    lengths = {len(values) for values in data.values()}
    assert len(lengths) == 1
    assert lengths.pop() == sum(len(b.text.split()) for b in LEVEL_CARD)


def test_boxes_to_data_empty():
    data = ocr_engine.boxes_to_data([])
    assert set(data) == DATA_KEYS
    assert all(values == [] for values in data.values())


def test_multi_word_box_split_into_words_left_to_right():
    data = ocr_engine.boxes_to_data([box("4b EXP 06/13/2026", 100, 50, 500, 80, score=0.875)])
    assert data["text"] == ["4b", "EXP", "06/13/2026"]
    assert data["left"] == sorted(data["left"])
    assert len(set(data["left"])) == 3
    assert data["left"][0] == 100
    assert all(left + width <= 500 for left, width in zip(data["left"], data["width"]))
    assert data["conf"] == [87.5, 87.5, 87.5]
    assert data["line_num"] == [1, 1, 1]
    assert data["top"] == [50, 50, 50]
    assert data["height"] == [30, 30, 30]


def test_boxes_to_data_round_trips_through_group_lines():
    lines = front_ocr._group_lines(ocr_engine.boxes_to_data(LEVEL_CARD))
    assert [line.text for line in lines] == [
        "4d LIC. NO 40058868 4a ISS 06/13/2021",
        "3 DOB 08/08/1967 4b EXP 06/13/2026",
        "1 SAMPLE",
        "2 JANE",
        "8 924 CEDAR STREET",
        "YANKTON, SD 57078",
        "16 HGT 6'-02\" 17 WGT 122 lb",
    ]
    assert all(line.confidence == 90.0 for line in lines)
    assert [line.top for line in lines] == sorted(line.top for line in lines)


def test_boxes_to_text_one_row_per_line():
    text = ocr_engine.boxes_to_text(LEVEL_CARD)
    assert text.splitlines()[0] == "4d LIC. NO 40058868 4a ISS 06/13/2021"
    assert len(text.splitlines()) == 7
    assert ocr_engine.boxes_to_text([]) == ""


# read_front_details with a faked engine


def test_read_front_details_with_faked_rapidocr(tmp_path, monkeypatch):
    calls = []

    def fake_read_boxes(image):
        calls.append(image.size)
        return list(LEVEL_CARD)

    monkeypatch.setattr(ocr_engine, "rapidocr_available", lambda: True)
    monkeypatch.setattr(ocr_engine, "read_boxes", fake_read_boxes)
    path = tmp_path / "front.png"
    Image.new("RGB", (1000, 630), "white").save(path)

    result = front_ocr.read_front_details(path, engine="rapidocr")

    assert calls, "the faked engine was never called"
    assert result.fields["license_number"] == "40058868"
    assert result.fields["date_of_birth"] == "08/08/1967"
    assert result.fields["expiration_date"] == "06/13/2026"
    assert result.fields["issue_date"] == "06/13/2021"
    assert result.fields["full_name"] == "JANE SAMPLE"
    assert result.fields["street"] == "924 CEDAR STREET"
    assert result.fields["city"] == "YANKTON"
    assert result.fields["state"] == "SD"
    assert result.fields["postal_code"] == "57078"
    assert result.fields["height"] == "6'-02\""
    assert result.fields["weight"] == "122"
    assert result.warnings == ()
    assert result.contested == ()
    assert "1 SAMPLE" in result.raw_text.splitlines()


def test_read_front_details_unknown_engine_raises(tmp_path):
    path = tmp_path / "front.png"
    Image.new("RGB", (100, 60), "white").save(path)
    with pytest.raises(front_ocr.OcrError):
        front_ocr.read_front_details(path, engine="nonsense")


# real model


def test_rapidocr_reads_rendered_text():
    pytest.importorskip("rapidocr")
    image = Image.new("RGB", (1600, 500), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=72)
    draw.text((60, 60), "DL D1234567", fill="black", font=font)
    draw.text((60, 200), "DOB 08/29/1990", fill="black", font=font)
    draw.text((60, 340), "DOE JANE", fill="black", font=font)

    boxes = ocr_engine.read_boxes(image)

    joined = " ".join(b.text for b in boxes).upper()
    assert "D1234567" in joined
    assert "08/29/1990" in joined
    assert all(0.0 <= b.score <= 1.0 and b.right > b.left and b.bottom > b.top for b in boxes)


def test_date_of_birth_is_the_date_after_its_label_not_the_first_on_the_row():
    lines = [front_ocr._OcrLine("4aISS 08/04/2024 3 DOB 04/24/1999", 99.0, 10)]
    fields, _ = front_ocr._extract_fields(lines)
    assert fields["date_of_birth"] == "04/24/1999"
    assert fields["issue_date"] == "08/04/2024"


def test_date_of_birth_before_its_label_is_still_found():
    lines = [front_ocr._OcrLine("04/24/1999 DOB", 99.0, 10)]
    fields, _ = front_ocr._extract_fields(lines)
    assert fields["date_of_birth"] == "04/24/1999"


def test_text_printed_up_the_side_does_not_swallow_the_rows_beside_it():
    boxes = [
        TextBox("4a ISS", 0.99, 600, 740, 800, 780),
        TextBox("05/14/2023", 0.99, 680, 800, 960, 840),
        TextBox("4b EXP", 0.99, 600, 860, 750, 900),
        TextBox("04/10/2031", 0.99, 680, 920, 960, 960),
        TextBox("NOT A LICENSE TO OPERATE A MOTOR VEHICLE", 0.95, 1119, 353, 1168, 1114),
    ]
    rows = [" ".join(box.text for box in row) for row in ocr_engine.group_rows(boxes)]
    assert "4a ISS" in rows and "05/14/2023" in rows
    assert "4b EXP" in rows and "04/10/2031" in rows
    assert "NOT A LICENSE TO OPERATE A MOTOR VEHICLE" in rows
