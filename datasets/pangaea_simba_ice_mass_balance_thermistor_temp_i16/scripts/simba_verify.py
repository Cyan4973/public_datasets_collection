#!/usr/bin/env python3
"""Independent verification of the SIMBA int16 thermistor-profile samples.

Usage: simba_verify.py DATA_ROOT RECIPE_DIR

Re-derives every sample from the downloaded textfiles with separate code
(exact decimal arithmetic via fractions.Fraction instead of float rounding)
under the same declared policy:
  * thermistor columns = header 'T tech [°C] (Thermistor k)', dropped only if
    empty in every row; rows dropped only if every kept thermistor cell is empty
    or if the row's code list equals the previous kept row's (stale repeat);
    the off-lattice criterion counts all non-empty rows (before that drop);
  * code = nearest integer of 16*v; on-lattice iff |16*v - code| <= 85/1000;
  * empty and off-lattice cells -> -32768; the native 0x8000 word
    (-2048.0 degC) has the same code; codes must lie in [-32768, 32767];
    off-lattice cells <= 0.1% per included dataset, > 0.1% for every
    dataset listed in excluded.tsv (those are skipped).
Then requires byte equality with the built sample, checks every index field,
the manifest sample_count / total_size_bytes, that no sample has two
consecutive byte-identical profile rows, the pinned dataset set and the
download ledger, and rejects constant, near-constant or duplicated samples and
a dominant fill value.
"""
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib
from fractions import Fraction

DATASET_ID = "pangaea_simba_ice_mass_balance_thermistor_temp_i16"
SERIES_ID = "simba_thermistor_temp_code_i16"
MISSING = -32768
TOL = Fraction(85, 1000)
PREFIX = "T tech [°C] (Thermistor "

errors = []


def err(msg):
    errors.append(msg)
    print("ERROR: " + msg)


def nearest(q):
    # round-half-up on an exact rational; ties cannot pass the tolerance anyway
    return (q + Fraction(1, 2)).__floor__()


def derive(path):
    text = open(path, encoding="utf-8", newline="").read()
    head, sep, body = text.partition("\n*/\n")
    if not sep:
        raise ValueError("no metadata terminator")
    lines = body.splitlines()
    header = lines[0].split("\t")
    tidx = [i for i, h in enumerate(header)
            if h.startswith(PREFIX) and h.endswith(")") and h[len(PREFIX):-1].isdigit()]
    table = [ln.split("\t") for ln in lines[1:]]
    cols = [i for i in tidx if any(rec[i] for rec in table)]
    vals = []
    off = 0
    native_min = 0
    empty = 0
    cells = 0
    rows = 0
    stale = 0
    chk_off = 0
    chk_cells = 0
    last = None
    for rec in table:
        cells_row = [rec[i] for i in cols]
        if not any(cells_row):
            continue
        codes = []
        e = o = n = 0
        for s in cells_row:
            if not s:
                codes.append(MISSING)
                e += 1
                continue
            q = Fraction(s) * 16
            c = nearest(q)
            if abs(q - c) > TOL:
                codes.append(MISSING)
                o += 1
                continue
            if not -32768 <= c <= 32767:
                raise ValueError(f"code {c} out of range for {s!r}")
            if c == MISSING:
                n += 1
            codes.append(c)
        chk_off += o
        chk_cells += len(codes)
        if last is not None and codes == last:
            stale += 1
            continue
        last = codes
        rows += 1
        cells += len(codes)
        empty += e
        off += o
        native_min += n
        vals.extend(codes)
    return vals, rows, len(cols), off, cells, empty, native_min, stale, chk_off, chk_cells


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID}:
        err(f"manifest series {sorted(series)}")
    pins = []
    with open(os.path.join(recipe_dir, "datasets.tsv"), encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            if i:
                pid, buoy, _dp, _sz = line.rstrip("\n").split("\t")
                pins.append((pid, buoy))
    excluded = {}
    with open(os.path.join(recipe_dir, "excluded.tsv"), encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            if i:
                pid, buoy, _reason = line.rstrip("\n").split("\t")
                excluded[pid] = buoy
    if not set(excluded.items()) <= set(pins):
        err("excluded.tsv lists datasets that are not pinned")
    all_pins = pins
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    ledger = {}
    with open(os.path.join(dl, "sha256.tsv"), encoding="utf-8") as fh:
        for i, line in enumerate(fh):
            if i:
                pid, buoy, rel, size, sha = line.rstrip("\n").split("\t")
                ledger[pid] = (buoy, rel, int(size), sha)
    if set(ledger) != {p for p, _ in all_pins}:
        err("download ledger does not match datasets.tsv")
    # excluded datasets: independently confirm they fail the lattice rule
    for pid, buoy in all_pins:
        if pid not in excluded:
            continue
        _, rel, size, sha = ledger[pid]
        src = os.path.join(dl, rel)
        raw = open(src, "rb").read()
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != sha:
            err(f"{src}: size/sha256 differ from ledger")
            continue
        _v, _r, _c, _o, _cl, _e, _n, _s, off, cells = derive(src)
        if off * 1000 <= cells:
            err(f"PANGAEA.{pid}: excluded but only {off} off-lattice cells of {cells}")
        else:
            print(f"PANGAEA.{pid} {buoy}: excluded, {off}/{cells} off-lattice confirmed")
    pins = [(p, b) for p, b in all_pins if p not in excluded]
    index = [json.loads(l) for l in open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8")]
    by_doi = {r.get("source_doi"): r for r in index}
    if len(index) != len(pins) or len(by_doi) != len(pins):
        err(f"index has {len(index)} rows for {len(pins)} pinned datasets")
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = set(os.listdir(sdir))
    expected_names = set()
    total_bytes = 0
    total_vals = 0
    total_stale = 0
    global_counts = collections.Counter()
    seen_sha = {}
    for pid, buoy in pins:
        name = f"{buoy}_PANGAEA.{pid}.bin"
        expected_names.add(name)
        r = by_doi.get(f"10.1594/PANGAEA.{pid}")
        if r is None:
            err(f"no index row for PANGAEA.{pid}")
            continue
        _, rel, size, sha = ledger[pid]
        src = os.path.join(dl, rel)
        raw = open(src, "rb").read()
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != sha:
            err(f"{src}: size/sha256 differ from ledger")
            continue
        try:
            vals, rows, ncols, off, cells, empty, native_min, stale, chk_off, chk_cells = derive(src)
        except Exception as exc:  # noqa: BLE001
            err(f"PANGAEA.{pid}: {exc}")
            continue
        if chk_off * 1000 > chk_cells:
            err(f"PANGAEA.{pid}: {chk_off} off-lattice cells of {chk_cells} but not in excluded.tsv")
            continue
        expect = struct.pack(f"<{len(vals)}h", *vals)
        spath = os.path.join(data_root, r["sample_path"])
        got = open(spath, "rb").read() if os.path.exists(spath) else b""
        if got != expect:
            err(f"{name}: bytes differ from independent re-derivation")
            continue
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(expect),
            "value_count": len(vals), "sample_shape": [rows, ncols],
            "rows": rows, "thermistor_count": ncols, "off_lattice_cells_masked": off,
            "missing_cells": empty, "native_minus2048_cells": native_min, "buoy": buoy,
            "rows_dropped_stale_repeat": stale, "lattice_check_cells": chk_cells,
            "lattice_check_off_lattice_cells": chk_off,
            "missing_sentinel": MISSING, "source_sha256": sha,
            "sha256": hashlib.sha256(expect).hexdigest(),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                err(f"{name}: index {k}={r.get(k)!r}, expected {v!r}")
        if vals.count(MISSING) != empty + off + native_min:
            err(f"{name}: sentinel count mismatch")
        rowlen = 2 * ncols
        if any(got[i - rowlen:i] == got[i:i + rowlen] for i in range(rowlen, len(got), rowlen)):
            err(f"{name}: two consecutive byte-identical profile rows")
        valid = [v for v in vals if v != MISSING]
        cnt = collections.Counter(valid)
        if len(valid) < 1000:
            err(f"{name}: only {len(valid)} valid values")
        if len(cnt) < 20:
            err(f"{name}: degenerate ({len(cnt)} distinct codes)")
        if valid and cnt.most_common(1)[0][1] > 0.8 * len(vals):
            err(f"{name}: one code fills > 80% of the sample")
        if len(valid) < 0.5 * len(vals):
            err(f"{name}: more than half of the cells are missing")
        if valid and (r.get("min_code") != min(valid) or r.get("max_code") != max(valid)):
            err(f"{name}: index min/max mismatch")
        h = checks["sha256"]
        if h in seen_sha:
            err(f"{name}: duplicate of {seen_sha[h]}")
        seen_sha[h] = name
        global_counts.update(vals)
        total_bytes += len(expect)
        total_vals += len(vals)
        total_stale += stale
    if on_disk != expected_names:
        err(f"sample directory mismatch: extra={sorted(on_disk - expected_names)[:5]} "
            f"missing={sorted(expected_names - on_disk)[:5]}")
    print(f"stale repeated profile rows dropped: {total_stale}")
    if total_vals:
        top, n = global_counts.most_common(1)[0]
        print(f"most common value {top}: {n / total_vals:.2%}; missing sentinel: "
              f"{global_counts[MISSING] / total_vals:.3%}; distinct codes: {len(global_counts)}")
        if n > 0.8 * total_vals:
            err("one value fills > 80% of the series")
    s = series.get(SERIES_ID, {})
    bstats = json.load(open(os.path.join(data_root, "filtered", DATASET_ID, "build_stats.json"), encoding="utf-8"))
    if bstats.get("rows_dropped_stale_repeat") != total_stale:
        err(f"build_stats rows_dropped_stale_repeat {bstats.get('rows_dropped_stale_repeat')} != {total_stale}")
    if s.get("sample_count") != len(pins) or s.get("total_size_bytes") != total_bytes:
        err(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
            f"!= realized {len(pins)}/{total_bytes}")
    print(f"verified samples={len(seen_sha)} values={total_vals} bytes={total_bytes}")
    if errors:
        print(f"FAILED with {len(errors)} error(s)")
        sys.exit(1)
    print("verify ok")


if __name__ == "__main__":
    main()
