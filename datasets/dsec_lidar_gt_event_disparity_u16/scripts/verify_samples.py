#!/usr/bin/env python3
"""Independently re-derive every DSEC disparity sample from the downloaded PNG
member and check the index, manifest, and degeneracy rules."""
from __future__ import annotations

import csv
import json
import os
import sys
import tomllib
import zlib
from array import array
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dsec_zip  # noqa: E402

DATASET_ID = "dsec_lidar_gt_event_disparity_u16"
SERIES_ID = "dsec_event_disparity_u16"
NATURAL_RECORD_KIND = "dsec_lidar_gt_left_event_frame_disparity_map"
N_VALUES = 640 * 480


def check(args):
    png_path, sample_path, crc = args
    data = Path(png_path).read_bytes()
    if (zlib.crc32(data) & 0xFFFFFFFF) != int(crc, 16):
        return ("crc", png_path)
    dsec_zip.check_png_header(data)
    _w, _h, vals = dsec_zip.decode_png_gray16(data)
    stored = array("H")
    stored.frombytes(Path(sample_path).read_bytes())
    if sys.byteorder == "big":
        stored.byteswap()
    if stored != vals:
        return ("mismatch", sample_path)
    nz = [v for v in stored if v]
    return ("ok", min(stored), max(stored), len(nz), sum(1 for v in nz if v >= 256))


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main():
    recipe_dir = Path(sys.argv[1])
    data_root = Path(os.environ["DATA_ROOT"])
    download_dir = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))

    members = []
    with (recipe_dir / "members.tsv").open(encoding="utf-8") as fh:
        for r in csv.reader(fh, delimiter="\t"):
            if r and not r[0].startswith("#"):
                members.append((r[0], r[1], r[9]))
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(members) or len(rows) != 656:
        fail(f"index rows {len(rows)} != pinned members {len(members)} (expected 656)")

    seqs = {}
    seen = set()
    jobs = []
    for row, (seq, member, crc) in zip(rows, members):
        expect_path = f"samples/{DATASET_ID}/{SERIES_ID}/{seq}__{Path(member).stem}.bin"
        if row.get("sample_path") != expect_path:
            fail(f"index order/path mismatch: {row.get('sample_path')} != {expect_path}")
        if expect_path in seen:
            fail(f"duplicate sample {expect_path}")
        seen.add(expect_path)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "value_count": N_VALUES, "sample_size_bytes": 2 * N_VALUES,
                "sample_shape": [480, 640], "natural_record_kind": NATURAL_RECORD_KIND}
        for k, v in want.items():
            if row.get(k) != v:
                fail(f"{expect_path}: field {k}={row.get(k)!r} != {v!r}")
        p = data_root / expect_path
        if not p.is_file() or p.stat().st_size != 2 * N_VALUES:
            fail(f"missing or wrong-sized sample {p}")
        seqs[seq] = seqs.get(seq, 0) + 1
        jobs.append((str(download_dir / seq / member), str(p), crc))

    if len(seqs) != 41 or set(seqs.values()) != {16}:
        fail(f"expected 41 sequences x 16 maps, got {len(seqs)} sequences {sorted(set(seqs.values()))}")

    with Pool(min(16, os.cpu_count() or 1)) as pool:
        results = pool.map(check, jobs, chunksize=4)

    tot_valid = tot_ge = 0
    low_valid = 0
    for row, res in zip(rows, results):
        if res[0] != "ok":
            fail(f"{res[0]}: {res[1]}")
        _, vmin, vmax, nvalid, nge = res
        if vmin == vmax:
            fail(f"constant map {row['sample_path']}")
        if row["min"] != vmin or row["max"] != vmax or row["valid_pixel_count"] != nvalid:
            fail(f"index min/max/valid mismatch for {row['sample_path']}")
        if nvalid < 0.01 * N_VALUES:
            low_valid += 1
        tot_valid += nvalid
        tot_ge += nge

    total_vals = N_VALUES * len(rows)
    valid_frac = tot_valid / total_vals
    ge_frac = tot_ge / tot_valid if tot_valid else 0.0
    if not 0.02 <= valid_frac <= 0.95:
        fail(f"implausible aggregate valid fraction {valid_frac:.4f}")
    if ge_frac < 0.95:
        fail(f"only {ge_frac:.4f} of valid codes are >= 256 (disparity >= 1 px); width honesty check")
    if low_valid > len(rows) // 10:
        fail(f"{low_valid} maps have < 1% valid pixels")

    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    total_bytes = 2 * total_vals
    if stats.get("samples") != len(rows) or stats.get("primary_bytes") != total_bytes \
            or stats.get("valid_pixels") != tot_valid:
        fail("ingest_stats.json disagrees with re-derived output")

    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one series " + SERIES_ID)
    s = series[0]
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
             f"!= realized {len(rows)}/{total_bytes}")

    print(f"verified samples={len(rows)} sequences={len(seqs)} primary_bytes={total_bytes} "
          f"valid_fraction={valid_frac:.6f} zero_fill={1 - valid_frac:.6f} "
          f"valid_codes_ge_256={ge_frac:.6f} maps_below_1pct_valid={low_valid}")


if __name__ == "__main__":
    main()
