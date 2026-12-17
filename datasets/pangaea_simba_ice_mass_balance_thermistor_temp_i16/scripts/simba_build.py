#!/usr/bin/env python3
"""Build int16 1/16 degC thermistor-chain profile samples from PANGAEA SIMBA textfiles.

Usage: simba_build.py build DATA_ROOT RECIPE_DIR
       simba_build.py selftest

Per pinned dataset (datasets.tsv order, one sample per dataset = one buoy
deployment):
  * columns: every 'T tech [°C] (Thermistor k)' column, in header order;
    thermistor columns that are empty in every row are dropped (recorded);
  * rows: data rows in source order; rows whose thermistor cells are all empty
    are dropped (recorded); a row whose emitted int16 code vector is identical
    to the immediately preceding kept row is dropped as stale frozen-chain
    telemetry (a failed chain keeps retransmitting its last profile while GPS
    updates), counted as rows_dropped_stale_repeat. The off-lattice
    exclusion criterion is evaluated before this drop (all non-empty rows);
  * cell -> int16 code: c = round(v * 16) (v parsed as float). The cell is
    on the DS28EA00 0.0625 degC lattice when |v*16 - c| <= 0.085; the
    tolerance admits values PANGAEA prints rounded half-even to 2 or 3
    decimals (max error 0.005 degC = 0.08 code units), which cannot confuse
    two lattice points 1 code apart;
  * empty cells and off-lattice cells -> MISSING = -32768 (INT16_MIN). The
    sensor's own 0x8000 word (-2048.0 degC, a native "no valid reading" error
    word present in a few datasets) has the same code and is written as-is, so
    -32768 means "no valid reading" (empty | off-lattice | native 0x8000);
    the three cases are counted separately. A code outside [-32768, 32767] is
    fatal; > 0.1% off-lattice cells in a dataset not listed in excluded.tsv is
    fatal, and every dataset listed there must exceed 0.1% (it is skipped);
  * native error / fault words (85.0 degC power-on value, -272.x, -112.x,
    +-2047.x) are kept as their codes; nothing is clamped;
  * output: row-major (profile by profile, thermistor 1..N within a profile)
    little-endian int16.
"""
import hashlib
import json
import os
import re
import struct
import sys
import tempfile
from array import array

DATASET_ID = "pangaea_simba_ice_mass_balance_thermistor_temp_i16"
SERIES_ID = "simba_thermistor_temp_code_i16"
MISSING = -32768
TOL = 0.085
MAX_OFF_FRACTION = 0.001
T_RE = re.compile(r"^T tech \[°C\] \(Thermistor (\d+)\)$")


def fail(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def read_table(path):
    txt = open(path, "rb").read().decode("utf-8")
    end = txt.find("\n*/\n")
    if not txt.startswith("/* DATA DESCRIPTION:") or end < 0:
        fail(f"{path}: not a PANGAEA textfile")
    lines = txt[end + 4:].split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    hdr = lines[0].split("\t")
    rows = [l.split("\t") for l in lines[1:]]
    for r in rows:
        if len(r) != len(hdr):
            fail(f"{path}: ragged row")
    return hdr, rows


def encode_dataset(hdr, rows, label, allow_off=False):
    tcols = []
    tnums = []
    for j, h in enumerate(hdr):
        m = T_RE.match(h)
        if m:
            tcols.append(j)
            tnums.append(int(m.group(1)))
    if not tcols:
        fail(f"{label}: no thermistor columns")
    di = hdr.index("Date/Time")
    keep_cols = [(j, k) for j, k in zip(tcols, tnums) if any(r[j] != "" for r in rows)]
    dropped_cols = [k for j, k in zip(tcols, tnums) if all(r[j] == "" for r in rows)]
    out = array("h")
    n_rows = 0
    dropped_rows = 0
    stale_rows = 0
    n_missing = 0
    n_off = 0
    n_native_min = 0
    n_cells = 0
    crit_off = 0     # off-lattice cells over all non-empty rows (before stale-repeat drop)
    crit_cells = 0
    prev = None
    t_first = t_last = None
    for r in rows:
        if all(r[j] == "" for j, _ in keep_cols):
            dropped_rows += 1
            continue
        rc = []
        r_missing = r_off = r_native = 0
        for j, _ in keep_cols:
            s = r[j]
            if s == "":
                rc.append(MISSING)
                r_missing += 1
                continue
            x = float(s) * 16.0
            c = int(round(x))
            if abs(x - c) > TOL:
                rc.append(MISSING)
                r_off += 1
                continue
            if c < -32768 or c > 32767:
                fail(f"{label}: value {s!r} -> code {c} overflows int16")
            if c == MISSING:
                # native DS28EA00 0x8000 word (-2048.0 degC): already "no valid reading"
                r_native += 1
            rc.append(c)
        crit_off += r_off
        crit_cells += len(rc)
        if rc == prev:
            # stale frozen-chain telemetry: profile identical to the previous kept row
            stale_rows += 1
            continue
        prev = rc
        n_rows += 1
        if t_first is None:
            t_first = r[di]
        t_last = r[di]
        out.extend(rc)
        n_cells += len(rc)
        n_missing += r_missing
        n_off += r_off
        n_native_min += r_native
    if n_rows == 0:
        fail(f"{label}: no data rows")
    nonempty = n_cells - n_missing
    if crit_off > MAX_OFF_FRACTION * crit_cells and not allow_off:
        fail(f"{label}: {crit_off} off-lattice cells of {crit_cells} exceeds {MAX_OFF_FRACTION:.1%} "
             f"(not listed in excluded.tsv)")
    if sys.byteorder != "little":
        out.byteswap()
    valid = [v for v in out if v != MISSING]
    stats = {
        "rows": n_rows,
        "thermistor_count": len(keep_cols),
        "thermistor_numbers_first_last": [keep_cols[0][1], keep_cols[-1][1]],
        "thermistor_numbers_absent_in_source": sorted(set(range(1, tnums[-1] + 1)) - set(tnums)),
        "thermistor_columns_dropped_all_empty": dropped_cols,
        "rows_dropped_all_empty": dropped_rows,
        "rows_dropped_stale_repeat": stale_rows,
        "lattice_check_cells": crit_cells,
        "lattice_check_off_lattice_cells": crit_off,
        "missing_cells": n_missing,
        "nonempty_cells": nonempty,
        "off_lattice_cells_masked": n_off,
        "native_minus2048_cells": n_native_min,
        "time_first": t_first,
        "time_last": t_last,
        "min_code": min(valid) if valid else None,
        "max_code": max(valid) if valid else None,
        "distinct_codes": len(set(valid)),
    }
    return out, stats


def build(data_root, recipe_dir):
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    ledger = {}
    with open(os.path.join(dl, "sha256.tsv"), encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            pid, buoy, rel, size, sha = line.rstrip("\n").split("\t")
            ledger[pid] = (buoy, rel, int(size), sha)
    pins = []
    with open(os.path.join(recipe_dir, "datasets.tsv"), encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            pid, buoy, dp, _ = line.rstrip("\n").split("\t")
            pins.append((pid, buoy, int(dp)))
    excluded = {}
    with open(os.path.join(recipe_dir, "excluded.tsv"), encoding="utf-8") as fh:
        next(fh)
        for line in fh:
            pid, buoy, _reason = line.rstrip("\n").split("\t")
            excluded[pid] = buoy
    if not set(excluded) <= {p for p, _, _ in pins}:
        fail("excluded.tsv lists datasets that are not pinned")
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(data_root, "index", DATASET_ID)
    fdir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(sdir):
        os.remove(os.path.join(sdir, f))
    index_rows = []
    per_ds = {}
    excluded_stats = {}
    total_vals = total_missing = total_off = total_stale = 0
    for pid, buoy, _dp in pins:
        if pid not in ledger or ledger[pid][0] != buoy:
            fail(f"PANGAEA.{pid}: not in download ledger")
        _, rel, size, sha = ledger[pid]
        path = os.path.join(dl, rel)
        raw = open(path, "rb").read()
        if len(raw) != size or hashlib.sha256(raw).hexdigest() != sha:
            fail(f"{path}: size/sha256 differ from download ledger")
        hdr, rows = read_table(path)
        if pid in excluded:
            if excluded[pid] != buoy:
                fail(f"PANGAEA.{pid}: excluded.tsv buoy mismatch")
            _, st = encode_dataset(hdr, rows, f"PANGAEA.{pid}", allow_off=True)
            if st["lattice_check_off_lattice_cells"] <= MAX_OFF_FRACTION * st["lattice_check_cells"]:
                fail(f"PANGAEA.{pid}: listed in excluded.tsv but only "
                     f"{st['lattice_check_off_lattice_cells']} off-lattice cells")
            excluded_stats[pid] = {"buoy": buoy, "cells": st["lattice_check_cells"],
                                   "off_lattice_cells": st["lattice_check_off_lattice_cells"]}
            print(f"PANGAEA.{pid} {buoy}: EXCLUDED, {st['lattice_check_off_lattice_cells']} off-lattice cells "
                  f"of {st['lattice_check_cells']}")
            continue
        codes, st = encode_dataset(hdr, rows, f"PANGAEA.{pid}")
        name = f"{buoy}_PANGAEA.{pid}.bin"
        payload = codes.tobytes()
        with open(os.path.join(sdir, name), "wb") as fh:
            fh.write(payload)
        n = len(codes)
        total_vals += n
        total_missing += st["missing_cells"]
        total_off += st["off_lattice_cells_masked"]
        total_stale += st["rows_dropped_stale_repeat"]
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "sample_shape": [st["rows"], st["thermistor_count"]],
            "layout": "row-major: profile (time) x thermistor (chain position, top to bottom)",
            "missing_sentinel": MISSING,
            "source_doi": f"10.1594/PANGAEA.{pid}",
            "buoy": buoy,
            "source_sha256": sha,
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        row.update(st)
        index_rows.append(row)
        per_ds[pid] = st
        print(f"PANGAEA.{pid} {buoy}: {st['rows']} x {st['thermistor_count']} = {n} values, "
              f"missing={st['missing_cells']} off={st['off_lattice_cells_masked']} "
              f"stale_rows={st['rows_dropped_stale_repeat']} "
              f"codes {st['min_code']}..{st['max_code']} distinct={st['distinct_codes']}")
    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "samples": len(index_rows),
        "values": total_vals,
        "bytes": 2 * total_vals,
        "missing_cells": total_missing,
        "off_lattice_cells_masked": total_off,
        "rows_dropped_stale_repeat": total_stale,
        "missing_fraction": total_missing / total_vals,
        "per_dataset": per_ds,
        "excluded_off_lattice_datasets": excluded_stats,
    }
    with open(os.path.join(fdir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(f"samples={len(index_rows)} values={total_vals} bytes={2 * total_vals} "
          f"missing={total_missing} ({summary['missing_fraction']:.4%}) off_lattice_masked={total_off} "
          f"stale_repeat_rows_dropped={total_stale}")


def selftest():
    hdr = ["Date/Time", "Latitude", "Longitude", "QF pos",
           "T tech [°C] (Thermistor 1)", "T tech [°C] (Thermistor 2)",
           "T tech [°C] (Thermistor 4)", "T tech [°C] (Thermistor 5)"]
    rows = [
        ["t0", "", "", "0", "-1.8125", "-1.812", "85.0000", ""],
        ["t1", "", "", "0", "", "", "", ""],
        ["t2", "", "", "0", "1679.38", "-1536.120", "-2047.25", ""],
        ["t3", "", "", "0", "-0.03", "-2048.000", "2047.875", ""],
        ["t4", "", "", "0", "-6.5", "0", "-272.562", ""],
        ["t5", "", "", "0", "-6.5000", "0.0", "-272.5625", ""],
        ["t6", "", "", "0", "", "", "", ""],
        ["t7", "", "", "0", "-6.5", "0", "-272.562", ""],
        ["t8", "", "", "0", "-6.5", "0.0625", "-272.562", ""],
    ]
    # tolerate one masked off-lattice cell in this tiny table
    global MAX_OFF_FRACTION
    saved = MAX_OFF_FRACTION
    MAX_OFF_FRACTION = 0.2
    codes, st = encode_dataset(hdr, rows, "selftest")
    MAX_OFF_FRACTION = saved
    want = [-29, -29, 1360,
            26870, -24578, -32756,
            MISSING, MISSING, 32766,
            -104, 0, -4361,
            -104, 1, -4361]
    got = list(struct.unpack(f"<{len(codes)}h", codes.tobytes()))
    assert got == want, (got, want)
    assert st["rows"] == 5 and st["rows_dropped_all_empty"] == 2
    assert st["rows_dropped_stale_repeat"] == 2 and st["time_last"] == "t8"
    assert st["lattice_check_cells"] == 21 and st["lattice_check_off_lattice_cells"] == 1
    assert st["thermistor_columns_dropped_all_empty"] == [5]
    assert st["thermistor_numbers_absent_in_source"] == [3]
    assert st["off_lattice_cells_masked"] == 1 and st["missing_cells"] == 0
    assert st["native_minus2048_cells"] == 1
    assert struct.unpack("<3h", codes.tobytes()[:6]) == (-29, -29, 1360)
    print("build selftest ok")


def main():
    if len(sys.argv) == 2 and sys.argv[1] == "selftest":
        selftest()
    elif len(sys.argv) == 4 and sys.argv[1] == "build":
        build(sys.argv[2], sys.argv[3])
    else:
        fail(__doc__)


if __name__ == "__main__":
    main()
