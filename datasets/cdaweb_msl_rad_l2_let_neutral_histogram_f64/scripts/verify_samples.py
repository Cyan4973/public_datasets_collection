#!/usr/bin/env python3
"""Independent verification of the MSL RAD LET / neutral-D histogram samples.

Re-derives every sample from the local daily CDFs with a separate code path
(array-based float64 decoding, explicit per-record grid comparison, explicit
per-value range checks, its own copy of the pinned constants) and checks:
the same day-drop and record-drop policy as build, byte equality with the
emitted files, index fields and statistics recomputed from the stored
float64 bytes, LET / D alignment (same kept records per day), non-degeneracy,
floors, and manifest sample_count / total_size_bytes. Only the low-level CDF
container walk (cdf3.py, self-tested) is shared with build.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import statistics
import sys
import tomllib
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "cdaweb_msl_rad_l2_let_neutral_histogram_f64"
VARS = {"LET_A1A2": ("let_a1a2_f64", 52, "LET_BIN_ENERGY", 1e6),
        "HISTOGRAM_NEUTRAL_D": ("neutral_d_f64", 96, "HISTOGRAM_BIN_ENERGY_D", 1e7)}
PINNED_GRIDS = {
    "LET_BIN_ENERGY": "3a9cfaf796a32149015b3d468e0250385ff161bb081a57ef3f90abfdf6023756",
    "HISTOGRAM_BIN_ENERGY_D": "6e5404d4b76dd281fa20b4251a7858b9e9626d0c87e551512cf907dbe598058e",
}
COMMIT = "ed59381fe34c8d9fb3cb9bc0bb743cfb1bb6af98"
SOFTWARE = "CDFwrite version:3.7.0"
MIN_RECORDS = 20
SOURCES_SHA256 = "28fbd551c3d24a5883b2351e25a9477e6ec33b2ba426efd87ffd4445f40a6664"
REQUIRED = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"}


class VerifyError(RuntimeError):
    pass


def need(cond: bool, msg: str) -> None:
    if not cond:
        raise VerifyError(msg)


def f64_array(raw: bytes) -> array:
    a = array("d")
    need(a.itemsize == 8 and sys.byteorder == "little", "requires a little-endian host with 8-byte double")
    a.frombytes(raw)
    return a


def rederive_day(raw: bytes, day: str, version: str) -> dict:
    cdf = cdf3.CDF(raw)
    ga = cdf.global_attributes
    need(cdf.encoding == 6, f"{day}: encoding {cdf.encoding}")
    need(ga.get("Logical_file_id") == [f"msl_rad_obs-l2_{day}"], f"{day}: Logical_file_id")
    need(ga.get("Data_version") == [version[1:]], f"{day}: Data_version")
    n_rec = cdf.variables["EPOCH"].max_rec + 1
    out = {"records": n_rec, "kept_records": 0, "duplicates": 0, "dropped": True, "series": {}, "epochs": []}
    if ga.get("Git_commit", [None])[0] != COMMIT or ga.get("Software_version", [None])[0] != SOFTWARE:
        return out
    for _var, (_sid, nb, grid, _vmax) in VARS.items():
        graw, _ = cdf.read_records(grid)
        need(len(graw) == n_rec * nb * 8, f"{day}: {grid} length")
        first = graw[: nb * 8]
        if hashlib.sha256(first).hexdigest() != PINNED_GRIDS[grid]:
            return out
        if graw != first * n_rec:
            return out
    fraw, _ = cdf.read_records("FLAGGED_DATA")
    ne = cdf.variables["FLAGGED_DATA"].num_elems
    need(len(fraw) == n_rec * ne, f"{day}: FLAGGED_DATA length")
    unflagged = [fraw[r * ne:(r + 1) * ne].replace(b"\x00", b" ").strip() == b"" for r in range(n_rec)]
    arrays = {}
    for var, (_sid, nb, _grid, vmax) in VARS.items():
        a = cdf.variables[var]
        need(a.data_type == 45 and a.dims == [nb], f"{day}: {var} layout")
        need(a.attributes.get("FILLVAL") == -1e31 and a.attributes.get("VALIDMIN") == 0.0
             and a.attributes.get("VALIDMAX") == vmax, f"{day}: {var} FILLVAL/VALIDMIN/VALIDMAX")
        rec, _ = cdf.read_records(var)
        need(len(rec) == n_rec * nb * 8, f"{day}: {var} length")
        arrays[var] = f64_array(rec)
    keep = []
    for r in range(n_rec):
        ok = unflagged[r]
        for var, (_sid, nb, _grid, vmax) in VARS.items():
            for x in arrays[var][r * nb:(r + 1) * nb]:
                if math.isnan(x) or x < 0.0 or x > vmax:  # FILLVAL -1e31 is negative
                    ok = False
        keep.append(ok)
    # exact upstream duplicates: same TT2000 EPOCH and identical LET and D
    # rows as ANY earlier surviving record -> drop (keep first occurrence)
    eraw, _ = cdf.read_records("EPOCH")
    need(len(eraw) == n_rec * 8, f"{day}: EPOCH length")
    epochs = array("q")
    epochs.frombytes(eraw)
    let_v, d_v = arrays["LET_A1A2"], arrays["HISTOGRAM_NEUTRAL_D"]
    kept_rows = []
    for r in range(n_rec):
        if not keep[r]:
            continue
        lr, dr = let_v[r * 52:(r + 1) * 52], d_v[r * 96:(r + 1) * 96]
        dup = any(epochs[q] == epochs[r] and let_v[q * 52:(q + 1) * 52].tobytes() == lr.tobytes()
                  and d_v[q * 96:(q + 1) * 96].tobytes() == dr.tobytes() for q in kept_rows)
        if dup:
            keep[r] = False
            out["duplicates"] += 1
        else:
            kept_rows.append(r)
    out["epochs"] = [epochs[r] for r in kept_rows]
    kept = sum(keep)
    out["kept_records"] = kept
    if kept < MIN_RECORDS:
        return out
    out["dropped"] = False
    for var, (sid, nb, _grid, _vmax) in VARS.items():
        sel = array("d")
        for r in range(n_rec):
            if keep[r]:
                sel.extend(arrays[var][r * nb:(r + 1) * nb])
        out["series"][sid] = sel.tobytes()
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    downloads, recipe_dir, data_root = Path(a.downloads), Path(a.recipe_dir), Path(a.data_root)
    try:
        src = recipe_dir / "sources.tsv"
        need(hashlib.sha256(src.read_bytes()).hexdigest() == SOURCES_SHA256, "sources.tsv SHA-256")
        lines = src.read_text().splitlines()
        rows = [dict(zip(lines[0].split("\t"), ln.split("\t"))) for ln in lines[1:]]
        index = [json.loads(ln) for ln in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
        by_key = {(r["series_id"], r["day"]): r for r in index}
        need(len(by_key) == len(index), "duplicate (series, day) index rows")
        stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
        build_dropped = {d["day"] for d in stats["days"] if d["drop_reason"]}
        my_dropped = set()
        seen = 0
        total_dups = 0
        my_dups = {}
        nonmono = 0
        nonincr = 0
        for i, row in enumerate(rows, 1):
            path = downloads / "days" / row["key"].rsplit("/", 1)[1]
            need(path.stat().st_size == int(row["size_bytes"]), f"{row['day']}: local size")
            res = rederive_day(path.read_bytes(), row["day"], row["version"])
            my_dups[row["day"]] = res["duplicates"]
            if res["dropped"]:
                my_dropped.add(row["day"])
                for sid, *_ in VARS.values():
                    need((sid, row["day"]) not in by_key, f"{row['day']}: dropped day has a {sid} sample")
                continue
            shapes = set()
            for var, (sid, nb, _grid, _vmax) in VARS.items():
                ir = by_key.get((sid, row["day"]))
                need(ir is not None, f"{row['day']}: no index row for {sid}")
                need(REQUIRED <= set(ir), f"{row['day']} {sid}: index lacks {REQUIRED - set(ir)}")
                data = (data_root / ir["sample_path"]).read_bytes()
                exp = res["series"][sid]
                need(data == exp, f"{row['day']} {sid}: sample bytes differ from re-derivation")
                vals = f64_array(data)
                n = len(vals)
                need(ir["dataset_id"] == DATASET_ID and ir["numeric_kind"] == "float" and ir["bit_width"] == 64
                     and ir["endianness"] == "little" and ir["element_size_bytes"] == 8
                     and ir["float_format"] == "ieee754", f"{row['day']} {sid}: type fields")
                need(ir["sample_size_bytes"] == len(data) and ir["value_count"] == n, f"{row['day']} {sid}: sizes")
                need(ir["sample_path"] == f"samples/{DATASET_ID}/{sid}/{row['day']}.f64", f"{row['day']} {sid}: path")
                need(ir["sample_shape"] == [res["kept_records"], nb] and n == res["kept_records"] * nb,
                     f"{row['day']} {sid}: shape")
                need(ir["source_key"] == row["key"] and ir["source_variable"] == var, f"{row['day']} {sid}: provenance")
                need(ir["duplicate_records_dropped"] == res["duplicates"], f"{row['day']} {sid}: duplicate_records_dropped "
                     f"{ir['duplicate_records_dropped']} != {res['duplicates']}")
                need(ir["kept_records"] == res["kept_records"], f"{row['day']} {sid}: kept_records")
                need(ir["min"] == min(vals) and ir["max"] == max(vals), f"{row['day']} {sid}: min/max")
                need(ir["sha256"] == hashlib.sha256(data).hexdigest(), f"{row['day']} {sid}: sha256")
                distinct = len(set(vals))
                zero = sum(1 for x in vals if x == 0.0) / n
                need(ir["distinct_values"] == distinct, f"{row['day']} {sid}: distinct_values")
                need(abs(ir["zero_fraction"] - zero) < 1e-6, f"{row['day']} {sid}: zero_fraction")
                need(min(vals) >= 0.0 and max(vals) > 0.0, f"{row['day']} {sid}: range")
                need(distinct >= 50 and zero < 0.95, f"{row['day']} {sid}: degenerate (distinct={distinct}, zero={zero:.3f})")
                shapes.add(res["kept_records"])
                seen += 1
            need(len(shapes) == 1, f"{row['day']}: LET and D not aligned")
            # emitted-sample check: no two (EPOCH, LET row, D row) triples identical
            let_b = (data_root / by_key[("let_a1a2_f64", row["day"])]["sample_path"]).read_bytes()
            d_b = (data_root / by_key[("neutral_d_f64", row["day"])]["sample_path"]).read_bytes()
            ep = res["epochs"]
            need(len(ep) == res["kept_records"], f"{row['day']}: epoch count")
            triples = {(ep[k], let_b[k * 416:(k + 1) * 416], d_b[k * 768:(k + 1) * 768]) for k in range(len(ep))}
            need(len(triples) == len(ep), f"{row['day']}: emitted sample holds exact duplicate observations")
            total_dups += res["duplicates"]
            nonmono += any(b < a for a, b in zip(ep, ep[1:]))
            nonincr += any(b <= a for a, b in zip(ep, ep[1:]))
            need(ir["nonmonotonic_epoch"] == any(b < a for a, b in zip(ep, ep[1:])), f"{row['day']}: nonmonotonic_epoch")
            if i % 200 == 0:
                print(f"[{i}/{len(rows)}] verified through {row['day']}")
        need(my_dropped == build_dropped, f"dropped days differ: verify-only {sorted(my_dropped - build_dropped)[:10]}, "
             f"build-only {sorted(build_dropped - my_dropped)[:10]}")
        need(seen == len(index), f"index has {len(index)} rows, verified {seen}")
        manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
        mseries = {s["id"]: s for s in manifest["series"]}
        total_values = 0
        for var, (sid, nb, _grid, _vmax) in VARS.items():
            rs = [r for r in index if r["series_id"] == sid]
            need(sid in mseries and mseries[sid]["role"] == "primary", f"{sid}: manifest series")
            size = sum(r["sample_size_bytes"] for r in rs)
            need(mseries[sid]["sample_count"] == len(rs), f"{sid}: manifest sample_count {mseries[sid]['sample_count']} != {len(rs)}")
            need(mseries[sid]["total_size_bytes"] == size, f"{sid}: manifest total_size_bytes {mseries[sid]['total_size_bytes']} != {size}")
            med = statistics.median(r["value_count"] for r in rs)
            need(med >= 1000, f"{sid}: median sample {med} values < 1000")
            files = sorted((data_root / "samples" / DATASET_ID / sid).glob("*"))
            need(len(files) == len(rs), f"{sid}: {len(files)} files on disk vs {len(rs)} index rows")
            total_values += sum(r["value_count"] for r in rs)
            print(f"{sid}: {len(rs)} samples, {size} bytes, median {med} values")
        need(sum(s["total_size_bytes"] for s in manifest["series"] if s.get("role") == "primary") <= 1_000_000_000,
             "primary bytes exceed 1 GB")
        need(total_values >= 10000, "aggregate floor")
        build_dups = {d["day"]: d["duplicate_records_dropped"] for d in stats["days"]}
        need(build_dups == my_dups, "per-day duplicate_records_dropped in ingest_stats differs from re-derivation")
        print(f"verify ok: {seen} samples re-derived byte-exact; {total_dups} exact duplicate records dropped on "
              f"emitted days; {nonmono} emitted days with a backward EPOCH step "
              f"({nonincr} non-strictly increasing) kept in archived order; "
              f"{len(my_dropped)} days dropped by policy: "
              f"{sorted(my_dropped)[:20]}")
    except (VerifyError, cdf3.CDFError, OSError, KeyError, ValueError) as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
