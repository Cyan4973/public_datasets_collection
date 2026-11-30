#!/usr/bin/env python3
"""Validate, build and verify the robomimic v1.5 MuJoCo simulator-state samples.

Subcommands:
  license   check the pinned HF dataset card / HF API record / GitHub LICENSE
  validate  semantic validation of one downloaded demo_v15.hdf5 (download.sh)
  build     decode data/demo_i/states of every pinned file into samples + index
  verify    independently re-derive and check every sample, the index and the
            manifest totals

Only data/demo_<i>/states is emitted (one sample per demonstration, the
stored T x D float64 matrix in row-major order, unchanged).  Every states
dataset must be IEEE f64 little-endian, rank 2 with the task's state
dimension, CONTIGUOUS and without a filter pipeline; anything else is fatal.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import mmap
import os
import re
import struct
import sys
import tomllib
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import robomimic_h5 as rh  # noqa: E402

DATASET_ID = "robomimic_v15_mujoco_sim_states_f64"
ENV_VERSION = "1.5.0"
DEMO_RE = re.compile(r"^demo_(\d+)$")
SERIES_ORDER = ["lift_states_f64", "can_states_f64", "square_states_f64", "tool_hang_states_f64"]
MAX_ABS = 1.0e6          # any |x| beyond this is corruption for this simulator state
MAX_ZERO_FRACTION = 0.75  # per-series exact-zero fraction ceiling (verify)


class RecipeError(RuntimeError):
    pass


def fail(msg: str) -> None:
    raise RecipeError(msg)


# --------------------------------------------------------------------------- io
def read_files_tsv(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    header = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(header, line.split("\t")))
        for k in ("size", "state_dim", "n_demos"):
            row[k] = int(row[k])
        rows.append(row)
    return rows


@contextmanager
def open_reader(path: Path):
    with open(path, "rb") as fh:
        size = os.fstat(fh.fileno()).st_size
        mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
        try:
            yield rh.Reader(lambda a, n: mm[a:a + n], size)
        finally:
            mm.close()


def local_name(row: dict) -> str:
    return f"{row['key']}_demo_v15.hdf5"


# ------------------------------------------------------------------ file walk
def walk_file(reader: rh.Reader, row: dict) -> tuple[dict, list[tuple[int, str, int]]]:
    """Check the file-level semantics; return (/data attributes, sorted demo list)."""
    root = reader.superblock()
    root_links = reader.group_links(root)
    if "data" not in root_links:
        fail(f"{row['key']}: no /data group (root links {sorted(root_links)})")
    data_addr = root_links["data"]
    data_msgs = reader.object_header(data_addr)
    attrs = reader.attributes(data_addr, data_msgs)
    if "env_args" not in attrs or "total" not in attrs:
        fail(f"{row['key']}: /data lacks env_args or total attribute")
    try:
        env = json.loads(attrs["env_args"])
    except (TypeError, ValueError) as exc:
        fail(f"{row['key']}: env_args is not JSON: {exc}")
    if env.get("env_name") != row["env_name"]:
        fail(f"{row['key']}: env_name {env.get('env_name')!r} != {row['env_name']!r}")
    if env.get("env_version") != ENV_VERSION:
        fail(f"{row['key']}: env_version {env.get('env_version')!r} != {ENV_VERSION}")
    kwargs = env.get("env_kwargs", {})
    if kwargs.get("robots") != ["Panda"]:
        fail(f"{row['key']}: robots {kwargs.get('robots')!r} != ['Panda']")
    if kwargs.get("control_freq") != 20:
        fail(f"{row['key']}: control_freq {kwargs.get('control_freq')!r} != 20")
    links = reader.group_links(data_addr, data_msgs)
    demos = []
    for name, addr in links.items():
        m = DEMO_RE.match(name)
        if not m:
            fail(f"{row['key']}: unexpected /data member {name!r}")
        demos.append((int(m.group(1)), name, addr))
    demos.sort()
    if len(demos) != row["n_demos"]:
        fail(f"{row['key']}: {len(demos)} demos, expected {row['n_demos']}")
    if len({d[0] for d in demos}) != len(demos):
        fail(f"{row['key']}: duplicate demo indices")
    return {"env": env, "total": int(attrs["total"])}, demos


def read_demo(reader: rh.Reader, row: dict, name: str, addr: int) -> tuple[rh.Dataset, bytes, int, int]:
    """Return (states dataset, stored bytes, num_samples attribute, actions rows)."""
    msgs = reader.object_header(addr)
    attrs = reader.attributes(addr, msgs)
    if "num_samples" not in attrs:
        fail(f"{row['key']}/{name}: no num_samples attribute")
    num_samples = int(attrs["num_samples"])
    children = reader.group_links(addr, msgs)
    for need in ("states", "actions"):
        if need not in children:
            fail(f"{row['key']}/{name}: no {need} dataset")
    ds = reader.dataset(f"{row['key']}/{name}/states", children["states"])
    if ds.dtype.kind != "f8":
        fail(f"{ds.path}: datatype {ds.dtype.kind} is not IEEE f64 LE")
    if len(ds.shape) != 2 or ds.shape[1] != row["state_dim"]:
        fail(f"{ds.path}: shape {ds.shape} is not (T, {row['state_dim']})")
    if ds.layout_class != 1:
        fail(f"{ds.path}: layout class {ds.layout_class} is not CONTIGUOUS")
    if ds.has_filter_message or ds.filters:
        fail(f"{ds.path}: filter pipeline present {ds.filters}")
    if ds.shape[0] != num_samples:
        fail(f"{ds.path}: T={ds.shape[0]} != num_samples={num_samples}")
    if ds.shape[0] < 2:
        fail(f"{ds.path}: fewer than 2 steps")
    acts = reader.dataset(f"{row['key']}/{name}/actions", children["actions"])
    raw = reader.contiguous_bytes(ds)
    return ds, raw, num_samples, acts.shape[0] if acts.shape else -1


def state_stats(raw: bytes, dim: int, where: str) -> dict:
    vals = struct.unpack(f"<{len(raw) // 8}d", raw)
    rows = len(vals) // dim
    lo = math.inf
    hi = -math.inf
    zeros = 0
    f32 = 0
    pack_f = struct.Struct("<f")
    for x in vals:
        if not math.isfinite(x):
            fail(f"{where}: non-finite value {x!r}")
        if abs(x) >= MAX_ABS:
            fail(f"{where}: |value| {x!r} >= {MAX_ABS}")
        if x < lo:
            lo = x
        if x > hi:
            hi = x
        if x == 0.0:
            zeros += 1
        try:
            if pack_f.unpack(pack_f.pack(x))[0] == x:
                f32 += 1
        except OverflowError:
            pass
    if lo == hi:
        fail(f"{where}: constant sample")
    time = vals[0::dim]
    if time[0] != 0.0:
        fail(f"{where}: time column starts at {time[0]!r}, expected 0.0")
    dts = [b - a for a, b in zip(time, time[1:])]
    if min(dts) <= 0.0:
        fail(f"{where}: time column is not strictly increasing")
    zero_cols = [c for c in range(dim) if all(vals[r * dim + c] == 0.0 for r in range(rows))]
    return {
        "min": lo, "max": hi, "zero_count": zeros, "float32_exact_count": f32,
        "time_end": time[-1], "dt_min": min(dts), "dt_max": max(dts),
        "all_zero_columns": zero_cols,
    }


# ------------------------------------------------------------------ commands
def cmd_license(args) -> None:
    readme = Path(args.readme).read_text()
    if not readme.startswith("---\nlicense: mit\n---"):
        fail("HF dataset card front matter is not 'license: mit'")
    if "datasets released with the robomimic framework" not in readme:
        fail("HF dataset card does not describe the robomimic datasets")
    api = json.loads(Path(args.api).read_text())
    if api.get("sha") != args.revision:
        fail(f"HF API revision {api.get('sha')} != {args.revision}")
    if (api.get("cardData") or {}).get("license") != "mit" or "license:mit" not in api.get("tags", []):
        fail("HF API record lacks license mit")
    if api.get("gated") not in (False, None) or api.get("private"):
        fail("HF dataset repo is gated or private")
    lic = Path(args.github_license).read_text()
    if not lic.startswith("MIT License") or "Stanford Vision and Learning Lab" not in lic:
        fail("GitHub LICENSE is not the robomimic MIT license")
    print("license ok: HF card + API license mit (not gated), GitHub LICENSE MIT")


def cmd_validate(args) -> None:
    rows = {r["key"]: r for r in read_files_tsv(Path(args.files_tsv))}
    row = rows[args.key]
    with open_reader(Path(args.file)) as reader:
        meta, demos = walk_file(reader, row)
        total = 0
        for idx, name, addr in demos:
            ds, raw, num_samples, _ = read_demo(reader, row, name, addr)
            total += ds.shape[0]
            if idx == demos[0][0] or idx == demos[-1][0]:
                state_stats(raw, row["state_dim"], ds.path)
        if total != meta["total"]:
            fail(f"{row['key']}: sum of T {total} != /data total {meta['total']}")
    print(f"validate ok: {row['key']} env={row['env_name']} demos={len(demos)} steps={total}")


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    rows = read_files_tsv(Path(args.files_tsv))
    sample_root = data_root / "samples" / DATASET_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    # clean previous output of this recipe only
    if sample_root.exists():
        for p in sorted(sample_root.rglob("*.bin")):
            p.unlink()
    index_rows = []
    summary: dict = {"dataset_id": DATASET_ID, "series": {}, "files": {}}
    seen: dict[str, dict[str, str]] = {}
    for row in rows:
        path = downloads / local_name(row)
        if not path.exists() or path.stat().st_size != row["size"]:
            fail(f"missing or wrong-size local file {path}")
        series = row["series"]
        out_dir = sample_root / series
        out_dir.mkdir(parents=True, exist_ok=True)
        seen.setdefault(series, {})
        ser = summary["series"].setdefault(series, {
            "state_dim": row["state_dim"], "samples": 0, "values": 0, "bytes": 0,
            "zero_count": 0, "float32_exact_count": 0, "value_counts": [],
            "always_zero_columns": None, "dropped_duplicates": [], "dt_min": math.inf, "dt_max": 0.0,
        })
        fsum = {"demos": 0, "kept": 0, "dropped_duplicates": 0, "steps": 0}
        with open_reader(path) as reader:
            meta, demos = walk_file(reader, row)
            for idx, name, addr in demos:
                ds, raw, num_samples, act_rows = read_demo(reader, row, name, addr)
                if act_rows != ds.shape[0]:
                    fail(f"{ds.path}: actions rows {act_rows} != T {ds.shape[0]}")
                fsum["demos"] += 1
                fsum["steps"] += ds.shape[0]
                digest = hashlib.sha256(raw).hexdigest()
                tag = f"{row['split']}_demo_{idx:04d}"
                if digest in seen[series]:
                    ser["dropped_duplicates"].append({"dropped": f"{row['key']}/{name}",
                                                      "identical_to": seen[series][digest]})
                    fsum["dropped_duplicates"] += 1
                    continue
                seen[series][digest] = f"{row['key']}/{name}"
                st = state_stats(raw, row["state_dim"], ds.path)
                rel = f"samples/{DATASET_ID}/{series}/{tag}.bin"
                (data_root / rel).write_bytes(raw)  # stored bytes are already f64 LE
                n = len(raw) // 8
                index_rows.append({
                    "dataset_id": DATASET_ID, "series_id": series, "sample_path": rel,
                    "numeric_kind": "float", "bit_width": 64, "endianness": "little",
                    "float_format": "ieee754", "element_size_bytes": 8,
                    "sample_size_bytes": len(raw), "value_count": n,
                    "shape": [ds.shape[0], ds.shape[1]], "axes": ["control_step", "state_dim"],
                    "source_file": row["relpath"], "source_key": row["key"], "split": row["split"],
                    "env_name": row["env_name"], "demo": name, "num_samples": num_samples,
                    "sha256": digest, "min": st["min"], "max": st["max"],
                    "zero_count": st["zero_count"], "float32_exact_count": st["float32_exact_count"],
                    "time_end": st["time_end"], "dt_min": st["dt_min"], "dt_max": st["dt_max"],
                })
                fsum["kept"] += 1
                ser["samples"] += 1
                ser["values"] += n
                ser["bytes"] += len(raw)
                ser["zero_count"] += st["zero_count"]
                ser["float32_exact_count"] += st["float32_exact_count"]
                ser["value_counts"].append(n)
                ser["dt_min"] = min(ser["dt_min"], st["dt_min"])
                ser["dt_max"] = max(ser["dt_max"], st["dt_max"])
                zc = set(st["all_zero_columns"])
                ser["always_zero_columns"] = zc if ser["always_zero_columns"] is None else ser["always_zero_columns"] & zc
            if fsum["steps"] != meta["total"]:
                fail(f"{row['key']}: sum of T {fsum['steps']} != /data total {meta['total']}")
        summary["files"][row["key"]] = fsum
        print(f"{row['key']}: demos={fsum['demos']} kept={fsum['kept']} "
              f"dropped_duplicates={fsum['dropped_duplicates']} steps={fsum['steps']}", flush=True)
    for series, ser in summary["series"].items():
        vc = sorted(ser.pop("value_counts"))
        ser["median_values"] = vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2
        ser["min_values"] = vc[0]
        ser["max_values"] = vc[-1]
        ser["zero_fraction"] = ser["zero_count"] / ser["values"]
        ser["float32_exact_fraction"] = ser["float32_exact_count"] / ser["values"]
        ser["always_zero_columns"] = sorted(ser["always_zero_columns"] or [])
        print(f"{series}: samples={ser['samples']} values={ser['values']} bytes={ser['bytes']} "
              f"median_values={ser['median_values']} zero_fraction={ser['zero_fraction']:.4f} "
              f"f32_exact_fraction={ser['float32_exact_fraction']:.4f} dt=[{ser['dt_min']!r},{ser['dt_max']!r}] "
              f"always_zero_columns={ser['always_zero_columns']} dropped_duplicates={len(ser['dropped_duplicates'])}")
    summary["total_samples"] = len(index_rows)
    summary["total_bytes"] = sum(r["sample_size_bytes"] for r in index_rows)
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True))
    print(f"build ok: samples={summary['total_samples']} bytes={summary['total_bytes']}")


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    rows = read_files_tsv(Path(args.files_tsv))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {}
    for r in index:
        if r["sample_path"] in by_path:
            fail(f"duplicate index row {r['sample_path']}")
        by_path[r["sample_path"]] = r
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    for r in index:
        for k in required:
            if k not in r:
                fail(f"index row {r.get('sample_path')} lacks {k}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != (
                DATASET_ID, "float", 64, "little", 8):
            fail(f"index row {r['sample_path']} has wrong type fields")
    # Independent re-derivation: locate each states dataset again, decode with
    # array('d') (not struct), and compare against the emitted sample.
    expected_paths = set()
    hashes: dict[str, str] = {}
    per_series: dict[str, dict] = {}
    for row in rows:
        path = downloads / local_name(row)
        series = row["series"]
        agg = per_series.setdefault(series, {"samples": 0, "bytes": 0, "values": 0, "zeros": 0})
        with open_reader(path) as reader:
            meta, demos = walk_file(reader, row)
            total = 0
            for idx, name, addr in demos:
                ds, raw, num_samples, act_rows = read_demo(reader, row, name, addr)
                total += ds.shape[0]
                if act_rows != ds.shape[0]:
                    fail(f"{ds.path}: actions rows {act_rows} != T {ds.shape[0]}")
                digest = hashlib.sha256(raw).hexdigest()
                rel = f"samples/{DATASET_ID}/{series}/{row['split']}_demo_{idx:04d}.bin"
                if rel not in by_path:
                    if digest not in hashes:
                        fail(f"{ds.path}: not emitted and not a duplicate of an emitted demo")
                    continue  # byte-identical duplicate (MH copy of a PH demo)
                if digest in hashes:
                    fail(f"{rel}: duplicate of {hashes[digest]} was emitted twice")
                hashes[digest] = rel
                expected_paths.add(rel)
                r = by_path[rel]
                sample = (data_root / rel).read_bytes()
                if sample != raw:
                    fail(f"{rel}: sample bytes differ from source states")
                vals = array.array("d")
                vals.frombytes(sample)
                if sys.byteorder != "little":
                    vals.byteswap()
                D = row["state_dim"]
                T = len(vals) // D
                if T * D != len(vals) or [T, D] != r.get("shape") or T != num_samples:
                    fail(f"{rel}: shape mismatch {T}x{D} vs index {r.get('shape')} / num_samples {num_samples}")
                if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(sample):
                    fail(f"{rel}: index value_count/sample_size mismatch")
                if r["series_id"] != series or r["sha256"] != digest:
                    fail(f"{rel}: index series/sha256 mismatch")
                bad = [x for x in vals if x != x or x in (math.inf, -math.inf) or abs(x) >= MAX_ABS]
                if bad:
                    fail(f"{rel}: {len(bad)} non-finite or out-of-range values")
                lo, hi = min(vals), max(vals)
                if lo == hi:
                    fail(f"{rel}: constant sample")
                if (lo, hi) != (r["min"], r["max"]):
                    fail(f"{rel}: min/max {lo},{hi} != index {r['min']},{r['max']}")
                zeros = vals.tolist().count(0.0)
                if zeros != r["zero_count"]:
                    fail(f"{rel}: zero count {zeros} != index {r['zero_count']}")
                time = vals[0::D]
                if time[0] != 0.0 or any(b <= a for a, b in zip(time, time[1:])):
                    fail(f"{rel}: time column is not a strictly increasing ramp from 0")
                distinct_rows = len({bytes(sample[i * D * 8:(i + 1) * D * 8]) for i in range(T)})
                if distinct_rows < 2:
                    fail(f"{rel}: all state rows identical")
                agg["samples"] += 1
                agg["bytes"] += len(sample)
                agg["values"] += len(vals)
                agg["zeros"] += zeros
            if total != meta["total"]:
                fail(f"{row['key']}: sum of T {total} != /data total {meta['total']}")
    if expected_paths != set(by_path):
        fail(f"index rows without a source demo: {sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = {str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != expected_paths:
        fail(f"orphan or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    manifest = tomllib.loads(Path(args.manifest).read_text())
    mseries = {s["id"]: s for s in manifest["series"]}
    for series, agg in per_series.items():
        if series not in mseries:
            fail(f"series {series} missing from manifest")
        s = mseries[series]
        if s["sample_count"] != agg["samples"] or s["total_size_bytes"] != agg["bytes"]:
            fail(f"manifest {series}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {agg['samples']}/{agg['bytes']}")
        zf = agg["zeros"] / agg["values"]
        if zf > MAX_ZERO_FRACTION:
            fail(f"{series}: exact-zero fraction {zf:.3f} > {MAX_ZERO_FRACTION}")
        counts = sorted(r["value_count"] for r in index if r["series_id"] == series)
        print(f"verify {series}: samples={agg['samples']} bytes={agg['bytes']} values={agg['values']} "
              f"median_values={counts[len(counts) // 2]} zero_fraction={zf:.4f}")
    if set(mseries) != set(per_series):
        fail(f"manifest series {sorted(mseries)} != realized {sorted(per_series)}")
    print(f"verify ok: samples={len(index)} bytes={sum(a['bytes'] for a in per_series.values())}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("license")
    p.add_argument("--readme", required=True)
    p.add_argument("--api", required=True)
    p.add_argument("--github-license", required=True)
    p.add_argument("--revision", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--key", required=True)
    p.add_argument("--files-tsv", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--files-tsv", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args(argv)
    try:
        {"license": cmd_license, "validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except (RecipeError, rh.H5Error) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
