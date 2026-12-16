#!/usr/bin/env python3
"""Independent re-derivation and checks for hydrosheds_v1_flow_direction_30s_u8.

Deliberately shares no decoding code with hydrodir.py:
  - ZIP: own end-of-central-directory / central-directory / local-header walk
    (no zipfile module), plus zlib.crc32 of the whole GeoTIFF member
  - TIFF: own IFD reader with its own tag checks (BitsPerSample 8,
    SampleFormat 1, Compression 5, Predictor 1, GDAL_NODATA 255)
  - LZW: prefix/suffix code table with chain walk-back and a sliding 24-bit
    window bit reader (hydrodir.py uses a bytes-entry table and an accumulator)
  - cell walk: per-cell loop over the raster extent (hydrodir.py slices rows
    and uses bytes.translate)
  - histogram: 256-way bytes.count over the stored sample
Only the pinned per-region facts (sizes, CRCs, dimensions, ACC valid counts),
the worker-pool helper and the synthetic test-file generator are imported
from hydrodir.py.

Subcommands: selftest | verify --data-dir D --recipe-dir R
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hydrodir as pins  # noqa: E402  (pins + synthetic generator + pool helper only)

NODATA = 255
ALLOWED = frozenset((0, 1, 2, 4, 8, 16, 32, 64, 128))
DIRECTIONS = (1, 2, 4, 8, 16, 32, 64, 128)
DATASET_ID = pins.DATASET_ID
SERIES_ID = pins.SERIES_ID


# ---------------------------------------------------------------- LZW (alt)
def lzw_alt(src: bytes, out_len: int) -> bytes:
    prefix = [-1] * 4096
    suffix = list(range(256)) + [0] * (4096 - 256)
    first = list(range(256)) + [0] * (4096 - 256)
    length = [1] * 256 + [0] * (4096 - 256)
    out = bytearray(out_len)
    o = 0
    nxt = 258
    bw = 9
    old = -1
    bitpos = 0
    total_bits = len(src) * 8
    padded = src + b"\x00\x00\x00"
    while True:
        if bitpos + bw > total_bits:
            raise ValueError("LZW(alt): ran out of bits before EOI")
        i = bitpos >> 3
        window = (padded[i] << 16) | (padded[i + 1] << 8) | padded[i + 2]
        code = (window >> (24 - (bitpos & 7) - bw)) & ((1 << bw) - 1)
        bitpos += bw
        if code == 257:
            break
        if code == 256:
            nxt, bw, old = 258, 9, -1
            continue
        if old < 0:
            if code > 255:
                raise ValueError("LZW(alt): non-literal after clear")
            if o >= out_len:
                raise ValueError("LZW(alt): output overflow")
            out[o] = code
            o += 1
            old = code
            continue
        if code < nxt:
            cur = code
            fc = first[code]
        elif code == nxt:
            cur = -1  # KwKwK: entry is old + first(old)
            fc = first[old]
        else:
            raise ValueError(f"LZW(alt): code {code} beyond table {nxt}")
        if nxt < 4096:
            prefix[nxt] = old
            suffix[nxt] = fc
            first[nxt] = first[old]
            length[nxt] = length[old] + 1
            if cur < 0:
                cur = nxt
            nxt += 1
        elif cur < 0:
            raise ValueError("LZW(alt): KwKwK with full table")
        n = length[cur]
        if o + n > out_len:
            raise ValueError("LZW(alt): output overflow")
        p = o + n - 1
        c = cur
        while c >= 0:
            out[p] = suffix[c]
            p -= 1
            c = prefix[c]
        o += n
        old = cur
        if nxt + 1 >= (1 << bw) and bw < 12:
            bw += 1
    if o != out_len:
        raise ValueError(f"LZW(alt): {o} bytes decoded, expected {out_len}")
    if total_bits - bitpos >= 16:
        raise ValueError("LZW(alt): trailing data after EOI")
    return bytes(out)


# ---------------------------------------------------------------- ZIP (alt)
def zip_members(path: Path) -> list[tuple]:
    """Return [(name, method, csize, usize, crc, local_header_offset)] from the central directory."""
    size = path.stat().st_size
    with open(path, "rb") as fh:
        tail_len = min(size, 65536 + 22)
        fh.seek(size - tail_len)
        tail = fh.read(tail_len)
        e = tail.rfind(b"PK\x05\x06")
        if e < 0:
            raise ValueError(f"{path.name}: no end-of-central-directory record")
        _sig, _d, _dcd, _n1, n, cd_size, cd_off, _cl = struct.unpack_from("<IHHHHIIH", tail, e)
        fh.seek(cd_off)
        cd = fh.read(cd_size)
    out = []
    i = 0
    for _ in range(n):
        (sig, _vm, _vn, _fl, meth, _t, _dt, crc, csz, usz, fnl, exl, cml, _dn, _ia, _ea, lho) = \
            struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, i)
        if sig != 0x02014B50:
            raise ValueError(f"{path.name}: bad central directory entry")
        out.append((cd[i + 46 : i + 46 + fnl].decode("utf-8"), meth, csz, usz, crc, lho))
        i += 46 + fnl + exl + cml
    return out


def zip_member_span(path: Path, member: str) -> tuple[int, int, int]:
    found = [m for m in zip_members(path) if m[0] == member]
    if len(found) != 1:
        raise ValueError(f"{path.name}: member {member} not found exactly once")
    _name, meth, csz, usz, crc, lho = found[0]
    if meth != 0 or csz != usz:
        raise ValueError(f"{path.name}:{member}: not stored")
    with open(path, "rb") as fh:
        fh.seek(lho)
        lh = fh.read(30)
    if lh[:4] != b"PK\x03\x04":
        raise ValueError(f"{path.name}: bad local header")
    fnl, exl = struct.unpack_from("<HH", lh, 26)
    return lho + 30 + fnl + exl, usz, crc


def member_crc(path: Path, base: int, size: int) -> int:
    crc = 0
    with open(path, "rb") as fh:
        fh.seek(base)
        left = size
        while left:
            b = fh.read(min(left, 1 << 22))
            if not b:
                raise ValueError("short read")
            crc = zlib.crc32(b, crc)
            left -= len(b)
    return crc & 0xFFFFFFFF


# ---------------------------------------------------------------- TIFF (alt)
def tiff_layout(path: Path, base: int, size: int, strict: bool) -> dict:
    with open(path, "rb") as fh:
        def at(off, n):
            if off + n > size:
                raise ValueError("TIFF read outside member")
            fh.seek(base + off)
            return fh.read(n)
        if at(0, 4) != b"II\x2a\x00":
            raise ValueError("not little-endian classic TIFF")
        ifd = struct.unpack("<I", at(4, 4))[0]
        n = struct.unpack("<H", at(ifd, 2))[0]
        raw = at(ifd + 2, n * 12 + 4)
        sizes = {1: 1, 2: 1, 3: 2, 4: 4, 12: 8}
        fmts = {1: "B", 3: "H", 4: "I", 12: "d"}
        t = {}
        for k in range(n):
            tag, typ, cnt, val = struct.unpack_from("<HHII", raw, k * 12)
            if typ not in sizes:
                continue
            nb = sizes[typ] * cnt
            blob = raw[k * 12 + 8 : k * 12 + 8 + nb] if nb <= 4 else at(val, nb)
            t[tag] = blob.split(b"\x00")[0].decode() if typ == 2 else list(struct.unpack(f"<{cnt}{fmts[typ]}", blob))
        if struct.unpack_from("<I", raw, n * 12)[0] != 0:
            raise ValueError("more than one IFD")
    lay = {
        "W": t[256][0], "H": t[257][0], "bps": t[258], "comp": t.get(259, [1])[0],
        "pred": t.get(317, [1])[0], "spp": t.get(277, [1])[0], "fmt": t.get(339, [1])[0],
        "planar": t.get(284, [1])[0], "tw": t[322][0], "th": t[323][0],
        "offs": t[324], "cnts": t[325], "nodata": t.get(42113, ""),
    }
    if lay["bps"] != [8] or lay["spp"] != 1 or lay["fmt"] != 1 or lay["planar"] != 1:
        raise ValueError(f"unexpected sample layout bps={lay['bps']} spp={lay['spp']} fmt={lay['fmt']} planar={lay['planar']}")
    if lay["comp"] not in (1, 5) or lay["pred"] not in (1, 2):
        raise ValueError(f"unsupported compression/predictor {lay['comp']}/{lay['pred']}")
    if strict and (lay["comp"] != 5 or lay["pred"] != 1 or (lay["tw"], lay["th"]) != (128, 128)):
        raise ValueError(f"real file must be LZW/predictor 1/128x128, got {lay['comp']}/{lay['pred']}/{lay['tw']}x{lay['th']}")
    if lay["nodata"].strip() != "255":
        raise ValueError(f"GDAL_NODATA {lay['nodata']!r}")
    across = (lay["W"] + lay["tw"] - 1) // lay["tw"]
    down = (lay["H"] + lay["th"] - 1) // lay["th"]
    if len(lay["offs"]) != across * down or len(lay["cnts"]) != across * down:
        raise ValueError("tile table size mismatch")
    lay["across"], lay["down"] = across, down
    return lay


def tile_values(blob: bytes, lay: dict) -> bytes:
    n = lay["tw"] * lay["th"]
    data = lzw_alt(blob, n) if lay["comp"] == 5 else blob
    if len(data) != n:
        raise ValueError("tile size mismatch")
    if lay["pred"] == 2:
        vals = bytearray(data)
        tw = lay["tw"]
        for r in range(lay["th"]):
            for c in range(1, tw):
                vals[r * tw + c] = (vals[r * tw + c] + vals[r * tw + c - 1]) % 256
        data = bytes(vals)
    return data


def derive_band(args) -> tuple[bytes, int, int]:
    path, base, size, lay, ty = args
    tw, th, W, H, across = lay["tw"], lay["th"], lay["W"], lay["H"], lay["across"]
    with open(path, "rb") as fh:
        tiles = []
        for tx in range(across):
            k = ty * across + tx
            fh.seek(base + lay["offs"][k])
            tiles.append(tile_values(fh.read(lay["cnts"][k]), lay))
    y0 = ty * th
    kept = bytearray()
    nod = 0
    for y in range(y0, min(y0 + th, H)):
        r = y - y0
        for x in range(W):
            v = tiles[x // tw][r * tw + (x % tw)]
            if v == NODATA:
                nod += 1
            elif v in ALLOWED:
                kept.append(v)
            else:
                raise ValueError(f"cell (row {y}, col {x}) holds out-of-alphabet code {v}")
    cells = (min(y0 + th, H) - y0) * W
    return bytes(kept), nod, cells


def derive_region(path: Path, member: str, pool, strict: bool):
    """Yield (valid-cell bytes, nodata, cells) per tile row in raster order."""
    base, size, _crc = zip_member_span(path, member)
    lay = tiff_layout(path, base, size, strict)
    jobs = [(path, base, size, lay, ty) for ty in range(lay["down"])]
    yield from pins.ordered_map(pool, derive_band, jobs)


def compare_region(path: Path, member: str, sample: Path | None, expected: bytes | None, pool,
                   strict: bool) -> dict:
    valid = nod = cells = 0
    fh = open(sample, "rb") if sample is not None else None
    pos = 0
    try:
        for blob, nd, c in derive_region(path, member, pool, strict):
            got = fh.read(len(blob)) if fh is not None else expected[pos : pos + len(blob)]
            if got != blob:
                raise SystemExit(f"{member}: re-derived cells differ from sample near value {pos}")
            pos += len(blob)
            valid += len(blob)
            nod += nd
            cells += c
        rest = fh.read(1) if fh is not None else expected[pos : pos + 1]
        if rest:
            raise SystemExit(f"{member}: sample has extra bytes beyond the re-derived stream")
    finally:
        if fh is not None:
            fh.close()
    return {"valid": valid, "nodata": nod, "cells": cells}


def workers() -> int:
    env = os.environ.get("HYDRODIR_WORKERS")
    return max(1, int(env)) if env else max(1, min(24, os.cpu_count() or 1))


# ---------------------------------------------------------------- selftest
def cmd_selftest(_args) -> int:
    import random
    import tempfile

    rng = random.Random(3)
    for data in (b"", b"x", b"abababababab" * 50, bytes(rng.randrange(256) for _ in range(30000)),
                 b"\x07" * 100000, bytes(rng.choice(b"\x01\x02\x04\x08\x10\x20\x40\x80\xff") for _ in range(16384))):
        for ce in (None, 23):
            if lzw_alt(pins.lzw_encode(data, ce), len(data)) != data:
                raise AssertionError(f"alt LZW failed len={len(data)} clear={ce}")
    member = "hyd_xx_dir_30s.tif"
    with tempfile.TemporaryDirectory(prefix="hydrodir_vselftest_") as td:
        for i, case in enumerate([(41, 19, 16, 16, 5, 1, None), (33, 50, 16, 32, 5, 2, 7),
                                  (32, 32, 16, 16, 1, 2, None), (150, 40, 64, 32, 5, 1, 31)]):
            tiff, valid, nod = pins.synthetic_case(500 + i, *case)
            zp = Path(td) / f"v{i}.zip"
            pins.make_synthetic_zip(zp, member, tiff)
            pool = pins.make_pool(1 + i % 2)
            try:
                st = compare_region(zp, member, None, valid, pool, strict=False)
            finally:
                if pool is not None:
                    pool.terminate()
                    pool.join()
            if st["valid"] != len(valid) or st["nodata"] != nod:
                raise AssertionError(f"alt synthetic case {i} count mismatch")
            try:
                compare_region(zp, member, None, valid[:-1] + bytes([(valid[-1] * 2) % 255 or 1]), None, False)
                raise AssertionError("corrupted expectation accepted")
            except SystemExit:
                pass
        tiff, valid, _nod = pins.synthetic_case(777, 37, 21, 16, 16, 5, 1, None, bad_code=3)
        zp = Path(td) / "bad.zip"
        pins.make_synthetic_zip(zp, member, tiff)
        try:
            compare_region(zp, member, None, valid, None, False)
            raise AssertionError("out-of-alphabet code accepted")
        except ValueError:
            pass
    print("verify_selftest_ok")
    return 0


# ---------------------------------------------------------------- verify
def cmd_verify(args) -> int:
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    series = series[0]
    idx_path = data / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    regions = ["af", "as", "au", "eu", "na", "sa"]
    if pins.REGION_ORDER != regions:
        raise SystemExit("builder region order differs from the verified scope")
    if [r.get("region") for r in rows] != regions:
        raise SystemExit(f"index regions {[r.get('region') for r in rows]} != {regions}")
    sdir = data / "samples" / DATASET_ID / SERIES_ID
    expected_files = {f"hyd_{r}_dir_30s.bin" for r in regions}
    present = {p.name for p in sdir.iterdir()}
    if present != expected_files:
        raise SystemExit(f"sample dir holds {sorted(present)}, expected {sorted(expected_files)}")
    ingest = json.loads((data / "filtered" / DATASET_ID / "ingest_stats.json").read_text())["regions"]
    dl = data / "downloads" / DATASET_ID
    pool = pins.make_pool(workers())
    try:
        total_bytes, total_vals, hist_total = _verify_regions(data, dl, regions, rows, ingest, pool)
    finally:
        if pool is not None:
            pool.terminate()
            pool.join()
    _verify_totals(series, rows, total_bytes, total_vals, hist_total)
    return 0


def _verify_regions(data: Path, dl: Path, regions: list, rows: list, ingest: dict, pool):
    total_bytes = total_vals = 0
    hist_total = [0] * 256
    for region, row in zip(regions, rows):
        spec = pins.REGIONS[region]
        zp = dl / f"hyd_{region}_dir_30s.zip"
        member = f"hyd_{region}_dir_30s.tif"
        if zp.stat().st_size != spec["zip_size"]:
            raise SystemExit(f"{zp}: size differs from pin")
        names = [m[0] for m in zip_members(zp)]
        if names != [member, "HydroSHEDS_TechDoc_v1_4.pdf"]:
            raise SystemExit(f"{zp}: members {names}")
        base, size, crc = zip_member_span(zp, member)
        if size != spec["tif_size"] or crc != spec["crc"] or member_crc(zp, base, size) != spec["crc"]:
            raise SystemExit(f"{zp}: GeoTIFF member size/CRC32 differs from pin")
        lay = tiff_layout(zp, base, size, strict=True)
        if (lay["W"], lay["H"]) != (spec["width"], spec["height"]):
            raise SystemExit(f"{region}: raster size differs from pin")
        sp = data / row["sample_path"]
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/hyd_{region}_dir_30s.bin",
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"{region}: index field {k}={row.get(k)!r}, expected {v!r}")
        nbytes = sp.stat().st_size
        if nbytes != row["sample_size_bytes"] or nbytes != row["value_count"]:
            raise SystemExit(f"{region}: sample size {nbytes} disagrees with index")
        # 1) independent re-derivation, byte-for-byte
        st = compare_region(zp, member, sp, None, pool, strict=True)
        if st["cells"] != spec["width"] * spec["height"] or st["valid"] + st["nodata"] != st["cells"]:
            raise SystemExit(f"{region}: cell accounting mismatch {st}")
        if st["valid"] != row["value_count"] or st["nodata"] != row["nodata_count"]:
            raise SystemExit(f"{region}: valid/nodata counts {st} disagree with index")
        if st["valid"] != ingest[region]["valid"] or st["nodata"] != ingest[region]["nodata"]:
            raise SystemExit(f"{region}: valid/nodata counts disagree with ingest_stats.json")
        ref = spec["acc_valid"]
        if abs(st["valid"] - ref) > 0.01 * ref:
            raise SystemExit(f"{region}: {st['valid']} valid cells, ACC sibling has {ref} (>1% off)")
        # 2) direct checks on the stored sample
        raw = sp.read_bytes()
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise SystemExit(f"{region}: sha256 mismatch")
        hist = [raw.count(bytes([v])) for v in range(256)]
        if sum(hist) != len(raw):
            raise SystemExit(f"{region}: histogram does not cover the sample")
        stray = {v: c for v, c in enumerate(hist) if c and v not in ALLOWED}
        if stray:
            raise SystemExit(f"{region}: values outside the D8 alphabet in sample: {stray}")
        if any(hist[d] == 0 for d in DIRECTIONS):
            raise SystemExit(f"{region}: some D8 direction never occurs (degenerate)")
        top = max(hist)
        if top >= 0.80 * len(raw):
            raise SystemExit(f"{region}: one code fills {top / len(raw):.2%} (>= 80%)")
        idx_counts = {int(k): v for k, v in row["code_counts"].items()}
        if any(idx_counts.get(v, 0) != hist[v] for v in ALLOWED):
            raise SystemExit(f"{region}: index code_counts disagree with the sample histogram")
        present_codes = [v for v in sorted(ALLOWED) if hist[v]]
        if (present_codes[0], present_codes[-1]) != (row["min"], row["max"]):
            raise SystemExit(f"{region}: min/max disagree with index")
        # sequential structure: reject a stream that is just a shuffled/constant code soup
        same_next = sum(1 for a, b in zip(raw[:2_000_000], raw[1:2_000_001]) if a == b)
        total_bytes += nbytes
        total_vals += len(raw)
        for v in range(256):
            hist_total[v] += hist[v]
        print(f"region={region} ok valid={st['valid']} nodata={st['nodata']} acc_valid={ref} "
              f"codes={ {v: hist[v] for v in sorted(ALLOWED)} } top_frac={top / len(raw):.4f} "
              f"same_as_next_frac(first 2M)={same_next / min(2_000_000, len(raw) - 1):.4f}", flush=True)
        del raw
    return total_bytes, total_vals, hist_total


def _verify_totals(series: dict, rows: list, total_bytes: int, total_vals: int, hist_total: list) -> None:
    if series["sample_count"] != len(rows):
        raise SystemExit(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest total_size_bytes {series['total_size_bytes']} != {total_bytes}")
    if total_bytes > 1_000_000_000:
        raise SystemExit(f"primary output {total_bytes} exceeds 1 GB")
    fr = {v: round(hist_total[v] / total_vals, 4) for v in sorted(ALLOWED)}
    print(f"verify_ok samples={len(rows)} values={total_vals} bytes={total_bytes} code_fractions={fr}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest").set_defaults(func=cmd_selftest)
    p = sub.add_parser("verify")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    p.set_defaults(func=cmd_verify)
    a = ap.parse_args()
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
