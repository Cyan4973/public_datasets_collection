#!/usr/bin/env python3
"""Independent verification of the BARRIER FX samples.

Re-decodes every UDS member of every pinned zip with a separate
implementation (struct.unpack_from over the 512-byte record stream; no use of
uds1992.py or build_samples.py), re-applies the same selection and
missing-value policy, and checks the emitted samples, index and manifest.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import tomllib
import zipfile

DATASET_ID = "nhtsa_vehdb_ncap_barrier_loadcell_force_f32"
SERIES_ID = "barrier_fx_f32"
N_POINTS = 3300
PEAK_MIN_N = 500.0
ABS_MAX_N = 1.0e6


def txt(b: bytes) -> str:
    return b.decode("latin-1").strip(" \x00")


def decode(raw: bytes, test_no: int):
    """Return (row, col, values) for a kept curve, ('skip', reason) otherwise."""
    if len(raw) % 512 or raw[:12] != b"UDS-1992    " or raw[512:524] != b"CURVE HDR   ":
        return ("skip", "unparseable_member")
    order = {b"SUN ": ">", b"IEEE": "<"}.get(raw[26:30])
    if order is None:
        return ("skip", "unparseable_member")
    c = 512
    m = re.fullmatch(r"LOAD CELL ROW (\d+) COLUMN (\d+)", txt(raw[c + 42:c + 72]))
    if not (txt(raw[c + 86:c + 88]) == "XG" and txt(raw[c + 88:c + 108]) == "FORCE" and m):
        return ("skip", "not_load_cell_fx")
    if struct.unpack_from(order + "i", raw, 49)[0] != test_no:
        return ("skip", "test_number_mismatch")
    if txt(raw[c + 108:c + 128]) != "NEWTONS" or txt(raw[c + 148:c + 168]) != "SECONDS":
        return ("skip", "units")
    if txt(raw[c + 372:c + 444]) != "ADVANCED RESEARCH LOAD CELL BARRIER":
        return ("skip", "barrier_comment")
    if txt(raw[c + 208:c + 278]).rstrip(" ,") != "BARRIER FX":
        return ("skip", "annotated_comment")
    if txt(raw[c + 168:c + 188]) != "AS MEASURED":
        return ("skip", "status_not_as_measured")
    first, last, incr = struct.unpack_from(order + "iif", raw, c + 278)
    if (first, last) != (-300, 2999) or struct.pack(">f", incr) != bytes.fromhex("38d1b717"):
        return ("skip", "window_or_rate")
    n = last - first + 1
    nrec = len(raw) // 512 - 2
    need = (n + 124) // 125
    if not (nrec == need or (nrec == need + 1 and n % 125 == 0)):
        return ("skip", "data_layout")
    vals = []
    for r in range(nrec):
        off = 1024 + 512 * r
        if raw[off:off + 12] != b"Y DATA      ":
            return ("skip", "data_layout")
        vals.extend(struct.unpack_from(order + "125f", raw, off + 12))
    for k in range(n, nrec * 125):  # unused slots must be all-zero bytes
        off = 1024 + 512 * (k // 125) + 12 + 4 * (k % 125)
        if raw[off:off + 4] != b"\0\0\0\0":
            return ("skip", "data_layout")
    vals = vals[:n]
    if len(vals) != N_POINTS:
        return ("skip", "value_count")
    if any(not math.isfinite(x) for x in vals):
        return ("skip", "non_finite")
    peak = max(abs(x) for x in vals)
    if peak > ABS_MAX_N:
        return ("skip", "implausible_magnitude")
    if min(vals) == max(vals):
        return ("skip", "constant")
    if peak < PEAK_MIN_N:
        return ("skip", "baseline_only_peak_below_500N")
    return (int(m.group(1)), int(m.group(2)), vals)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    ddir = root / "downloads" / DATASET_ID
    with open(args.sources, encoding="utf-8", newline="") as fh:
        sources = sorted(csv.DictReader(fh, delimiter="\t"), key=lambda r: int(r["test_no"]))
    index = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if len(on_disk) != len(index):
        raise SystemExit(f"{len(on_disk)} sample files vs {len(index)} index rows")

    seen = set()
    excluded = collections.Counter()
    agg = hashlib.sha256()
    total_bytes = 0
    for src in sources:
        t = int(src["test_no"])
        kept = []
        with zipfile.ZipFile(ddir / "uds" / src["filename"]) as zf:
            for name in sorted(n for n in zf.namelist() if n.lower().endswith(".uds")):
                res = decode(zf.read(name), t)
                if res[0] == "skip":
                    if res[1] != "not_load_cell_fx":
                        excluded[res[1]] += 1
                    continue
                kept.append(res)
        for row, col, vals in sorted(kept, key=lambda k: (k[0], k[1])):
            fname = f"v{t:05d}_r{row:02d}c{col:02d}.f32"
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{fname}"
            if rel in seen:
                raise SystemExit(f"duplicate cell {rel}")
            seen.add(rel)
            rec = by_path.get(rel)
            if rec is None:
                raise SystemExit(f"qualifying curve missing from index: {rel}")
            expect = struct.pack("<%df" % len(vals), *vals)
            got = (root / rel).read_bytes()
            if got != expect:
                raise SystemExit(f"sample bytes differ from source curve: {rel}")
            stored = struct.unpack("<%df" % len(vals), got)
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(got), "value_count": N_POINTS, "test_no": t,
                "cell_row": row, "cell_column": col, "min": min(stored), "max": max(stored),
                "sha256": hashlib.sha256(got).hexdigest(),
                "distinct_values": len(set(stored)),
            }
            for k, v in checks.items():
                if rec.get(k) != v:
                    raise SystemExit(f"{rel}: index field {k}={rec.get(k)!r} expected {v!r}")
            if rec["min"] == rec["max"] or len(set(stored)) < 2:
                raise SystemExit(f"{rel}: constant series")
            agg.update(f"{fname}\t{checks['sha256']}\n".encode())
            total_bytes += len(got)
    if seen != set(by_path):
        raise SystemExit(f"index has {len(set(by_path) - seen)} rows not re-derived from source")

    stats = json.loads((root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    if stats["aggregate_sha256"] != agg.hexdigest():
        raise SystemExit("aggregate sha256 differs from build_stats.json")
    if dict(excluded) != stats["excluded"]:
        raise SystemExit(f"exclusion tallies differ: verify={dict(excluded)} build={stats['excluded']}")

    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest sample_count/total_size_bytes ({series['sample_count']}, "
                         f"{series['total_size_bytes']}) != realized ({len(index)}, {total_bytes})")
    tests_with = len({r["test_no"] for r in index})
    print(json.dumps({"verify": "ok", "samples": len(index), "tests_with_samples": tests_with,
                      "total_size_bytes": total_bytes, "values": len(index) * N_POINTS,
                      "excluded": dict(excluded), "aggregate_sha256": agg.hexdigest()}, indent=1))


if __name__ == "__main__":
    main()
