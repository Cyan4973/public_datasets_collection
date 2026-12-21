#!/usr/bin/env python3
"""Minimal pure-stdlib reader for the header of an uncompressed DICOM VL Whole
Slide Microscopy instance (Part-10, explicit VR little endian), as stored in
the NCI Imaging Data Commons HTAN-HMS collection.

It walks the dataset element by element (defined- and undefined-length
sequences and items) up to the top-level PixelData element (7FE0,0010) and
returns the attributes the recipe checks, plus the byte offset and length of
the native PixelData value. Frame k of a TILED_FULL instance then occupies
bytes [pixel_offset + k*frame_bytes, pixel_offset + (k+1)*frame_bytes).

Subcommands:
  selftest                         parse a synthetic instance and check fields
  header <file> [--json]           parse a header prefix and print fields
"""
import json
import struct
import sys

LONG_VRS = {b"OB", b"OW", b"OF", b"OD", b"OL", b"OV", b"SQ", b"UC", b"UR", b"UT", b"UN"}
UNDEF = 0xFFFFFFFF
ITEM = (0xFFFE, 0xE000)
ITEM_DELIM = (0xFFFE, 0xE00D)
SEQ_DELIM = (0xFFFE, 0xE0DD)
PIXEL_DATA = (0x7FE0, 0x0010)
EXPLICIT_LE = "1.2.840.10008.1.2.1"

# Top-level attributes kept (tag -> name).
TOP = {
    (0x0002, 0x0010): "TransferSyntaxUID",
    (0x0008, 0x0008): "ImageType",
    (0x0008, 0x0016): "SOPClassUID",
    (0x0008, 0x0018): "SOPInstanceUID",
    (0x0008, 0x0070): "Manufacturer",
    (0x0008, 0x1090): "ManufacturerModelName",
    (0x0008, 0x103E): "SeriesDescription",
    (0x0010, 0x0020): "PatientID",
    (0x0020, 0x000E): "SeriesInstanceUID",
    (0x0020, 0x9311): "DimensionOrganizationType",
    (0x0028, 0x0002): "SamplesPerPixel",
    (0x0028, 0x0004): "PhotometricInterpretation",
    (0x0028, 0x0006): "PlanarConfiguration",
    (0x0028, 0x0008): "NumberOfFrames",
    (0x0028, 0x0010): "Rows",
    (0x0028, 0x0011): "Columns",
    (0x0028, 0x0100): "BitsAllocated",
    (0x0028, 0x0101): "BitsStored",
    (0x0028, 0x0102): "HighBit",
    (0x0028, 0x0103): "PixelRepresentation",
    (0x0048, 0x0006): "TotalPixelMatrixColumns",
    (0x0048, 0x0007): "TotalPixelMatrixRows",
    (0x0048, 0x0303): "TotalPixelMatrixFocalPlanes",
}
OPTICAL_PATH_SEQ = (0x0048, 0x0105)
OPTICAL_PATH_ID = (0x0048, 0x0106)
OPTICAL_PATH_DESC = (0x0048, 0x0107)
CODE_MEANING = (0x0008, 0x0104)


class DicomError(Exception):
    pass


def _decode(vr, raw):
    if vr == b"US":
        return list(struct.unpack("<%dH" % (len(raw) // 2), raw))
    if vr == b"UL":
        return list(struct.unpack("<%dI" % (len(raw) // 4), raw))
    if vr == b"SS":
        return list(struct.unpack("<%dh" % (len(raw) // 2), raw))
    if vr == b"SL":
        return list(struct.unpack("<%di" % (len(raw) // 4), raw))
    if vr == b"FL":
        return list(struct.unpack("<%df" % (len(raw) // 4), raw))
    if vr == b"FD":
        return list(struct.unpack("<%dd" % (len(raw) // 8), raw))
    if vr in (b"OB", b"OW", b"OF", b"OD", b"OL", b"OV", b"UN"):
        return None
    text = raw.decode("latin-1").rstrip("\x00 ")
    if vr == b"IS":
        return [int(x) for x in text.split("\\") if x.strip()]
    if vr == b"DS":
        return [float(x) for x in text.split("\\") if x.strip()]
    return text.split("\\") if "\\" in text else text


class Walker:
    def __init__(self, buf):
        self.buf = buf
        self.n = len(buf)

    def need(self, pos, k):
        if pos + k > self.n:
            raise DicomError("header prefix too short (need byte %d, have %d)" % (pos + k, self.n))

    def element(self, pos):
        self.need(pos, 8)
        g, e = struct.unpack_from("<HH", self.buf, pos)
        if g == 0xFFFE:
            (length,) = struct.unpack_from("<I", self.buf, pos + 4)
            return (g, e), None, pos + 8, length
        vr = bytes(self.buf[pos + 4:pos + 6])
        if not (65 <= vr[0] <= 90 and 65 <= vr[1] <= 90):
            raise DicomError("non-explicit VR %r at offset %d" % (vr, pos))
        if vr in LONG_VRS:
            self.need(pos, 12)
            (length,) = struct.unpack_from("<I", self.buf, pos + 8)
            return (g, e), vr, pos + 12, length
        (length,) = struct.unpack_from("<H", self.buf, pos + 6)
        return (g, e), vr, pos + 8, length

    def walk(self, pos, end, depth, sink, path):
        """Walk elements from pos until end (or a delimiter when end is None).
        Returns the position after the walked region."""
        while end is None or pos < end:
            tag, vr, vpos, length = self.element(pos)
            if tag == ITEM_DELIM or tag == SEQ_DELIM:
                if end is not None:
                    raise DicomError("unexpected delimiter at %d" % pos)
                return vpos
            if depth == 0 and tag == PIXEL_DATA:
                if length == UNDEF:
                    raise DicomError("encapsulated (undefined-length) PixelData is not native")
                sink(path, tag, vr, vpos, length, None)
                return None
            if vr == b"SQ":
                pos = self.sequence(vpos, length, depth, sink, path + (tag,))
                continue
            if length == UNDEF:
                raise DicomError("undefined length on non-SQ element %04X,%04X" % tag)
            self.need(vpos, length)
            sink(path, tag, vr, vpos, length, bytes(self.buf[vpos:vpos + length]))
            pos = vpos + length
        return pos

    def sequence(self, pos, length, depth, sink, path):
        end = None if length == UNDEF else pos + length
        idx = 0
        while end is None or pos < end:
            tag, _, vpos, ilen = self.element(pos)
            if tag == SEQ_DELIM:
                if end is not None:
                    raise DicomError("sequence delimiter inside defined-length SQ")
                return vpos
            if tag != ITEM:
                raise DicomError("expected item tag at %d, got %04X,%04X" % (pos, tag[0], tag[1]))
            ipath = path + (idx,)
            if ilen == UNDEF:
                pos = self.walk(vpos, None, depth + 1, sink, ipath)
            else:
                self.walk(vpos, vpos + ilen, depth + 1, sink, ipath)
                pos = vpos + ilen
            idx += 1
        return pos


def parse_header(buf):
    """Parse a Part-10 prefix that contains the start of PixelData."""
    if len(buf) < 132 or bytes(buf[128:132]) != b"DICM":
        raise DicomError("missing DICM preamble")
    out = {"optical_paths": []}
    pix = {}

    def sink(path, tag, vr, vpos, length, raw):
        if tag == PIXEL_DATA and not path:
            pix["offset"] = vpos
            pix["length"] = length
            pix["vr"] = vr.decode() if vr else None
            return
        if not path and tag in TOP:
            out[TOP[tag]] = _decode(vr, raw)
            return
        if path and path[0] == OPTICAL_PATH_SEQ:
            item = path[1] if len(path) > 1 else 0
            while len(out["optical_paths"]) <= item:
                out["optical_paths"].append({"code_meanings": []})
            op = out["optical_paths"][item]
            if len(path) == 2 and tag == OPTICAL_PATH_ID:
                op["OpticalPathIdentifier"] = _decode(vr, raw)
            elif len(path) == 2 and tag == OPTICAL_PATH_DESC:
                op["OpticalPathDescription"] = _decode(vr, raw)
            elif tag == CODE_MEANING:
                op["code_meanings"].append(_decode(vr, raw))

    w = Walker(memoryview(buf))
    end = w.walk(132, None, 0, sink, ())
    if "offset" not in pix:
        raise DicomError("PixelData not reached (end=%r)" % end)
    out["pixel_offset"] = pix["offset"]
    out["pixel_length"] = pix["length"]
    out["pixel_vr"] = pix["vr"]
    return out


def scalar(v):
    return v[0] if isinstance(v, list) and len(v) == 1 else v


def check_sm_header(h, expect=None):
    """Raise DicomError unless h is a full-resolution, native, unsigned 16-bit,
    single-sample, TILED_FULL RareCyte channel instance with a contiguous
    PixelData of NumberOfFrames x Rows x Columns x 2 bytes. `expect` may pin
    SOPInstanceUID, matrix size, frame count and pixel offset."""
    def eq(name, want):
        got = scalar(h.get(name))
        if got != want:
            raise DicomError("%s=%r, expected %r" % (name, got, want))
    eq("TransferSyntaxUID", EXPLICIT_LE)
    eq("SOPClassUID", "1.2.840.10008.5.1.4.1.1.77.1.6")
    it = h.get("ImageType")
    if not isinstance(it, list) or it[2:4] != ["VOLUME", "NONE"]:
        raise DicomError("ImageType=%r is not a full-resolution VOLUME\\NONE level" % (it,))
    eq("Manufacturer", "RareCyte")
    eq("DimensionOrganizationType", "TILED_FULL")
    eq("SamplesPerPixel", 1)
    eq("PhotometricInterpretation", "MONOCHROME2")
    eq("Rows", 1024)
    eq("Columns", 1024)
    eq("BitsAllocated", 16)
    eq("BitsStored", 16)
    eq("HighBit", 15)
    eq("PixelRepresentation", 0)
    fp = scalar(h.get("TotalPixelMatrixFocalPlanes", [1]))
    if fp != 1:
        raise DicomError("TotalPixelMatrixFocalPlanes=%r" % fp)
    if len(h.get("optical_paths", [])) != 1:
        raise DicomError("expected exactly one optical path, got %d" % len(h.get("optical_paths", [])))
    nf = scalar(h["NumberOfFrames"])
    cols = scalar(h["TotalPixelMatrixColumns"])
    rows = scalar(h["TotalPixelMatrixRows"])
    tc = -(-cols // 1024)
    tr = -(-rows // 1024)
    if nf != tc * tr:
        raise DicomError("NumberOfFrames=%d != %d x %d tiles" % (nf, tc, tr))
    if h["pixel_vr"] not in ("OW", "OB"):
        raise DicomError("PixelData VR %r" % h["pixel_vr"])
    if h["pixel_length"] != nf * 1024 * 1024 * 2:
        raise DicomError("PixelData length %d != %d frames x 2 MiB" % (h["pixel_length"], nf))
    if expect:
        for k, v in expect.items():
            got = scalar(h.get(k))
            if got != v:
                raise DicomError("%s=%r, pinned %r" % (k, got, v))
    return {"frames": nf, "tile_cols": tc, "tile_rows": tr, "cols": cols, "rows": rows}


# ---------------------------------------------------------------- self-test

def _el(g, e, vr, value):
    if isinstance(value, str):
        value = value.encode("latin-1")
        if len(value) % 2:
            value += b"\x00" if vr == b"UI" else b" "
    if vr in LONG_VRS:
        return struct.pack("<HH2sHI", g, e, vr, 0, len(value)) + value
    return struct.pack("<HH2sH", g, e, vr, len(value)) + value


def _item(body, undefined):
    if undefined:
        return struct.pack("<HHI", 0xFFFE, 0xE000, UNDEF) + body + struct.pack("<HHI", 0xFFFE, 0xE00D, 0)
    return struct.pack("<HHI", 0xFFFE, 0xE000, len(body)) + body


def _seq(g, e, items, undefined):
    body = b"".join(items)
    if undefined:
        return struct.pack("<HH2sHI", g, e, b"SQ", 0, UNDEF) + body + struct.pack("<HHI", 0xFFFE, 0xE0DD, 0)
    return struct.pack("<HH2sHI", g, e, b"SQ", 0, len(body)) + body


def synthetic(cols=2500, rows=1100, frames_override=None, pixel_rows=1024, seq_undefined=True):
    tc, tr = -(-cols // 1024), -(-rows // 1024)
    nf = frames_override if frames_override is not None else tc * tr
    meta = _el(0x0002, 0x0010, b"UI", EXPLICIT_LE)
    meta = _el(0x0002, 0x0000, b"UL", struct.pack("<I", len(meta))) + meta
    code = _el(0x0008, 0x0100, b"SH", "111744") + _el(0x0008, 0x0104, b"LO", "Epifluorescence illumination")
    opitem = (_el(0x0022, 0x0019, b"SQ", b"") if False else b"") + _seq(
        0x0022, 0x0016, [_item(code, not seq_undefined)], seq_undefined) + _el(
        0x0048, 0x0106, b"SH", "3") + _el(0x0048, 0x0107, b"ST", "CD8a eFluor 660")
    ds = b"".join([
        _el(0x0008, 0x0008, b"CS", "DERIVED\\PRIMARY\\VOLUME\\NONE"),
        _el(0x0008, 0x0016, b"UI", "1.2.840.10008.5.1.4.1.1.77.1.6"),
        _el(0x0008, 0x0018, b"UI", "1.2.3.4"),
        _el(0x0008, 0x0070, b"LO", "RareCyte"),
        _el(0x0020, 0x9311, b"CS", "TILED_FULL"),
        _el(0x0028, 0x0002, b"US", struct.pack("<H", 1)),
        _el(0x0028, 0x0004, b"CS", "MONOCHROME2"),
        _el(0x0028, 0x0008, b"IS", str(nf)),
        _el(0x0028, 0x0010, b"US", struct.pack("<H", pixel_rows)),
        _el(0x0028, 0x0011, b"US", struct.pack("<H", 1024)),
        _el(0x0028, 0x0100, b"US", struct.pack("<H", 16)),
        _el(0x0028, 0x0101, b"US", struct.pack("<H", 16)),
        _el(0x0028, 0x0102, b"US", struct.pack("<H", 15)),
        _el(0x0028, 0x0103, b"US", struct.pack("<H", 0)),
        _el(0x0048, 0x0006, b"UL", struct.pack("<I", cols)),
        _el(0x0048, 0x0007, b"UL", struct.pack("<I", rows)),
        _seq(0x0048, 0x0105, [_item(opitem, seq_undefined)], not seq_undefined),
    ])
    head = b"\x00" * 128 + b"DICM" + meta + ds
    pix_hdr = struct.pack("<HH2sHI", 0x7FE0, 0x0010, b"OW", 0, nf * 1024 * 1024 * 2)
    return head + pix_hdr, len(head) + len(pix_hdr), nf


def selftest():
    for undefined in (True, False):
        buf, off, nf = synthetic(seq_undefined=undefined)
        h = parse_header(buf + b"\x00" * 64)
        assert h["pixel_offset"] == off, (h["pixel_offset"], off)
        assert h["pixel_length"] == nf * 2097152
        geo = check_sm_header(h, {"SOPInstanceUID": "1.2.3.4"})
        assert geo == {"frames": 6, "tile_cols": 3, "tile_rows": 2, "cols": 2500, "rows": 1100}, geo
        assert h["optical_paths"][0]["OpticalPathDescription"] == "CD8a eFluor 660"
        assert h["optical_paths"][0]["code_meanings"] == ["Epifluorescence illumination"]
    bad_cases = [synthetic(frames_override=5)[0], synthetic(pixel_rows=512)[0]]
    for bad in bad_cases:
        try:
            check_sm_header(parse_header(bad))
        except DicomError:
            continue
        raise AssertionError("bad synthetic header accepted")
    try:
        parse_header(synthetic()[0][:300])
    except DicomError:
        pass
    else:
        raise AssertionError("truncated header accepted")
    print("dicom_sm selftest ok")


def main(argv):
    if not argv or argv[0] == "selftest":
        selftest()
        return 0
    if argv[0] == "header":
        with open(argv[1], "rb") as f:
            h = parse_header(f.read())
        print(json.dumps(h, indent=None if "--json" in argv else 1, sort_keys=True))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
