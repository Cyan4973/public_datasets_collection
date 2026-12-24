#!/usr/bin/env python3
"""Independent verification of the MeteoSwiss hourly pollen uint16 samples.

Re-derives every sample from the downloaded CSVs with a separate parser
(plain str.split, digit-slice timestamps, struct packing), applying the same
policy as pollen.py: 2023-01-01 00:00..2025-12-31 23:00 window, empty cells
dropped and counted (missing_dropped), hours without a row counted
(hours_without_row = 26,304 - rows in window), negative-integer sentinel cells dropped and counted (<= 10 per file), non-digit or > 65535 values fatal, no imputation. Then compares
bytes, sha256, the index fields (incl. nonzero_count, missing_dropped,
hours_without_row, negative_dropped) and the manifest totals, and rejects constant
or near-empty (< 50 non-zero values) samples.
"""
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "meteoswiss_ogd_pollen_hourly_airborne_concentration_u16"
SERIES_ID = "pollen_hourly_grains_per_m3_u16"
PARAMS = ["kaalnuh0", "kabetuh0", "kacoryh0", "kafaguh0", "kafraxh0", "kaquerh0", "khpoach0"]
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def ts_key(s):
    # 'dd.mm.yyyy HH:MM' -> sortable integer yyyymmddHHMM
    if len(s) != 16 or s[2] != "." or s[5] != "." or s[10] != " " or s[13] != ":":
        raise SystemExit(f"bad timestamp {s!r}")
    return int(s[6:10] + s[3:5] + s[0:2] + s[11:13] + s[14:16])


LO, HI = 202301010000, 202512312300
WINDOW_HOURS = (365 + 366 + 365) * 24  # 2023-01-01 00:00 .. 2025-12-31 23:00 = 26,304


def rederive(path, stn):
    lines = path.read_bytes().decode("latin-1").split("\n")
    header = lines[0].rstrip("\r").split(";")
    pos = {h: i for i, h in enumerate(header)}
    out = {p: [] for p in PARAMS}
    neg = {p: 0 for p in PARAMS}
    miss = {p: 0 for p in PARAMS}
    rows_in = 0
    prev = -1
    for raw in lines[1:]:
        line = raw.rstrip("\r")
        if not line:
            continue
        f = line.split(";")
        assert len(f) == 9, (path.name, line)
        assert f[pos["station_abbr"]] == stn, (path.name, line)
        k = ts_key(f[pos["reference_timestamp"]])
        assert k > prev, (path.name, line)
        prev = k
        if not (LO <= k <= HI):
            continue
        rows_in += 1
        for p in PARAMS:
            c = f[pos[p]]
            if c == "":
                miss[p] += 1
                continue
            if c.startswith("-") and c[1:].isascii() and c[1:].isdigit():
                neg[p] += 1
                continue
            assert c.isascii() and c.isdigit() and int(c) <= 65535, (path.name, p, c)
            out[p].append(int(c))
    assert sum(neg.values()) <= 10, (path.name, neg)
    return out, neg, miss, WINDOW_HOURS - rows_in


def main(data_root, manifest_path):
    data_root = Path(data_root)
    dl = data_root / "downloads" / DATASET_ID
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    plan_lines = (dl / "plan.tsv").read_text().splitlines()
    plan = [l.split("\t") for l in plan_lines[1:] if l.strip()]
    expected_paths = {f"samples/{DATASET_ID}/{SERIES_ID}/{stn}_{p}.bin" for stn, *_ in plan for p in PARAMS}
    got_paths = {r["sample_path"] for r in rows}
    if got_paths != expected_paths or len(rows) != len(expected_paths):
        raise SystemExit(f"index paths mismatch: missing={sorted(expected_paths - got_paths)[:5]} extra={sorted(got_paths - expected_paths)[:5]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != expected_paths:
        raise SystemExit(f"sample directory mismatch: extra={sorted(on_disk - expected_paths)[:5]}")
    by_path = {r["sample_path"]: r for r in rows}

    for stn, name, sha, _size in plan:
        path = dl / "hourly" / name
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise SystemExit(f"{name}: source sha256 changed")
        cols, neg, miss, no_row = rederive(path, stn)
        for p in PARAMS:
            vals = cols[p]
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stn}_{p}.bin"
            r = by_path[rel]
            for k in REQUIRED:
                if k not in r:
                    raise SystemExit(f"{rel}: index lacks {k}")
            blob = struct.pack(f"<{len(vals)}H", *vals)
            disk = (data_root / rel).read_bytes()
            if disk != blob:
                raise SystemExit(f"{rel}: bytes differ from re-derivation")
            nz = sum(1 for v in vals if v)
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(blob), "value_count": len(vals),
                "sha256": hashlib.sha256(blob).hexdigest(), "station_abbr": stn,
                "parameter_shortname": p, "min": min(vals), "max": max(vals),
                "zero_fraction": round((len(vals) - nz) / len(vals), 6),
                "nonzero_count": nz,
                "negative_dropped": neg[p],
                "missing_dropped": miss[p],
                "hours_without_row": no_row,
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    raise SystemExit(f"{rel}: index {k}={r.get(k)!r} expected {v!r}")
            if len(vals) < 1000 or len(set(vals)) < 2 or nz < 50:
                raise SystemExit(f"{rel}: degenerate (n={len(vals)}, distinct={len(set(vals))}, nonzero={nz})")

    m = tomllib.loads(Path(manifest_path).read_text())
    prim = [s for s in m["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    s = prim[0]
    n, b = len(rows), sum(r["sample_size_bytes"] for r in rows)
    if s["sample_count"] != n or s["total_size_bytes"] != b:
        raise SystemExit(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {n}/{b}")
    vals_total = sum(r["value_count"] for r in rows)
    med = sorted(r["value_count"] for r in rows)[n // 2]
    if vals_total < 10000 or med < 1000:
        raise SystemExit(f"below floor: values={vals_total} median={med}")
    print(f"verify_ok samples={n} values={vals_total} bytes={b} median_values={med}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
