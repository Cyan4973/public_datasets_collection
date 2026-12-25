#!/usr/bin/env python3
"""Independent verification for the CFC26 ARIS 1800 raw-echo recipe.

Re-walks every local download unit, re-derives the frame selection (frame
index % 3 == 0, metadata camera_type/unwarped_shape cross-check, shared
degenerate rule, first-occurrence duplicate rule), decodes each selected PNG
with an independent full-RGB flat-buffer decoder (not cfc_png), takes the R
plane, and byte-compares it with the written sample. Then checks every index
field, the sample directory against the index, and the manifest counts.

Usage: cfc_verify.py <data_root> <manifest.toml>
"""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import struct
import sys
import tomllib
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cfc_common as cc  # noqa: E402


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rgb_decode(png: bytes) -> tuple[int, int, bytes]:
    """Independent PNG reader: walk chunks, inflate, unfilter the whole
    scanline with bpp = 3 on a flat buffer. Returns interleaved RGB."""
    if png[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("signature")
    pos, ihdr, idat = 8, None, bytearray()
    while True:
        ln = int.from_bytes(png[pos:pos + 4], "big")
        typ = png[pos + 4:pos + 8]
        body = png[pos + 8:pos + 8 + ln]
        if zlib.crc32(png[pos + 4:pos + 8 + ln]) != int.from_bytes(png[pos + 8 + ln:pos + 12 + ln], "big"):
            raise ValueError(f"crc {typ!r}")
        if typ == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif typ == b"IDAT":
            idat += body
        elif typ == b"IEND":
            if pos + 12 + ln != len(png):
                raise ValueError("trailing data")
            break
        elif typ in (b"PLTE", b"tRNS") or not (typ[0] & 0x20):
            raise ValueError(f"chunk {typ!r}")
        pos += 12 + ln
    w, h, depth, ctype, comp, flt, inter = ihdr
    if (depth, ctype, comp, flt, inter) != (8, 2, 0, 0, 0):
        raise ValueError("ihdr")
    raw = zlib.decompress(bytes(idat))
    rowlen = 3 * w
    if len(raw) != h * (rowlen + 1):
        raise ValueError("inflated size")
    out = bytearray(h * rowlen)
    for y in range(h):
        f = raw[y * (rowlen + 1)]
        src = y * (rowlen + 1) + 1
        o = y * rowlen
        up = o - rowlen
        for i in range(rowlen):
            v = raw[src + i]
            a = out[o + i - 3] if i >= 3 else 0
            b = out[up + i] if y else 0
            if f == 0:
                pred = 0
            elif f == 1:
                pred = a
            elif f == 2:
                pred = b
            elif f == 3:
                pred = (a + b) // 2
            elif f == 4:
                c = out[up + i - 3] if (y and i >= 3) else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            else:
                raise ValueError("filter")
            out[o + i] = (v + pred) & 0xFF
    return w, h, bytes(out)


def r_plane(png: bytes) -> tuple[int, int, bytes]:
    w, h, rgb = rgb_decode(png)
    return w, h, rgb[0::3]


def main() -> int:
    data_root = Path(sys.argv[1])
    manifest = tomllib.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    dl = data_root / "downloads" / cc.DATASET_ID
    pins = cc.load_pins(HERE)
    md = cc.load_metadata(dl / cc.METADATA["file"])

    idx_path = data_root / "index" / cc.DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_member = {r["source_member"]: r for r in rows}
    if len(by_member) != len(rows):
        fail("duplicate source_member in index")

    expected_members = []
    seen_hash: set[str] = set()
    units = []
    for site in cc.SITES:
        if cc.TARS[site]["mode"] == "whole":
            units.append((site, f"{site}.tar", 0, True, dl / f"{site}.tar"))
        else:
            units += [(site, r["file"], r["offset"], False, dl / "windows" / r["file"]) for r in pins if r["site"] == site]

    workers = max(1, min(8, os.cpu_count() or 1))
    checked = 0
    with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("fork")) as pool:
        for site, unit, base, whole, path in units:
            buf = path.read_bytes()
            if not whole:
                pin = next(r for r in pins if r["file"] == unit)
                if len(buf) != pin["length"]:
                    fail(f"{unit}: size {len(buf)} != {pin['length']}")
                if pin["sha256"] and hashlib.sha256(buf).hexdigest() != pin["sha256"]:
                    fail(f"{unit}: sha256 mismatch")
            sel = []
            for rel, name, start, size in cc.walk_members(buf, whole=whole):
                p = cc.parse_frame_name(name)
                if p is None or p[0] != site:
                    fail(f"{unit}: bad member name {name}")
                if p[2] % cc.FRAME_STRIDE == 0:
                    sel.append((name, p[1], p[2], base + rel, buf[start:start + size]))
            for (name, clip, idx, off, png), (w, h, plane) in zip(sel, pool.map(r_plane, [s[4] for s in sel], chunksize=4)):
                stem = cc.match_clip(md.get(site, {}), clip)
                if stem is None:
                    fail(f"{name}: no metadata match")
                ok, _ = cc.clip_ok(md[site][stem], h, w)
                ok = ok and cc.MIN_RANGE_ROWS <= h <= cc.MAX_RANGE_ROWS
                if not ok or cc.degenerate(plane):
                    if name in by_member:
                        fail(f"{name} should have been skipped")
                    continue
                digest = hashlib.sha256(plane).hexdigest()
                if digest in seen_hash:
                    if name in by_member:
                        fail(f"{name} duplicates an earlier payload")
                    continue
                seen_hash.add(digest)
                r = by_member.get(name)
                if r is None:
                    fail(f"{name} missing from index")
                rel_path = cc.sample_rel_path(site, clip, idx)
                exp = {
                    "dataset_id": cc.DATASET_ID, "series_id": cc.SERIES_ID, "sample_path": rel_path,
                    "numeric_kind": "uint", "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                    "sample_size_bytes": len(plane), "value_count": h * w, "sample_shape": [h, w],
                    "site": site, "clip": clip, "frame_index": idx, "metadata_stem": stem,
                    "source_tar": f"{site}.tar", "source_unit": unit, "source_member_offset": off,
                    "source_png_bytes": len(png), "min": min(plane), "max": max(plane), "sha256": digest,
                }
                for k, v in exp.items():
                    if r.get(k) != v:
                        fail(f"{name}: index field {k}={r.get(k)!r}, expected {v!r}")
                sample = (data_root / rel_path).read_bytes()
                if sample != plane:
                    fail(f"{rel_path}: bytes differ from independent decode")
                if min(sample) == max(sample):
                    fail(f"{rel_path}: constant sample")
                expected_members.append(name)
                checked += 1
            print(f"verified {unit}: selected={len(sel)} total_checked={checked}", flush=True)

    if sorted(expected_members) != sorted(by_member):
        fail(f"index has {len(by_member)} rows, re-derivation gives {len(expected_members)}")
    order = {s: i for i, s in enumerate(cc.SITES)}
    if rows != sorted(rows, key=lambda r: (order[r["site"]], r["clip"], r["frame_index"])):
        fail("index is not sorted by site, clip, frame_index")
    sample_root = data_root / "samples" / cc.DATASET_ID
    on_disk = sorted(str(p.relative_to(data_root)) for p in sample_root.rglob("*") if p.is_file())
    if on_disk != sorted(r["sample_path"] for r in rows):
        fail("sample directory does not match the index")
    sites = {r["site"] for r in rows}
    if sites != set(cc.SITES):
        fail(f"sites realized {sorted(sites)}")
    clips = {(r["site"], r["clip"]) for r in rows}
    if len(clips) < 30:
        fail(f"only {len(clips)} clips realized")
    sizes = sorted(r["value_count"] for r in rows)
    if sizes[len(sizes) // 2] < 1000:
        fail("median sample below 1,000 values")
    hist = [0] * 256
    for r in rows[:: max(1, len(rows) // 50)]:
        for v in (data_root / r["sample_path"]).read_bytes():
            hist[v] += 1
    if sum(1 for c in hist if c) < 64:
        fail("series uses fewer than 64 distinct codes")

    series = [s for s in manifest["series"] if s["id"] == cc.SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    total = sum(r["sample_size_bytes"] for r in rows)
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        fail(f"manifest counts {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(rows)}/{total}")
    print(f"verify ok samples={len(rows)} bytes={total} clips={len(clips)} sites={sorted(sites)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
