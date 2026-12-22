#!/usr/bin/env python3
"""Pure-stdlib DICOM RT Structure Set walker: ContourData x-coordinate extraction.

Adapted from the accepted tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64
walker. Handles Part 10 files with an explicit-VR-LE group-0002 meta header
followed by an Implicit VR Little Endian (1.2.840.10008.1.2) or Explicit VR
Little Endian (1.2.840.10008.1.2.1) dataset. Sequences and items of defined or
undefined length (with Item / Sequence Delimitation Items) are supported at any
depth.

Only the path ROIContourSequence (3006,0039) > item > ContourSequence
(3006,0040) > item > ContourData (3006,0050) is decoded; every other element is
skipped by its length. To keep memory bounded on 50-85 MB structure sets, each
ContourData is parsed, checked (value count divisible by 3, equal to
3*NumberOfContourPoints, constant z for planar contours) and reduced to its x
values immediately; only x is accumulated (array('d')).

Subcommands:
  selftest                            synthetic round-trip tests
  validate-zip ZIP UID SIZE [SHA256]  check one downloaded getImage ZIP
  inspect FILE.dcm|FILE.zip           print a JSON summary
"""
from __future__ import annotations

import hashlib
import json
import math
import struct
import sys
import zipfile
from array import array
from pathlib import Path

UNDEFINED = 0xFFFFFFFF
ITEM = (0xFFFE, 0xE000)
ITEM_DELIM = (0xFFFE, 0xE00D)
SEQ_DELIM = (0xFFFE, 0xE0DD)

IMPLICIT_LE = "1.2.840.10008.1.2"
EXPLICIT_LE = "1.2.840.10008.1.2.1"
RTSTRUCT_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.481.3"

EXPECT_MANUFACTURER = "Varian Medical Systems"
EXPECT_MODEL = "ARIA RTM"
EXPECT_SOFTWARE = "4.2.7.0"

LONG_VRS = {b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SQ", b"UC", b"UN", b"UR", b"UT", b"SV", b"UV"}

T_SOP_CLASS = (0x0008, 0x0016)
T_MODALITY = (0x0008, 0x0060)
T_MANUFACTURER = (0x0008, 0x0070)
T_MODEL = (0x0008, 0x1090)
T_SOFTWARE = (0x0018, 0x1020)
T_SERIES_UID = (0x0020, 0x000E)
T_ROI_CONTOUR_SEQ = (0x3006, 0x0039)
T_CONTOUR_SEQ = (0x3006, 0x0040)
T_GEOM_TYPE = (0x3006, 0x0042)
T_NUM_POINTS = (0x3006, 0x0046)
T_CONTOUR_DATA = (0x3006, 0x0050)
T_REF_ROI_NUMBER = (0x3006, 0x0084)
TOP_STRINGS = {T_SOP_CLASS, T_MODALITY, T_MANUFACTURER, T_MODEL, T_SOFTWARE, T_SERIES_UID}
PATH_SEQS = {T_ROI_CONTOUR_SEQ, T_CONTOUR_SEQ}
PLANAR = ("CLOSED_PLANAR", "OPEN_PLANAR")
ALLOWED_GEOMS = ("CLOSED_PLANAR", "OPEN_PLANAR", "POINT", "OPEN_NONPLANAR")


class DicomError(ValueError):
    pass


def text(raw: bytes) -> str:
    return raw.decode("latin-1").rstrip("\x00 ").strip()


def parse_ds_tokens(raw: bytes) -> list[str]:
    toks = [p.strip(" \x00") for p in raw.decode("ascii").split("\\")]
    if any(not t for t in toks):
        raise DicomError("empty DS component in ContourData")
    return toks


def parse_ds_multi(raw: bytes) -> list[float]:
    out = []
    for tok in parse_ds_tokens(raw):
        v = float(tok)
        if not math.isfinite(v):
            raise DicomError(f"non-finite DS component {tok!r}")
        out.append(v)
    return out


def decimals_of(tok: str) -> int:
    if "e" in tok or "E" in tok:
        return -1
    i = tok.find(".")
    return 0 if i < 0 else len(tok) - i - 1


class Reader:
    def __init__(self, data: bytes, explicit: bool):
        self.d = data
        self.explicit = explicit

    def header(self, pos: int):
        d = self.d
        if pos + 8 > len(d):
            raise DicomError(f"truncated element header at {pos}")
        g, e = struct.unpack_from("<HH", d, pos)
        tag = (g, e)
        if g == 0xFFFE:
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
            visit(path, ITEM, None)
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
    """Walk the dataset; return top-level attributes, per-contour metadata and
    the concatenated x array (file order). Each ContourData is checked as it is
    met (geometric type and point count precede it by tag order)."""
    ts, explicit, pos = read_part10(data)
    top: dict[tuple, str] = {}
    contours: list[dict] = []
    roi_items: list[dict] = []
    xs = array("d")
    decimals: dict[int, int] = {}
    state = {"roi": None, "contour": None}
    ROI_PATH = (T_ROI_CONTOUR_SEQ,)
    C_PATH = (T_ROI_CONTOUR_SEQ, T_CONTOUR_SEQ)

    def visit(path, tag, raw):
        if tag == ITEM:
            if path == ROI_PATH:
                state["roi"] = {"ref_roi": None, "n_contours": 0}
                roi_items.append(state["roi"])
                state["contour"] = None
            elif path == C_PATH:
                if state["roi"] is None:
                    raise DicomError("ContourSequence item outside ROIContourSequence item")
                state["contour"] = {"geom": None, "npts": None, "nvals": None}
                contours.append(state["contour"])
                state["roi"]["n_contours"] += 1
            return
        if not path and tag in TOP_STRINGS:
            top[tag] = text(raw)
        elif path == ROI_PATH and tag == T_REF_ROI_NUMBER:
            state["roi"]["ref_roi"] = int(text(raw))
        elif path == C_PATH:
            c = state["contour"]
            if tag == T_GEOM_TYPE:
                c["geom"] = text(raw)
            elif tag == T_NUM_POINTS:
                c["npts"] = int(text(raw))
            elif tag == T_CONTOUR_DATA:
                if c["nvals"] is not None:
                    raise DicomError("duplicate ContourData in one contour item")
                toks = parse_ds_tokens(raw)
                vals = [float(t) for t in toks]
                i = len(contours) - 1
                if any(not math.isfinite(v) for v in vals):
                    raise DicomError(f"contour {i}: non-finite value")
                if len(vals) % 3:
                    raise DicomError(f"contour {i}: {len(vals)} values not divisible by 3")
                if c["geom"] not in ALLOWED_GEOMS:
                    raise DicomError(f"contour {i}: unexpected geometric type {c['geom']!r}")
                if c["npts"] is None or c["npts"] * 3 != len(vals):
                    raise DicomError(f"contour {i}: NumberOfContourPoints {c['npts']} != {len(vals)}/3")
                if c["geom"] in PLANAR:
                    zs = vals[2::3]
                    if any(z != zs[0] for z in zs):
                        raise DicomError(f"contour {i}: z not constant in planar contour")
                c["nvals"] = len(vals)
                xs.extend(vals[0::3])
                for t in toks[0::3]:
                    k = decimals_of(t)
                    decimals[k] = decimals.get(k, 0) + 1
        elif tag == T_CONTOUR_DATA:
            raise DicomError(f"ContourData outside the expected path: {path}")

    Reader(data, explicit).walk_dataset(pos, len(data), visit, ())
    for i, c in enumerate(contours):
        if c["nvals"] is None:
            raise DicomError(f"contour {i} has no ContourData")
    if not contours:
        raise DicomError("no contours")
    return {
        "transfer_syntax": ts,
        "sop_class": top.get(T_SOP_CLASS, ""),
        "modality": top.get(T_MODALITY, ""),
        "manufacturer": top.get(T_MANUFACTURER, ""),
        "model": top.get(T_MODEL, ""),
        "software": top.get(T_SOFTWARE, ""),
        "series_uid": top.get(T_SERIES_UID, ""),
        "rois": roi_items,
        "contours": contours,
        "xs": xs,
        "x_decimals": decimals,
        "geoms": sorted({c["geom"] for c in contours}),
    }


LICENSE_PHRASE = "The Pediatric-CT-SEG collection is distributed under the CC BY 4.0"


def read_series_zip(path: Path) -> tuple[bytes, str]:
    with zipfile.ZipFile(path) as zf:
        members = [m for m in zf.infolist() if not m.is_dir()]
        dcm = [m for m in members if m.filename.lower().endswith(".dcm")]
        lic = [m for m in members if Path(m.filename).name == "LICENSE"]
        if len(dcm) != 1 or len(lic) != 1 or len(members) != 2:
            raise DicomError(f"{path}: expected LICENSE + one .dcm, found {[m.filename for m in members]}")
        if zf.testzip() is not None:
            raise DicomError(f"{path}: CRC failure")
        return zf.read(dcm[0]), zf.read(lic[0]).decode("utf-8", "replace")


def load_dicom_bytes(path: Path) -> bytes:
    if path.suffix.lower() == ".zip":
        return read_series_zip(path)[0]
    return path.read_bytes()


def validate_object(data: bytes, series_uid: str, file_size: int, dicom_sha256: str = "") -> dict:
    """Semantic checks shared by download.sh and build: pinned size (and DICOM
    sha256 when pinned), RTSTRUCT SOP class/modality, Varian ARIA RTM 4.2.7.0,
    pinned SeriesInstanceUID, per-contour structure, non-constant x."""
    if len(data) != file_size:
        raise DicomError(f"{series_uid}: DICOM size {len(data)} != pinned {file_size}")
    if dicom_sha256 and hashlib.sha256(data).hexdigest() != dicom_sha256:
        raise DicomError(f"{series_uid}: DICOM sha256 differs from pin")
    info = extract(data)
    expect = {"sop_class": RTSTRUCT_SOP_CLASS, "modality": "RTSTRUCT", "manufacturer": EXPECT_MANUFACTURER,
              "model": EXPECT_MODEL, "software": EXPECT_SOFTWARE, "series_uid": series_uid}
    for key, value in expect.items():
        if info[key] != value:
            raise DicomError(f"{series_uid}: {key}={info[key]!r}, expected {value!r}")
    if len(set(info["xs"])) < 2:
        raise DicomError(f"{series_uid}: constant x")
    return info


def validate_zip_cli(path: str, series_uid: str, file_size: str, dicom_sha256: str = "") -> None:
    data, lic = read_series_zip(Path(path))
    if LICENSE_PHRASE not in lic or "creativecommons.org/licenses/by/4.0" not in lic:
        raise DicomError(f"{path}: embedded LICENSE does not declare CC BY 4.0 for the collection")
    info = validate_object(data, series_uid, int(file_size), dicom_sha256)
    print(f"valid contours={len(info['contours'])} x_values={len(info['xs'])} "
          f"dicom_sha256={hashlib.sha256(data).hexdigest()}")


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


def _synthetic(explicit: bool, undef: bool, rois) -> bytes:
    ts = EXPLICIT_LE if explicit else IMPLICIT_LE
    meta_body = _el((0x0002, 0x0010), b"UI", _pad(ts, nul=True), True)
    meta = _el((0x0002, 0x0000), b"UL", struct.pack("<I", len(meta_body)), True) + meta_body
    ds = b""
    ds += _el(T_SOP_CLASS, b"UI", _pad(RTSTRUCT_SOP_CLASS, nul=True), explicit)
    ds += _el(T_MODALITY, b"CS", _pad("RTSTRUCT"), explicit)
    ds += _el(T_MANUFACTURER, b"LO", _pad(EXPECT_MANUFACTURER), explicit)
    ds += _el(T_MODEL, b"LO", _pad(EXPECT_MODEL), explicit)
    ds += _el(T_SOFTWARE, b"LO", _pad(EXPECT_SOFTWARE), explicit)
    ds += _el(T_SERIES_UID, b"UI", _pad("1.2.3.4", nul=True), explicit)
    ds += _seq((0x3006, 0x0010), [_item(_el((0x0020, 0x0052), b"UI", _pad("1.2.3", nul=True), explicit)
                                        + _seq((0x3006, 0x0012), [_item(b"", True)], explicit, True), True)],
               explicit, True)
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
        roi_items.append(_item(body, not undef))
    ds += _seq(T_ROI_CONTOUR_SEQ, roi_items, explicit, undef)
    ds += _el((0x300E, 0x0002), b"CS", _pad("APPROVED"), explicit)
    return b"\x00" * 128 + b"DICM" + meta + ds


def selftest() -> None:
    rois = [
        (1, [("CLOSED_PLANAR", ["-88.33", "-9.07", "-309.4", "-87.4", " -8.96 ", "-309.4", "12", "2", "-309.4"]),
             ("CLOSED_PLANAR", ["0.1", "5.0", "-13.25"] * 2)]),
        (2, [("CLOSED_PLANAR", ["-1", "-2", "3", "4.05", "5", "3", "6.7", "7", "3"])]),
    ]
    expect = []
    for _r, cs in rois:
        for _k, pts in cs:
            expect.extend(float(p.strip()) for p in pts[0::3])
    n = 0
    for explicit in (False, True):
        for undef in (False, True):
            data = _synthetic(explicit, undef, rois)
            info = extract(data)
            assert list(info["xs"]) == expect, (explicit, undef, list(info["xs"]))
            assert [r["ref_roi"] for r in info["rois"]] == [1, 2]
            assert info["manufacturer"] == EXPECT_MANUFACTURER and info["model"] == EXPECT_MODEL
            assert len(info["contours"]) == 3
            assert info["x_decimals"] == {2: 2, 1: 4, 0: 2}, info["x_decimals"]
            validate_object(data, "1.2.3.4", len(data))
            n += 1
    for bad, why in (
        ([(1, [("CLOSED_PLANAR", ["1", "2", "3", "4", "5", "6"])])], "z"),
        ([(1, [("CLOSED_PLANAR", ["1", "2", "3", "4"])])], "mod3"),
        ([(1, [("CLOSED_PLANAR", ["1", "2", "3", "", "5", "3"])])], "empty"),
    ):
        try:
            extract(_synthetic(False, True, bad))
            raise AssertionError(f"{why} check did not fire")
        except DicomError:
            pass
    trunc = _synthetic(True, False, rois)[:-40]
    try:
        extract(trunc)
        raise AssertionError("truncation not detected")
    except (DicomError, struct.error):
        pass
    assert struct.pack("<d", float("-88.33")) == struct.pack("<d", -88.33)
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
            data = load_dicom_bytes(Path(p))
            info = extract(data)
            xs = info["xs"]
            print(json.dumps({
                "file": p, "ts": info["transfer_syntax"], "modality": info["modality"],
                "manufacturer": info["manufacturer"], "model": info["model"], "software": info["software"],
                "rois": len(info["rois"]), "contours": len(info["contours"]), "x_values": len(xs),
                "x_distinct": len(set(xs)), "x_min": min(xs), "x_max": max(xs), "geoms": info["geoms"],
                "x_decimals": info["x_decimals"], "dicom_sha256": hashlib.sha256(data).hexdigest(),
            }))
        return 0
    raise SystemExit(__doc__)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
