#!/usr/bin/env python3
"""Verify: independently re-derive every sample and check index and manifest.

* manifest: exactly one primary series (uint8, little), sample_count /
  total_size_bytes equal the realized output;
* index: one row per pinned tile with the required fields, uint8 / little /
  element size 1, value_count == sample_size_bytes == file size; sample paths
  inside the series directory; no stray files;
* each tile is decoded again from the local download with
  tools/laz/laszip.decode_points (whole-file path, not the chunk iterator the
  build uses); records are unpacked with struct.iter_unpack (not the slice /
  translate / compress path of the build); same policy: records with the
  classification synthetic bit 0x20 are dropped, every other record's User
  Data byte is kept in file order. The result must equal the sample byte for
  byte;
* the decoded return-number histogram (returns 1..5, all records) must equal
  the LAS header's legacy points-by-return, and the decoded record count the
  header point count;
* per-sample sha256 / min / max / histogram / distinct / top value equal the
  index;
* degeneracy and regime screens (same thresholds as the build): >= 40
  distinct values, no value covering >= 80 %, >= 25 % of values <= 10;
  family: 8 tiles per stratum year 2022/2023/2024, >= 150 distinct values
  overall, 255 (saturation) present, family median <= 10.
"""
import argparse
import hashlib
import json
import multiprocessing
import os
import struct
import sys
import tomllib

DATASET_ID = "geobasis_nrw_3dm_als_fullwave_echo_pulse_width_u8"
SERIES_ID = "nrw_3dm_echo_pulse_width_u8"
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]
MIN_DISTINCT = 40
MAX_TOP_SHARE = 0.80
MIN_LOW_SHARE = 0.25
PER_YEAR = 8
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LAZ_DIR = None


def _init(laz_dir):
    global LAZ_DIR
    LAZ_DIR = laz_dir


def check_tile(job):
    sys.path.insert(0, LAZ_DIR)
    import laszip

    laz_path, sample_path, pinned_count, pinned_pbr = job
    hdr, recs = laszip.decode_points(laz_path)
    if hdr["point_format"] != 1 or hdr["point_record_length"] != 28:
        return f"{laz_path}: unexpected point layout"
    n = hdr["point_count"]
    if n != pinned_count or len(recs) < n * 28:
        return f"{laz_path}: header/decoded count {n}/{len(recs) // 28} vs pinned {pinned_count}"
    kept = bytearray()
    rn_hist = [0] * 8
    synthetic = 0
    for ret_byte, cls, ud in struct.iter_unpack("<14xBBxB10x", memoryview(recs)[: n * 28]):
        rn_hist[ret_byte & 7] += 1
        if cls & 0x20:
            synthetic += 1
        else:
            kept.append(ud)
    del recs
    if rn_hist[1:6] != list(hdr["legacy_points_by_return"]) or rn_hist[1:6] != pinned_pbr:
        return f"{laz_path}: return histogram {rn_hist[1:6]} != header {hdr['legacy_points_by_return']}"
    if len(kept) + synthetic != n:
        return f"{laz_path}: kept+synthetic != count"
    with open(sample_path, "rb") as fh:
        stored = fh.read()
    if stored != bytes(kept):
        return f"{sample_path}: bytes differ from the re-decoded pulse widths"
    hist = [0] * 256
    for v in kept:
        hist[v] += 1
    return {"sha256": hashlib.sha256(kept).hexdigest(), "hist": hist, "synthetic": synthetic}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--laz-dir", required=True)
    ap.add_argument("--jobs", type=int, default=0)
    a = ap.parse_args()
    sys.path.insert(0, SCRIPT_DIR)
    import nrw_tiles

    root = a.data_root
    errors = []
    man = tomllib.load(open(a.manifest, "rb"))
    primaries = [s for s in man["series"] if s.get("role") == "primary"]
    if len(primaries) != 1 or primaries[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    ser = primaries[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("uint", 8, "little"):
        errors.append("manifest series type is not uint8 little-endian")
    tiles = nrw_tiles.load_sources(nrw_tiles.Path(a.sources))
    years = {}
    for t in tiles:
        years[t["year"]] = years.get(t["year"], 0) + 1
    if years != {y: PER_YEAR for y in nrw_tiles.YEARS}:
        errors.append(f"pinned tiles per year {years} != {PER_YEAR} per {nrw_tiles.YEARS}")
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    if len(rows) != len(tiles):
        errors.append(f"index rows {len(rows)} != pinned tiles {len(tiles)}")
    by_tile = {r.get("source_tile"): r for r in rows}
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    expected_files = set()
    jobs = []
    total_bytes = 0
    for t in tiles:
        tile = t["tile"]
        r = by_tile.get(tile)
        if r is None:
            errors.append(f"no index row for {tile}")
            continue
        for k in REQUIRED:
            if k not in r:
                errors.append(f"{tile}: index row lacks {k}")
        if (r.get("dataset_id"), r.get("series_id"), r.get("numeric_kind"), r.get("bit_width"),
                r.get("endianness"), r.get("element_size_bytes")) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            errors.append(f"{tile}: index type fields wrong")
        sp = os.path.join(root, r["sample_path"])
        if os.path.dirname(os.path.abspath(sp)) != os.path.abspath(sdir):
            errors.append(f"{tile}: sample path outside the series directory")
        expected_files.add(os.path.basename(sp))
        size = os.path.getsize(sp) if os.path.isfile(sp) else -1
        total_bytes += max(size, 0)
        if size != r.get("value_count") or size != r.get("sample_size_bytes"):
            errors.append(f"{tile}: sample size {size} vs index {r.get('value_count')}")
        if size + r.get("synthetic_dropped", -1) != t["point_count"]:
            errors.append(f"{tile}: sample size + synthetic_dropped != header point count {t['point_count']}")
        laz = os.path.join(root, "downloads", DATASET_ID, "laz", t["file_name"])
        jobs.append((tile, (laz, sp, t["point_count"], t["points_by_return"])))
    stray = set(os.listdir(sdir)) - expected_files if os.path.isdir(sdir) else set()
    if stray:
        errors.append(f"stray files in series directory: {sorted(stray)[:5]}")
    if ser.get("sample_count") != len(rows):
        errors.append(f"manifest sample_count {ser.get('sample_count')} != realized {len(rows)}")
    if ser.get("total_size_bytes") != total_bytes:
        errors.append(f"manifest total_size_bytes {ser.get('total_size_bytes')} != realized {total_bytes}")
    if errors:
        raise SystemExit("verify failed before decode:\n" + "\n".join(errors))
    n_jobs = a.jobs or min(len(jobs), max(1, (os.cpu_count() or 2) // 2))
    family = [0] * 256
    total = 0
    with multiprocessing.Pool(n_jobs, initializer=_init, initargs=(a.laz_dir,)) as pool:
        for (tile, _job), res in zip(jobs, pool.imap(check_tile, [j for _, j in jobs])):
            if isinstance(res, str):
                errors.append(res)
                continue
            r = by_tile[tile]
            hist = res["hist"]
            n = sum(hist)
            total += n
            for v in range(256):
                family[v] += hist[v]
            present = [v for v in range(256) if hist[v]]
            top = max(hist)
            if res["sha256"] != r.get("sha256"):
                errors.append(f"{tile}: sha256 differs from index")
            if present[0] != r.get("min_value") or present[-1] != r.get("max_value"):
                errors.append(f"{tile}: min/max differ from index")
            if hist != r.get("histogram"):
                errors.append(f"{tile}: histogram differs from index")
            if len(present) != r.get("distinct_values") or hist.index(top) != r.get("top_value"):
                errors.append(f"{tile}: distinct/top value differ from index")
            if res["synthetic"] != r.get("synthetic_dropped"):
                errors.append(f"{tile}: synthetic count differs from index")
            if len(present) < MIN_DISTINCT:
                errors.append(f"{tile}: only {len(present)} distinct values")
            if top >= MAX_TOP_SHARE * n:
                errors.append(f"{tile}: value {hist.index(top)} covers {top / n:.3f}")
            if sum(hist[:11]) < MIN_LOW_SHARE * n:
                errors.append(f"{tile}: only {sum(hist[:11]) / n:.3f} of values <= 10")
            print(f"ok {tile} values={n} distinct={len(present)} max={present[-1]} top={hist.index(top)}@{top / n:.3f}",
                  flush=True)
    if total:
        distinct = sum(1 for c in family if c)
        acc, median = 0, None
        for v, c in enumerate(family):
            acc += c
            if acc * 2 >= total:
                median = v
                break
        if distinct < 150:
            errors.append(f"family has only {distinct} distinct values")
        if not family[255]:
            errors.append("family never reaches the 255 saturation code")
        if median is None or median > 10:
            errors.append(f"family median {median} > 10")
        print(f"family values={total} distinct={distinct} median={median} share255={family[255] / total:.6f}")
    if errors:
        raise SystemExit("verify FAILED:\n" + "\n".join(errors))
    print(f"verify=ok samples={len(rows)} values={total} bytes={total_bytes}")


if __name__ == "__main__":
    main()
