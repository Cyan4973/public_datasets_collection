#!/usr/bin/env python3
"""BOP IPD (Intrinsic Industrial Plenoptic Dataset) validation split: real Photoneo structured-light
depth frames (val/<scene>/depth_photoneo/<frame>.png of ipd_val.zip).  ZIP64 member pinning, strict
16-bit PNG decode, build and verify.  Pure standard library.

Subcommands
  selftest                         synthetic PNG (all 5 filters) + synthetic ZIP64 CD / member tests
  discover --work DIR --out TSV    pin members from the zip's central directory (curl subprocess;
                                   metadata + 15 small scene_camera_photoneo.json members only)
  list --table TSV                 print the pinned download jobs (one line per member)
  extract ...                      validate a range-fetched member, inflate, CRC-check, store
  check ...                        exit 0 if an extracted member matches its pin (resume)
  build --data-root DIR            decode every pinned frame -> raw uint16 LE samples + index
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
import subprocess
import sys
import zlib
from pathlib import Path

DATASET_ID = "bop_ipd_val_photoneo_structured_light_depth_u16"
SERIES_ID = "photoneo_depth_u16"
HF_REVISION = "1fe57dbe4807598088c145a15c5bf94084e34191"
ZIP_URL = f"https://huggingface.co/datasets/bop-benchmark/ipd/resolve/{HF_REVISION}/ipd_val.zip"
ZIP_SIZE = 6071197868
ZIP_LFS_SHA256 = "da5cfa79c67235994375baaebc83919dd6b2c5296d4b75712e53dc9954666884"
CD_OFFSET = 6070478547
CD_SIZE = 719223
CD_ENTRIES = 6346
SCENES = [f"{i:06d}" for i in range(15)]
EXPECTED_FRAMES = 88  # 14 scenes x 6 + scene 000004 x 4
WIDTH, HEIGHT = 2064, 1544
VALUES_PER_FRAME = WIDTH * HEIGHT
SAMPLE_BYTES = VALUES_PER_FRAME * 2
EXPECTED_DEPTH_SCALE = 0.1
LATTICE = 10  # observed: nonzero codes are multiples of 10 (1 mm at 0.1 mm/code); recorded, not imposed
ZERO_WARN = 0.80
ZERO_FATAL = 0.98
PNG_SIG = b"\x89PNG\r\n\x1a\n"
TABLE_FIELDS = ["scene", "kind", "frame", "member", "local_offset", "range_end",
                "comp_size", "uncomp_size", "crc32"]
DEPTH_RE = re.compile(r"^val/(\d{6})/depth_photoneo/(\d{6})\.png$")
CAM_RE = re.compile(r"^val/(\d{6})/scene_camera_photoneo\.json$")

if sys.byteorder != "little":
    raise SystemExit("this tool assumes a little-endian host for array('H') round trips")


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


def _swar_masks(n: int) -> tuple[int, int]:
    return int.from_bytes(b"\x7f" * n, "big"), int.from_bytes(b"\x80" * n, "big")


def add_bytes_mod256(x: bytes, y: bytes, masks: tuple[int, int]) -> bytes:
    """Lane-wise (a + b) & 0xFF of two equal-length byte strings, via carry-free big-int SWAR."""
    lo, hi = masks
    a = int.from_bytes(x, "big")
    b = int.from_bytes(y, "big")
    s = ((a & lo) + (b & lo)) ^ ((a ^ b) & hi)
    return s.to_bytes(len(x), "big")


def unfilter(filtered: bytes, width: int, height: int, bpp: int) -> tuple[bytes, collections.Counter]:
    row_bytes = width * bpp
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
        elif ftype == 2:
            cur = add_bytes_mod256(raw, prev, masks)
        elif ftype in (1, 3, 4):
            c = bytearray(raw)
            if ftype == 1:
                for i in range(bpp, row_bytes):
                    c[i] = (c[i] + c[i - bpp]) & 0xFF
            elif ftype == 3:
                for i in range(bpp):
                    c[i] = (c[i] + (prev[i] >> 1)) & 0xFF
                for i in range(bpp, row_bytes):
                    c[i] = (c[i] + ((c[i - bpp] + prev[i]) >> 1)) & 0xFF
            else:
                for i in range(bpp):
                    c[i] = (c[i] + prev[i]) & 0xFF
                for i in range(bpp, row_bytes):
                    c[i] = (c[i] + _paeth(c[i - bpp], prev[i], prev[i - bpp])) & 0xFF
            cur = bytes(c)
        else:
            raise ValueError(f"invalid PNG filter type {ftype} on row {y}")
        out[y * row_bytes:(y + 1) * row_bytes] = cur
        prev = cur
    return bytes(out), used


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
    a = array.array("H")
    a.frombytes(raw_be)
    a.byteswap()  # PNG samples are big-endian; host (asserted) is little-endian
    return a.tobytes(), {"width": w, "height": h, "filters": dict(sorted(used.items())), "chunks": chunk_types}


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
        q = 0
        z64 = None
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack("<HH", extra[q:q + 4])
            if hid == 0x0001:
                z64 = extra[q + 4:q + 4 + hlen]
                break
            q += 4 + hlen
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


def select_members(entries: list[dict], cd_offset: int) -> list[dict]:
    """All val/<scene>/depth_photoneo/<frame>.png and val/<scene>/scene_camera_photoneo.json members.
    Range end = next entry's local offset - 1 (CD order is asserted to equal local-offset order)."""
    for a, b in zip(entries, entries[1:]):
        if b["local_offset"] <= a["local_offset"]:
            raise ValueError(f"CD order not local-offset order at {a['name']} -> {b['name']}")
    rows = []
    for i, e in enumerate(entries):
        md = DEPTH_RE.match(e["name"])
        mc = CAM_RE.match(e["name"])
        if not (md or mc):
            continue
        if e["method"] != 8 or e["flags"] & 1:
            raise ValueError(f"{e['name']}: method {e['method']} flags {e['flags']}")
        end = entries[i + 1]["local_offset"] - 1 if i + 1 < len(entries) else cd_offset - 1
        rows.append({"scene": (md or mc).group(1), "kind": "depth" if md else "camera",
                     "frame": int(md.group(2)) if md else -1, "member": e["name"],
                     "local_offset": e["local_offset"], "range_end": end, "comp_size": e["comp_size"],
                     "uncomp_size": e["uncomp_size"], "crc32": e["crc32"]})
    rows.sort(key=lambda r: (r["scene"], r["kind"] != "camera", r["frame"]))
    return rows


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
            extra = blob[30 + nlen:30 + nlen + xlen]
            q = 0
            z64 = None
            while q + 4 <= len(extra):
                hid, hlen = struct.unpack("<HH", extra[q:q + 4])
                if hid == 0x0001:
                    z64 = extra[q + 4:q + 4 + hlen]
                    break
                q += 4 + hlen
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


# ----------------------------------------------------------------------------- scene_camera_photoneo.json

def parse_scene_camera(payload: bytes) -> dict[int, dict]:
    obj = json.loads(payload.decode("utf-8"))
    if not isinstance(obj, dict) or not obj:
        raise ValueError("scene_camera_photoneo.json is not a non-empty object")
    out = {}
    for k, v in obj.items():
        if not re.fullmatch(r"\d+", k) or not isinstance(v, dict):
            raise ValueError(f"scene_camera_photoneo.json: bad key {k!r}")
        out[int(k)] = v
    return out


def check_scene_camera(cams: dict[int, dict], scene: str, frames: list[int]) -> None:
    """Every depth frame of the scene must have a camera record with depth_scale 0.1, and vice versa."""
    if sorted(cams) != sorted(frames):
        raise ValueError(f"scene {scene}: camera frame ids {sorted(cams)} != depth frame ids {sorted(frames)}")
    for f in frames:
        rec = cams[f]
        if rec.get("depth_scale") != EXPECTED_DEPTH_SCALE:
            raise ValueError(f"scene {scene} frame {f}: depth_scale {rec.get('depth_scale')!r}, want {EXPECTED_DEPTH_SCALE}")
        if "cam_K" not in rec or len(rec["cam_K"]) != 9:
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
    depth = [r for r in rows if r["kind"] == "depth"]
    cams = [r for r in rows if r["kind"] == "camera"]
    if len(depth) != EXPECTED_FRAMES or len(rows) != len(depth) + len(cams):
        raise ValueError(f"member table counts mismatch ({len(depth)} depth rows, want {EXPECTED_FRAMES})")
    scenes = sorted({r["scene"] for r in depth})
    if scenes != SCENES or sorted(r["scene"] for r in cams) != SCENES:
        raise ValueError(f"member table scenes {scenes} != {SCENES}")
    for r in depth:
        if r["member"] != f"val/{r['scene']}/depth_photoneo/{int(r['frame']):06d}.png":
            raise ValueError(f"bad member name {r['member']}")
    for r in cams:
        if r["member"] != f"val/{r['scene']}/scene_camera_photoneo.json":
            raise ValueError(f"bad member name {r['member']}")
    for r in rows:
        lo, hi = int(r["local_offset"]), int(r["range_end"])
        if not (0 <= lo < hi < CD_OFFSET) or hi - lo + 1 < 30 + len(r["member"]) + int(r["comp_size"]):
            raise ValueError(f"{r['member']}: implausible byte range")


# ----------------------------------------------------------------------------- statistics

def frame_stats(le: bytes) -> dict:
    vals = array.array("H")
    vals.frombytes(le)
    n = len(vals)
    cnt = collections.Counter(vals)
    mode_v, mode_c = cnt.most_common(1)[0]
    zeros = cnt.get(0, 0)
    nonzero = n - zeros
    on_lattice = sum(c for v, c in cnt.items() if v and v % LATTICE == 0)
    nz = [v for v in cnt if v]
    return {
        "min": min(cnt), "max": max(cnt),
        "distinct_values": len(cnt),
        "zero_count": zeros,
        "zero_fraction": round(zeros / n, 6),
        "mode_value": mode_v,
        "mode_fraction": round(mode_c / n, 6),
        "nonzero_min": min(nz) if nz else 0,
        "nonzero_max": max(nz) if nz else 0,
        "nonzero_on_10_lattice_fraction": round(on_lattice / nonzero, 6) if nonzero else 0.0,
    }


def delta_hist(le: bytes, width: int) -> collections.Counter:
    """Histogram of horizontal deltas between adjacent pixels that are both nonzero."""
    vals = array.array("H")
    vals.frombytes(le)
    c = collections.Counter()
    for y in range(len(vals) // width):
        row = vals[y * width:(y + 1) * width]
        c.update(b - a for a, b in zip(row, row[1:]) if a and b)
    return c


def gate_frame(name: str, st: dict) -> list[str]:
    if st["min"] == st["max"]:
        raise ValueError(f"{name}: constant frame")
    if st["distinct_values"] < 64:
        raise ValueError(f"{name}: only {st['distinct_values']} distinct values")
    if st["zero_fraction"] > ZERO_FATAL:
        raise ValueError(f"{name}: zero (no-measurement) fraction {st['zero_fraction']} > {ZERO_FATAL}")
    if st["nonzero_min"] and st["nonzero_min"] < 1000:
        raise ValueError(f"{name}: nonzero minimum {st['nonzero_min']} (< 10 cm at 0.1 mm/code) implausible")
    warns = []
    if st["zero_fraction"] > ZERO_WARN:
        warns.append(f"{name}: zero fraction {st['zero_fraction']} > {ZERO_WARN} (kept, no cropping)")
    return warns


def gate_series(total_values: int, value_counts: collections.Counter) -> dict:
    mv, mc = value_counts.most_common(1)[0]
    nonzero = total_values - value_counts.get(0, 0)
    on_lattice = sum(c for v, c in value_counts.items() if v and v % LATTICE == 0)
    out = {
        "series_zero_fraction": round(value_counts.get(0, 0) / total_values, 6),
        "series_mode_value": mv,
        "series_mode_fraction": round(mc / total_values, 6),
        "series_distinct_values": len(value_counts),
        "series_nonzero_on_10_lattice_fraction": round(on_lattice / nonzero, 6),
    }
    if mc / total_values >= 0.8:
        raise ValueError(f"series degenerate: value {mv} fills {mc / total_values:.3f} >= 0.8")
    if len(value_counts) < 256:
        raise ValueError(f"series has only {len(value_counts)} distinct values")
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
    rows = select_members(entries, CD_OFFSET)
    keep = []
    for s in sorted({r["scene"] for r in rows}):
        srows = [r for r in rows if r["scene"] == s]
        cam = [r for r in srows if r["kind"] == "camera"]
        frames = [r["frame"] for r in srows if r["kind"] == "depth"]
        if len(cam) != 1:
            raise ValueError(f"scene {s}: {len(cam)} scene_camera_photoneo.json members")
        c = cam[0]
        blob = curl_range(ZIP_URL, c["local_offset"], c["range_end"], work / f"cam_{s}.bin")
        cams = parse_scene_camera(extract_member(blob, {k: str(v) for k, v in c.items()}))
        try:
            check_scene_camera(cams, s, frames)
        except ValueError as exc:  # screener rule: a scene with a different scale is excluded, not rescaled
            print(f"EXCLUDING scene {s}: {exc}", flush=True)
            continue
        keep.extend(srows)
        print(f"scene {s}: {len(frames)} depth_photoneo frames {frames}, depth_scale 0.1, "
              f"cam_K {cams[frames[0]]['cam_K']}", flush=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(TABLE_FIELDS) + "\n")
        for r in keep:
            fh.write("\t".join(str(r[k]) for k in TABLE_FIELDS) + "\n")
    trows = read_table(Path(args.out))
    check_table(trows)
    total = sum(int(r["range_end"]) - int(r["local_offset"]) + 1 for r in trows)
    inflated = sum(int(r["uncomp_size"]) for r in trows)
    print(f"wrote {len(trows)} members; member range bytes {total}; inflated bytes {inflated}")


# ----------------------------------------------------------------------------- commands

def _naive_add(x: bytes, y: bytes) -> bytes:
    return bytes((a + b) & 0xFF for a, b in zip(x, y))


def cmd_selftest(_args) -> None:
    import random
    import zipfile

    rng = random.Random(1234)
    for n in (1, 2, 7, 4128):
        x = bytes(rng.randrange(256) for _ in range(n))
        y = bytes(rng.randrange(256) for _ in range(n))
        assert add_bytes_mod256(x, y, _swar_masks(n)) == _naive_add(x, y), "SWAR add mismatch"
    assert add_bytes_mod256(b"\xff\x80\x7f\x00", b"\x01\x80\x81\xff", _swar_masks(4)) == b"\x00\x00\x00\xff"
    w, h = 37, 13
    raw = bytearray()
    for y in range(h):
        for x in range(w):
            v = 0 if rng.random() < 0.3 else (7000 + 30 * x + 110 * y + rng.choice((0, 0, 10, -10, 65000)))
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
    assert info["filters"] == {0: 3, 1: 3, 2: 3, 3: 2, 4: 2}, info
    for bad in (png[:-1], png.replace(b"IHDR" + struct.pack(">II", w, h) + b"\x10", b"IHDR" + struct.pack(">II", w, h) + b"\x08")):
        try:
            decode_png_gray16(bad, w, h)
        except ValueError:
            pass
        else:
            raise AssertionError("corrupt PNG accepted")
    for layout in ((16, 0, 0, 0, 1), (16, 4, 0, 0, 0), (8, 0, 0, 0, 0)):
        bad_layout = (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, *layout))
                      + chunk(b"IDAT", comp) + chunk(b"IEND", b""))
        try:
            decode_png_gray16(bad_layout, w, h)
        except ValueError:
            pass
        else:
            raise AssertionError(f"PNG layout {layout} accepted")
    try:
        decode_png_gray16(png, w + 1, h)
    except ValueError:
        pass
    else:
        raise AssertionError("wrong-size PNG accepted")

    # synthetic ZIP64 archive: CD parsing, selection, member extraction
    buf = io.BytesIO()
    cam = json.dumps({"0": {"cam_K": [1] * 9, "depth_scale": 0.1}, "1": {"cam_K": [1] * 9, "depth_scale": 0.1}}).encode()
    payloads = {"val/000000/depth_cam1/000000.png": os.urandom(333),
                "val/000000/depth_photoneo/000000.png": png,
                "val/000000/depth_photoneo/000001.png": png[::-1],
                "val/000000/rgb_photoneo/000000.png": os.urandom(999),
                "val/000000/scene_camera_cam1.json": cam,
                "val/000000/scene_camera_photoneo.json": cam,
                "val/000000/scene_gt_photoneo.json": b"{}"}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for k, v in payloads.items():
            with zf.open(k, "w", force_zip64=True) as fh:  # force_zip64: 0xFFFFFFFF local sizes + ZIP64 extra
                fh.write(v)
    zb = buf.getvalue()
    e = zb.rfind(b"PK\x05\x06")
    _, _, _, _, n_total, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", zb[e:e + 22])
    ents = parse_cd(zb[cd_off:cd_off + cd_size])
    assert [x["name"] for x in ents] == list(payloads), ents
    sel = select_members(ents, cd_off)
    assert [r["member"] for r in sel] == ["val/000000/scene_camera_photoneo.json",
                                          "val/000000/depth_photoneo/000000.png",
                                          "val/000000/depth_photoneo/000001.png"], sel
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
    # hand-built ZIP64 CD record with 64-bit local offset and EOCD64 trailer
    name = b"val/000014/depth_photoneo/000005.png"
    z64 = struct.pack("<HHQ", 0x0001, 8, 6_000_000_123)
    ut = struct.pack("<HHB", 0x5455, 1, 3)
    rec = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 788, 45, 0, 8, 0, 0, 0xDEADBEEF, 1000, 2000,
                      len(name), len(ut) + len(z64), 0, 0, 0, 0, 0xFFFFFFFF) + name + ut + z64
    got, L = parse_cd_entry(rec, 0)
    assert L == len(rec) and got["local_offset"] == 6_000_000_123 and got["comp_size"] == 1000, got
    cd_off, cd_size = 1000, len(rec)
    eocd64 = struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, 1, 1, cd_size, cd_off)
    loc = struct.pack("<IIQI", 0x07064B50, 0, cd_off + cd_size, 1)
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    tail = rec + eocd64 + loc + eocd
    eo = parse_eocd64(tail, cd_off + len(tail))
    assert eo == {"entries": 1, "cd_size": cd_size, "cd_offset": cd_off, "eocd64_offset": cd_off + cd_size}, eo
    # scene camera + stats
    cams = parse_scene_camera(cam)
    check_scene_camera(cams, "000000", [0, 1])
    for bad_frames in ([0], [0, 1, 2]):
        try:
            check_scene_camera(cams, "000000", bad_frames)
        except ValueError:
            pass
        else:
            raise AssertionError("camera/depth frame-set mismatch accepted")
    try:
        check_scene_camera(parse_scene_camera(cam.replace(b"0.1", b"1.0")), "000000", [0, 1])
    except ValueError:
        pass
    else:
        raise AssertionError("depth_scale 1.0 accepted")
    st = frame_stats(struct.pack("<4H", 0, 10000, 20000, 20005))
    assert st["zero_fraction"] == 0.25 and st["nonzero_min"] == 10000 and st["nonzero_on_10_lattice_fraction"] == round(2 / 3, 6), st
    print("selftest ok (SWAR Up add, PNG filters 0-4, chunk/zlib/layout/size rejection, ZIP64 CD + local extra, "
          "EOCD64, member selection, member CRC, scene_camera, stats)")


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
    return [int(r["frame"]) for r in rows if r["kind"] == "depth" and r["scene"] == scene]


def validate_payload(rows: list[dict], row: dict, payload: bytes) -> None:
    if row["kind"] == "depth":
        ihdr = png_ihdr(payload)
        if ihdr != (WIDTH, HEIGHT, 16, 0, 0, 0, 0):
            raise ValueError(f"{row['member']}: IHDR {ihdr}, want 2064x1544 16-bit gray non-interlaced")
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
    return f"samples/{DATASET_ID}/{SERIES_ID}/scene{row['scene']}_frame{int(row['frame']):06d}_h{HEIGHT}_w{WIDTH}_u16le.bin"


def load_sources(data_root: Path, rows: list[dict]):
    dl = data_root / "downloads" / DATASET_ID
    for r in rows:
        data = (dl / r["member"]).read_bytes()
        if len(data) != int(r["uncomp_size"]) or zlib.crc32(data) & 0xFFFFFFFF != int(r["crc32"]):
            raise ValueError(f"{r['member']}: local file does not match pin")
        if r["kind"] == "camera":
            check_scene_camera(parse_scene_camera(data), r["scene"], scene_frames(rows, r["scene"]))
    for r in rows:
        if r["kind"] == "depth":
            data = (dl / r["member"]).read_bytes()
            if len(data) != int(r["uncomp_size"]) or zlib.crc32(data) & 0xFFFFFFFF != int(r["crc32"]):
                raise ValueError(f"{r['member']}: local file does not match pin")
            yield r, data


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    rows = read_table(Path(args.table))
    check_table(rows)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for p in out_dir.glob("*.bin"):
        p.unlink()
    index_rows, frames, warns = [], [], []
    gdelta = collections.Counter()
    gvals = collections.Counter()
    filters_total = collections.Counter()
    for r, png in load_sources(data_root, rows):
        le, info = decode_png_gray16(png)
        if len(le) != SAMPLE_BYTES:
            raise ValueError("decoded size mismatch")
        st = frame_stats(le)
        warns += gate_frame(r["member"], st)
        vals = array.array("H")
        vals.frombytes(le)
        gvals.update(vals)
        gdelta.update(delta_hist(le, WIDTH))
        filters_total.update(info["filters"])
        rel = sample_rel(r)
        (data_root / rel).write_bytes(le)
        sha = hashlib.sha256(le).hexdigest()
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": SAMPLE_BYTES, "value_count": VALUES_PER_FRAME,
            "shape": [HEIGHT, WIDTH], "scene": r["scene"], "frame": int(r["frame"]),
            "source_member": r["member"], "source_zip": ZIP_URL, "source_crc32": int(r["crc32"]),
            "sha256": sha, **st,
        })
        frames.append({"member": r["member"], **st, "filters": info["filters"]})
        print(f"{r['member']}: min={st['min']} max={st['max']} zero={st['zero_fraction']:.4f} "
              f"distinct={st['distinct_values']} lattice10={st['nonzero_on_10_lattice_fraction']:.4f} "
              f"filters={info['filters']}", flush=True)
    if len(index_rows) != EXPECTED_FRAMES:
        raise ValueError("frame count mismatch")
    shas = [x["sha256"] for x in index_rows]
    if len(set(shas)) != len(shas):
        raise ValueError("duplicate frames")
    series = gate_series(EXPECTED_FRAMES * VALUES_PER_FRAME, gvals)
    idx_dir = data_root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for x in index_rows:
            fh.write(json.dumps(x, sort_keys=True) + "\n")
    ndelta = sum(gdelta.values())
    top = sorted(gdelta.items(), key=lambda kv: -kv[1])[:24]
    ent = -sum(v / ndelta * math.log2(v / ndelta) for v in gdelta.values())
    zf = sorted(f["zero_fraction"] for f in frames)
    stats = {
        "dataset_id": DATASET_ID, "frames": len(index_rows), "values": len(index_rows) * VALUES_PER_FRAME,
        "bytes": len(index_rows) * SAMPLE_BYTES, **series,
        "zero_fraction_per_frame_min_median_max": [zf[0], zf[len(zf) // 2], zf[-1]],
        "frames_zero_fraction_gt_0_8": sum(1 for z in zf if z > ZERO_WARN),
        "nonzero_value_range": [min(f["nonzero_min"] for f in frames if f["nonzero_min"]), max(f["nonzero_max"] for f in frames)],
        "distinct_values_per_frame_range": [min(f["distinct_values"] for f in frames), max(f["distinct_values"] for f in frames)],
        "horizontal_delta_pairs_nonzero": ndelta,
        "horizontal_delta_zero_fraction": round(gdelta.get(0, 0) / ndelta, 6),
        "horizontal_delta_abs_le_10_fraction": round(sum(v for k, v in gdelta.items() if abs(k) <= 10) / ndelta, 6),
        "horizontal_delta_entropy_bits": round(ent, 4),
        "top_deltas": [[k, v, round(v / ndelta, 6)] for k, v in top],
        "png_filter_rows": dict(sorted(filters_total.items())),
        "warnings": warns,
        "frames_detail": frames,
    }
    fdir = data_root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "frames_detail"}, indent=1))
    for w_ in warns:
        print("WARNING " + w_)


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
    warns = []
    gvals = collections.Counter()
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
        warns += gate_frame(rel, st)
        vals = array.array("H")
        vals.frombytes(stored)
        gvals.update(vals)
        total_bytes += len(stored)
    if len(seen) != EXPECTED_FRAMES:
        raise ValueError("verified frame count mismatch")
    series = gate_series(EXPECTED_FRAMES * VALUES_PER_FRAME, gvals)
    print("series: " + json.dumps(series))
    for w_ in warns:
        print("WARNING " + w_)
    import tomllib
    man = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != EXPECTED_FRAMES or ser["total_size_bytes"] != total_bytes:
        raise ValueError(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != {EXPECTED_FRAMES}/{total_bytes}")
    print(f"verify ok: {len(seen)} frames, {total_bytes} bytes, all re-decoded byte-identical, stats and gates re-checked")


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
