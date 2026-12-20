#!/usr/bin/env python3
"""Independent re-derivation and checks for the gNATSGO nccpi3all samples.

Usage: verify_samples.py RECIPE_DIR DOWNLOAD_DIR DATA_ROOT
       verify_samples.py selftest

Does not import the build helpers: it re-parses the pinned plan, walks the
TIFF IFD chain with its own minimal reader, inflates IFD 3 tiles with
zlib.decompressobj, assembles rows through memoryviews, byte-compares every
sample, and recomputes all content checks (same -9999 nodata policy as build).
"""
from __future__ import annotations

import array
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "mpc_gnatsgo_nccpi3all_crop_productivity_f32"
SERIES_ID = "nccpi3all_f32"
NODATA = -9999.0
EXPECTED_SAMPLES = 48
SIDE = 2048
# same thresholds as build (gnatsgo_cog.BOUNDS), restated independently
MAX_FILL = 0.50
MIN_DISTINCT = 16
MAX_TOP = 0.80
MIN_VEQ = 0.25


def u16(b, o):
    return int.from_bytes(b[o:o + 2], "little")


def u32(b, o):
    return int.from_bytes(b[o:o + 4], "little")


def ifd_n(buf: bytes, n: int) -> dict[int, list[int]]:
    """Return integer-valued tags of the n-th IFD (types SHORT/LONG only)."""
    if buf[:4] != b"II*\x00":
        raise ValueError("bad TIFF magic")
    off = u32(buf, 4)
    for _ in range(n):
        cnt = u16(buf, off)
        off = u32(buf, off + 2 + 12 * cnt)
        if off == 0:
            raise ValueError(f"IFD chain shorter than {n + 1}")
    cnt = u16(buf, off)
    tags = {}
    for i in range(cnt):
        p = off + 2 + 12 * i
        tag, typ, count = u16(buf, p), u16(buf, p + 2), u32(buf, p + 4)
        if typ not in (3, 4):
            continue
        size = 2 if typ == 3 else 4
        base = p + 8 if size * count <= 4 else u32(buf, p + 8)
        tags[tag] = [int.from_bytes(buf[base + size * j: base + size * (j + 1)], "little") for j in range(count)]
    return tags


def decode(hdr: bytes, span: bytes, span_start: int) -> tuple[int, int, bytes]:
    t = ifd_n(hdr, 3)
    req = {258: [32], 259: [8], 339: [3], 322: [512], 323: [512], 277: [1]}
    for k, v in req.items():
        if t.get(k) != v:
            raise ValueError(f"IFD3 tag {k}={t.get(k)} expected {v}")
    if t.get(317, [1]) != [1]:
        raise ValueError("IFD3 predictor is not 1")
    w, h = t[256][0], t[257][0]
    tw = 512
    nx, ny = (w + tw - 1) // tw, (h + tw - 1) // tw
    offs, cnts = t[324], t[325]
    if len(offs) != nx * ny:
        raise ValueError("tile count mismatch")
    out = bytearray(w * h * 4)
    mv = memoryview(out)
    for k in range(nx * ny):
        d = zlib.decompressobj()
        lo = offs[k] - span_start
        raw = d.decompress(span[lo: lo + cnts[k]]) + d.flush()
        if len(raw) != tw * tw * 4 or not d.eof:
            raise ValueError(f"tile {k} bad inflate")
        tx, ty = k % nx, k // nx
        cols = min(tw, w - tx * tw)
        src = memoryview(raw)
        for y in range(min(tw, h - ty * tw)):
            dst = ((ty * tw + y) * w + tx * tw) * 4
            mv[dst: dst + cols * 4] = src[y * tw * 4: (y * tw + cols) * 4]
    return w, h, bytes(out)


def on_lattice(v: float) -> bool:
    m = int(round(v * 1000.0))
    return array.array("f", [m / 1000.0])[0] == v


def content(raw: bytes, w: int, h: int) -> dict:
    a = array.array("f")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    counts: dict[float, int] = {}
    for v in a:
        counts[v] = counts.get(v, 0) + 1
    nod = counts.pop(NODATA, 0)
    keys = list(counts)
    veq = tot = 0
    for r in range(0, h - 1, 16):
        row, nxt = a[r * w:(r + 1) * w], a[(r + 1) * w:(r + 2) * w]
        veq += sum(map(lambda x, y: x == y, row, nxt))
        tot += w
    return {
        "n": len(a), "nod": nod, "distinct": len(keys),
        "nonfinite": sum(1 for v in keys if not math.isfinite(v)),
        "off": sum(counts[v] for v in keys if math.isfinite(v) and not on_lattice(v)),
        "min": min(keys) if keys else None, "max": max(keys) if keys else None,
        "top": max(counts.values()) / len(a) if keys else 1.0,
        "veq": veq / tot,
    }


def read_plan(path: str) -> list[dict]:
    lines = open(path, encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]


def selftest() -> None:
    # Build a tiny 4-IFD TIFF by hand (IFD3 = 600x520 float32, 512 tiles, 2x2 with crop).
    w, h, tw = 600, 520, 512
    truth = array.array("f", [NODATA if (i + j) % 97 == 0 else ((i // 4 + j // 9) % 997) / 1000.0
                              for i in range(h) for j in range(w)])
    tiles = []
    for ty in range(2):
        for tx in range(2):
            t = array.array("f", [NODATA]) * (tw * tw)
            for y in range(tw):
                i = ty * tw + y
                if i >= h:
                    break
                for x in range(min(tw, w - tx * tw)):
                    t[y * tw + x] = truth[i * w + tx * tw + x]
            tiles.append(zlib.compress(t.tobytes()))
    body = bytearray(b"II*\x00" + b"\x00" * 4)
    ptrs = []
    for c in tiles:
        ptrs.append((len(body), len(c)))
        body += c
    ifd_pos = []
    for lvl in range(4):
        lw, lh = w << (3 - lvl), h << (3 - lvl)
        offs_at = len(body)
        body += struct.pack("<4I", *[p for p, _ in ptrs])
        cnts_at = len(body)
        body += struct.pack("<4I", *[c for _, c in ptrs])
        ent = [(256, 4, 1, lw), (257, 4, 1, lh), (258, 3, 1, 32), (259, 3, 1, 8), (277, 3, 1, 1),
               (317, 3, 1, 1), (322, 3, 1, tw), (323, 3, 1, tw), (324, 4, 4, offs_at), (325, 4, 4, cnts_at),
               (339, 3, 1, 3)]
        ifd_pos.append(len(body))
        body += struct.pack("<H", len(ent))
        for tag, typ, cnt, val in ent:
            body += struct.pack("<HHI", tag, typ, cnt) + (struct.pack("<HH", val, 0) if typ == 3 else struct.pack("<I", val))
        body += b"\x00" * 4
    for a, b in zip(ifd_pos, ifd_pos[1:]):
        struct.pack_into("<I", body, a + 2 + 12 * 11, b)
    struct.pack_into("<I", body, 4, ifd_pos[0])
    start = ptrs[0][0]
    end = ptrs[-1][0] + ptrs[-1][1]
    gw, gh, raw = decode(bytes(body), bytes(body[start:end]), start)
    assert (gw, gh) == (w, h) and raw == truth.tobytes(), "verify decoder selftest mismatch"
    c = content(raw, w, h)
    assert c["off"] == 0 and c["nod"] > 0
    print("verify selftest ok: hand-built 4-IFD TIFF, IFD3 600x520 with edge crop decoded byte-exact")


def main() -> None:
    if sys.argv[1:] == ["selftest"]:
        selftest()
        return
    recipe, dl, root = sys.argv[1:4]
    errors: list[str] = []
    manifest = tomllib.load(open(os.path.join(recipe, "manifest.toml"), "rb"))
    series = {s["id"]: s for s in manifest["series"]}
    s = series.get(SERIES_ID)
    if s is None or s.get("role") != "primary":
        raise SystemExit("FATAL: manifest lacks primary series " + SERIES_ID)
    plan = read_plan(os.path.join(recipe, "sources.tsv"))
    if len(plan) != EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL: plan has {len(plan)} rows, expected {EXPECTED_SAMPLES}")
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(ln) for ln in open(idx_path, encoding="utf-8") if ln.strip()]
    by_item = {r["item_id"]: r for r in rows}
    if len(rows) != len(plan) or set(by_item) != {p["item_id"] for p in plan}:
        raise SystemExit("FATAL: index rows do not match the pinned plan items")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(f"{p['item_id']}.bin" for p in plan):
        raise SystemExit(f"FATAL: sample directory content mismatch ({len(on_disk)} files)")
    total = 0
    shas = set()
    fills = []
    for p in plan:
        iid = p["item_id"]
        r = by_item[iid]
        hdr = open(os.path.join(dl, "tiles", f"{iid}.hdr"), "rb").read()
        if hashlib.sha256(hdr).hexdigest() != p["header_sha256"]:
            errors.append(f"{iid}: header sha256 mismatch")
            continue
        span = open(os.path.join(dl, "tiles", f"{iid}.ifd3"), "rb").read()
        start = int(p["ifd3_span_start"])
        if len(span) != int(p["ifd3_span_end"]) - start:
            errors.append(f"{iid}: span length mismatch")
            continue
        w, h, raw = decode(hdr, span, start)
        if (w, h) != (SIDE, SIDE):
            errors.append(f"{iid}: IFD3 is {w}x{h}")
        sample = open(os.path.join(root, r["sample_path"]), "rb").read()
        if sample != raw:
            errors.append(f"{iid}: sample bytes differ from independent decode")
            continue
        sha = hashlib.sha256(sample).hexdigest()
        exp_meta = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
                    "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
                    "sample_size_bytes": len(sample), "value_count": w * h, "sha256": sha,
                    "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{iid}.bin", "source_ifd": 3}
        for k, v in exp_meta.items():
            if r.get(k) != v:
                errors.append(f"{iid}: index {k}={r.get(k)!r}, expected {v!r}")
        c = content(sample, w, h)
        fill = c["nod"] / c["n"]
        fills.append(fill)
        if c["nonfinite"]:
            errors.append(f"{iid}: non-finite values")
        if c["off"]:
            errors.append(f"{iid}: {c['off']} pixels off the 0.001 lattice")
        if fill > MAX_FILL:
            errors.append(f"{iid}: fill {fill:.4f} > {MAX_FILL}")
        if c["distinct"] < MIN_DISTINCT or c["min"] is None or c["max"] - c["min"] < 0.05:
            errors.append(f"{iid}: degenerate (distinct={c['distinct']})")
        elif not (0.0 <= c["min"] and c["max"] <= 1.0):
            errors.append(f"{iid}: values outside [0,1]")
        if c["top"] >= MAX_TOP:
            errors.append(f"{iid}: one value covers {c['top']:.3f}")
        if c["veq"] < MIN_VEQ:
            errors.append(f"{iid}: vertical equality {c['veq']:.3f} < {MIN_VEQ}")
        if r.get("min_valid") != c["min"] or r.get("max_valid") != c["max"] or r.get("nodata_count") != c["nod"] \
                or r.get("distinct_valid_values") != c["distinct"]:
            errors.append(f"{iid}: index stats disagree with recomputation")
        total += len(sample)
        shas.add(sha)
        print(f"ok {iid} fill={fill:.4f} distinct={c['distinct']} range={c['min']:.3f}..{c['max']:.3f} veq={c['veq']:.3f}",
              flush=True)
    if len(shas) != len(plan) and not errors:
        errors.append("duplicate samples")
    if s.get("sample_count") != len(rows):
        errors.append(f"manifest sample_count {s.get('sample_count')} != {len(rows)}")
    if s.get("total_size_bytes") != total:
        errors.append(f"manifest total_size_bytes {s.get('total_size_bytes')} != {total}")
    if total > 1_000_000_000:
        errors.append("primary bytes exceed 1 GB")
    if errors:
        for e in errors:
            print("ERROR:", e, file=sys.stderr)
        raise SystemExit(f"FATAL: verify found {len(errors)} problem(s)")
    print(f"verify_ok samples={len(rows)} bytes={total} fill_min={min(fills):.4f} fill_max={max(fills):.4f}")


if __name__ == "__main__":
    main()
