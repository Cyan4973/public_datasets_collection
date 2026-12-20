#!/usr/bin/env python3
"""T-LESS v2 test_kinect depth frames: zip-member pinning, strict 16-bit PNG decode,
build and verify.  Pure standard library (zlib, struct, zipfile only in the self-test).

Subcommands
  selftest                         synthetic PNG (all 5 filters) + synthetic zip member tests
  discover --tails DIR --out TSV   parse range-fetched zip tails (EOCD + central directory)
  list --table TSV                 print the pinned download jobs (one line per member)
  extract ...                      validate a range-fetched member, inflate, CRC-check, store
  build --data-root DIR            decode selected frames -> raw uint16 LE samples + index
  verify --data-root DIR           independently re-derive and check everything
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "cvut_tless_kinect2_tof_depth_frames_u16"
SERIES_ID = "kinect2_tof_depth_u16"
BASE_URL = "http://ptak.felk.cvut.cz/darwin/t-less/v2/"
SCENES = [f"{i:02d}" for i in range(1, 21)]
VIEWS_PER_SCENE = 504
VIEW_STEP = 36  # 504 views = 7 elevation rings x 72 azimuths; step 36 -> 2 opposite azimuths per ring
SELECTED_VIEWS = list(range(0, VIEWS_PER_SCENE, VIEW_STEP))  # 14 views per scene
WIDTH, HEIGHT = 720, 540
VALUES_PER_FRAME = WIDTH * HEIGHT
SAMPLE_BYTES = VALUES_PER_FRAME * 2
EXPECTED_FRAMES = len(SCENES) * len(SELECTED_VIEWS)
PNG_SIG = b"\x89PNG\r\n\x1a\n"
TABLE_FIELDS = [
    "scene", "zip_size", "etag", "kind", "view", "member", "local_offset",
    "range_end", "comp_size", "uncomp_size", "crc32",
]

if sys.byteorder != "little":
    raise SystemExit("this tool assumes a little-endian host for array('H') round trips")


def zip_url(scene: str) -> str:
    return f"{BASE_URL}t-less_v2_test_kinect_{scene}.zip"


# ----------------------------------------------------------------------------- PNG

def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def unfilter(filtered: bytes, width: int, height: int, bpp: int) -> tuple[bytearray, collections.Counter]:
    row_bytes = width * bpp
    stride = row_bytes + 1
    if len(filtered) != height * stride:
        raise ValueError(f"decoded scanline size {len(filtered)} != {height * stride}")
    out = bytearray(height * row_bytes)
    prev = bytearray(row_bytes)
    used = collections.Counter()
    for y in range(height):
        ftype = filtered[y * stride]
        cur = bytearray(filtered[y * stride + 1:(y + 1) * stride])
        used[ftype] += 1
        if ftype == 0:
            pass
        elif ftype == 1:
            for i in range(bpp, row_bytes):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif ftype == 2:
            cur = bytearray((a + b) & 0xFF for a, b in zip(cur, prev))
        elif ftype == 3:
            for i in range(bpp):
                cur[i] = (cur[i] + (prev[i] >> 1)) & 0xFF
            for i in range(bpp, row_bytes):
                cur[i] = (cur[i] + ((cur[i - bpp] + prev[i]) >> 1)) & 0xFF
        elif ftype == 4:
            for i in range(bpp):
                cur[i] = (cur[i] + prev[i]) & 0xFF
            for i in range(bpp, row_bytes):
                cur[i] = (cur[i] + _paeth(cur[i - bpp], prev[i], prev[i - bpp])) & 0xFF
        else:
            raise ValueError(f"invalid PNG filter type {ftype} on row {y}")
        out[y * row_bytes:(y + 1) * row_bytes] = cur
        prev = cur
    return out, used


def decode_png_gray16(data: bytes, expect_w: int | None = WIDTH, expect_h: int | None = HEIGHT) -> tuple[bytes, dict]:
    """Strict decode of a 16-bit grayscale non-interlaced PNG. Returns (uint16 LE bytes, info)."""
    if data[:8] != PNG_SIG:
        raise ValueError("bad PNG signature")
    pos = 8
    ihdr = None
    idat = []
    seen_idat_end = False
    saw_iend = False
    chunk_types = []
    while pos < len(data):
        if pos + 8 > len(data):
            raise ValueError("truncated chunk header")
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if len(body) != length or pos + 12 + length > len(data):
            raise ValueError("truncated chunk")
        (crc,) = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise ValueError(f"chunk CRC mismatch in {ctype!r}")
        chunk_types.append(ctype.decode("latin-1"))
        pos += 12 + length
        if ihdr is None and ctype != b"IHDR":
            raise ValueError("first chunk is not IHDR")
        if ctype == b"IHDR":
            if ihdr is not None or length != 13:
                raise ValueError("bad IHDR")
            ihdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            if seen_idat_end:
                raise ValueError("non-contiguous IDAT chunks")
            idat.append(body)
        elif ctype == b"IEND":
            saw_iend = True
            break
        else:
            if idat:
                seen_idat_end = True
            if not (ctype[0] & 0x20):  # critical chunk other than IHDR/IDAT/IEND (e.g. PLTE)
                raise ValueError(f"unexpected critical chunk {ctype!r}")
    if not saw_iend or pos != len(data):
        raise ValueError("missing IEND or trailing bytes after IEND")
    if not idat:
        raise ValueError("no IDAT")
    w, h, depth, color, comp, filt, interlace = ihdr
    if (depth, color, comp, filt, interlace) != (16, 0, 0, 0, 0):
        raise ValueError(f"unsupported PNG layout depth={depth} color={color} comp={comp} filter={filt} interlace={interlace}")
    if expect_w is not None and (w, h) != (expect_w, expect_h):
        raise ValueError(f"unexpected size {w}x{h}, want {expect_w}x{expect_h}")
    d = zlib.decompressobj()
    filtered = d.decompress(b"".join(idat))
    filtered += d.flush()
    if not d.eof or d.unused_data:
        raise ValueError("incomplete zlib stream or trailing data in IDAT")
    raw_be, used = unfilter(filtered, w, h, 2)
    le = bytearray(len(raw_be))
    le[0::2] = raw_be[1::2]
    le[1::2] = raw_be[0::2]
    return bytes(le), {"width": w, "height": h, "filters": dict(sorted(used.items())), "chunks": chunk_types}


def png_ihdr(data: bytes) -> tuple:
    if data[:8] != PNG_SIG or data[12:16] != b"IHDR":
        raise ValueError("not a PNG with leading IHDR")
    return struct.unpack(">IIBBBBB", data[16:29])


# ----------------------------------------------------------------------------- zip

def parse_tail(tail: bytes, zip_size: int) -> list[dict]:
    """Parse EOCD + central directory from the last len(tail) bytes of a zip of size zip_size."""
    base = zip_size - len(tail)
    e = tail.rfind(b"PK\x05\x06")
    if e < 0 or len(tail) - e < 22:
        raise ValueError("EOCD not found in tail")
    sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen = struct.unpack("<IHHHHIIH", tail[e:e + 22])
    if e + 22 + clen != len(tail):
        raise ValueError("EOCD comment length does not reach end of file")
    if disk or cd_disk or n_disk != n_total or 0xFFFFFFFF in (cd_size, cd_off) or n_total == 0xFFFF:
        raise ValueError("multi-disk or zip64 archive not supported")
    if cd_off + cd_size != base + e:
        raise ValueError("central directory does not end at EOCD")
    if cd_off < base:
        raise ValueError("tail too short to contain the central directory")
    p = cd_off - base
    entries = []
    while p < e:
        f = struct.unpack("<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        if f[0] != 0x02014B50:
            raise ValueError("bad central directory signature")
        flags, method, crc, csize, usize, nlen, xlen, cmlen, loff = f[3], f[4], f[7], f[8], f[9], f[10], f[11], f[12], f[16]
        name = tail[p + 46:p + 46 + nlen].decode("utf-8")
        entries.append({"name": name, "flags": flags, "method": method, "crc32": crc,
                        "comp_size": csize, "uncomp_size": usize, "local_offset": loff})
        p += 46 + nlen + xlen + cmlen
    if p != e or len(entries) != n_total:
        raise ValueError("central directory entry count mismatch")
    offsets = sorted(x["local_offset"] for x in entries) + [cd_off]
    nxt = {offsets[i]: offsets[i + 1] for i in range(len(offsets) - 1)}
    for x in entries:
        x["range_end"] = nxt[x["local_offset"]] - 1
    return entries


def extract_member(blob: bytes, row: dict) -> bytes:
    """Validate a local file header + deflate data range against the pinned central directory row."""
    name = row["member"]
    if len(blob) != int(row["range_end"]) - int(row["local_offset"]) + 1:
        raise ValueError(f"{name}: range length {len(blob)} mismatch")
    (sig, ver, flags, method, mtime, mdate, crc, csize, usize, nlen, xlen) = struct.unpack("<IHHHHHIIIHH", blob[:30])
    if sig != 0x04034B50:
        raise ValueError(f"{name}: bad local header signature")
    if flags & 0x1:
        raise ValueError(f"{name}: encrypted member")
    if method != 8:
        raise ValueError(f"{name}: compression method {method}, want 8 (deflate)")
    lname = blob[30:30 + nlen].decode("utf-8")
    if lname != name:
        raise ValueError(f"{name}: local header name {lname!r} differs")
    want_crc, want_c, want_u = int(row["crc32"]), int(row["comp_size"]), int(row["uncomp_size"])
    if not flags & 0x8 and (crc, csize, usize) != (want_crc, want_c, want_u):
        raise ValueError(f"{name}: local header crc/sizes differ from central directory")
    start = 30 + nlen + xlen  # local extra length re-read here; may differ from the central directory's
    comp = blob[start:start + want_c]
    if len(comp) != want_c:
        raise ValueError(f"{name}: compressed data truncated")
    d = zlib.decompressobj(-15)
    out = d.decompress(comp) + d.flush()
    if not d.eof or d.unused_data:
        raise ValueError(f"{name}: deflate stream incomplete or overlong")
    if len(out) != want_u:
        raise ValueError(f"{name}: inflated {len(out)} bytes, want {want_u}")
    if zlib.crc32(out) & 0xFFFFFFFF != want_crc:
        raise ValueError(f"{name}: CRC32 mismatch")
    return out


# ----------------------------------------------------------------------------- info.yml

INFO_RE = re.compile(r"^(\d+):\s*$")


def parse_info(text: str) -> dict[int, dict[str, str]]:
    """Minimal parser for BOP/T-LESS info.yml: top-level '<view>:' keys with 'key: value' children."""
    views: dict[int, dict[str, str]] = {}
    cur = None
    for line in text.splitlines():
        if not line.strip():
            continue
        m = INFO_RE.match(line)
        if m:
            cur = int(m.group(1))
            if cur in views:
                raise ValueError(f"duplicate view {cur} in info.yml")
            views[cur] = {}
            continue
        if cur is None or not line.startswith("  ") or ":" not in line:
            raise ValueError(f"unexpected info.yml line: {line[:80]!r}")
        k, v = line.strip().split(":", 1)
        views[cur][k.strip()] = v.strip()
    return views


def check_info(views: dict[int, dict[str, str]], scene: str) -> None:
    if sorted(views) != list(range(VIEWS_PER_SCENE)):
        raise ValueError(f"scene {scene}: info.yml does not list views 0..{VIEWS_PER_SCENE - 1}")
    for v in SELECTED_VIEWS:
        rec = views[v]
        if rec.get("depth_scale") != "0.1":
            raise ValueError(f"scene {scene} view {v}: depth_scale {rec.get('depth_scale')!r}, want 0.1")
        if rec.get("mode") != "0":
            raise ValueError(f"scene {scene} view {v}: mode {rec.get('mode')!r}, want 0")
        if "cam_K" not in rec:
            raise ValueError(f"scene {scene} view {v}: missing cam_K")


# ----------------------------------------------------------------------------- table

def read_table(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != TABLE_FIELDS:
            raise ValueError("member table header mismatch")
        for line in fh:
            vals = line.rstrip("\n").split("\t")
            rows.append(dict(zip(TABLE_FIELDS, vals)))
    return rows


def check_table(rows: list[dict]) -> None:
    depth = [r for r in rows if r["kind"] == "depth"]
    info = [r for r in rows if r["kind"] == "info"]
    if len(depth) != EXPECTED_FRAMES or len(info) != len(SCENES) or len(rows) != len(depth) + len(info):
        raise ValueError("member table counts mismatch")
    for s in SCENES:
        views = sorted(int(r["view"]) for r in depth if r["scene"] == s)
        if views != SELECTED_VIEWS:
            raise ValueError(f"scene {s}: selected views mismatch")
        for r in depth:
            if r["scene"] == s and r["member"] != f"{s}/depth/{int(r['view']):04d}.png":
                raise ValueError(f"bad member name {r['member']}")


def local_name(row: dict) -> str:
    return row["member"]  # '<scene>/depth/NNNN.png' or '<scene>/info.yml'


# ----------------------------------------------------------------------------- statistics

def frame_stats(le: bytes) -> dict:
    vals = array.array("H")
    vals.frombytes(le)
    n = len(vals)
    nz = [v for v in vals if v]
    zeros = n - len(nz)
    st = {
        "zero_fraction": round(zeros / n, 6),
        "min": min(vals), "max": max(vals),
        "nonzero_min": min(nz) if nz else 0,
        "nonzero_max": max(nz) if nz else 0,
        "distinct_values": len(set(vals)),
        "nonzero_div10_fraction": round(sum(1 for v in nz if v % 10 == 0) / len(nz), 6) if nz else 0.0,
    }
    # Level spacing: gaps between consecutive distinct nonzero values (Kinect v2 T-LESS frames sit on a
    # ~10.27-code quasi-lattice, so nearly all gaps are 10 or 11).
    levels = sorted(set(nz))
    gaps = [b - a for a, b in zip(levels, levels[1:])]
    st["level_gap_10_11_fraction"] = round(sum(1 for g in gaps if g in (10, 11)) / len(gaps), 6) if gaps else 0.0
    small = [g for g in gaps if g in (10, 11)]
    st["level_step_estimate"] = round(sum(small) / len(small), 4) if small else 0.0
    return st


def delta_hist(le: bytes, width: int) -> collections.Counter:
    """Histogram of horizontal deltas between adjacent pixels that are both nonzero."""
    vals = array.array("H")
    vals.frombytes(le)
    c = collections.Counter()
    for y in range(len(vals) // width):
        row = vals[y * width:(y + 1) * width]
        c.update(b - a for a, b in zip(row, row[1:]) if a and b)
    return c


# ----------------------------------------------------------------------------- commands

def cmd_selftest(_args) -> None:
    import random
    import zipfile

    rng = random.Random(1234)
    w, h = 37, 11
    raw = bytearray()
    for y in range(h):
        for x in range(w):
            v = 0 if rng.random() < 0.2 else (7000 + 10 * ((x * 3 + y * 7) % 50) + rng.choice((0, 0, 1, -1)))
            raw += struct.pack(">H", v & 0xFFFF)
    raw[0:2] = b"\xff\xfe"
    row_bytes, bpp = w * 2, 2
    filtered = bytearray()
    prev = bytearray(row_bytes)
    for y in range(h):
        cur = raw[y * row_bytes:(y + 1) * row_bytes]
        ft = y % 5
        enc = bytearray(row_bytes)
        for i in range(row_bytes):
            a = cur[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            pred = (0, a, b, (a + b) >> 1, _paeth(a, b, c))[ft]
            enc[i] = (cur[i] - pred) & 0xFF
        filtered += bytes([ft]) + enc
        prev = cur

    def chunk(t, body):
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)

    comp = zlib.compress(bytes(filtered), 9)
    png = (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, 0, 0, 0, 0))
           + chunk(b"tEXt", b"k\x00v") + chunk(b"IDAT", comp[:50]) + chunk(b"IDAT", comp[50:]) + chunk(b"IEND", b""))
    le, info = decode_png_gray16(png, w, h)
    want = bytearray(len(raw))
    want[0::2] = raw[1::2]
    want[1::2] = raw[0::2]
    assert le == bytes(want), "PNG decode mismatch"
    assert info["filters"] == {0: 3, 1: 2, 2: 2, 3: 2, 4: 2}, info
    # negative tests
    for bad in (png[:-1], png.replace(b"IHDR" + struct.pack(">II", w, h) + b"\x10", b"IHDR" + struct.pack(">II", w, h) + b"\x08")):
        try:
            decode_png_gray16(bad, w, h)
        except ValueError:
            pass
        else:
            raise AssertionError("corrupt PNG accepted")
    bad_layout = (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, 0, 0, 0, 1))
                  + chunk(b"IDAT", comp) + chunk(b"IEND", b""))
    try:
        decode_png_gray16(bad_layout, w, h)
    except ValueError:
        pass
    else:
        raise AssertionError("interlaced PNG accepted")

    # synthetic zip: tail parsing + member extraction
    buf = io.BytesIO()
    payloads = {"01/info.yml": b"0:\n  depth_scale: 0.1\n", "01/depth/0000.png": png, "01/rgb/0000.png": os.urandom(999)}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for k, v in payloads.items():
            zf.writestr(k, v)
    zb = buf.getvalue()
    ents = parse_tail(zb[-2000:] if len(zb) > 2000 else zb, len(zb))
    assert len(ents) == 3
    for x in ents:
        row = {"member": x["name"], "local_offset": x["local_offset"], "range_end": x["range_end"],
               "crc32": x["crc32"], "comp_size": x["comp_size"], "uncomp_size": x["uncomp_size"]}
        blob = zb[x["local_offset"]:x["range_end"] + 1]
        assert extract_member(blob, row) == payloads[x["name"]], x["name"]
        corrupt = bytearray(blob)
        corrupt[-5] ^= 0xFF
        try:
            out = extract_member(bytes(corrupt), row)
        except (ValueError, zlib.error):
            pass
        else:
            raise AssertionError(f"corrupted member {x['name']} accepted ({len(out)})")
    # info parser
    v = parse_info("0:\n  cam_K: [1, 2]\n  depth_scale: 0.1\n  mode: 0\n1:\n  depth_scale: 0.1\n")
    assert v == {0: {"cam_K": "[1, 2]", "depth_scale": "0.1", "mode": "0"}, 1: {"depth_scale": "0.1"}}
    # stats
    st = frame_stats(struct.pack("<4H", 0, 10, 20, 21))
    assert st["zero_fraction"] == 0.25 and abs(st["nonzero_div10_fraction"] - 2 / 3) < 1e-5
    assert st["level_gap_10_11_fraction"] == 0.5 and st["level_step_estimate"] == 10.0, st
    print("selftest ok (PNG filters 0-4, chunk/zlib/layout rejection, zip tail + member CRC, info.yml, stats)")


def cmd_discover(args) -> None:
    tails = Path(args.tails)
    out_rows = []
    for s in SCENES:
        hdr = (tails / f"{s}.headers").read_text(encoding="latin-1")
        crs = [l for l in hdr.splitlines() if l.lower().startswith("content-range:")]
        ets = [l for l in hdr.splitlines() if l.lower().startswith("etag:")]
        zip_size = int(crs[-1].strip().split("/")[-1])
        etag = ets[-1].split(":", 1)[1].strip().strip('"')
        if not etag.startswith(f"{zip_size:x}-"):
            raise ValueError(f"scene {s}: ETag {etag} does not encode the size {zip_size:x}")
        ents = parse_tail((tails / f"{s}.tail").read_bytes(), zip_size)
        by_name = {x["name"]: x for x in ents}
        depth_names = sorted(n for n in by_name if n.startswith(f"{s}/depth/") and n.endswith(".png"))
        if depth_names != [f"{s}/depth/{v:04d}.png" for v in range(VIEWS_PER_SCENE)]:
            raise ValueError(f"scene {s}: unexpected depth member set ({len(depth_names)})")
        picks = [("info", -1, f"{s}/info.yml")] + [("depth", v, f"{s}/depth/{v:04d}.png") for v in SELECTED_VIEWS]
        for kind, view, name in picks:
            x = by_name[name]
            if x["method"] != 8 or x["flags"] & 1:
                raise ValueError(f"{name}: method {x['method']} flags {x['flags']}")
            out_rows.append([s, zip_size, etag, kind, view, name, x["local_offset"], x["range_end"],
                             x["comp_size"], x["uncomp_size"], x["crc32"]])
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(TABLE_FIELDS) + "\n")
        for r in out_rows:
            fh.write("\t".join(str(v) for v in r) + "\n")
    rows = read_table(Path(args.out))
    check_table(rows)
    total = sum(int(r["range_end"]) - int(r["local_offset"]) + 1 for r in rows)
    print(f"wrote {len(rows)} members, range bytes {total}")


def cmd_list(args) -> None:
    rows = read_table(Path(args.table))
    check_table(rows)
    for r in rows:
        print("\t".join([r["scene"], r["zip_size"], r["etag"], r["member"], r["local_offset"], r["range_end"],
                         str(int(r["range_end"]) - int(r["local_offset"]) + 1)]))


def find_row(rows: list[dict], member: str) -> dict:
    for r in rows:
        if r["member"] == member:
            return r
    raise SystemExit(f"member {member} not in table")


def validate_payload(row: dict, payload: bytes) -> None:
    if row["kind"] == "depth":
        ihdr = png_ihdr(payload)
        if ihdr != (WIDTH, HEIGHT, 16, 0, 0, 0, 0):
            raise ValueError(f"{row['member']}: IHDR {ihdr}, want 720x540 16-bit gray non-interlaced")
    else:
        check_info(parse_info(payload.decode("utf-8")), row["scene"])


def cmd_extract(args) -> None:
    rows = read_table(Path(args.table))
    row = find_row(rows, args.member)
    payload = extract_member(Path(args.range_file).read_bytes(), row)
    validate_payload(row, payload)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, out)


def cmd_check(args) -> None:
    """Exit 0 if an already-extracted member matches its pinned size + CRC32 (used for resume)."""
    rows = read_table(Path(args.table))
    row = find_row(rows, args.member)
    p = Path(args.file)
    data = p.read_bytes()
    if len(data) != int(row["uncomp_size"]) or zlib.crc32(data) & 0xFFFFFFFF != int(row["crc32"]):
        raise SystemExit(1)
    validate_payload(row, data)


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/scene{row['scene']}_view{int(row['view']):04d}_h{HEIGHT}_w{WIDTH}_u16le.bin"


def load_sources(data_root: Path, rows: list[dict]):
    dl = data_root / "downloads" / DATASET_ID
    for s in SCENES:
        irow = next(r for r in rows if r["kind"] == "info" and r["scene"] == s)
        info_bytes = (dl / local_name(irow)).read_bytes()
        if len(info_bytes) != int(irow["uncomp_size"]) or zlib.crc32(info_bytes) & 0xFFFFFFFF != int(irow["crc32"]):
            raise ValueError(f"{irow['member']}: local file does not match pin")
        check_info(parse_info(info_bytes.decode("utf-8")), s)
    for r in rows:
        if r["kind"] != "depth":
            continue
        data = (dl / local_name(r)).read_bytes()
        if len(data) != int(r["uncomp_size"]) or zlib.crc32(data) & 0xFFFFFFFF != int(r["crc32"]):
            raise ValueError(f"{r['member']}: local file does not match pin")
        yield r, data


def gate_frame(name: str, st: dict) -> None:
    if st["min"] == st["max"]:
        raise ValueError(f"{name}: constant frame")
    if st["zero_fraction"] > 0.8:
        raise ValueError(f"{name}: zero fraction {st['zero_fraction']} > 0.8")
    if st["distinct_values"] < 64:
        raise ValueError(f"{name}: only {st['distinct_values']} distinct values")
    if not (3000 <= st["nonzero_min"] and st["nonzero_max"] <= 65535):
        raise ValueError(f"{name}: nonzero range {st['nonzero_min']}..{st['nonzero_max']} implausible for Kinect v2 0.1 mm")
    if st["level_gap_10_11_fraction"] < 0.8 or not (10.1 <= st["level_step_estimate"] <= 10.45):
        raise ValueError(f"{name}: level lattice off-regime (gap10/11 fraction {st['level_gap_10_11_fraction']}, "
                         f"step {st['level_step_estimate']}; expected ~10.27-code quasi-lattice)")


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    rows = read_table(Path(args.table))
    check_table(rows)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for p in out_dir.glob("*.bin"):
        p.unlink()
    index_rows, frames = [], []
    gdelta = collections.Counter()
    tot_nz = tot_div10 = tot_zero = 0
    filters_total = collections.Counter()
    for r, png in load_sources(data_root, rows):
        le, info = decode_png_gray16(png)
        if len(le) != SAMPLE_BYTES:
            raise ValueError("decoded size mismatch")
        st = frame_stats(le)
        gate_frame(r["member"], st)
        dh = delta_hist(le, WIDTH)
        gdelta.update(dh)
        nz = VALUES_PER_FRAME - round(st["zero_fraction"] * VALUES_PER_FRAME)
        tot_zero += VALUES_PER_FRAME - nz
        tot_nz += nz
        tot_div10 += round(st["nonzero_div10_fraction"] * nz)
        filters_total.update(info["filters"])
        rel = sample_rel(r)
        (data_root / rel).write_bytes(le)
        sha = hashlib.sha256(le).hexdigest()
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": SAMPLE_BYTES, "value_count": VALUES_PER_FRAME,
            "shape": [HEIGHT, WIDTH], "scene": r["scene"], "view": int(r["view"]),
            "source_member": r["member"], "source_zip": zip_url(r["scene"]), "source_crc32": int(r["crc32"]),
            "sha256": sha, **st,
        })
        frames.append({"member": r["member"], **st, "filters": info["filters"]})
        print(f"{r['member']}: zero={st['zero_fraction']:.4f} nz={st['nonzero_min']}..{st['nonzero_max']} "
              f"distinct={st['distinct_values']} div10={st['nonzero_div10_fraction']:.3f}", flush=True)
    if len(index_rows) != EXPECTED_FRAMES:
        raise ValueError("frame count mismatch")
    shas = [x["sha256"] for x in index_rows]
    if len(set(shas)) != len(shas):
        raise ValueError("duplicate frames")
    idx_dir = data_root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for x in index_rows:
            fh.write(json.dumps(x, sort_keys=True) + "\n")
    ndelta = sum(gdelta.values())
    zero_delta = gdelta.get(0, 0)
    nonzero_d = {k: v for k, v in gdelta.items() if k}
    nzd_total = sum(nonzero_d.values())
    top = sorted(nonzero_d.items(), key=lambda kv: -kv[1])[:24]
    ent = -sum(v / ndelta * math.log2(v / ndelta) for v in gdelta.values())
    stats = {
        "dataset_id": DATASET_ID, "frames": len(index_rows), "values": len(index_rows) * VALUES_PER_FRAME,
        "bytes": len(index_rows) * SAMPLE_BYTES,
        "global_zero_fraction": round(tot_zero / (tot_zero + tot_nz), 6),
        "global_nonzero_div10_fraction": round(tot_div10 / tot_nz, 6),
        "zero_fraction_range": [min(f["zero_fraction"] for f in frames), max(f["zero_fraction"] for f in frames)],
        "nonzero_value_range": [min(f["nonzero_min"] for f in frames), max(f["nonzero_max"] for f in frames)],
        "level_step_estimate_range": [min(f["level_step_estimate"] for f in frames), max(f["level_step_estimate"] for f in frames)],
        "level_gap_10_11_fraction_min": min(f["level_gap_10_11_fraction"] for f in frames),
        "distinct_values_range": [min(f["distinct_values"] for f in frames), max(f["distinct_values"] for f in frames)],
        "horizontal_delta_pairs_both_nonzero": ndelta,
        "horizontal_delta_zero_fraction": round(zero_delta / ndelta, 6),
        "horizontal_delta_entropy_bits": round(ent, 4),
        "nonzero_delta_div10_fraction": round(sum(v for k, v in nonzero_d.items() if k % 10 == 0) / nzd_total, 6),
        "nonzero_delta_mod10_in_0_1_9_fraction": round(sum(v for k, v in nonzero_d.items() if k % 10 in (0, 1, 9)) / nzd_total, 6),
        "top_nonzero_deltas": [[k, v, round(v / ndelta, 6)] for k, v in top],
        "png_filter_rows": dict(sorted(filters_total.items())),
        "frames_detail": frames,
    }
    fdir = data_root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    summary = {k: v for k, v in stats.items() if k != "frames_detail"}
    print(json.dumps(summary, indent=1))


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    rows = read_table(Path(args.table))
    check_table(rows)
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(idx) != EXPECTED_FRAMES:
        raise ValueError(f"index has {len(idx)} rows, want {EXPECTED_FRAMES}")
    by_path = {x["sample_path"]: x for x in idx}
    if len(by_path) != len(idx):
        raise ValueError("duplicate sample paths in index")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    want_names = sorted(Path(sample_rel(r)).name for r in rows if r["kind"] == "depth")
    if on_disk != want_names:
        raise ValueError("sample directory contents differ from the expected frame set")
    seen = set()
    total_bytes = 0
    for r, png in load_sources(data_root, rows):
        rel = sample_rel(r)
        x = by_path.get(rel)
        if x is None:
            raise ValueError(f"{rel} missing from index")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"), ("bit_width", 16),
                     ("endianness", "little"), ("element_size_bytes", 2), ("sample_size_bytes", SAMPLE_BYTES),
                     ("value_count", VALUES_PER_FRAME), ("source_member", r["member"])):
            if x.get(k) != v:
                raise ValueError(f"{rel}: index field {k}={x.get(k)!r}, want {v!r}")
        stored = (data_root / rel).read_bytes()
        if len(stored) != SAMPLE_BYTES:
            raise ValueError(f"{rel}: size {len(stored)}")
        le, _ = decode_png_gray16(png)
        if le != stored:
            raise ValueError(f"{rel}: stored bytes differ from a fresh decode of {r['member']}")
        sha = hashlib.sha256(stored).hexdigest()
        if sha != x["sha256"] or sha in seen:
            raise ValueError(f"{rel}: sha256 mismatch or duplicate")
        seen.add(sha)
        st = frame_stats(stored)
        for k, v in st.items():
            if x.get(k) != v:
                raise ValueError(f"{rel}: recomputed {k}={v} differs from index {x.get(k)}")
        gate_frame(rel, st)
        total_bytes += len(stored)
    if len(seen) != EXPECTED_FRAMES:
        raise ValueError("verified frame count mismatch")
    # cross-check manifest totals
    try:
        import tomllib
        man = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
        ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
        if ser["sample_count"] != EXPECTED_FRAMES or ser["total_size_bytes"] != total_bytes:
            raise ValueError(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != {EXPECTED_FRAMES}/{total_bytes}")
    except ModuleNotFoundError:
        pass
    print(f"verify ok: {len(seen)} frames, {total_bytes} bytes, all re-decoded byte-identical, stats and gates re-checked")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("discover"); p.add_argument("--tails", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("list"); p.add_argument("--table", required=True)
    p = sub.add_parser("extract")
    for a in ("--table", "--member", "--range-file", "--out"):
        p.add_argument(a, required=True)
    p = sub.add_parser("check")
    for a in ("--table", "--member", "--file"):
        p.add_argument(a, required=True)
    p = sub.add_parser("build"); p.add_argument("--table", required=True); p.add_argument("--data-root", required=True)
    p = sub.add_parser("verify"); p.add_argument("--table", required=True); p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "discover": cmd_discover, "list": cmd_list, "extract": cmd_extract,
     "check": cmd_check, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
