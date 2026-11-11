"""PDF417 tools for AAMVA driver license and identification card payloads.

Import ``aamva_pdf417.aamva`` for the payload parser and builder.
Import ``aamva_pdf417.barcode`` for PNG encode and decode.
Import ``aamva_pdf417.library`` for the processing steps. Create,
verify, and read are implemented there. Extract and insert are
placeholders.
``barcode`` and ``library`` load OpenCV through pdf417decoder, so
leave them alone when you only need to read a payload string.
"""

__version__ = "0.1.0"
