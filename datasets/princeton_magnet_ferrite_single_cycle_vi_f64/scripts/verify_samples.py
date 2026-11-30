#!/usr/bin/env python3
"""Independent verification of the MagNet Cycle.mat voltage/current samples.

Re-reads both downloaded Cycle.mat files, re-derives every measurement column
with explicit element arithmetic (struct.unpack_from at offset (i*7+jj)*8 of
each inflated [1024][7] chunk, rather than the build's strided array slice),
re-applies the missing-value / degeneracy / duplicate policy, and checks that
the index and sample files match exactly (set of samples, bytes, sha256,
min/max, index fields) and that manifest counts and sizes agree.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import mmap
import struct
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import mat73  # noqa: E402

DATASET_ID = "princeton_magnet_ferrite_single_cycle_vi_f64"
FILES = [
    ("3E6", "3E6_TX-22-14-6.4_Data1_Cycle.mat", 7013),
    ("N30", "N30_22.1X13.7X6.35_Data1_Cycle.mat", 14281),
]
SERIES = {"Voltage": "magnet_cycle_voltage_f64", "Current": "magnet_cycle_current_f64"}
P, W = 1024, 7
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def derive(path: Path, n: int):
    """Return {series_id: [(j, bytes)]} for all real columns of both datasets."""
    fh = open(path, "rb")
    mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
    try:
        m = mat73.MatFile(mm)
        out = {}
        for name, sid in SERIES.items():
            ds = m.dataset("Data/" + name)
            mat73.check_f64_le(ds)
            if ds.shape != (P, n) or tuple(ds.layout["chunk"]) != (P, W):
                fail(f"{path.name} {name}: shape {ds.shape} chunk {ds.layout.get('chunk')}")
            if ds.attrs.get("MATLAB_class") != "double":
                fail(f"{path.name} {name}: MATLAB_class {ds.attrs.get('MATLAB_class')!r}")
            idx = m.chunk_index(ds)
            if [c[0][1] for c in idx] != list(range(0, n, W)) or any(c[0][0] != 0 for c in idx):
                fail(f"{path.name} {name}: chunk grid mismatch")
            cols = []
            for (o0, o1), addr, size, mask in idx:
                raw = m.read_chunk(ds, addr, size, mask)  # rejects non-deflate pipelines / masks
                for jj in range(W):
                    j = o1 + jj
                    if j >= n:
                        continue
                    vals = [struct.unpack_from("<d", raw, (i * W + jj) * 8)[0] for i in range(P)]
                    cols.append((j, struct.pack(f"<{P}d", *vals)))
            out[sid] = cols
        del m
        return out
    finally:
        mm.close()
        fh.close()


def reason(vals) -> str | None:
    if any(math.isnan(v) or math.isinf(v) for v in vals):
        return "non_finite"
    nz = sum(1 for v in vals if v != 0.0)
    if nz == 0:
        return "all_zero"
    if len(set(vals)) == 1:
        return "constant"
    return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"],
                r["float_format"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, "float", 64, "little", 8, "ieee754", P, P * 8):
            fail(f"index row fields wrong: {r}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected = {}
    drops = {}
    seen = {sid: set() for sid in SERIES.values()}
    tv_samples = {sid: [] for sid in SERIES.values()}
    for material, fname, n in FILES:
        cols = derive(dl / fname, n)
        vcols, icols = cols[SERIES["Voltage"]], cols[SERIES["Current"]]
        if [j for j, _ in vcols] != list(range(n)) or [j for j, _ in icols] != list(range(n)):
            fail(f"{fname}: column enumeration mismatch")
        for (j, vb), (_, ib) in zip(vcols, icols):
            why = {}
            for sid, b in ((SERIES["Voltage"], vb), (SERIES["Current"], ib)):
                r = reason(struct.unpack(f"<{P}d", b))
                if r is None and hashlib.sha256(b).digest() in seen[sid]:
                    r = "duplicate"
                if r:
                    why[sid] = r
            if why:
                for sid, r in why.items():
                    key = f"{material}:{sid}:{r}"
                    drops[key] = drops.get(key, 0) + 1
                continue
            for sid, b in ((SERIES["Voltage"], vb), (SERIES["Current"], ib)):
                seen[sid].add(hashlib.sha256(b).digest())
                expected[f"samples/{DATASET_ID}/{sid}/{material}_m{j:05d}.bin"] = (sid, material, j, b)
        print(f"verify: derived {fname} measurements={n}")

    if set(expected) != set(by_path):
        extra = sorted(set(by_path) - set(expected))[:3]
        missing = sorted(set(expected) - set(by_path))[:3]
        fail(f"sample set mismatch: extra={extra} missing={missing}")

    per = {}
    dominated = 0
    low_distinct = 0
    for rel, (sid, material, j, b) in expected.items():
        r = by_path[rel]
        if r["series_id"] != sid or r.get("material") != material or r.get("measurement_index") != j:
            fail(f"{rel}: index identity mismatch")
        data = (root / rel).read_bytes()
        if data != b:
            fail(f"{rel}: bytes differ from re-derived column")
        if hashlib.sha256(data).hexdigest() != r.get("sha256"):
            fail(f"{rel}: sha256 mismatch")
        vals = struct.unpack(f"<{P}d", data)
        if (min(vals), max(vals)) != (r.get("min"), r.get("max")):
            fail(f"{rel}: min/max mismatch")
        counts = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        if len(counts) < 16:
            low_distinct += 1
        if max(counts.values()) > P // 2:
            dominated += 1
        if j % 50 == 0:
            rng = max(vals) - min(vals)
            tv_samples[sid].append(sum(abs(vals[i + 1] - vals[i]) for i in range(P - 1)) / rng)
        c = per.setdefault(sid, [0, 0])
        c[0] += 1
        c[1] += len(data)
    if low_distinct or dominated:
        fail(f"degenerate samples: {low_distinct} with <16 distinct values, {dominated} dominated by one value")
    for sid, xs in tv_samples.items():
        xs.sort()
        med = xs[len(xs) // 2]
        print(f"verify: {sid} median TV/range={med:.3f}")
        if med > 10.0:
            fail(f"{sid}: columns not smooth single cycles (median TV/range {med:.2f})")

    # Orphan sample files on disk.
    for sid in SERIES.values():
        d = root / "samples" / DATASET_ID / sid
        on_disk = {f"samples/{DATASET_ID}/{sid}/{p.name}" for p in d.iterdir()}
        orphans = on_disk - set(expected)
        if orphans:
            fail(f"orphan sample files in {d}: {sorted(orphans)[:3]}")

    man = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    for s in man["series"]:
        if s.get("role") != "primary":
            continue
        c = per.get(s["id"], [0, 0])
        if (s["sample_count"], s["total_size_bytes"]) != tuple(c):
            fail(f"manifest {s['id']}: sample_count/total_size {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {c[0]}/{c[1]}")
    for sid, c in sorted(per.items()):
        print(f"verify: {sid} samples={c[0]} bytes={c[1]}")
    print(f"verify: drops={drops if drops else 'none'}")
    print("verify: OK")


if __name__ == "__main__":
    main()
