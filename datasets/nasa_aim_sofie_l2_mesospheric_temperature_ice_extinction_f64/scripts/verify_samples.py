#!/usr/bin/env python3
"""Independent re-derivation and checks of the SOFIE samples.

For every pinned day: re-check size and the netCDF-3 identity (shared header
parser), then re-read each series from the whole file held in memory using a
record size recomputed from the variable shapes (not the header vsize, not
nc3.read_bytes), cross-checked against the file size. Apply the same
missing-value policy as build (keep -1e24 fill and the 1e-14 floor; skip a
(day, series) whose fill share is >= 0.80; NaN/inf or non-fill values
outside [0, 1000] are fatal), and require the realized sample set, bytes,
SHA-256 and every index field to match. Degeneracy checks: >= 1,000 values
and >= 500 non-fill values per sample, not constant, distinct non-fill
values >= 20% of non-fill values, no duplicate samples, every year
2007-2023 present per series. Manifest sample_count / total_size_bytes must
equal the realized output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nc3  # noqa: E402
import sofie  # noqa: E402

FILL = -1e24
TSIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def independent_series(path: Path, nc, var: str) -> bytes:
    raw = path.read_bytes()
    recvars = [v for v in nc.variables.values() if v.is_record]
    sizes = []
    for v in recvars:
        n = 1
        for ln in v.shape[1:]:
            n *= ln
        sizes.append(n * TSIZE[v.nc_type])
    recsize = sizes[0] if len(recvars) == 1 else sum((s + 3) // 4 * 4 for s in sizes)
    rec0 = min(v.begin for v in recvars)
    if rec0 + nc.numrecs * recsize != len(raw):
        fail(f"{path.name}: file size {len(raw)} != record start {rec0} + {nc.numrecs} x {recsize}")
    v = nc.variables[var]
    width = sofie.N_ALT * 8
    return b"".join(raw[v.begin + r * recsize: v.begin + r * recsize + width] for r in range(nc.numrecs))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    root = Path(a.data_root)
    did = sofie.DATASET_ID
    rows = sofie.read_sources(recipe)
    index_path = root / "index" / did / "samples.jsonl"
    if not index_path.is_file():
        fail("index missing; run build.sh")
    index = {}
    for line in index_path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        k = (r["series_id"], r["day"])
        if k in index:
            fail(f"duplicate index row {k}")
        index[k] = r

    expected = {}
    seen_sha = set()
    totals = {sid: [0, 0] for sid in sofie.SERIES}
    years = {sid: set() for sid in sofie.SERIES}
    skipped = 0
    for i, src in enumerate(rows, 1):
        path = root / "downloads" / did / "days" / os.path.basename(src["key"])
        if not path.is_file() or path.stat().st_size != src["size"]:
            fail(f"missing or wrong-size download {path}")
        try:
            nc = sofie.open_day(str(path), src["day"])
        except nc3.NC3Error as exc:
            fail(f"{path.name}: {exc}")
        for sid, (var, units, lo, hi) in sofie.SERIES.items():
            be = independent_series(path, nc, var)
            n = len(be) // 8
            vals = struct.unpack(f">{n}d", be)
            fill = floor = six = f32 = 0
            nonfill = []
            for x in vals:
                if x == FILL:
                    fill += 1
                    continue
                if not math.isfinite(x) or not (lo <= x <= hi):
                    fail(f"{src['day']} {var}: invalid value {x}")
                if x == 1e-14:
                    floor += 1
                if repr(x) == repr(float("%.6g" % x)):
                    six += 1
                if struct.unpack(">f", struct.pack(">f", x))[0] == x:
                    f32 += 1
                nonfill.append(x)
            key = (sid, src["day"])
            if fill >= 0.80 * n:
                skipped += 1
                if key in index:
                    fail(f"{key}: fill share >= 0.80 but sample present")
                continue
            if key not in index:
                fail(f"{key}: expected sample missing from index")
            r = index[key]
            expected[key] = True
            le = struct.pack(f"<{n}d", *vals)
            sp = root / r["sample_path"]
            if r["sample_path"] != sofie.sample_rel(sid, src["day"]):
                fail(f"{key}: unexpected sample_path {r['sample_path']}")
            if not sp.is_file() or sp.read_bytes() != le:
                fail(f"{key}: sample bytes differ from independent re-derivation")
            sha = hashlib.sha256(le).hexdigest()
            want = {
                "dataset_id": did, "series_id": sid, "numeric_kind": "float", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(le),
                "value_count": n, "float_format": "ieee754", "source_key": src["key"],
                "source_variable": var, "events": nc.numrecs, "altitudes": sofie.N_ALT,
                "fill_value": FILL, "fill_count": fill, "floor_1e-14_count": floor,
                "six_sig_digit_values": six, "float32_exact_values": f32,
                "min": min(vals), "max": max(vals), "sha256": sha,
            }
            for f, v in want.items():
                if r.get(f) != v:
                    fail(f"{key}: index field {f}={r.get(f)!r}, expected {v!r}")
            if n < 1000 or len(nonfill) < 500:
                fail(f"{key}: too few values ({n}, non-fill {len(nonfill)})")
            if len(set(vals)) < 2 or len(set(nonfill)) < 0.2 * len(nonfill):
                fail(f"{key}: constant or low-diversity sample")
            if sha in seen_sha:
                fail(f"{key}: duplicate sample content")
            seen_sha.add(sha)
            totals[sid][0] += 1
            totals[sid][1] += len(le)
            years[sid].add(int(src["day"][:4]))
        if i % 50 == 0:
            print(f"[{i}/{len(rows)}] verified", flush=True)
    extra = set(index) - set(expected)
    if extra:
        fail(f"index rows without a pinned source: {sorted(extra)[:5]}")
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / did).rglob("*") if p.is_file()}
    if on_disk != {r["sample_path"] for r in index.values()}:
        fail("files under samples/ do not match the index")

    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in man["series"] if s.get("role") == "primary"}
    if set(mseries) != set(sofie.SERIES):
        fail(f"manifest primary series {sorted(mseries)} != {sorted(sofie.SERIES)}")
    for sid, (cnt, nbytes) in totals.items():
        if sorted(years[sid]) != list(range(2007, 2024)):
            fail(f"{sid}: years present {sorted(years[sid])}, expected 2007-2023")
        if mseries[sid]["sample_count"] != cnt or mseries[sid]["total_size_bytes"] != nbytes:
            fail(f"{sid}: manifest count/bytes {mseries[sid]['sample_count']}/{mseries[sid]['total_size_bytes']} "
                 f"!= realized {cnt}/{nbytes}")
        print(f"{sid}: {cnt} samples, {nbytes} bytes, years 2007-2023")
    print(f"verify ok: {len(index)} samples, {skipped} (day, series) skipped by the 80% fill rule")
    return 0


if __name__ == "__main__":
    sys.exit(main())
