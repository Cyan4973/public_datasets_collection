#!/usr/bin/env python3
"""Validate, build and verify AOML APEX (Argos) Rtraj JULD float64 samples.

Subcommands:
  validate-download  check every planned file (size, netCDF schema, pinned
                     DATE_UPDATE, JULD attributes) and write a local SHA-256 lock
  build              emit one little-endian float64 JULD sample per float file
                     (fills dropped, file order kept) + auxiliary MEASUREMENT_CODE
  verify             independently re-derive every sample from the source file
                     and check index, manifest totals, floors and degeneracy
Pure standard library; no numpy/netCDF4.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import struct
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nc3  # noqa: E402

DATASET_ID = "argo_gdac_aoml_apex_rtraj_measurement_juld_f64"
PRIMARY = "argo_aoml_apex_argos_rtraj_juld_f64"
AUX = "argo_aoml_apex_argos_rtraj_measurement_code_i32"
UNITS = "days since 1950-01-01 00:00:00 UTC"
FILL = 999999.0
MC_FILL = 99999
MIN_VALUES = 1000
# plausibility window for reporting only (1990-01-01 .. 2030-01-01 in days since 1950)
PLAUSIBLE = (14610.0, 29220.0)


def load_plan(plan: Path) -> list[dict]:
    rows = []
    lines = plan.read_text(encoding="ascii").splitlines()
    head = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            rows.append(dict(zip(head, line.split("\t"))))
    if not rows:
        raise SystemExit("empty plan")
    return rows


def local_name(row: dict) -> str:
    return f"{row['wmo']}_Rtraj.nc"


def char_var(data: bytes, hdr: dict, name: str) -> str:
    v = hdr["vars"][name]
    return data[v["begin"]:v["begin"] + v["inner_bytes"]].decode("latin-1").rstrip("\x00 ")


def check_source(data: bytes, row: dict) -> dict:
    """Schema checks shared by download validation and build."""
    if len(data) != int(row["size_bytes"]):
        raise ValueError(f"size {len(data)} != pinned {row['size_bytes']}")
    hdr = nc3.parse_header(data, len(data))
    v = hdr["vars"]
    for name in ("FORMAT_VERSION", "PLATFORM_TYPE", "WMO_INST_TYPE", "POSITIONING_SYSTEM",
                 "DATA_CENTRE", "DATE_UPDATE", "PLATFORM_NUMBER", "JULD", "MEASUREMENT_CODE"):
        if name not in v:
            raise ValueError(f"missing variable {name}")
    checks = {
        "FORMAT_VERSION": row["format_version"], "PLATFORM_TYPE": "APEX", "WMO_INST_TYPE": "846",
        "POSITIONING_SYSTEM": "ARGOS", "DATA_CENTRE": "AO", "DATE_UPDATE": row["file_date_update"],
        "PLATFORM_NUMBER": row["wmo"],
    }
    for name, want in checks.items():
        got = char_var(data, hdr, name)
        if got != want:
            raise ValueError(f"{name}={got!r} != expected {want!r} (upstream rewritten?)")
    j = v["JULD"]
    if j["type"] != nc3.NC_DOUBLE or not j["is_record"] or j["dims"] != ["N_MEASUREMENT"]:
        raise ValueError("JULD is not a NC_DOUBLE record variable over N_MEASUREMENT")
    if j["attrs"].get("units") != UNITS:
        raise ValueError(f"JULD units {j['attrs'].get('units')!r}")
    if j["attrs"].get("_FillValue") != [FILL]:
        raise ValueError(f"JULD _FillValue {j['attrs'].get('_FillValue')!r}")
    m = v["MEASUREMENT_CODE"]
    if m["type"] != nc3.NC_INT or not m["is_record"] or m["dims"] != ["N_MEASUREMENT"]:
        raise ValueError("MEASUREMENT_CODE is not a NC_INT record variable over N_MEASUREMENT")
    if hdr["numrecs"] != int(row["numrecs"]):
        raise ValueError(f"numrecs {hdr['numrecs']} != pinned {row['numrecs']}")
    return hdr


def extract(data: bytes, hdr: dict) -> tuple[list[float], list[int], int]:
    juld = nc3.read_var(data, hdr, "JULD")
    code = nc3.read_var(data, hdr, "MEASUREMENT_CODE")
    keep_j, keep_c, dropped = [], [], 0
    for x, c in zip(juld, code):
        if x == FILL:
            dropped += 1
            continue
        if not math.isfinite(x):
            raise ValueError("non-finite non-fill JULD")
        keep_j.append(x)
        keep_c.append(c)
    return keep_j, keep_c, dropped


def cmd_validate(args) -> int:
    dl = Path(args.download_dir)
    rows = load_plan(Path(args.plan))
    lock = []
    for row in rows:
        p = dl / local_name(row)
        data = p.read_bytes()
        try:
            check_source(data, row)
        except (ValueError, nc3.NcError) as exc:
            print(f"INVALID {p.name}: {exc}", file=sys.stderr)
            return 1
        lock.append(f"{local_name(row)}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}")
    (dl / "sha256_lock.tsv").write_text("file\tsize_bytes\tsha256\n" + "\n".join(lock) + "\n", encoding="ascii")
    print(f"validated files={len(rows)} bytes={sum(int(r['size_bytes']) for r in rows)}")
    return 0


def read_lock(dl: Path) -> dict:
    out = {}
    for line in (dl / "sha256_lock.tsv").read_text(encoding="ascii").splitlines()[1:]:
        name, size, sha = line.split("\t")
        out[name] = (int(size), sha)
    return out


def load_source(dl: Path, row: dict, lock: dict) -> bytes:
    p = dl / local_name(row)
    data = p.read_bytes()
    size, sha = lock[p.name]
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
        raise SystemExit(f"{p.name}: local file does not match sha256_lock.tsv; re-run download.sh")
    return data


def paths(args):
    root = Path(args.repo_root)
    data_dir = Path(args.data_dir)
    base = data_dir if data_dir.is_absolute() else root / data_dir
    return root, base


def cmd_build(args) -> int:
    root, base = paths(args)
    dl = base / "downloads" / DATASET_ID
    lock = read_lock(dl)
    rows = load_plan(Path(args.plan))
    sdir = base / "samples" / DATASET_ID
    pdir, adir = sdir / PRIMARY, sdir / AUX
    for d in (pdir, adir):
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    idir = base / "index" / DATASET_ID
    fdir = base / "filtered" / DATASET_ID
    idir.mkdir(parents=True, exist_ok=True)
    fdir.mkdir(parents=True, exist_ok=True)
    index, per_file, excluded = [], [], []
    tot = {"records": 0, "fill_dropped": 0, "kept": 0, "implausible": 0}
    code_hist: dict[int, int] = {}
    agg = hashlib.sha256()
    for row in rows:
        data = load_source(dl, row, lock)
        hdr = check_source(data, row)
        juld, code, dropped = extract(data, hdr)
        tot["records"] += hdr["numrecs"]
        if len(juld) < MIN_VALUES:
            excluded.append({"wmo": row["wmo"], "non_fill": len(juld), "reason": f"fewer than {MIN_VALUES} non-fill JULD values"})
            continue
        tot["fill_dropped"] += dropped
        tot["kept"] += len(juld)
        imp = sum(not (PLAUSIBLE[0] <= x <= PLAUSIBLE[1]) for x in juld)
        tot["implausible"] += imp
        for c in code:
            code_hist[c] = code_hist.get(c, 0) + 1
        pa = array("d", juld)
        ca = array("i", code)
        if sys.byteorder != "little":
            pa.byteswap()
            ca.byteswap()
        pbytes, cbytes = pa.tobytes(), ca.tobytes()
        agg.update(pbytes)
        name = f"{row['wmo']}.bin"
        (pdir / name).write_bytes(pbytes)
        (adir / name).write_bytes(cbytes)
        stored = list(struct.unpack(f"<{len(juld)}d", pbytes))
        index.append({
            "dataset_id": DATASET_ID, "series_id": PRIMARY,
            "sample_path": f"samples/{DATASET_ID}/{PRIMARY}/{name}",
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(pbytes), "value_count": len(juld),
            "role": "primary", "source_file": f"dac/{row['path']}", "source_records": hdr["numrecs"],
            "fill_dropped": dropped, "value_min": min(stored), "value_max": max(stored),
            "sha256": hashlib.sha256(pbytes).hexdigest(),
        })
        index.append({
            "dataset_id": DATASET_ID, "series_id": AUX,
            "sample_path": f"samples/{DATASET_ID}/{AUX}/{name}",
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(cbytes), "value_count": len(code),
            "role": "auxiliary", "source_file": f"dac/{row['path']}",
            "sha256": hashlib.sha256(cbytes).hexdigest(),
        })
        per_file.append({"wmo": row["wmo"], "records": hdr["numrecs"], "kept": len(juld),
                         "fill_dropped": dropped, "implausible": imp})
    with open(idir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = [p["kept"] for p in per_file]
    nominal = sum(v for k, v in code_hist.items() if k in (290, 296, 297, 298, 301))
    summary = {
        "dataset_id": DATASET_ID, "planned_files": len(rows), "emitted_samples": len(per_file),
        "excluded": excluded, "totals": tot, "primary_bytes": tot["kept"] * 8,
        "median_values": statistics.median(counts) if counts else 0,
        "min_values": min(counts) if counts else 0, "max_values": max(counts) if counts else 0,
        "measurement_code_histogram": dict(sorted(code_hist.items())),
        "park_phase_series_fraction": nominal / tot["kept"] if tot["kept"] else 0,
        "primary_aggregate_sha256": agg.hexdigest(), "per_file": per_file,
    }
    (fdir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k not in ("per_file", "excluded")}, indent=1))
    print(f"excluded_files={len(excluded)}")
    return 0


def cmd_verify(args) -> int:
    root, base = paths(args)
    dl = base / "downloads" / DATASET_ID
    lock = read_lock(dl)
    rows = load_plan(Path(args.plan))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    idx = [json.loads(l) for l in (base / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    by_path = {r["sample_path"]: r for r in idx}
    errors = []
    seen = {PRIMARY: [], AUX: []}
    distinct_hashes = set()
    excluded = 0
    for row in rows:
        data = load_source(dl, row, lock)
        hdr = check_source(data, row)
        # independent decode path: walk the JULD/MEASUREMENT_CODE record slots directly
        jv, mv = hdr["vars"]["JULD"], hdr["vars"]["MEASUREMENT_CODE"]
        step = hdr["recsize"]
        exp_j, exp_c, fills = [], [], 0
        for r in range(hdr["numrecs"]):
            (x,) = struct.unpack_from(">d", data, jv["begin"] + r * step)
            (c,) = struct.unpack_from(">i", data, mv["begin"] + r * step)
            if x == FILL:
                fills += 1
                continue
            exp_j.append(x)
            exp_c.append(c)
        name = f"{row['wmo']}.bin"
        ppath = f"samples/{DATASET_ID}/{PRIMARY}/{name}"
        if len(exp_j) < MIN_VALUES:
            excluded += 1
            if ppath in by_path:
                errors.append(f"{name}: below-floor file should have been excluded")
            continue
        rec = by_path.get(ppath)
        if rec is None:
            errors.append(f"{name}: missing primary index row")
            continue
        raw = (base / ppath).read_bytes()
        got = struct.unpack(f"<{len(raw) // 8}d", raw)
        if list(got) != exp_j:
            errors.append(f"{name}: primary values differ from source")
        if any(x == FILL or not math.isfinite(x) for x in got):
            errors.append(f"{name}: fill or non-finite value in output")
        if len(set(got)) < 2 or max(got) - min(got) <= 0:
            errors.append(f"{name}: constant series")
        if rec["value_count"] != len(got) or rec["sample_size_bytes"] != len(raw) or rec["fill_dropped"] != fills:
            errors.append(f"{name}: index counts mismatch")
        if rec["value_min"] != min(got) or rec["value_max"] != max(got):
            errors.append(f"{name}: index min/max mismatch")
        distinct_hashes.add(hashlib.sha256(raw).hexdigest())
        araw = (base / f"samples/{DATASET_ID}/{AUX}/{name}").read_bytes()
        if list(struct.unpack(f"<{len(araw) // 4}i", araw)) != exp_c:
            errors.append(f"{name}: auxiliary MEASUREMENT_CODE differs from source")
        seen[PRIMARY].append(len(got))
        seen[AUX].append(len(araw) // 4)
    if len(distinct_hashes) != len(seen[PRIMARY]):
        errors.append("duplicate primary samples")
    for s in manifest["series"]:
        files = sorted((base / s["output_path"]).glob("*.bin"))
        size = sum(f.stat().st_size for f in files)
        if len(files) != s["sample_count"] or size != s["total_size_bytes"]:
            errors.append(f"manifest {s['id']}: sample_count/total_size {s['sample_count']}/{s['total_size_bytes']} != realized {len(files)}/{size}")
        if len(files) != len(seen.get(s["id"], [])):
            errors.append(f"{s['id']}: stray or missing sample files")
    counts = seen[PRIMARY]
    total = sum(counts)
    med = statistics.median(counts) if counts else 0
    if total < 10000 or med < MIN_VALUES:
        errors.append(f"floor failure total={total} median={med}")
    print(f"verified samples={len(counts)} excluded={excluded} values={total} bytes={total * 8} median={med}")
    if errors:
        for e in errors[:50]:
            print("ERROR", e, file=sys.stderr)
        return 1
    print("verify OK")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("validate-download")
    a.add_argument("--download-dir", required=True)
    a.add_argument("--plan", required=True)
    for n in ("build", "verify"):
        b = sub.add_parser(n)
        b.add_argument("--repo-root", required=True)
        b.add_argument("--data-dir", required=True)
        b.add_argument("--plan", required=True)
        if n == "verify":
            b.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"validate-download": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
