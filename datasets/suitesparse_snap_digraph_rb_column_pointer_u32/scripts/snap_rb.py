#!/usr/bin/env python3
"""SuiteSparse SNAP directed graphs: native Rutherford-Boeing CSC column-pointer arrays as uint32.

Pure standard library. Subcommands:
  list            print '<name> <file> <tar_gz_bytes>' for every pinned tarball
  check-download  validate downloaded tarballs (size, R2 ETag, first member, RB header vs pins)
  build           decode the colptr section of every pinned matrix, emit '<I' samples + index + stats
  verify          independently re-derive every sample (second decoder + full row-index scan), check
                  samples, index, stats and manifest totals
  selftest        exercise both decoders and all rejection paths on synthetic RB tarballs

Scope. 29 matrices pinned from https://sparse.tamu.edu/files/ssstats.csv (header 31-Oct-2023,
sha256 9bc797ab989331afbc9e0e51236d9145c2ac7f76c0913e9677ae07c4913a2aad): group SNAP, kind
'directed graph' or 'directed graph with communities', nnz <= 100M (drops twitter7), minus
SNAP/email-Enron (stored as 'psa' symmetric lower triangle: its column counts are not in-degrees) and
SNAP/soc-Pokec (its 410 MB tarball also carries the Pokec user-profile file: personal data that this
recipe does not need to download). The selection is pinned in MATRICES and never re-filtered.

One record = one RB/SNAP/<Name>.tar.gz; only its member <Name>/<Name>.rb is read. One sample = the
complete column-pointer array of that file (ncol + 1 values, 1-based: colptr[0] = 1,
colptr[ncol] = nnz + 1), exactly as stored, written as little-endian uint32. The row-index section is
never written to disk; build stops reading after the colptr section, verify streams through the
row-index section only to count and order-check it.

Rutherford-Boeing header (4 lines for a pattern matrix without right-hand sides):
  line 1: title (72 chars) + key (8 chars)
  line 2: totcrd ptrcrd indcrd valcrd
  line 3: mxtype nrow ncol nnz neltvl     (mxtype must be 'pua'; nrow == ncol)
  line 4: ptrfmt indfmt [valfmt]          (Fortran '(nIw)'; fields are fixed width and may touch)
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import io
import json
import re
import sys
import tarfile
import tempfile
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "suitesparse_snap_digraph_rb_column_pointer_u32"
SERIES_ID = "snap_digraph_rb_column_pointer_u32"
R2_PART_BYTES = 8 * 1024 * 1024
EXPECTED_TARBALLS = 29
EXPECTED_TAR_BYTES = 495862405
EXPECTED_VALUES = 17257578
FILL_LIMIT = 0.80
MIN_DISTINCT = 100
U32_MAX = 0xFFFFFFFF
FMT_RE = re.compile(r"^\((\d+)I(\d+)\)$")
COMMUNITY_KIND = {"email-Eu-core", "wiki-topcats"}

# Source: ssstats.csv as above (id = data-row number). tar_bytes and R2 ETag from HEAD -L on
# https://sparse.tamu.edu/RB/SNAP/<Name>.tar.gz -> https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/
# RB/SNAP/<Name>.tar.gz (Last-Modified 2026-11-25), probed 2026-12-23. ETag: plain MD5, or for multipart
# objects the MD5 of the concatenated 8 MiB part MD5s with a -<parts> suffix. member_bytes, ptrcrd,
# indcrd, ptrfmt and indfmt from a 16 KiB range GET of each tarball (first tar member and RB header).
# (name, id, n, nnz, tar_bytes, etag, member_bytes, ptrcrd, indcrd, ptrfmt, indfmt)
MATRICES = [
    ("soc-Epinions1", 2284, 75888, 508837, 1302931, "c36e5b2f3b586523a93c7262587ea953", 3630547, 6899, 39142, "(11I7)", "(13I6)"),
    ("soc-LiveJournal1", 2285, 4847571, 68993773, 208785563, "25b80276468a400ce2b1d1b1512d629a-25", 603083918, 605947, 6899378, "(8I9)", "(10I8)"),
    ("soc-Slashdot0811", 2286, 77360, 905468, 2379420, "c2a22c91fc01bf59956f9def6fe68e60", 6051281, 7033, 69652, "(11I7)", "(13I6)"),
    ("soc-Slashdot0902", 2287, 82168, 948464, 2498875, "7f0af95dab5e7469dcdf0fbc3fca8b99", 6346657, 7470, 72959, "(11I7)", "(13I6)"),
    ("wiki-Vote", 2288, 8297, 103689, 173355, "b9c12a25cf3a7e41e07270957bc47e7d", 584028, 755, 6481, "(11I7)", "(16I5)"),
    ("email-EuAll", 2289, 265214, 420045, 1408827, "cb0a1bf21d040436d13195087f594bec", 4859378, 24111, 38186, "(11I7)", "(11I7)"),
    ("wiki-Talk", 2291, 2394385, 5021410, 17525623, "32abf024da46d0f992e34895a3a10162-3", 60068209, 239439, 502141, "(10I8)", "(10I8)"),
    ("cit-HepPh", 2292, 34546, 421578, 1150977, "828629d6c61582defd4dd9cfb83a8595", 2807129, 3141, 32430, "(11I7)", "(13I6)"),
    ("cit-HepTh", 2293, 27770, 352807, 890522, "4ed021e0de6e5e42b051fb974736e44e", 2341164, 2525, 27139, "(11I7)", "(13I6)"),
    ("cit-Patents", 2294, 3774768, 16518948, 75833184, "e7ed0b633c3a06b3063c6c1d05c29799-10", 168248508, 471847, 1651895, "(8I9)", "(10I8)"),
    ("web-BerkStan", 2300, 685230, 7600595, 12137584, "604327686dc7f141a20604e2cb6feaf0-2", 59445762, 68524, 690964, "(10I8)", "(11I7)"),
    ("web-Google", 2301, 916428, 5105039, 19026957, "5212c997c5a9306bc64c731c619db911-3", 43622704, 91643, 464095, "(10I8)", "(11I7)"),
    ("web-NotreDame", 2302, 325729, 1497134, 2393611, "40f4e378d35c4d655e91829e5bc9d73f", 13254716, 32573, 136104, "(10I8)", "(11I7)"),
    ("web-Stanford", 2303, 281903, 2312497, 7691883, "5e12f5bab7ab3d704e79f2b2bdbda27d", 18681390, 28191, 210227, "(10I8)", "(11I7)"),
    ("amazon0302", 2304, 262111, 1234877, 3841723, "20510c4676925eb37e3cbacbe2803872", 10879770, 26212, 112262, "(10I8)", "(11I7)"),
    ("amazon0312", 2305, 400727, 3200440, 9056508, "1a535fe38550c2b1036da5faa24cd8ad-2", 25940188, 40073, 290950, "(10I8)", "(11I7)"),
    ("amazon0505", 2306, 410236, 3356824, 9378256, "0226f89c7b423c563388261406f241e2-2", 27126115, 41024, 305166, "(10I8)", "(11I7)"),
    ("amazon0601", 2307, 403394, 3387388, 9434857, "a0350f2b47ea78c09369ea807fb7da66-2", 27287422, 40340, 307945, "(10I8)", "(11I7)"),
    ("p2p-Gnutella04", 2308, 10879, 39994, 114694, "f2971199b79193911d61c5e9a06f1ff4", 309419, 837, 3077, "(13I6)", "(13I6)"),
    ("p2p-Gnutella05", 2309, 8846, 31839, 87070, "dea5922d6dd5d70a7cb0e1db337d76a9", 215209, 681, 1990, "(13I6)", "(16I5)"),
    ("p2p-Gnutella06", 2310, 8717, 31525, 85672, "66e039d83b571527f6a437ee8af04fb3", 212836, 671, 1971, "(13I6)", "(16I5)"),
    ("p2p-Gnutella08", 2311, 6301, 20777, 56705, "29956da72767929163188ceefe43de25", 143742, 485, 1299, "(13I6)", "(16I5)"),
    ("p2p-Gnutella09", 2312, 8114, 26013, 71687, "b6594d274db5cf5af96009027dbf1540", 181267, 625, 1626, "(13I6)", "(16I5)"),
    ("p2p-Gnutella24", 2313, 26518, 65369, 209218, "472b697b1872570418fffa7823f92d6c", 558658, 2040, 5029, "(13I6)", "(13I6)"),
    ("p2p-Gnutella25", 2314, 22687, 54705, 174196, "ef3865cfaf1f6f90b27bf292e3791af8", 470574, 1746, 4209, "(13I6)", "(13I6)"),
    ("p2p-Gnutella30", 2315, 36682, 88328, 282200, "3f053c2942dabb3a7bcf82ee58870376", 759944, 2822, 6795, "(13I6)", "(13I6)"),
    ("p2p-Gnutella31", 2316, 62586, 147892, 487377, "e110b010a21c97154d7cd0a682a2a1c7", 1342789, 5690, 11377, "(11I7)", "(13I6)"),
    ("email-Eu-core", 2784, 1005, 25571, 42866, "0c22c870fdda938de11180bc4e339231", 135829, 78, 1599, "(13I6)", "(16I5)"),
    ("wiki-topcats", 2799, 1791489, 28511807, 109340064, "0bd19210a429d2cf796ad9db0b6fa887-14", 247293245, 223937, 2851181, "(8I9)", "(10I8)"),
]
FIELDS = ("name", "id", "n", "nnz", "tar_bytes", "etag", "member_bytes", "ptrcrd", "indcrd", "ptrfmt", "indfmt")


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def metas(table=None) -> list[dict]:
    return [dict(zip(FIELDS, row)) for row in (MATRICES if table is None else table)]


def tar_file(meta: dict) -> str:
    return f"{meta['name']}.tar.gz"


def sample_name(meta: dict) -> str:
    return f"{meta['id']}_{meta['name']}.u32"


def parse_fmt(fmt: str) -> tuple[int, int]:
    m = FMT_RE.match(fmt.strip().upper())
    if not m:
        fail(f"unsupported Fortran integer format {fmt!r}")
    per_line, width = int(m.group(1)), int(m.group(2))
    if per_line < 1 or width < 1:
        fail(f"degenerate Fortran format {fmt!r}")
    return per_line, width


def r2_etag(path: Path, pinned: str, part_bytes: int = R2_PART_BYTES) -> str:
    if "-" not in pinned:
        h = hashlib.md5()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    digests = []
    with path.open("rb") as f:
        while True:
            part = f.read(part_bytes)
            if not part:
                break
            digests.append(hashlib.md5(part).digest())
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


# ---------------------------------------------------------------------------------------------------
# Decoder A (build): line-oriented, header parsed by RB column layout, colptr sliced by declared (nIw)
# ---------------------------------------------------------------------------------------------------

def open_rb_member(tf: tarfile.TarFile, meta: dict):
    """Return (member, fileobj) of <name>/<name>.rb, which must be the first regular member."""
    want = f"{meta['name']}/{meta['name']}.rb"
    for m in tf:
        mname = m.name[2:] if m.name.startswith("./") else m.name
        if m.isdir():
            if mname.rstrip("/") != meta["name"]:
                fail(f"{meta['name']}: unexpected directory member {m.name!r}")
            continue
        if mname != want:
            fail(f"{meta['name']}: first file member is {m.name!r}, expected {want!r}")
        if not m.isfile():
            fail(f"{meta['name']}: {want} is not a regular file")
        return m, tf.extractfile(m)
    fail(f"{meta['name']}: archive has no {want}")


def parse_header_a(lines: list[str], meta: dict) -> dict:
    if len(lines) < 4:
        fail(f"{meta['name']}: RB header truncated")
    l2 = lines[1].split()
    l3 = lines[2]
    l4 = lines[3]
    if len(l2) < 4:
        fail(f"{meta['name']}: RB line 2 has {len(l2)} counts")
    totcrd, ptrcrd, indcrd, valcrd = (int(x) for x in l2[:4])
    mxtype = l3[:3].lower()
    rest = l3[3:].split()
    if len(rest) < 3:
        fail(f"{meta['name']}: RB line 3 malformed {l3!r}")
    nrow, ncol, nnz = (int(x) for x in rest[:3])
    ptrfmt = l4[:16].strip()
    indfmt = l4[16:32].strip()
    return {"totcrd": totcrd, "ptrcrd": ptrcrd, "indcrd": indcrd, "valcrd": valcrd, "mxtype": mxtype,
            "nrow": nrow, "ncol": ncol, "nnz": nnz, "ptrfmt": ptrfmt, "indfmt": indfmt,
            "title": lines[0][:72].rstrip(), "key": lines[0][72:80].strip()}


def check_header(h: dict, meta: dict, pinned: bool = True) -> None:
    name = meta["name"]
    if h["mxtype"] != "pua":
        fail(f"{name}: RB type {h['mxtype']!r} != 'pua' (only unsymmetric pattern matrices are accepted)")
    if h["nrow"] != h["ncol"]:
        fail(f"{name}: nrow {h['nrow']} != ncol {h['ncol']}")
    if h["valcrd"] != 0:
        fail(f"{name}: pattern matrix with valcrd {h['valcrd']}")
    if h["totcrd"] != h["ptrcrd"] + h["indcrd"] + h["valcrd"]:
        fail(f"{name}: totcrd {h['totcrd']} != ptrcrd + indcrd + valcrd")
    if h["nnz"] + 1 > U32_MAX:
        fail(f"{name}: nnz + 1 does not fit uint32")
    p_per, _ = parse_fmt(h["ptrfmt"])
    i_per, _ = parse_fmt(h["indfmt"])
    if h["ptrcrd"] != -(-(h["ncol"] + 1) // p_per):
        fail(f"{name}: ptrcrd {h['ptrcrd']} inconsistent with ncol {h['ncol']} and {h['ptrfmt']}")
    if h["indcrd"] != -(-h["nnz"] // i_per):
        fail(f"{name}: indcrd {h['indcrd']} inconsistent with nnz {h['nnz']} and {h['indfmt']}")
    if pinned:
        for k_h, k_m in (("nrow", "n"), ("nnz", "nnz"), ("ptrcrd", "ptrcrd"), ("indcrd", "indcrd"),
                         ("ptrfmt", "ptrfmt"), ("indfmt", "indfmt")):
            if str(h[k_h]) != str(meta[k_m]):
                fail(f"{name}: header {k_h}={h[k_h]!r} != pinned {meta[k_m]!r}")
        if h["key"] and h["key"] != str(meta["id"]):
            fail(f"{name}: RB key {h['key']!r} != pinned SuiteSparse id {meta['id']}")
        if not h["title"].startswith(f"SNAP/{name};"):
            fail(f"{name}: RB title {h['title']!r} does not start with 'SNAP/{name};'")


def check_colptr(cp: array.array, h: dict, meta: dict) -> None:
    name = meta["name"]
    if len(cp) != h["ncol"] + 1:
        fail(f"{name}: colptr has {len(cp)} values, expected ncol + 1 = {h['ncol'] + 1}")
    if cp[0] != 1:
        fail(f"{name}: colptr[0] = {cp[0]} != 1")
    if cp[-1] != h["nnz"] + 1:
        fail(f"{name}: colptr[-1] = {cp[-1]} != nnz + 1 = {h['nnz'] + 1}")
    prev = cp[0]
    for j in range(1, len(cp)):
        v = cp[j]
        if v < prev:
            fail(f"{name}: colptr decreases at column {j} ({prev} -> {v})")
        prev = v


class AsciiLines:
    """Minimal ASCII line reader over a non-seekable tar stream member (TextIOWrapper needs seekable())."""

    def __init__(self, fobj):
        self.fobj = fobj

    def readline(self) -> str:
        return self.fobj.readline().decode("ascii")


def decode_a_stream(fobj, meta: dict, pinned: bool = True) -> tuple[dict, array.array]:
    """Read header + exactly ptrcrd colptr lines with fixed-width slicing; stop there."""
    text = AsciiLines(fobj)
    lines = [text.readline() for _ in range(4)]
    h = parse_header_a([ln.rstrip("\n").rstrip("\r") for ln in lines], meta)
    check_header(h, meta, pinned)
    per, width = parse_fmt(h["ptrfmt"])
    total = h["ncol"] + 1
    cp = array.array("I")
    remaining = total
    for li in range(h["ptrcrd"]):
        line = text.readline()
        if not line:
            fail(f"{meta['name']}: EOF inside colptr section at line {li}")
        line = line.rstrip("\n").rstrip("\r")
        k = min(per, remaining)
        if line[k * width:].strip():
            fail(f"{meta['name']}: colptr line {li} has content beyond {k} fields of width {width}")
        for f in range(k):
            field = line[f * width:(f + 1) * width]
            s = field.strip()
            if not s.isdigit():
                fail(f"{meta['name']}: colptr line {li} field {f} is {field!r}")
            v = int(s)
            if v > U32_MAX:
                fail(f"{meta['name']}: colptr value {v} exceeds uint32")
            cp.append(v)
        remaining -= k
    if remaining != 0:
        fail(f"{meta['name']}: colptr section ended with {remaining} values missing")
    check_colptr(cp, h, meta)
    return h, cp


def decode_a(path: Path, meta: dict, pinned: bool = True) -> tuple[dict, array.array, int]:
    with tarfile.open(path, "r|gz") as tf:
        m, fobj = open_rb_member(tf, meta)
        h, cp = decode_a_stream(fobj, meta, pinned)
        return h, cp, m.size


# ---------------------------------------------------------------------------------------------------
# Decoder B (verify): byte-oriented full scan of the member, header by token regex, every colptr and
# row-index line consumed; field counts from line length; whitespace split only when fields cannot touch
# ---------------------------------------------------------------------------------------------------

HDR3_RE = re.compile(rb"^\s*([A-Za-z]{3})\s+(\d+)\s+(\d+)\s+(\d+)(?:\s+(\d+))?\s*$")
FMT_B_RE = re.compile(rb"\(\s*(\d+)\s*[Ii]\s*(\d+)\s*\)")


def fields_b(line: bytes, width: int, max_value: int) -> list[int]:
    body = line.rstrip()
    if len(body) % width:
        raise ValueError(f"line length {len(body)} not a multiple of field width {width}")
    k = len(body) // width
    if len(str(max_value)) < width:
        toks = body.split()
        if len(toks) != k:
            raise ValueError(f"{len(toks)} tokens but {k} fixed-width fields")
        return [int(t) for t in toks]
    return [int(body[i:i + width]) for i in range(0, len(body), width)]


def decode_b(path: Path, meta: dict) -> dict:
    """Full independent decode. Returns header fields, colptr, and row-index scan statistics."""
    name = meta["name"]
    want = f"{name}/{name}.rb"
    with tarfile.open(path, "r|gz") as tf:
        member = None
        for m in tf:
            if m.isfile():
                member = m
                break
        if member is None or member.name.removeprefix("./") != want:
            fail(f"{name}: [B] first file member {getattr(member, 'name', None)!r} != {want!r}")
        f = tf.extractfile(member)
        l1, l2, l3, l4 = (f.readline() for _ in range(4))
        counts = [int(x) for x in l2.split()]
        m3 = HDR3_RE.match(l3)
        fm = FMT_B_RE.findall(l4)
        if len(counts) < 4 or not m3 or len(fm) < 2:
            fail(f"{name}: [B] cannot parse RB header")
        mxtype = m3.group(1).decode().lower()
        nrow, ncol, nnz = int(m3.group(2)), int(m3.group(3)), int(m3.group(4))
        p_w, i_w = int(fm[0][1]), int(fm[1][1])
        p_per, i_per = int(fm[0][0]), int(fm[1][0])
        if mxtype != "pua" or nrow != ncol or counts[3] != 0:
            fail(f"{name}: [B] header type={mxtype} nrow={nrow} ncol={ncol} valcrd={counts[3]}")
        ptrcrd, indcrd = counts[1], counts[2]
        cp = array.array("I")
        for li in range(ptrcrd):
            line = f.readline()
            try:
                vals = fields_b(line, p_w, nnz + 1)
            except ValueError as e:
                fail(f"{name}: [B] colptr line {li}: {e}")
            if len(vals) > p_per or (li < ptrcrd - 1 and len(vals) != p_per):
                fail(f"{name}: [B] colptr line {li} has {len(vals)} fields (format {p_per} per line)")
            cp.extend(vals)
        if len(cp) != ncol + 1 or cp[0] != 1 or cp[-1] != nnz + 1:
            fail(f"{name}: [B] colptr len={len(cp)} first={cp[0] if cp else None} last={cp[-1] if cp else None}")
        if any(b < a for a, b in zip(cp, cp[1:])):
            fail(f"{name}: [B] colptr not non-decreasing")
        # Row-index scan: count entries, bound-check rows, and require every descent (row[k] <= row[k-1])
        # to fall on a column start, i.e. rows strictly ascend inside each column delimited by colptr.
        ncp = len(cp)
        nxt = 1  # cp[nxt] - 1 is the 0-based position where the next column starts
        n_ind = 0
        rmin, rmax = None, None
        prev = 0
        bad_desc = 0
        for li in range(indcrd):
            line = f.readline()
            try:
                vals = fields_b(line, i_w, nrow)
            except ValueError as e:
                fail(f"{name}: [B] row-index line {li}: {e}")
            if len(vals) > i_per or (li < indcrd - 1 and len(vals) != i_per):
                fail(f"{name}: [B] row-index line {li} has {len(vals)} fields (format {i_per} per line)")
            lo, hi = min(vals), max(vals)
            rmin = lo if rmin is None or lo < rmin else rmin
            rmax = hi if rmax is None or hi > rmax else rmax
            for v in vals:
                at_start = n_ind == 0
                while nxt < ncp and cp[nxt] - 1 == n_ind:
                    at_start = True
                    nxt += 1
                if v <= prev and not at_start:
                    bad_desc += 1
                prev = v
                n_ind += 1
        trailing = f.read()
        if trailing.strip():
            fail(f"{name}: [B] {len(trailing)} bytes of trailing content after the row-index section")
    if n_ind != nnz:
        fail(f"{name}: [B] row-index section holds {n_ind} entries, header nnz {nnz}")
    if rmin is None or rmin < 1 or rmax > nrow:
        fail(f"{name}: [B] row index out of range [{rmin}, {rmax}] for n={nrow}")
    if bad_desc:
        fail(f"{name}: [B] {bad_desc} row-index descents inside a column: colptr boundaries inconsistent")
    return {"nrow": nrow, "nnz": nnz, "ptrcrd": ptrcrd, "indcrd": indcrd, "colptr": cp,
            "row_min": rmin, "row_max": rmax, "member_bytes": member.size}


# ---------------------------------------------------------------------------------------------------

def le_bytes(cp: array.array) -> bytes:
    out = array.array("I", cp)
    if out.itemsize != 4:
        fail("array('I') is not 4 bytes on this platform")
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def sample_stats(cp: array.array) -> dict:
    c = collections.Counter(cp)
    mode_count = c.most_common(1)[0][1]
    inc = [b - a for a, b in zip(cp, cp[1:])]
    raw = le_bytes(cp)
    return {
        "distinct_values": len(c),
        "mode_share": round(mode_count / len(cp), 6),
        "empty_columns": sum(1 for d in inc if d == 0),
        "max_column_count": max(inc) if inc else 0,
        "zlib6_ratio": round(len(raw) / len(zlib.compress(raw, 6)), 4),
    }


def check_download(downloads: Path, only: str | None, table=None) -> None:
    ms = metas(table)
    if only:
        ms = [m for m in ms if m["name"] == only]
        if not ms:
            fail(f"unknown matrix {only}")
    elif table is None and (len(ms) != EXPECTED_TARBALLS or sum(m["tar_bytes"] for m in ms) != EXPECTED_TAR_BYTES):
        fail("pinned table does not match EXPECTED_TARBALLS / EXPECTED_TAR_BYTES")
    for m in ms:
        p = downloads / tar_file(m)
        if not p.is_file():
            fail(f"missing {p}")
        size = p.stat().st_size
        if size != m["tar_bytes"]:
            fail(f"{m['name']}: size {size} != pinned {m['tar_bytes']}")
        et = r2_etag(p, m["etag"])
        if et != m["etag"]:
            fail(f"{m['name']}: R2 ETag {et} != pinned {m['etag']}")
        with tarfile.open(p, "r|gz") as tf:
            mem, fobj = open_rb_member(tf, m)
            if mem.size != m["member_bytes"]:
                fail(f"{m['name']}: member size {mem.size} != pinned {m['member_bytes']}")
            text = AsciiLines(fobj)
            lines = [text.readline().rstrip("\n").rstrip("\r") for _ in range(4)]
            check_header(parse_header_a(lines, m), m, pinned=True)
        print(f"check_ok {m['name']} bytes={size} etag={et}")


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=1, sort_keys=True) + "\n")
    tmp.replace(path)


def build(args, table=None) -> None:
    downloads = Path(args.downloads)
    samples_root = Path(args.samples_dir)
    series_dir = samples_root / SERIES_ID
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    if series_dir.exists():
        for old in series_dir.glob("*.u32"):
            old.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    rows, stats = [], []
    total_values = total_bytes = 0
    for m in sorted(metas(table), key=lambda r: r["id"]):
        h, cp, msize = decode_a(downloads / tar_file(m), m, pinned=table is None)
        raw = le_bytes(cp)
        out = series_dir / sample_name(m)
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(raw)
        tmp.replace(out)
        st = sample_stats(cp)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": len(cp),
            "matrix": f"SNAP/{m['name']}",
            "suitesparse_id": m["id"],
            "kind": "directed graph with communities" if m["name"] in COMMUNITY_KIND else "directed graph",
            "rb_type": h["mxtype"],
            "nrow": h["nrow"],
            "ncol": h["ncol"],
            "nnz": h["nnz"],
            "ptr_format": h["ptrfmt"],
            "min": min(cp),
            "max": max(cp),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        rows.append(row)
        stats.append({"matrix": row["matrix"], "id": m["id"], "nrow": h["nrow"], "nnz": h["nnz"],
                      "ptrfmt": h["ptrfmt"], "indfmt": h["indfmt"], "member_bytes": msize,
                      "title": h["title"], **st})
        total_values += len(cp)
        total_bytes += len(raw)
        print(f"sample {row['matrix']} values={len(cp)} max={row['max']} empty_cols={st['empty_columns']} "
              f"zlib6={st['zlib6_ratio']}")
    index_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = index_path.with_suffix(".tmp")
    with tmp.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    tmp.replace(index_path)
    write_json(Path(args.stats), {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(rows),
                                  "total_values": total_values, "total_bytes": total_bytes,
                                  "excluded": {"SNAP/email-Enron": "psa (symmetric lower triangle)",
                                               "SNAP/soc-Pokec": "tarball carries user-profile personal data",
                                               "SNAP/twitter7": "nnz > 100M"},
                                  "matrices": stats})
    if table is None and total_values != EXPECTED_VALUES:
        fail(f"total values {total_values} != expected {EXPECTED_VALUES}")
    print(f"build_ok samples={len(rows)} values={total_values} bytes={total_bytes}")


def verify(args, table=None) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    series_dir = Path(args.samples_dir) / SERIES_ID
    ms = sorted(metas(table), key=lambda r: r["id"])
    rows = [json.loads(ln) for ln in Path(args.index).read_text().splitlines() if ln.strip()]
    if len(rows) != len(ms):
        fail(f"index has {len(rows)} rows, expected {len(ms)}")
    on_disk = sorted(p.name for p in series_dir.glob("*"))
    if on_disk != sorted(sample_name(m) for m in ms):
        fail(f"sample directory content mismatch: {on_disk[:5]}...")
    seen_hash = {}
    total_values = total_bytes = 0
    for m, row in zip(ms, rows):
        d = decode_b(downloads / tar_file(m), m)
        if table is None:
            if (d["nrow"], d["nnz"], d["ptrcrd"], d["indcrd"], d["member_bytes"]) != \
               (m["n"], m["nnz"], m["ptrcrd"], m["indcrd"], m["member_bytes"]):
                fail(f"{m['name']}: [B] header/member differs from pins")
        cp = d["colptr"]
        raw = le_bytes(cp)
        path = data_root / row["sample_path"]
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(m)}":
            fail(f"{m['name']}: unexpected sample_path {row['sample_path']}")
        got = path.read_bytes()
        if got != raw:
            fail(f"{m['name']}: sample bytes differ from independent decode")
        # Read back as stored dtype for min/max and degeneracy checks.
        back = array.array("I")
        back.frombytes(got)
        if sys.byteorder != "little":
            back.byteswap()
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(got),
                  "value_count": len(back), "min": min(back), "max": max(back),
                  "nrow": d["nrow"], "ncol": d["nrow"], "nnz": d["nnz"], "rb_type": "pua",
                  "suitesparse_id": m["id"], "matrix": f"SNAP/{m['name']}",
                  "sha256": hashlib.sha256(got).hexdigest()}
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{m['name']}: index field {k}={row.get(k)!r} != {v!r}")
        c = collections.Counter(back)
        if len(c) < MIN_DISTINCT:
            fail(f"{m['name']}: only {len(c)} distinct values")
        share = c.most_common(1)[0][1] / len(back)
        if share >= FILL_LIMIT:
            fail(f"{m['name']}: top value fill {share:.3f} >= {FILL_LIMIT}")
        hsh = row["sha256"]
        if hsh in seen_hash:
            fail(f"{m['name']}: sample identical to {seen_hash[hsh]}")
        seen_hash[hsh] = m["name"]
        total_values += len(back)
        total_bytes += len(got)
        print(f"verify_ok {m['name']} values={len(back)} rows=[{d['row_min']},{d['row_max']}] fill={share:.4f}")
    stats = json.loads(Path(args.stats).read_text())
    if stats["samples"] != len(rows) or stats["total_values"] != total_values or stats["total_bytes"] != total_bytes:
        fail("ingest_stats.json totals disagree with verified samples")
    if args.manifest:
        man = tomllib.loads(Path(args.manifest).read_text())
        ser = [s for s in man["series"] if s["id"] == SERIES_ID]
        if len(ser) != 1:
            fail("manifest must declare exactly one primary series")
        if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total_bytes:
            fail(f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
                 f"!= realized {len(rows)}/{total_bytes}")
    if table is None and total_values != EXPECTED_VALUES:
        fail(f"total values {total_values} != expected {EXPECTED_VALUES}")
    print(f"verify_done samples={len(rows)} values={total_values} bytes={total_bytes}")


# ---------------------------------------------------------------------------------------------------
# Self-test on synthetic RB tarballs (touching fixed-width fields included)
# ---------------------------------------------------------------------------------------------------

def fmt_block(vals: list[int], per: int, width: int) -> str:
    out = []
    for i in range(0, len(vals), per):
        out.append("".join(str(v).rjust(width) for v in vals[i:i + per]))
    return "\n".join(out) + "\n"


def synth_rb(name: str, sid: int, n: int, cols: list[list[int]], ptr: tuple[int, int], ind: tuple[int, int],
             mxtype: str = "pua") -> bytes:
    cp = [1]
    rows = []
    for c in cols:
        rows.extend(c)
        cp.append(cp[-1] + len(c))
    nnz = len(rows)
    pblk = fmt_block(cp, *ptr)
    iblk = fmt_block(rows, *ind)
    pc, ic = pblk.count("\n"), iblk.count("\n")
    title = f"SNAP/{name}; 2002; synthetic".ljust(72)[:72] + str(sid).ljust(8)
    l2 = f"{pc + ic:14d}{pc:14d}{ic:14d}{0:14d}"
    l3 = f"{mxtype:<3}{'':11}{n:14d}{n:14d}{nnz:14d}{0:14d}"
    l4 = f"({ptr[0]}I{ptr[1]})".ljust(16) + f"({ind[0]}I{ind[1]})".ljust(16)
    return (f"{title}\n{l2}\n{l3}\n{l4}\n" + pblk + iblk).encode("ascii")


def synth_tar(path: Path, name: str, rb: bytes, extra: bool = True) -> None:
    with tarfile.open(path, "w:gz") as tf:
        d = tarfile.TarInfo(name)
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        ti = tarfile.TarInfo(f"{name}/{name}.rb")
        ti.size = len(rb)
        tf.addfile(ti, io.BytesIO(rb))
        if extra:
            aux = b"aux nodename data\n"
            ta = tarfile.TarInfo(f"{name}/{name}_nodename.txt")
            ta.size = len(aux)
            tf.addfile(ta, io.BytesIO(aux))


def selftest() -> None:
    import random
    rng = random.Random(7)
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        # 1) Touching fields: colptr values reach 2-3 digits in a (5I2) format -> '1011' style runs; then a
        #    (4I3) case; row indices of width 2 with n up to 99 also touch.
        n = 60
        cols = []
        for j in range(n):
            k = rng.choice([0, 0, 1, 2, 3, 5, 9])
            cols.append(sorted(rng.sample(range(1, n + 1), k)))
        nnz = sum(len(c) for c in cols)
        assert nnz + 1 >= 10, nnz
        expect = [1]
        for c in cols:
            expect.append(expect[-1] + len(c))
        width = len(str(nnz + 1))  # exact width -> multi-digit fields touch
        table = []
        for ti, (ptr, ind) in enumerate((((5, width), (7, 2)), ((4, width + 1), (3, 3)))):
            name = f"synth{ti}"
            rb = synth_rb(name, 9000 + ti, n, cols, ptr, ind)
            if ti == 0:
                plines = rb.decode().split("\n")[4:4 + -(-(n + 1) // ptr[0])]
                assert any(len(ln.split()) < len(ln) // ptr[1] for ln in plines), \
                    "self-test did not produce touching colptr fields"
            tar = tdp / f"{name}.tar.gz"
            synth_tar(tar, name, rb)
            pc = -(-(n + 1) // ptr[0])
            ic = -(-nnz // ind[0])
            table.append((name, 9000 + ti, n, nnz, tar.stat().st_size, "x", len(rb), pc, ic,
                          f"({ptr[0]}I{ptr[1]})", f"({ind[0]}I{ind[1]})"))
            meta = metas([table[-1]])[0]
            h, cp, _ = decode_a(tar, meta, pinned=True)
            assert list(cp) == expect, "decoder A mismatch"
            d = decode_b(tar, meta)
            assert list(d["colptr"]) == expect, "decoder B mismatch"
            assert d["nnz"] == nnz
        # 2) Rejections.
        def must_fail(label, fn):
            try:
                fn()
            except SystemExit as e:
                if not str(e).startswith("FATAL"):
                    raise
                return
            raise AssertionError(f"self-test: {label} was not rejected")

        meta0 = metas([table[0]])[0]
        for label, mut in (
            ("psa type", lambda s: s.replace("\npua", "\npsa", 1)),
            ("rua type", lambda s: s.replace("\npua", "\nrua", 1)),
        ):
            rb = mut(synth_rb("synth0", 9000, n, cols, (5, width), (7, 2)).decode()).encode()
            tar = tdp / "bad.tar.gz"
            synth_tar(tar, "synth0", rb)
            must_fail(label + " (A)", lambda: decode_a(tar, meta0, pinned=False))
            must_fail(label + " (B)", lambda: decode_b(tar, meta0))
        # non-monotone colptr: swap two columns' counts in the ptr block only (rows unchanged)
        good = synth_rb("synth0", 9000, n, cols, (5, width), (7, 2)).decode().split("\n")
        hdr, body = good[:4], good[4:]
        pc = -(-(n + 1) // 5)
        bad_cp = list(expect)
        bad_cp[3], bad_cp[4] = bad_cp[4] + 1, bad_cp[3]  # creates a decrease
        bad_lines = fmt_block(bad_cp, 5, width).rstrip("\n").split("\n")
        rb = "\n".join(hdr + bad_lines + body[pc:]).encode()
        tar = tdp / "bad2.tar.gz"
        synth_tar(tar, "synth0", rb)
        must_fail("non-monotone colptr (A)", lambda: decode_a(tar, meta0, pinned=False))
        must_fail("non-monotone colptr (B)", lambda: decode_b(tar, meta0))
        # colptr[0] != 1
        bad_cp = [v + 1 for v in expect]
        rb = "\n".join(hdr + fmt_block(bad_cp, 5, width).rstrip("\n").split("\n") + body[pc:]).encode()
        synth_tar(tar, "synth0", rb)
        must_fail("colptr[0] != 1 (A)", lambda: decode_a(tar, meta0, pinned=False))
        # wrong first member
        tar3 = tdp / "bad3.tar.gz"
        with tarfile.open(tar3, "w:gz") as tf:
            aux = b"x\n"
            ta = tarfile.TarInfo("synth0/synth0_nodename.txt")
            ta.size = len(aux)
            tf.addfile(ta, io.BytesIO(aux))
        must_fail("missing .rb member", lambda: decode_a(tar3, meta0, pinned=False))
        # pinned-header mismatch
        wrong = dict(meta0, nnz=meta0["nnz"] + 1)
        tar4 = tdp / "synth0.tar.gz"
        synth_tar(tar4, "synth0", synth_rb("synth0", 9000, n, cols, (5, width), (7, 2)))
        must_fail("pinned nnz mismatch", lambda: decode_a(tar4, wrong, pinned=True))
        # 3) Little-endian output.
        assert le_bytes(array.array("I", [1, 0x01020304])) == b"\x01\x00\x00\x00\x04\x03\x02\x01"
        # 4) Pinned table sanity.
        ms = metas()
        assert len(ms) == EXPECTED_TARBALLS and sum(m["tar_bytes"] for m in ms) == EXPECTED_TAR_BYTES
        assert sum(m["n"] + 1 for m in ms) == EXPECTED_VALUES
        assert len({m["name"] for m in ms}) == len(ms)
        for m in ms:
            assert m["ptrcrd"] == -(-(m["n"] + 1) // parse_fmt(m["ptrfmt"])[0]), m["name"]
            assert m["indcrd"] == -(-m["nnz"] // parse_fmt(m["indfmt"])[0]), m["name"]
            assert m["nnz"] + 1 <= U32_MAX
    print("selftest_ok")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("selftest")
    c = sub.add_parser("check-download")
    c.add_argument("--downloads", required=True)
    c.add_argument("--name")
    for nm in ("build", "verify"):
        b = sub.add_parser(nm)
        b.add_argument("--downloads", required=True)
        b.add_argument("--samples-dir", required=True)
        b.add_argument("--index", required=True)
        b.add_argument("--stats", required=True)
        b.add_argument("--data-root", required=True)
        if nm == "verify":
            b.add_argument("--manifest")
    args = ap.parse_args()
    if args.cmd == "list":
        for m in metas():
            print(m["name"], tar_file(m), m["tar_bytes"])
    elif args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-download":
        check_download(Path(args.downloads), args.name)
    elif args.cmd == "build":
        build(args)
    elif args.cmd == "verify":
        verify(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
