#!/usr/bin/env python3
"""Independent verification of the DHUMI80 uint8 samples.

Re-derives every station series from the local .csv.gz files with a separate
implementation (csv module over a gzip text stream, per-station bytearrays
keyed by NUM_POSTE), applying the same policy as dhumi80.py:
blank DHUMI80 dropped, QDHUMI80 == '2' dropped, Q in {0,1,9} kept, anything
else fatal, values must be integers 0..60, timestamps strictly increasing per
station within 2010010100..2019123123, stations kept when they have >= 8760
values, >= 20 distinct values and a mode share <= 0.90.
Then checks: the set of sample files equals the re-derived station set, each
file is byte-identical, every index row matches (fields, sizes, sha256,
min/max), manifest sample_count / total_size_bytes match, no sample is
constant or degenerate, and the repository floors hold.

usage: verify_dhumi80.py <data_root> <recipe_dir>
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import os
import statistics
import sys
import tomllib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

DATASET_ID = "meteofrance_base_hor_hourly_humidity_ge80_duration_min_u8"
SERIES_ID = "dhumi80_minutes_u8"


def rederive(args):
    path, dep = args
    series: dict[str, bytearray] = {}
    last: dict[str, int] = {}
    with gzip.open(path, "rb") as raw:
        text = io.TextIOWrapper(raw, encoding="latin-1", newline="")
        reader = csv.reader(text, delimiter=";", quoting=csv.QUOTE_NONE)
        header = next(reader)
        col = {name: k for k, name in enumerate(header)}
        a, b, c, d = col["NUM_POSTE"], col["AAAAMMJJHH"], col["DHUMI80"], col["QDHUMI80"]
        width = len(header)
        for row in reader:
            if not row:
                continue
            if len(row) != width:
                raise ValueError(f"{path}: row width {len(row)} != {width}")
            st = row[a]
            if not (len(st) == 8 and st.isdigit() and st[:len(dep)] == dep):
                raise ValueError(f"{path}: bad NUM_POSTE {st}")
            t = int(row[b])
            if not (2010010100 <= t <= 2019123123) or len(row[b]) != 10:
                raise ValueError(f"{path}: timestamp {row[b]} out of decade")
            if t <= last.get(st, 0):
                raise ValueError(f"{path}: station {st} timestamps not increasing at {t}")
            last[st] = t
            buf = series.setdefault(st, bytearray())
            val, q = row[c], row[d]
            if not val:
                continue
            if q == "2":
                continue
            if q not in ("0", "1", "9"):
                raise ValueError(f"{path}: station {st} quality code {q!r}")
            if not val.isdigit() or val != str(int(val)):
                raise ValueError(f"{path}: station {st} DHUMI80 {val!r} not a plain integer")
            x = int(val)
            if x > 60:
                raise ValueError(f"{path}: station {st} DHUMI80 {x} > 60")
            buf.append(x)
    out = {}
    for st, buf in series.items():
        n = len(buf)
        if n < 8760:
            continue
        h = Counter(buf)
        if len(h) < 20 or max(h.values()) > 0.90 * n:
            continue
        out[st] = bytes(buf)
    return out


def main() -> None:
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    manifest = tomllib.loads(open(os.path.join(recipe_dir, "manifest.toml"), encoding="utf-8").read())
    deps = [l.split("\t")[0] for l in open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8").read().splitlines()[1:] if l.strip()]
    hor = os.path.join(data_root, "downloads", DATASET_ID, "hor")
    jobs = [(os.path.join(hor, f"H_{dep}_2010-2019.csv.gz"), dep) for dep in deps]
    expected: dict[str, bytes] = {}
    with ProcessPoolExecutor(max_workers=max(1, min(8, os.cpu_count() or 2))) as ex:
        for part in ex.map(rederive, jobs):
            for st, v in part.items():
                if st in expected:
                    sys.exit(f"station {st} in two files")
                expected[st] = v

    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    files = sorted(os.listdir(sdir))
    want = sorted(f"station_{st}.bin" for st in expected)
    if files != want:
        extra = sorted(set(files) - set(want))[:5]
        missing = sorted(set(want) - set(files))[:5]
        sys.exit(f"sample set mismatch: extra={extra} missing={missing}")

    errors = []
    sizes = []
    for st, v in sorted(expected.items()):
        p = os.path.join(sdir, f"station_{st}.bin")
        with open(p, "rb") as f:
            got = f.read()
        if got != v:
            errors.append(f"{st}: bytes differ from re-derivation")
        if len(set(got)) < 2:
            errors.append(f"{st}: constant sample")
        sizes.append(len(got))

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    if len(rows) != len(expected):
        errors.append(f"index rows {len(rows)} != samples {len(expected)}")
    for r in rows:
        st = r.get("station_id")
        v = expected.get(st)
        if v is None:
            errors.append(f"index row for unknown station {st}"); continue
        want_row = {"dataset_id": DATASET_ID, "series_id": SERIES_ID,
                    "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/station_{st}.bin",
                    "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                    "element_size_bytes": 1, "sample_size_bytes": len(v), "value_count": len(v),
                    "min": min(v), "max": max(v), "distinct_values": len(set(v)),
                    "sha256": hashlib.sha256(v).hexdigest()}
        for k, val in want_row.items():
            if r.get(k) != val:
                errors.append(f"index {st}: {k}={r.get(k)!r} expected {val!r}")

    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        errors.append("manifest lacks the primary series")
    else:
        s = series[0]
        if s.get("sample_count") != len(expected):
            errors.append(f"manifest sample_count {s.get('sample_count')} != {len(expected)}")
        if s.get("total_size_bytes") != sum(sizes):
            errors.append(f"manifest total_size_bytes {s.get('total_size_bytes')} != {sum(sizes)}")

    total = sum(sizes)
    med = statistics.median(sizes) if sizes else 0
    if total < 10_000 or med < 1000:
        errors.append(f"below floor: total={total} median={med}")
    if total > 1_000_000_000:
        errors.append(f"primary output {total} exceeds 1 GB")
    agg = Counter()
    for v in expected.values():
        agg.update(v)
    if len(agg) != 61:
        errors.append(f"aggregate alphabet has {len(agg)} values, expected all of 0..60")
    if errors:
        sys.exit("verify failed:\n  " + "\n  ".join(errors[:50]))
    print(json.dumps({"verify": "ok", "samples": len(expected), "total_values": total,
                      "median_values": med, "min_values": min(sizes), "max_values": max(sizes),
                      "share0": round(agg[0] / total, 4), "share60": round(agg[60] / total, 4)}))


if __name__ == "__main__":
    main()
