#!/usr/bin/env python3
"""Independent verifier for pds_msl_chemcam_libs_ccs_calibrated_spectra_f64.

Does not import scripts/ccs.py. Re-parses every downloaded CCS product with
the csv module and its own header regexes, re-derives the expected sample
bytes with struct, and checks them against the emitted sample files, the
index, the build summary and the manifest totals. Rejects constant or
degenerate samples and samples whose decimals would fit float32.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

DID = "pds_msl_chemcam_libs_ccs_calibrated_spectra_f64"
SID = "chemcam_ccs_shot_spectra_f64"
GRID_SHA = "3e509122b9c6504105376e0c21a4085beb35db5651343c0ca8ee87d34c2c74c6"
KEY_RE = re.compile(r"^#\s*([A-Z_]+)(?:\s+FLOAT)?\s*=\s*(.*?)\s*$")
REAL_RE = re.compile(r"^-?[0-9]*\.[0-9]*(?:e[+-][0-9]{2,3})?$")
PINNED = {"CONTINUUMUVMIN": 6, "CONTINUUMVISMIN": 6, "CONTINUUMVNIREND": 3, "CONTINUUMVNIRMIN": 5,
          "DNOISEITER": 10, "DNOISESIG": 3, "MATCHEDFILTER": 2}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def reparse(raw: bytes, name: str) -> tuple[dict, int, list[float]]:
    text = raw.decode("ascii")
    recs = list(csv.reader(io.StringIO(text, newline="")))
    head = [rec for rec in recs if rec and rec[0].startswith("#")]
    data = [rec for rec in recs if rec and not rec[0].startswith("#")]
    if len(head) != 17 or recs[:17] != head:
        fail(f"{name}: header rows")
    keys = {}
    for rec in head[:16]:
        m = KEY_RE.match(rec[0])
        if not m:
            fail(f"{name}: header row {rec[0]!r}")
        keys[m.group(1)] = m.group(2)
    n = int(keys["NSHOTS"])
    names = [c.strip() for c in head[16]]
    names[0] = names[0].lstrip("#").strip()
    if names != ["wave"] + ["shot%d" % i for i in range(1, n + 1)] + ["median", "mean"]:
        fail(f"{name}: column row")
    if keys.get("SOFTWARE_NAME") != "CCOPS" or keys.get("SOFTWARE_VERSION_ID") != "3.1":
        fail(f"{name}: not a CCOPS 3.1 product")
    for k, v in PINNED.items():
        if float(keys[k]) != v:
            fail(f"{name}: processing parameter {k}={keys[k]}")
    t = keys["TARGET"].lower().replace("_", " ").replace("-", " ")
    if t.startswith(("cal target", "caltarget", "ccct")) or float(keys["DISTT"]) < 1700:
        fail(f"{name}: calibration-target observation")
    if len(data) != 6144:
        fail(f"{name}: {len(data)} data rows")
    waves, cols = [], [[] for _ in range(n)]
    for rec in data:
        rec = [c.strip() for c in rec]
        if len(rec) != n + 3 or not all(REAL_RE.match(c) for c in rec):
            fail(f"{name}: malformed data row")
        waves.append(rec[0])
        for i in range(n):
            cols[i].append(rec[1 + i])
    if hashlib.sha256("\n".join(waves).encode()).hexdigest() != GRID_SHA:
        fail(f"{name}: wavelength grid differs from the pinned 6144-channel grid")
    strings = [s for col in cols for s in col]
    return keys, n, strings


def main() -> int:
    data_dir, recipe_dir = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ms = series[0]
    rows = list(csv.DictReader(open(recipe_dir / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    index = [json.loads(line) for line in open(data_dir / "index" / DID / "samples.jsonl", encoding="utf-8")]
    summary = json.loads((data_dir / "filtered" / DID / "build_summary.json").read_text(encoding="utf-8"))
    dropped = set(summary.get("dropped", []))
    if dropped:
        fail("build dropped products; the policy has no drop rule")
    if len(index) != len(rows):
        fail(f"index rows {len(index)} != sources {len(rows)}")
    sdir = data_dir / "samples" / DID / SID
    on_disk = sorted(p.name for p in sdir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in index):
        fail("sample directory does not match the index")
    total_bytes = total_values = 0
    f32_hits = f32_tested = 0
    sols, shots = [], {}
    for r, ix in zip(rows, index):
        name = r["csv_filename"]
        keys, n, strings = reparse((data_dir / "downloads" / DID / name).read_bytes(), name)
        vals = [float(s) for s in strings]
        if any(not math.isfinite(v) for v in vals):
            fail(f"{name}: non-finite value")
        expect = struct.pack("<%dd" % len(vals), *vals)
        got = (data_dir / ix["sample_path"]).read_bytes()
        if got != expect:
            fail(f"{name}: sample bytes differ from the independent re-derivation")
        want = {"dataset_id": DID, "series_id": SID, "numeric_kind": "float", "bit_width": 64,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(expect), "value_count": len(vals), "nshots": n,
                "sha256": hashlib.sha256(expect).hexdigest(), "min": min(vals), "max": max(vals),
                "source_md5": r["md5"], "sol": int(r["sol"])}
        for k, v in want.items():
            if ix.get(k) != v:
                fail(f"{name}: index field {k}={ix.get(k)!r} expected {v!r}")
        if not ix["sample_path"].startswith(f"samples/{DID}/{SID}/") or Path(ix["sample_path"]).is_absolute():
            fail(f"{name}: sample_path")
        if hashlib.md5((data_dir / "downloads" / DID / name).read_bytes()).hexdigest() != r["md5"]:
            fail(f"{name}: MD5 differs from the volume manifest value")
        distinct = len(set(vals))
        if min(vals) == max(vals) or distinct < 1000 or distinct < len(vals) // 4:
            fail(f"{name}: degenerate sample (distinct={distinct} of {len(vals)})")
        zero_share = sum(1 for v in vals if v == 0.0) / len(vals)
        if zero_share > 0.5:
            fail(f"{name}: {zero_share:.2%} zeros")
        # float32 honesty: would the published 8-significant-digit decimal
        # survive a float32 round trip? (subsample of exponent-form strings)
        for s in strings[::37]:
            if "e" in s:
                f32 = struct.unpack("<f", struct.pack("<f", float(s)))[0]
                f32_tested += 1
                f32_hits += ("%.7e" % f32) == s
        total_bytes += len(expect)
        total_values += len(vals)
        sols.append(int(r["sol"]))
        shots[n] = shots.get(n, 0) + 1
    share = f32_hits / max(1, f32_tested)
    if share > 0.8:
        fail(f"float32 reproduces {share:.1%} of published decimals; float64 would be a widening")
    if ms["sample_count"] != len(index) or ms["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ms['sample_count']}/{ms['total_size_bytes']} != realized {len(index)}/{total_bytes}")
    if summary["samples"] != len(index) or summary["total_size_bytes"] != total_bytes:
        fail("build_summary totals differ")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    sizes = sorted(ix["value_count"] for ix in index)
    median = sizes[len(sizes) // 2]
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    out = {"dataset_id": DID, "samples": len(index), "total_size_bytes": total_bytes, "total_values": total_values,
           "median_values": median, "sol_range": [min(sols), max(sols)], "nshots": shots,
           "float32_reprint_share": round(share, 4), "float32_tested": f32_tested}
    (data_dir / "filtered" / DID / "verify_summary.json").write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(out, sort_keys=True))
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
