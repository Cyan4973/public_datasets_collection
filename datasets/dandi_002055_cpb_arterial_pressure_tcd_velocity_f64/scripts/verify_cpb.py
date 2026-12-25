#!/usr/bin/env python3
"""Independent verifier for dandi_002055_cpb_arterial_pressure_tcd_velocity_f64.

Re-derives everything from the downloaded NWB files with code paths separate
from cpb.py: its own segments.tsv parse, whole-file SHA-256 against the pinned
DANDI sha2-256, its own path walk (H5File.resolve on the full dataset paths),
struct.iter_unpack decoding, integer micro-unit gap modes, a centi-unit grid
test, its own run/artifact/timestamp scans and its own duplicate bookkeeping.
It recomputes every exclusion decision, byte-compares every sample with its
source span, recomputes every index field, and checks the file set and the
manifest counts of the ABP series (TCDtrace is walked
and row-count-checked but never emitted).
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True  # never leave caches in the imported reader's recipe directory

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "datasets" / "dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64"
                       / "scripts"))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_002055_cpb_arterial_pressure_tcd_velocity_f64"
F64LE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
EDGE = 80_000
# series id -> (group, unit, description, step in micro-units, tolerance in micro-units, lo, hi)
SPEC = {
    "abp_radial_artery_pressure_mmhg_f64": ("ABPTrace", "mmHg", "Radial artery blood pressure",
                                            200_000, 10_500, 15.0, 250.0),
}
# Co-recorded TCDtrace: walked and checked structurally (same row count), never emitted (zlsim-redundant).
COMPANION = ("TCDtrace", "cm/s")


def die(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def span(info: dict, size: int) -> tuple[int, int]:
    dt = bytes(info["datatype"])
    if dt[:20] != F64LE or any(dt[20:]):
        raise ValueError(f"datatype {dt.hex()}")
    if len(info["shape"]) != 1 or info["layout_class"] != 1 or info["filters"]:
        raise ValueError("not 1-D contiguous unfiltered")
    n = info["shape"][0]
    if n <= 0 or info["contiguous_size"] != 8 * n or info["contiguous_address"] + 8 * n > size:
        raise ValueError("span")
    return info["contiguous_address"], n


def walk(payload: bytes) -> dict:
    """Return {series_id: (data address, N, timestamps address, description)} or raise ValueError."""
    f = H.H5File(payload, len(payload))
    acq = set(f.group_links(f.resolve("/acquisition")))
    if not {"ABPTrace", "TCDtrace"} <= acq or acq - {"ABPTrace", "TCDtrace", "TempTrace"}:
        raise ValueError(f"acquisition members {sorted(acq)}")
    out = {}
    for sid, (group, unit) in [(k, v[:2]) for k, v in SPEC.items()] + [("TCDtrace", COMPANION)]:
        base = f"/acquisition/{group}"
        if set(f.group_links(f.resolve(base))) != {"data", "timestamps"}:
            raise ValueError(f"{group} members")
        ga = f.attributes(f.messages(f.resolve(base)))
        if (ga.get("neurodata_type"), ga.get("namespace")) != ("TimeSeries", "core"):
            raise ValueError(f"{group} type")
        info = f.dataset(f.resolve(base + "/data"))
        addr, n = span(info, len(payload))
        a = info["attributes"]
        if (a.get("unit"), a.get("conversion"), a.get("offset"), a.get("resolution")) != (unit, 1.0, 0.0, -1.0):
            raise ValueError(f"{group}/data attributes {a}")
        ts = f.dataset(f.resolve(base + "/timestamps"))
        taddr, tn = span(ts, len(payload))
        if tn != n or ts["attributes"].get("unit") != "seconds":
            raise ValueError(f"{group}/timestamps")
        out[sid] = (addr, n, taddr, ga.get("description"))
    if out["abp_radial_artery_pressure_mmhg_f64"][1] != out.pop("TCDtrace")[1]:
        raise ValueError("row counts differ")
    return out


def ts_ok(raw_ts: bytes) -> bool:
    for i, (t,) in enumerate(struct.iter_unpack("<d", raw_ts)):
        if not abs(t * 240.0 - i) <= 240e-9:
            return False
    return True


def policy(sid: str, raw: bytes, raw_ts: bytes, description) -> tuple[str, dict]:
    group, unit, desc, step_u, tol_u, lo, hi = SPEC[sid]
    values = [t[0] for t in struct.iter_unpack("<d", raw)]
    n = len(values)
    counts: dict[float, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    st = {"value_count": n, "distinct_values": len(counts)}
    if description != desc:
        return "description", st
    if not ts_ok(raw_ts):
        return "timestamps", st
    if n < 10_000:
        return "short", st
    if any(not math.isfinite(v) for v in counts):
        return "nonfinite", st
    if len(counts) < 8:
        return "degenerate", st
    distinct = sorted(counts)
    on_grid = [v for v in distinct if abs(v * 100.0 - round(v * 100.0)) <= 1e-7]
    gap_counts: dict[int, int] = {0: 0}
    for a, b in zip(on_grid, on_grid[1:]):
        g = round((b - a) * 1e6)
        gap_counts[g] = gap_counts.get(g, 0) + 1
    best = max(gap_counts.values())
    mode_u = min(g for g, c in gap_counts.items() if c == best)
    if abs(mode_u - step_u) > tol_u:
        return "lattice", st
    top = max(counts.values())
    if 2 * top > n:
        return "degenerate", st
    off = sum(c for v, c in counts.items() if abs(v * 100.0 - round(v * 100.0)) > 1e-7)
    if 20 * off > n:
        return "offgrid", st
    art = sum(c for v, c in counts.items() if v < lo or v > hi)
    if 20 * art > n:
        return "artifact", st
    longest, i = 0, 0
    while i < n:
        j = i
        while j + 1 < n and values[j + 1] == values[i]:
            j += 1
        longest = max(longest, j - i + 1)
        i = j + 1
    if longest > 2400:
        return "flatline", st
    st.update({"min": distinct[0], "max": distinct[-1], "gap_mode": mode_u / 1e6, "top_count": top,
               "longest_run": longest, "off_grid_values": off, "artifact_values": art,
               "float32_exact_values": sum(c for v, c in counts.items()
                                           if struct.unpack("<f", struct.pack("<f", v))[0] == v),
               "repeated_consecutive_values": sum(1 for k in range(1, n) if values[k] == values[k - 1])})
    return "", st


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root, recipe = Path(args.data_root), Path(args.recipe_dir)
    with open(recipe / "segments.tsv", newline="") as fh:
        segments = [r for r in csv.DictReader(fh, delimiter="\t") if r["status"] == "keep"]
    index = [json.loads(line) for line in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    by_key = {(r["series_id"], Path(r["sample_path"]).stem): r for r in index}
    if len(by_key) != len(index):
        die("duplicate index rows")
    build_excluded = {(e["series_id"], e["label"]) for e in stats["excluded_series_samples"]}
    seen = {sid: set() for sid in SPEC}
    ends: dict[str, int] = {}
    kept = {sid: [] for sid in SPEC}
    n_excl = 0
    for row in segments:
        path = root / "downloads" / DATASET_ID / "segments" / f"{row['label']}.nwb"
        payload = path.read_bytes()
        if len(payload) != int(row["size_bytes"]) or hashlib.sha256(payload).hexdigest() != row["sha256"]:
            die(f"{path.name}: size/sha256 differ from the pinned DANDI digest")
        try:
            layout = walk(payload)
        except ValueError as exc:
            die(f"{path.name}: {exc}")
        start, n_rows = int(row["offset_samples"]), layout["abp_radial_artery_pressure_mmhg_f64"][1]
        if row["subject"] in ends and start < ends[row["subject"]]:
            die(f"{row['label']}: overlaps the previous segment of subject {row['subject']}")
        ends[row["subject"]] = start + n_rows - 1
        for sid, (addr, n, taddr, desc) in layout.items():
            raw = payload[addr: addr + 8 * n]
            reason, st = policy(sid, raw, payload[taddr: taddr + 8 * n], desc)
            if not reason:
                keys = {hashlib.sha256(raw).hexdigest(), hashlib.sha256(raw[:EDGE]).hexdigest(),
                        hashlib.sha256(raw[-EDGE:]).hexdigest()}
                if keys & seen[sid]:
                    reason = "duplicate"
                else:
                    seen[sid] |= keys
            key = (sid, row["label"])
            if bool(reason) != (key in build_excluded):
                die(f"{key}: verifier says {reason or 'keep'}, build says "
                    f"{'excluded' if key in build_excluded else 'kept'}")
            if reason:
                n_excl += 1
                if key in by_key:
                    die(f"{key}: excluded sample present in index")
                print(f"{row['label']} {SPEC[sid][0]}: excluded ({reason})")
                continue
            rec = by_key.get(key)
            if rec is None:
                die(f"{key}: missing from index")
            if (root / rec["sample_path"]).read_bytes() != raw:
                die(f"{rec['sample_path']}: bytes differ from the source span")
            want = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "float", "bit_width": 64,
                    "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                    "sample_size_bytes": 8 * n, "value_count": n, "unit": SPEC[sid][1],
                    "subject": row["subject"], "session_kind": row["session_kind"],
                    "icm_export": row["icm"] == "1", "offset_samples": start, "sample_interval_s": 1.0 / 240.0,
                    "asset_id": row["asset_id"], "source_path": row["path"],
                    "source_field": f"/acquisition/{SPEC[sid][0]}/data", "sha256": hashlib.sha256(raw).hexdigest(),
                    "sample_path": f"samples/{DATASET_ID}/{sid}/{row['label']}.bin"}
            want.update({k: st[k] for k in ("distinct_values", "min", "max", "top_count", "longest_run",
                                            "off_grid_values", "artifact_values", "float32_exact_values",
                                            "repeated_consecutive_values")})
            for k, v in want.items():
                if rec.get(k) != v:
                    die(f"{key}: index {k}={rec.get(k)!r} != {v!r}")
            if abs(rec.get("gap_mode", -1) - st["gap_mode"]) > 1e-9:
                die(f"{key}: gap_mode {rec.get('gap_mode')} != {st['gap_mode']}")
            kept[sid].append(rec)
        print(f"{row['label']}: checked N={n_rows}")
    if sum(len(v) for v in kept.values()) != len(index):
        die("index row count differs from the verifier's kept set")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(SPEC):
        die(f"manifest series {sorted(mseries)} != {sorted(SPEC)}")
    total = 0
    for sid, recs in kept.items():
        on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / sid).iterdir())
        if on_disk != sorted(Path(r["sample_path"]).name for r in recs):
            die(f"{sid}: sample directory does not match the index")
        count, size = len(recs), sum(r["sample_size_bytes"] for r in recs)
        values = sorted(r["value_count"] for r in recs)
        if count < 150 or values[len(values) // 2] < 1000:
            die(f"{sid}: {count} samples, median {values[len(values) // 2]} values")
        if (mseries[sid]["sample_count"], mseries[sid]["total_size_bytes"]) != (count, size):
            die(f"{sid}: manifest sample_count/total_size_bytes {mseries[sid]['sample_count']}/"
                f"{mseries[sid]['total_size_bytes']} != realized {count}/{size}")
        if len({r["sha256"] for r in recs}) != count:
            die(f"{sid}: duplicate sample payloads")
        total += size
        print(f"verify {sid}: {count} samples, {sum(values)} values, {size} bytes")
    if total > 1_000_000_000:
        die(f"primary bytes {total} exceed 1 GB")
    print(f"verify ok: {len(segments)} files, {n_excl} series samples excluded, {total} primary bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
