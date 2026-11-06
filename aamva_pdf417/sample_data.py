"""Byte-exact payload used by the original round-trip script.

Do not rewrap, re-escape, or "fix" this string. Tests lock the header
bytes and the element list. The header's entry count, offset, and
length do not describe the body. ``parse_payload`` reports that.
See AGENTS.md.
"""

SAMPLE_PAYLOAD = (
    "@\n\u001e\rANSI 636001010002DL00410278DLDAQL1606871522\n"
    "DCSMOROSINI\nDDEN\nDACKENNY\nDDFN\nDADROSE\nDDGN\n"
    "DCAC\nDCBB\nDCDNONE\nDBD07202026\nDBB07122005\nDBA07122029\n"
    "DBC2\nDAU065 IN\nDAYBRO\nDAG4346 MANGROVE BAY ST\n"
    "DAILAS VEGAS\nDAJNV\nDAK891478279\nDCF000173190140856168619\n"
    "DCGUSA\nDAW130\nDAZBRO\nDCK0025124785501\nDDAF\nDDB05242021\n"
)
