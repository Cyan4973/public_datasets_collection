#!/usr/bin/env python3
"""Independent verifier for pride_maxquant_proteingroups_run_intensity_i64.

Re-parses every pinned proteinGroups.txt with the csv module (build uses raw
byte splitting), re-applies the column/row/missing-value policy written out
separately here, and checks sample bytes, index rows and manifest totals.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import statistics
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "pride_maxquant_proteingroups_run_intensity_i64"
SERIES_ID = "proteingroup_run_intensity_i64"
csv.field_size_limit(1 << 30)


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def expected_block(path: Path) -> tuple[list[int], int] | None:
    """Column-major kept intensities, or None when the project is excluded
    because some kept cell is not exact integer text."""
    text = path.read_bytes().decode("latin-1")
    if text.startswith("\u00ef\u00bb\u00bf"):
        text = text[3:]
    rdr = csv.reader(io.StringIO(text, newline=""), delimiter="\t", quoting=csv.QUOTE_NONE)
    header = [h.strip() for h in next(rdr)]
    for h in header:
        if re.match(r"Reporter intensity", h) or re.match(r"Ratio ./.", h) or re.fullmatch(r"Intensity [LMH](?: .*)?", h):
            fail(f"{path}: labeled column {h!r}")
    named = [j for j, h in enumerate(header) if re.fullmatch(r"Intensity .+", h)]
    cols = named if named else [j for j, h in enumerate(header) if h == "Intensity"]
    if not cols:
        fail(f"{path}: no Intensity columns")
    flag_names = {"Reverse", "Potential contaminant", "Contaminant", "Only identified by site"}
    flags = [j for j, h in enumerate(header) if h in flag_names]
    if "Reverse" not in header:
        fail(f"{path}: no Reverse column")
    per_col: list[list[int]] = [[] for _ in cols]
    for row in rdr:
        if row == []:
            continue
        if len(row) != len(header):
            fail(f"{path}: ragged row ({len(row)} vs {len(header)})")
        if "+" in (row[j].strip() for j in flags):
            continue
        for k, j in enumerate(cols):
            s = row[j].strip()
            if not (s.isascii() and s.isdigit()):
                return None
            v = int(s)
            if v >= 1 << 63:
                return None
            per_col[k].append(v)
    vals = [v for c in per_col for v in c]
    if not vals or len(set(vals)) < 2:
        fail(f"{path}: empty or constant intensity block")
    return vals, len(cols)


def main() -> None:
    kv = dict(zip(sys.argv[1::2], sys.argv[2::2]))
    root = Path(kv["--data-root"])
    manifest = tomllib.load(open(kv["--manifest"], "rb"))
    projects = []
    for line in open(kv["--projects"], encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        acc, size, rel, runs, _inst, _pub = line.rstrip("\n").split("\t")
        projects.append((acc, int(size), int(runs)))
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = {}
    for line in open(idx_path, encoding="utf-8"):
        r = json.loads(line)
        index[r["accession"]] = r
    seen = set()
    emitted, excluded = [], []
    for acc, size, runs in projects:
        src = root / "downloads" / DATASET_ID / acc / "proteinGroups.txt"
        if src.stat().st_size != size:
            fail(f"{acc}: source size changed")
        res = expected_block(src)
        if res is None:
            excluded.append(acc)
            if acc in index:
                fail(f"{acc}: table with non-integer intensity cells was emitted")
            continue
        vals, ncol = res
        if ncol != runs:
            fail(f"{acc}: {ncol} intensity columns, pinned {runs}")
        blob = b"".join(struct.pack("<q", v) for v in vals)
        digest = hashlib.md5(blob).hexdigest()
        if digest in seen:
            if acc in index:
                fail(f"{acc}: duplicate intensity block was emitted")
            continue
        seen.add(digest)
        r = index.get(acc)
        if r is None:
            fail(f"{acc}: missing from index")
        sample = root / r["sample_path"]
        got = sample.read_bytes()
        if got != blob:
            fail(f"{acc}: sample bytes differ from independent re-derivation")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(blob), "value_count": len(vals), "runs": ncol,
            "min": min(vals), "max": max(vals), "zero_count": vals.count(0),
            "count_ge_2p32": sum(v >= 1 << 32 for v in vals),
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{acc}: index {k}={r.get(k)!r}, expected {v!r}")
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{acc}.bin":
            fail(f"{acc}: unexpected sample_path {r['sample_path']}")
        emitted.append((acc, len(vals), len(blob), r["zero_count"], r["count_ge_2p32"]))
    if set(index) != {e[0] for e in emitted}:
        fail(f"index has extra rows: {sorted(set(index) - {e[0] for e in emitted})}")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(f"{e[0]}.bin" for e in emitted):
        fail("sample directory does not match index")
    shas = [index[e[0]]["sha256"] for e in emitted]
    if len(set(shas)) != len(shas):
        fail("byte-duplicate samples")
    stats = json.load(open(root / "filtered" / DATASET_ID / "project_stats.json"))
    if sorted(x["accession"] for x in stats if x["status"] == "excluded_non_integer") != sorted(excluded):
        fail("build exclusion list differs from independent re-derivation")
    n = len(emitted)
    if n < 50:
        fail(f"only {n} projects emitted")
    tot_vals = sum(e[1] for e in emitted)
    tot_bytes = sum(e[2] for e in emitted)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != n or s["total_size_bytes"] != tot_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {n}/{tot_bytes}")
    med = statistics.median(e[1] for e in emitted)
    zf = sum(e[3] for e in emitted) / tot_vals
    if tot_vals < 10_000 or med < 1_000:
        fail(f"below floor: values={tot_vals} median={med}")
    if zf > 0.8:
        fail(f"degenerate: zero fraction {zf:.3f}")
    print(f"verify ok: samples={n} values={tot_vals} bytes={tot_bytes} median_values={med} "
          f"zero_frac={zf:.4f} ge2^32={sum(e[4] for e in emitted)} excluded_non_integer={len(excluded)}")


if __name__ == "__main__":
    main()
