import xml.etree.ElementTree as ET

REQUIRED_FIELDS = {
    "DCA": "Vehicle class",
    "DCB": "Restrictions",
    "DCD": "Endorsements",
    "DBA": "Expiration date",
    "DCS": "Last name",
    "DAC": "First name",
    "DAD": "Middle name",
    "DBD": "Issue date",
    "DBB": "Date of birth",
    "DBC": "Sex",
    "DAY": "Eye color",
    "DAU": "Height",
    "DAG": "Street",
    "DAI": "City",
    "DAJ": "State",
    "DAK": "ZIP code",
    "DAQ": "License number",
    "DCF": "Document discriminator",
    "DCG": "Country",
    "DDE": "Last name truncated",
    "DDF": "First name truncated",
    "DDG": "Middle name truncated",
}


def parse_xml_payload(xml_data: str) -> tuple[dict[str, str], dict[str, str]]:
    """Parse an AAMVA XML payload and split required vs optional fields."""
    root = ET.fromstring(xml_data.strip())
    subfile = root.find("subfile[@designator='DL']")
    if subfile is None:
        raise ValueError("XML does not contain a DL subfile.")

    required: dict[str, str] = {}
    optional: dict[str, str] = {}

    for element in subfile.findall("element"):
        code = element.get("id")
        name = element.get("name") or code or "Unnamed field"
        value = "".join(element.itertext()).strip()
        if not code:
            continue

        if code in REQUIRED_FIELDS:
            required[REQUIRED_FIELDS[code]] = value
        else:
            optional[name] = value

    return required, optional


def print_fields(required: dict[str, str], optional: dict[str, str]) -> None:
    print("REQUIRED FIELDS")
    for name, value in required.items():
        print(f"  {name}: {value}")

    print()
    print("OPTIONAL FIELDS")
    for name, value in optional.items():
        print(f"  {name}: {value}")
