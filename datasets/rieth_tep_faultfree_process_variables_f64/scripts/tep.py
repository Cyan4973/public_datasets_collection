#!/usr/bin/env python3
"""Build or verify Tennessee Eastman fault-free run matrices (float64).

build:  decode both fault-free .RData files, group rows by simulationRun,
        order each run by `sample`, and write one channel-major float64 LE
        matrix (52 variables x N time steps) per run.
verify: independently re-decode, regroup by sorting (run, sample) pairs,
        re-pack the expected bytes with struct and byte-compare every sample,
        then check the index, totals, finiteness and non-degeneracy.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rxdr  # noqa: E402

if sys.byteorder != "little":
    raise SystemExit("FATAL: this recipe assumes a little-endian host")

DATASET_ID = "rieth_tep_faultfree_process_variables_f64"
VARIABLES = [f"xmeas_{i}" for i in range(1, 42)] + [f"xmv_{i}" for i in range(1, 12)]
COLUMNS = ["faultNumber", "simulationRun", "sample"] + VARIABLES
SPLITS = [
    # (series_id, file name, R object name, run length, run count)
    ("tep_faultfree_training_run_f64", "TEP_FaultFree_Training.RData", "fault_free_training", 500, 500),
    ("tep_faultfree_testing_run_f64", "TEP_FaultFree_Testing.RData", "fault_free_testing", 960, 500),
]
NATURAL_RECORD_KIND = "tep_faultfree_simulation_run_variable_matrix"
FILE_NAME_WIDTH = 3


def die(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def column_numbers(reader: rxdr.Reader, vec: rxdr.RVector) -> list:
    """Column values as Python numbers (int or float), for bookkeeping columns."""
    if vec.sexptype == rxdr.INTSXP:
        vals = reader.int_values(vec)
        if any(v == rxdr.NA_INTEGER for v in vals):
            die("NA in integer bookkeeping column")
        return list(vals)
    if vec.sexptype == rxdr.REALSXP:
        vals = struct.unpack_from(f">{vec.length}d", reader.buf, vec.offset)
        out = []
        for v in vals:
            if not math.isfinite(v) or v != int(v):
                die(f"non-integral bookkeeping value {v!r}")
            out.append(int(v))
        return out
    die(f"unexpected bookkeeping column SEXP type {vec.sexptype}")
    return []


def load_frame(path: Path, object_name: str):
    reader, entries = rxdr.load_rdata(str(path))
    if len(entries) != 1 or entries[0][0] != object_name:
        die(f"{path.name}: expected one object {object_name!r}, got {[e[0] for e in entries]}")
    frame = entries[0][1]
    if not isinstance(frame, rxdr.RList) or frame.sexptype != rxdr.VECSXP:
        die(f"{path.name}: object is not a list/data.frame")
    names = frame.attributes.get("names")
    cls = frame.attributes.get("class")
    if not isinstance(names, rxdr.RList) or names.items != COLUMNS:
        die(f"{path.name}: unexpected column names {getattr(names, 'items', None)}")
    if not isinstance(cls, rxdr.RList) or "data.frame" not in cls.items:
        die(f"{path.name}: object class is not data.frame: {getattr(cls, 'items', None)}")
    cols = dict(zip(COLUMNS, frame.items))
    nrow = cols["sample"].length
    for name, vec in cols.items():
        if not isinstance(vec, rxdr.RVector) or vec.length != nrow:
            die(f"{path.name}: column {name} is not a numeric vector of length {nrow}")
    for name in VARIABLES:
        if cols[name].sexptype != rxdr.REALSXP:
            die(f"{path.name}: variable {name} is SEXP type {cols[name].sexptype}, expected REALSXP")
    return reader, cols, nrow


def group_runs_build(runs: list, samples: list, run_len: int, run_count: int, label: str):
    """Return {run: (start_row, contiguous)} plus per-run row lists if needed."""
    rows_by_run: dict = {}
    for i, r in enumerate(runs):
        rows_by_run.setdefault(r, []).append(i)
    if sorted(rows_by_run) != list(range(1, run_count + 1)):
        die(f"{label}: simulationRun values are not exactly 1..{run_count}")
    plan = {}
    for r, rows in rows_by_run.items():
        if len(rows) != run_len:
            die(f"{label}: run {r} has {len(rows)} rows, expected {run_len}")
        ordered = sorted(rows, key=lambda i: samples[i])
        if [samples[i] for i in ordered] != list(range(1, run_len + 1)):
            die(f"{label}: run {r} sample column is not exactly 1..{run_len}")
        contiguous = ordered == list(range(ordered[0], ordered[0] + run_len))
        plan[r] = (ordered, contiguous)
    return plan


def be_doubles_to_le_bytes(raw: bytes) -> bytes:
    """Reverse each 8-byte big-endian IEEE double into little-endian order (bit-exact)."""
    a = array.array("d")
    a.frombytes(raw)
    a.byteswap()
    return a.tobytes()


def is_na_or_nan(raw8: bytes) -> bool:
    (bits,) = struct.unpack(">Q", raw8)
    return (bits & 0x7FF0000000000000) == 0x7FF0000000000000


def build(args) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_root = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    index_rows = []
    stats = {"dataset_id": DATASET_ID, "variables": VARIABLES, "layout": "channel_major_variable_by_time", "splits": {}}
    for series_id, fname, obj, run_len, run_count in SPLITS:
        reader, cols, nrow = load_frame(downloads / fname, obj)
        if nrow != run_len * run_count:
            die(f"{fname}: {nrow} rows, expected {run_len * run_count}")
        faults = column_numbers(reader, cols["faultNumber"])
        if set(faults) != {0}:
            die(f"{fname}: faultNumber is not all zero: {sorted(set(faults))[:5]}")
        runs = column_numbers(reader, cols["simulationRun"])
        samples = column_numbers(reader, cols["sample"])
        plan = group_runs_build(runs, samples, run_len, run_count, fname)
        out_dir = samples_root / series_id
        out_dir.mkdir(parents=True, exist_ok=True)
        for stale in out_dir.glob("*.bin"):
            stale.unlink()
        var_distinct = {v: set() for v in VARIABLES}
        var_min = {v: math.inf for v in VARIABLES}
        var_max = {v: -math.inf for v in VARIABLES}
        all_contiguous = True
        for run in range(1, run_count + 1):
            ordered, contiguous = plan[run]
            all_contiguous &= contiguous
            parts = []
            for v in VARIABLES:
                vec = cols[v]
                if contiguous:
                    raw = bytes(reader.raw_be(vec, ordered[0], run_len))
                else:
                    raw = b"".join(bytes(reader.raw_be(vec, i, 1)) for i in ordered)
                le = be_doubles_to_le_bytes(raw)
                vals = array.array("d")
                vals.frombytes(le)
                if not all(map(math.isfinite, vals)):
                    die(f"{fname}: run {run} {v} has NA/NaN/Inf values")
                var_distinct[v].update(vals)
                var_min[v] = min(var_min[v], min(vals))
                var_max[v] = max(var_max[v], max(vals))
                parts.append(le)
            payload = b"".join(parts)
            allv = array.array("d")
            allv.frombytes(payload)
            if len(set(allv)) < 2:
                die(f"{fname}: run {run} matrix is constant")
            name = f"run_{run:0{FILE_NAME_WIDTH}d}.bin"
            path = out_dir / name
            path.write_bytes(payload)
            index_rows.append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": series_id,
                    "role": "primary",
                    "sample_path": str(path.relative_to(data_root)),
                    "numeric_kind": "float",
                    "bit_width": 64,
                    "float_format": "ieee754",
                    "endianness": "little",
                    "element_size_bytes": 8,
                    "sample_size_bytes": len(payload),
                    "value_count": len(payload) // 8,
                    "shape": [len(VARIABLES), run_len],
                    "axes": ["variable", "time_step"],
                    "natural_record_kind": NATURAL_RECORD_KIND,
                    "source_file": fname,
                    "simulation_run": run,
                    "min": min(allv),
                    "max": max(allv),
                    "sample_sha256": hashlib.sha256(payload).hexdigest(),
                }
            )
        constant_vars = [v for v in VARIABLES if len(var_distinct[v]) < 2]
        if constant_vars:
            die(f"{fname}: variables constant over every run: {constant_vars}")
        stats["splits"][series_id] = {
            "source_file": fname,
            "rows": nrow,
            "runs": run_count,
            "run_length": run_len,
            "rows_contiguous_per_run": all_contiguous,
            "per_variable": {
                v: {"distinct": len(var_distinct[v]), "min": var_min[v], "max": var_max[v]} for v in VARIABLES
            },
        }
        print(
            f"split={series_id} file={fname} rows={nrow} runs={run_count} run_len={run_len} "
            f"contiguous={all_contiguous} min_distinct={min(len(s) for s in var_distinct.values())}"
        )
        for v in VARIABLES:
            print(f"  {series_id} {v} distinct={len(var_distinct[v])} min={var_min[v]!r} max={var_max[v]!r}")
        del reader, cols
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats["sample_count"] = len(index_rows)
    stats["total_size_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok samples={stats['sample_count']} bytes={stats['total_size_bytes']}")


def verify(args) -> None:
    import tomllib

    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_series: dict = {}
    for row in rows:
        by_series.setdefault(row["series_id"], []).append(row)
    manifest_series = {s["id"]: s for s in manifest["series"]}
    if set(by_series) != set(manifest_series) or set(manifest_series) != {s[0] for s in SPLITS}:
        die(f"series mismatch index={sorted(by_series)} manifest={sorted(manifest_series)}")
    seen_paths = set()
    for series_id, fname, obj, run_len, run_count in SPLITS:
        reader, cols, nrow = load_frame(downloads / fname, obj)
        if nrow != run_len * run_count:
            die(f"{fname}: {nrow} rows")
        # Independent grouping: sort all rows by (run, sample).
        runs = column_numbers(reader, cols["simulationRun"])
        smp = column_numbers(reader, cols["sample"])
        if set(column_numbers(reader, cols["faultNumber"])) != {0}:
            die(f"{fname}: faultNumber not all zero")
        order = sorted(range(nrow), key=lambda i: (runs[i], smp[i]))
        expected_keys = [(r, s) for r in range(1, run_count + 1) for s in range(1, run_len + 1)]
        if [(runs[i], smp[i]) for i in order] != expected_keys:
            die(f"{fname}: (simulationRun, sample) pairs are not a complete unique grid")
        srows = sorted(by_series[series_id], key=lambda r: r["simulation_run"])
        if [r["simulation_run"] for r in srows] != list(range(1, run_count + 1)):
            die(f"{series_id}: index runs incomplete")
        global_distinct = [set() for _ in VARIABLES]
        total = 0
        for r in srows:
            run = r["simulation_run"]
            rows_for_run = order[(run - 1) * run_len : run * run_len]
            sample_path = data_root / r["sample_path"]
            if r["sample_path"] in seen_paths:
                die("duplicate sample path")
            seen_paths.add(r["sample_path"])
            data = sample_path.read_bytes()
            expect_size = len(VARIABLES) * run_len * 8
            checks = {
                "numeric_kind": "float", "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
                "float_format": "ieee754", "sample_size_bytes": expect_size, "value_count": expect_size // 8,
                "dataset_id": DATASET_ID, "source_file": fname, "role": "primary",
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    die(f"{sample_path.name}: index field {k}={r.get(k)!r} expected {v!r}")
            if len(data) != expect_size:
                die(f"{sample_path}: size {len(data)} != {expect_size}")
            if hashlib.sha256(data).hexdigest() != r["sample_sha256"]:
                die(f"{sample_path}: sha256 mismatch")
            got = struct.unpack(f"<{expect_size // 8}d", data)
            buf = reader.buf
            for j, v in enumerate(VARIABLES):
                base = cols[v].offset
                src = [struct.unpack_from(">d", buf, base + 8 * i)[0] for i in rows_for_run]
                seg = got[j * run_len : (j + 1) * run_len]
                if struct.pack(f"<{run_len}d", *src) != data[j * run_len * 8 : (j + 1) * run_len * 8]:
                    die(f"{sample_path.name}: {v} bytes differ from source")
                if not all(math.isfinite(x) for x in seg):
                    die(f"{sample_path.name}: {v} has non-finite values")
                global_distinct[j].update(seg)
            if len(set(got)) < 2 or min(got) != r["min"] or max(got) != r["max"]:
                die(f"{sample_path.name}: degenerate or min/max mismatch")
            total += len(data)
        degenerate = [VARIABLES[j] for j, s in enumerate(global_distinct) if len(s) < 2]
        if degenerate:
            die(f"{series_id}: constant variables {degenerate}")
        ms = manifest_series[series_id]
        if ms["sample_count"] != len(srows) or ms["total_size_bytes"] != total:
            die(f"{series_id}: manifest count/size {ms['sample_count']}/{ms['total_size_bytes']} != {len(srows)}/{total}")
        print(
            f"verify_series_ok series={series_id} samples={len(srows)} bytes={total} "
            f"min_var_distinct={min(len(s) for s in global_distinct)}"
        )
        del reader, cols
    samples_root = data_root / "samples" / DATASET_ID
    on_disk = {str(p.relative_to(data_root)) for p in samples_root.rglob("*") if p.is_file()}
    if on_disk != seen_paths:
        die(f"sample files on disk differ from index: extra={sorted(on_disk - seen_paths)[:3]}")
    print(f"verify_ok samples={len(rows)}")


def selftest(_args) -> None:
    """Round-trip a hand-built XDR data.frame through the parser."""
    import gzip
    import tempfile

    def i32(v):
        return struct.pack(">i", v)

    def charsxp(s):
        b = s.encode()
        return i32(0x00040009) + i32(len(b)) + b

    def strsxp(items):
        return i32(16) + i32(len(items)) + b"".join(charsxp(s) for s in items)

    out = bytearray(b"RDX2\nX\n" + i32(2) + i32(0x030303) + i32(0x020300))
    out += i32(0x402) + i32(1) + charsxp("fault_free_training")  # pairlist cell, tag symbol
    out += i32(0x313) + i32(len(COLUMNS))
    run_len, run_count = 3, 2
    nrow = run_len * run_count
    # Rows deliberately interleaved: run 2 first, samples shuffled.
    run_col = [2, 1, 2, 1, 1, 2]
    smp_col = [1, 3, 2, 1, 2, 3]
    out += i32(14) + i32(nrow) + struct.pack(f">{nrow}d", *([0.0] * nrow))  # faultNumber REAL
    out += i32(14) + i32(nrow) + struct.pack(f">{nrow}d", *map(float, run_col))
    out += i32(13) + i32(nrow) + struct.pack(f">{nrow}i", *smp_col)
    truth = {}
    for k, v in enumerate(VARIABLES):
        vals = [k * 1000.0 + run_col[i] * 10.0 + smp_col[i] + 0.25038 for i in range(nrow)]
        truth[v] = vals
        out += i32(14) + i32(nrow) + struct.pack(f">{nrow}d", *vals)
    # attributes: names, class (symbol), row.names compact
    out += i32(0x402) + i32(1) + charsxp("names") + strsxp(COLUMNS)
    out += i32(0x402) + i32(1) + charsxp("class") + strsxp(["data.frame"])
    out += i32(0x402) + i32(1) + charsxp("row.names") + i32(13) + i32(2) + struct.pack(">ii", rxdr.NA_INTEGER, -nrow)
    out += i32(254)  # end attributes
    out += i32(254)  # end top pairlist
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "t.RData"
        p.write_bytes(gzip.compress(bytes(out)))
        reader, cols, n = load_frame(p, "fault_free_training")
        assert n == nrow
        runs = column_numbers(reader, cols["simulationRun"])
        smp = column_numbers(reader, cols["sample"])
        plan = group_runs_build(runs, smp, run_len, run_count, "selftest")
        for run in (1, 2):
            ordered, contiguous = plan[run]
            assert not contiguous
            for v in VARIABLES:
                raw = b"".join(bytes(reader.raw_be(cols[v], i, 1)) for i in ordered)
                got = struct.unpack(f"<{run_len}d", be_doubles_to_le_bytes(raw))
                exp = tuple(truth[v][i] for i in ordered)
                assert got == exp, (v, got, exp)
                assert [smp[i] for i in ordered] == [1, 2, 3]
                assert all(runs[i] == run for i in ordered)
        # NA_real detection
        na = struct.pack(">II", 0x7FF00000, rxdr.NA_REAL_LOW_WORD)
        assert is_na_or_nan(na) and not is_na_or_nan(struct.pack(">d", 3674.0))
        # Truncation must raise
        try:
            rxdr.Reader(bytes(out[:-40])).header()
            r = rxdr.Reader(bytes(out[:200]))
            r.header()
            r.item()
            raise AssertionError("truncated stream parsed")
        except rxdr.RXdrError:
            pass
    print("selftest_ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest")
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"build": build, "verify": verify, "selftest": selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
