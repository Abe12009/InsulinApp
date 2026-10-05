"""Byte-level tests for the JPEG metadata strip.

Synthetic JPEGs, built here from marker bytes. No photograph is in this repository and none is needed:
the thing under test is marker-structure handling, which is exactly expressible in bytes.

The privacy claim this file supports is narrow and worth stating precisely: **APP1-APP15 and COM
segments do not survive the strip, and the compressed image data does.** Whether that is exhaustive
for identifying metadata in a JPEG is assumption 5, flagged for a reviewer.
"""

from __future__ import annotations

import pytest

from insuliscan_api.vision.exif import NotAJpegError, looks_like_jpeg, strip_jpeg_metadata

SOI = b"\xff\xd8"
EOI = b"\xff\xd9"


def segment(marker: int, payload: bytes) -> bytes:
    """A marker segment with its 2-byte big-endian length, which includes the length field itself."""
    return bytes((0xFF, marker)) + (len(payload) + 2).to_bytes(2, "big") + payload


#: A realistic EXIF APP1: the "Exif\0\0" header, then a little-endian TIFF header, then bytes
#: standing in for a GPS IFD. The strip is structural, so the contents only need to be recognisable.
EXIF_PAYLOAD = b"Exif\x00\x00" + b"II*\x00\x08\x00\x00\x00" + b"GPSLatitude=34.0209N;GPSLongitude=6.8416W"
XMP_PAYLOAD = b"http://ns.adobe.com/xap/1.0/\x00<x:xmpmeta>serial=ABC123</x:xmpmeta>"
IPTC_PAYLOAD = b"Photoshop 3.0\x00owner=real name"
JFIF_PAYLOAD = b"JFIF\x00\x01\x02\x00\x00\x01\x00\x01\x00\x00"

SCAN_DATA = b"\x12\x34\x56\x78" * 8


def jpeg(*, with_metadata: bool) -> bytes:
    """A minimal but structurally valid JPEG, optionally carrying metadata segments."""
    parts = [SOI, segment(0xE0, JFIF_PAYLOAD)]
    if with_metadata:
        parts += [
            segment(0xE1, EXIF_PAYLOAD),
            segment(0xE1, XMP_PAYLOAD),
            segment(0xE2, b"ICC_PROFILE\x00" + b"\x00" * 16),
            segment(0xED, IPTC_PAYLOAD),
            segment(0xFE, b"a free-form comment that could say anything"),
        ]
    parts += [
        segment(0xDB, b"\x00" + b"\x10" * 64),  # quantisation table
        segment(0xC0, bytes.fromhex("08000100010311000000")),  # start of frame
        segment(0xDA, b"\x01\x01\x00"),  # start of scan
        SCAN_DATA,
        EOI,
    ]
    return b"".join(parts)


class TestStripping:
    def test_gps_coordinates_do_not_survive(self) -> None:
        source = jpeg(with_metadata=True)
        assert b"GPSLatitude" in source
        stripped = strip_jpeg_metadata(source)
        assert b"GPSLatitude" not in stripped
        assert b"GPSLongitude" not in stripped
        assert b"Exif" not in stripped

    @pytest.mark.parametrize(
        ("name", "needle"),
        [
            ("EXIF APP1", b"Exif\x00\x00"),
            ("XMP APP1", b"xmpmeta"),
            ("ICC APP2", b"ICC_PROFILE"),
            ("IPTC APP13", b"Photoshop 3.0"),
            ("COM comment", b"free-form comment"),
        ],
    )
    def test_each_metadata_segment_is_removed(self, name: str, needle: bytes) -> None:
        source = jpeg(with_metadata=True)
        assert needle in source, f"fixture does not contain {name}"
        assert needle not in strip_jpeg_metadata(source)

    def test_the_image_data_survives_untouched(self) -> None:
        # The point of stripping structurally rather than re-encoding: the pixels the model sees are
        # the pixels the user reviewed.
        stripped = strip_jpeg_metadata(jpeg(with_metadata=True))
        assert SCAN_DATA in stripped
        assert stripped.startswith(SOI)
        assert stripped.endswith(EOI)

    def test_jfif_app0_is_kept(self) -> None:
        # APP0 carries pixel density and thumbnail dimensions - nothing identifying - and some
        # decoders expect it.
        assert b"JFIF" in strip_jpeg_metadata(jpeg(with_metadata=True))

    def test_a_clean_jpeg_passes_through_unchanged(self) -> None:
        clean = jpeg(with_metadata=False)
        assert strip_jpeg_metadata(clean) == clean

    def test_stripping_is_idempotent(self) -> None:
        once = strip_jpeg_metadata(jpeg(with_metadata=True))
        assert strip_jpeg_metadata(once) == once

    def test_the_result_is_smaller_by_the_metadata(self) -> None:
        source = jpeg(with_metadata=True)
        stripped = strip_jpeg_metadata(source)
        assert len(stripped) < len(source)

    def test_fill_bytes_before_a_marker_are_tolerated(self) -> None:
        # A marker may be preceded by any number of 0xFF padding bytes.
        source = SOI + b"\xff\xff" + segment(0xE1, EXIF_PAYLOAD) + segment(0xDA, b"\x01") + SCAN_DATA + EOI
        assert b"Exif" not in strip_jpeg_metadata(source)

    def test_everything_after_start_of_scan_is_copied_verbatim(self) -> None:
        # Scan data is entropy-coded and can contain byte sequences that look like markers. Parsing
        # it would be wrong; metadata cannot live there anyway.
        tricky = b"\xff\xe1\x00\x10not-a-real-segment"
        source = SOI + segment(0xDA, b"\x01") + tricky + EOI
        stripped = strip_jpeg_metadata(source)
        assert tricky in stripped


class TestRefusals:
    """Malformed input is refused, not repaired.

    If the structure cannot be walked, the metadata cannot be shown to be absent, and forwarding it
    anyway would defeat the strip.
    """

    @pytest.mark.parametrize(
        ("name", "data"),
        [
            ("empty", b""),
            ("too short", b"\xff\xd8"),
            ("a PNG", b"\x89PNG\r\n\x1a\n" + b"\x00" * 32),
            ("no start-of-image marker", b"\x00\x00" + b"\x11" * 32),
            ("segment length running past the end", SOI + b"\xff\xe1\xff\xff" + b"\x00" * 4),
            ("a length field of zero", SOI + b"\xff\xe1\x00\x00" + b"\x00" * 8),
            ("ends inside a marker", SOI + b"\xff"),
            ("a non-marker where a marker belongs", SOI + b"\x42\x42\x42\x42"),
            ("marker with no length field", SOI + b"\xff\xe1"),
        ],
    )
    def test_malformed_input_is_refused(self, name: str, data: bytes) -> None:
        with pytest.raises(NotAJpegError):
            strip_jpeg_metadata(data)

    def test_a_missing_end_marker_is_tolerated(self) -> None:
        # Some cameras omit the two-byte trailer. Everything up to that point is structurally sound,
        # so refusing a real photo over it would be the wrong trade.
        source = SOI + segment(0xE1, EXIF_PAYLOAD) + segment(0xDB, b"\x00" + b"\x10" * 64)
        stripped = strip_jpeg_metadata(source)
        assert b"Exif" not in stripped


class TestCheapCheck:
    @pytest.mark.parametrize(
        ("data", "expected"),
        [
            (jpeg(with_metadata=True), True),
            (b"\xff\xd8\xff", True),
            (b"\xff\xd8", False),
            (b"\x89PNG", False),
            (b"", False),
        ],
    )
    def test_looks_like_jpeg(self, data: bytes, expected: bool) -> None:
        assert looks_like_jpeg(data) is expected
