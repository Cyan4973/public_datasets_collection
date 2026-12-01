"""Independently re-derive and check every sample of the HVCM CCL recipe.

This deliberately does not reuse hvcm_npy's array-based de-interleave: it
re-parses the NPY header with a regex, unpacks each pulse with struct, slices
each channel from the unpacked tuple and re-packs it, then requires byte
equality with the emitted sample.  The same missing-value policy as build.py
is re-implemented here (whole-pulse duplicates dropped; pulses whose MOD-V
peak is below 1000 dropped as idle; NaN/Inf, constant or < 16-distinct-value
pulse-channel records excluded; >2% exclusions per channel fatal).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "mendeley_sns_hvcm_ccl_pulse_waveforms_f32"
FILE_BYTES = 518_364_128
SHA256 = "80a142040755d88fe4bc35a4be0e9b6ac74c5694544af6fa4ae333a9455c579d"
SHAPE = (2057, 4500, 14)
MAX_EXCLUDED_FRACTION = 0.02
LOW_DIVERSITY_DISTINCT = 16
IDLE_MOD_V_PEAK = 1000.0
MOD_V_INDEX = 9
SERIES = [
    "a_plus_igbt_i_f32", "a_plus_star_igbt_i_f32", "b_plus_igbt_i_f32", "b_plus_star_igbt_i_f32",
    "c_plus_igbt_i_f32", "c_plus_star_igbt_i_f32", "a_flux_f32", "b_flux_f32", "c_flux_f32",
    "mod_v_f32", "mod_i_f32", "cb_i_f32", "cb_v_f32", "dv_dt_f32",
]
LABELS = ['A+IGBT-I', 'A+*IGBT-I', 'B+IGBT-I', 'B+*IGBT-I', 'C+IGBT-I', 'C+*IGBT-I', 'A-FLUX',
          'B-FLUX', 'C-FLUX', 'MOD-V', 'MOD-I', 'CB-I', 'CB-V', 'DV/DT']


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--recipe-dir", required=True)
    args = parser.parse_args()
    root = Path(args.data_root)
    recipe = Path(args.recipe_dir)
    npy = root / "downloads" / DATASET_ID / "CCL.npy"

    # ---------------------------------------------------------------- source identity
    if not npy.is_file() or npy.stat().st_size != FILE_BYTES:
        fail(f"missing or wrong-sized {npy}")
    digest = hashlib.sha256()
    with npy.open("rb") as handle:
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
    if digest.hexdigest() != SHA256:
        fail(f"CCL.npy sha256 {digest.hexdigest()} != {SHA256}")
    with npy.open("rb") as handle:
        prefix = handle.read(1024)
    if prefix[:8] != b"\x93NUMPY\x01\x00":
        fail("not an NPY v1.0 file")
    hlen = int.from_bytes(prefix[8:10], "little")
    offset = 10 + hlen
    text = prefix[10:offset].decode("latin-1")
    m = re.fullmatch(r"\{'descr': '([^']+)', 'fortran_order': (True|False), 'shape': \((\d+), (\d+), (\d+)\), \} *\n", text)
    if not m:
        fail(f"unexpected NPY header text {text!r}")
    if m.group(1) != "<f4" or m.group(2) != "False" or tuple(int(x) for x in m.group(3, 4, 5)) != SHAPE:
        fail(f"header fields changed: {m.groups()}")
    n_pulses, n_times, n_ch = SHAPE
    block_bytes = n_times * n_ch * 4
    if offset + n_pulses * block_bytes != FILE_BYTES:
        fail("data offset + payload != file size")
    print(f"source ok sha256={SHA256} data_offset={offset} shape={SHAPE}")

    # --------------------------------------------------------------------- index
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = {}
    for line_no, line in enumerate(index_path.read_text(encoding="utf-8").splitlines(), 1):
        row = json.loads(line)
        key = (row["series_id"], int(row["pulse_index"]))
        if key in rows:
            fail(f"duplicate index row {key}")
        rows[key] = row
        for field, value in (("dataset_id", DATASET_ID), ("numeric_kind", "float"), ("bit_width", 32),
                             ("float_format", "ieee754"), ("endianness", "little"), ("element_size_bytes", 4),
                             ("value_count", n_times), ("sample_size_bytes", n_times * 4)):
            if row.get(field) != value:
                fail(f"index line {line_no}: {field}={row.get(field)!r} != {value!r}")
        expected_path = f"samples/{DATASET_ID}/{row['series_id']}/pulse_{int(row['pulse_index']):04d}.bin"
        if row["sample_path"] != expected_path:
            fail(f"index line {line_no}: sample_path {row['sample_path']!r}")

    # ---------------------------------------------------------- re-derive samples
    expected_keys = set()
    seen_blocks = set()
    duplicates = 0
    idle = 0
    excluded = {sid: 0 for sid in SERIES}
    per_series = {sid: {"samples": 0, "bytes": 0, "hashes": set(), "low_div": 0, "min": math.inf, "max": -math.inf}
                  for sid in SERIES}
    fmt_block = "<%df" % (n_times * n_ch)
    fmt_chan = "<%df" % n_times
    with npy.open("rb") as handle:
        handle.seek(offset)
        for pulse in range(n_pulses):
            block = handle.read(block_bytes)
            if len(block) != block_bytes:
                fail(f"short pulse block {pulse}")
            bh = hashlib.sha256(block).digest()
            if bh in seen_blocks:
                duplicates += 1
                continue
            seen_blocks.add(bh)
            values = struct.unpack(fmt_block, block)
            if max(values[MOD_V_INDEX::n_ch]) < IDLE_MOD_V_PEAK:
                idle += 1
                if any(k[1] == pulse for k in rows):
                    fail(f"idle pulse {pulse} has index rows")
                continue
            for c, sid in enumerate(SERIES):
                chan = values[c::n_ch]
                if any(not math.isfinite(v) for v in chan) or len(set(chan)) < LOW_DIVERSITY_DISTINCT:
                    excluded[sid] += 1
                    if (sid, pulse) in rows:
                        fail(f"{sid} pulse {pulse} should have been excluded")
                    continue
                key = (sid, pulse)
                expected_keys.add(key)
                row = rows.get(key)
                if row is None:
                    fail(f"missing index row for {key}")
                if row["source_channel_index"] != c or row["source_channel_label"] != LABELS[c]:
                    fail(f"{key}: channel metadata mismatch")
                payload = struct.pack(fmt_chan, *chan)
                sample = root / row["sample_path"]
                if sample.read_bytes() != payload:
                    fail(f"{key}: sample bytes differ from source channel slice")
                ph = hashlib.sha256(payload).hexdigest()
                if row["sha256"] != ph:
                    fail(f"{key}: sha256 mismatch")
                lo, hi = min(chan), max(chan)
                if row["min"] != lo or row["max"] != hi:
                    fail(f"{key}: min/max {row['min']}/{row['max']} != stored float32 {lo}/{hi}")
                st = per_series[sid]
                st["samples"] += 1
                st["bytes"] += len(payload)
                st["hashes"].add(ph)
                st["min"] = min(st["min"], lo)
                st["max"] = max(st["max"], hi)
                if len(set(chan)) < LOW_DIVERSITY_DISTINCT:
                    st["low_div"] += 1
        if handle.read(1):
            fail("trailing bytes after tensor")
    if set(rows) != expected_keys:
        fail(f"index has {len(set(rows) - expected_keys)} unexpected rows")
    kept_pulses = n_pulses - duplicates - idle
    for sid in SERIES:
        if excluded[sid] > MAX_EXCLUDED_FRACTION * kept_pulses:
            fail(f"{sid}: {excluded[sid]} excluded records > {MAX_EXCLUDED_FRACTION:.0%}")

    # stray files
    samples_root = root / "samples" / DATASET_ID
    on_disk = {p.relative_to(root).as_posix() for p in samples_root.rglob("*") if p.is_file()}
    indexed = {row["sample_path"] for row in rows.values()}
    if on_disk != indexed:
        fail(f"{len(on_disk - indexed)} stray sample files, {len(indexed - on_disk)} missing")

    # ---------------------------------------------------- degeneracy and manifest
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    declared = {s["id"]: s for s in manifest["series"]}
    if set(declared) != set(SERIES):
        fail(f"manifest series {sorted(declared)} != expected")
    primary_values = primary_bytes = 0
    for sid in SERIES:
        st = per_series[sid]
        if st["samples"] < 2 or len(st["hashes"]) < 2 or not st["min"] < st["max"]:
            fail(f"{sid}: degenerate series")
        if st["low_div"] > MAX_EXCLUDED_FRACTION * st["samples"]:
            fail(f"{sid}: {st['low_div']} samples with < {LOW_DIVERSITY_DISTINCT} distinct values")
        s = declared[sid]
        if s.get("role") != "primary" or s.get("numeric_kind") != "float" or s.get("bit_width") != 32:
            fail(f"{sid}: manifest role/kind/width")
        if s.get("sample_count") != st["samples"] or s.get("total_size_bytes") != st["bytes"]:
            fail(f"{sid}: manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
                 f"!= realized {st['samples']}/{st['bytes']}")
        primary_values += st["samples"] * n_times
        primary_bytes += st["bytes"]
        print(f"series {sid} samples={st['samples']} bytes={st['bytes']} unique={len(st['hashes'])} "
              f"min={st['min']} max={st['max']} excluded={excluded[sid]} low_diversity={st['low_div']}")
    if primary_values < 10_000 and primary_bytes < 100_000:
        fail("below aggregate floor")
    if primary_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB cap")
    print(f"verify ok samples={len(rows)} primary_values={primary_values} primary_bytes={primary_bytes} "
          f"median_values={n_times} whole_pulse_duplicates={duplicates} idle_pulses={idle} "
          f"excluded_records={sum(excluded.values())}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
