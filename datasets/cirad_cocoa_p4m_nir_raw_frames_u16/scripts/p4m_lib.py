"""Shared helpers for the CIRAD MK2ZRG DJI P4 Multispectral NIR frame recipe.

Pure standard library. Used by download.sh (pins) and build.sh (decode).
verify.sh deliberately re-implements the tar walk and TIFF parse on its own
(scripts/verify_lib.py) so the two paths cross-check each other.
"""
from __future__ import annotations

import re
import struct
import sys
from array import array

DATASET_ID = "cirad_cocoa_p4m_nir_raw_frames_u16"
SERIES_ID = "p4m_nir_dn_u16"
NATURAL_RECORD_KIND = "p4m_nir_band_capture_frame"
WIDTH = 1600
HEIGHT = 1300
STRIP_BYTES = WIDTH * HEIGHT * 2
TARGET_BAND = "NIR"
TARGET_SENSOR_INDEX = "5"

# Plots taken from the 10-plot dataset (the two smallest archives, same
# May 2022 campaign, same drone/camera, same 80 m mission altitude).
PLOTS = [
    # plot, datafile id, bytes, md5
    ("plot_B03", 24397, 671944778, "82fe490a46876f6533072e0efc5a5479"),
    ("plot_B10", 24417, 707913048, "ca232ad4ee7a890c0714a9ceeb7ff0ec"),
]
DATAVERSE = "https://dataverse.cirad.fr"
DOI = "doi:10.18167/DVN1/MK2ZRG"

# Frame-level degeneracy rules (shared with verify via constants only).
MAX_MODE_FRACTION = 0.5          # one value covering > 50% of pixels
NEAR_FULL_SCALE = 1020 << 6      # 65280: top 4 of the 1024 codes (10 significant bits, MSB-aligned)
MAX_NEAR_FULL_SCALE_FRACTION = 0.10
MIN_FRAMES_PER_PLOT = 20
MIN_FRAMES_TOTAL = 60

MEMBER_RE = re.compile(r"^(plot_B\d\d)/Image multi/(DJI_(\d{4}))\.TIF$")

TIFF_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 9: 4, 10: 8, 11: 4, 12: 8}


class TiffError(ValueError):
    pass


def parse_ifd0(data: bytes) -> dict[int, tuple[int, int, bytes]]:
    """Return {tag: (type, count, raw value bytes)} for IFD0 of a LE TIFF."""
    if len(data) < 8 or data[:4] != b"II*\x00":
        raise TiffError("not a little-endian classic TIFF")
    ifd = struct.unpack_from("<I", data, 4)[0]
    if ifd + 2 > len(data):
        raise TiffError("IFD0 offset out of range")
    n = struct.unpack_from("<H", data, ifd)[0]
    if ifd + 2 + 12 * n > len(data):
        raise TiffError("IFD0 entries out of range")
    tags = {}
    for i in range(n):
        tag, typ, count = struct.unpack_from("<HHI", data, ifd + 2 + 12 * i)
        size = TIFF_TYPE_SIZE.get(typ)
        if size is None:
            raise TiffError(f"unknown TIFF type {typ} for tag {tag}")
        nbytes = size * count
        field = ifd + 2 + 12 * i + 8
        if nbytes <= 4:
            raw = data[field:field + nbytes]
        else:
            off = struct.unpack_from("<I", data, field)[0]
            if off + nbytes > len(data):
                raise TiffError(f"tag {tag} value out of range")
            raw = data[off:off + nbytes]
        tags[tag] = (typ, count, raw)
    return tags


def tag_ints(tags, tag: int) -> list[int]:
    if tag not in tags:
        raise TiffError(f"missing tag {tag}")
    typ, count, raw = tags[tag]
    if typ == 3:
        return list(struct.unpack(f"<{count}H", raw))
    if typ == 4:
        return list(struct.unpack(f"<{count}I", raw))
    if typ == 1:
        return list(raw)
    raise TiffError(f"tag {tag} has non-integer type {typ}")


def tag_ascii(tags, tag: int) -> str:
    if tag not in tags:
        return ""
    return tags[tag][2].split(b"\0", 1)[0].decode("latin-1")


XMP_ATTR = {
    "band_name": "drone-dji:BandName",
    "sensor_index": "drone-dji:SensorIndex",
    "relative_altitude_m": "drone-dji:RelativeAltitude",
    "exposure_time_us": "drone-dji:ExposureTime",
    "sensor_gain": "drone-dji:SensorGain",
    "capture_uuid": "drone-dji:CaptureUUID",
    "drone_id": "drone-dji:DroneID",
    "band_freq": "drone-dji:BandFreq",
    "create_date": "xmp:CreateDate",
}


def xmp_fields(tags) -> dict[str, str]:
    if 700 not in tags:
        raise TiffError("missing XMP tag 700")
    x = tags[700][2].decode("utf-8", "replace")
    out = {}
    for key, attr in XMP_ATTR.items():
        m = re.search(re.escape(attr) + r'="([^"]*)"', x)
        out[key] = m.group(1) if m else ""
    m = re.search(r"<Camera:BandName>([^<]*)</Camera:BandName>", x)
    out["camera_band_name"] = m.group(1) if m else ""
    m = re.search(r"<Camera:BlackCurrent>([^<]*)</Camera:BlackCurrent>", x)
    out["black_current"] = m.group(1) if m else ""
    return out


def frame_header(data: bytes) -> dict:
    """Parse IFD0 + XMP of one P4M band TIFF. Raises TiffError on bad layout."""
    tags = parse_ifd0(data)
    x = xmp_fields(tags)
    return {"tags": tags, "xmp": x}


def validate_nir_layout(data: bytes, tags) -> tuple[int, int]:
    """Check the baseline layout expected for a P4M band frame; return strip (offset, bytes)."""
    want = {256: [WIDTH], 257: [HEIGHT], 258: [16], 259: [1], 262: [1], 277: [1], 278: [HEIGHT]}
    for tag, v in want.items():
        got = tag_ints(tags, tag)
        if got != v:
            raise TiffError(f"tag {tag} = {got}, expected {v}")
    if 284 in tags and tag_ints(tags, 284) != [1]:
        raise TiffError("PlanarConfiguration != 1")
    if 339 in tags and tag_ints(tags, 339) != [1]:
        raise TiffError("SampleFormat != 1 (unsigned)")
    offs = tag_ints(tags, 273)
    cnts = tag_ints(tags, 279)
    if len(offs) != 1 or len(cnts) != 1:
        raise TiffError(f"expected a single strip, got {len(offs)}")
    if cnts[0] != STRIP_BYTES:
        raise TiffError(f"strip bytes {cnts[0]} != {STRIP_BYTES}")
    if offs[0] + cnts[0] > len(data):
        raise TiffError("strip extends past end of file")
    return offs[0], cnts[0]


def strip_values(strip: bytes) -> array:
    a = array("H")
    a.frombytes(strip)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def frame_stats(vals) -> dict:
    hist = [0] * 65536
    for v in vals:
        hist[v] += 1
    nz = [(v, c) for v, c in enumerate(hist) if c]
    mode_value, mode_count = max(nz, key=lambda t: (t[1], -t[0]))
    n = len(vals)
    total = sum(v * c for v, c in nz)
    return {
        "min": nz[0][0],
        "max": nz[-1][0],
        "mean": round(total / n, 3),
        "distinct_values": len(nz),
        "mode_value": mode_value,
        "mode_fraction": round(mode_count / n, 6),
        "low6_nonzero": sum(c for v, c in nz if v & 63),
        "near_full_scale_count": sum(c for v, c in nz if v >= NEAR_FULL_SCALE),
        "below_black_level_count": sum(c for v, c in nz if v < 4096),
    }


def degenerate_reason(st: dict, n: int) -> str | None:
    if st["min"] == st["max"]:
        return "constant"
    if st["mode_fraction"] > MAX_MODE_FRACTION:
        return f"dominated_by_value_{st['mode_value']}"
    if st["near_full_scale_count"] / n > MAX_NEAR_FULL_SCALE_FRACTION:
        return "saturated"
    return None


def sample_name(plot: str, stem: str) -> str:
    return f"{plot}_{stem}_nir_1300x1600.u16le"
