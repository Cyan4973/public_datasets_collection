#!/usr/bin/env python3
"""Pure-stdlib DICOM RT Structure Set walker for ContourData extraction
(MIM Software RTSTRUCT objects of TCIA Pancreatic-CT-CBCT-SEG).

Adapted from the accepted tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64
walker. Handles Part 10 files with an explicit-VR-LE group-0002 meta header
followed by an Implicit VR Little Endian (1.2.840.10008.1.2, what every probed
MIM object uses) or Explicit VR Little Endian dataset. Sequences and items of
defined or undefined length (MIM writes undefined-length sequences and items
with delimitation items throughout) are supported at any depth.

Only the path ROIContourSequence (3006,0039) > item > ContourSequence
(3006,0040) > item > ContourData (3006,0050) is decoded, plus
StructureSetROISequence (3006,0020) > item > ROINumber (3006,0022) / ROIName
(3006,0026), which maps each ROIContourSequence item's ReferencedROINumber
(3006,0084) to its ROI name (used for the ROI composition statistics only);
every other element is skipped by its length (undefined-length elements are
walked as sequences).

ContourData tokens must be plain decimals with at most 3 fractional digits and
no exponent (the MIM writer convention, "0"/"0.0" for zero); any other token is
fatal, so the family stays on one 0.001 mm decimal lattice.

Subcommands:
  selftest                              synthetic round-trip + negative tests
  validate-zip ZIP UID SIZE [SHA256]    check one downloaded getImage ZIP;
                                        prints the DICOM sha256
  inspect FILE.dcm|FILE.zip ...         print a JSON summary
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import sys
import zipfile
from pathlib import Path

UNDEFINED = 0xFFFFFFFF
ITEM = (0xFFFE, 0xE000)
ITEM_DELIM = (0xFFFE, 0xE00D)
SEQ_DELIM = (0xFFFE, 0xE0DD)

IMPLICIT_LE = "1.2.840.10008.1.2"
EXPLICIT_LE = "1.2.840.10008.1.2.1"
RTSTRUCT_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.481.3"

EXPECTED_MANUFACTURER = "MIM Software Inc."
EXPECTED_MODEL = "MIM"
ALLOWED_SOFTWARE = ("6.9.7", "7.1.6")
LICENSE_PHRASE = "The Pancreatic-CT-CBCT-SEG collection is distributed under the CC BY 4.0"
LICENSE_URL = "creativecommons.org/licenses/by/4.0"

# MIM DS convention: optional sign, digits, optional '.' + 1..3 digits.
DS_TOKEN = re.compile(r"^-?[0-9]+(\.[0-9]{1,3})?$")

# Explicit-VR VRs that use the 2-reserved-bytes + 4-byte length form.
LONG_VRS = {b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SQ", b"UC", b"UN", b"UR", b"UT", b"SV", b"UV"}

T_SOP_CLASS = (0x0008, 0x0016)
T_MODALITY = (0x0008, 0x0060)
T_MANUFACTURER = (0x0008, 0x0070)
T_MODEL = (0x0008, 0x1090)
T_SOFTWARE = (0x0018, 0x1020)
T_SERIES_UID = (0x0020, 0x000E)
T_SS_ROI_SEQ = (0x3006, 0x0020)
T_ROI_NUMBER = (0x3006, 0x0022)
T_ROI_NAME = (0x3006, 0x0026)
T_ROI_CONTOUR_SEQ = (0x3006, 0x0039)
T_CONTOUR_SEQ = (0x3006, 0x0040)
T_GEOM_TYPE = (0x3006, 0x0042)
T_NUM_POINTS = (0x3006, 0x0046)
T_CONTOUR_DATA = (0x3006, 0x0050)
T_REF_ROI_NUMBER = (0x3006, 0x0084)
TOP_STRINGS = {T_SOP_CLASS, T_MODALITY, T_MANUFACTURER, T_MODEL, T_SOFTWARE, T_SERIES_UID}

# Implicit VR cannot tell a defined-length SQ from opaque bytes; these are the
# only sequences we must descend into.
PATH_SEQS = {T_ROI_CONTOUR_SEQ, T_CONTOUR_SEQ, T_SS_ROI_SEQ}


class DicomError(ValueError):
    pass


def text(raw: bytes) -> str:
    return raw.decode("latin-1").rstrip("\x00 ").strip()


def parse_ds_multi(raw: bytes) -> list[float]:
    """Parse a DS multi-value: split on backslash, strip space/NUL padding,
    enforce the MIM <=3-decimal token form, float() to binary64."""
    s = raw.decode("ascii")
    out = []
    for part in s.split("\\"):
        tok = part.strip(" \x00")
        if not tok:
            raise DicomError("empty DS component in ContourData")
        if not DS_TOKEN.match(tok):
            raise DicomError(f"DS token {tok!r} outside the <=3-decimal MIM convention")
        v = float(tok)
        if not math.isfinite(v):
            raise DicomError(f"non-finite DS component {tok!r}")
        out.append(v)
    return out


class Reader:
    def __init__(self, data: bytes, explicit: bool):
        self.d = data
        self.explicit = explicit

    def header(self, pos: int):
        """Return (tag, vr, length, value_pos)."""
        d = self.d
        if pos + 8 > len(d):
            raise DicomError(f"truncated element header at {pos}")
        g, e = struct.unpack_from("<HH", d, pos)
        tag = (g, e)
        if g == 0xFFFE:  # item / delimiters: always implicit form
            (ln,) = struct.unpack_from("<I", d, pos + 4)
            return tag, None, ln, pos + 8
        if self.explicit:
            vr = d[pos + 4:pos + 6]
            if vr in LONG_VRS:
                if pos + 12 > len(d):
                    raise DicomError(f"truncated long header at {pos}")
                (ln,) = struct.unpack_from("<I", d, pos + 8)
                return tag, vr, ln, pos + 12
            if not (65 <= vr[0] <= 90 and 65 <= vr[1] <= 90):
                raise DicomError(f"bad explicit VR {vr!r} at {pos}")
            (ln,) = struct.unpack_from("<H", d, pos + 6)
            return tag, vr, ln, pos + 8
        (ln,) = struct.unpack_from("<I", d, pos + 4)
        return tag, None, ln, pos + 8

    def walk_dataset(self, pos: int, end: int | None, visit, path: tuple):
        """Walk elements from pos until end (defined) or Item Delimitation (end=None).
        Returns position after the dataset (after the delimiter if undefined)."""
        d = self.d
        limit = len(d) if end is None else end
        while pos < limit:
            tag, vr, ln, vpos = self.header(pos)
            if tag == ITEM_DELIM:
                if end is not None:
                    raise DicomError(f"item delimiter inside defined-length item at {pos}")
                if ln != 0:
                    raise DicomError("nonzero item delimiter length")
                return vpos
            if tag[0] == 0xFFFE:
                raise DicomError(f"unexpected {tag} at {pos}")
            is_seq = vr == b"SQ" or (vr is None and tag in PATH_SEQS) or ln == UNDEFINED
            if is_seq:
                if vr is not None and vr not in (b"SQ", b"UN") and ln == UNDEFINED:
                    raise DicomError(f"undefined length on VR {vr!r} at {pos}")
                pos = self.walk_sequence(vpos, None if ln == UNDEFINED else vpos + ln, visit, path + (tag,))
            else:
                if vpos + ln > limit:
                    raise DicomError(f"element {tag} at {pos} overruns its container")
                visit(path, tag, d[vpos:vpos + ln])
                pos = vpos + ln
        if end is None:
            if pos == len(d) and not path:
                return pos
            raise DicomError("missing item delimiter before end of data")
        if pos != end:
            raise DicomError(f"dataset overran end {end} (pos {pos})")
        return pos

    def walk_sequence(self, pos: int, end: int | None, visit, path: tuple):
        d = self.d
        while True:
            if end is not None and pos >= end:
                if pos != end:
                    raise DicomError("sequence overran its length")
                return pos
            tag, _vr, ln, vpos = self.header(pos)
            if tag == SEQ_DELIM:
                if end is not None:
                    raise DicomError("sequence delimiter inside defined-length sequence")
                return vpos
            if tag != ITEM:
                raise DicomError(f"expected item tag in sequence at {pos}, got {tag}")
            visit(path, ITEM, None)  # item start marker
            if ln == UNDEFINED:
                pos = self.walk_dataset(vpos, None, visit, path)
            else:
                if vpos + ln > len(d):
                    raise DicomError("item overruns data")
                pos = self.walk_dataset(vpos, vpos + ln, visit, path)


def read_part10(data: bytes):
    if len(data) < 132 or data[128:132] != b"DICM":
        raise DicomError("missing DICM preamble")
    meta = {}
    pos = 132
    r = Reader(data, explicit=True)
    while pos + 8 <= len(data):
        g, _e = struct.unpack_from("<HH", data, pos)
        if g != 0x0002:
            break
        tag, _vr, ln, vpos = r.header(pos)
        meta[tag] = data[vpos:vpos + ln]
        pos = vpos + ln
    ts = text(meta.get((0x0002, 0x0010), b""))
    if ts == IMPLICIT_LE:
        explicit = False
    elif ts == EXPLICIT_LE:
        explicit = True
    else:
        raise DicomError(f"unsupported transfer syntax {ts!r}")
    return ts, explicit, pos


def extract(data: bytes) -> dict:
    """Return dict with top-level attributes and the list of contours."""
    ts, explicit, pos = read_part10(data)
    top: dict[tuple, str] = {}
    contours: list[dict] = []
    roi_items: list[dict] = []
    cur_roi: dict | None = None
    cur_contour: dict | None = None
    roi_defs: list[dict] = []
    ROI_PATH = (T_ROI_CONTOUR_SEQ,)
    C_PATH = (T_ROI_CONTOUR_SEQ, T_CONTOUR_SEQ)
    SS_PATH = (T_SS_ROI_SEQ,)

    def visit(path, tag, raw):
        nonlocal cur_roi, cur_contour
        if tag == ITEM:
            if path == SS_PATH:
                roi_defs.append({"number": None, "name": None})
            elif path == ROI_PATH:
                cur_roi = {"ref_roi": None, "n_contours": 0}
                roi_items.append(cur_roi)
                cur_contour = None
            elif path == C_PATH:
                if cur_roi is None:
                    raise DicomError("ContourSequence item outside ROIContourSequence item")
                cur_contour = {"roi_index": len(roi_items) - 1, "geom": None, "npts": None, "values": None}
                contours.append(cur_contour)
                cur_roi["n_contours"] += 1
            return
        if not path and tag in TOP_STRINGS:
            top[tag] = text(raw)
        elif path == SS_PATH and tag == T_ROI_NUMBER:
            roi_defs[-1]["number"] = int(text(raw))
        elif path == SS_PATH and tag == T_ROI_NAME:
            roi_defs[-1]["name"] = text(raw)
        elif path == ROI_PATH and tag == T_REF_ROI_NUMBER:
            cur_roi["ref_roi"] = int(text(raw))
        elif path == C_PATH:
            if tag == T_GEOM_TYPE:
                cur_contour["geom"] = text(raw)
            elif tag == T_NUM_POINTS:
                cur_contour["npts"] = int(text(raw))
            elif tag == T_CONTOUR_DATA:
                if cur_contour["values"] is not None:
                    raise DicomError("duplicate ContourData in one contour item")
                cur_contour["values"] = parse_ds_multi(raw)
        elif tag == T_CONTOUR_DATA:
            raise DicomError(f"ContourData outside the expected path: {path}")

    Reader(data, explicit).walk_dataset(pos, len(data), visit, ())
    roi_names: dict[int, str] = {}
    for rd in roi_defs:
        if rd["number"] is None or rd["name"] is None:
            raise DicomError("StructureSetROISequence item without ROINumber/ROIName")
        if rd["number"] in roi_names:
            raise DicomError(f"duplicate ROINumber {rd['number']}")
        roi_names[rd["number"]] = rd["name"]
    for r in roi_items:
        if r["ref_roi"] not in roi_names:
            raise DicomError(f"ReferencedROINumber {r['ref_roi']} has no StructureSetROISequence entry")
        r["roi_name"] = roi_names[r["ref_roi"]]
    for c in contours:
        c["roi_name"] = roi_items[c["roi_index"]]["roi_name"]
    return {
        "transfer_syntax": ts,
        "sop_class": top.get(T_SOP_CLASS, ""),
        "modality": top.get(T_MODALITY, ""),
        "manufacturer": top.get(T_MANUFACTURER, ""),
        "model": top.get(T_MODEL, ""),
        "software": top.get(T_SOFTWARE, ""),
        "series_uid": top.get(T_SERIES_UID, ""),
        "rois": roi_items,
        "roi_names": roi_names,
        "contours": contours,
    }


def check_contours(info: dict) -> list[float]:
    """Structural checks; return concatenated xyz values in file order."""
    out: list[float] = []
    if not info["contours"]:
        raise DicomError("no contours")
    for i, c in enumerate(info["contours"]):
        vals = c["values"]
        if vals is None:
            raise DicomError(f"contour {i} has no ContourData")
        if len(vals) % 3:
            raise DicomError(f"contour {i}: {len(vals)} values not divisible by 3")
        if c["npts"] is None or c["npts"] * 3 != len(vals):
            raise DicomError(f"contour {i}: NumberOfContourPoints {c['npts']} != {len(vals)}/3")
        if c["geom"] != "CLOSED_PLANAR":
            raise DicomError(f"contour {i}: unexpected geometric type {c['geom']!r}")
        tilt, resid, normal = plane_stats(vals)
        if resid > PLANAR_TOL_MM:
            raise DicomError(f"contour {i}: not planar (max residual {resid:.4f} mm)")
        if tilt > MAX_TILT_DEG:
            raise DicomError(f"contour {i}: plane tilted {tilt:.2f} deg from axial")
        c["tilt_deg"] = tilt
        c["normal"] = normal
        out.extend(vals)
    return out


# DS values carry <=3 decimals, so rounding moves a vertex off its true plane
# by at most sqrt(3)*0.0005 ~ 0.00087 mm; 0.005 mm leaves a wide margin while
# still rejecting genuinely non-planar contours. Some MIM 7.1.6 observer-study
# sets are drawn on oblique CBCT planes (z then varies within a contour):
# 006 is tilted ~2 deg about the x axis, 086 (~2 deg) and 041 (~0.07 deg) about
# the y axis, 025 about both; contours must stay near-axial (<= 10 deg).
PLANAR_TOL_MM = 0.005
MAX_TILT_DEG = 10.0


def plane_stats(vals: list[float]) -> tuple[float, float, tuple[float, float, float]]:
    """Return (tilt from the axial plane in degrees, max vertex distance from
    the Newell best plane through the centroid in mm, unit plane normal oriented
    with nz >= 0). Constant-z, collinear or degenerate contours are trivially
    planar and axial: (0.0, 0.0, (0, 0, 1))."""
    pts = [vals[k:k + 3] for k in range(0, len(vals), 3)]
    if len(set(vals[2::3])) == 1:
        return 0.0, 0.0, (0.0, 0.0, 1.0)
    nx = ny = nz = 0.0
    for a, b in zip(pts, pts[1:] + pts[:1]):
        nx += (a[1] - b[1]) * (a[2] + b[2])
        ny += (a[2] - b[2]) * (a[0] + b[0])
        nz += (a[0] - b[0]) * (a[1] + b[1])
    norm = math.sqrt(nx * nx + ny * ny + nz * nz)
    if norm < 1e-9:
        return 0.0, 0.0, (0.0, 0.0, 1.0)
    nx, ny, nz = nx / norm, ny / norm, nz / norm
    if nz < 0:
        nx, ny, nz = -nx, -ny, -nz
    n = len(pts)
    cx = sum(p[0] for p in pts) / n
    cy = sum(p[1] for p in pts) / n
    cz = sum(p[2] for p in pts) / n
    resid = max(abs((p[0] - cx) * nx + (p[1] - cy) * ny + (p[2] - cz) * nz) for p in pts)
    tilt = math.degrees(math.acos(min(1.0, abs(nz))))
    return tilt, resid, (nx, ny, nz)


def read_series_zip(path: Path) -> tuple[bytes, str]:
    """Return (dicom bytes, LICENSE text) from a TCIA getImage ZIP, enforcing
    exactly one LICENSE member and one .dcm member."""
    with zipfile.ZipFile(path) as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        dcm = [m for m in members if m.filename.lower().endswith(".dcm")]
        lic = [m for m in members if Path(m.filename).name == "LICENSE"]
        if len(dcm) != 1 or len(lic) != 1 or len(members) != 2:
            raise DicomError(f"{path}: expected LICENSE + one .dcm, found {[m.filename for m in members]}")
        if zf.testzip() is not None:
            raise DicomError(f"{path}: CRC failure")
        return zf.read(dcm[0]), zf.read(lic[0]).decode("utf-8", "replace")


def check_license(lic: str, where: str) -> None:
    if LICENSE_PHRASE not in lic or LICENSE_URL not in lic:
        raise DicomError(f"{where}: embedded LICENSE does not declare CC BY 4.0 for the collection")


def load_dicom_bytes(path: Path) -> bytes:
    if path.suffix.lower() == ".zip":
        return read_series_zip(path)[0]
    return path.read_bytes()


def validate_object(data: bytes, series_uid: str, file_size: int, software: str | None = None,
                    sha256: str = "") -> tuple[dict, list[float]]:
    """Semantic checks shared by download.sh and build: pinned size (and sha256
    when pinned), RTSTRUCT SOP class/modality, MIM Software vendor/model and
    version, pinned SeriesInstanceUID, contour structure and DS convention."""
    if len(data) != file_size:
        raise DicomError(f"{series_uid}: DICOM size {len(data)} != pinned {file_size}")
    if sha256 and hashlib.sha256(data).hexdigest() != sha256:
        raise DicomError(f"{series_uid}: DICOM sha256 differs from pin")
    info = extract(data)
    expect = {"sop_class": RTSTRUCT_SOP_CLASS, "modality": "RTSTRUCT", "manufacturer": EXPECTED_MANUFACTURER,
              "model": EXPECTED_MODEL, "series_uid": series_uid}
    if software is not None:
        expect["software"] = software
    for key, value in expect.items():
        if info[key] != value:
            raise DicomError(f"{series_uid}: {key}={info[key]!r}, expected {value!r}")
    if info["software"] not in ALLOWED_SOFTWARE:
        raise DicomError(f"{series_uid}: unexpected MIM version {info['software']!r}")
    vals = check_contours(info)
    return info, vals


def validate_zip_cli(path: str, series_uid: str, file_size: str, sha256: str = "") -> None:
    data, lic = read_series_zip(Path(path))
    check_license(lic, path)
    info, vals = validate_object(data, series_uid, int(file_size), sha256=sha256)
    xs = vals[0::3]
    if len(set(xs)) < 2:
        raise DicomError(f"{path}: constant x")
    print(f"valid dicom_sha256={hashlib.sha256(data).hexdigest()} software={info['software']} "
          f"contours={len(info['contours'])} x_values={len(xs)}")


# ---------------------------------------------------------------- selftest

def _el(tag, vr, value: bytes, explicit: bool, undefined=False) -> bytes:
    g, e = tag
    ln = UNDEFINED if undefined else len(value)
    if not explicit:
        return struct.pack("<HHI", g, e, ln) + value
    if vr in LONG_VRS:
        return struct.pack("<HH", g, e) + vr + b"\x00\x00" + struct.pack("<I", ln) + value
    return struct.pack("<HH", g, e) + vr + struct.pack("<H", ln) + value


def _pad(s: str, nul=False) -> bytes:
    b = s.encode("ascii")
    if len(b) % 2:
        b += b"\x00" if nul else b" "
    return b


def _item(body: bytes, undefined: bool) -> bytes:
    if undefined:
        return struct.pack("<HHI", 0xFFFE, 0xE000, UNDEFINED) + body + struct.pack("<HHI", 0xFFFE, 0xE00D, 0)
    return struct.pack("<HHI", 0xFFFE, 0xE000, len(body)) + body


def _seq(tag, items: list[bytes], explicit: bool, undefined: bool) -> bytes:
    body = b"".join(items)
    if undefined:
        return _el(tag, b"SQ", body, explicit, undefined=True) + struct.pack("<HHI", 0xFFFE, 0xE0DD, 0)
    return _el(tag, b"SQ", body, explicit)


def _synthetic(explicit: bool, undef: bool, rois, manufacturer: str = EXPECTED_MANUFACTURER) -> bytes:
    ts = EXPLICIT_LE if explicit else IMPLICIT_LE
    meta_body = _el((0x0002, 0x0010), b"UI", _pad(ts, nul=True), True)
    meta = _el((0x0002, 0x0000), b"UL", struct.pack("<I", len(meta_body)), True) + meta_body
    ds = b""
    ds += _el(T_SOP_CLASS, b"UI", _pad(RTSTRUCT_SOP_CLASS, nul=True), explicit)
    ds += _el(T_MODALITY, b"CS", _pad("RTSTRUCT"), explicit)
    ds += _el(T_MANUFACTURER, b"LO", _pad(manufacturer), explicit)
    ds += _el(T_MODEL, b"LO", _pad(EXPECTED_MODEL), explicit)
    ds += _el(T_SOFTWARE, b"LO", _pad("6.9.7"), explicit)
    ds += _el(T_SERIES_UID, b"UI", _pad("1.2.3.4", nul=True), explicit)
    # an unrelated undefined-length sequence with nested undefined items
    ds += _seq((0x3006, 0x0010), [_item(_el((0x0020, 0x0052), b"UI", _pad("1.2.3", nul=True), explicit)
                                        + _seq((0x3006, 0x0012), [_item(b"", True)], explicit, True), True)],
               explicit, True)
    ss_items = [_item(_el(T_ROI_NUMBER, b"IS", _pad(str(rnum)), explicit)
                      + _el((0x3006, 0x0024), b"UI", _pad("1.2.3", nul=True), explicit)
                      + _el(T_ROI_NAME, b"LO", _pad(f"ROI_{rnum}"), explicit), not undef)
                for rnum, _c in rois]
    ds += _seq(T_SS_ROI_SEQ, ss_items, explicit, undef)
    roi_items = []
    for rnum, contours in rois:
        citems = []
        for kind, pts in contours:
            vals = "\\".join(pts)
            body = (_el(T_GEOM_TYPE, b"CS", _pad(kind), explicit)
                    + _el(T_NUM_POINTS, b"IS", _pad(str(len(pts) // 3)), explicit)
                    + _el(T_CONTOUR_DATA, b"DS", _pad(vals, nul=(rnum % 2 == 0)), explicit))
            citems.append(_item(body, undef))
        body = (_el((0x3006, 0x002A), b"IS", _pad("255\\0\\0"), explicit)
                + _seq(T_CONTOUR_SEQ, citems, explicit, undef)
                + _el(T_REF_ROI_NUMBER, b"IS", _pad(str(rnum)), explicit))
        roi_items.append(_item(body, not undef))  # mix defined/undefined across levels
    ds += _seq(T_ROI_CONTOUR_SEQ, roi_items, explicit, undef)
    ds += _el((0x300E, 0x0002), b"CS", _pad("APPROVED"), explicit)
    return b"\x00" * 128 + b"DICM" + meta + ds


def _expect_fail(fn, what: str) -> None:
    try:
        fn()
    except (DicomError, struct.error):
        return
    raise AssertionError(f"{what} not detected")


def selftest() -> None:
    rois = [
        (1, [("CLOSED_PLANAR", ["30.273", "-51.514", "-104.25", "30.517", " -51.758 ", "-104.25", "0", "2.5", "-104.25"]),
             ("CLOSED_PLANAR", ["0.0", "125", "-13.003"] * 2)]),
        (2, [("CLOSED_PLANAR", ["-1", "-2", "3", "4.1", "5.22", "3", "6.333", "7", "3"])]),
    ]
    expect = []
    for _r, cs in rois:
        for _k, pts in cs:
            expect.extend(float(p.strip()) for p in pts)
    n = 0
    for explicit in (False, True):
        for undef in (False, True):
            data = _synthetic(explicit, undef, rois)
            info = extract(data)
            vals = check_contours(info)
            assert vals == expect, (explicit, undef, vals)
            assert [r["ref_roi"] for r in info["rois"]] == [1, 2]
            assert info["roi_names"] == {1: "ROI_1", 2: "ROI_2"}
            assert [c["roi_name"] for c in info["contours"]] == ["ROI_1", "ROI_1", "ROI_2"]
            assert info["manufacturer"] == EXPECTED_MANUFACTURER and info["model"] == "MIM"
            assert info["software"] == "6.9.7" and info["series_uid"] == "1.2.3.4"
            assert len(info["contours"]) == 3
            v_info, v_vals = validate_object(data, "1.2.3.4", len(data), "6.9.7",
                                             hashlib.sha256(data).hexdigest())
            assert v_vals == expect
            n += 1
    # x de-interleave
    assert expect[0::3][:3] == [30.273, 30.517, 0.0]
    # negative tests
    # tilted (~2 deg about x) but planar contour passes; the plane is z = 10 + 0.0339*y
    tilted = [(1, [("CLOSED_PLANAR", ["0", "0", "10", "5", "0", "10", "5", "50", "11.695", "0", "50", "11.695"])])]
    t_info = extract(_synthetic(False, True, tilted))
    check_contours(t_info)
    assert 1.8 < t_info["contours"][0]["tilt_deg"] < 2.1, t_info["contours"][0]["tilt_deg"]
    tn = t_info["contours"][0]["normal"]
    assert abs(tn[0]) < 1e-9 and -0.036 < tn[1] < -0.032 and tn[2] > 0.99, tn  # tilted about x
    # tilted about y: plane z = 10 + 0.0349*x
    tilted_y = [(1, [("CLOSED_PLANAR", ["0", "0", "10", "50", "0", "11.745", "50", "5", "11.745", "0", "5", "10"])])]
    ty_info = extract(_synthetic(False, True, tilted_y))
    check_contours(ty_info)
    tn = ty_info["contours"][0]["normal"]
    assert abs(tn[1]) < 1e-9 and -0.037 < tn[0] < -0.033 and tn[2] > 0.99, tn
    bad_z = [(1, [("CLOSED_PLANAR", ["0", "0", "0", "10", "0", "0", "10", "10", "0.5", "0", "10", "0"])])]
    _expect_fail(lambda: check_contours(extract(_synthetic(False, True, bad_z))), "non-planar check")
    steep = [(1, [("CLOSED_PLANAR", ["0", "0", "0", "5", "0", "0", "5", "10", "5", "0", "10", "5"])])]
    _expect_fail(lambda: check_contours(extract(_synthetic(False, True, steep))), "tilt check")
    bad_dec = [(1, [("CLOSED_PLANAR", ["1.2345", "2", "3", "4", "5", "3"])])]
    _expect_fail(lambda: extract(_synthetic(False, True, bad_dec)), "4-decimal token")
    bad_exp = [(1, [("CLOSED_PLANAR", ["1e1", "2", "3", "4", "5", "3"])])]
    _expect_fail(lambda: extract(_synthetic(False, True, bad_exp)), "exponent token")
    bad_n = [(1, [("CLOSED_PLANAR", ["1", "2", "3", "4", "5"])])]
    _expect_fail(lambda: check_contours(extract(_synthetic(False, True, bad_n))), "count not divisible by 3")
    open_c = [(1, [("OPEN_PLANAR", ["1", "2", "3", "4", "5", "3"])])]
    _expect_fail(lambda: check_contours(extract(_synthetic(False, True, open_c))), "non-closed contour")
    other = _synthetic(False, True, rois, manufacturer="Elekta")
    _expect_fail(lambda: validate_object(other, "1.2.3.4", len(other)), "wrong manufacturer")
    good = _synthetic(False, True, rois)
    _expect_fail(lambda: validate_object(good, "1.2.3.4", len(good), sha256="0" * 64), "sha256 mismatch")
    _expect_fail(lambda: extract(_synthetic(True, False, rois)[:-40]), "truncation")
    assert struct.pack("<d", float("-51.514")) == struct.pack("<d", -51.514)
    print(f"selftest=ok variants={n}")


def main(argv: list[str]) -> int:
    if not argv or argv[0] == "selftest":
        selftest()
        return 0
    if argv[0] == "validate-zip" and len(argv) in (4, 5):
        try:
            validate_zip_cli(*argv[1:])
        except (DicomError, zipfile.BadZipFile, struct.error, ValueError, OSError) as exc:
            print(f"INVALID: {exc}", file=sys.stderr)
            return 1
        return 0
    if argv[0] == "inspect":
        for p in argv[1:]:
            info = extract(load_dicom_bytes(Path(p)))
            vals = check_contours(info)
            xs = vals[0::3]
            print(json.dumps({
                "file": p, "ts": info["transfer_syntax"], "modality": info["modality"],
                "manufacturer": info["manufacturer"], "model": info["model"], "software": info["software"],
                "rois": len(info["rois"]), "contours": len(info["contours"]), "x_values": len(xs),
                "x_distinct": len(set(xs)), "x_min": min(xs), "x_max": max(xs),
            }))
        return 0
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
