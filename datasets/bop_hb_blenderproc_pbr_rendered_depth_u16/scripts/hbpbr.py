#!/usr/bin/env python3
"""BOP HomebrewedDB (HB) PBR-BlenderProc4BOP rendered depth frames: ZIP64 member pinning,
strict 16-bit PNG decode, build and verify.  Pure standard library.

Subcommands
  selftest                         synthetic PNG (all 5 filters) + synthetic ZIP64 CD / member tests
  discover --work DIR --out TSV    locate the pinned members by targeted range reads of the zip's
                                   central directory (curl subprocess; metadata only)
  list --table TSV                 print the pinned download jobs (one line per member)
  extract ...                      validate a range-fetched member, inflate, CRC-check, store
  check ...                        exit 0 if an extracted member matches its pin (resume)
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
import subprocess
import sys
import zlib
from pathlib import Path

DATASET_ID = "bop_hb_blenderproc_pbr_rendered_depth_u16"
SERIES_ID = "pbr_rendered_depth_u16"
HF_REVISION = "985ebaef7b1bd4bffb2039f18dd81faa647fd060"
ZIP_URL = f"https://huggingface.co/datasets/bop-benchmark/hb/resolve/{HF_REVISION}/hb_train_pbr.zip"
ZIP_SIZE = 23738651296
ZIP_LFS_SHA256 = "f51a0479a341052af8db036cbba99842a5832762fd825db841a2ce0f821b29bd"
CD_OFFSET = 23533700512
CD_SIZE = 204950686
CD_ENTRIES = 2082301
SCENES = [f"{i:06d}" for i in range(50)]
FRAMES_PER_SCENE_SELECTED = 8
WIDTH, HEIGHT = 640, 480
VALUES_PER_FRAME = WIDTH * HEIGHT
SAMPLE_BYTES = VALUES_PER_FRAME * 2
EXPECTED_FRAMES = len(SCENES) * FRAMES_PER_SCENE_SELECTED
EXPECTED_DEPTH_SCALE = 0.1
FAR_CLIP = 65535
PNG_SIG = b"\x89PNG\r\n\x1a\n"
TABLE_FIELDS = ["scene", "kind", "frame", "member", "local_offset", "range_end",
                "comp_size", "uncomp_size", "crc32"]

if sys.byteorder != "little":
    raise SystemExit("this tool assumes a little-endian host for array('H') round trips")


def select_frames(frame_ids: list[int]) -> list[int]:
    """Deterministic evenly spaced selection by position in the sorted frame-id list."""
    ids = sorted(frame_ids)
    n = len(ids)
    return [ids[(k * n) // FRAMES_PER_SCENE_SELECTED] for k in range(FRAMES_PER_SCENE_SELECTED)]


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


# ----------------------------------------------------------------------------- ZIP64 central directory

CD_SIG = b"PK\x01\x02"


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


def parse_cd_entry(buf: bytes, p: int) -> tuple[dict, int] | None:
    """Parse one central-directory record at buf[p]; returns (entry, record_length) or None if
    the record is incomplete in buf.  Raises ValueError on a malformed record."""
    if p + 46 > len(buf):
        return None
    f = struct.unpack("<IHHHHHHIIIHHHHHII", buf[p:p + 46])
    if f[0] != 0x02014B50:
        raise ValueError("bad central directory signature")
    flags, method, crc, csize, usize = f[3], f[4], f[7], f[8], f[9]
    nlen, xlen, clen, disk, loff = f[10], f[11], f[12], f[13], f[16]
    L = 46 + nlen + xlen + clen
    if p + L > len(buf):
        return None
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


def parse_cd_slice(buf: bytes, base: int, aligned: bool) -> list[dict]:
    """Parse central-directory records from a slice starting at absolute CD position `base`.
    If not aligned, resync on the first PK\\x01\\x02 from which >= 3 records chain cleanly."""
    starts = [0] if aligned else [m.start() for m in re.finditer(re.escape(CD_SIG), buf)]
    for s in starts:
        out = []
        p = s
        try:
            while True:
                r = parse_cd_entry(buf, p)
                if r is None:
                    break
                ent, L = r
                if not ent["name"].startswith("train_pbr/"):
                    raise ValueError("unexpected name")
                ent["cd_pos"] = base + p
                ent["_len"] = L
                out.append(ent)
                p += L
        except (ValueError, UnicodeDecodeError, struct.error):
            if aligned:
                raise
            continue
        if aligned or len(out) >= 3:
            return out
    return []


NAME_RE = re.compile(r"^train_pbr/(?:(\d{6})/(?:([a-z_]+)/(\d{6})(?:_\d{6})?\.(?:png|jpg)|[a-z_]+\.json)?)?$")


def entry_key(name: str) -> tuple[int, int]:
    """Sort key (scene, frame) of a member; scene-level json -> frame -1, top dir -> (-1, -1)."""
    m = NAME_RE.match(name)
    if not m:
        raise ValueError(f"unexpected member name {name!r}")
    if m.group(1) is None:
        return (-1, -1)
    if m.group(3) is None:
        return (int(m.group(1)), -1)
    return (int(m.group(1)), int(m.group(3)))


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
        lc = csize if csize != 0xFFFFFFFF else want_c  # ZIP64 local sizes live in the local extra
        lu = usize if usize != 0xFFFFFFFF else want_u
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


# ----------------------------------------------------------------------------- scene_camera.json

def parse_scene_camera(payload: bytes) -> dict[int, dict]:
    obj = json.loads(payload.decode("utf-8"))
    if not isinstance(obj, dict) or not obj:
        raise ValueError("scene_camera.json is not a non-empty object")
    out = {}
    for k, v in obj.items():
        if not re.fullmatch(r"\d+", k) or not isinstance(v, dict):
            raise ValueError(f"scene_camera.json: bad key {k!r}")
        out[int(k)] = v
    return out


def check_scene_camera(cams: dict[int, dict], scene: str, frames: list[int]) -> None:
    for f in frames:
        rec = cams.get(f)
        if rec is None:
            raise ValueError(f"scene {scene}: frame {f} missing from scene_camera.json")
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
    if len(depth) != EXPECTED_FRAMES or len(cams) != len(SCENES) or len(rows) != len(depth) + len(cams):
        raise ValueError("member table counts mismatch")
    for s in SCENES:
        c = [r for r in cams if r["scene"] == s]
        if len(c) != 1 or c[0]["member"] != f"train_pbr/{s}/scene_camera.json":
            raise ValueError(f"scene {s}: camera row mismatch")
        fr = [r for r in depth if r["scene"] == s]
        if len(fr) != FRAMES_PER_SCENE_SELECTED:
            raise ValueError(f"scene {s}: {len(fr)} depth rows")
        for r in fr:
            if r["member"] != f"train_pbr/{s}/depth/{int(r['frame']):06d}.png":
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
    far = cnt.get(FAR_CLIP, 0)
    inner = [v for v in cnt if 0 < v < FAR_CLIP]
    return {
        "min": min(cnt), "max": max(cnt),
        "distinct_values": len(cnt),
        "zero_count": zeros,
        "far_clip_count": far,
        "zero_fraction": round(zeros / n, 6),
        "far_clip_fraction": round(far / n, 6),
        "mode_value": mode_v,
        "mode_fraction": round(mode_c / n, 6),
        "inner_min": min(inner) if inner else 0,
        "inner_max": max(inner) if inner else 0,
    }


def delta_hist(le: bytes, width: int) -> collections.Counter:
    """Histogram of horizontal deltas between adjacent pixels that are both inside (0, 65535)."""
    vals = array.array("H")
    vals.frombytes(le)
    c = collections.Counter()
    for y in range(len(vals) // width):
        row = vals[y * width:(y + 1) * width]
        c.update(b - a for a, b in zip(row, row[1:]) if 0 < a < FAR_CLIP and 0 < b < FAR_CLIP)
    return c


def gate_frame(name: str, st: dict) -> None:
    if st["min"] == st["max"]:
        raise ValueError(f"{name}: constant frame")
    if st["distinct_values"] < 64:
        raise ValueError(f"{name}: only {st['distinct_values']} distinct values")
    if st["zero_fraction"] > 0.05:
        raise ValueError(f"{name}: zero fraction {st['zero_fraction']} > 0.05 (rendered depth should have no holes)")
    if st["inner_min"] and st["inner_min"] < 100:
        raise ValueError(f"{name}: inner minimum {st['inner_min']} (< 1 cm at 0.1 mm/code) implausible")


def gate_series(total_values: int, value_counts: collections.Counter) -> dict:
    mv, mc = value_counts.most_common(1)[0]
    out = {
        "series_zero_fraction": round(value_counts.get(0, 0) / total_values, 6),
        "series_far_clip_fraction": round(value_counts.get(FAR_CLIP, 0) / total_values, 6),
        "series_mode_value": mv,
        "series_mode_fraction": round(mc / total_values, 6),
        "series_distinct_values": len(value_counts),
    }
    if mc / total_values >= 0.8:
        raise ValueError(f"series degenerate: value {mv} fills {mc / total_values:.3f} >= 0.8")
    if len(value_counts) < 1000:
        raise ValueError(f"series has only {len(value_counts)} distinct values")
    return out


# ----------------------------------------------------------------------------- discover (network)

class Fetcher:
    def __init__(self, work: Path):
        self.work = work
        self.work.mkdir(parents=True, exist_ok=True)
        self.bytes = 0
        self.requests = 0

    def get(self, a: int, b: int) -> bytes:
        cache = self.work / f"r_{a}_{b}.bin"
        if cache.exists() and cache.stat().st_size == b - a + 1:
            return cache.read_bytes()
        tmp = cache.with_suffix(".part")
        for _ in range(5):
            r = subprocess.run(["curl", "-sfL", "--retry", "5", "--retry-delay", "3", "--max-time", "120",
                                "-r", f"{a}-{b}", "-o", str(tmp), ZIP_URL])
            if r.returncode == 0 and tmp.exists() and tmp.stat().st_size == b - a + 1:
                os.replace(tmp, cache)
                self.bytes += b - a + 1
                self.requests += 1
                return cache.read_bytes()
        raise RuntimeError(f"range {a}-{b} failed")


class CDIndex:
    """Sparse, growing view of the central directory built from range reads."""

    def __init__(self, fetcher: Fetcher, cd_off: int, cd_size: int):
        self.f = fetcher
        self.cd_off = cd_off
        self.cd_end = cd_off + cd_size
        self.by_pos: dict[int, dict] = {}
        self.by_name: dict[str, dict] = {}

    def read(self, a: int, b: int) -> list[dict]:
        a = max(a, self.cd_off)
        b = min(b, self.cd_end - 1)
        buf = self.f.get(a, b)
        ents = parse_cd_slice(buf, a, aligned=(a == self.cd_off or a in self.by_pos))
        for e in ents:
            e["key"] = entry_key(e["name"])
            if e["cd_pos"] not in self.by_pos:
                self.by_pos[e["cd_pos"]] = e
                self.by_name[e["name"]] = e
        return ents

    def sorted_entries(self) -> list[dict]:
        return [self.by_pos[p] for p in sorted(self.by_pos)]

    def locate(self, name: str, window: int = 16384) -> dict:
        """Find the CD entry of `name` (and ensure its successor is known)."""
        target = entry_key(name)
        for _ in range(60):
            e = self.by_name.get(name)
            if e is not None:
                nxt = self.successor(e)
                if nxt is not None:
                    return e
                self.read(e["cd_pos"], e["cd_pos"] + window - 1)
                continue
            ents = self.sorted_entries()
            lo = None
            hi = None
            for x in ents:
                if x["key"] < target:
                    lo = x
                elif x["key"] > target:
                    hi = x
                    break
            lo_pos = lo["cd_pos"] if lo else self.cd_off
            hi_pos = hi["cd_pos"] if hi else self.cd_end
            if hi_pos - lo_pos <= 4 * window:
                self.read(lo_pos, hi_pos + 512)
                if name not in self.by_name:
                    # entries with the target key may sit between lo and hi without the exact name
                    raise ValueError(f"{name}: not present in central directory gap {lo_pos}-{hi_pos}")
                continue
            est = (lo_pos + hi_pos) // 2
            if lo and hi and lo["key"][0] == hi["key"][0] == target[0] and hi["key"][1] > lo["key"][1]:
                frac = (target[1] - lo["key"][1]) / (hi["key"][1] - lo["key"][1])
                est = int(lo_pos + frac * (hi_pos - lo_pos))
            a = max(lo_pos, est - window // 2)
            b = min(hi_pos + 512, a + window - 1)
            self.read(a, b)
        raise ValueError(f"{name}: not located after 60 reads")

    def successor(self, e: dict) -> dict | None:
        return self.by_pos.get(e["cd_pos"] + e["_len"])


def cmd_discover(args) -> None:
    work = Path(args.work)
    f = Fetcher(work)
    tail = f.get(ZIP_SIZE - 65536, ZIP_SIZE - 1)
    eo = parse_eocd64(tail, ZIP_SIZE)
    if (eo["entries"], eo["cd_size"], eo["cd_offset"]) != (CD_ENTRIES, CD_SIZE, CD_OFFSET):
        raise ValueError(f"EOCD64 differs from pin: {eo}")
    idx = CDIndex(f, CD_OFFSET, CD_SIZE)
    # coarse map: one 16 KiB slice every 2 MiB of the central directory
    step = 2 * 1024 * 1024
    for a in range(CD_OFFSET, CD_OFFSET + CD_SIZE, step):
        idx.read(a, a + 16383)
    out_rows = []
    summary = {}
    for s in SCENES:
        cam_name = f"train_pbr/{s}/scene_camera.json"
        ce = idx.locate(cam_name)
        cn = idx.successor(ce)
        crow = {"scene": s, "kind": "camera", "frame": -1, "member": cam_name, "local_offset": ce["local_offset"],
                "range_end": cn["local_offset"] - 1, "comp_size": ce["comp_size"],
                "uncomp_size": ce["uncomp_size"], "crc32": ce["crc32"]}
        blob = f.get(crow["local_offset"], crow["range_end"])
        cams = parse_scene_camera(extract_member(blob, {k: str(v) for k, v in crow.items()}))
        frames = select_frames(list(cams))
        check_scene_camera(cams, s, frames)
        summary[s] = {"frames_in_scene": len(cams), "min_id": min(cams), "max_id": max(cams), "selected": frames}
        out_rows.append(crow)
        for fr in frames:
            name = f"train_pbr/{s}/depth/{fr:06d}.png"
            e = idx.locate(name)
            n = idx.successor(e)
            for x in (e,):
                if x["method"] != 8 or x["flags"] & 1:
                    raise ValueError(f"{name}: method {x['method']} flags {x['flags']}")
            if n["local_offset"] <= e["local_offset"]:
                raise ValueError(f"{name}: successor local offset not increasing")
            out_rows.append({"scene": s, "kind": "depth", "frame": fr, "member": name,
                             "local_offset": e["local_offset"], "range_end": n["local_offset"] - 1,
                             "comp_size": e["comp_size"], "uncomp_size": e["uncomp_size"], "crc32": e["crc32"]})
        print(f"scene {s}: {len(cams)} frames ({min(cams)}..{max(cams)}), selected {frames}; "
              f"fetched so far {f.bytes} B in {f.requests} requests", flush=True)
    # monotonicity of everything seen: CD order == (scene, frame) order == local offset order
    ents = idx.sorted_entries()
    for a, b in zip(ents, ents[1:]):
        if b["key"] < a["key"] or b["local_offset"] <= a["local_offset"]:
            raise ValueError(f"CD order not monotone at {a['name']} -> {b['name']}")
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(TABLE_FIELDS) + "\n")
        for r in out_rows:
            fh.write("\t".join(str(r[k]) for k in TABLE_FIELDS) + "\n")
    rows = read_table(Path(args.out))
    check_table(rows)
    total = sum(int(r["range_end"]) - int(r["local_offset"]) + 1 for r in rows)
    (work / "discover_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"wrote {len(rows)} members, member range bytes {total}; discovery transferred {f.bytes} B "
          f"in {f.requests} range requests; CD entries seen {len(ents)}")


# ----------------------------------------------------------------------------- commands

def cmd_selftest(_args) -> None:
    import random
    import zipfile

    rng = random.Random(1234)
    w, h = 37, 11
    raw = bytearray()
    for y in range(h):
        for x in range(w):
            v = FAR_CLIP if rng.random() < 0.2 else (7000 + 3 * x + 11 * y + rng.choice((0, 0, 1, -1)))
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

    # synthetic ZIP64 archive: EOCD64, CD parsing (aligned + resync), member extraction
    buf = io.BytesIO()
    cam = json.dumps({"0": {"cam_K": [1] * 9, "depth_scale": 0.1}, "1": {"cam_K": [1] * 9, "depth_scale": 0.1}}).encode()
    payloads = {"train_pbr/000000/scene_camera.json": cam,
                "train_pbr/000000/rgb/000000.jpg": os.urandom(999),
                "train_pbr/000000/depth/000000.png": png,
                "train_pbr/000000/mask/000000_000000.png": os.urandom(77),
                "train_pbr/000000/depth/000001.png": png[::-1]}
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
        for k, v in payloads.items():
            with zf.open(k, "w", force_zip64=True) as fh:
                fh.write(v)
    zb = buf.getvalue()
    eo = parse_eocd64(zb[-200:], len(zb)) if b"PK\x06\x06" in zb[-200:] else None
    if eo is None:  # zipfile only writes EOCD64 when needed; synthesize ZIP64 trailer check separately
        e = zb.rfind(b"PK\x05\x06")
        _, _, _, _, n_total, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", zb[e:e + 22])
        eo = {"entries": n_total, "cd_size": cd_size, "cd_offset": cd_off}
    cd = zb[eo["cd_offset"]:eo["cd_offset"] + eo["cd_size"]]
    ents = parse_cd_slice(cd, eo["cd_offset"], aligned=True)
    assert [x["name"] for x in ents] == list(payloads), ents
    ents2 = parse_cd_slice(cd[5:], eo["cd_offset"] + 5, aligned=False)
    assert [x["name"] for x in ents2] == list(payloads)[1:], ents2
    for i, x in enumerate(ents):
        end = ents[i + 1]["local_offset"] - 1 if i + 1 < len(ents) else eo["cd_offset"] - 1
        row = {"member": x["name"], "local_offset": x["local_offset"], "range_end": end,
               "crc32": x["crc32"], "comp_size": x["comp_size"], "uncomp_size": x["uncomp_size"]}
        blob = zb[x["local_offset"]:end + 1]
        assert extract_member(blob, row) == payloads[x["name"]], x["name"]
        corrupt = bytearray(blob)
        corrupt[-5] ^= 0xFF
        try:
            extract_member(bytes(corrupt), row)
        except (ValueError, zlib.error):
            pass
        else:
            raise AssertionError(f"corrupted member {x['name']} accepted")
    # hand-built ZIP64 CD record with 64-bit local offset and EOCD64 trailer
    name = b"train_pbr/000049/depth/000875.png"
    z64 = struct.pack("<HHQ", 0x0001, 8, 23_000_000_123)
    rec = struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 788, 45, 0, 8, 0, 0, 0xDEADBEEF, 1000, 2000,
                      len(name), len(z64), 0, 0, 0, 0, 0xFFFFFFFF) + name + z64
    got, L = parse_cd_entry(rec, 0)
    assert L == len(rec) and got["local_offset"] == 23_000_000_123 and got["comp_size"] == 1000, got
    assert entry_key(got["name"]) == (49, 875)
    assert entry_key("train_pbr/000003/mask_visib/000012_000004.png") == (3, 12)
    assert entry_key("train_pbr/000003/scene_gt.json") == (3, -1) and entry_key("train_pbr/") == (-1, -1)
    cd_off, cd_size = 1000, len(rec)
    eocd64 = struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, 1, 1, cd_size, cd_off)
    loc = struct.pack("<IIQI", 0x07064B50, 0, cd_off + cd_size, 1)
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    tail = rec + eocd64 + loc + eocd
    eo = parse_eocd64(tail, cd_off + len(tail))
    assert eo == {"entries": 1, "cd_size": cd_size, "cd_offset": cd_off, "eocd64_offset": cd_off + cd_size}, eo
    # scene camera + selection + stats
    cams = parse_scene_camera(cam)
    check_scene_camera(cams, "000000", [0, 1])
    assert select_frames(list(range(1000))) == [0, 125, 250, 375, 500, 625, 750, 875]
    st = frame_stats(struct.pack("<4H", 65535, 10, 20, 21))
    assert st["far_clip_fraction"] == 0.25 and st["inner_min"] == 10 and st["inner_max"] == 21, st
    print("selftest ok (PNG filters 0-4, chunk/zlib/layout rejection, ZIP64 EOCD64 + CD extra, CD resync, "
          "member CRC, scene_camera, selection, stats)")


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
            raise ValueError(f"{row['member']}: IHDR {ihdr}, want 640x480 16-bit gray non-interlaced")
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
    index_rows, frames = [], []
    gdelta = collections.Counter()
    gvals = collections.Counter()
    filters_total = collections.Counter()
    for r, png in load_sources(data_root, rows):
        le, info = decode_png_gray16(png)
        if len(le) != SAMPLE_BYTES:
            raise ValueError("decoded size mismatch")
        st = frame_stats(le)
        gate_frame(r["member"], st)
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
        print(f"{r['member']}: min={st['min']} max={st['max']} far={st['far_clip_fraction']:.4f} "
              f"zero={st['zero_fraction']:.4f} distinct={st['distinct_values']}", flush=True)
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
    stats = {
        "dataset_id": DATASET_ID, "frames": len(index_rows), "values": len(index_rows) * VALUES_PER_FRAME,
        "bytes": len(index_rows) * SAMPLE_BYTES, **series,
        "frames_with_far_clip": sum(1 for f in frames if f["far_clip_count"]),
        "frames_with_zero": sum(1 for f in frames if f["zero_count"]),
        "far_clip_fraction_max_frame": max(f["far_clip_fraction"] for f in frames),
        "inner_value_range": [min(f["inner_min"] for f in frames if f["inner_min"]), max(f["inner_max"] for f in frames)],
        "distinct_values_per_frame_range": [min(f["distinct_values"] for f in frames), max(f["distinct_values"] for f in frames)],
        "horizontal_delta_pairs_inner": ndelta,
        "horizontal_delta_zero_fraction": round(gdelta.get(0, 0) / ndelta, 6),
        "horizontal_delta_abs_le_3_fraction": round(sum(v for k, v in gdelta.items() if abs(k) <= 3) / ndelta, 6),
        "horizontal_delta_entropy_bits": round(ent, 4),
        "top_deltas": [[k, v, round(v / ndelta, 6)] for k, v in top],
        "png_filter_rows": dict(sorted(filters_total.items())),
        "frames_detail": frames,
    }
    fdir = data_root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "frames_detail"}, indent=1))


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
        gate_frame(rel, st)
        vals = array.array("H")
        vals.frombytes(stored)
        gvals.update(vals)
        total_bytes += len(stored)
    if len(seen) != EXPECTED_FRAMES:
        raise ValueError("verified frame count mismatch")
    series = gate_series(EXPECTED_FRAMES * VALUES_PER_FRAME, gvals)
    print("series: " + json.dumps(series))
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
