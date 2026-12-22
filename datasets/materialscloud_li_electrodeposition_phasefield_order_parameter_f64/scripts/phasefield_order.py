#!/usr/bin/env python3
"""Build / verify the Jeon et al. phase-field order-parameter float64 samples.

build : walk <T>.h5:/<ovp>/order/<time> for every pinned file, overpotential
        and time step (numeric time order), apply the documented selection
        policy, and write each kept snapshot's 40,401 float64 values verbatim
        as one raw little-endian sample, plus samples.jsonl and ingest stats.
verify: re-walk the HDF5 files independently, re-apply the same policy,
        byte-compare every sample, re-derive every index row and the stats,
        check manifest sample_count / total_size_bytes, and reject constant,
        near-constant (one value >= 80 %), non-finite, or duplicate samples.

Selection policy (shared by build and verify):
  * t = 0.0 snapshots (the identical 21-level initial step profile, ~85 %
    exact zeros) are dropped as initial conditions, not solver output.
  * any other snapshot whose most frequent value covers >= 80 % of its nodes
    is dropped (none expected; counted in the stats).
  * a snapshot byte-identical to an earlier kept snapshot is dropped
    (none expected; counted in the stats).
  * a non-finite value anywhere is fatal (no imputation).
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import mmap
import shutil
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402

DATASET_ID = "materialscloud_li_electrodeposition_phasefield_order_parameter_f64"
SERIES_ID = "li_phasefield_order_parameter_f64"
NATURAL_RECORD_KIND = "phase_field_simulation_time_step_snapshot"
N_NODES = 40401
SAMPLE_BYTES = N_NODES * 8
OVERPOTENTIALS = ["0.30", "0.32", "0.34", "0.36", "0.38", "0.40", "0.42", "0.44"]
FILL_LIMIT = 0.80
MAX_TOTAL_BYTES = 1_000_000_000

# temperature -> (file size, md5, {overpotential: number of order snapshots incl. t=0})
SOURCES = {
    "333K": (
        471700297,
        "b67762937a1a24321f8490cb10b3ea8e",
        {"0.30": 126, "0.32": 115, "0.34": 93, "0.36": 76, "0.38": 63, "0.40": 50, "0.42": 36, "0.44": 28},
    ),
    "328K": (
        549365352,
        "ff8e1ecd42453fddae36c5b1884cff64",
        {"0.30": 149, "0.32": 128, "0.34": 106, "0.36": 88, "0.38": 77, "0.40": 55, "0.42": 45, "0.44": 33},
    ),
}
EXPECTED_SNAPSHOTS = sum(sum(c.values()) for _, _, c in SOURCES.values())  # 1268 incl. 16 t=0


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        while block := handle.read(16 * 1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def validate_source(path: Path, size: int, md5: str) -> None:
    if not path.is_file() or path.stat().st_size != size:
        raise ValueError(f"missing or wrong-sized source: {path}")
    actual = md5_file(path)
    if actual != md5:
        raise ValueError(f"MD5 mismatch for {path.name}: expected={md5} actual={actual}")


def sample_name(temp: str, ovp: str, step: int, time: str) -> str:
    return f"{temp}_ovp{ovp}_step{step:04d}_t{time}.bin"


def snapshot_stats(payload: bytes) -> dict:
    values = array.array("d")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    if len(values) != N_NODES:
        raise ValueError(f"sample has {len(values)} values, expected {N_NODES}")
    counts: dict[float, int] = {}
    for v in values:
        if not math.isfinite(v):
            raise ValueError("non-finite value in snapshot")
        counts[v] = counts.get(v, 0) + 1
    top_value, top_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    nonzero = [v for v in values if v != 0.0]
    return {
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "exact_zero_count": counts.get(0.0, 0),
        "exact_one_count": counts.get(1.0, 0),
        "top_value": top_value,
        "top_value_fraction": top_count / N_NODES,
        "smallest_positive": min((v for v in nonzero if v > 0.0), default=0.0),
        "subnormal_count": sum(1 for v in nonzero if abs(v) < 2.2250738585072014e-308),
    }


def iter_snapshots(downloads: Path):
    """Yield (temp, ovp, step, time, payload) for every order snapshot, in order."""
    for temp, (size, md5, counts) in SOURCES.items():
        path = downloads / f"{temp}.h5"
        validate_source(path, size, md5)
        with path.open("rb") as handle, mmap.mmap(handle.fileno(), 0, access=mmap.ACCESS_READ) as raw:
            h5 = h5lite.H5File(h5lite.BytesSource(raw))
            if h5.eof != size:
                raise ValueError(f"{temp}.h5 superblock EOF {h5.eof} != file size {size}")
            root = h5.list_group(h5.root_entry)
            if sorted(root) != sorted(OVERPOTENTIALS + ["coordinates"]):
                raise ValueError(f"{temp}.h5 root links changed: {sorted(root)}")
            for ovp in OVERPOTENTIALS:
                group = h5.list_group(root[ovp])
                if sorted(group) != ["chem", "order", "pot"]:
                    raise ValueError(f"{temp}.h5:/{ovp} members changed: {sorted(group)}")
                order = h5.list_group(group["order"])
                times = sorted(order, key=float)
                if len({float(t) for t in times}) != len(times):
                    raise ValueError(f"{temp}.h5:/{ovp}/order has duplicate numeric times")
                if len(times) != counts[ovp]:
                    raise ValueError(
                        f"{temp}.h5:/{ovp}/order has {len(times)} snapshots, expected {counts[ovp]}"
                    )
                for step, time in enumerate(times):
                    info = h5.dataset_info(order[time])
                    payload = h5lite.read_f64_1d(h5, info, N_NODES)
                    yield temp, ovp, step, time, payload


def new_counters() -> dict:
    return {"seen": 0, "dropped_initial_t0": 0, "dropped_fill": 0, "dropped_duplicate": 0}


def select(downloads: Path, counters: dict):
    """Apply the shared selection policy, updating ``counters`` in place."""
    seen_digests: set[str] = set()
    for temp, ovp, step, time, payload in iter_snapshots(downloads):
        counters["seen"] += 1
        stats = snapshot_stats(payload)  # also rejects non-finite values (fatal)
        if float(time) == 0.0:
            counters["dropped_initial_t0"] += 1
            continue
        if stats["top_value_fraction"] >= FILL_LIMIT:
            counters["dropped_fill"] += 1
            print(f"drop_fill {temp} {ovp} t={time} top={stats['top_value_fraction']:.4f}", flush=True)
            continue
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_digests:
            counters["dropped_duplicate"] += 1
            print(f"drop_duplicate {temp} {ovp} t={time}", flush=True)
            continue
        seen_digests.add(digest)
        yield temp, ovp, step, time, payload, digest, stats
    if counters["seen"] != EXPECTED_SNAPSHOTS:
        raise ValueError(f"walked {counters['seen']} snapshots, expected {EXPECTED_SNAPSHOTS}")


def index_row(data_root: Path, out_dir: Path, temp, ovp, step, time, digest, stats) -> dict:
    path = out_dir / sample_name(temp, ovp, step, time)
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": path.relative_to(data_root).as_posix(),
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": SAMPLE_BYTES,
        "value_count": N_NODES,
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_file": f"{temp}.h5",
        "source_dataset": f"/{ovp}/order/{time}",
        "temperature_k": int(temp[:-1]),
        "overpotential_v": -float(ovp),
        "time_key": time,
        "time_step_index": step,
        "min": stats["min"],
        "max": stats["max"],
        "distinct_values": stats["distinct_values"],
        "exact_zero_count": stats["exact_zero_count"],
        "exact_one_count": stats["exact_one_count"],
        "top_value_fraction": round(stats["top_value_fraction"], 6),
        "smallest_positive": stats["smallest_positive"],
        "subnormal_count": stats["subnormal_count"],
        "sha256": digest,
    }


def summarize(rows: list[dict], counters: dict) -> dict:
    per_group: dict[str, int] = {}
    for r in rows:
        key = f"{r['source_file']}:{r['source_dataset'].split('/')[1]}"
        per_group[key] = per_group.get(key, 0) + 1
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sources": {t: {"bytes": s, "md5": m} for t, (s, m, _) in SOURCES.items()},
        "snapshots_seen": counters["seen"],
        "dropped_initial_t0": counters["dropped_initial_t0"],
        "dropped_fill": counters["dropped_fill"],
        "dropped_duplicate": counters["dropped_duplicate"],
        "sample_count": len(rows),
        "values_per_sample": N_NODES,
        "total_values": len(rows) * N_NODES,
        "total_size_bytes": len(rows) * SAMPLE_BYTES,
        "minimum": min(r["min"] for r in rows),
        "maximum": max(r["max"] for r in rows),
        "max_top_value_fraction": max(r["top_value_fraction"] for r in rows),
        "exact_zero_fraction": sum(r["exact_zero_count"] for r in rows) / (len(rows) * N_NODES),
        "exact_one_fraction": sum(r["exact_one_count"] for r in rows) / (len(rows) * N_NODES),
        "subnormal_values": sum(r["subnormal_count"] for r in rows),
        "samples_per_file_overpotential": per_group,
    }


def check_totals(rows: list[dict]) -> None:
    if not rows:
        raise ValueError("no samples selected")
    if len(rows) * SAMPLE_BYTES > MAX_TOTAL_BYTES:
        raise ValueError(f"primary output {len(rows) * SAMPLE_BYTES} exceeds {MAX_TOTAL_BYTES}")
    for r in rows:
        if not r["min"] < r["max"]:
            raise ValueError(f"constant sample {r['sample_path']}")
        if r["top_value_fraction"] >= FILL_LIMIT:
            raise ValueError(f"near-constant sample {r['sample_path']}")
        if r["distinct_values"] < 1000:
            raise ValueError(f"degenerate sample (<1000 distinct values) {r['sample_path']}")


def build(args: argparse.Namespace) -> None:
    data_root = args.data_root.resolve()
    out_dir = args.samples_dir.resolve() / SERIES_ID
    tmp_dir = args.samples_dir.resolve() / f".{SERIES_ID}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    rows = []
    counters = new_counters()
    try:
        for temp, ovp, step, time, payload, digest, stats in select(args.downloads.resolve(), counters):
            (tmp_dir / sample_name(temp, ovp, step, time)).write_bytes(payload)
            rows.append(index_row(data_root, out_dir, temp, ovp, step, time, digest, stats))
            if len(rows) % 100 == 0:
                print(f"samples_written={len(rows)}", flush=True)
        check_totals(rows)
        if out_dir.exists():
            shutil.rmtree(out_dir)
        tmp_dir.replace(out_dir)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    args.index.parent.mkdir(parents=True, exist_ok=True)
    tmp_index = args.index.with_suffix(".jsonl.tmp")
    with tmp_index.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True, separators=(",", ":")) + "\n")
    tmp_index.replace(args.index)
    summary = summarize(rows, counters)
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


def verify(args: argparse.Namespace) -> None:
    data_root = args.data_root.resolve()
    out_dir = args.samples_dir.resolve() / SERIES_ID
    if not out_dir.is_dir() or not args.index.is_file() or not args.stats.is_file():
        raise ValueError("missing samples directory, index, or ingest stats")
    index_rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line]
    expected_rows = []
    expected_files = set()
    counters = new_counters()
    for temp, ovp, step, time, payload, digest, stats in select(args.downloads.resolve(), counters):
        row = index_row(data_root, out_dir, temp, ovp, step, time, digest, stats)
        path = data_root / row["sample_path"]
        if not path.is_file():
            raise ValueError(f"missing sample {path}")
        actual = path.read_bytes()
        if actual != payload:
            raise ValueError(f"sample differs from fresh HDF5 decode: {path}")
        restats = snapshot_stats(actual)
        if restats != stats:
            raise ValueError(f"stats mismatch on stored bytes: {path}")
        expected_rows.append(row)
        expected_files.add(path)
        if len(expected_rows) % 200 == 0:
            print(f"samples_verified={len(expected_rows)}", flush=True)
    if index_rows != expected_rows:
        raise ValueError(
            f"index differs from re-derived rows (index={len(index_rows)} expected={len(expected_rows)})"
        )
    if set(out_dir.iterdir()) != expected_files:
        raise ValueError("sample directory contains unexpected or missing files")
    check_totals(expected_rows)
    if len({r["sha256"] for r in expected_rows}) != len(expected_rows):
        raise ValueError("duplicate samples")
    summary = summarize(expected_rows, counters)
    stored = json.loads(args.stats.read_text(encoding="utf-8"))
    if stored != json.loads(json.dumps(summary)):
        raise ValueError("ingest stats differ from re-derived summary")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise ValueError("manifest must declare exactly one primary series")
    if series[0]["sample_count"] != summary["sample_count"]:
        raise ValueError(f"manifest sample_count {series[0]['sample_count']} != {summary['sample_count']}")
    if series[0]["total_size_bytes"] != summary["total_size_bytes"]:
        raise ValueError(
            f"manifest total_size_bytes {series[0]['total_size_bytes']} != {summary['total_size_bytes']}"
        )
    print(
        f"verified samples={summary['sample_count']} values={summary['total_values']} "
        f"bytes={summary['total_size_bytes']} range={summary['minimum']}..{summary['maximum']} "
        f"max_top_fraction={summary['max_top_value_fraction']} dropped_t0={summary['dropped_initial_t0']} "
        f"dropped_fill={summary['dropped_fill']} dropped_dup={summary['dropped_duplicate']}"
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=("build", "verify"))
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--samples-dir", type=Path, required=True)
    ap.add_argument("--index", type=Path, required=True)
    ap.add_argument("--stats", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    if args.command == "build":
        build(args)
    else:
        verify(args)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{DATASET_ID}: {exc}") from exc
