#!/usr/bin/env python3
"""ODRE / RTE eCO2mix regional half-hourly balance -> int16 samples.

Pure standard library. Subcommands:
  list-requests            print "<region> <year> <utc_lo> <utc_hi> <expected_rows>" per CSV export
  validate-meta            check the ODS dataset metadata (license, publisher, schema)
  validate-file            check one region x local-year CSV export
  build                    derive samples + index from local CSV files
  verify                   independent re-derivation and consistency checks
  selftest                 synthetic DST-day test of both derivations

Natural record: one administrative region x one local (Europe/Paris) calendar
year. The source publishes exactly 48 local-clock slots per local day; on the
spring-forward day the two non-existent local slots 02:00 and 02:30 are filler
rows (their date_heure duplicates the real 03:00/03:30 instants, their values
copy a neighbouring slot) and are dropped; on the fall-back day the first
occurrence of local 02:00-02:59 (CEST, 00:00Z-00:59Z) is simply not published,
leaving one 1-hour gap per year in the UTC sequence.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

DATASET_ID = "odre_rte_eco2mix_regional_halfhourly_exchange_nuclear_mw_i16"
ODS_DATASET = "eco2mix-regional-cons-def"
HEADER = ["date_heure", "date", "heure", "nature", "nucleaire", "ech_physiques"]
NATURE_DEF = "Données définitives"
YEARS = list(range(2013, 2026))  # 2026 is partial and 'consolidées' -> excluded
REGIONS = {
    "11": "ile_de_france",
    "24": "centre_val_de_loire",
    "27": "bourgogne_franche_comte",
    "28": "normandie",
    "32": "hauts_de_france",
    "44": "grand_est",
    "52": "pays_de_la_loire",
    "53": "bretagne",
    "75": "nouvelle_aquitaine",
    "76": "occitanie",
    "84": "auvergne_rhone_alpes",
    "93": "provence_alpes_cote_d_azur",
}
NUCLEAR_REGIONS = {"24", "28", "32", "44", "75", "76", "84"}
SERIES = {
    "ech_physiques_mw_i16": ("ech_physiques", sorted(REGIONS)),
    "nucleaire_mw_i16": ("nucleaire", sorted(NUCLEAR_REGIONS)),
}
MAX_NULL_SHARE = 0.001  # at most ~17 null cells per region-year
INT_RE = re.compile(r"^-?\d+$")
UTC_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):00\+00:00$")
EXPECTED_META = {
    "license": "Licence Ouverte v2.0 (Etalab)",
    "license_url": "https://www.etalab.gouv.fr/wp-content/uploads/2017/04/ETALAB-Licence-Ouverte-v2.0.pdf",
    "publisher": "RTE",
}
INDEX_REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"]


# --------------------------------------------------------------------------
# shared helpers
# --------------------------------------------------------------------------

def last_sunday(year: int, month: int) -> date:
    d = (date(year, month + 1, 1) if month < 12 else date(year + 1, 1, 1)) - timedelta(days=1)
    while d.weekday() != 6:
        d -= timedelta(days=1)
    return d


def year_days(year: int) -> int:
    return (date(year + 1, 1, 1) - date(year, 1, 1)).days


def year_utc_bounds(year: int) -> tuple[str, str]:
    # 1 January is always CET (UTC+1): local midnight = 23:00Z of the previous day.
    return f"{year - 1}-12-31T23:00:00Z", f"{year}-12-31T23:00:00Z"


def csv_path(download_dir: Path, region: str, year: int) -> Path:
    return download_dir / "csv" / f"{region}_{year}.csv"


def sample_name(region: str, year: int) -> str:
    return f"{region}_{REGIONS[region]}_{year}"


def read_rows(path: Path) -> list[list[str]]:
    raw = path.read_bytes()
    if not raw.startswith(b"\xef\xbb\xbf"):
        raise SystemExit(f"{path}: missing UTF-8 BOM; not an ODS CSV export")
    text = raw.decode("utf-8-sig")
    reader = csv.reader(text.splitlines(), delimiter=";")
    header = next(reader, None)
    if header != HEADER:
        raise SystemExit(f"{path}: unexpected header {header!r}")
    rows = []
    for lineno, row in enumerate(reader, start=2):
        if len(row) != len(HEADER):
            raise SystemExit(f"{path}:{lineno}: expected {len(HEADER)} fields, got {len(row)}")
        rows.append(row)
    return rows


def utc_seconds(text: str) -> int:
    m = UTC_RE.match(text)
    if not m:
        raise ValueError(f"bad date_heure {text!r}")
    y, mo, d, h, mi = (int(g) for g in m.groups())
    return int(datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timestamp())


# --------------------------------------------------------------------------
# download validation
# --------------------------------------------------------------------------

def cmd_list_requests(_args) -> None:
    for region in sorted(REGIONS):
        for year in YEARS:
            lo, hi = year_utc_bounds(year)
            print(region, year, lo, hi, year_days(year) * 48)


def cmd_validate_meta(args) -> None:
    meta = json.loads(Path(args.path).read_text(encoding="utf-8"))
    if meta.get("dataset_id") != ODS_DATASET:
        raise SystemExit(f"dataset_id {meta.get('dataset_id')!r} != {ODS_DATASET}")
    default = meta["metas"]["default"]
    for key, value in EXPECTED_META.items():
        if default.get(key) != value:
            raise SystemExit(f"metas.default.{key} {default.get(key)!r} != {value!r}")
    if int(default.get("records_count", 0)) < 2_734_848:
        raise SystemExit(f"records_count {default.get('records_count')} below the 2013-2025 definitive row count")
    ftypes = {f["name"]: f["type"] for f in meta.get("fields", [])}
    want = {"date_heure": "datetime", "date": "text", "heure": "text", "nature": "text",
            "nucleaire": "int", "ech_physiques": "int", "code_insee_region": "text"}
    for name, typ in want.items():
        if ftypes.get(name) != typ:
            raise SystemExit(f"field {name} has type {ftypes.get(name)!r}, expected {typ!r}")
    print(f"meta_ok records={default['records_count']} license={default['license']!r} "
          f"modified={default.get('modified')} data_processed={default.get('data_processed')}")


def validate_rows(rows: list[list[str]], year: int, where: str) -> None:
    expected = year_days(year) * 48
    if len(rows) != expected:
        raise SystemExit(f"{where}: row count {len(rows)} != {expected} (48 local slots x {year_days(year)} days)")
    slots = Counter()
    for row in rows:
        dh, d, h, nature, nuc, ech = row
        if not d.startswith(f"{year}-"):
            raise SystemExit(f"{where}: local date {d!r} outside {year}")
        if nature != NATURE_DEF:
            raise SystemExit(f"{where}: nature {nature!r} is not '{NATURE_DEF}'")
        if not re.match(r"^\d{2}:[03]0$", h):
            raise SystemExit(f"{where}: bad heure {h!r}")
        utc_seconds(dh)
        for v in (nuc, ech):
            if v != "" and not INT_RE.match(v):
                raise SystemExit(f"{where}: non-integer MW cell {v!r}")
        slots[(d, h)] += 1
    days = {d for d, _ in slots}
    if len(days) != year_days(year) or any(c != 1 for c in slots.values()):
        raise SystemExit(f"{where}: local (date, heure) slots are not exactly 48 unique per day")


def cmd_validate_file(args) -> None:
    path = Path(args.path)
    rows = read_rows(path)
    validate_rows(rows, args.year, str(path))
    print(f"file_ok {path.name} rows={len(rows)}")


# --------------------------------------------------------------------------
# build derivation (implementation A: positional DST handling)
# --------------------------------------------------------------------------

def derive_region_year(rows: list[list[str]], year: int, where: str):
    """Return (columns, stats); columns maps source field -> list[int] (nulls dropped)."""
    rows = sorted(rows, key=lambda r: (r[1], r[2]))
    spring = last_sunday(year, 3).isoformat()
    autumn = last_sunday(year, 10).isoformat()
    by_slot = {(r[1], r[2]): r for r in rows}
    kept = []
    filler = 0
    filler_dup_values = 0
    for r in rows:
        if r[1] == spring and r[2] in ("02:00", "02:30"):
            real = by_slot[(spring, "03:00" if r[2] == "02:00" else "03:30")]
            if r[0] != real[0]:
                raise SystemExit(f"{where}: spring filler {r[2]} does not duplicate the real instant {real[0]}")
            neighbours = [by_slot[(spring, h)][4:6] for h in ("01:30", "03:00", "03:30")]
            filler_dup_values += int(r[4:6] in neighbours)
            filler += 1
            continue
        kept.append(r)
    if filler != 2:
        raise SystemExit(f"{where}: expected 2 spring filler slots on {spring}, found {filler}")
    ts = [utc_seconds(r[0]) for r in kept]
    big = [(kept[i][1], kept[i][2], ts[i] - ts[i - 1]) for i in range(1, len(ts)) if ts[i] - ts[i - 1] != 1800]
    if len(big) != 1 or big[0] != (autumn, "02:00", 5400):
        raise SystemExit(f"{where}: UTC sequence anomalies {big[:5]} (expected one 1-hour gap at {autumn} 02:00)")
    columns = {}
    stats = {"rows": len(rows), "spring_filler_dropped": filler, "spring_filler_copying_neighbour": filler_dup_values,
             "autumn_gap_hours": 1, "first_utc": kept[0][0], "last_utc": kept[-1][0]}
    for field, col in (("nucleaire", 4), ("ech_physiques", 5)):
        vals = []
        nulls = 0
        for r in kept:
            if r[col] == "":
                nulls += 1
            else:
                v = int(r[col])
                if not -32768 <= v <= 32767:
                    raise SystemExit(f"{where}: {field} value {v} outside int16")
                vals.append(v)
        columns[field] = vals
        stats[f"{field}_nulls"] = nulls
    return columns, stats


def pack(values) -> bytes:
    return struct.pack(f"<{len(values)}h", *values)


def load_manifest(recipe_dir: Path) -> dict:
    with (recipe_dir / "manifest.toml").open("rb") as fh:
        return tomllib.load(fh)


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    download_dir = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    out_rows = []
    stats_all: dict = {"region_years": {}, "excluded_nuclear_regions": {}}
    payloads: dict = {sid: [] for sid in SERIES}
    for region in sorted(REGIONS):
        for year in YEARS:
            path = csv_path(download_dir, region, year)
            if not path.is_file():
                raise SystemExit(f"missing local export {path}; run download.sh")
            rows = read_rows(path)
            validate_rows(rows, year, str(path))
            columns, st = derive_region_year(rows, year, str(path))
            stats_all["region_years"][f"{region}_{year}"] = st
            if region not in NUCLEAR_REGIONS:
                nz = [v for v in columns["nucleaire"] if v != 0]
                if nz:
                    raise SystemExit(f"{path}: non-nuclear region has non-zero nucleaire values")
                stats_all["excluded_nuclear_regions"][f"{region}_{year}"] = {
                    "zero_cells": len(columns["nucleaire"]), "null_cells": st["nucleaire_nulls"]}
            for sid, (field, regions) in SERIES.items():
                if region not in regions:
                    continue
                vals = columns[field]
                null_share = st[f"{field}_nulls"] / (len(vals) + st[f"{field}_nulls"])
                if null_share > MAX_NULL_SHARE:
                    raise SystemExit(f"{path}: {field} null share {null_share:.4f} > {MAX_NULL_SHARE}")
                if len(set(vals)) < 2:
                    raise SystemExit(f"{path}: {field} is constant")
                payloads[sid].append((region, year, vals, st[f"{field}_nulls"], st))
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    summary = {}
    for sid in SERIES:
        sdir = data_root / "samples" / DATASET_ID / sid
        if sdir.exists():
            for old in sdir.glob("*.bin"):
                old.unlink()
        sdir.mkdir(parents=True, exist_ok=True)
        total = 0
        counts = []
        for region, year, vals, nulls, st in payloads[sid]:
            payload = pack(vals)
            out = sdir / f"{sample_name(region, year)}.bin"
            out.write_bytes(payload)
            total += len(payload)
            counts.append(len(vals))
            mode_val, mode_n = Counter(vals).most_common(1)[0]
            out_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(vals),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "min": min(vals),
                "max": max(vals),
                "distinct_values": len(set(vals)),
                "mode_share": round(mode_n / len(vals), 6),
                "null_cells_dropped": nulls,
                "spring_filler_dropped": st["spring_filler_dropped"],
                "region_code": region,
                "region": REGIONS[region],
                "local_year": year,
                "first_utc": st["first_utc"],
                "last_utc": st["last_utc"],
                "source_field": SERIES[sid][0],
            })
        counts.sort()
        summary[sid] = {"samples": len(counts), "values": sum(counts), "bytes": total,
                        "median_values": counts[len(counts) // 2]}
    with index_path.open("w", encoding="utf-8") as idx:
        for row in out_rows:
            idx.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    stats_all["series"] = summary
    stats_path.write_text(json.dumps(stats_all, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    print(f"build_ok samples={len(out_rows)} values={sum(s['values'] for s in summary.values())} "
          f"bytes={sum(s['bytes'] for s in summary.values())}")


# --------------------------------------------------------------------------
# verify (implementation B: local-time -> UTC conversion with the EU rule)
# --------------------------------------------------------------------------

def paris_offset_hours(local: datetime) -> int | None:
    """UTC offset of a Paris wall-clock time; None if non-existent; CET for the ambiguous hour."""
    y = local.year
    spring = datetime.combine(last_sunday(y, 3), datetime.min.time())
    autumn = datetime.combine(last_sunday(y, 10), datetime.min.time())
    if spring + timedelta(hours=2) <= local < spring + timedelta(hours=3):
        return None
    if spring + timedelta(hours=3) <= local < autumn + timedelta(hours=2):
        return 2
    return 1  # includes the repeated 02:00-02:59 of the fall-back day, published once as CET


def verify_derive_file(path: Path, year: int):
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter=";"))
    kept = []
    dropped = 0
    for r in rows:
        local = datetime.strptime(f"{r['date']} {r['heure']}", "%Y-%m-%d %H:%M")
        off = paris_offset_hours(local)
        if off is None:
            dropped += 1
            continue
        utc = (local - timedelta(hours=off)).replace(tzinfo=timezone.utc)
        pub = datetime.fromisoformat(r["date_heure"])
        if utc != pub:
            raise SystemExit(f"{path}: local {r['date']} {r['heure']} -> {utc.isoformat()} != published {r['date_heure']}")
        kept.append((utc, r))
    kept.sort(key=lambda t: t[0])
    if len({t[0] for t in kept}) != len(kept):
        raise SystemExit(f"{path}: duplicate UTC instants after dropping non-existent local slots")
    if dropped != 2:
        raise SystemExit(f"{path}: {dropped} non-existent local slots, expected 2")
    out = {}
    for field in ("nucleaire", "ech_physiques"):
        cells = [r[field] for _, r in kept]
        vals = [int(float(c)) for c in cells if c.strip() != ""]
        if any(float(c) != int(float(c)) for c in cells if c.strip() != ""):
            raise SystemExit(f"{path}: {field} has a non-integer value")
        out[field] = (vals, len(cells) - len(vals))
    return out


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = load_manifest(recipe_dir)
    index = {}
    with index_path.open(encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            missing = [k for k in INDEX_REQUIRED if k not in row]
            if missing:
                raise SystemExit(f"index row lacks {missing}: {row.get('sample_path')}")
            if (row["dataset_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                    row["element_size_bytes"]) != (DATASET_ID, "int", 16, "little", 2):
                raise SystemExit(f"index row has wrong type metadata: {row}")
            index[row["sample_path"]] = row
    expected_paths = set()
    totals = {sid: [0, 0, []] for sid in SERIES}
    for region in sorted(REGIONS):
        for year in YEARS:
            cols = verify_derive_file(csv_path(download_dir, region, year), year)
            if region not in NUCLEAR_REGIONS and any(v != 0 for v in cols["nucleaire"][0]):
                raise SystemExit(f"{region} {year}: non-nuclear region has non-zero nucleaire")
            for sid, (field, regions) in SERIES.items():
                if region not in regions:
                    continue
                vals, nulls = cols[field]
                if nulls / (nulls + len(vals)) > MAX_NULL_SHARE:
                    raise SystemExit(f"{region} {year} {field}: null share above {MAX_NULL_SHARE}")
                if any(v < -32768 or v > 32767 for v in vals):
                    raise SystemExit(f"{region} {year} {field}: value outside int16")
                if len(set(vals)) < 2:
                    raise SystemExit(f"{region} {year} {field}: constant series")
                rel = f"samples/{DATASET_ID}/{sid}/{sample_name(region, year)}.bin"
                expected_paths.add(rel)
                payload = (data_root / rel).read_bytes()
                if payload != b"".join(struct.pack("<h", v) for v in vals):
                    raise SystemExit(f"{rel}: payload differs from independent re-derivation")
                row = index.get(rel)
                if row is None:
                    raise SystemExit(f"{rel}: missing from index")
                checks = {"series_id": sid, "value_count": len(vals), "sample_size_bytes": 2 * len(vals),
                          "sha256": hashlib.sha256(payload).hexdigest(), "min": min(vals), "max": max(vals),
                          "null_cells_dropped": nulls}
                for k, v in checks.items():
                    if row.get(k) != v:
                        raise SystemExit(f"{rel}: index {k}={row.get(k)!r} != {v!r}")
                if Counter(vals).most_common(1)[0][1] / len(vals) >= 0.8:
                    print(f"WARN fill: {rel} has one value covering >= 80% of samples")
                totals[sid][0] += 1
                totals[sid][1] += len(payload)
                totals[sid][2].append(len(vals))
    extra = set(index) - expected_paths
    if extra:
        raise SystemExit(f"index has unexpected rows: {sorted(extra)[:5]}")
    for sid in SERIES:
        sdir = data_root / "samples" / DATASET_ID / sid
        on_disk = {f"samples/{DATASET_ID}/{sid}/{p.name}" for p in sdir.glob("*.bin")}
        if on_disk != {p for p in expected_paths if f"/{sid}/" in p}:
            raise SystemExit(f"{sid}: stray or missing sample files on disk")
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid, (n, nbytes, counts) in totals.items():
        ms = mseries[sid]
        if ms["sample_count"] != n or ms["total_size_bytes"] != nbytes:
            raise SystemExit(f"{sid}: manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                             f"!= realized {n}/{nbytes}")
        counts.sort()
        median = counts[len(counts) // 2]
        if median < 1000:
            raise SystemExit(f"{sid}: median value count {median} < 1000")
        print(f"verify_series_ok {sid} samples={n} values={sum(counts)} bytes={nbytes} median={median}")
    print(f"verify_ok samples={len(expected_paths)}")


# --------------------------------------------------------------------------
# self-test on synthetic DST days
# --------------------------------------------------------------------------

def synth_year(year: int) -> list[list[str]]:
    rows = []
    d = date(year, 1, 1)
    spring, autumn = last_sunday(year, 3), last_sunday(year, 10)
    k = 0
    while d.year == year:
        for slot in range(48):
            h, m = divmod(slot * 30, 60)
            local = datetime(d.year, d.month, d.day, h, m)
            off = paris_offset_hours(local)
            if off is None:  # filler maps onto the real +1h instant, like the source
                off = 1
            utc = local - timedelta(hours=off)
            k += 1
            nuc = "" if k == 1 else str(5000 + (k * 7) % 900)
            ech = "" if k == 1 else str(-3000 + (k * 13) % 6000)
            rows.append([utc.strftime("%Y-%m-%dT%H:%M:00+00:00"), d.isoformat(), f"{h:02d}:{m:02d}",
                         NATURE_DEF, nuc, ech])
        d += timedelta(days=1)
    by = {(r[1], r[2]): r for r in rows}
    for hh, src in (("02:00", "03:00"), ("02:30", "01:30")):
        by[(spring.isoformat(), hh)][4:6] = by[(spring.isoformat(), src)][4:6]
    # drop the CEST occurrence: source has only 48 slots on the fall-back day, already the case
    del autumn
    return rows


def cmd_selftest(_args) -> None:
    import tempfile
    for year in (2016, 2023):
        rows = synth_year(year)
        validate_rows(rows, year, f"synthetic {year}")
        cols_a, st = derive_region_year(rows, year, f"synthetic {year}")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.csv"
            p.write_bytes(b"\xef\xbb\xbf" + ("\r\n".join([";".join(HEADER)] + [";".join(r) for r in rows]) + "\r\n").encode())
            read_rows(p)
            cols_b = verify_derive_file(p, year)
        for f in ("nucleaire", "ech_physiques"):
            assert cols_a[f] == cols_b[f][0], f
            assert st[f"{f}_nulls"] == cols_b[f][1] == 1
            assert len(cols_a[f]) == year_days(year) * 48 - 3
            assert struct.unpack(f"<{len(cols_a[f])}h", pack(cols_a[f])) == tuple(cols_a[f])
        print(f"selftest_ok {year} values={len(cols_a['ech_physiques'])} stats={st}")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list-requests")
    p = sub.add_parser("validate-meta")
    p.add_argument("--path", required=True)
    p = sub.add_parser("validate-file")
    p.add_argument("--path", required=True)
    p.add_argument("--year", type=int, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--recipe-dir", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"list-requests": cmd_list_requests, "validate-meta": cmd_validate_meta, "validate-file": cmd_validate_file,
     "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
