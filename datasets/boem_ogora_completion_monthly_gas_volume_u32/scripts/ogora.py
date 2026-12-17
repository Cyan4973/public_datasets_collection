#!/usr/bin/env python3
"""Build and verify BOEM OGOR-A completion monthly production volume samples.

Pure standard library. `build` parses each pinned delimited zip with the csv
module. `verify` re-derives every sample with a separate line splitter and
compares the bytes, then checks the index, manifest and degeneracy rules.

Primary rows: DAYS_ON_PROD in 1..31 and PRODUCT_CODE in {O, G}, meaning
producing oil-well and gas-well completion-months. Service/injection (S),
unknown (U), and other codes are counted but not emitted.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import io
import json
import re
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "boem_ogora_completion_monthly_gas_volume_u32"
GAS = "boem_ogora_completion_monthly_gas_volume_u32"
OIL = "boem_ogora_completion_monthly_oil_volume_u32"
DAYS = "boem_ogora_completion_days_on_prod_u8"
SERIES = {
    GAS: {"kind": "uint", "width": 32, "typecode": "I", "field": 6, "role": "primary"},
    OIL: {"kind": "uint", "width": 32, "typecode": "I", "field": 5, "role": "primary"},
    DAYS: {"kind": "uint", "width": 8, "typecode": "B", "field": 3, "role": "auxiliary"},
}
NFIELDS = 19
KEEP_CODES = ("O", "G")
MIN_ROWS_PER_YEAR = 1000
U32_MAX = 2**32 - 1
NAME_RE = re.compile(r"ogora(\d{4})(?:-(\d{4}))?delimit\.zip")
VOL_RE = re.compile(r"\d{1,9}")
DAYS_RE = re.compile(r"\d{1,2}")
DATE_RE = re.compile(r"\d{6}")

assert sys.byteorder == "little", "samples are written with native array byte order"


def read_pins(path: Path) -> list[tuple[str, int, int]]:
    out = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line or line.startswith("#"):
            continue
        name = line.split("\t")[0]
        m = NAME_RE.fullmatch(name)
        if not m:
            raise SystemExit(f"bad resource name {name}")
        out.append((name, int(m.group(1)), int(m.group(2) or m.group(1))))
    return out


def open_member(zip_path: Path):
    zf = zipfile.ZipFile(zip_path)
    infos = zf.infolist()
    expected = zip_path.name[:-4] + ".txt"
    if len(infos) != 1 or infos[0].filename != expected:
        raise SystemExit(f"{zip_path.name}: expected single member {expected}")
    return zf, zf.open(infos[0])


def parse_volume(text: str, where: str) -> int:
    if not VOL_RE.fullmatch(text):
        raise SystemExit(f"{where}: non-numeric or negative volume {text!r}")
    value = int(text)
    if value > U32_MAX:
        raise SystemExit(f"{where}: volume {value} exceeds uint32")
    return value


class Collector:
    """Shared per-row filter. Rows are passed as already-split field lists."""

    def __init__(self, name: str, y0: int, y1: int):
        self.name, self.y0, self.y1 = name, y0, y1
        self.years: dict[int, dict[str, array.array]] = {}
        self.stats = collections.Counter()
        self.codes = collections.Counter()
        self.kept_codes = collections.Counter()
        self.last_month: dict[int, int] = {}

    def add(self, row: list[str], lineno: int) -> None:
        where = f"{self.name}:{lineno}"
        if len(row) != NFIELDS:
            raise SystemExit(f"{where}: {len(row)} fields, expected {NFIELDS}")
        self.stats["rows"] += 1
        date = row[2]
        if not DATE_RE.fullmatch(date):
            raise SystemExit(f"{where}: bad PRODUCTION_DATE {date!r}")
        year, month = int(date[:4]), int(date[4:])
        if not (self.y0 <= year <= self.y1) or not (1 <= month <= 12):
            raise SystemExit(f"{where}: PRODUCTION_DATE {date} outside file span {self.y0}-{self.y1}")
        days_text = row[3].strip()
        if days_text == "":
            # 13 records in 1983-1997 carry a blank DAYS_ON_PROD (all with zero
            # volumes); a blank is "no producing days reported", not a value.
            self.codes[row[4].strip()] += 1
            self.stats["rows_days_blank"] += 1
            return
        if not DAYS_RE.fullmatch(days_text):
            raise SystemExit(f"{where}: non-numeric DAYS_ON_PROD {row[3]!r}")
        days = int(days_text)
        code = row[4].strip()
        self.codes[code] += 1
        if days == 0:
            self.stats["rows_days_zero"] += 1
            return
        if days > 31:
            self.stats["rows_days_over_31"] += 1
            return
        if code not in KEEP_CODES:
            self.stats["rows_producing_other_code"] += 1
            return
        gas = parse_volume(row[6].strip(), where + " MON_G_PROD_VOL")
        oil = parse_volume(row[5].strip(), where + " MON_O_PROD_VOL")
        bucket = self.years.get(year)
        if bucket is None:
            bucket = {sid: array.array(spec["typecode"]) for sid, spec in SERIES.items()}
            self.years[year] = bucket
        bucket[GAS].append(gas)
        bucket[OIL].append(oil)
        bucket[DAYS].append(days)
        self.kept_codes[code] += 1
        self.stats["rows_kept"] += 1


def parse_with_csv(zip_path: Path, y0: int, y1: int) -> Collector:
    col = Collector(zip_path.name, y0, y1)
    zf, raw = open_member(zip_path)
    with zf, raw:
        reader = csv.reader(io.TextIOWrapper(raw, encoding="ascii", newline=""))
        for lineno, row in enumerate(reader, 1):
            col.add(row, lineno)
    return col


def parse_with_split(zip_path: Path, y0: int, y1: int) -> Collector:
    """Independent splitter used by verify: every field is double-quoted."""
    col = Collector(zip_path.name, y0, y1)
    zf, raw = open_member(zip_path)
    fallback = 0
    with zf, raw:
        for lineno, line in enumerate(io.TextIOWrapper(raw, encoding="ascii"), 1):
            line = line.rstrip("\r\n")
            row = None
            if len(line) >= 2 and line[0] == '"' and line[-1] == '"' and '""' not in line[1:-1].replace('","', ""):
                row = line[1:-1].split('","')
            if row is None or len(row) != NFIELDS:
                row = next(csv.reader([line]))
                fallback += 1
            col.add(row, lineno)
    col.stats["verify_csv_fallback_lines"] = fallback
    return col


def sample_rel(series_id: str, year: int) -> str:
    return f"samples/{DATASET_ID}/{series_id}/{year}.bin"


def build(args) -> None:
    data_root = Path(args.data_root)
    pins = read_pins(Path(args.pins))
    samples_dir = data_root / "samples" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for sid in SERIES:
        d = samples_dir / sid
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows_out = []
    resource_stats = {}
    seen_years: set[int] = set()
    dropped_years = {}
    for name, y0, y1 in pins:
        col = parse_with_csv(Path(args.downloads) / name, y0, y1)
        resource_stats[name] = {
            "stats": dict(col.stats),
            "product_codes_all_rows": dict(col.codes),
            "product_codes_kept": dict(col.kept_codes),
            "kept_rows_by_year": {str(y): len(b[GAS]) for y, b in sorted(col.years.items())},
        }
        print(f"parsed {name}: {dict(col.stats)}", flush=True)
        for year, bucket in sorted(col.years.items()):
            if year in seen_years:
                raise SystemExit(f"year {year} appears in more than one resource")
            seen_years.add(year)
            n = len(bucket[GAS])
            if n < MIN_ROWS_PER_YEAR:
                dropped_years[str(year)] = n
                continue
            for sid, spec in SERIES.items():
                arr = bucket[sid]
                raw = arr.tobytes()
                rel = sample_rel(sid, year)
                (data_root / rel).write_bytes(raw)
                vals = arr.tolist()
                rows_out.append({
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": rel,
                    "numeric_kind": spec["kind"],
                    "bit_width": spec["width"],
                    "endianness": "little",
                    "element_size_bytes": spec["width"] // 8,
                    "sample_size_bytes": len(raw),
                    "value_count": len(arr),
                    "role": spec["role"],
                    "production_year": year,
                    "source_resource": name,
                    "min": min(vals),
                    "max": max(vals),
                    "zero_count": vals.count(0),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                })
    rows_out.sort(key=lambda r: (list(SERIES).index(r["series_id"]), r["production_year"]))
    with index_path.open("w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {}
    for sid in SERIES:
        rs = [r for r in rows_out if r["series_id"] == sid]
        summary[sid] = {
            "sample_count": len(rs),
            "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
            "value_count": sum(r["value_count"] for r in rs),
            "years": [r["production_year"] for r in rs],
        }
    stats = {"resources": resource_stats, "dropped_years_below_min_rows": dropped_years, "series": summary}
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for sid, s in summary.items():
        print(f"series {sid}: samples={s['sample_count']} values={s['value_count']} bytes={s['total_size_bytes']} "
              f"years={s['years'][0] if s['years'] else None}..{s['years'][-1] if s['years'] else None}")
    print(f"dropped_years_below_{MIN_ROWS_PER_YEAR}={dropped_years}")


def verify(args) -> None:
    data_root = Path(args.data_root)
    pins = read_pins(Path(args.pins))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {(r["series_id"], r["production_year"]): r for r in rows}
    if len(by_key) != len(rows):
        raise SystemExit("duplicate (series, year) rows in index")

    expected_keys = set()
    failures = []
    for name, y0, y1 in pins:
        col = parse_with_split(Path(args.downloads) / name, y0, y1)
        print(f"re-derived {name}: rows={col.stats['rows']} kept={col.stats['rows_kept']} "
              f"csv_fallback={col.stats['verify_csv_fallback_lines']}", flush=True)
        for year, bucket in col.years.items():
            if len(bucket[GAS]) < MIN_ROWS_PER_YEAR:
                if any(k[1] == year for k in by_key):
                    failures.append(f"year {year} below {MIN_ROWS_PER_YEAR} rows but indexed")
                continue
            for sid, spec in SERIES.items():
                expected_keys.add((sid, year))
                r = by_key.get((sid, year))
                if r is None:
                    failures.append(f"missing index row {sid} {year}")
                    continue
                raw = bucket[sid].tobytes()
                path = data_root / r["sample_path"]
                disk = path.read_bytes()
                if disk != raw:
                    failures.append(f"{r['sample_path']}: bytes differ from re-derivation")
                if r["source_resource"] != name or r["sample_path"] != sample_rel(sid, year):
                    failures.append(f"{sid} {year}: provenance/path mismatch")
                if hashlib.sha256(disk).hexdigest() != r["sha256"]:
                    failures.append(f"{r['sample_path']}: sha256 mismatch")
                n = len(bucket[sid])
                size = n * spec["width"] // 8
                if r["value_count"] != n or r["sample_size_bytes"] != size or len(disk) != size:
                    failures.append(f"{r['sample_path']}: count/size mismatch")
                if r["value_count"] != len(disk) // (spec["width"] // 8):
                    failures.append(f"{r['sample_path']}: value_count disagrees with file size")
                if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != (
                        spec["kind"], spec["width"], "little", spec["width"] // 8):
                    failures.append(f"{r['sample_path']}: type fields wrong")
                vals = bucket[sid].tolist()
                if (r["min"], r["max"], r["zero_count"]) != (min(vals), max(vals), vals.count(0)):
                    failures.append(f"{r['sample_path']}: min/max/zero_count mismatch")
                # degeneracy rules
                distinct = len(set(vals))
                zero_frac = vals.count(0) / n
                if sid == GAS:
                    if distinct < 500 or zero_frac > 0.5 or max(vals) <= 65535:
                        failures.append(f"{sid} {year}: degenerate (distinct={distinct} zero_frac={zero_frac:.3f} max={max(vals)})")
                elif sid == OIL:
                    if distinct < 500 or zero_frac > 0.8:
                        failures.append(f"{sid} {year}: degenerate (distinct={distinct} zero_frac={zero_frac:.3f})")
                elif sid == DAYS:
                    if distinct < 2 or min(vals) < 1 or max(vals) > 31:
                        failures.append(f"{sid} {year}: days outside 1..31 or constant")
            if not (len(bucket[GAS]) == len(bucket[OIL]) == len(bucket[DAYS])):
                failures.append(f"{year}: series not row-aligned")
    extra = set(by_key) - expected_keys
    if extra:
        failures.append(f"index rows without re-derived source: {sorted(extra)[:5]}")

    # manifest consistency
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    if set(mseries) != set(SERIES):
        failures.append(f"manifest series {sorted(mseries)} != {sorted(SERIES)}")
    for sid, spec in SERIES.items():
        rs = [r for r in rows if r["series_id"] == sid]
        ms = mseries.get(sid, {})
        size = sum(r["sample_size_bytes"] for r in rs)
        if ms.get("sample_count") != len(rs) or ms.get("total_size_bytes") != size:
            failures.append(f"manifest {sid}: sample_count/total_size_bytes {ms.get('sample_count')}/{ms.get('total_size_bytes')} "
                            f"!= realized {len(rs)}/{size}")
        if ms.get("role") != spec["role"]:
            failures.append(f"manifest {sid}: role {ms.get('role')} != {spec['role']}")
        ondisk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / sid).glob("*"))
        if ondisk != sorted(Path(r["sample_path"]).name for r in rs):
            failures.append(f"{sid}: stray or missing files in sample directory")
    gas_rows = [r for r in rows if r["series_id"] == GAS]
    gas_values = sum(r["value_count"] for r in gas_rows)
    counts = sorted(r["value_count"] for r in gas_rows)
    median = counts[len(counts) // 2] if counts else 0
    if len(gas_rows) < 20 or gas_values < 10000 or median < 1000:
        failures.append(f"gas series below floor/scope: samples={len(gas_rows)} values={gas_values} median={median}")
    if failures:
        for f in failures[:50]:
            print("FAIL", f)
        raise SystemExit(f"verify failed with {len(failures)} problems")
    print(f"verify_ok samples_per_series={len(gas_rows)} gas_values={gas_values} median_values={median}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build", "verify"])
    ap.add_argument("--pins", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest")
    args = ap.parse_args()
    if args.command == "build":
        build(args)
    else:
        if not args.manifest:
            raise SystemExit("--manifest required for verify")
        verify(args)


if __name__ == "__main__":
    main()
