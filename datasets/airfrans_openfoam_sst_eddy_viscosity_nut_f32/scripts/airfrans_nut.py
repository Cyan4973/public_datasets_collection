#!/usr/bin/env python3
"""AirfRANS internal-mesh (z=0.5 slice) `nut` extractor (pure standard library).

The AirfRANS dataset is one 10,029,067,577-byte ZIP64 archive
(https://data.isir.upmc.fr/extrality/NeurIPS_2022/Dataset.zip). Each of its
1000 simulations has one `<sim>_internal.vtu` member (deflate, ~9-11 MB
compressed). Each VTU is VTK XML UnstructuredGrid, LittleEndian,
header_type UInt32, compressor vtkZLibDataCompressor, inline base64 binary
arrays; `nut` is the first PointData DataArray, so a bounded compressed prefix
of the member is enough to inflate the complete `nut` array.

Subcommands
  selftest        synthetic VTU/zip tests of both decoders
  select          parse the central directory tail + manifest.json window and
                  print selection.tsv (scarce_train then full_test)
  check-meta      re-derive the selection from freshly fetched metadata and
                  require it to equal selection.tsv; check HTTP identity
  plan            print "seq member_offset initial_end hard_end" for download.sh
  append-chunk    validate one 206 range response and append it to a prefix
  check-prefix    exit 0 if the prefix holds a complete valid nut array,
                  3 if more compressed bytes are needed, 1 on fatal errors
  check-download  re-validate every prefix (all must be complete)
  build           emit samples + samples.jsonl
  verify          independent re-derivation and consistency checks
"""
from __future__ import annotations

import argparse
import array
import base64
import binascii
import hashlib
import json
import math
import os
import random
import re
import struct
import sys
import zlib

DATASET_ID = "airfrans_openfoam_sst_eddy_viscosity_nut_f32"
SERIES_ID = "airfrans_internal_nut_f32"
ZIP_URL = "https://data.isir.upmc.fr/extrality/NeurIPS_2022/Dataset.zip"
ZIP_SIZE = 10029067577
ZIP_ETAG = '"62f519b5-255c76d39"'
CD_OFFSET = 10028357899
CD_SIZE = 709580
CD_ENTRIES = 4002
MANIFEST_MEMBER = "Dataset/manifest.json"
MANIFEST_OFFSET = 7116041142
MANIFEST_CSIZE = 42769
MANIFEST_USIZE = 187191
MANIFEST_CRC = 2444851596
MANIFEST_WINDOW = 30 + len(MANIFEST_MEMBER) + 28 + MANIFEST_CSIZE  # local header + data
SPLITS = ("scarce_train", "full_test")
SELECTION_HEADER = ["seq", "split", "sim", "member", "local_offset", "csize", "usize", "crc32"]
INITIAL_FRACTION = 0.05  # nut closes at ~3.8-4.3% of the member uncompressed size (3 probes)
INITIAL_SLACK = 65536
CHUNK = 524288
GUARD = 10.0  # |nut| decode-garbage guard in m^2/s (observed per-simulation max 4.1e-3 to 7.7e-2); not a physics filter
MIN_DISTINCT_FRACTION = 0.05

EXIT_NEED_MORE = 3


class NeedMore(Exception):
    pass


class Fatal(Exception):
    pass


# --------------------------------------------------------------------------
# ZIP metadata


def parse_central_directory(tail: bytes) -> dict:
    """tail = bytes [CD_OFFSET, ZIP_SIZE). Returns name -> entry dict."""
    if len(tail) != ZIP_SIZE - CD_OFFSET:
        raise Fatal(f"tail has {len(tail)} bytes, want {ZIP_SIZE - CD_OFFSET}")
    p = tail.rfind(b"PK\x06\x06")
    if p < 0:
        raise Fatal("zip64 end of central directory record not found")
    (_sig, _sz, _vm, _vn, _dn, _ds, _ne1, ne, cds, cdo) = struct.unpack("<IQHHIIQQQQ", tail[p:p + 56])
    if (ne, cds, cdo) != (CD_ENTRIES, CD_SIZE, CD_OFFSET):
        raise Fatal(f"zip64 EOCD mismatch: entries={ne} cdsize={cds} cdoff={cdo}")
    if tail[-22:-18] != b"PK\x05\x06":
        raise Fatal("end of central directory record not at archive end")
    entries = {}
    i = 0
    while i < cds:
        h = struct.unpack("<IHHHHHHIIIHHHHHII", tail[i:i + 46])
        if h[0] != 0x02014B50:
            raise Fatal(f"bad central directory signature at {i}")
        meth, crc, cs, us = h[4], h[7], h[8], h[9]
        nl, el, cl, lo = h[10], h[11], h[12], h[16]
        name = tail[i + 46:i + 46 + nl].decode("utf-8")
        ex = tail[i + 46 + nl:i + 46 + nl + el]
        j = 0
        while j + 4 <= len(ex):
            tid, tl = struct.unpack("<HH", ex[j:j + 4])
            d = ex[j + 4:j + 4 + tl]
            if tid == 1:
                k = 0
                if us == 0xFFFFFFFF:
                    us = struct.unpack("<Q", d[k:k + 8])[0]; k += 8
                if cs == 0xFFFFFFFF:
                    cs = struct.unpack("<Q", d[k:k + 8])[0]; k += 8
                if lo == 0xFFFFFFFF:
                    lo = struct.unpack("<Q", d[k:k + 8])[0]; k += 8
            j += 4 + tl
        if name in entries:
            raise Fatal(f"duplicate member {name}")
        entries[name] = {"method": meth, "crc32": crc, "csize": cs, "usize": us, "local_offset": lo}
        i += 46 + nl + el + cl
    if len(entries) != CD_ENTRIES:
        raise Fatal(f"central directory has {len(entries)} entries, want {CD_ENTRIES}")
    return entries


def parse_local_header(buf: bytes, member: str, crc: int, csize: int, usize: int) -> int:
    """Validate a local file header against pinned values; return data offset."""
    if len(buf) < 30:
        raise NeedMore("local header incomplete")
    h = struct.unpack("<IHHHHHIIIHH", buf[:30])
    if h[0] != 0x04034B50:
        raise Fatal("local file header signature mismatch")
    flags, meth = h[2], h[3]
    nl, el = h[9], h[10]
    if len(buf) < 30 + nl + el:
        raise NeedMore("local header name/extra incomplete")
    name = buf[30:30 + nl].decode("utf-8")
    if name != member:
        raise Fatal(f"local header name {name!r} != {member!r}")
    if meth != 8:
        raise Fatal(f"{member}: method {meth}, want deflate (8)")
    if flags & 0x0008:
        raise Fatal(f"{member}: data descriptor flag set; sizes not in local header")
    lcrc, lcs, lus = h[6], h[7], h[8]
    ex = buf[30 + nl:30 + nl + el]
    j = 0
    while j + 4 <= len(ex):
        tid, tl = struct.unpack("<HH", ex[j:j + 4])
        d = ex[j + 4:j + 4 + tl]
        if tid == 1:
            k = 0
            if lus == 0xFFFFFFFF:
                lus = struct.unpack("<Q", d[k:k + 8])[0]; k += 8
            if lcs == 0xFFFFFFFF:
                lcs = struct.unpack("<Q", d[k:k + 8])[0]; k += 8
        j += 4 + tl
    if (lcrc, lcs, lus) != (crc, csize, usize):
        raise Fatal(f"{member}: local header crc/csize/usize {(lcrc, lcs, lus)} != pinned {(crc, csize, usize)}")
    return 30 + nl + el


def read_manifest_window(buf: bytes) -> dict:
    if len(buf) != MANIFEST_WINDOW:
        raise Fatal(f"manifest window has {len(buf)} bytes, want {MANIFEST_WINDOW}")
    off = parse_local_header(buf, MANIFEST_MEMBER, MANIFEST_CRC, MANIFEST_CSIZE, MANIFEST_USIZE)
    raw = zlib.decompressobj(-15).decompress(buf[off:off + MANIFEST_CSIZE])
    if len(raw) != MANIFEST_USIZE or zlib.crc32(raw) != MANIFEST_CRC:
        raise Fatal("manifest.json size/CRC32 mismatch")
    return json.loads(raw)


def derive_selection(entries: dict, manifest: dict) -> list:
    ft, st, te = manifest["full_train"], manifest["scarce_train"], manifest["full_test"]
    if len(ft) != 800 or len(st) != 200 or len(te) != 200:
        raise Fatal("unexpected split sizes")
    if not set(st) <= set(ft) or set(st) & set(te) or len(set(ft) | set(te)) != 1000:
        raise Fatal("unexpected split relations")
    rows = []
    seq = 0
    for split in SPLITS:
        for sim in manifest[split]:
            member = f"Dataset/{sim}/{sim}_internal.vtu"
            e = entries.get(member)
            if e is None:
                raise Fatal(f"member missing from archive: {member}")
            if e["method"] != 8:
                raise Fatal(f"{member} not deflated")
            rows.append({"seq": seq, "split": split, "sim": sim, "member": member,
                         "local_offset": e["local_offset"], "csize": e["csize"],
                         "usize": e["usize"], "crc32": e["crc32"]})
            seq += 1
    if len({r["sim"] for r in rows}) != len(rows):
        raise Fatal("duplicate simulations in selection")
    return rows


def selection_tsv(rows: list) -> str:
    out = ["\t".join(SELECTION_HEADER)]
    for r in rows:
        out.append("\t".join(str(r[k]) for k in SELECTION_HEADER))
    return "\n".join(out) + "\n"


def load_selection(path: str) -> list:
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != SELECTION_HEADER:
            raise Fatal(f"bad selection header {header}")
        for line in f:
            v = line.rstrip("\n").split("\t")
            r = dict(zip(SELECTION_HEADER, v))
            for k in ("seq", "local_offset", "csize", "usize", "crc32"):
                r[k] = int(r[k])
            rows.append(r)
    return rows


def check_http(path: str, start: int, end: int) -> None:
    """The final response block must be 206 with the exact Content-Range and the pinned ETag."""
    text = open(path, "rb").read().decode("latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    if not blocks:
        raise Fatal(f"{path}: empty header dump")
    last = blocks[-1].splitlines()
    status = last[0].split()
    if len(status) < 2 or status[1] != "206":
        raise Fatal(f"{path}: status line {last[0]!r}, want 206")
    hdr = {}
    for line in last[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    want_cr = f"bytes {start}-{end}/{ZIP_SIZE}"
    if hdr.get("content-range") != want_cr:
        raise Fatal(f"{path}: content-range {hdr.get('content-range')!r}, want {want_cr!r}")
    if hdr.get("etag") != ZIP_ETAG:
        raise Fatal(f"{path}: etag {hdr.get('etag')!r}, want {ZIP_ETAG!r}")


# --------------------------------------------------------------------------
# VTU nut extraction (build path)


def inflate_until_nut(buf: bytes, data_off: int, csize: int) -> bytes:
    """Incrementally inflate the member prefix until the nut DataArray closes."""
    end = min(len(buf), data_off + csize)
    d = zlib.decompressobj(-15)
    out = bytearray()
    pos = data_off
    while pos < end:
        out += d.decompress(buf[pos:min(end, pos + 65536)])
        pos += 65536
        s = out.find(b'Name="nut"')
        if s >= 0 and out.find(b"</DataArray>", s) >= 0:
            return bytes(out)
    raise NeedMore(f"nut array not closed after {end - data_off} compressed bytes")


def attr(tag: bytes, name: str):
    m = re.search(rb'\s' + name.encode() + rb'="([^"]*)"', tag)
    return m.group(1).decode() if m else None


def locate_nut(xml: bytes):
    """Return (number_of_points, base64 text) for the nut array, checking structure."""
    m = re.search(rb"<VTKFile[^>]*>", xml)
    if not m:
        raise Fatal("no VTKFile element")
    vt = m.group(0)
    for k, want in (("type", "UnstructuredGrid"), ("byte_order", "LittleEndian"),
                    ("header_type", "UInt32"), ("compressor", "vtkZLibDataCompressor")):
        if attr(vt, k) != want:
            raise Fatal(f"VTKFile {k}={attr(vt, k)!r}, want {want!r}")
    pieces = re.findall(rb"<Piece[^>]*>", xml)
    if len(pieces) != 1:
        raise Fatal(f"expected exactly one Piece before nut, found {len(pieces)}")
    npts = attr(pieces[0], "NumberOfPoints")
    if npts is None or not npts.isdigit() or int(npts) < 1000:
        raise Fatal(f"bad NumberOfPoints {npts!r}")
    npts = int(npts)
    pd = xml.find(b"<PointData", xml.find(b"<Piece"))
    if pd < 0:
        raise Fatal("no PointData element")
    da = re.compile(rb"<DataArray[^>]*>").search(xml, pd)
    if not da:
        raise Fatal("no DataArray in PointData")
    tag = da.group(0)
    if attr(tag, "Name") != "nut":
        raise Fatal(f"first PointData DataArray is {attr(tag, 'Name')!r}, not 'nut'")
    if attr(tag, "type") != "Float32" or attr(tag, "format") != "binary":
        raise Fatal(f"nut type={attr(tag, 'type')!r} format={attr(tag, 'format')!r}")
    nc = attr(tag, "NumberOfComponents")
    if nc not in (None, "1"):
        raise Fatal(f"nut NumberOfComponents={nc}")
    close = xml.find(b"</DataArray>", da.end())
    if close < 0:
        raise NeedMore("nut not closed")
    text = xml[da.end():close]
    return npts, text


def parse_block_header(hb: bytes, nblocks: int):
    hdr = struct.unpack(f"<{3 + nblocks}I", hb[:4 * (3 + nblocks)])
    nb, bs, last = hdr[0], hdr[1], hdr[2]
    return nb, bs, last, list(hdr[3:])


def inflate_blocks(data: bytes, nb: int, bs: int, last: int, csizes: list, expect: int) -> bytes:
    if sum(csizes) != len(data):
        raise Fatal(f"compressed block sizes sum {sum(csizes)} != data {len(data)}")
    out = bytearray()
    o = 0
    for i, c in enumerate(csizes):
        blk = zlib.decompress(data[o:o + c])
        o += c
        want = bs if (i < nb - 1 or last == 0) else last
        if len(blk) != want:
            raise Fatal(f"block {i}: {len(blk)} bytes, want {want}")
        out += blk
    if len(out) != expect:
        raise Fatal(f"decoded {len(out)} bytes, want {expect}")
    return bytes(out)


def decode_vtk_zlib_b64(text: bytes, expect: int) -> bytes:
    """Build decoder: separately encoded header segment, then data segment."""
    t = re.sub(rb"\s+", b"", text)
    if len(t) < 8:
        raise Fatal("nut base64 too short")
    nb = struct.unpack("<I", base64.b64decode(t[:8])[:4])[0]
    if nb < 1 or nb > 1_000_000:
        raise Fatal(f"bad block count {nb}")
    hbytes = 4 * (3 + nb)
    hlen = 4 * ((hbytes + 2) // 3)
    try:
        hb = base64.b64decode(t[:hlen], validate=True)
        data = base64.b64decode(t[hlen:], validate=True)
        nb2, bs, last, cs = parse_block_header(hb, nb)
        if sum(cs) != len(data):
            raise ValueError("segment split mismatch")
    except (ValueError, binascii.Error):
        # Fallback: header and data encoded as one base64 stream.
        allb = base64.b64decode(t, validate=True)
        nb2, bs, last, cs = parse_block_header(allb, nb)
        data = allb[hbytes:]
    if nb2 != nb or bs <= 0:
        raise Fatal("inconsistent block header")
    return inflate_blocks(data, nb, bs, last, cs, expect)


def value_stats(raw: bytes) -> dict:
    v = array.array("f")
    v.frombytes(raw)
    if sys.byteorder != "little":
        v.byteswap()
    nonfinite = sum(1 for x in v if not math.isfinite(x))
    if nonfinite:
        raise Fatal(f"{nonfinite} non-finite values")
    lo, hi = min(v), max(v)
    if max(abs(lo), abs(hi)) > GUARD:
        raise Fatal(f"value range [{lo}, {hi}] exceeds decode-garbage guard {GUARD}")
    if lo == hi:
        raise Fatal("constant field")
    words = array.array("I")
    words.frombytes(raw)
    distinct = len(set(words))
    if distinct < MIN_DISTINCT_FRACTION * len(v):
        raise Fatal(f"only {distinct} distinct values of {len(v)}")
    zeros = sum(1 for x in v if x == 0.0)
    negatives = sum(1 for x in v if x < 0.0)
    return {"min": lo, "max": hi, "distinct": distinct, "zeros": zeros, "negatives": negatives}


TIME_VALUES = (20000, 40000)  # observed solver write iterations (AoA <= 10 / > 10 deg)
TIME_VALUE_TOTALS = {20000: 315, 40000: 85}  # realized split over the 400 selected simulations


def locate_time_value(xml: bytes) -> int:
    """Build path: FieldData/DataArray Name='TimeValue' (Float32, 1 tuple) before the Piece."""
    piece = xml.find(b"<Piece")
    if piece < 0:
        raise Fatal("no Piece element")
    head = xml[:piece]
    fd = re.search(rb"<FieldData>(.*?)</FieldData>", head, re.S)
    if not fd:
        raise Fatal("no FieldData before Piece")
    hits = [m for m in re.finditer(rb"<DataArray[^>]*>", fd.group(1)) if attr(m.group(0), "Name") == "TimeValue"]
    if len(hits) != 1:
        raise Fatal(f"expected one TimeValue FieldData array, found {len(hits)}")
    tag = hits[0].group(0)
    if attr(tag, "type") != "Float32" or attr(tag, "format") != "binary" or attr(tag, "NumberOfTuples") != "1":
        raise Fatal(f"TimeValue tag {tag!r} is not a binary Float32 single tuple")
    body = fd.group(1)
    close = body.find(b"</DataArray>", hits[0].end())
    raw = decode_vtk_zlib_b64(body[hits[0].end():close], 4)
    tv = struct.unpack("<f", raw)[0]
    if not math.isfinite(tv) or tv != int(tv) or tv <= 0:
        raise Fatal(f"TimeValue {tv!r} is not a positive integer")
    for k in ("RangeMin", "RangeMax"):
        if attr(tag, k) is not None and float(attr(tag, k)) != tv:
            raise Fatal(f"TimeValue {k}={attr(tag, k)} != decoded {tv}")
    return int(tv)


def extract_record(buf: bytes, row: dict):
    """Return (number_of_points, nut bytes, time_value) on the build path."""
    off = parse_local_header(buf, row["member"], row["crc32"], row["csize"], row["usize"])
    xml = inflate_until_nut(buf, off, row["csize"])
    npts, text = locate_nut(xml)
    raw = decode_vtk_zlib_b64(text, 4 * npts)
    return npts, raw, locate_time_value(xml)


def extract_nut(buf: bytes, row: dict):
    npts, raw, _tv = extract_record(buf, row)
    return npts, raw


def angle_of_attack(sim: str) -> float:
    """AirfRANS simulation names are airFoil2D_SST_<Uinf>_<AoA deg>_<NACA parameters...>."""
    parts = sim.split("_")
    if len(parts) < 6 or parts[0] != "airFoil2D" or parts[1] != "SST":
        raise Fatal(f"unexpected simulation name {sim!r}")
    return float(parts[3])


# --------------------------------------------------------------------------
# Independent decoder (verify path): full inflate of the available prefix,
# tag-scan, quantum-wise base64 that tolerates padding anywhere.


def decode_b64_quanta(t: bytes) -> bytes:
    if len(t) % 4:
        raise Fatal("base64 text length not a multiple of 4")
    out = bytearray()
    for i in range(0, len(t), 4096):
        chunk = t[i:i + 4096]
        if b"=" not in chunk:
            out += binascii.a2b_base64(chunk)
        else:
            for j in range(0, len(chunk), 4):
                out += binascii.a2b_base64(chunk[j:j + 4])
    return bytes(out)


def independent_nut(buf: bytes, member: str) -> tuple:
    nl, el = struct.unpack("<HH", buf[26:30])
    if buf[30:30 + nl].decode() != member:
        raise Fatal("member name mismatch (verify path)")
    xml = zlib.decompressobj(-15).decompress(buf[30 + nl + el:])
    i = xml.find(b"<PointData")
    j = xml.find(b"<DataArray", i)
    k = xml.find(b">", j)
    tag = xml[j:k + 1]
    if b'Name="nut"' not in tag or b'type="Float32"' not in tag:
        raise Fatal("verify path: first PointData array is not Float32 nut")
    e = xml.find(b"</DataArray>", k)
    if e < 0:
        raise Fatal("verify path: nut not closed in prefix")
    p = xml.rfind(b"<Piece ", 0, i)
    m = re.match(rb'<Piece NumberOfPoints="(\d+)"', xml[p:p + 64])
    npts = int(m.group(1))
    t = bytes(c for c in xml[k + 1:e] if c not in b" \t\r\n")
    allb = decode_b64_quanta(t)
    nb = struct.unpack_from("<I", allb, 0)[0]
    hdr = struct.unpack_from(f"<{3 + nb}I", allb, 0)
    data = memoryview(allb)[4 * (3 + nb):]
    parts = []
    o = 0
    for c in hdr[3:]:
        parts.append(zlib.decompress(bytes(data[o:o + c])))
        o += c
    if o != len(data):
        raise Fatal("verify path: trailing compressed bytes")
    raw = b"".join(parts)
    if len(raw) != 4 * npts:
        raise Fatal(f"verify path: {len(raw)} bytes for {npts} points")
    return npts, raw


def independent_time_value(buf: bytes) -> int:
    """Verify path: plain string scan of the inflated prefix for the TimeValue field data."""
    nl, el = struct.unpack("<HH", buf[26:30])
    xml = zlib.decompressobj(-15).decompress(buf[30 + nl + el:])
    n = xml.find(b'Name="TimeValue"')
    if n < 0 or n > xml.find(b"<Piece "):
        raise Fatal("verify path: no TimeValue before Piece")
    j = xml.rfind(b"<DataArray", 0, n)
    k = xml.find(b">", n)
    if j < xml.rfind(b"<FieldData>", 0, n) or b'type="Float32"' not in xml[j:k]:
        raise Fatal("verify path: TimeValue is not a Float32 FieldData array")
    e = xml.find(b"</DataArray>", k)
    t = bytes(c for c in xml[k + 1:e] if c not in b" \t\r\n")
    allb = decode_b64_quanta(t)
    hdr = struct.unpack_from("<4I", allb, 0)
    if hdr[0] != 1 or hdr[2] not in (0, 4) or 16 + hdr[3] != len(allb):
        raise Fatal(f"verify path: unexpected TimeValue block header {hdr}")
    v = array.array("f")
    v.frombytes(zlib.decompress(allb[16:]))
    if sys.byteorder != "little":
        v.byteswap()
    if len(v) != 1 or not math.isfinite(v[0]) or v[0] != round(v[0]):
        raise Fatal(f"verify path: TimeValue {list(v)} not one integral float")
    return int(round(v[0]))


# --------------------------------------------------------------------------
# Synthetic self-test


def _vtk_b64_array(raw: bytes, blocksize: int, joint: bool) -> bytes:
    blocks = [raw[i:i + blocksize] for i in range(0, len(raw), blocksize)]
    comp = [zlib.compress(b) for b in blocks]
    last = len(blocks[-1]) if len(blocks[-1]) != blocksize else 0
    hdr = struct.pack(f"<{3 + len(blocks)}I", len(blocks), blocksize, last, *[len(c) for c in comp])
    if joint:
        return base64.b64encode(hdr + b"".join(comp))
    return base64.b64encode(hdr) + base64.b64encode(b"".join(comp))


def _synthetic_member(name: str, values: list, joint=False, blocksize=32768, first="nut",
                      vtype="Float32", npts=None, wrap=False, time_value=20000):
    raw = struct.pack(f"<{len(values)}f", *values)
    tvb64 = _vtk_b64_array(struct.pack("<f", float(time_value)), 32768, joint)
    b64 = _vtk_b64_array(raw, blocksize, joint)
    if wrap:
        b64 = b"\n".join(b64[i:i + 76] for i in range(0, len(b64), 76))
    other = _vtk_b64_array(struct.pack(f"<{len(values)}f", *[x * 3.0 + 1.0 for x in values]), blocksize, joint)
    npts = len(values) if npts is None else npts
    arrays = [(first, vtype, b64), ("p" if first == "nut" else "nut", "Float32", other)]
    body = b"".join(
        b'        <DataArray type="%s" Name="%s" format="binary" RangeMin="0" RangeMax="1">\n          %s\n        </DataArray>\n'
        % (t.encode(), n.encode(), d) for n, t, d in arrays)
    filler = base64.b64encode(random.Random(7).randbytes(200000))
    xml = (b'<?xml version="1.0"?>\n<VTKFile type="UnstructuredGrid" version="0.1" byte_order="LittleEndian" '
           b'header_type="UInt32" compressor="vtkZLibDataCompressor">\n  <UnstructuredGrid>\n    <FieldData>\n'
           b'      <DataArray type="Float32" Name="TimeValue" NumberOfTuples="1" format="binary" RangeMin="%d" RangeMax="%d">\n'
           b'        %s\n      </DataArray>\n    </FieldData>\n'
           b'    <Piece NumberOfPoints="%d" NumberOfCells="10">\n      <PointData Scalars="implicit_distance">\n'
           % (time_value, time_value, tvb64, npts)) + body + b"      </PointData>\n      <Points>" + filler + b"</Points>\n    </Piece>\n  </UnstructuredGrid>\n</VTKFile>\n"
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    comp = c.compress(xml) + c.flush()
    crc = zlib.crc32(xml)
    nm = name.encode()
    extra = struct.pack("<HH", 0x5455, 5) + b"\x03\x00\x00\x00\x00"
    lh = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 8, 0, 0, crc, len(comp), len(xml), len(nm), len(extra))
    return lh + nm + extra + comp, {"member": name, "crc32": crc, "csize": len(comp), "usize": len(xml)}, raw


def selftest() -> None:
    rng = random.Random(1234)
    vals = []
    for i in range(50000):
        r = rng.random()
        if r < 0.01:
            vals.append(0.0)
        elif r < 0.5:
            vals.append(10 ** rng.uniform(-16.5, -8))
        else:
            vals.append(10 ** rng.uniform(-6, -2))
    want = struct.pack(f"<{len(vals)}f", *vals)
    name = "Dataset/sim/sim_internal.vtu"
    for joint in (False, True):
        for bs in (32768, 4096, 200000, 50000 * 4):
            for wrap in (False, True):
                blob, row, raw = _synthetic_member(name, vals, joint=joint, blocksize=bs, wrap=wrap)
                assert raw == want
                n, got = extract_nut(blob, row)
                assert n == len(vals) and got == want, ("build decoder", joint, bs, wrap)
                n2, got2 = independent_nut(blob, name)
                assert n2 == len(vals) and got2 == want, ("verify decoder", joint, bs, wrap)
                st = value_stats(got)
                assert st["zeros"] > 0 and st["negatives"] == 0
    # padding residues: point counts with 4N mod 3 = 0, 1, 2 and odd header sizes
    for n in (3000, 3001, 3002, 3003):
        v = [10 ** rng.uniform(-12, -3) for _ in range(n)]
        for joint in (False, True):
            blob, row, raw = _synthetic_member(name, v, joint=joint, blocksize=1000)
            assert extract_nut(blob, row)[1] == raw
            assert independent_nut(blob, name)[1] == raw
    # TimeValue field data on both paths (the real archive's 40000 string is checked too)
    real40k = b'AQAAAACAAAAEAAAADAAAAA==eJxjcJBxBwABQwCk'
    assert struct.unpack("<f", decode_vtk_zlib_b64(real40k, 4))[0] == 40000.0
    for tv in (20000, 40000, 12345):
        for joint in (False, True):
            blob, row, raw = _synthetic_member(name, vals[:3000], joint=joint, time_value=tv)
            assert extract_record(blob, row)[2] == tv and independent_time_value(blob) == tv
    blob, row, raw = _synthetic_member(name, vals)
    # truncated prefix -> NeedMore; prefix long enough -> complete
    off = 30 + len(name) + 9
    cut = blob[:off + 2000]
    try:
        extract_nut(cut, row)
        raise AssertionError("truncated prefix accepted")
    except NeedMore:
        pass
    for k in range(off + 1000, len(blob), 7919):
        try:
            assert extract_nut(blob[:k], row)[1] == want
            break
        except NeedMore:
            continue
    else:
        raise AssertionError("never completed")
    # header mismatches
    for bad in ({"crc32": row["crc32"] ^ 1}, {"csize": row["csize"] + 1}, {"member": "Dataset/x/x_internal.vtu"}):
        try:
            extract_nut(blob, dict(row, **bad))
            raise AssertionError(f"accepted bad header {bad}")
        except Fatal:
            pass
    # structural failures
    cases = [dict(first="p"), dict(vtype="Float64"), dict(npts=len(vals) + 1)]
    for kw in cases:
        b2, r2, _ = _synthetic_member(name, vals, **kw)
        try:
            extract_nut(b2, r2)
            raise AssertionError(f"accepted {kw}")
        except Fatal:
            pass
    # value guards
    for badvals in ([1e-5] * 5000, [float("nan")] + vals[1:], [1e3] + vals[1:], [1e-5, 2e-5] * 2500):
        b2, r2, _ = _synthetic_member(name, badvals)
        try:
            value_stats(extract_nut(b2, r2)[1])
            raise AssertionError("accepted degenerate values")
        except Fatal:
            pass
    # central-directory + manifest round trip on a tiny synthetic structure is
    # covered by check-meta against the real (pinned) metadata.
    print("selftest ok")


# --------------------------------------------------------------------------
# Commands


def initial_end(r: dict) -> int:
    header_guess = 30 + len(r["member"]) + 64
    want = header_guess + int(INITIAL_FRACTION * r["usize"]) + INITIAL_SLACK
    return r["local_offset"] + min(want, hard_len(r)) - 1


def hard_len(r: dict) -> int:
    # local header (name + extra up to 1 KiB) + all compressed bytes; never past the archive
    return min(30 + len(r["member"]) + 1024 + r["csize"], ZIP_SIZE - r["local_offset"])


def cmd_select(a):
    entries = parse_central_directory(open(a.tail, "rb").read())
    manifest = read_manifest_window(open(a.manifest_window, "rb").read())
    sys.stdout.write(selection_tsv(derive_selection(entries, manifest)))


def cmd_check_meta(a):
    check_http(a.tail + ".http", CD_OFFSET, ZIP_SIZE - 1)
    check_http(a.manifest_window + ".http", MANIFEST_OFFSET, MANIFEST_OFFSET + MANIFEST_WINDOW - 1)
    entries = parse_central_directory(open(a.tail, "rb").read())
    manifest = read_manifest_window(open(a.manifest_window, "rb").read())
    rows = derive_selection(entries, manifest)
    if selection_tsv(rows) != open(a.selection, encoding="utf-8").read():
        raise Fatal("selection.tsv differs from the selection derived from fetched metadata")
    lic = open(a.license_page, "rb").read().decode("utf-8", "replace")
    flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", lic))
    if "Open Data Commons Open Database License (ODbL) v1.0" not in flat:
        raise Fatal("license page no longer states ODbL v1.0")
    print(f"meta ok: {len(entries)} central-directory entries, {len(rows)} selected members")


def cmd_plan(a):
    for r in load_selection(a.selection):
        print(r["seq"], r["local_offset"], initial_end(r), r["local_offset"] + hard_len(r) - 1)


def cmd_append_chunk(a):
    check_http(a.http, a.start, a.end)
    want = a.end - a.start + 1
    data = open(a.part, "rb").read()
    if len(data) != want:
        raise Fatal(f"chunk has {len(data)} bytes, want {want}")
    have = os.path.getsize(a.prefix) if os.path.exists(a.prefix) else 0
    if have != a.start - a.member_offset:
        raise Fatal(f"prefix has {have} bytes, chunk starts at member byte {a.start - a.member_offset}")
    with open(a.prefix, "ab") as f:
        f.write(data)
    os.remove(a.part)


def cmd_check_prefix(a):
    rows = {r["seq"]: r for r in load_selection(a.selection)}
    r = rows[a.seq]
    buf = open(a.prefix, "rb").read()
    try:
        npts, raw = extract_nut(buf, r)
    except NeedMore as e:
        if len(buf) >= hard_len(r):
            raise Fatal(f"seq {a.seq}: whole member fetched but {e}")
        print(f"seq {a.seq}: need more ({e})")
        sys.exit(EXIT_NEED_MORE)
    st = value_stats(raw)
    print(f"seq {a.seq}: nut complete, {npts} points, prefix {len(buf)} bytes, "
          f"range [{st['min']:.3e}, {st['max']:.3e}], zeros {st['zeros']}")


def prefix_path(download_dir: str, seq: int) -> str:
    return os.path.join(download_dir, "prefix", f"{seq:03d}.bin")


def cmd_check_download(a):
    rows = load_selection(a.selection)
    total = 0
    for r in rows:
        p = prefix_path(a.download_dir, r["seq"])
        buf = open(p, "rb").read()
        npts, raw = extract_nut(buf, r)
        value_stats(raw)
        total += len(buf)
    print(f"download ok: {len(rows)} complete nut prefixes, {total} prefix bytes")


def sample_rel(r: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{r['seq']:03d}_{r['split']}_{r['sim']}.f32"


def cmd_build(a):
    rows = load_selection(a.selection)
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for fn in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, fn))
    idx_dir = os.path.join(a.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(a.data_root, "filtered", DATASET_ID)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    index = []
    seen = {}
    tv_counts = {}
    tot_vals = tot_zero = tot_neg = 0
    for r in rows:
        buf = open(prefix_path(a.download_dir, r["seq"]), "rb").read()
        npts, raw, tv = extract_record(buf, r)
        if tv not in TIME_VALUES:
            raise Fatal(f"seq {r['seq']}: TimeValue {tv} not in {TIME_VALUES}")
        tv_counts[tv] = tv_counts.get(tv, 0) + 1
        st = value_stats(raw)
        sha = hashlib.sha256(raw).hexdigest()
        if sha in seen:
            raise Fatal(f"seq {r['seq']} duplicates seq {seen[sha]}")
        seen[sha] = r["seq"]
        rel = sample_rel(r)
        with open(os.path.join(a.data_root, rel), "wb") as f:
            f.write(raw)  # VTU byte_order LittleEndian: bytes are already LE float32
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(raw), "value_count": npts,
            "split": r["split"], "simulation": r["sim"], "source_member": r["member"],
            "source_member_crc32": r["crc32"], "number_of_points": npts,
            "time_value": tv, "angle_of_attack_deg": angle_of_attack(r["sim"]),
            "min": st["min"], "max": st["max"], "zero_count": st["zeros"],
            "negative_count": st["negatives"], "distinct_count": st["distinct"], "sha256": sha,
        })
        tot_vals += npts
        tot_zero += st["zeros"]
        tot_neg += st["negatives"]
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(x["value_count"] for x in index)
    stats = {"samples": len(index), "values": tot_vals, "bytes": 4 * tot_vals,
             "median_values": counts[len(counts) // 2], "min_values": counts[0], "max_values": counts[-1],
             "zero_values": tot_zero, "negative_values": tot_neg,
             "time_value_counts": {str(k): v for k, v in sorted(tv_counts.items())}}
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=2, sort_keys=True)
    print("build ok:", json.dumps(stats, sort_keys=True))


def cmd_verify(a):
    import tomllib
    rows = load_selection(a.selection)
    if len(rows) != 400 or [r["seq"] for r in rows] != list(range(400)):
        raise Fatal("selection must hold seq 0..399")
    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(line) for line in open(idx_path, encoding="utf-8")]
    if len(index) != len(rows):
        raise Fatal(f"index has {len(index)} rows, selection {len(rows)}")
    out_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    if sorted(os.listdir(out_dir)) != sorted(os.path.basename(sample_rel(r)) for r in rows):
        raise Fatal("sample directory contents differ from the selection")
    shas = set()
    tv_counts = {}
    agg = hashlib.sha256()
    total_bytes = 0
    for r, x in zip(rows, index):
        rel = sample_rel(r)
        if x["sample_path"] != rel or x["series_id"] != SERIES_ID or x["dataset_id"] != DATASET_ID:
            raise Fatal(f"index row mismatch for seq {r['seq']}")
        stored = open(os.path.join(a.data_root, rel), "rb").read()
        buf = open(prefix_path(a.download_dir, r["seq"]), "rb").read()
        npts, raw = independent_nut(buf, r["member"])
        if raw != stored:
            raise Fatal(f"seq {r['seq']}: stored sample differs from independent re-derivation")
        tv = independent_time_value(buf)
        if tv not in TIME_VALUES:
            raise Fatal(f"seq {r['seq']}: TimeValue {tv} not in {TIME_VALUES}")
        aoa = float(r["sim"].split("_")[3])
        if (tv == 40000) != (aoa > 10.0):
            raise Fatal(f"seq {r['seq']}: TimeValue {tv} inconsistent with AoA {aoa} (40000 iff AoA > 10)")
        tv_counts[tv] = tv_counts.get(tv, 0) + 1
        st = value_stats(stored)
        expect = {"numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
                  "element_size_bytes": 4, "sample_size_bytes": len(stored), "value_count": npts,
                  "number_of_points": npts, "min": st["min"], "max": st["max"], "zero_count": st["zeros"],
                  "negative_count": st["negatives"], "distinct_count": st["distinct"],
                  "sha256": hashlib.sha256(stored).hexdigest(), "source_member_crc32": r["crc32"],
                  "time_value": tv, "angle_of_attack_deg": aoa}
        for k, v in expect.items():
            if x.get(k) != v:
                raise Fatal(f"seq {r['seq']}: index {k}={x.get(k)!r}, recomputed {v!r}")
        if len(stored) != 4 * npts:
            raise Fatal("size mismatch")
        if x["sha256"] in shas:
            raise Fatal(f"seq {r['seq']}: duplicate field")
        shas.add(x["sha256"])
        agg.update(stored)
        total_bytes += len(stored)
    if tv_counts != TIME_VALUE_TOTALS:
        raise Fatal(f"TimeValue totals {tv_counts} != expected {TIME_VALUE_TOTALS}")
    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise Fatal("manifest must declare exactly one primary series")
    if prim[0]["sample_count"] != len(index) or prim[0]["total_size_bytes"] != total_bytes:
        raise Fatal(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/"
                    f"{prim[0]['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    counts = sorted(x["value_count"] for x in index)
    print(f"verify ok: {len(index)} samples, {total_bytes // 4} values, {total_bytes} bytes, "
          f"median {counts[len(counts) // 2]} values, time_value counts {dict(sorted(tv_counts.items()))}, "
          f"aggregate sha256 (seq order) {agg.hexdigest()}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("select"); p.add_argument("--tail", required=True); p.add_argument("--manifest-window", required=True)
    p = sub.add_parser("check-meta")
    for k in ("--tail", "--manifest-window", "--selection", "--license-page"):
        p.add_argument(k, required=True)
    p = sub.add_parser("plan"); p.add_argument("--selection", required=True)
    p = sub.add_parser("append-chunk")
    for k in ("--http", "--part", "--prefix"):
        p.add_argument(k, required=True)
    for k in ("--start", "--end", "--member-offset"):
        p.add_argument(k, type=int, required=True)
    p = sub.add_parser("check-prefix")
    p.add_argument("--selection", required=True); p.add_argument("--seq", type=int, required=True)
    p.add_argument("--prefix", required=True)
    for name in ("check-download", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--selection", required=True); p.add_argument("--download-dir", required=True)
        if name != "check-download":
            p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    fn = {"selftest": lambda a: selftest(), "select": cmd_select, "check-meta": cmd_check_meta,
          "plan": cmd_plan, "append-chunk": cmd_append_chunk, "check-prefix": cmd_check_prefix,
          "check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify}[a.cmd]
    try:
        fn(a)
    except (Fatal, AssertionError, zlib.error, binascii.Error, struct.error, KeyError, ValueError) as e:
        print(f"FATAL: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
