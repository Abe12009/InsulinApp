"""Strip identifying metadata from a JPEG, server side.

## Why this exists at all, given the app already strips

The app re-encodes the photo before upload, which drops EXIF including GPS. That is the
privacy-meaningful layer, because it means coordinates never cross the network. This module is the
second one, and it exists because **a client-side control is not a server-side guarantee**: the client
can be an old build, a replayed request, curl, or a future second client nobody has written yet. The
server must not forward metadata to a third party on the assumption that someone else removed it.

## Why hand-rolled rather than Pillow

For a privacy control I would rather have forty auditable lines with byte-level tests than a re-encode
inside a large dependency. Two further reasons:

- **Refusing malformed input beats repairing it.** Pillow is tolerant by design; here, a file that is
  not a well-formed JPEG should be rejected, not fixed and forwarded.
- Re-encoding is lossy and changes the pixels a model sees, which would make the server's copy of the
  image differ from the one the user reviewed.

Pillow remains the obvious alternative and a reviewer may prefer it. See assumption 4 in the plan.

## What it removes, and what I am NOT certain about

Removes every `APP1`-`APP15` marker segment. That covers EXIF (APP1), the GPS IFD inside it, XMP
(APP1 with a different header), Photoshop IRB/IPTC (APP13), and ICC profiles (APP2). It keeps APP0
(JFIF), which carries only density and thumbnail-dimension fields, and keeps all compressed image
data untouched.

**Assumption flagged for a reviewer: that APP1-APP15 is exhaustive for identifying metadata in a
JPEG.** It covers everything I know of, but "everything I know of" is not a security argument. A
reviewer should also consider COM comment segments - this module strips those too, since a comment is
free-form text that could carry anything.
"""

from __future__ import annotations

#: Markers with no payload length: start of image, end of image, and the RSTn restart markers.
_STANDALONE = {0xD8, 0xD9, *range(0xD0, 0xD8)}

#: APP1..APP15 plus COM. APP0 (0xE0) is deliberately kept: JFIF density, no identifying content.
_STRIP = {*range(0xE1, 0xF0), 0xFE}

#: Start of scan: everything after this segment's header is entropy-coded image data, which is not
#: marker-structured and must be copied verbatim to the end of the file.
_SOS = 0xDA


class NotAJpegError(ValueError):
    """The bytes are not a well-formed JPEG, so nothing is forwarded.

    Deliberately not a "best effort" path. If the structure cannot be walked, the metadata cannot be
    shown to be absent, and sending it anyway would defeat the point of this module.
    """


def strip_jpeg_metadata(data: bytes) -> bytes:
    """Return the JPEG with every APPn (n>=1) and COM segment removed.

    Raises `NotAJpegError` for anything that is not a JPEG whose marker structure can be walked.
    """
    if len(data) < 4:
        raise NotAJpegError("too short to be a JPEG")
    if data[0] != 0xFF or data[1] != 0xD8:
        raise NotAJpegError("missing the JPEG start-of-image marker (FFD8)")

    out = bytearray(data[0:2])
    i = 2
    end = len(data)

    while i < end:
        if data[i] != 0xFF:
            raise NotAJpegError(f"expected a marker at byte {i}, found 0x{data[i]:02x}")

        # Fill bytes: a marker may be preceded by any number of 0xFF padding bytes.
        marker_index = i
        while marker_index < end and data[marker_index] == 0xFF:
            marker_index += 1
        if marker_index >= end:
            raise NotAJpegError("file ends inside a marker")

        marker = data[marker_index]
        i = marker_index + 1

        if marker in _STANDALONE:
            out.extend((0xFF, marker))
            if marker == 0xD9:  # end of image
                return bytes(out)
            continue

        if i + 2 > end:
            raise NotAJpegError(f"marker 0x{marker:02x} has no length field")
        length = (data[i] << 8) | data[i + 1]
        if length < 2:
            raise NotAJpegError(f"marker 0x{marker:02x} has an invalid length {length}")
        segment_end = i + length
        if segment_end > end:
            raise NotAJpegError(f"marker 0x{marker:02x} length {length} runs past the end of file")

        if marker not in _STRIP:
            out.extend((0xFF, marker))
            out.extend(data[i:segment_end])

        i = segment_end

        if marker == _SOS:
            # From here the file is entropy-coded scan data, not marker-structured. Copy the rest
            # verbatim: trying to parse it would be both wrong and pointless, since metadata cannot
            # live there.
            out.extend(data[i:end])
            return bytes(out)

    # Ran out of bytes without an end-of-image marker. Some cameras do this; the data up to here is
    # structurally sound, so return it rather than refusing a photo over a missing two-byte trailer.
    return bytes(out)


def looks_like_jpeg(data: bytes) -> bool:
    """Cheap check for the upload gate, before the full walk.

    Separate from `strip_jpeg_metadata` so the endpoint can return 415 for an obviously wrong file
    type without the cost or the error-handling of a full parse.
    """
    return len(data) >= 3 and data[0] == 0xFF and data[1] == 0xD8 and data[2] == 0xFF
