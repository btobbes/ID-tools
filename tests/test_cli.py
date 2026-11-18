from PIL import Image

from aamva_pdf417.__main__ import main
from aamva_pdf417.aamva import build_payload
from aamva_pdf417.barcode import generate_barcode
from aamva_pdf417.sample_data import SAMPLE_PAYLOAD


def test_help_exits_with_usage():
    try:
        main([])
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("expected SystemExit")


def test_roundtrip_command():
    assert main(["roundtrip"]) == 0


def test_generate_and_decode(tmp_path, capsys):
    output = tmp_path / "nested" / "hello.png"
    assert main(["generate", "--text", "HELLO", "--output", str(output)]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == str(output)
    assert main(["decode", str(output)]) == 0
    captured = capsys.readouterr()
    assert captured.out.strip() == repr("HELLO")


def test_decode_raw_writes_bytes(tmp_path, capsys):
    output = tmp_path / "hello.png"
    assert main(["generate", "--text", "HELLO", "--output", str(output)]) == 0
    capsys.readouterr()
    assert main(["decode", str(output), "--raw"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "HELLO"


def test_decode_command_accepts_a_crop_box(tmp_path, capsys):
    barcode_path = generate_barcode("CROP123", tmp_path / "barcode.png")
    with Image.open(barcode_path) as barcode:
        left, top = 20, 15
        box = (left, top, left + barcode.width, top + barcode.height)
        picture = Image.new("RGB", (box[2] + 20, box[3] + 20), "gray")
        picture.paste(barcode, (left, top))
    picture_path = tmp_path / "picture.png"
    picture.save(picture_path)

    assert main(
        [
            "decode",
            str(picture_path),
            "--crop-box",
            str(box[0]),
            str(box[1]),
            str(box[2]),
            str(box[3]),
        ]
    ) == 0
    assert capsys.readouterr().out.strip() == repr("CROP123")


def test_inspect_sample_reports_warnings(capsys):
    assert main(["inspect"]) == 0
    report = capsys.readouterr().out
    assert report.startswith("source: sample\n")
    assert "header declares 2 subfile designators, parsed 1" in report
    assert main(["inspect", "--strict"]) == 1


def test_inspect_built_file_is_clean(tmp_path, capsys):
    payload = build_payload(
        iin="636049",
        aamva_version=10,
        jurisdiction_version=2,
        elements=(("DAQ", "N"), ("DAJ", "NV")),
    )
    path = tmp_path / "payload.txt"
    path.write_bytes(payload.encode("iso-8859-1"))
    assert main(["inspect", "--input", str(path), "--strict"]) == 0
    report = capsys.readouterr().out
    assert "warnings:\n  (none)" in report
    assert "issuer: Nevada (NV, USA)" in report


def test_generate_sample_decodes_to_the_fixture(tmp_path, capsys):
    output = tmp_path / "sample.png"
    assert main(["generate", "--sample", "--output", str(output)]) == 0
    capsys.readouterr()
    assert main(["decode", str(output), "--raw"]) == 0
    assert capsys.readouterr().out == SAMPLE_PAYLOAD
