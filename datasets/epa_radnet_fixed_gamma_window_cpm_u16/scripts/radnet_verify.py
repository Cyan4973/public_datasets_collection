#!/usr/bin/env python3
"""Independent verifier for epa_radnet_fixed_gamma_window_cpm_u16.

Re-derives every kept station-year from the downloaded zips with a separate
parser (Decimal integrality, struct packing), re-applies the same row and
station-year policy, and compares byte-for-byte against the built samples,
the sample index and the manifest counts. Rejects constant/degenerate output.
"""
from __future__ import annotations

import argparse
import calendar
import collections
import csv
import decimal
import io
import json
import math
import re
import statistics
import struct
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "epa_radnet_fixed_gamma_window_cpm_u16"
SERIES = {"R02": "radnet_gamma_r02_cpm_u16", "R05": "radnet_gamma_r05_cpm_u16"}
COLUMN = {"R02": "GAMMA COUNT RATE R02 (CPM)", "R05": "GAMMA COUNT RATE R05 (CPM)"}
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def canon(h: str) -> str:
    return re.sub(r"\s+", " ", h.lstrip("﻿")).strip().upper()


def to_count(field: str):
    """Return int in 1..65535, or None when the row must be dropped."""
    s = field.strip()
    if not s:
        return None
    try:
        d = decimal.Decimal(s)
    except decimal.InvalidOperation:
        return None
    if not d.is_finite() or d != d.to_integral_value():
        return None
    v = int(d)
    if v <= 0 or v > 65535:
        return None
    return v


def derive(raw: bytes, year: int) -> dict[str, list[int]]:
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8-sig"))))
    head = [canon(h) for h in rows[0]]
    i_t = head.index("SAMPLE COLLECTION TIME")
    i_s = head.index("STATUS")
    i_c = {ch: head.index(COLUMN[ch]) for ch in SERIES}
    out = {ch: [] for ch in SERIES}
    prefix = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4}) (\d{1,2}):(\d{1,2}):(\d{1,2})")
    for rec in rows[1:]:
        if not any(f.strip() for f in rec) or len(rec) < len(head):
            continue
        if rec[i_s].strip().upper() != "APPROVED":
            continue
        m = prefix.fullmatch(rec[i_t].strip())
        if not m or int(m.group(3)) != year:
            continue
        mo, dd, hh, mi, ss = (int(m.group(k)) for k in (1, 2, 4, 5, 6))
        if not (1 <= mo <= 12 and 1 <= dd <= calendar.monthrange(year, mo)[1] and hh < 24 and mi < 60 and ss < 60):
            continue
        vals = {ch: to_count(rec[i_c[ch]]) for ch in SERIES}
        if any(v is None for v in vals.values()):
            continue
        for ch, v in vals.items():
            out[ch].append(v)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--expect-sources", type=int, default=140, help="self-test only")
    args = ap.parse_args()
    root = Path(args.data_root)
    zips = root / "downloads" / DATASET_ID / "zips"
    samples = root / "samples" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    p = stats["parameters"]
    if (p["min_year"], p["min_values"], p["shape_tol"], p["station_tol"], p["min_distinct"]) != (2012, 2000, 1.25, 1.5, 20):
        fail(f"unexpected build parameters {p}")

    with open(args.sources, encoding="utf-8") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    if len(sources) != args.expect_sources:
        fail(f"sources.tsv must list {args.expect_sources} zips")

    # Re-derive every eligible station-year.
    cand = {}
    for src in sources:
        z = zips / src["filename"]
        if z.stat().st_size != int(src["size_bytes"]):
            fail(f"size drift {z}")
        own = "_".join(t for t in re.split(r"[^A-Z0-9]", src["station_key"].upper()) if t)
        with zipfile.ZipFile(z) as zf:
            # Selection rule (independent re-implementation): drop members of a
            # different station (misfiled), then per year prefer the member
            # without a ' (N)' copy suffix, else the lowest N.
            pick = {}
            for name in zf.namelist():
                base = name.split("/")[-1]
                if name.endswith("/") or name.startswith("__MACOSX/") or base.startswith("._") or not base.lower().endswith(".csv"):
                    continue
                m = re.fullmatch(r"(.+?)_(\d{4})(?: \((\d+)\))?\.csv", base)
                if m is None:
                    fail(f"unexpected member {name} in {z.name}")
                # Same stem sanitization as the build (MN_ST._PAUL -> MN_ST_PAUL).
                station_part = "_".join(t for t in re.split(r"[^A-Z0-9]", m.group(1).upper()) if t)
                if not station_part:
                    fail(f"empty station stem in {name}")
                if station_part != own:
                    continue
                year = int(m.group(2))
                rank = int(m.group(3)) if m.group(3) else 0
                if year in pick and pick[year][0] == rank:
                    fail(f"ambiguous members for {station_part} {year} in {z.name}")
                if year not in pick or rank < pick[year][0]:
                    pick[year] = (rank, name, station_part)
            for year, (_, name, station_part) in sorted(pick.items()):
                if year < 2012:
                    continue
                stem = f"{station_part}_{year}"
                if stem in cand:
                    fail(f"duplicate station-year {stem}")
                vals = derive(zf.read(name), year)
                cand[stem] = {"station": src["station_key"], "vals": vals}
    elig = {s: c for s, c in cand.items() if len(c["vals"]["R02"]) >= 2000}
    med = {s: {ch: statistics.median(c["vals"][ch]) for ch in SERIES} for s, c in elig.items()}
    q = {s: med[s]["R05"] / med[s]["R02"] for s in elig}
    qn = statistics.median(q.values())
    if not math.isclose(qn, stats["network_q_median"], rel_tol=1e-12):
        fail(f"network q mismatch {qn} vs {stats['network_q_median']}")
    after_a = {s for s in elig if abs(math.log(q[s] / qn)) <= math.log(1.25)}
    stations = collections.defaultdict(set)
    for s in after_a:
        stations[elig[s]["station"]].add(s)
    keep = set()
    for st, members in stations.items():
        for s in members:
            others = members - {s}
            ok = True
            for ch in SERIES:
                if others:
                    ref = statistics.median(med[o][ch] for o in others)
                    r = med[s][ch] / ref
                    ok &= (1 / 1.5) <= r <= 1.5
            if ok and all(len(set(elig[s]["vals"][ch])) >= 20 for ch in SERIES):
                keep.add(s)
    if not keep:
        fail("no station-years kept")

    # Compare to built samples and index.
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {}
    for row in index:
        missing = INDEX_KEYS - row.keys()
        if missing:
            fail(f"index row lacks {missing}")
        if row["dataset_id"] != DATASET_ID or row["numeric_kind"] != "uint" or row["bit_width"] != 16 \
                or row["endianness"] != "little" or row["element_size_bytes"] != 2:
            fail(f"bad index typing {row}")
        if row["sample_path"] in by_path:
            fail(f"duplicate index path {row['sample_path']}")
        by_path[row["sample_path"]] = row
    expected_paths = set()
    totals = collections.defaultdict(lambda: [0, 0])
    for ch, sid in SERIES.items():
        on_disk = {f"samples/{DATASET_ID}/{sid}/{f.name}" for f in (samples / sid).glob("*.bin")}
        want = {f"samples/{DATASET_ID}/{sid}/{s}.bin" for s in keep}
        if on_disk != want:
            fail(f"{sid}: sample set differs: extra={sorted(on_disk - want)[:5]} missing={sorted(want - on_disk)[:5]}")
        expected_paths |= want
        for s in sorted(keep):
            rel = f"samples/{DATASET_ID}/{sid}/{s}.bin"
            vals = elig[s]["vals"][ch]
            blob = struct.pack(f"<{len(vals)}H", *vals)
            if (root / rel).read_bytes() != blob:
                fail(f"byte mismatch {rel}")
            row = by_path.get(rel)
            if row is None or row["series_id"] != sid or row["value_count"] != len(vals) \
                    or row["sample_size_bytes"] != len(blob) or row.get("min") != min(vals) or row.get("max") != max(vals):
                fail(f"index mismatch {rel}: {row}")
            if len(vals) < 1000 or min(vals) == max(vals) or statistics.pstdev(vals) <= 0:
                fail(f"degenerate sample {rel}")
            totals[sid][0] += 1
            totals[sid][1] += len(blob)
    if set(by_path) != expected_paths:
        fail("index lists paths that are not expected samples")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if sorted(s["id"] for s in primaries) != sorted(SERIES.values()):
        fail("manifest primary series ids differ")
    for s in primaries:
        c, b = totals[s["id"]]
        if s["sample_count"] != c or s["total_size_bytes"] != b:
            fail(f"manifest counts for {s['id']}: manifest=({s['sample_count']},{s['total_size_bytes']}) realized=({c},{b})")
    total = sum(b for _, b in totals.values())
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(json.dumps({"verify": "ok", "station_years": len(keep),
                      "stations": len({elig[s]['station'] for s in keep}),
                      "series": {k: {"samples": v[0], "bytes": v[1]} for k, v in totals.items()},
                      "network_q": qn}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
