#!/usr/bin/env python3
"""Elexon BMRS FUELINST interconnector flows -> one int16 sample per link-year.

Subcommands
  windows                       print the pinned 7-day publish windows (TSV)
  validate --file F --start S --end E
                                semantic check of one downloaded window CSV
  build    --data-dir D         emit samples, index, build summary, gap layout
  verify   --data-dir D --recipe-dir R
                                independent re-derivation and checks

Pure standard library.  build uses a fast split/timegm parser; verify uses the
csv module, datetime.fromisoformat and struct, and compares bytes.
"""
from __future__ import annotations

import argparse
import calendar
import csv
import datetime as dt
import hashlib
import json
import re
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "elexon_bmrs_fuelinst_interconnector_flow_5min_i16"
SERIES_ID = "interconnector_net_flow_mw_i16"
HEADER = "Dataset,PublishTime,StartTime,SettlementDate,SettlementPeriod,FuelType,Generation"
HEADER_FIELDS = HEADER.split(",")
# FUELINST interconnector fuel types (GB side; positive = import into GB).
FUEL_TYPES = [
    "INTFR",    # IFA (GB-France, 2000 MW)
    "INTIFA2",  # IFA2 (GB-France, 1000 MW, 2021)
    "INTELEC",  # ElecLink (GB-France via Channel Tunnel, 1000 MW, 2022)
    "INTNED",   # BritNed (GB-Netherlands, 1000 MW)
    "INTNEM",   # Nemo Link (GB-Belgium, 1000 MW, 2019)
    "INTNSL",   # North Sea Link (GB-Norway, 1400 MW, 2021)
    "INTVKL",   # Viking Link (GB-Denmark, 1400 MW, end 2023)
    "INTIRL",   # Moyle (GB-Northern Ireland, 500 MW)
    "INTEW",    # East-West (GB-Ireland, 500 MW)
    "INTGRNL",  # Greenlink (GB-Ireland, 500 MW, 2025)
]
FUEL_SET = set(FUEL_TYPES)
YEARS = list(range(2017, 2026))
SLOT_SECONDS = 300
# Publish windows: 2017-01-01T00:00Z + 7k days, k = 0..469 (last window ends
# 2026-01-04T00:00Z, past the publish time 2026-01-01T00:05Z of the last kept
# StartTime 2025-12-31T23:55Z).  Both ends are inclusive in the API, so the row
# published exactly on a boundary appears in two windows and is de-duplicated.
WINDOW_ORIGIN = dt.datetime(2017, 1, 1, tzinfo=dt.timezone.utc)
WINDOW_COUNT = 470
WINDOW_DAYS = 7
MAX_EMPTY_WINDOWS = 5

# Link-year rules (applied identically by build and verify).
MIN_COVERAGE = 0.90          # present slots / calendar slots
IDLE_ABS_MW = 5              # |MW| <= 5 counts as idle (out of service / pre-commissioning)
MAX_IDLE_SHARE = 0.50        # more idle than this -> mostly-dead or pre-commissioning link-year, excluded
MIN_DISTINCT = 50            # fewer distinct values -> degenerate, excluded
MAX_OFFGRID_SHARE = 0.001    # StartTime not on the 5-minute lattice

INT_RE = re.compile(r"^-?[0-9]+$")
TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z$")


def windows() -> list[tuple[str, str, str]]:
    out = []
    for k in range(WINDOW_COUNT):
        s = WINDOW_ORIGIN + dt.timedelta(days=WINDOW_DAYS * k)
        e = s + dt.timedelta(days=WINDOW_DAYS)
        out.append((s.strftime("%Y-%m-%dT%H:%MZ"), e.strftime("%Y-%m-%dT%H:%MZ"),
                    f"fuelinst_int_{s.strftime('%Y-%m-%d')}.csv"))
    return out


def ts_epoch(text: str) -> int:
    m = TS_RE.match(text)
    if not m:
        raise ValueError(f"bad timestamp {text!r}")
    y, mo, d, h, mi, s = (int(g) for g in m.groups())
    return calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0))


def year_bounds(year: int) -> tuple[int, int]:
    return (calendar.timegm((year, 1, 1, 0, 0, 0, 0, 0, 0)),
            calendar.timegm((year + 1, 1, 1, 0, 0, 0, 0, 0, 0)))


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------
# validate (download.sh)


def cmd_validate(args) -> int:
    path = Path(args.file)
    start = ts_epoch(args.start.replace("Z", ":00Z"))
    end = ts_epoch(args.end.replace("Z", ":00Z"))
    data = path.read_bytes()
    if not data:
        log(f"INVALID {path.name}: empty body")
        return 1
    if data.lstrip().startswith(b"{") or data.lstrip().startswith(b"<"):
        log(f"INVALID {path.name}: JSON/HTML body instead of CSV: {data[:200]!r}")
        return 1
    text = data.decode("utf-8")
    lines = text.splitlines()
    if lines[0].lstrip("\ufeff") != HEADER:
        log(f"INVALID {path.name}: header {lines[0]!r}")
        return 1
    fuels: dict[str, int] = {}
    for n, line in enumerate(lines[1:], start=2):
        if not line:
            continue
        f = line.split(",")
        if len(f) != 7:
            log(f"INVALID {path.name}:{n}: {len(f)} fields: {line!r}")
            return 1
        if f[0] != "FUELINST" or f[5] not in FUEL_SET or not INT_RE.match(f[6]):
            log(f"INVALID {path.name}:{n}: unexpected row {line!r}")
            return 1
        try:
            p = ts_epoch(f[1])
            ts_epoch(f[2])
        except ValueError as exc:
            log(f"INVALID {path.name}:{n}: {exc}")
            return 1
        if not (start <= p <= end):
            log(f"INVALID {path.name}:{n}: PublishTime {f[1]} outside window {args.start}..{args.end}")
            return 1
        if not (-32768 <= int(f[6]) <= 32767):
            log(f"INVALID {path.name}:{n}: Generation {f[6]} outside int16")
            return 1
        fuels[f[5]] = fuels.get(f[5], 0) + 1
    rows = sum(fuels.values())
    log(f"valid {path.name} bytes={len(data)} rows={rows} " +
        " ".join(f"{k}={fuels[k]}" for k in FUEL_TYPES if k in fuels))
    if rows == 0:
        log(f"EMPTY_WINDOW {path.name}")
    return 0


# --------------------------------------------------------------------------
# shared rule evaluation


def evaluate(fuel: str, year: int, slots: list[int], values: list[int]) -> dict:
    """slots: sorted slot indices within the year; values aligned."""
    y0, y1 = year_bounds(year)
    n_slots = (y1 - y0) // SLOT_SECONDS
    present = len(values)
    gaps = []
    prev = -1
    for s in slots:
        if s > prev + 1:
            gaps.append([prev + 1, s - prev - 1])
        prev = s
    if present and prev < n_slots - 1:
        gaps.append([prev + 1, n_slots - 1 - prev])
    if not present:
        gaps = [[0, n_slots]]
    idle = sum(1 for v in values if -IDLE_ABS_MW <= v <= IDLE_ABS_MW)
    distinct = len(set(values))
    info = {
        "fuel_type": fuel,
        "year": year,
        "calendar_slots": n_slots,
        "present_slots": present,
        "coverage": round(present / n_slots, 6),
        "missing_slots": n_slots - present,
        "gap_count": len(gaps),
        "max_gap_slots": max((g[1] for g in gaps), default=0),
        "idle_share": round(idle / present, 6) if present else None,
        "distinct_values": distinct,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
    }
    reasons = []
    if present / n_slots < MIN_COVERAGE:
        reasons.append(f"coverage<{MIN_COVERAGE}")
    if present and idle / present > MAX_IDLE_SHARE:
        reasons.append(f"idle_share>{MAX_IDLE_SHARE}")
    if distinct < MIN_DISTINCT:
        reasons.append(f"distinct<{MIN_DISTINCT}")
    info["included"] = not reasons
    info["exclusion_reasons"] = reasons
    return info, gaps


# --------------------------------------------------------------------------
# build


def load_fast(download_dir: Path):
    """Return {(fuel, start_epoch): (publish_epoch, value)} plus counters."""
    table: dict[tuple[str, int], tuple[int, int]] = {}
    stats = {"rows": 0, "boundary_duplicates": 0, "revision_conflicts": 0,
             "offgrid_rows": 0, "files": 0, "empty_windows": []}
    for start, end, name in windows():
        path = download_dir / "weeks" / name
        with open(path, encoding="utf-8") as fh:
            header = fh.readline().rstrip("\r\n").lstrip("\ufeff")
            if header != HEADER:
                raise SystemExit(f"FATAL {name}: header {header!r}")
            nrows = 0
            for line in fh:
                line = line.rstrip("\r\n")
                if not line:
                    continue
                f = line.split(",")
                if len(f) != 7 or f[0] != "FUELINST" or f[5] not in FUEL_SET or not INT_RE.match(f[6]):
                    raise SystemExit(f"FATAL {name}: malformed row {line!r}")
                nrows += 1
                st = ts_epoch(f[2])
                pt = ts_epoch(f[1])
                v = int(f[6])
                if st % SLOT_SECONDS:
                    stats["offgrid_rows"] += 1
                    continue
                key = (f[5], st)
                old = table.get(key)
                if old is None:
                    table[key] = (pt, v)
                elif old[1] == v:
                    stats["boundary_duplicates"] += 1
                    if pt > old[0]:
                        table[key] = (pt, v)
                else:
                    stats["revision_conflicts"] += 1
                    if pt > old[0]:
                        table[key] = (pt, v)
                    elif pt == old[0]:
                        raise SystemExit(f"FATAL conflicting values for {key} at identical PublishTime")
        stats["rows"] += nrows
        stats["files"] += 1
        if nrows == 0:
            stats["empty_windows"].append(name)
    return table, stats


def group(table) -> dict[tuple[str, int], tuple[list[int], list[int]]]:
    per: dict[tuple[str, int], list[tuple[int, int]]] = {}
    bounds = {y: year_bounds(y) for y in YEARS}
    for (fuel, st), (_pt, v) in table.items():
        y = dt.datetime.fromtimestamp(st, dt.timezone.utc).year
        if y not in bounds:
            continue
        y0 = bounds[y][0]
        per.setdefault((fuel, y), []).append(((st - y0) // SLOT_SECONDS, v))
    out = {}
    for key, items in per.items():
        items.sort()
        out[key] = ([s for s, _ in items], [v for _, v in items])
    return out


def cmd_build(args) -> int:
    data_root = Path(args.data_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()

    table, stats = load_fast(download_dir)
    log(f"parsed files={stats['files']} rows={stats['rows']} unique_keys={len(table)} "
        f"boundary_duplicates={stats['boundary_duplicates']} revision_conflicts={stats['revision_conflicts']} "
        f"offgrid_rows={stats['offgrid_rows']} empty_windows={len(stats['empty_windows'])}")
    if stats["rows"] and stats["offgrid_rows"] / stats["rows"] > MAX_OFFGRID_SHARE:
        raise SystemExit("FATAL too many off-lattice StartTime rows")
    if len(stats["empty_windows"]) > MAX_EMPTY_WINDOWS:
        raise SystemExit(f"FATAL {len(stats['empty_windows'])} empty windows")

    grouped = group(table)
    link_years = []
    index_rows = []
    gap_rows = []
    for fuel in FUEL_TYPES:
        for year in YEARS:
            slots, values = grouped.get((fuel, year), ([], []))
            info, gaps = evaluate(fuel, year, slots, values)
            link_years.append(info)
            log(f"{fuel} {year} present={info['present_slots']} coverage={info['coverage']} "
                f"idle_share={info['idle_share']} distinct={info['distinct_values']} "
                f"range={info['min']}..{info['max']} -> {'KEEP' if info['included'] else 'drop ' + ','.join(info['exclusion_reasons'])}")
            if not info["included"]:
                continue
            for v in values:
                if not -32768 <= v <= 32767:
                    raise SystemExit(f"FATAL {fuel} {year}: {v} outside int16")
            arr = array("h", values)
            if sys.byteorder != "little":
                arr.byteswap()
            raw = arr.tobytes()
            name = f"{fuel}_{year}.bin"
            (sample_dir / name).write_bytes(raw)
            y0 = year_bounds(year)[0]
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(values),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "fuel_type": fuel,
                "year": year,
                "first_start_time": dt.datetime.fromtimestamp(y0 + slots[0] * SLOT_SECONDS, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "last_start_time": dt.datetime.fromtimestamp(y0 + slots[-1] * SLOT_SECONDS, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            for k in ("calendar_slots", "coverage", "missing_slots", "gap_count", "max_gap_slots",
                      "idle_share", "distinct_values", "min", "max"):
                row[k] = info[k]
            index_rows.append(row)
            gap_rows.append({"sample_path": row["sample_path"], "fuel_type": fuel, "year": year,
                             "year_start": f"{year}-01-01T00:00:00Z", "slot_seconds": SLOT_SECONDS,
                             "gap_runs_start_slot_length": gaps})

    with open(index_dir / "samples.jsonl", "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filtered_dir / "gap_layout.jsonl", "w") as fh:
        for row in gap_rows:
            fh.write(json.dumps(row) + "\n")
    summary = {"dataset_id": DATASET_ID, "parse_stats": stats,
               "rules": {"min_coverage": MIN_COVERAGE, "idle_abs_mw": IDLE_ABS_MW,
                         "max_idle_share": MAX_IDLE_SHARE, "min_distinct": MIN_DISTINCT},
               "link_years": link_years,
               "sample_count": len(index_rows),
               "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
               "total_values": sum(r["value_count"] for r in index_rows)}
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    log(f"samples={summary['sample_count']} values={summary['total_values']} bytes={summary['total_size_bytes']}")
    if not index_rows:
        raise SystemExit("FATAL no link-year passed the rules")
    return 0


# --------------------------------------------------------------------------
# verify (independent path)


def parse_iso(text: str) -> dt.datetime:
    d = dt.datetime.fromisoformat(text)
    if d.utcoffset() != dt.timedelta(0):
        raise ValueError(f"non-UTC timestamp {text}")
    return d


def cmd_verify(args) -> int:
    data_root = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    download_dir = data_root / "downloads" / DATASET_ID / "weeks"
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    errors: list[str] = []

    # 1. Re-read every window with csv.DictReader; latest PublishTime wins.
    best: dict[tuple[str, dt.datetime], tuple[dt.datetime, int]] = {}
    empty = 0
    total_rows = 0
    offgrid = 0
    for _s, _e, name in windows():
        with open(download_dir / name, newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames != HEADER_FIELDS:
                raise SystemExit(f"FATAL {name}: header {reader.fieldnames}")
            n = 0
            for rec in reader:
                n += 1
                if rec["Dataset"] != "FUELINST" or rec["FuelType"] not in FUEL_SET:
                    raise SystemExit(f"FATAL {name}: unexpected row {rec}")
                st = parse_iso(rec["StartTime"])
                pt = parse_iso(rec["PublishTime"])
                g = rec["Generation"]
                digits = g[1:] if g.startswith("-") else g
                if not (digits.isascii() and digits.isdigit()):
                    raise SystemExit(f"FATAL {name}: non-integer Generation {g!r}")
                v = int(g)
                if st.minute % 5 or st.second or st.microsecond:
                    offgrid += 1
                    continue
                key = (rec["FuelType"], st)
                old = best.get(key)
                if old is None or pt > old[0]:
                    best[key] = (pt, v)
            total_rows += n
            empty += n == 0
    if empty > MAX_EMPTY_WINDOWS:
        errors.append(f"{empty} empty windows")
    if total_rows and offgrid / total_rows > MAX_OFFGRID_SHARE:
        errors.append("too many off-lattice rows")

    per: dict[tuple[str, int], list[tuple[dt.datetime, int]]] = {}
    for (fuel, st), (_pt, v) in best.items():
        if st.year in YEARS:
            per.setdefault((fuel, st.year), []).append((st, v))

    expected = {}
    for fuel in FUEL_TYPES:
        for year in YEARS:
            items = sorted(per.get((fuel, year), []))
            y0 = dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc)
            slots = [int((st - y0).total_seconds()) // SLOT_SECONDS for st, _ in items]
            values = [v for _, v in items]
            info, _gaps = evaluate(fuel, year, slots, values)
            # independent re-check of the rule inputs
            n_slots = (366 if calendar.isleap(year) else 365) * 288
            if info["calendar_slots"] != n_slots:
                errors.append(f"{fuel} {year}: calendar slots mismatch")
            if info["included"]:
                expected[f"samples/{DATASET_ID}/{SERIES_ID}/{fuel}_{year}.bin"] = (info, values)

    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    seen = set()
    hashes = {}
    total_bytes = 0
    for row in rows:
        sp = row["sample_path"]
        if sp in seen:
            errors.append(f"duplicate index row {sp}")
        seen.add(sp)
        if sp not in expected:
            errors.append(f"indexed sample {sp} does not pass the link-year rules")
            continue
        info, values = expected[sp]
        raw = (data_root / sp).read_bytes()
        ref = b"".join(struct.pack("<h", v) for v in values)
        if raw != ref:
            errors.append(f"{sp}: bytes differ from independent re-derivation")
        stored = [x[0] for x in struct.iter_unpack("<h", raw)]
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(raw), "value_count": len(stored),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "min": min(stored), "max": max(stored), "distinct_values": len(set(stored)),
            "coverage": info["coverage"], "idle_share": info["idle_share"],
            "missing_slots": info["missing_slots"], "gap_count": info["gap_count"],
        }
        for k, want in checks.items():
            if row.get(k) != want:
                errors.append(f"{sp}: index {k}={row.get(k)!r} expected {want!r}")
        if len(set(stored)) < MIN_DISTINCT or max(stored) == min(stored):
            errors.append(f"{sp}: degenerate")
        if not (min(stored) < 0 < max(stored)):
            log(f"note {sp}: single-signed year (min={min(stored)} max={max(stored)})")
        h = checks["sha256"]
        if h in hashes:
            errors.append(f"{sp}: byte-identical to {hashes[h]}")
        hashes[h] = sp
        total_bytes += len(raw)
    missing = sorted(set(expected) - seen)
    if missing:
        errors.append(f"link-years passing the rules but not indexed: {missing}")

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    for s in manifest["series"]:
        if s["id"] == SERIES_ID:
            if s["sample_count"] != len(rows):
                errors.append(f"manifest sample_count {s['sample_count']} != realized {len(rows)}")
            if s["total_size_bytes"] != total_bytes:
                errors.append(f"manifest total_size_bytes {s['total_size_bytes']} != realized {total_bytes}")
    for e in errors:
        log("ERROR " + e)
    log(f"verify samples={len(rows)} bytes={total_bytes} rows_read={total_rows} errors={len(errors)}")
    return 1 if errors else 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("windows")
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--start", required=True)
    v.add_argument("--end", required=True)
    b = sub.add_parser("build")
    b.add_argument("--data-dir", required=True)
    w = sub.add_parser("verify")
    w.add_argument("--data-dir", required=True)
    w.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    if args.cmd == "windows":
        for s, e, n in windows():
            print(f"{s}\t{e}\t{n}")
        return 0
    return {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
