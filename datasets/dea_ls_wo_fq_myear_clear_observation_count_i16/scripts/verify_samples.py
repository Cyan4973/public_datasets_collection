#!/usr/bin/env python3
"""Independent verification of the WOfS count_clear samples.

    python3 -I verify_samples.py RECIPE_DIR DATA_ROOT

Re-decodes every pinned COG with a decoder written separately from
wocount_cog.py (own IFD0 walk with struct, predictor 2 undone by an
unbounded signed running sum per row that is then wrapped into the int16
range with ((s + 32768) mod 65536) - 32768) and requires byte equality with
each sample, plus the 3200x3200 shape. Re-applies the same value policy as
build (no -999 and no negative value; max <= 5000; not constant and >= 100
distinct values; dominant value <= 0.50 of the raster and <= 0.80 of each
800-row band; >= 50% of counts above 255), checks index fields, index
min/max/median, duplicates and the manifest's per-series counts and bytes.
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
from itertools import accumulate
from pathlib import Path

DATASET_ID = "dea_ls_wo_fq_myear_clear_observation_count_i16"
SERIES_ID = "dea_wo_fq_myear_clear_observation_count_i16"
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
        if typ == 2:
            blob = raw[:cnt] if cnt <= 4 else data[struct.unpack("<I", raw)[0]:][:cnt]
            tags[tag] = (blob.rstrip(b"\x00").decode("latin1"),)
            continue
        fmt = {3: "H", 4: "I"}.get(typ)
        if fmt is None:
            continue
        size = struct.calcsize(fmt) * cnt
        blob = raw[:size] if size <= 4 else data[struct.unpack("<I", raw)[0]:][:size]
        tags[tag] = struct.unpack(f"<{cnt}{fmt}", blob)
        tags[-tag] = (typ,)
    return tags


def wrap16(s: int) -> int:
    return ((s + 32768) % 65536) - 32768


def decode(data: bytes) -> bytes:
    t = ifd0(data)
    expect = {256: SIDE, 257: SIDE, 258: 16, 259: 8, 277: 1, 317: 2, 322: TILE, 323: TILE, 339: 2,
              -324: 4, -325: 4, 42113: "-999"}
    for k, v in expect.items():
        if t.get(k, (None,))[0] != v:
            raise SystemExit(f"tag {k} = {t.get(k)}, expected {v}")
    per = SIDE // TILE
    if len(t[324]) != per * per:
        raise SystemExit("tile count")
    out = array.array("h", bytes(SIDE * SIDE * 2))
    for idx, (o, c) in enumerate(zip(t[324], t[325])):
        raw = zlib.decompress(data[o:o + c])
        if len(raw) != TILE * TILE * 2:
            raise SystemExit(f"tile {idx} inflated size {len(raw)}")
        diffs = struct.unpack(f"<{TILE * TILE}h", raw)  # signed differences; any sign works modulo 2^16
        ty, tx = divmod(idx, per)
        for r in range(TILE):
            row = array.array("h", map(wrap16, accumulate(diffs[r * TILE:(r + 1) * TILE])))
            dst = (ty * TILE + r) * SIDE + tx * TILE
            out[dst:dst + TILE] = row
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def policy(grid: bytes) -> dict:
    vals = array.array("h")
    vals.frombytes(grid)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    if n != SIDE * SIDE:
        raise SystemExit(f"grid holds {n} values, expected {SIDE * SIDE}")
    c = Counter(vals)
    band_modes = []
    for b in range(SIDE // TILE):
        bc = Counter(vals[b * TILE * SIDE:(b + 1) * TILE * SIDE])
        band_modes.append(max(bc.values()) / (TILE * SIDE))
    ordered = sorted(vals[::1])
    st = {"min": ordered[0], "max": ordered[-1], "median": ordered[(n - 1) // 2], "distinct": len(c),
          "mode_share": max(c.values()) / n, "band_modes": band_modes,
          "nodata": c.get(-999, 0), "negative": sum(v for k, v in c.items() if k < 0),
          "gt255": sum(v for k, v in c.items() if k > 255) / n}
    if st["nodata"] or st["negative"]:
        raise SystemExit(f"{st['nodata']} nodata / {st['negative']} negative pixels")
    if st["max"] > 5000:
        raise SystemExit(f"implausible count {st['max']}")
    if st["min"] == st["max"] or st["distinct"] < 100:
        raise SystemExit(f"degenerate grid: {st['distinct']} distinct values")
    if st["mode_share"] > 0.50 or max(band_modes) > 0.80:
        raise SystemExit(f"dominant value share {st['mode_share']:.4f} bands {band_modes}")
    if st["gt255"] < 0.50:
        raise SystemExit(f"only {st['gt255']:.4f} of counts exceed 255")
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
    if on_disk != sorted(f"{s['tile']}.i16" for s in sources):
        raise SystemExit("sample directory content differs from sources.tsv")
    digests, total = set(), 0
    for src, row in zip(sources, rows):
        for k in REQUIRED:
            if k not in row:
                raise SystemExit(f"index row for {src['tile']} lacks {k}")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "role": "primary",
                "sample_size_bytes": SIDE * SIDE * 2, "value_count": SIDE * SIDE, "tile": src["tile"],
                "shape": [SIDE, SIDE], "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{src['tile']}.i16"}
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"index {src['tile']}: {k}={row.get(k)!r}, expected {v!r}")
        data = (root / "downloads" / DATASET_ID / src["tile"] / Path(src["url"]).name).read_bytes()
        if len(data) != int(src["size"]) or hashlib.sha1(data).hexdigest() != src["sha1"]:
            raise SystemExit(f"{src['tile']}: source size/SHA-1 mismatch")
        sample = (root / row["sample_path"]).read_bytes()
        if len(sample) != SIDE * SIDE * 2:
            raise SystemExit(f"{src['tile']}: sample size {len(sample)}")
        if sample != decode(data):
            raise SystemExit(f"{src['tile']}: sample bytes differ from the independent decode")
        d = hashlib.sha256(sample).hexdigest()
        if d in digests or d != row["sample_sha256"]:
            raise SystemExit(f"{src['tile']}: duplicate grid or sha256 mismatch")
        digests.add(d)
        st = policy(sample)
        if (row["min"], row["max"], row["median"]) != (st["min"], st["max"], st["median"]):
            raise SystemExit(f"{src['tile']}: index min/max/median {row['min']}/{row['max']}/{row['median']} "
                             f"!= {st['min']}/{st['max']}/{st['median']}")
        total += len(sample)
        print(f"verified {src['tile']} range={st['min']}..{st['max']} median={st['median']} "
              f"distinct={st['distinct']} mode={st['mode_share']:.4f} "
              f"bands={[round(b, 4) for b in st['band_modes']]} gt255={st['gt255']:.4f}", flush=True)
    series = [s for s in manifest["series"] if s["role"] == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest primary series mismatch")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/"
                         f"{series[0]['total_size_bytes']} != realized {len(rows)}/{total}")
    print(f"verify ok samples={len(rows)} primary_bytes={total}")


if __name__ == "__main__":
    main()
