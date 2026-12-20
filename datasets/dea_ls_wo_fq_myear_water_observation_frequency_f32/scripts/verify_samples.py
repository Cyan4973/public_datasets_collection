#!/usr/bin/env python3
"""Independent verification of the WOfS frequency samples.

    python3 -I verify_samples.py RECIPE_DIR DATA_ROOT

Re-decodes every pinned COG with a decoder written separately from
wofs_cog.py (own IFD walk, predictor 3 undone with a modular accumulate and
big-endian plane interleave + array byteswap) and requires byte equality with
each sample. Re-applies the same value policy as build (NaN kept; NaN share
<= 0.05; valid values in [0, 1]; dominant value <= 0.75 of the raster and
<= 0.80 of each 800-row band; >= 1000 distinct values; >= 98% of sampled
non-0/1 values are exact float32 rationals with denominator <= 4000), checks
index fields, duplicates and the manifest's per-series counts and bytes.
"""
from __future__ import annotations

import array
import csv
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from collections import Counter
from fractions import Fraction
from itertools import accumulate, chain
from pathlib import Path

DATASET_ID = "dea_ls_wo_fq_myear_water_observation_frequency_f32"
SERIES_ID = "dea_wo_fq_myear_water_observation_frequency_f32"
SIDE, TILE = 3200, 800
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def ifd0(data: bytes) -> dict[int, tuple]:
    if data[:4] != b"II*\x00":
        raise SystemExit("not little-endian classic TIFF")
    (off,) = struct.unpack("<I", data[4:8])
    (n,) = struct.unpack("<H", data[off:off + 2])
    tags = {}
    for i in range(n):
        tag, typ, cnt, raw = struct.unpack("<HHI4s", data[off + 2 + 12 * i: off + 14 + 12 * i])
        fmt = {3: "H", 4: "I"}.get(typ)
        if fmt is None:
            continue
        size = struct.calcsize(fmt) * cnt
        blob = raw[:size] if size <= 4 else data[struct.unpack("<I", raw)[0]:][:size]
        tags[tag] = struct.unpack(f"<{cnt}{fmt}", blob)
    return tags


def decode(data: bytes) -> bytes:
    t = ifd0(data)
    expect = {256: SIDE, 257: SIDE, 258: 32, 259: 8, 277: 1, 317: 3, 322: TILE, 323: TILE, 339: 3}
    for k, v in expect.items():
        if t.get(k, (None,))[0] != v:
            raise SystemExit(f"tag {k} = {t.get(k)}, expected {v}")
    per = SIDE // TILE
    out = array.array("f", bytes(SIDE * SIDE * 4))
    for idx, (o, c) in enumerate(zip(t[324], t[325])):
        raw = zlib.decompress(data[o:o + c])
        if len(raw) != TILE * TILE * 4:
            raise SystemExit(f"tile {idx} inflated size {len(raw)}")
        ty, tx = divmod(idx, per)
        for r in range(TILE):
            seg = raw[r * TILE * 4:(r + 1) * TILE * 4]
            und = bytes(accumulate(seg, lambda a, b: (a + b) & 0xFF))
            planes = [und[k * TILE:(k + 1) * TILE] for k in range(4)]
            be = bytes(chain.from_iterable(zip(*planes)))
            row = array.array("f")
            row.frombytes(be)
            if sys.byteorder == "little":
                row.byteswap()
            dst = (ty * TILE + r) * SIDE + tx * TILE
            out[dst:dst + TILE] = row
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def policy(grid: bytes) -> dict:
    vals = array.array("f")
    vals.frombytes(grid)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    nan = sum(1 for v in vals if v != v)
    valid = Counter(v for v in vals if v == v)  # 0.0 and -0.0 merge here; build counts bit patterns
    band_modes = []
    for b in range(SIDE // TILE):
        c = Counter(v for v in vals[b * TILE * SIDE:(b + 1) * TILE * SIDE] if v == v)
        band_modes.append(max(c.values()) / (TILE * SIDE) if c else 0.0)
    tested = hits = 0
    for v in vals[::997]:
        if v != v or v in (0.0, 1.0):
            continue
        tested += 1
        fr = Fraction(v).limit_denominator(4000)
        hits += struct.unpack("<f", struct.pack("<f", fr.numerator / fr.denominator))[0] == v
    st = {"nan_share": nan / n, "min": min(valid), "max": max(valid), "distinct": len(valid),
          "mode_share": max(valid.values()) / n, "band_modes": band_modes,
          "rational_share": hits / tested if tested else 1.0}
    if st["nan_share"] > 0.05:
        raise SystemExit(f"NaN share {st['nan_share']}")
    if st["min"] < 0.0 or st["max"] > 1.0:
        raise SystemExit(f"values outside [0,1]: {st['min']}..{st['max']}")
    if st["mode_share"] > 0.75 or max(band_modes) > 0.80:
        raise SystemExit(f"dominant value share {st['mode_share']:.4f} bands {band_modes}")
    if st["distinct"] < 1000:
        raise SystemExit(f"only {st['distinct']} distinct values")
    if st["rational_share"] < 0.98:
        raise SystemExit(f"rational share {st['rational_share']}")
    return st


def main() -> None:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    sources = list(csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(sources):
        raise SystemExit(f"index has {len(rows)} rows, sources.tsv {len(sources)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(f"{s['tile']}.f32" for s in sources):
        raise SystemExit("sample directory content differs from sources.tsv")
    digests, total = set(), 0
    for src, row in zip(sources, rows):
        for k in REQUIRED:
            if k not in row:
                raise SystemExit(f"index row for {src['tile']} lacks {k}")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "float_format": "ieee754",
                "sample_size_bytes": SIDE * SIDE * 4, "value_count": SIDE * SIDE, "tile": src["tile"],
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{src['tile']}.f32"}
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"index {src['tile']}: {k}={row.get(k)!r}, expected {v!r}")
        data = (root / "downloads" / DATASET_ID / src["tile"] / Path(src["url"]).name).read_bytes()
        if len(data) != int(src["size"]) or hashlib.sha1(data).hexdigest() != src["sha1"]:
            raise SystemExit(f"{src['tile']}: source size/SHA-1 mismatch")
        sample = (root / row["sample_path"]).read_bytes()
        ref = decode(data)
        if sample != ref:
            raise SystemExit(f"{src['tile']}: sample bytes differ from the independent decode")
        d = hashlib.sha256(sample).hexdigest()
        if d in digests or d != row["sample_sha256"]:
            raise SystemExit(f"{src['tile']}: duplicate grid or sha256 mismatch")
        digests.add(d)
        st = policy(sample)
        if struct.pack("<f", row["min"]) != struct.pack("<f", st["min"]) or \
                struct.pack("<f", row["max"]) != struct.pack("<f", st["max"]):
            raise SystemExit(f"{src['tile']}: index min/max {row['min']}/{row['max']} != {st['min']}/{st['max']}")
        total += len(sample)
        print(f"verified {src['tile']} nan={st['nan_share']:.4f} mode={st['mode_share']:.3f} "
              f"bands={[round(b, 3) for b in st['band_modes']]} distinct={st['distinct']} "
              f"range={st['min']:.6g}..{st['max']:.6g} rational={st['rational_share']:.4f}", flush=True)
    series = [s for s in manifest["series"] if s["role"] == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest primary series mismatch")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/"
                         f"{series[0]['total_size_bytes']} != realized {len(rows)}/{total}")
    print(f"verify ok samples={len(rows)} primary_bytes={total}")


if __name__ == "__main__":
    main()
