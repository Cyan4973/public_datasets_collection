#!/usr/bin/env python3
"""Independent verifier for tii_wim2014_hgv_axle_load_spacing_u16.

Re-reads the pinned archive with its own row parser (bytes-level, no shared
code with tii_wim.py), re-derives every station-day sample for both series,
and checks byte identity, the sample index, manifest totals, the
missing-value policy (same row rules as the build) and degeneracy limits.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import json
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "tii_wim2014_hgv_axle_load_spacing_u16"
ARCHIVE = "wim-2014-gvw-over-3500.zip"
SITES = "wim-traffic-counters.dat"
MEMBER_PREFIX = "pvr-wim-2014-gvw-over-3500/"
MEMBER_COUNT = 4
SERIES_LOAD = "tii_wim_hgv_axle_load_kg_u16"
SERIES_SPACING = "tii_wim_hgv_axle_spacing_mm_u16"
MIN_VALUES = 1000
MAX_TOP_SHARE = 0.5
MIN_DISTINCT = 20
MAX_REJECT_FRACTION = 0.01
FIRST_DAY = datetime.date(2014, 1, 1)
END_DAY = datetime.date(2016, 1, 1)
FAULT_AXLE_COUNT = 5  # 5-axle artics: steer-to-drive spacing ~3800 mm everywhere
FAULT_MIN_N = 20
FAULT_BAND_MM = (3420, 4180)  # 3800 mm +/- 10%
MATLAB_EPOCH_OFFSET = 366  # MATLAB datenum - 366 == proleptic Gregorian ordinal


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def row_values(raw: bytes):
    """Return (site, date, datenum, lane, loads, spacings) or None for a malformed row."""
    parts = raw.split(b"\t")
    if len(parts) != 50:
        return None
    head = parts[0]
    whole, _, frac = head.partition(b".")
    if len(whole) != 6 or not whole.isdigit() or not whole.startswith(b"7") or (frac and not frac.isdigit()) or head.endswith(b"."):
        return None
    try:
        ints = [int(p) for p in parts[1:]]
    except ValueError:
        return None
    if any(not p.isdigit() for p in parts[1:]):
        return None
    datenum = float(head)
    date = datetime.date.fromordinal(int(datenum) - MATLAB_EPOCH_OFFSET)
    if not FIRST_DAY <= date < END_DAY:
        return None
    gvw, axles = ints[0], ints[2]
    block = ints[7:47]
    if axles < 2 or axles > 20:
        return None
    loads = block[0 : 2 * axles : 2]
    gaps = block[1 : 2 * axles : 2]
    if gaps[-1] != 0 or sum(block[2 * axles :]) != 0:
        return None
    gaps = gaps[:-1]
    if 0 in loads or 0 in gaps or max(loads + gaps) >= 1 << 16:
        return None
    if sum(loads) != gvw:
        return None
    return parts[49].decode(), date, datenum, ints[3], loads, gaps


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir)

    site_ids = set()
    for line in (downloads / SITES).read_text(encoding="utf-8").splitlines()[1:]:
        if line.strip():
            site_ids.add(line.split("\t")[7].strip())

    vehicles: dict[tuple[str, datetime.date], list] = collections.defaultdict(list)
    steer_gaps: dict[tuple[str, int, datetime.date], list] = collections.defaultdict(list)
    total = bad = 0
    with zipfile.ZipFile(downloads / ARCHIVE) as zf:
        members = sorted(n for n in zf.namelist() if n.startswith(MEMBER_PREFIX) and not n.endswith("/"))
        if len(members) != MEMBER_COUNT:
            fail(f"expected {MEMBER_COUNT} members, found {members}")
        position = 0
        for name in members:
            data = zf.read(name)
            for raw in data.split(b"\n"):
                raw = raw.rstrip(b"\r")
                if not raw:
                    continue
                total += 1
                position += 1
                parsed = row_values(raw)
                if parsed is None:
                    bad += 1
                    continue
                site, date, datenum, lane, loads, gaps = parsed
                if len(loads) == FAULT_AXLE_COUNT:
                    steer_gaps[(site, lane, date)].append(gaps[0])
                vehicles[(site, date)].append(
                    (datenum, position, b"".join(v.to_bytes(2, "little") for v in loads), b"".join(v.to_bytes(2, "little") for v in gaps))
                )
            del data
    print(f"rows={total} malformed={bad}")
    if total == 0 or bad > MAX_REJECT_FRACTION * total:
        fail(f"malformed rows {bad}/{total} exceed policy")
    if "200723" in site_ids:
        site_ids.add("20723")  # N07 Kilteel: rows say 20723, site list says 200723
    if not {s for s, _ in vehicles} <= site_ids:
        fail(f"unknown sites {sorted({s for s, _ in vehicles} - site_ids)}")

    faulty_days = set()
    for (site, lane, date), firsts in sorted(steer_gaps.items()):
        if len(firsts) < FAULT_MIN_N:
            continue
        ordered = sorted(firsts)
        half = len(ordered) // 2
        mid = ordered[half] if len(ordered) % 2 else (ordered[half - 1] + ordered[half]) / 2
        if mid < FAULT_BAND_MM[0] or mid > FAULT_BAND_MM[1]:
            faulty_days.add((site, date))
            print(f"calibration_fault site={site} lane={lane} date={date} median={mid} n={len(firsts)}")
    steer_gaps.clear()

    expected: dict[str, dict[str, tuple[bytes, int]]] = {SERIES_LOAD: {}, SERIES_SPACING: {}}
    fault_dropped = 0
    for (site, date), rows in vehicles.items():
        rows.sort(key=lambda r: (r[0], r[1]))
        load_payload = b"".join(r[2] for r in rows)
        gap_payload = b"".join(r[3] for r in rows)
        if len(gap_payload) // 2 < MIN_VALUES:
            continue
        if (site, date) in faulty_days:
            fault_dropped += 1
            continue
        degenerate = False
        for payload in (load_payload, gap_payload):
            counts = collections.Counter(payload[i : i + 2] for i in range(0, len(payload), 2))
            if len(counts) < MIN_DISTINCT or counts.most_common(1)[0][1] > MAX_TOP_SHARE * (len(payload) // 2):
                degenerate = True
        if degenerate:
            continue
        stem = f"site{site}_{date:%Y%m%d}.bin"
        expected[SERIES_LOAD][stem] = (load_payload, len(rows))
        expected[SERIES_SPACING][stem] = (gap_payload, len(rows))
    vehicles.clear()
    print(f"station_days_dropped_spacing_calibration_fault={fault_dropped}")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    excluded = set(manifest.get("processing", {}).get("excluded_sites", []))
    for sid in expected:
        for stem in [s for s in expected[sid] if s.split("_")[0][4:] in excluded]:
            del expected[sid][stem]

    index_rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    seen: dict[str, set] = {SERIES_LOAD: set(), SERIES_SPACING: set()}
    for row in index_rows:
        sid = row["series_id"]
        if sid not in expected:
            fail(f"unexpected series {sid}")
        if row["dataset_id"] != DATASET_ID or row["numeric_kind"] != "uint" or row["bit_width"] != 16:
            fail(f"bad index metadata {row['sample_path']}")
        if row["endianness"] != "little" or row["element_size_bytes"] != 2:
            fail(f"bad layout metadata {row['sample_path']}")
        path = data_root / row["sample_path"]
        stem = path.name
        if path.parent != samples_dir / sid or stem not in expected[sid]:
            fail(f"sample not re-derivable: {row['sample_path']}")
        if stem in seen[sid]:
            fail(f"duplicate sample {row['sample_path']}")
        seen[sid].add(stem)
        payload, n_vehicles = expected[sid][stem]
        actual = path.read_bytes()
        if actual != payload:
            fail(f"byte mismatch {row['sample_path']}")
        count = len(actual) // 2
        if row["sample_size_bytes"] != len(actual) or row["value_count"] != count or count < MIN_VALUES:
            fail(f"size/count mismatch {row['sample_path']}")
        if row["vehicle_count"] != n_vehicles or row["sha256"] != hashlib.sha256(actual).hexdigest():
            fail(f"index provenance mismatch {row['sample_path']}")
        values = [int.from_bytes(actual[i : i + 2], "little") for i in range(0, len(actual), 2)]
        if row["min"] != min(values) or row["max"] != max(values) or min(values) == 0:
            fail(f"min/max mismatch or zero value {row['sample_path']}")
        if min(values) == max(values):
            fail(f"constant sample {row['sample_path']}")
    for sid in expected:
        missing = set(expected[sid]) - seen[sid]
        if missing:
            fail(f"{sid}: {len(missing)} expected samples missing, e.g. {sorted(missing)[:3]}")
        on_disk = {p.name for p in (samples_dir / sid).glob("*")}
        if on_disk != seen[sid]:
            fail(f"{sid}: stray files {sorted(on_disk - seen[sid])[:5]}")
    if seen[SERIES_LOAD] != seen[SERIES_SPACING]:
        fail("load and spacing series cover different station-days")

    for series in manifest.get("series", []):
        sid = series["id"]
        rows = [r for r in index_rows if r["series_id"] == sid]
        size = sum(r["sample_size_bytes"] for r in rows)
        if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != size:
            fail(f"manifest totals for {sid}: manifest {series.get('sample_count')}/{series.get('total_size_bytes')} vs realized {len(rows)}/{size}")
        counts = sorted(r["value_count"] for r in rows)
        print(f"series={sid} samples={len(rows)} values={sum(counts)} bytes={size} median_values={counts[len(counts)//2]} min_values={counts[0]}")
    sites_realized = sorted({r["site_id"] for r in index_rows})
    print(f"sites_realized={sites_realized} station_days={len(seen[SERIES_LOAD])}")
    print("verify=ok")


if __name__ == "__main__":
    sys.exit(main())
