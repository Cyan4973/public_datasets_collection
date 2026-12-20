#!/usr/bin/env python3
"""Middlebury 2005/2006 FullSize ground-truth disparity maps -> raw uint8 rasters.

Subcommands:
  validate-file <path> <kind>    download-time semantic check of one file
  selftest                       synthetic PNG round-trip for both decoders
  build                          decode every pinned disp PNG and write samples + index
  verify                         independent re-decode and checks of the built output
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import random
import struct
import sys
import zlib
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

import png_gray8  # noqa: E402
import verify_png  # noqa: E402

DATASET_ID = "middlebury_stereo_2005_2006_fullsize_gt_disparity_u8"
SERIES_ID = "middlebury_fullsize_gt_disparity_u8"
RESOURCES_TSV = SCRIPT_DIR / "resources.tsv"
EXPECTED_SAMPLES = 54
EXPECTED_HEIGHT = 1110
WIDTH_RANGE = (1240, 1396)
# Plausibility bands, from the 2005/2006 pages and the pinned files.
ZERO_FRACTION_MAX = 0.25  # observed 0.0001 .. 0.150
NONZERO_MIN_DISTINCT = 60  # observed 95 .. 193 distinct values per map
NONZERO_MEDIAN_BAND = (20, 240)
DMIN_BAND = (150, 350)


def load_resources() -> list[dict]:
    rows = []
    lines = RESOURCES_TSV.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            rows.append(dict(zip(header, line.split("\t"))))
    return rows


def local_name(row: dict) -> str:
    return f"scenes{row['set']}/FullSize/{row['scene']}/{row['file']}"


def sample_name(row: dict) -> str:
    view = row["file"].removeprefix("disp").removesuffix(".png")
    return f"scenes{row['set']}_{row['scene']}_disp{view}.u8"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_dmin(data: bytes) -> int:
    text = data.decode("ascii").strip()
    if not text.isdigit():
        raise ValueError(f"dmin.txt is not a single integer: {text!r}")
    value = int(text)
    if not DMIN_BAND[0] <= value <= DMIN_BAND[1]:
        raise ValueError(f"dmin {value} outside plausible band {DMIN_BAND}")
    return value


def raster_stats(raster: bytes) -> dict:
    counts = collections.Counter(raster)
    n = len(raster)
    zeros = counts.get(0, 0)
    nonzero_vals = sorted(v for v in counts if v)
    if not nonzero_vals:
        raise ValueError("raster has no known (nonzero) disparity")
    # median of nonzero values
    half = (n - zeros) // 2
    acc = 0
    median = nonzero_vals[-1]
    for v in nonzero_vals:
        acc += counts[v]
        if acc > half:
            median = v
            break
    return {
        "zero_count": zeros,
        "zero_fraction": zeros / n,
        "min": min(counts),
        "max": max(counts),
        "min_nonzero": nonzero_vals[0],
        "median_nonzero": median,
        "distinct_values": len(counts),
    }


def check_raster(width: int, height: int, raster: bytes, label: str) -> dict:
    if height != EXPECTED_HEIGHT or not WIDTH_RANGE[0] <= width <= WIDTH_RANGE[1]:
        raise ValueError(f"{label}: unexpected shape {width}x{height}")
    if len(raster) != width * height:
        raise ValueError(f"{label}: raster size mismatch")
    st = raster_stats(raster)
    if st["zero_fraction"] > ZERO_FRACTION_MAX:
        raise ValueError(f"{label}: implausible zero fraction {st['zero_fraction']:.4f}")
    if st["distinct_values"] < NONZERO_MIN_DISTINCT:
        raise ValueError(f"{label}: degenerate raster ({st['distinct_values']} distinct values)")
    if not NONZERO_MEDIAN_BAND[0] <= st["median_nonzero"] <= NONZERO_MEDIAN_BAND[1]:
        raise ValueError(f"{label}: nonzero median {st['median_nonzero']} outside disparity band")
    return st


# ---------------------------------------------------------------- validate-file
def cmd_validate_file(args) -> int:
    data = Path(args.path).read_bytes()
    if args.kind == "png":
        hdr = png_gray8.parse_ihdr(data)
        if (hdr["bit_depth"], hdr["color_type"], hdr["interlace"]) != (8, 0, 0):
            raise SystemExit(
                f"{args.path}: IHDR depth={hdr['bit_depth']} color={hdr['color_type']} "
                f"interlace={hdr['interlace']} (need 8/0/0)"
            )
        w, h, raster = png_gray8.decode_gray8(data)
        st = check_raster(w, h, raster, args.path)
        print(f"png_ok {args.path} {w}x{h} zero_frac={st['zero_fraction']:.4f} "
              f"nonzero={st['min_nonzero']}..{st['max']}")
    elif args.kind == "dmin":
        print(f"dmin_ok {args.path} dmin={parse_dmin(data)}")
    else:
        raise SystemExit(f"unknown kind {args.kind}")
    return 0


# ---------------------------------------------------------------- selftest
def _filter_row(ftype: int, row: bytes, prev: bytes) -> bytes:
    out = bytearray(len(row))
    for x in range(len(row)):
        a = row[x - 1] if x else 0
        b = prev[x]
        c = prev[x - 1] if x else 0
        if ftype == 0:
            pred = 0
        elif ftype == 1:
            pred = a
        elif ftype == 2:
            pred = b
        elif ftype == 3:
            pred = (a + b) >> 1
        else:
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
        out[x] = (row[x] - pred) & 0xFF
    return bytes(out)


def _chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def encode_png(width: int, height: int, raster: bytes, filters: list[int], idat_split: int) -> bytes:
    raw = bytearray()
    prev = bytes(width)
    for y in range(height):
        row = raster[y * width : (y + 1) * width]
        f = filters[y % len(filters)]
        raw.append(f)
        raw += _filter_row(f, row, prev)
        prev = row
    comp = zlib.compress(bytes(raw), 9)
    parts = [comp[i : i + idat_split] for i in range(0, len(comp), idat_split)] or [b""]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (png_gray8.PNG_SIGNATURE + _chunk(b"IHDR", ihdr)
            + b"".join(_chunk(b"IDAT", p) for p in parts) + _chunk(b"IEND", b""))


def cmd_selftest(args) -> int:
    rng = random.Random(20261220)
    cases = 0
    for width, height in [(1, 1), (1, 7), (7, 1), (5, 5), (17, 23), (64, 40)]:
        for kind in ("random", "smooth", "extremes"):
            if kind == "random":
                raster = bytes(rng.randrange(256) for _ in range(width * height))
            elif kind == "smooth":
                raster = bytes(((x * 3 + y * 5) // 2 + rng.randrange(3)) & 0xFF
                               for y in range(height) for x in range(width))
            else:
                raster = bytes(rng.choice((0, 1, 127, 128, 254, 255)) for _ in range(width * height))
            for filters in ([0], [1], [2], [3], [4], [0, 1, 2, 3, 4], [4, 3, 2, 1, 0, 2]):
                png = encode_png(width, height, raster, filters, idat_split=rng.choice((7, 64, 4096)))
                for name, dec in (("build", png_gray8.decode_gray8), ("verify", verify_png.decode)):
                    w, h, out = dec(png)
                    if (w, h, out) != (width, height, raster):
                        raise SystemExit(f"selftest FAIL decoder={name} {width}x{height} {kind} filters={filters}")
                cases += 1
    # negative cases: corrupted CRC, wrong colour type, interlace must all be rejected
    good = encode_png(4, 4, bytes(range(16)), [4], 4096)
    bad_crc = bytearray(good)
    bad_crc[-20] ^= 0xFF
    bad_color = png_gray8.PNG_SIGNATURE + _chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)) + good[33:]
    bad_lace = png_gray8.PNG_SIGNATURE + _chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 0, 0, 0, 1)) + good[33:]
    bad_depth = png_gray8.PNG_SIGNATURE + _chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 16, 0, 0, 0, 0)) + good[33:]
    for label, blob in (("crc", bytes(bad_crc)), ("color", bad_color), ("interlace", bad_lace), ("depth", bad_depth)):
        for name, dec in (("build", png_gray8.decode_gray8), ("verify", verify_png.decode)):
            try:
                dec(blob)
            except ValueError:
                continue
            raise SystemExit(f"selftest FAIL decoder={name} accepted bad {label} PNG")
    print(f"selftest_ok round_trip_cases={cases} decoders=2 filters=0..4 negative_cases=4")
    return 0


# ---------------------------------------------------------------- build
def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    rows = load_resources()
    dmin = {}
    for row in rows:
        if row["file"] == "dmin.txt":
            data = (downloads / local_name(row)).read_bytes()
            if sha256_bytes(data) != row["sha256"]:
                raise SystemExit(f"sha256 mismatch: {local_name(row)}")
            dmin[(row["set"], row["scene"])] = parse_dmin(data)
    if samples_dir.exists():
        for p in samples_dir.iterdir():
            p.unlink()
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    records = []
    total = 0
    for row in rows:
        if not row["file"].endswith(".png"):
            continue
        src = downloads / local_name(row)
        data = src.read_bytes()
        if len(data) != int(row["size_bytes"]) or sha256_bytes(data) != row["sha256"]:
            raise SystemExit(f"size/sha256 mismatch: {src}")
        width, height, raster = png_gray8.decode_gray8(data)
        st = check_raster(width, height, raster, str(src))
        out = samples_dir / sample_name(row)
        tmp = out.with_suffix(".part")
        tmp.write_bytes(raster)
        os.replace(tmp, out)
        total += len(raster)
        records.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(raster),
            "value_count": len(raster),
            "shape": [height, width],
            "axes": ["y", "x"],
            "height": height,
            "width": width,
            "scene_set": int(row["set"]),
            "scene": row["scene"],
            "reference_view": int(row["file"][4]),
            "missing_value_code": 0,
            "zero_count": st["zero_count"],
            "min": st["min"],
            "max": st["max"],
            "min_nonzero": st["min_nonzero"],
            "distinct_values": st["distinct_values"],
            "dmin_offset_px": dmin[(row["set"], row["scene"])],
            "sample_sha256": sha256_bytes(raster),
            "source_url": row["url"],
            "source_sha256": row["sha256"],
        })
        print(f"sample {sample_name(row)} {width}x{height} zero_frac={st['zero_fraction']:.4f} "
              f"nonzero={st['min_nonzero']}..{st['max']} distinct={st['distinct_values']}")
    if len(records) != EXPECTED_SAMPLES:
        raise SystemExit(f"expected {EXPECTED_SAMPLES} samples, built {len(records)}")
    tmp_index = index_path.with_suffix(".jsonl.part")
    with tmp_index.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    os.replace(tmp_index, index_path)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(records),
        "total_size_bytes": total,
        "value_count": total,
        "zero_count": sum(r["zero_count"] for r in records),
        "dmin_offset_px": {f"scenes{k[0]}/{k[1]}": v for k, v in sorted(dmin.items())},
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok samples={len(records)} total_bytes={total}")
    return 0


# ---------------------------------------------------------------- verify
def cmd_verify(args) -> int:
    import tomllib

    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = [r for r in load_resources() if r["file"].endswith(".png")]
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != EXPECTED_SAMPLES or len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"index rows {len(index)} / pinned PNGs {len(rows)} != {EXPECTED_SAMPLES}")
    by_path = {rec["sample_path"]: rec for rec in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")
    on_disk = sorted(p.name for p in samples_dir.iterdir())
    expected_names = sorted(sample_name(r) for r in rows)
    if on_disk != expected_names:
        raise SystemExit(f"sample directory contents differ from pinned list: {set(on_disk) ^ set(expected_names)}")
    total = 0
    digests = set()
    global_zero = 0
    for row in rows:
        src = downloads / local_name(row)
        data = src.read_bytes()
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise SystemExit(f"source sha256 mismatch: {src}")
        width, height, raster = verify_png.decode(data)
        st = check_raster(width, height, raster, str(src))
        out = samples_dir / sample_name(row)
        rel = str(out.relative_to(data_root))
        rec = by_path.get(rel)
        if rec is None:
            raise SystemExit(f"missing index row for {rel}")
        stored = out.read_bytes()
        if stored != raster:
            raise SystemExit(f"stored sample differs from independent re-decode: {rel}")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(raster), "value_count": len(raster),
            "width": width, "height": height, "shape": [height, width],
            "zero_count": st["zero_count"], "min": st["min"], "max": st["max"],
            "min_nonzero": st["min_nonzero"], "distinct_values": st["distinct_values"],
            "missing_value_code": 0, "source_sha256": row["sha256"],
            "sample_sha256": hashlib.sha256(raster).hexdigest(),
        }
        for key, value in expect.items():
            if rec.get(key) != value:
                raise SystemExit(f"index field {key} mismatch for {rel}: {rec.get(key)!r} != {value!r}")
        if rec["sample_sha256"] in digests:
            raise SystemExit(f"duplicate sample content: {rel}")
        digests.add(rec["sample_sha256"])
        total += len(raster)
        global_zero += st["zero_count"]
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(primaries) != 1 or primaries[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series")
    s = primaries[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest counts {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total}")
    gz = global_zero / total
    if not 0.0 < gz < 0.10:
        raise SystemExit(f"implausible global zero fraction {gz:.4f}")
    print(f"verify_ok samples={len(index)} total_bytes={total} global_zero_fraction={gz:.4f}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate-file")
    v.add_argument("path")
    v.add_argument("kind", choices=["png", "dmin"])
    sub.add_parser("selftest")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"validate-file": cmd_validate_file, "selftest": cmd_selftest,
            "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
