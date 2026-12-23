#!/usr/bin/env python3
"""Minimal pure-stdlib reader for the uncompressed single-frame DICOM VL Whole
Slide Microscopy instances of the NCI Imaging Data Commons HTAN-WUSTL Imaging
Mass Cytometry (IMC) series (PixelMed TIFFToDicom, Part-10, explicit VR little
endian, native OW PixelData).

It walks the dataset element by element (defined- and undefined-length
sequences and items) up to the top-level PixelData element (7FE0,0010), keeps
the attributes the recipe checks, and records the byte offset and length of the
native PixelData value plus every top-level element that follows it (the
PixelMed files end with a (FFFC,FFFC) DataSetTrailingPadding element).

Subcommands:
  selftest                  parse synthetic instances and check fields/rejections
  header <file>             parse a file (or header prefix) and print fields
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
TRAILING_PADDING = (0xFFFC, 0xFFFC)
EXPLICIT_LE = "1.2.840.10008.1.2.1"
WSI_SOP_CLASS = "1.2.840.10008.5.1.4.1.1.77.1.6"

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
            raise DicomError("data too short (need byte %d, have %d)" % (pos + k, self.n))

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


def parse(buf, full=False):
    """Parse a Part-10 buffer up to PixelData. With full=True the buffer must be
    the whole object: the PixelData value must fit and the elements after it
    are listed in out['after_pixel'] as (tag, vr, length)."""
    if len(buf) < 132 or bytes(buf[128:132]) != b"DICM":
        raise DicomError("missing DICM preamble")
    out = {"optical_paths": []}
    pix = {}

    def sink(path, tag, vr, vpos, length, raw):
        if tag == PIXEL_DATA and not path:
            pix.update(offset=vpos, length=length, vr=vr.decode() if vr else None)
            return
        if not path and tag in TOP:
            out[TOP[tag]] = _decode(vr, raw)
            return
        if path and path[0] == OPTICAL_PATH_SEQ:
            item = path[1] if len(path) > 1 else 0
            while len(out["optical_paths"]) <= item:
                out["optical_paths"].append({})
            if len(path) == 2 and tag == OPTICAL_PATH_ID:
                out["optical_paths"][item]["OpticalPathIdentifier"] = _decode(vr, raw)
            elif len(path) == 2 and tag == OPTICAL_PATH_DESC:
                out["optical_paths"][item]["OpticalPathDescription"] = _decode(vr, raw)

    w = Walker(memoryview(buf))
    w.walk(132, None, 0, sink, ())
    if "offset" not in pix:
        raise DicomError("PixelData not reached")
    out["pixel_offset"] = pix["offset"]
    out["pixel_length"] = pix["length"]
    out["pixel_vr"] = pix["vr"]
    if full:
        pos = pix["offset"] + pix["length"]
        if pos > len(buf):
            raise DicomError("PixelData runs past end of object (%d > %d)" % (pos, len(buf)))
        after = []
        while pos < len(buf):
            tag, vr, vpos, length = w.element(pos)
            if length == UNDEF or vpos + length > len(buf):
                raise DicomError("malformed element after PixelData at %d" % pos)
            after.append((tag, vr.decode() if vr else None, length))
            pos = vpos + length
        out["after_pixel"] = after
    return out


def scalar(v):
    return v[0] if isinstance(v, list) and len(v) == 1 else v


def check_imc_instance(h, size=None, expect=None):
    """Raise DicomError unless h is a native, unsigned 16-bit, single-sample,
    single-frame MONOCHROME2 PixelMed IMC channel instance whose OW PixelData is
    exactly Rows x Columns x 2 bytes. With `size` (whole-object length, requires
    parse(full=True)), PixelData plus an optional trailing padding element must
    end exactly at the end of the object. `expect` pins further attributes."""
    def eq(name, want):
        got = scalar(h.get(name))
        if got != want:
            raise DicomError("%s=%r, expected %r" % (name, got, want))
    eq("TransferSyntaxUID", EXPLICIT_LE)
    eq("SOPClassUID", WSI_SOP_CLASS)
    it = h.get("ImageType")
    if not isinstance(it, list) or it[2:4] != ["VOLUME", "NONE"]:
        raise DicomError("ImageType=%r is not VOLUME\\NONE" % (it,))
    eq("Manufacturer", "PixelMed")
    eq("ManufacturerModelName", "com.pixelmed.convert.TIFFToDicom")
    eq("SeriesDescription", "IMC")
    eq("SamplesPerPixel", 1)
    eq("PhotometricInterpretation", "MONOCHROME2")
    eq("BitsAllocated", 16)
    eq("BitsStored", 16)
    eq("HighBit", 15)
    eq("PixelRepresentation", 0)
    nf = scalar(h.get("NumberOfFrames", [1]))
    if nf != 1:
        raise DicomError("NumberOfFrames=%r (multi-frame instances are not accepted)" % nf)
    fp = scalar(h.get("TotalPixelMatrixFocalPlanes", [1]))
    if fp != 1:
        raise DicomError("TotalPixelMatrixFocalPlanes=%r" % fp)
    rows, cols = scalar(h.get("Rows")), scalar(h.get("Columns"))
    if not isinstance(rows, int) or not isinstance(cols, int) or rows <= 0 or cols <= 0:
        raise DicomError("bad Rows/Columns %r/%r" % (rows, cols))
    # The single frame must be the whole ROI (no tiling, no padding).
    eq("TotalPixelMatrixRows", rows)
    eq("TotalPixelMatrixColumns", cols)
    if len(h.get("optical_paths", [])) != 1:
        raise DicomError("expected exactly one optical path, got %d" % len(h.get("optical_paths", [])))
    if h["pixel_vr"] != "OW":
        raise DicomError("PixelData VR %r is not OW" % h["pixel_vr"])
    if h["pixel_length"] != rows * cols * 2:
        raise DicomError("PixelData length %d != 2 x %d x %d" % (h["pixel_length"], rows, cols))
    if size is not None:
        after = h.get("after_pixel")
        if after is None:
            raise DicomError("whole-object check needs parse(full=True)")
        if any(t != TRAILING_PADDING for t, _, _ in after) or len(after) > 1:
            raise DicomError("unexpected elements after PixelData: %r" % (after,))
        tail = sum(12 + n if vr in ("OB", "OW", "UN") else 8 + n for _, vr, n in after)
        if h["pixel_offset"] + h["pixel_length"] + tail != size:
            raise DicomError("object size %d != PixelData end + trailer" % size)
    if expect:
        for k, v in expect.items():
            got = scalar(h.get(k))
            if got != v:
                raise DicomError("%s=%r, pinned %r" % (k, got, v))
    op = h["optical_paths"][0]
    return {"rows": rows, "cols": cols, "optical_path_id": op.get("OpticalPathIdentifier"),
            "optical_path_desc": op.get("OpticalPathDescription")}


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


def synthetic(rows=5, cols=7, frames=1, pix_len=None, total_rows=None, seq_undefined=True, trailer=True,
              bits_stored=16, pixels=None):
    meta = _el(0x0002, 0x0010, b"UI", EXPLICIT_LE)
    meta = _el(0x0002, 0x0000, b"UL", struct.pack("<I", len(meta))) + meta
    code = _el(0x0008, 0x0100, b"SH", "111744") + _el(0x0008, 0x0104, b"LO", "Epifluorescence illumination")
    opitem = _seq(0x0022, 0x0016, [_item(code, not seq_undefined)], seq_undefined) + _el(
        0x0048, 0x0106, b"SH", "45") + _el(0x0048, 0x0107, b"ST", "Histone H3")
    ds = b"".join([
        _el(0x0008, 0x0008, b"CS", "DERIVED\\PRIMARY\\VOLUME\\NONE"),
        _el(0x0008, 0x0016, b"UI", WSI_SOP_CLASS),
        _el(0x0008, 0x0018, b"UI", "1.2.3.4"),
        _el(0x0008, 0x0070, b"LO", "PixelMed"),
        _el(0x0008, 0x103E, b"LO", "IMC"),
        _el(0x0008, 0x1090, b"LO", "com.pixelmed.convert.TIFFToDicom"),
        _el(0x0020, 0x9311, b"CS", "TILED_FULL"),
        _el(0x0028, 0x0002, b"US", struct.pack("<H", 1)),
        _el(0x0028, 0x0004, b"CS", "MONOCHROME2"),
        _el(0x0028, 0x0008, b"IS", str(frames)),
        _el(0x0028, 0x0010, b"US", struct.pack("<H", rows)),
        _el(0x0028, 0x0011, b"US", struct.pack("<H", cols)),
        _el(0x0028, 0x0100, b"US", struct.pack("<H", 16)),
        _el(0x0028, 0x0101, b"US", struct.pack("<H", bits_stored)),
        _el(0x0028, 0x0102, b"US", struct.pack("<H", 15)),
        _el(0x0028, 0x0103, b"US", struct.pack("<H", 0)),
        _el(0x0048, 0x0006, b"UL", struct.pack("<I", cols)),
        _el(0x0048, 0x0007, b"UL", struct.pack("<I", total_rows if total_rows is not None else rows)),
        _seq(0x0048, 0x0105, [_item(opitem, seq_undefined)], not seq_undefined),
    ])
    if pixels is None:
        pixels = struct.pack("<%dH" % (rows * cols), *[(i * 37) % 1000 for i in range(rows * cols)])
    n = pix_len if pix_len is not None else len(pixels)
    head = b"\x00" * 128 + b"DICM" + meta + ds
    pix_hdr = struct.pack("<HH2sHI", 0x7FE0, 0x0010, b"OW", 0, n)
    tail = struct.pack("<HH2sHI", 0xFFFC, 0xFFFC, b"OB", 0, 10) + b"\x01" * 10 if trailer else b""
    return head + pix_hdr + pixels + tail, len(head) + len(pix_hdr), pixels


def selftest():
    for undefined in (True, False):
        for trailer in (True, False):
            buf, off, pixels = synthetic(seq_undefined=undefined, trailer=trailer)
            h = parse(buf, full=True)
            assert h["pixel_offset"] == off and h["pixel_length"] == len(pixels), h
            assert bytes(buf[off:off + len(pixels)]) == pixels
            geo = check_imc_instance(h, size=len(buf), expect={"SOPInstanceUID": "1.2.3.4"})
            assert geo == {"rows": 5, "cols": 7, "optical_path_id": "45", "optical_path_desc": "Histone H3"}, geo
            # A header prefix (not the whole object) still parses up to PixelData.
            hp = parse(buf[:off + 4])
            assert hp["pixel_offset"] == off
    bad = [
        synthetic(frames=2)[0],                      # multi-frame
        synthetic(total_rows=9)[0],                  # frame is not the whole matrix
        synthetic(bits_stored=12)[0],                # not 16 stored bits
        synthetic(pix_len=68, pixels=b"\x00" * 68)[0],  # OW length != 2*R*C
    ]
    for b in bad:
        try:
            check_imc_instance(parse(b, full=True), size=len(b))
        except DicomError:
            continue
        raise AssertionError("bad synthetic instance accepted")
    good, _, _ = synthetic()
    for b in (good[:-3], good + b"\x00" * 6, good[:300]):  # truncated, extra bytes, truncated header
        try:
            check_imc_instance(parse(b, full=True), size=len(b))
        except DicomError:
            continue
        raise AssertionError("malformed object accepted")
    print("dicom_imc selftest ok")


def main(argv):
    if not argv or argv[0] == "selftest":
        selftest()
        return 0
    if argv[0] == "header":
        with open(argv[1], "rb") as f:
            buf = f.read()
        h = parse(buf)
        h.pop("after_pixel", None)
        print(json.dumps(h, sort_keys=True))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
