from aamva_pdf417.sample_xml_data import SAMPLE_XML
from aamva_pdf417.xml_parser import parse_xml_payload


def test_parse_xml_payload_required_fields():
    required, optional = parse_xml_payload(SAMPLE_XML)

    assert required["Last name"] == "TESTFAMILY"
    assert required["First name"] == "TESTFIRST"
    assert required["License number"] == "TEST0001"
    assert required["Vehicle class"] == "C"
    assert required["Expiration date"] == "01012030"
    assert required["City"] == "TESTCITY"


def test_parse_xml_payload_missing_dl_subfile_raises():
    try:
        parse_xml_payload("<AAMVA><subfile designator='ID'></subfile></AAMVA>")
    except ValueError:
        return
    raise AssertionError("Expected ValueError for missing DL subfile")
