#!/usr/bin/env python3
"""Independent verifier for marine_ie_intgn_tide_gauge_water_level_mm_i16.

Re-derives every sample from the downloaded ERDDAP CSV with a separate parser
(integer string arithmetic instead of Decimal), applies the same missing-value
policy as intgn_build.py, and compares byte-for-byte with the built samples,
the index rows and the manifest totals. Rejects constant or degenerate output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "marine_ie_intgn_tide_gauge_water_level_mm_i16"
SERIES_ID = "water_level_lat_mm_i16"
EXCLUDED = {"Galway Port 2", "Howth Water Level 2", "Union Hall Harbor 2", "Kinvara - Unreferenced"}
LO, HI = -1000, 7000
STUCK = 36
DAYS_BEFORE_MONTH = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]


def leap(y: int) -> bool:
    return y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)


def epoch_days(y: int, m: int, d: int) -> int:
    days = (y - 1970) * 365 + sum(1 for yy in range(1970, y) if leap(yy))
    days += DAYS_BEFORE_MONTH[m - 1] + (1 if m > 2 and leap(y) else 0)
    return days + d - 1


def ts(text: str) -> int:
    # YYYY-MM-DDTHH:MM:SSZ
    assert len(text) == 20 and text[4] == "-" and text[7] == "-" and text[10] == "T" and text[19] == "Z", text
    y, mo, d = int(text[0:4]), int(text[5:7]), int(text[8:10])
    h, mi, s = int(text[11:13]), int(text[14:16]), int(text[17:19])
    assert 1 <= mo <= 12 and 1 <= d <= 31 and h < 24 and mi < 60 and s < 60, text
    return epoch_days(y, mo, d) * 86400 + h * 3600 + mi * 60 + s


def mm(text: str) -> int | None:
    if text in ("", "NaN", "nan"):
        return None
    neg = text.startswith("-")
    body = text[1:] if neg or text.startswith("+") else text
    whole, _, frac = body.partition(".")
    assert whole.isdigit() and (frac == "" or frac.isdigit()), f"bad value {text!r}"
    if len(frac) > 3:
        assert set(frac[3:]) == {"0"}, f"value {text!r} below 1 mm resolution"
        frac = frac[:3]
    milli = int(whole) * 1000 + int(frac.ljust(3, "0"))
    milli = -milli if neg else milli
    if milli == -9999000:
        return None
    return milli


def rederive(csv_path: Path, year: int) -> tuple[list[int], int, int, int, int, int]:
    lines = csv_path.read_text(encoding="ascii").splitlines()
    assert lines[0] == "time,Water_Level_LAT" and lines[1] == "UTC,metres", f"{csv_path}: header {lines[:2]}"
    start = epoch_days(year, 1, 1) * 86400
    end = epoch_days(year + 1, 1, 1) * 86400
    out: list[int] = []
    last = -1
    nan = rng = off = 0
    for line in lines[2:]:
        t_text, v_text = line.split(",")
        t = ts(t_text)
        assert start <= t < end and t > last, f"{csv_path}: bad time {t_text}"
        last = t
        v = mm(v_text)
        if v is None:
            nan += 1
        elif (t - start) % 300 != 0:
            off += 1
        elif v < LO or v > HI:
            rng += 1
        else:
            out.append(v)
    # drop stuck runs (>= STUCK identical consecutive kept values), via run-length groups
    groups: list[list[int]] = []
    for v in out:
        if groups and groups[-1][0] == v:
            groups[-1][1] += 1
        else:
            groups.append([v, 1])
    stuck = sum(n for _, n in groups if n >= STUCK)
    final = [v for v, n in groups if n < STUCK for _ in range(n)]
    slots = (end - start) // 300
    return final, nan, rng, slots, off, stuck


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--plan", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    plan_lines = Path(args.plan).read_text(encoding="utf-8").splitlines()[1:]
    plan = {}
    for line in plan_lines:
        year, station, slug, pinned = line.split("\t")
        assert station not in EXCLUDED, station
        plan[f"samples/{DATASET_ID}/{SERIES_ID}/{year}_{slug}.bin"] = (int(year), station, slug, int(pinned))
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    errors: list[str] = []
    seen = set()
    total_bytes = 0
    counts = []
    global_distinct: set[int] = set()
    for row in rows:
        sp = row["sample_path"]
        if sp in seen:
            errors.append(f"duplicate index row {sp}")
        seen.add(sp)
        if sp not in plan:
            errors.append(f"index row not in plan: {sp}")
            continue
        year, station, slug, pinned = plan[sp]
        if row["station_id"] != station or row["year"] != year:
            errors.append(f"{sp}: station/year mismatch")
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(key) != want:
                errors.append(f"{sp}: {key}={row.get(key)!r} expected {want!r}")
        expected, nan, rng, slots, off, stuck = rederive(root / "downloads" / DATASET_ID / str(year) / f"{slug}.csv", year)
        blob = (root / sp).read_bytes()
        if len(blob) % 2:
            errors.append(f"{sp}: odd byte length")
            continue
        got = [int.from_bytes(blob[i:i + 2], "little", signed=True) for i in range(0, len(blob), 2)]
        if got != expected:
            errors.append(f"{sp}: sample differs from independent re-derivation ({len(got)} vs {len(expected)} values)")
            continue
        if row["value_count"] != len(got) or row["sample_size_bytes"] != len(blob):
            errors.append(f"{sp}: index size fields wrong")
        if row["min"] != min(got) or row["max"] != max(got):
            errors.append(f"{sp}: index min/max wrong")
        if (row["nan_dropped"], row["range_dropped"], row.get("offgrid_dropped"), row.get("stuck_dropped")) != (nan, rng, off, stuck):
            errors.append(f"{sp}: dropped counts disagree")
        if row["sample_sha256"] != hashlib.sha256(blob).hexdigest():
            errors.append(f"{sp}: sample sha256 mismatch")
        if len(got) < 0.8 * slots:
            errors.append(f"{sp}: completeness {len(got)}/{slots} below 80%")
        nonmissing = len(got) + rng + off + stuck
        if off > 0.001 * nonmissing:
            errors.append(f"{sp}: too many off-grid rows {off}")
        if rng + off + stuck > 0.05 * nonmissing:
            errors.append(f"{sp}: too many dropped values {rng}+{off}+{stuck}")
        if nonmissing < 0.98 * pinned:
            errors.append(f"{sp}: non-missing count far below pinned {pinned}")
        distinct = set(got)
        if len(distinct) < 100:
            errors.append(f"{sp}: degenerate ({len(distinct)} distinct values)")
        if max(got) - min(got) < 1000:
            errors.append(f"{sp}: tidal range under 1 m ({min(got)}..{max(got)}) looks degenerate")
        global_distinct |= distinct
        total_bytes += len(blob)
        counts.append(len(got))
    missing = sorted(set(plan) - seen)
    if missing:
        errors.append(f"{len(missing)} planned samples missing, e.g. {missing[:3]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != seen:
        errors.append(f"sample directory and index disagree: extra={sorted(on_disk - seen)[:3]}")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        errors.append("manifest must declare exactly one series water_level_lat_mm_i16")
    else:
        s = series[0]
        if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
            errors.append(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    counts.sort()
    if counts and counts[len(counts) // 2] < 1000:
        errors.append("median sample below 1000 values")
    if len(global_distinct) < 1000:
        errors.append("collection-wide distinct values < 1000")
    for e in errors:
        print("FAIL", e)
    print(json.dumps({"samples": len(rows), "values": sum(counts), "bytes": total_bytes,
                      "median_values": counts[len(counts) // 2] if counts else 0,
                      "distinct_values": len(global_distinct), "errors": len(errors)}))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
