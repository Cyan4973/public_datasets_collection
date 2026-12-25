#!/usr/bin/env python3
"""Amazon Prime Air AOT sky-camera frames: discovery helpers, payload checks,
strict PNG decode and build.

Pure standard library; never touches the network (download.sh / discover.sh
do all I/O with curl). Subcommands:

  prefixes <xml>...              print CommonPrefixes of S3 list pages
  token <xml>                    print the URL-encoded NextContinuationToken (or nothing)
  keys <xml>...                  print "key<TAB>size<TAB>etag" of Contents
  select <total> <n>             print the selected 0-based indices
  check-license <yaml>           licence line present in the AWS registry YAML
  check-selection <tsv>          structural check of the committed selection
  check-png <path> <size> <md5>  pinned size + MD5 + strict IHDR check of one PNG
  build <data_root> <tsv>        decode every selected frame, write samples + index
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from itertools import accumulate
from pathlib import Path

DATASET_ID = "aws_airborne_object_tracking_sky_camera_frames_u8"
SERIES_ID = "sky_camera_grey_level_u8"
BUCKET_URL = "https://airborne-obj-detection-challenge-training.s3.amazonaws.com"

WIDTH = 2448
HEIGHT = 2048
FRAME_BYTES = WIDTH * HEIGHT
N_SELECT = 72
TOTAL_SEQUENCES = 4154
LICENSE_LINE = (
    "License: Community Data License Agreement \u2013 Permissive, Version 1.0 "
    "https://cdla.dev/permissive-1-0/"
)
PNG_SIG = b"\x89PNG\r\n\x1a\n"
S3NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"

# Degeneracy thresholds (shared with the verifier by value, not by import).
MIN_DISTINCT = 32
MAX_MODAL_FRACTION = 0.5
MAX_SATURATED_FRACTION = 0.5
MAX_ZERO_FRACTION = 0.5

KEY_RE = re.compile(
    r"^part([123])/Images/([0-9a-f]{32})/([0-9]+)\2\.png$"
)
TSV_FIELDS = [
    "ordinal", "global_index", "part", "sequence_id", "frames_in_sequence",
    "middle_index", "key", "size_bytes", "etag_md5",
]


class PNGError(ValueError):
    pass


# ---------------------------------------------------------------- discovery
def _root(path: str):
    root = ET.parse(path).getroot()
    if root.tag != S3NS + "ListBucketResult":
        raise SystemExit(f"{path}: not an S3 ListBucketResult")
    return root


def cmd_prefixes(paths):
    for p in paths:
        for cp in _root(p).iter(S3NS + "CommonPrefixes"):
            print(cp.find(S3NS + "Prefix").text)


def cmd_token(path):
    root = _root(path)
    trunc = root.find(S3NS + "IsTruncated").text
    tok = root.find(S3NS + "NextContinuationToken")
    if trunc == "true":
        if tok is None:
            raise SystemExit(f"{path}: truncated listing without token")
        print(urllib.parse.quote(tok.text, safe=""))


def cmd_keys(paths):
    for p in paths:
        for c in _root(p).iter(S3NS + "Contents"):
            key = c.find(S3NS + "Key").text
            size = c.find(S3NS + "Size").text
            etag = c.find(S3NS + "ETag").text.strip('"')
            print(f"{key}\t{size}\t{etag}")


def select_indices(total: int, n: int):
    """Evenly spaced: the centre of each of n equal blocks of the sorted list."""
    return [((2 * i + 1) * total) // (2 * n) for i in range(n)]


# ---------------------------------------------------------------- checks
def check_license(path: str):
    text = Path(path).read_text(encoding="utf-8")
    if LICENSE_LINE not in text:
        raise SystemExit("FATAL: CDLA-Permissive-1.0 licence line missing from registry YAML")
    for needle in ("Name: Airborne Object Tracking Dataset",
                   "arn:aws:s3:::airborne-obj-detection-challenge-training",
                   "8-bit grayscale images and saved as PNG files"):
        if needle not in text:
            raise SystemExit(f"FATAL: registry YAML lacks {needle!r}")
    print("license_ok CDLA-Permissive-1.0")


def read_selection(path: str):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != TSV_FIELDS:
            raise SystemExit(f"FATAL: bad selection header {header}")
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            vals = line.rstrip("\n").split("\t")
            if len(vals) != len(TSV_FIELDS):
                raise SystemExit(f"FATAL: bad selection row {line!r}")
            rows.append(dict(zip(TSV_FIELDS, vals)))
    if len(rows) != N_SELECT:
        raise SystemExit(f"FATAL: selection has {len(rows)} rows, expected {N_SELECT}")
    want = select_indices(TOTAL_SEQUENCES, N_SELECT)
    seen = set()
    for i, r in enumerate(rows):
        m = KEY_RE.match(r["key"])
        if not m:
            raise SystemExit(f"FATAL: unexpected key {r['key']}")
        if int(r["ordinal"]) != i or int(r["global_index"]) != want[i]:
            raise SystemExit(f"FATAL: row {i} ordinal/global_index mismatch")
        if m.group(1) != r["part"][-1] or m.group(2) != r["sequence_id"]:
            raise SystemExit(f"FATAL: row {i} key does not match part/sequence")
        if int(r["middle_index"]) != int(r["frames_in_sequence"]) // 2:
            raise SystemExit(f"FATAL: row {i} is not the middle frame")
        if not re.fullmatch(r"[0-9a-f]{32}", r["etag_md5"]):
            raise SystemExit(f"FATAL: row {i} ETag is not a single-part MD5")
        if r["sequence_id"] in seen:
            raise SystemExit(f"FATAL: duplicate sequence {r['sequence_id']}")
        seen.add(r["sequence_id"])
    return rows


def sample_name(row) -> str:
    return f"{int(row['ordinal']):02d}_{row['part']}_{row['sequence_id']}_{row['key'].rsplit('/', 1)[1][:19]}.u8"


def check_png_file(path: str, size: int, md5: str):
    data = Path(path).read_bytes()
    if len(data) != size:
        raise PNGError(f"{path}: size {len(data)} != pinned {size}")
    got = hashlib.md5(data).hexdigest()
    if got != md5:
        raise PNGError(f"{path}: md5 {got} != pinned ETag {md5}")
    if data[:8] != PNG_SIG or data[12:16] != b"IHDR":
        raise PNGError(f"{path}: not a PNG starting with IHDR")
    w, h, depth, colour, comp, filt, inter = struct.unpack(">IIBBBBB", data[16:29])
    if (w, h, depth, colour, comp, filt, inter) != (WIDTH, HEIGHT, 8, 0, 0, 0, 0):
        raise PNGError(f"{path}: IHDR {(w, h, depth, colour, comp, filt, inter)} is not 2448x2048/8/grey/non-interlaced")
    return data


# ---------------------------------------------------------------- PNG decode
def parse_png(data: bytes, expect=(WIDTH, HEIGHT)) -> bytes:
    """Strict chunk walk. Returns the concatenated IDAT stream. Requires
    exactly `expect` (2448x2048), bit depth 8, colour type 0, no interlace."""
    if data[:8] != PNG_SIG:
        raise PNGError("bad PNG signature")
    pos = 8
    ihdr = None
    idat = []
    idat_state = 0
    seen_iend = False
    while pos < len(data):
        if pos + 12 > len(data):
            raise PNGError("truncated chunk header")
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise PNGError("truncated chunk")
        body = data[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length:end])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PNGError(f"CRC mismatch in {ctype!r}")
        pos = end
        if ihdr is None and ctype != b"IHDR":
            raise PNGError("first chunk is not IHDR")
        if ctype == b"IHDR":
            if ihdr is not None or length != 13:
                raise PNGError("bad IHDR")
            ihdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            if idat_state == 2:
                raise PNGError("non-consecutive IDAT chunks")
            idat_state = 1
            idat.append(body)
        elif ctype == b"IEND":
            seen_iend = True
            if pos != len(data):
                raise PNGError("data after IEND")
            break
        else:
            if idat_state == 1:
                idat_state = 2
            if ctype in (b"PLTE", b"tRNS"):
                raise PNGError(f"unsupported chunk {ctype!r}")
            if not (ctype[0] & 0x20):
                raise PNGError(f"unknown critical chunk {ctype!r}")
    if not seen_iend:
        raise PNGError("missing IEND")
    if not idat:
        raise PNGError("no IDAT")
    if ihdr != (expect[0], expect[1], 8, 0, 0, 0, 0):
        raise PNGError(f"IHDR {ihdr} is not {expect[0]}x{expect[1]}, depth 8, grey, non-interlaced")
    return b"".join(idat)


def _add_rows(a: bytes, b: bytes) -> bytes:
    """Bytewise (a + b) mod 256 via SWAR on big integers."""
    n = len(a)
    m7 = int.from_bytes(b"\x7f" * n, "little")
    m8 = int.from_bytes(b"\x80" * n, "little")
    x = int.from_bytes(a, "little")
    y = int.from_bytes(b, "little")
    return (((x & m7) + (y & m7)) ^ ((x ^ y) & m8)).to_bytes(n, "little")


def unfilter(raw: bytes, width: int, height: int) -> bytes:
    """Undo PNG scanline filters 0-4 at 1 byte per pixel."""
    stride = width
    if len(raw) != height * (stride + 1):
        raise PNGError(f"inflated length {len(raw)} != {height * (stride + 1)}")
    out = bytearray(height * stride)
    prev = bytes(stride)
    for y in range(height):
        base = y * (stride + 1)
        ftype = raw[base]
        line = raw[base + 1:base + 1 + stride]
        if ftype == 0:
            cur = bytes(line)
        elif ftype == 1:
            cur = bytes(v & 0xFF for v in accumulate(line))
        elif ftype == 2:
            cur = _add_rows(line, prev)
        elif ftype == 3:
            c = bytearray(line)
            p = prev
            left = 0
            for i in range(stride):
                left = (c[i] + ((left + p[i]) >> 1)) & 0xFF
                c[i] = left
            cur = bytes(c)
        elif ftype == 4:
            c = bytearray(line)
            p = prev
            a = 0
            cc = 0
            for i in range(stride):
                b = p[i]
                pa = b - cc if b >= cc else cc - b
                pb = a - cc if a >= cc else cc - a
                pc = a + b - cc - cc
                if pc < 0:
                    pc = -pc
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = cc
                a = (c[i] + pr) & 0xFF
                c[i] = a
                cc = b
            cur = bytes(c)
        else:
            raise PNGError(f"bad filter type {ftype} in row {y}")
        out[y * stride:(y + 1) * stride] = cur
        prev = cur
    return bytes(out)


def decode_png(data: bytes, expect=(WIDTH, HEIGHT)) -> bytes:
    idat = parse_png(data, expect)
    d = zlib.decompressobj()
    try:
        raw = d.decompress(idat)
    except zlib.error as e:
        raise PNGError(f"IDAT inflate failed: {e}")
    if not d.eof or d.unused_data:
        raise PNGError("IDAT zlib stream incomplete or with trailing data")
    return unfilter(raw, expect[0], expect[1])


# ---------------------------------------------------------------- stats
def frame_stats(pix: bytes):
    hist = [0] * 256
    for v, n in enumerate(map(pix.count, (bytes([i]) for i in range(256)))):
        hist[v] = n
    total = len(pix)
    distinct = sum(1 for n in hist if n)
    modal = max(range(256), key=lambda v: hist[v])
    mean = sum(v * n for v, n in enumerate(hist)) / total
    var = sum(n * (v - mean) ** 2 for v, n in enumerate(hist)) / total
    vmin = min(v for v in range(256) if hist[v])
    vmax = max(v for v in range(256) if hist[v])
    return {
        "min": vmin, "max": vmax, "mean": round(mean, 4), "std": round(var ** 0.5, 4),
        "distinct_values": distinct, "modal_value": modal,
        "modal_fraction": round(hist[modal] / total, 6),
        "zero_fraction": round(hist[0] / total, 6),
        "saturated_fraction": round(hist[255] / total, 6),
    }


def degenerate_reason(st):
    if st["min"] == st["max"]:
        return "constant frame"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"only {st['distinct_values']} distinct values"
    if st["modal_fraction"] > MAX_MODAL_FRACTION:
        return f"modal value covers {st['modal_fraction']:.3f} of pixels"
    if st["zero_fraction"] > MAX_ZERO_FRACTION:
        return f"all-black frame ({st['zero_fraction']:.3f} zeros)"
    if st["saturated_fraction"] > MAX_SATURATED_FRACTION:
        return f"saturated frame ({st['saturated_fraction']:.3f} at 255)"
    return None


# ---------------------------------------------------------------- build
def cmd_build(data_root: str, tsv: str):
    root = Path(data_root)
    rows = read_selection(tsv)
    dl = root / "downloads" / DATASET_ID / "frames"
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    if sdir.exists():
        for f in sdir.iterdir():
            f.unlink()
    sdir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    index = []
    digests = set()
    agg = hashlib.sha256()
    for r in rows:
        src = dl / r["part"] / r["key"].rsplit("/", 1)[1]
        data = check_png_file(str(src), int(r["size_bytes"]), r["etag_md5"])
        pix = decode_png(data)
        if len(pix) != FRAME_BYTES:
            raise SystemExit(f"FATAL: {src}: decoded {len(pix)} bytes")
        st = frame_stats(pix)
        why = degenerate_reason(st)
        if why:
            raise SystemExit(f"FATAL: {r['key']}: degenerate ({why})")
        h = hashlib.sha256(pix).hexdigest()
        if h in digests:
            raise SystemExit(f"FATAL: {r['key']}: duplicate pixel payload")
        digests.add(h)
        name = sample_name(r)
        (sdir / name).write_bytes(pix)
        agg.update(f"{name}\t{h}\n".encode())
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": FRAME_BYTES,
            "value_count": FRAME_BYTES,
            "sample_shape": [HEIGHT, WIDTH],
            "source_key": r["key"],
            "source_size_bytes": int(r["size_bytes"]),
            "source_etag_md5": r["etag_md5"],
            "sequence_id": r["sequence_id"],
            "part": r["part"],
            "frames_in_sequence": int(r["frames_in_sequence"]),
            "middle_index": int(r["middle_index"]),
            "sha256": h,
            **st,
        }
        index.append(row)
        print(f"sample {name} mean={st['mean']} std={st['std']} distinct={st['distinct_values']} "
              f"modal={st['modal_value']}@{st['modal_fraction']}", flush=True)
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    print(f"built samples={len(index)} bytes={len(index) * FRAME_BYTES} aggregate_sha256={agg.hexdigest()}")


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "prefixes":
        cmd_prefixes(argv[2:])
    elif cmd == "token":
        cmd_token(argv[2])
    elif cmd == "keys":
        cmd_keys(argv[2:])
    elif cmd == "select":
        for i in select_indices(int(argv[2]), int(argv[3])):
            print(i)
    elif cmd == "check-license":
        check_license(argv[2])
    elif cmd == "check-selection":
        rows = read_selection(argv[2])
        print(f"selection_ok rows={len(rows)} source_bytes={sum(int(r['size_bytes']) for r in rows)}")
    elif cmd == "check-png":
        try:
            check_png_file(argv[2], int(argv[3]), argv[4])
        except PNGError as e:
            raise SystemExit(f"FATAL: {e}")
        print(f"png_ok {argv[2]}")
    elif cmd == "build":
        cmd_build(argv[2], argv[3])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main(sys.argv)
