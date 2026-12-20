#!/usr/bin/env python3
"""Independent verification for ncei_hpd_v2_coop_hourly_precip_hundredths_u8.

Usage: hpd_verify.py <DATA_ROOT> <manifest.toml>

Re-streams the pinned tar.gz (gzip.open + tarfile 'r|'), parses the station
CSV rows with csv.reader (not the byte split used by build), re-applies the
same station-year policy with a separately written implementation, and checks:
  * the set of qualifying station-years equals the index and the sample files;
  * every sample's bytes equal the re-derived bytes (and the index sha256);
  * sample length L satisfies ceil(0.98*H) <= L <= H with H = 8760 / 8784;
  * every sample has >= 10 nonzero hours and >= 2 distinct values;
  * coarse 0.10-in lattice: qualifying station-years whose wet hours are
    mostly multiples of 10 are excluded, and every emitted sample has
    m10 < 0.5;
  * cross-station duplicates: re-derived with a separate all-pairs
    comparison (keep the earliest StnID, drop any later same-year sample
    sharing >= 50% of storm-onset windows with a kept one); asserts that no
    remaining same-year pair has shared >= 0.5 and no index sha256 repeats;
  * index fields and the manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import csv
import datetime
import gzip
import hashlib
import io
import json
import math
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "ncei_hpd_v2_coop_hourly_precip_hundredths_u8"
SERIES_ID = "hourly_precip_hundredths_u8"
ARCHIVE = "HPD_v02r02_POR_s19400101_e20261112_c20261208.tar.gz"
FIRST_YEAR, LAST_YEAR = 2010, 2025
VALID_FRACTION = 0.98
NONZERO_MIN = 10
M10_LIMIT = 0.5
SHARED_LIMIT = 0.5


def m10_of(payload: bytes) -> float:
    wet = [b for b in payload if b > 0]
    return len([b for b in wet if b % 10 == 0]) / len(wet)


def onsets(payload: bytes) -> frozenset:
    """Alignment-free storm-onset windows: 24-hour windows starting at a
    0 -> >0 transition (not at position 0) with >= 3 wet hours."""
    n = len(payload)
    found = set()
    for i in range(1, n - 23):
        if payload[i - 1] == 0 and payload[i] != 0:
            win = payload[i:i + 24]
            if sum(map(bool, win)) >= 3:
                found.add(win)
    return frozenset(found)


def shared(a: frozenset, b: frozenset) -> float:
    m = min(len(a), len(b))
    return len(a & b) / m if m else 0.0


def hours_in(year: int) -> int:
    return (datetime.date(year + 1, 1, 1) - datetime.date(year, 1, 1)).days * 24


coarse: list[str] = []


def check_station(station: str, text: str) -> dict[int, bytes]:
    """Return {year: payload} for qualifying station-years of one CSV."""
    reader = csv.reader(io.StringIO(text))
    header = next(reader)
    if len(header) != 131 or header[6] != "HR00Val" or header[125] != "HR23S2" or header[126] != "DlySum":
        raise SystemExit(f"{station}: header mismatch")
    grids: dict[int, list] = {}
    bad: set[int] = set()
    for row in reader:
        if not row:
            continue
        date_s = row[5] if len(row) > 5 else ""
        yr = int(date_s[:4])
        if not (FIRST_YEAR <= yr <= LAST_YEAR):
            continue
        if yr not in grids:
            grids[yr] = [None] * hours_in(yr)
        if len(row) != 131 or row[0] != station:
            bad.add(yr)
            continue
        try:
            day = datetime.date.fromisoformat(date_s)
            hvals = [int(row[6 + 5 * h]) for h in range(24)]
            dsum = int(row[126])
        except ValueError:
            bad.add(yr)
            continue
        base = (day - datetime.date(yr, 1, 1)).days * 24
        grid = grids[yr]
        if any(grid[base + h] is not None for h in range(24)):
            bad.add(yr)  # duplicate date
            continue
        acc = 0
        n_present = 0
        for h in range(24):
            v = hvals[h]
            mf, qf, s1, s2 = row[7 + 5 * h], row[8 + 5 * h], row[9 + 5 * h], row[10 + 5 * h]
            if mf.strip() or qf.strip():
                bad.add(yr)
            if v == -9999:
                if s1 not in ("H", " ", ""):
                    bad.add(yr)
                grid[base + h] = -1
                continue
            if s1 != "H" or s2 != "C" or v < 0 or v > 255:
                bad.add(yr)
            grid[base + h] = v
            acc += v
            n_present += 1
        if n_present and dsum != acc:
            bad.add(yr)
    out = {}
    for yr, grid in grids.items():
        if yr in bad:
            continue
        payload = bytes(v for v in grid if v is not None and 0 <= v <= 255)
        if len(payload) < VALID_FRACTION * len(grid):
            continue
        if sum(1 for b in payload if b) < NONZERO_MIN or len(set(payload)) < 2:
            continue
        if m10_of(payload) >= M10_LIMIT:
            coarse.append(f"{station}_{yr}")
            continue
        out[yr] = payload
    return out


def main() -> int:
    data_root = Path(sys.argv[1]).resolve()
    manifest = tomllib.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    archive = data_root / "downloads" / DATASET_ID / ARCHIVE
    sdir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_name = {}
    for r in rows:
        for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                        ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if r.get(k) != want:
                raise SystemExit(f"index row {r.get('sample_path')}: {k}={r.get(k)!r} != {want!r}")
        name = Path(r["sample_path"]).name
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}" or name in by_name:
            raise SystemExit(f"bad or duplicate sample_path {r['sample_path']}")
        if r["value_count"] != r["sample_size_bytes"]:
            raise SystemExit(f"{name}: value_count != sample_size_bytes")
        by_name[name] = r
    on_disk = {p.name for p in sdir.iterdir()}
    if on_disk != set(by_name):
        raise SystemExit(f"sample files vs index differ: {sorted(on_disk ^ set(by_name))[:10]}")

    derived: dict[str, bytes] = {}
    members = 0
    with gzip.open(archive, "rb") as gz, tarfile.open(fileobj=gz, mode="r|") as tf:
        for m in tf:
            if not m.isfile():
                continue
            members += 1
            station = m.name[:-4]
            text = tf.extractfile(m).read().decode("utf-8")
            for yr, payload in check_station(station, text).items():
                derived[f"{station}_{yr}.bin"] = payload
            if members % 400 == 0:
                print(f"verified members={members} derived={len(derived)}", flush=True)

    # cross-station duplicate removal (independent formulation)
    by_year: dict[int, list[str]] = {}
    for name in sorted(derived):
        by_year.setdefault(int(name.split("_")[1][:4]), []).append(name)
    dropped = {}
    max_remaining = 0.0
    for yr, names in sorted(by_year.items()):
        sig = {n: onsets(derived[n]) for n in names}
        survivors: list[str] = []
        for n in names:  # sorted by StnID
            hit = None
            for k in survivors:
                f = shared(sig[k], sig[n])
                if f >= SHARED_LIMIT:
                    hit = (k, f)
                    break
            if hit:
                dropped[n] = hit
            else:
                survivors.append(n)
        for i in range(len(survivors)):
            for j in range(i + 1, len(survivors)):
                f = shared(sig[survivors[i]], sig[survivors[j]])
                if f >= SHARED_LIMIT:
                    raise SystemExit(f"remaining duplicate pair {survivors[i]} {survivors[j]} shared={f:.3f}")
                max_remaining = max(max_remaining, f)
    for n, (k, f) in sorted(dropped.items()):
        print(f"duplicate dropped: {n} ~ {k} shared={f:.3f}")
        del derived[n]
    print(f"coarse 0.10-in station-years excluded: {len(coarse)} ({len({c.split('_')[0] for c in coarse})} stations)")
    print(f"duplicates dropped: {len(dropped)}; max remaining same-year shared={max_remaining:.3f}")
    shas = [r["sha256"] for r in rows]
    if len(set(shas)) != len(shas):
        raise SystemExit("duplicate sha256 in index")

    if set(derived) != set(by_name):
        extra = sorted(set(derived) - set(by_name))[:10]
        miss = sorted(set(by_name) - set(derived))[:10]
        raise SystemExit(f"qualifying set mismatch: derived-only={extra} index-only={miss}")
    total = 0
    zeros = 0
    nzf = []
    for name, payload in sorted(derived.items()):
        r = by_name[name]
        disk = (sdir / name).read_bytes()
        if disk != payload:
            raise SystemExit(f"{name}: bytes differ from re-derivation")
        if hashlib.sha256(disk).hexdigest() != r["sha256"] or len(disk) != r["sample_size_bytes"]:
            raise SystemExit(f"{name}: index sha256/size mismatch")
        yr = int(name.split("_")[1][:4])
        h = hours_in(yr)
        if not (math.ceil(VALID_FRACTION * h) <= len(disk) <= h) or r["hours_in_year"] != h:
            raise SystemExit(f"{name}: length {len(disk)} outside [{math.ceil(VALID_FRACTION * h)}, {h}]")
        nz = sum(1 for b in disk if b)
        if nz < NONZERO_MIN or len(set(disk)) < 2 or nz != r["nonzero_hours"]:
            raise SystemExit(f"{name}: degenerate or nonzero count mismatch")
        if min(disk) != r["min"] or max(disk) != r["max"]:
            raise SystemExit(f"{name}: min/max mismatch")
        if m10_of(disk) >= M10_LIMIT:
            raise SystemExit(f"{name}: coarse 0.10-in lattice sample emitted")
        total += len(disk)
        zeros += len(disk) - nz
        nzf.append(nz / len(disk))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(derived) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(derived)}/{total}")
    nzf.sort()
    print(f"verify ok: members={members} samples={len(derived)} bytes={total} "
          f"zero_share={zeros / total:.4f} nonzero_fraction min/median/max="
          f"{nzf[0]:.4f}/{nzf[len(nzf) // 2]:.4f}/{nzf[-1]:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
