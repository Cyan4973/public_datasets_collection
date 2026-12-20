#!/usr/bin/env python3
"""Pure-stdlib reader for IDC Pan-Cancer-Nuclei-Seg DICOM Bulk Simple Annotations.

Parses one DICOM Part-10 file in explicit VR little endian (transfer syntax
1.2.840.10008.1.2.1) with a full element walk (sequences and items of defined
or undefined length, item/sequence delimiters), never by searching for tag
bytes. It checks the identity of the object (SOP class, modality, coordinate
type, algorithm, annotation group semantics, referenced slide), decodes the
single annotation group's PointCoordinatesData (0066,0016) OF as little-endian
float32 [x0, y0, x1, y1, ...], cross-checks LongPrimitivePointIndexList
(0066,0040) OL, and returns the de-interleaved x (column) half unchanged.

Subcommands:
  validate  FILE --slide ... --sm-series ... --columns N --rows N
            exit 0 valid, 3 structurally valid but off the integer lattice,
            1 any other violation
  selftest  (synthetic DICOM encodings, including undefined-length sequences)
"""
from __future__ import annotations

import argparse
import math
import struct
import sys
from array import array

ANN_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.91.1"
EXPLICIT_VR_LE = "1.2.840.10008.1.2.1"
LONG_VRS = {b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SQ", b"SV", b"UC", b"UN", b"UR", b"UT", b"UV"}
BULK_VRS = {b"OB", b"OD", b"OF", b"OL", b"OV", b"OW", b"SV", b"UV", b"UN"}
UNDEFINED = 0xFFFFFFFF
TAG_ITEM = (0xFFFE, 0xE000)
TAG_ITEM_END = (0xFFFE, 0xE00D)
TAG_SEQ_END = (0xFFFE, 0xE0DD)

if sys.byteorder != "little":  # array('f') / array('i') are native-endian
    raise SystemExit("this reader assumes a little-endian host")


class AnnError(Exception):
    pass


class AnnLatticeError(AnnError):
    """Structurally valid object holding at least one off-lattice coordinate."""


class Element:
    __slots__ = ("tag", "vr", "offset", "length", "value", "items")

    def __init__(self, tag, vr, offset, length, value=None, items=None):
        self.tag = tag
        self.vr = vr
        self.offset = offset  # absolute offset of the value field
        self.length = length  # value length in bytes (resolved for undefined-length SQ)
        self.value = value  # bytes for small non-bulk elements
        self.items = items  # list[dict] for SQ


def _parse_dataset(buf, pos, end, depth, until_item_end):
    """Parse elements from pos; return (dict tag->Element, new_pos).

    end is the hard bound; if until_item_end, stop at an item delimiter.
    """
    if depth > 16:
        raise AnnError("sequence nesting too deep")
    out = {}
    n = len(buf)
    while pos < end:
        if pos + 8 > n:
            raise AnnError(f"truncated element header at {pos}")
        group, elem = struct.unpack_from("<HH", buf, pos)
        tag = (group, elem)
        if group == 0xFFFE:
            length = struct.unpack_from("<I", buf, pos + 4)[0]
            if tag == TAG_ITEM_END and until_item_end:
                if length != 0:
                    raise AnnError("item delimiter with nonzero length")
                return out, pos + 8
            raise AnnError(f"unexpected delimiter {group:04X},{elem:04X} at {pos}")
        vr = bytes(buf[pos + 4 : pos + 6])
        if vr in LONG_VRS:
            if buf[pos + 6 : pos + 8] != b"\x00\x00":
                raise AnnError(f"nonzero reserved bytes for {vr!r} at {pos}")
            length = struct.unpack_from("<I", buf, pos + 8)[0]
            vpos = pos + 12
        else:
            if not (65 <= vr[0] <= 90 and 65 <= vr[1] <= 90):
                raise AnnError(f"invalid VR {vr!r} at {pos} (not explicit VR LE?)")
            length = struct.unpack_from("<H", buf, pos + 6)[0]
            vpos = pos + 8
        if tag in out:
            raise AnnError(f"duplicate tag {group:04X},{elem:04X}")
        if vr == b"SQ":
            items, after = _parse_sequence(buf, vpos, length, end, depth)
            out[tag] = Element(tag, vr, vpos, after - vpos, items=items)
            pos = after
            continue
        if length == UNDEFINED:
            raise AnnError(f"undefined length for non-sequence {group:04X},{elem:04X} VR {vr!r}")
        if vpos + length > end or vpos + length > n:
            raise AnnError(f"element {group:04X},{elem:04X} overruns its container")
        value = None if (vr in BULK_VRS and length > 4096) else bytes(buf[vpos : vpos + length])
        out[tag] = Element(tag, vr, vpos, length, value=value)
        pos = vpos + length
    if until_item_end:
        raise AnnError("undefined-length item without delimiter")
    if pos != end:
        raise AnnError("dataset overruns its container")
    return out, pos


def _parse_sequence(buf, pos, length, outer_end, depth):
    items = []
    undefined = length == UNDEFINED
    end = outer_end if undefined else pos + length
    if end > outer_end:
        raise AnnError("sequence overruns its container")
    while True:
        if not undefined and pos == end:
            return items, pos
        if pos + 8 > end:
            raise AnnError("truncated sequence")
        group, elem = struct.unpack_from("<HH", buf, pos)
        ilen = struct.unpack_from("<I", buf, pos + 4)[0]
        if (group, elem) == TAG_SEQ_END:
            if not undefined or ilen != 0:
                raise AnnError("misplaced sequence delimiter")
            return items, pos + 8
        if (group, elem) != TAG_ITEM:
            raise AnnError(f"expected item tag in sequence at {pos}")
        if ilen == UNDEFINED:
            ds, pos = _parse_dataset(buf, pos + 8, end, depth + 1, True)
        else:
            if pos + 8 + ilen > end:
                raise AnnError("item overruns its sequence")
            ds, pos = _parse_dataset(buf, pos + 8, pos + 8 + ilen, depth + 1, False)
        items.append(ds)


def parse_part10(buf):
    if len(buf) < 132 or buf[128:132] != b"DICM":
        raise AnnError("missing DICM Part-10 preamble")
    meta, pos = {}, 132
    # File meta group (0002) is always explicit VR LE; parse until the group changes.
    while pos + 8 <= len(buf) and struct.unpack_from("<H", buf, pos)[0] == 0x0002:
        ds, pos = _parse_one(buf, pos)
        meta.update(ds)
    ts = text(meta.get((0x0002, 0x0010)))
    if ts != EXPLICIT_VR_LE:
        raise AnnError(f"unsupported transfer syntax {ts!r}")
    dataset, _ = _parse_dataset(buf, pos, len(buf), 0, False)
    return meta, dataset


def _parse_one(buf, pos):
    """Parse exactly one element (used for the file meta group)."""
    vr = bytes(buf[pos + 4 : pos + 6])
    if vr in LONG_VRS:
        length = struct.unpack_from("<I", buf, pos + 8)[0]
        end = pos + 12 + length
    else:
        length = struct.unpack_from("<H", buf, pos + 6)[0]
        end = pos + 8 + length
    if length == UNDEFINED or end > len(buf):
        raise AnnError("bad file meta element")
    return _parse_dataset(buf, pos, end, 0, False)


def text(el):
    if el is None or el.value is None:
        return None
    return el.value.decode("ascii", "strict").rstrip("\x00 ").strip()


def require(cond, msg):
    if not cond:
        raise AnnError(msg)


def decode_ann(buf, *, slide, sm_series, columns, rows):
    """Validate one Pan-Cancer-Nuclei-Seg ANN object; return (x array('f'), info)."""
    meta, ds = parse_part10(buf)
    require(text(meta.get((0x0002, 0x0002))) == ANN_SOP_CLASS, "media storage SOP class is not ANN")
    require(text(ds.get((0x0008, 0x0016))) == ANN_SOP_CLASS, "SOPClassUID is not Microscopy Bulk Simple Annotations")
    require(text(ds.get((0x0008, 0x0060))) == "ANN", "Modality is not ANN")
    require(text(ds.get((0x0008, 0x0070))) == "Stony Brook University", "unexpected Manufacturer")
    require(text(ds.get((0x0008, 0x1090))) == "Pan-Cancer-Nuclei-Seg", "unexpected ManufacturerModelName")
    require(text(ds.get((0x0040, 0x0512))) == slide, f"ContainerIdentifier is not {slide}")
    ref = ds.get((0x0008, 0x1115))
    require(ref is not None and len(ref.items) == 1, "expected one ReferencedSeriesSequence item")
    require(text(ref.items[0].get((0x0020, 0x000E))) == sm_series, "referenced slide series UID mismatch")
    require(text(ds.get((0x006A, 0x0001))) == "2D", "AnnotationCoordinateType is not 2D")
    groups = ds.get((0x006A, 0x0002))
    require(groups is not None and len(groups.items) == 1, "expected exactly one AnnotationGroupSequence item")
    g = groups.items[0]
    require((0x0066, 0x0022) not in g, "DoublePointCoordinatesData present; float32 OF expected")
    require(text(g.get((0x0070, 0x0023))) == "POLYGON", "GraphicType is not POLYGON")
    require(text(g.get((0x006A, 0x0005))) == "Nuclei", "AnnotationGroupLabel is not Nuclei")
    require(text(g.get((0x006A, 0x0007))) == "AUTOMATIC", "AnnotationGroupGenerationType is not AUTOMATIC")
    alg = g.get((0x006A, 0x0008))
    require(alg is not None and len(alg.items) == 1, "expected one AnnotationGroupAlgorithmIdentification item")
    require(text(alg.items[0].get((0x0066, 0x0036))) == "Pan-Cancer-Nuclei-Seg", "AlgorithmName mismatch")
    of = g.get((0x0066, 0x0016))
    ol = g.get((0x0066, 0x0040))
    nann_el = g.get((0x006A, 0x000C))
    require(of is not None and of.vr == b"OF", "PointCoordinatesData OF missing")
    require(ol is not None and ol.vr == b"OL", "LongPrimitivePointIndexList OL missing")
    require(nann_el is not None and nann_el.vr == b"UL" and len(nann_el.value) == 4, "NumberOfAnnotations missing")
    n_ann = struct.unpack("<I", nann_el.value)[0]
    require(of.length > 0 and of.length % 8 == 0, "OF length is not a whole number of (x, y) pairs")
    require(ol.length == 4 * n_ann and n_ann > 0, "OL length does not match NumberOfAnnotations")

    coords = array("f")
    coords.frombytes(bytes(buf[of.offset : of.offset + of.length]))
    nfloat = len(coords)
    offsets = array("i")
    offsets.frombytes(bytes(buf[ol.offset : ol.offset + ol.length]))
    require(offsets[0] == 1, "first polygon offset is not 1")
    prev = None
    min_vertices = None
    for o in offsets:
        require(o % 2 == 1, "polygon offset does not point at an x component")
        require(o <= nfloat, "polygon offset beyond PointCoordinatesData")
        if prev is not None:
            nv = (o - prev) // 2
            require(nv >= 3, "polygon with fewer than 3 vertices")
            min_vertices = nv if min_vertices is None else min(min_vertices, nv)
        prev = o
    require((nfloat + 1 - prev) // 2 >= 3, "last polygon has fewer than 3 vertices")

    xs = coords[0::2]
    ys = coords[1::2]
    # Integer lattice + finiteness: int() raises on NaN/inf; the float32 round trip must be exact.
    try:
        xi = array("f", map(int, xs))
        yi = array("f", map(int, ys))
    except (ValueError, OverflowError):
        raise AnnError("non-finite coordinate") from None
    for name, got, want in (("x", xs, xi), ("y", ys, yi)):
        if got != want:
            bad = [i for i in range(len(got)) if got[i] != want[i]]
            raise AnnLatticeError(
                f"{name} is not on the integer pixel lattice: {len(bad)} of {len(got)} values, "
                f"vertex index {bad[0]}..{bad[-1]}"
            )
    xmin, xmax, ymin, ymax = min(xs), max(xs), min(ys), max(ys)
    require(0 <= xmin and xmax <= columns, f"x outside [0, {columns}]: {xmin}..{xmax}")
    require(0 <= ymin and ymax <= rows, f"y outside [0, {rows}]: {ymin}..{ymax}")
    info = {
        "polygon_count": n_ann,
        "vertex_count": len(xs),
        "x_min": xmin,
        "x_max": xmax,
        "x_distinct_estimate": len(set(xs[: 1 << 20])),
        "y_min": ymin,
        "y_max": ymax,
        "point_coordinates_offset": of.offset,
        "point_coordinates_bytes": of.length,
    }
    return xs, info


# ------------------------------------------------------------------ self-test


def _el(group, elem, vr, payload, undefined=False):
    head = struct.pack("<HH", group, elem) + vr
    if vr in LONG_VRS:
        return head + b"\x00\x00" + struct.pack("<I", UNDEFINED if undefined else len(payload)) + payload
    return head + struct.pack("<H", len(payload)) + payload


def _txt(s, pad=b" "):
    b = s.encode()
    return b + (pad if len(b) % 2 else b"")


def _item(payload, undefined):
    if undefined:
        return struct.pack("<HHI", 0xFFFE, 0xE000, UNDEFINED) + payload + struct.pack("<HHI", 0xFFFE, 0xE00D, 0)
    return struct.pack("<HHI", 0xFFFE, 0xE000, len(payload)) + payload


def _sq(group, elem, items, undefined):
    body = b"".join(_item(i, undefined) for i in items)
    if undefined:
        return _el(group, elem, b"SQ", body + struct.pack("<HHI", 0xFFFE, 0xE0DD, 0), undefined=True)
    return _el(group, elem, b"SQ", body)


def synth(points, offsets, undefined=False, ts=EXPLICIT_VR_LE, double=False, label="Nuclei", extra_items=0):
    uid = "1.2.3.4"
    meta_body = _el(0x0002, 0x0002, b"UI", _txt(ANN_SOP_CLASS, b"\x00")) + _el(0x0002, 0x0010, b"UI", _txt(ts, b"\x00"))
    meta = _el(0x0002, 0x0000, b"UL", struct.pack("<I", len(meta_body))) + meta_body
    of = array("f", points).tobytes()
    ol = array("i", offsets).tobytes()
    alg = _el(0x0066, 0x0036, b"LO", _txt("Pan-Cancer-Nuclei-Seg"))
    group = (
        _el(0x0040, 0xA180, b"US", struct.pack("<H", 1))
        + (_el(0x0066, 0x0016, b"OF", of) if not double else _el(0x0066, 0x0022, b"OD", array("d", points).tobytes()))
        + _el(0x0066, 0x0040, b"OL", ol)
        + _el(0x006A, 0x0005, b"LO", _txt(label))
        + _el(0x006A, 0x0007, b"CS", _txt("AUTOMATIC"))
        + _sq(0x006A, 0x0008, [alg], undefined)
        + _el(0x006A, 0x000C, b"UL", struct.pack("<I", len(offsets)))
        + _el(0x0070, 0x0023, b"CS", _txt("POLYGON"))
    )
    ds = (
        _el(0x0008, 0x0016, b"UI", _txt(ANN_SOP_CLASS, b"\x00"))
        + _el(0x0008, 0x0060, b"CS", _txt("ANN"))
        + _el(0x0008, 0x0070, b"LO", _txt("Stony Brook University"))
        + _sq(0x0008, 0x1115, [_el(0x0020, 0x000E, b"UI", _txt(uid, b"\x00"))], undefined)
        + _el(0x0008, 0x1090, b"LO", _txt("Pan-Cancer-Nuclei-Seg"))
        + _el(0x0040, 0x0512, b"LO", _txt("TCGA-XX-0000-01Z-00-DX1"))
        + _el(0x006A, 0x0001, b"CS", _txt("2D"))
        + _sq(0x006A, 0x0002, [group] * (1 + extra_items), undefined)
    )
    return b"\x00" * 128 + b"DICM" + meta + ds


def selftest():
    pts = [10, 20, 11, 20, 11, 21, 10, 21, 50, 60, 52, 61, 51, 63]
    offs = [1, 9]
    kw = dict(slide="TCGA-XX-0000-01Z-00-DX1", sm_series="1.2.3.4", columns=100, rows=100)
    for undefined in (False, True):
        xs, info = decode_ann(synth(pts, offs, undefined=undefined), **kw)
        assert list(xs) == pts[0::2], xs
        assert info["polygon_count"] == 2 and info["vertex_count"] == 7
    bad = [
        ("double", synth(pts, offs, double=True)),
        ("lattice", synth([p + (0.5 if i == 4 else 0) for i, p in enumerate(pts)], offs)),
        ("nan", synth([float("nan") if i == 2 else p for i, p in enumerate(pts)], offs)),
        ("range", synth([p * 10 for p in pts], offs)),
        ("offset_even", synth(pts, [1, 8])),
        ("offset_short", synth(pts, [1, 3])),
        ("label", synth(pts, offs, label="Tumor")),
        ("two_groups", synth(pts, offs, extra_items=1)),
        ("implicit_ts", synth(pts, offs, ts="1.2.840.10008.1.2")),
        ("truncated", synth(pts, offs)[:-6]),
    ]
    for name, blob in bad:
        try:
            decode_ann(blob, **kw)
        except AnnError as exc:
            # Only the lattice case may be classified as an off-lattice exclusion.
            assert isinstance(exc, AnnLatticeError) == (name == "lattice"), (name, exc)
            continue
        raise AssertionError(f"selftest: {name} was not rejected")
    print("ann_dicom selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("file")
    v.add_argument("--slide", required=True)
    v.add_argument("--sm-series", required=True)
    v.add_argument("--columns", type=int, required=True)
    v.add_argument("--rows", type=int, required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
        return 0
    with open(a.file, "rb") as fh:
        buf = fh.read()
    try:
        xs, info = decode_ann(buf, slide=a.slide, sm_series=a.sm_series, columns=a.columns, rows=a.rows)
    except AnnLatticeError as exc:
        print(f"OFF_LATTICE {a.file}: {exc}", file=sys.stderr)
        return 3
    except AnnError as exc:
        print(f"INVALID {a.file}: {exc}", file=sys.stderr)
        return 1
    print(f"valid {a.slide} polygons={info['polygon_count']} vertices={info['vertex_count']} x={info['x_min']:.0f}..{info['x_max']:.0f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
