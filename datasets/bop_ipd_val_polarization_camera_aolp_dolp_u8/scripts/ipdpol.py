#!/usr/bin/env python3
"""BOP IPD (Intrinsic Industrial Plenoptic Dataset) validation split: real polarization-camera
angle-of-linear-polarization (AoLP) and degree-of-linear-polarization (DoLP) frames of camera 1
(val/<scene>/aolp_cam1/<frame>.png and val/<scene>/dolp_cam1/<frame>.png of ipd_val.zip).
ZIP64 member pinning, strict 8-bit grayscale PNG decode, build and verify.  Pure standard library.

Subcommands
  selftest                         synthetic PNG (all 5 filters, fast vs naive decoder) + ZIP64 tests
  discover --work DIR --out TSV    pin members from the zip's central directory (curl subprocess;
                                   metadata + 15 small scene_camera_cam1.json members only)
  list --table TSV                 print the pinned download jobs (one line per member)
  extract ...                      validate a range-fetched member, inflate, CRC-check, store
  check ...                        exit 0 if an extracted member matches its pin (resume)
  build --data-root DIR            decode every pinned frame -> raw uint8 samples + index
  verify --data-root DIR           independently re-derive (naive decoder) and check everything
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import io
import itertools
import json
import math
import os
import re
import struct
import subprocess
import sys
import zlib
from pathlib import Path

DATASET_ID = "bop_ipd_val_polarization_camera_aolp_dolp_u8"
HF_REVISION = "1fe57dbe4807598088c145a15c5bf94084e34191"
ZIP_URL = f"https://huggingface.co/datasets/bop-benchmark/ipd/resolve/{HF_REVISION}/ipd_val.zip"
ZIP_SIZE = 6071197868
ZIP_LFS_SHA256 = "da5cfa79c67235994375baaebc83919dd6b2c5296d4b75712e53dc9954666884"
CD_OFFSET = 6070478547
CD_SIZE = 719223
CD_ENTRIES = 6346
SCENES = [f"{i:06d}" for i in range(15)]
FRAMES_PER_CAMERA_IN_ZIP = 88  # 14 scenes x 6 + scene 000004 x 4
SELECT_POSITIONS = (0, 2, 4)   # positions in each scene's sorted frame list (scene 000004: 0, 2)
EXPECTED_FRAMES = 44           # per series: 14 x 3 + 2
SERIES = {"aolp": "aolp_cam1_u8", "dolp": "dolp_cam1_u8"}
KINDS = ("aolp", "dolp")
WIDTH, HEIGHT = 3840, 2160
VALUES_PER_FRAME = WIDTH * HEIGHT
SAMPLE_BYTES = VALUES_PER_FRAME
MODE_FATAL = 0.80
MIN_DISTINCT_FRAME = 64
MIN_DISTINCT_SERIES = 128
DELTA_ROW_STEP = 8  # horizontal-delta statistics use every 8th row (reported as sampled)
PNG_SIG = b"\x89PNG\r\n\x1a\n"
TABLE_FIELDS = ["scene", "kind", "frame", "member", "local_offset", "range_end",
                "comp_size", "uncomp_size", "crc32"]
POL_RE = re.compile(r"^val/(\d{6})/(aolp|dolp)_cam1/(\d{6})\.png$")
CAM_RE = re.compile(r"^val/(\d{6})/scene_camera_cam1\.json$")


# ----------------------------------------------------------------------------- PNG (fast path, build)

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


def _swar_masks(n: int) -> tuple[int, int]:
    return int.from_bytes(b"\x7f" * n, "big"), int.from_bytes(b"\x80" * n, "big")


def add_bytes_mod256(x: bytes, y: bytes, masks: tuple[int, int]) -> bytes:
    """Lane-wise (a + b) & 0xFF of two equal-length byte strings, via carry-free big-int SWAR."""
    lo, hi = masks
    a = int.from_bytes(x, "big")
    b = int.from_bytes(y, "big")
    s = ((a & lo) + (b & lo)) ^ ((a ^ b) & hi)
    return s.to_bytes(len(x), "big")


_AND255 = (255).__and__


def unfilter_fast(filtered: bytes, width: int, height: int) -> tuple[bytes, collections.Counter]:
    """PNG scanline unfilter for 8-bit single-channel rows (bpp = 1)."""
    row_bytes = width
    stride = row_bytes + 1
    if len(filtered) != height * stride:
        raise ValueError(f"decoded scanline size {len(filtered)} != {height * stride}")
    masks = _swar_masks(row_bytes)
    out = bytearray(height * row_bytes)
    prev = bytes(row_bytes)
    used = collections.Counter()
    mv = memoryview(filtered)
    for y in range(height):
        ftype = filtered[y * stride]
        raw = bytes(mv[y * stride + 1:(y + 1) * stride])
        used[ftype] += 1
        if ftype == 0:
            cur = raw
        elif ftype == 1:  # Sub with bpp 1 = running prefix sum mod 256
            cur = bytes(map(_AND255, itertools.accumulate(raw)))
        elif ftype == 2:
            cur = add_bytes_mod256(raw, prev, masks)
        elif ftype == 3:
            c = bytearray(raw)
            c[0] = (c[0] + (prev[0] >> 1)) & 0xFF
            for i in range(1, row_bytes):
                c[i] = (c[i] + ((c[i - 1] + prev[i]) >> 1)) & 0xFF
            cur = bytes(c)
        elif ftype == 4:
            c = bytearray(raw)
            c[0] = (c[0] + prev[0]) & 0xFF
            for i in range(1, row_bytes):
                c[i] = (c[i] + _paeth(c[i - 1], prev[i], prev[i - 1])) & 0xFF
            cur = bytes(c)
        else:
            raise ValueError(f"invalid PNG filter type {ftype} on row {y}")
        out[y * row_bytes:(y + 1) * row_bytes] = cur
        prev = cur
    return bytes(out), used


def unfilter_naive(filtered: bytes, width: int, height: int) -> bytes:
    """Independent reference unfilter (PNG spec section 9, per byte, bpp 1); used by verify."""
    stride = width + 1
    if len(filtered) != height * stride:
        raise ValueError("decoded scanline size mismatch")
    out = bytearray(width * height)
    for y in range(height):
        ft = filtered[y * stride]
        base_in = y * stride + 1
        base = y * width
        if ft == 0:
            out[base:base + width] = filtered[base_in:base_in + width]
            continue
        if ft > 4:
            raise ValueError(f"invalid PNG filter type {ft} on row {y}")
        up = base - width
        for x in range(width):
            a = out[base + x - 1] if x else 0
            b = out[up + x] if y else 0
            c = out[up + x - 1] if (x and y) else 0
            if ft == 1:
                p = a
            elif ft == 2:
                p = b
            elif ft == 3:
                p = (a + b) // 2
            else:
                pp = a + b - c
                pa, pb, pc = abs(pp - a), abs(pp - b), abs(pp - c)
                p = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            out[base + x] = (filtered[base_in + x] + p) % 256
    return bytes(out)


def parse_png(data: bytes) -> tuple[tuple, bytes, list[str]]:
    """Strict chunk walk. Returns (IHDR tuple, concatenated IDAT payload, chunk type list)."""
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
    return ihdr, b"".join(idat), chunk_types


def _inflate_idat(idat: bytes) -> bytes:
    d = zlib.decompressobj()
    filtered = d.decompress(idat) + d.flush()
    if not d.eof or d.unused_data:
        raise ValueError("incomplete zlib stream or trailing data in IDAT")
    return filtered


def _check_layout(ihdr: tuple, expect_w: int | None, expect_h: int | None) -> tuple[int, int]:
    w, h, depth, color, comp, filt, interlace = ihdr
    if (depth, color, comp, filt, interlace) != (8, 0, 0, 0, 0):
        raise ValueError(f"unsupported PNG layout depth={depth} color={color} comp={comp} filter={filt} interlace={interlace}")
    if expect_w is not None and (w, h) != (expect_w, expect_h):
        raise ValueError(f"unexpected size {w}x{h}, want {expect_w}x{expect_h}")
    return w, h


def decode_png_gray8(data: bytes, expect_w: int | None = WIDTH, expect_h: int | None = HEIGHT) -> tuple[bytes, dict]:
    """Strict decode of an 8-bit grayscale non-interlaced PNG. Returns (uint8 bytes, info)."""
    ihdr, idat, chunks = parse_png(data)
    w, h = _check_layout(ihdr, expect_w, expect_h)
    raw, used = unfilter_fast(_inflate_idat(idat), w, h)
    return raw, {"width": w, "height": h, "filters": dict(sorted(used.items())), "chunks": chunks}


def decode_png_gray8_naive(data: bytes, expect_w: int | None = WIDTH, expect_h: int | None = HEIGHT) -> bytes:
    ihdr, idat, _ = parse_png(data)
    w, h = _check_layout(ihdr, expect_w, expect_h)
    return unfilter_naive(_inflate_idat(idat), w, h)


def png_ihdr(data: bytes) -> tuple:
    if data[:8] != PNG_SIG or data[12:16] != b"IHDR":
        raise ValueError("not a PNG with leading IHDR")
    return struct.unpack(">IIBBBBB", data[16:29])


# ----------------------------------------------------------------------------- ZIP64 central directory

def parse_eocd64(tail: bytes, zip_size: int) -> dict:
    base = zip_size - len(tail)
    e = tail.rfind(b"PK\x05\x06")
    if e < 0 or len(tail) - e < 22:
        raise ValueError("EOCD not found")
    _, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen = struct.unpack("<IHHHHIIH", tail[e:e + 22])
    if e + 22 + clen != len(tail):
        raise ValueError("EOCD comment does not reach end of file")
    loc = e - 20
    sig, disk64, eocd64_off, ndisks = struct.unpack("<IIQI", tail[loc:loc + 20])
    if sig != 0x07064B50 or disk64 or ndisks != 1:
        raise ValueError("ZIP64 EOCD locator missing or multi-disk")
    p = eocd64_off - base
    if p < 0:
        raise ValueError("tail too short for EOCD64")
    f = struct.unpack("<IQHHIIQQQQ", tail[p:p + 56])
    if f[0] != 0x06064B50 or f[4] or f[5] or f[6] != f[7]:
        raise ValueError("bad EOCD64 record")
    out = {"entries": f[7], "cd_size": f[8], "cd_offset": f[9], "eocd64_offset": eocd64_off}
    if out["cd_offset"] + out["cd_size"] != eocd64_off:
        raise ValueError("central directory does not end at EOCD64")
    return out


def _zip64_extra(extra: bytes) -> bytes | None:
    q = 0
    while q + 4 <= len(extra):
        hid, hlen = struct.unpack("<HH", extra[q:q + 4])
        if hid == 0x0001:
            return extra[q + 4:q + 4 + hlen]
        q += 4 + hlen
    return None


def parse_cd_entry(buf: bytes, p: int) -> tuple[dict, int]:
    """Parse one central-directory record at buf[p]; returns (entry, record_length)."""
    if p + 46 > len(buf):
        raise ValueError("truncated central directory record")
    f = struct.unpack("<IHHHHHHIIIHHHHHII", buf[p:p + 46])
    if f[0] != 0x02014B50:
        raise ValueError("bad central directory signature")
    flags, method, crc, csize, usize = f[3], f[4], f[7], f[8], f[9]
    nlen, xlen, clen, disk, loff = f[10], f[11], f[12], f[13], f[16]
    L = 46 + nlen + xlen + clen
    if p + L > len(buf):
        raise ValueError("truncated central directory record")
    name = buf[p + 46:p + 46 + nlen].decode("utf-8")
    extra = buf[p + 46 + nlen:p + 46 + nlen + xlen]
    if 0xFFFFFFFF in (csize, usize, loff) or disk == 0xFFFF:
        z64 = _zip64_extra(extra)
        if z64 is None:
            raise ValueError(f"{name}: 0xFFFFFFFF field without ZIP64 extra")
        r = 0
        vals = {}
        for key, v in (("usize", usize), ("csize", csize), ("loff", loff)):
            if v == 0xFFFFFFFF:
                if r + 8 > len(z64):
                    raise ValueError(f"{name}: short ZIP64 extra")
                (vals[key],) = struct.unpack("<Q", z64[r:r + 8])
                r += 8
        usize = vals.get("usize", usize)
        csize = vals.get("csize", csize)
        loff = vals.get("loff", loff)
        if disk == 0xFFFF:
            (disk,) = struct.unpack("<I", z64[r:r + 4])
    if disk:
        raise ValueError(f"{name}: multi-disk entry")
    return ({"name": name, "flags": flags, "method": method, "crc32": crc, "comp_size": csize,
             "uncomp_size": usize, "local_offset": loff}, L)


def parse_cd(buf: bytes) -> list[dict]:
    out = []
    p = 0
    while p < len(buf):
        ent, L = parse_cd_entry(buf, p)
        out.append(ent)
        p += L
    return out


def candidate_members(entries: list[dict], cd_offset: int) -> list[dict]:
    """Every val/<scene>/{aolp,dolp}_cam1/<frame>.png and val/<scene>/scene_camera_cam1.json member.
    Range end = next entry's local offset - 1 (CD order is asserted to equal local-offset order)."""
    for a, b in zip(entries, entries[1:]):
        if b["local_offset"] <= a["local_offset"]:
            raise ValueError(f"CD order not local-offset order at {a['name']} -> {b['name']}")
    rows = []
    for i, e in enumerate(entries):
        mp = POL_RE.match(e["name"])
        mc = CAM_RE.match(e["name"])
        if not (mp or mc):
            continue
        if e["method"] != 8 or e["flags"] & 1:
            raise ValueError(f"{e['name']}: method {e['method']} flags {e['flags']}")
        end = entries[i + 1]["local_offset"] - 1 if i + 1 < len(entries) else cd_offset - 1
        rows.append({"scene": (mp or mc).group(1), "kind": mp.group(2) if mp else "camera",
                     "frame": int(mp.group(3)) if mp else -1, "member": e["name"],
                     "local_offset": e["local_offset"], "range_end": end, "comp_size": e["comp_size"],
                     "uncomp_size": e["uncomp_size"], "crc32": e["crc32"]})
    return rows


def kind_order(kind: str) -> int:
    return {"camera": 0, "aolp": 1, "dolp": 2}[kind]


def select_frames(rows: list[dict]) -> list[dict]:
    """Per scene: AoLP and DoLP frame sets must be identical; keep positions SELECT_POSITIONS of the
    sorted frame list for both series, plus the scene's scene_camera_cam1.json."""
    keep = []
    for s in sorted({r["scene"] for r in rows}):
        srows = [r for r in rows if r["scene"] == s]
        fa = sorted(r["frame"] for r in srows if r["kind"] == "aolp")
        fd = sorted(r["frame"] for r in srows if r["kind"] == "dolp")
        cams = [r for r in srows if r["kind"] == "camera"]
        if fa != fd or not fa:
            raise ValueError(f"scene {s}: aolp frames {fa} != dolp frames {fd}")
        if len(cams) != 1:
            raise ValueError(f"scene {s}: {len(cams)} scene_camera_cam1.json members")
        chosen = {fa[p] for p in SELECT_POSITIONS if p < len(fa)}
        keep.append(cams[0])
        keep.extend(r for r in srows if r["kind"] in KINDS and r["frame"] in chosen)
    keep.sort(key=lambda r: (r["scene"], kind_order(r["kind"]), r["frame"]))
    return keep


# ----------------------------------------------------------------------------- local member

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
    if not flags & 0x8:
        lc, lu = csize, usize
        if 0xFFFFFFFF in (csize, usize):  # ZIP64 local extra: usize then csize, each only if flagged
            z64 = _zip64_extra(blob[30 + nlen:30 + nlen + xlen])
            if z64 is None:
                raise ValueError(f"{name}: local 0xFFFFFFFF size without ZIP64 extra")
            r = 0
            if usize == 0xFFFFFFFF:
                (lu,) = struct.unpack("<Q", z64[r:r + 8]); r += 8
            if csize == 0xFFFFFFFF:
                (lc,) = struct.unpack("<Q", z64[r:r + 8]); r += 8
        if (crc, lc, lu) != (want_crc, want_c, want_u):
            raise ValueError(f"{name}: local header crc/sizes differ from central directory")
    start = 30 + nlen + xlen  # local name/extra lengths re-read here; may differ from the central directory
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


# ----------------------------------------------------------------------------- scene_camera_cam1.json

def parse_scene_camera(payload: bytes) -> dict[int, dict]:
    obj = json.loads(payload.decode("utf-8"))
    if not isinstance(obj, dict) or not obj:
        raise ValueError("scene_camera_cam1.json is not a non-empty object")
    out = {}
    for k, v in obj.items():
        if not re.fullmatch(r"\d+", k) or not isinstance(v, dict):
            raise ValueError(f"scene_camera_cam1.json: bad key {k!r}")
        out[int(k)] = v
    return out


def check_scene_camera(cams: dict[int, dict], scene: str, frames: list[int]) -> None:
    """Every selected frame must have a cam1 camera record with a 9-element cam_K."""
    missing = sorted(set(frames) - set(cams))
    if missing:
        raise ValueError(f"scene {scene}: frames {missing} missing from scene_camera_cam1.json")
    for f in frames:
        k = cams[f].get("cam_K")
        if not isinstance(k, list) or len(k) != 9:
            raise ValueError(f"scene {scene} frame {f}: missing/odd cam_K")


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
    cams = [r for r in rows if r["kind"] == "camera"]
    if sorted(r["scene"] for r in cams) != SCENES:
        raise ValueError("member table: one scene_camera_cam1.json per scene expected")
    per_kind = {}
    for k in KINDS:
        kr = [r for r in rows if r["kind"] == k]
        if len(kr) != EXPECTED_FRAMES:
            raise ValueError(f"member table has {len(kr)} {k} rows, want {EXPECTED_FRAMES}")
        if sorted({r["scene"] for r in kr}) != SCENES:
            raise ValueError(f"member table {k} scenes mismatch")
        per_kind[k] = sorted((r["scene"], int(r["frame"])) for r in kr)
        for r in kr:
            if r["member"] != f"val/{r['scene']}/{k}_cam1/{int(r['frame']):06d}.png":
                raise ValueError(f"bad member name {r['member']}")
    if per_kind["aolp"] != per_kind["dolp"]:
        raise ValueError("member table: aolp and dolp frame sets differ")
    if len(rows) != len(cams) + 2 * EXPECTED_FRAMES:
        raise ValueError("member table: unexpected rows")
    for r in cams:
        if r["member"] != f"val/{r['scene']}/scene_camera_cam1.json":
            raise ValueError(f"bad member name {r['member']}")
    for r in rows:
        lo, hi = int(r["local_offset"]), int(r["range_end"])
        if not (0 <= lo < hi < CD_OFFSET) or hi - lo + 1 < 30 + len(r["member"]) + int(r["comp_size"]):
            raise ValueError(f"{r['member']}: implausible byte range")


# ----------------------------------------------------------------------------- statistics

def frame_stats(raw: bytes) -> dict:
    n = len(raw)
    cnt = collections.Counter(raw)
    mode_v, mode_c = cnt.most_common(1)[0]
    ent = -sum(c / n * math.log2(c / n) for c in cnt.values())
    return {
        "min": min(cnt), "max": max(cnt),
        "distinct_values": len(cnt),
        "mode_value": mode_v,
        "mode_fraction": round(mode_c / n, 6),
        "zero_fraction": round(cnt.get(0, 0) / n, 6),
        "code255_fraction": round(cnt.get(255, 0) / n, 6),
        "mean": round(sum(v * c for v, c in cnt.items()) / n, 4),
        "order0_entropy_bits": round(ent, 4),
    }


def delta_hist(raw: bytes, width: int, step: int = DELTA_ROW_STEP) -> collections.Counter:
    """Histogram of horizontal deltas (signed, -255..255) on every `step`-th row."""
    c = collections.Counter()
    for y in range(0, len(raw) // width, step):
        row = raw[y * width:(y + 1) * width]
        c.update(map(int.__sub__, row[1:], row[:-1]))
    return c


def gate_frame(name: str, st: dict) -> None:
    if st["min"] == st["max"]:
        raise ValueError(f"{name}: constant frame")
    if st["distinct_values"] < MIN_DISTINCT_FRAME:
        raise ValueError(f"{name}: only {st['distinct_values']} distinct values")
    if st["mode_fraction"] >= MODE_FATAL:
        raise ValueError(f"{name}: value {st['mode_value']} fills {st['mode_fraction']} >= {MODE_FATAL}")


def gate_series(kind: str, total_values: int, value_counts: collections.Counter) -> dict:
    mv, mc = value_counts.most_common(1)[0]
    ent = -sum(c / total_values * math.log2(c / total_values) for c in value_counts.values())
    out = {
        "series_mode_value": mv,
        "series_mode_fraction": round(mc / total_values, 6),
        "series_distinct_values": len(value_counts),
        "series_zero_fraction": round(value_counts.get(0, 0) / total_values, 6),
        "series_code255_fraction": round(value_counts.get(255, 0) / total_values, 6),
        "series_order0_entropy_bits": round(ent, 4),
    }
    if mc / total_values >= MODE_FATAL:
        raise ValueError(f"{kind} series degenerate: value {mv} fills {mc / total_values:.3f} >= {MODE_FATAL}")
    if len(value_counts) < MIN_DISTINCT_SERIES:
        raise ValueError(f"{kind} series has only {len(value_counts)} distinct values")
    return out


# ----------------------------------------------------------------------------- discover (network)

def curl_range(url: str, a: int, b: int, dest: Path) -> bytes:
    if dest.exists() and dest.stat().st_size == b - a + 1:
        return dest.read_bytes()
    tmp = dest.with_suffix(".part")
    for _ in range(5):
        r = subprocess.run(["curl", "-sfL", "--retry", "5", "--retry-delay", "3", "--max-time", "300",
                            "-r", f"{a}-{b}", "-o", str(tmp), url])
        if r.returncode == 0 and tmp.exists() and tmp.stat().st_size == b - a + 1:
            os.replace(tmp, dest)
            return dest.read_bytes()
    raise RuntimeError(f"range {a}-{b} failed")


def cmd_discover(args) -> None:
    work = Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    tail = curl_range(ZIP_URL, ZIP_SIZE - 65536, ZIP_SIZE - 1, work / "tail.bin")
    eo = parse_eocd64(tail, ZIP_SIZE)
    if (eo["entries"], eo["cd_size"], eo["cd_offset"]) != (CD_ENTRIES, CD_SIZE, CD_OFFSET):
        raise ValueError(f"EOCD64 differs from pin: {eo}")
    cd = curl_range(ZIP_URL, CD_OFFSET, CD_OFFSET + CD_SIZE - 1, work / "cd.bin")
    entries = parse_cd(cd)
    if len(entries) != CD_ENTRIES:
        raise ValueError(f"parsed {len(entries)} CD entries, want {CD_ENTRIES}")
    cand = candidate_members(entries, CD_OFFSET)
    for k in KINDS:
        n = sum(1 for r in cand if r["kind"] == k)
        if n != FRAMES_PER_CAMERA_IN_ZIP:
            raise ValueError(f"{n} {k}_cam1 frames in the zip, want {FRAMES_PER_CAMERA_IN_ZIP}")
    rows = select_frames(cand)
    for s in SCENES:
        c = [r for r in rows if r["scene"] == s and r["kind"] == "camera"][0]
        blob = curl_range(ZIP_URL, c["local_offset"], c["range_end"], work / f"cam1_{s}.bin")
        cams = parse_scene_camera(extract_member(blob, {k: str(v) for k, v in c.items()}))
        allf = sorted(r["frame"] for r in cand if r["scene"] == s and r["kind"] == "aolp")
        if sorted(cams) != allf:
            raise ValueError(f"scene {s}: camera frame ids {sorted(cams)} != aolp_cam1 frame ids {allf}")
        sel = sorted(r["frame"] for r in rows if r["scene"] == s and r["kind"] == "aolp")
        check_scene_camera(cams, s, sel)
        print(f"scene {s}: cam1 frames {allf}, selected {sel}, cam_K {cams[sel[0]]['cam_K']}", flush=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(TABLE_FIELDS) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[k]) for k in TABLE_FIELDS) + "\n")
    trows = read_table(Path(args.out))
    check_table(trows)
    total = sum(int(r["range_end"]) - int(r["local_offset"]) + 1 for r in trows)
    inflated = sum(int(r["uncomp_size"]) for r in trows)
    print(f"wrote {len(trows)} members; member range bytes {total}; inflated bytes {inflated}")


# ----------------------------------------------------------------------------- selftest

def _encode_png8(raw: bytes, w: int, h: int, ftypes) -> bytes:
    filtered = bytearray()
    prev = bytes(w)
    for y in range(h):
        cur = raw[y * w:(y + 1) * w]
        ft = ftypes[y % len(ftypes)]
        enc = bytearray(w)
        for i in range(w):
            a = cur[i - 1] if i else 0
            b = prev[i]
            c = prev[i - 1] if i else 0
            pred = (0, a, b, (a + b) >> 1, _paeth(a, b, c))[ft]
            enc[i] = (cur[i] - pred) & 0xFF
        filtered += bytes([ft]) + enc
        prev = cur

    def chunk(t, body):
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)

    comp = zlib.compress(bytes(filtered), 9)
    return (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"tEXt", b"k\x00v") + chunk(b"IDAT", comp[:50]) + chunk(b"IDAT", comp[50:]) + chunk(b"IEND", b""))


def cmd_selftest(_args) -> None:
    import random
    import zipfile

    rng = random.Random(1234)
    for n in (1, 2, 7, 3840):
        x = bytes(rng.randrange(256) for _ in range(n))
        y = bytes(rng.randrange(256) for _ in range(n))
        assert add_bytes_mod256(x, y, _swar_masks(n)) == bytes((a + b) & 0xFF for a, b in zip(x, y)), "SWAR add"
    w, h = 41, 17
    # wrapped-angle-like content: values near 0/255 adjacent, plus noise and saturation
    raw = bytes(((120 + 9 * x - 7 * y + rng.choice((0, 0, 1, -1, 128, 3))) % 256) if rng.random() > 0.1 else
                rng.choice((0, 255)) for y in range(h) for x in range(w))
    png = _encode_png8(raw, w, h, (0, 1, 2, 3, 4))
    got, info = decode_png_gray8(png, w, h)
    assert got == raw, "fast PNG decode mismatch"
    assert decode_png_gray8_naive(png, w, h) == raw, "naive PNG decode mismatch"
    assert info["filters"] == {0: 4, 1: 4, 2: 3, 3: 3, 4: 3}, info
    for ft in range(5):  # each filter alone, full-width rows, both decoders
        p1 = _encode_png8(raw, w, h, (ft,))
        assert decode_png_gray8(p1, w, h)[0] == raw and decode_png_gray8_naive(p1, w, h) == raw, ft
    for bad in (png[:-1], png.replace(b"IHDR" + struct.pack(">II", w, h) + b"\x08", b"IHDR" + struct.pack(">II", w, h) + b"\x10")):
        for fn in (decode_png_gray8, decode_png_gray8_naive):
            try:
                fn(bad, w, h)
            except ValueError:
                pass
            else:
                raise AssertionError("corrupt PNG accepted")

    def chunk(t, body):
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)

    comp = zlib.compress(b"\x00" * ((w + 1) * h))
    for layout in ((8, 0, 0, 0, 1), (8, 2, 0, 0, 0), (8, 3, 0, 0, 0), (16, 0, 0, 0, 0), (4, 0, 0, 0, 0)):
        bad_layout = (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, *layout))
                      + chunk(b"IDAT", comp) + chunk(b"IEND", b""))
        try:
            decode_png_gray8(bad_layout, w, h)
        except ValueError:
            pass
        else:
            raise AssertionError(f"PNG layout {layout} accepted")
    bad_filter = (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
                  + chunk(b"IDAT", zlib.compress(b"\x05" + b"\x00" * w + b"\x00" * ((w + 1) * (h - 1))))
                  + chunk(b"IEND", b""))
    for fn in (decode_png_gray8, decode_png_gray8_naive):
        try:
            fn(bad_filter, w, h)
        except ValueError:
            pass
        else:
            raise AssertionError("filter type 5 accepted")
    try:
        decode_png_gray8(png, w + 1, h)
    except ValueError:
        pass
    else:
        raise AssertionError("wrong-size PNG accepted")

    # synthetic ZIP64 archive: CD parsing, selection, member extraction
    buf = io.BytesIO()
    cam = json.dumps({str(i): {"cam_K": [1] * 9, "depth_scale": 0.1} for i in range(6)}).encode()
    payloads = {"val/000000/aolp_cam1/": b""}
    for i in range(6):
        payloads[f"val/000000/aolp_cam1/{i:06d}.png"] = png + bytes([i])
    payloads["val/000000/aolp_cam2/000000.png"] = os.urandom(99)
    for i in range(6):
        payloads[f"val/000000/dolp_cam1/{i:06d}.png"] = png[::-1] + bytes([i])
    payloads["val/000000/depth_photoneo/000000.png"] = os.urandom(333)
    payloads["val/000000/scene_camera_cam1.json"] = cam
    payloads["val/000000/scene_camera_cam2.json"] = cam
    payloads["val/000000/scene_gt_cam1.json"] = b"{}"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for k, v in payloads.items():
            if k.endswith("/"):
                zf.writestr(zipfile.ZipInfo(k), b"")
                continue
            with zf.open(k, "w", force_zip64=True) as fh:  # force_zip64: 0xFFFFFFFF local sizes + ZIP64 extra
                fh.write(v)
    zb = buf.getvalue()
    e = zb.rfind(b"PK\x05\x06")
    _, _, _, _, n_total, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", zb[e:e + 22])
    ents = parse_cd(zb[cd_off:cd_off + cd_size])
    assert [x["name"] for x in ents] == list(payloads), ents
    sel = select_frames(candidate_members(ents, cd_off))
    want = (["val/000000/scene_camera_cam1.json"] + [f"val/000000/aolp_cam1/{i:06d}.png" for i in SELECT_POSITIONS]
            + [f"val/000000/dolp_cam1/{i:06d}.png" for i in SELECT_POSITIONS])
    assert [r["member"] for r in sel] == want, [r["member"] for r in sel]
    for r in sel:
        blob = zb[r["local_offset"]:r["range_end"] + 1]
        assert extract_member(blob, r) == payloads[r["member"]], r["member"]
        corrupt = bytearray(blob)
        corrupt[-5] ^= 0xFF
        try:
            extract_member(bytes(corrupt), r)
        except (ValueError, zlib.error):
            pass
        else:
            raise AssertionError(f"corrupted member {r['member']} accepted")
    # 4-frame scene: positions 0 and 2 only
    four = [dict(r) for r in candidate_members(ents, cd_off) if r["kind"] == "camera" or r["frame"] < 4]
    assert [r["frame"] for r in select_frames(four) if r["kind"] == "aolp"] == [0, 2]
    # aolp/dolp frame-set mismatch is fatal
    try:
        select_frames([r for r in candidate_members(ents, cd_off) if r["member"] != "val/000000/dolp_cam1/000003.png"])
    except ValueError:
        pass
    else:
        raise AssertionError("aolp/dolp frame-set mismatch accepted")
    # hand-built ZIP64 CD record with 64-bit local offset and EOCD64 trailer
    name = b"val/000014/aolp_cam1/000005.png"
    z64 = struct.pack("<HHQ", 0x0001, 8, 6_000_000_123)
    ut = struct.pack("<HHB", 0x5455, 1, 3)
    rec = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 788, 45, 0, 8, 0, 0, 0xDEADBEEF, 1000, 2000,
                      len(name), len(ut) + len(z64), 0, 0, 0, 0, 0xFFFFFFFF) + name + ut + z64
    got_e, L = parse_cd_entry(rec, 0)
    assert L == len(rec) and got_e["local_offset"] == 6_000_000_123 and got_e["comp_size"] == 1000, got_e
    cd_off2, cd_size2 = 1000, len(rec)
    eocd64 = struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, 1, 1, cd_size2, cd_off2)
    loc = struct.pack("<IIQI", 0x07064B50, 0, cd_off2 + cd_size2, 1)
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    tail = rec + eocd64 + loc + eocd
    eo = parse_eocd64(tail, cd_off2 + len(tail))
    assert eo == {"entries": 1, "cd_size": cd_size2, "cd_offset": cd_off2, "eocd64_offset": cd_off2 + cd_size2}, eo
    # scene camera + stats
    cams = parse_scene_camera(cam)
    check_scene_camera(cams, "000000", [0, 2, 4])
    try:
        check_scene_camera(cams, "000000", [0, 7])
    except ValueError:
        pass
    else:
        raise AssertionError("missing camera record accepted")
    st = frame_stats(bytes([0, 255, 255, 7]))
    assert st["min"] == 0 and st["max"] == 255 and st["mode_value"] == 255 and st["mode_fraction"] == 0.5, st
    assert st["zero_fraction"] == 0.25 and st["code255_fraction"] == 0.5 and st["distinct_values"] == 3, st
    dh = delta_hist(bytes([0, 255, 3, 3, 9, 1]), 3, 1)
    assert dh == collections.Counter({255: 1, -252: 1, 6: 1, -8: 1}), dh
    print("selftest ok (SWAR Up add, PNG filters 0-4 bpp 1 fast + naive decoders, chunk/zlib/layout/filter/size "
          "rejection, ZIP64 CD + local extra + dir entries, EOCD64, frame selection, member CRC, scene_camera, stats)")


# ----------------------------------------------------------------------------- commands

def cmd_list(args) -> None:
    rows = read_table(Path(args.table))
    check_table(rows)
    for r in rows:
        print("\t".join([r["member"], r["local_offset"], r["range_end"],
                         str(int(r["range_end"]) - int(r["local_offset"]) + 1)]))


def find_row(rows: list[dict], member: str) -> dict:
    for r in rows:
        if r["member"] == member:
            return r
    raise SystemExit(f"member {member} not in table")


def scene_frames(rows: list[dict], scene: str) -> list[int]:
    return sorted(int(r["frame"]) for r in rows if r["kind"] == "aolp" and r["scene"] == scene)


def validate_payload(rows: list[dict], row: dict, payload: bytes) -> None:
    if row["kind"] in KINDS:
        ihdr = png_ihdr(payload)
        if ihdr != (WIDTH, HEIGHT, 8, 0, 0, 0, 0):
            raise ValueError(f"{row['member']}: IHDR {ihdr}, want 3840x2160 8-bit gray non-interlaced")
    else:
        check_scene_camera(parse_scene_camera(payload), row["scene"], scene_frames(rows, row["scene"]))


def cmd_extract(args) -> None:
    rows = read_table(Path(args.table))
    row = find_row(rows, args.member)
    payload = extract_member(Path(args.range_file).read_bytes(), row)
    validate_payload(rows, row, payload)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.write_bytes(payload)
    os.replace(tmp, out)


def cmd_check(args) -> None:
    rows = read_table(Path(args.table))
    row = find_row(rows, args.member)
    data = Path(args.file).read_bytes()
    if len(data) != int(row["uncomp_size"]) or zlib.crc32(data) & 0xFFFFFFFF != int(row["crc32"]):
        raise SystemExit(1)
    validate_payload(rows, row, data)


def sample_rel(row: dict) -> str:
    sid = SERIES[row["kind"]]
    return f"samples/{DATASET_ID}/{sid}/scene{row['scene']}_frame{int(row['frame']):06d}_h{HEIGHT}_w{WIDTH}_u8.bin"


def load_sources(data_root: Path, rows: list[dict]):
    dl = data_root / "downloads" / DATASET_ID
    for r in rows:
        if r["kind"] == "camera":
            data = (dl / r["member"]).read_bytes()
            if len(data) != int(r["uncomp_size"]) or zlib.crc32(data) & 0xFFFFFFFF != int(r["crc32"]):
                raise ValueError(f"{r['member']}: local file does not match pin")
            check_scene_camera(parse_scene_camera(data), r["scene"], scene_frames(rows, r["scene"]))
    for r in rows:
        if r["kind"] in KINDS:
            data = (dl / r["member"]).read_bytes()
            if len(data) != int(r["uncomp_size"]) or zlib.crc32(data) & 0xFFFFFFFF != int(r["crc32"]):
                raise ValueError(f"{r['member']}: local file does not match pin")
            yield r, data


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    rows = read_table(Path(args.table))
    check_table(rows)
    for sid in SERIES.values():
        out_dir = data_root / "samples" / DATASET_ID / sid
        out_dir.mkdir(parents=True, exist_ok=True)
        for p in out_dir.glob("*.bin"):
            p.unlink()
    index_rows = []
    frames = {k: [] for k in KINDS}
    gdelta = {k: collections.Counter() for k in KINDS}
    gvals = {k: collections.Counter() for k in KINDS}
    filters_total = {k: collections.Counter() for k in KINDS}
    for r, png in load_sources(data_root, rows):
        k = r["kind"]
        raw, info = decode_png_gray8(png)
        if len(raw) != SAMPLE_BYTES:
            raise ValueError("decoded size mismatch")
        st = frame_stats(raw)
        gate_frame(r["member"], st)
        gvals[k].update(raw)
        gdelta[k].update(delta_hist(raw, WIDTH))
        filters_total[k].update(info["filters"])
        rel = sample_rel(r)
        (data_root / rel).write_bytes(raw)
        sha = hashlib.sha256(raw).hexdigest()
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES[k], "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": SAMPLE_BYTES, "value_count": VALUES_PER_FRAME,
            "shape": [HEIGHT, WIDTH], "scene": r["scene"], "frame": int(r["frame"]),
            "source_member": r["member"], "source_zip": ZIP_URL, "source_crc32": int(r["crc32"]),
            "sha256": sha, **st,
        })
        frames[k].append({"member": r["member"], **st, "filters": info["filters"]})
        print(f"{r['member']}: min={st['min']} max={st['max']} mode={st['mode_value']}@{st['mode_fraction']:.4f} "
              f"zero={st['zero_fraction']:.4f} c255={st['code255_fraction']:.4f} H0={st['order0_entropy_bits']} "
              f"filters={info['filters']}", flush=True)
    for k in KINDS:
        if len(frames[k]) != EXPECTED_FRAMES:
            raise ValueError(f"{k}: frame count mismatch")
    shas = [x["sha256"] for x in index_rows]
    if len(set(shas)) != len(shas):
        raise ValueError("duplicate frames")
    stats = {"dataset_id": DATASET_ID, "series": {}}
    for k in KINDS:
        series = gate_series(k, EXPECTED_FRAMES * VALUES_PER_FRAME, gvals[k])
        nd = sum(gdelta[k].values())
        top = sorted(gdelta[k].items(), key=lambda kv: -kv[1])[:24]
        dent = -sum(v / nd * math.log2(v / nd) for v in gdelta[k].values())
        stats["series"][SERIES[k]] = {
            "frames": len(frames[k]), "values": len(frames[k]) * VALUES_PER_FRAME,
            "bytes": len(frames[k]) * SAMPLE_BYTES, **series,
            "value_histogram": [gvals[k].get(v, 0) for v in range(256)],
            "horizontal_delta_rows_sampled_every": DELTA_ROW_STEP,
            "horizontal_delta_pairs": nd,
            "horizontal_delta_zero_fraction": round(gdelta[k].get(0, 0) / nd, 6),
            "horizontal_delta_abs_ge_128_fraction": round(sum(v for d, v in gdelta[k].items() if abs(d) >= 128) / nd, 6),
            "horizontal_delta_entropy_bits": round(dent, 4),
            "top_deltas": [[d, v, round(v / nd, 6)] for d, v in top],
            "png_filter_rows": dict(sorted(filters_total[k].items())),
            "frames_detail": frames[k],
        }
    idx_dir = data_root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for x in index_rows:
            fh.write(json.dumps(x, sort_keys=True) + "\n")
    fdir = data_root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    for sid, s in stats["series"].items():
        print(sid + ": " + json.dumps({k: v for k, v in s.items() if k not in ("frames_detail", "value_histogram")}))


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    rows = read_table(Path(args.table))
    check_table(rows)
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(idx) != 2 * EXPECTED_FRAMES:
        raise ValueError(f"index has {len(idx)} rows, want {2 * EXPECTED_FRAMES}")
    by_path = {x["sample_path"]: x for x in idx}
    if len(by_path) != len(idx):
        raise ValueError("duplicate sample paths in index")
    for k, sid in SERIES.items():
        out_dir = data_root / "samples" / DATASET_ID / sid
        on_disk = sorted(p.name for p in out_dir.iterdir())
        want_names = sorted(Path(sample_rel(r)).name for r in rows if r["kind"] == k)
        if on_disk != want_names:
            raise ValueError(f"{sid}: sample directory contents differ from the expected frame set")
    extra_dirs = sorted(p.name for p in (data_root / "samples" / DATASET_ID).iterdir())
    if extra_dirs != sorted(SERIES.values()):
        raise ValueError(f"unexpected series directories {extra_dirs}")
    seen = set()
    totals = {k: 0 for k in KINDS}
    counts = {k: 0 for k in KINDS}
    gvals = {k: collections.Counter() for k in KINDS}
    for r, png in load_sources(data_root, rows):
        k = r["kind"]
        rel = sample_rel(r)
        x = by_path.get(rel)
        if x is None:
            raise ValueError(f"{rel} missing from index")
        for f, v in (("dataset_id", DATASET_ID), ("series_id", SERIES[k]), ("numeric_kind", "uint"), ("bit_width", 8),
                     ("endianness", "little"), ("element_size_bytes", 1), ("sample_size_bytes", SAMPLE_BYTES),
                     ("value_count", VALUES_PER_FRAME), ("source_member", r["member"])):
            if x.get(f) != v:
                raise ValueError(f"{rel}: index field {f}={x.get(f)!r}, want {v!r}")
        stored = (data_root / rel).read_bytes()
        if len(stored) != SAMPLE_BYTES:
            raise ValueError(f"{rel}: size {len(stored)}")
        ref = decode_png_gray8_naive(png)  # independent per-byte reference unfilter
        if ref != stored:
            raise ValueError(f"{rel}: stored bytes differ from a fresh (naive) decode of {r['member']}")
        sha = hashlib.sha256(stored).hexdigest()
        if sha != x["sha256"] or sha in seen:
            raise ValueError(f"{rel}: sha256 mismatch or duplicate")
        seen.add(sha)
        st = frame_stats(stored)
        for f, v in st.items():
            if x.get(f) != v:
                raise ValueError(f"{rel}: recomputed {f}={v} differs from index {x.get(f)}")
        gate_frame(rel, st)
        gvals[k].update(stored)
        totals[k] += len(stored)
        counts[k] += 1
        print(f"ok {rel}", flush=True)
    import tomllib
    man = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    for k, sid in SERIES.items():
        if counts[k] != EXPECTED_FRAMES:
            raise ValueError(f"{sid}: verified frame count {counts[k]}")
        series = gate_series(k, EXPECTED_FRAMES * VALUES_PER_FRAME, gvals[k])
        print(f"{sid}: " + json.dumps(series))
        ser = [s for s in man["series"] if s["id"] == sid]
        if len(ser) != 1:
            raise ValueError(f"manifest lacks series {sid}")
        if ser[0]["sample_count"] != counts[k] or ser[0]["total_size_bytes"] != totals[k]:
            raise ValueError(f"manifest totals for {sid} {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
                             f"!= {counts[k]}/{totals[k]}")
    if len([s for s in man["series"] if s.get("role") == "primary"]) != len(SERIES):
        raise ValueError("manifest primary series count mismatch")
    print(f"verify ok: {len(seen)} frames, {sum(totals.values())} bytes, all re-decoded byte-identical with the "
          f"naive reference decoder, stats and gates re-checked")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("discover"); p.add_argument("--work", required=True); p.add_argument("--out", required=True)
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
