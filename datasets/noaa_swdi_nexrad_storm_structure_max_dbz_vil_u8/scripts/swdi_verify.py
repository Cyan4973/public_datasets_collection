#!/usr/bin/env python3
"""Independently re-derive and check the SWDI nx3structure uint8 MAX_REFLECT samples.

Uses a separate text-mode parse of the yearly gzips (not the build code), the
same row policy, and compares every re-derived radar-year array byte for byte
with the emitted files, the sample index, and the manifest totals. It also
enforces the stored-order invariant of the NCEI export: within each radar's
kept stream, consecutive rows with the same ZTIME (one volume scan) have
non-decreasing MAX_REFLECT. Any violation fails verification.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "noaa_swdi_nexrad_storm_structure_max_dbz_vil_u8"
SERIES_ID = "max_reflect_dbz_u8"
COLUMNS = ["ZTIME", "LON", "LAT", "WSR_ID", "CELL_ID", "RANGE", "AZIMUTH", "BASE_HEIGHT", "TOP_HEIGHT", "VIL", "MAX_REFLECT", "HEIGHT"]
ID_RE = re.compile(r"[KP][A-Z]{3}|TJUA")
INT_RE = re.compile(r"[0-9]{1,3}")
ALIAS_IDS = frozenset(["KJUA"])  # pattern-matching ID that is not a WSR-88D site (TJUA alias)
MIN_RADAR_YEARS_PER_YEAR = 100
MIN_DISTINCT = 20


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def rederive(year: int, path: Path) -> tuple[dict[str, bytearray], int, int, int, int]:
    out: dict[str, bytearray] = {}
    last: dict[str, tuple[str, int]] = {}
    current_scan: dict[str, tuple[str, set[str]]] = {}
    col = {name: i for i, name in enumerate(COLUMNS)}
    i_vil, i_mr, i_id, i_t = col["VIL"], col["MAX_REFLECT"], col["WSR_ID"], col["ZTIME"]
    ystr = str(year)
    saw_header = False
    pairs = violations = dups = aliases = 0
    with gzip.open(path, "rt", encoding="ascii", errors="replace", newline="") as fh:
        for line in fh:
            line = line.rstrip("\r\n")
            if not line:
                continue
            if line[0] == "#":
                if line[1:].split(",") == COLUMNS:
                    saw_header = True
                continue
            parts = line.split(",")
            if len(parts) != len(COLUMNS):
                continue
            t = parts[i_t]
            if not (len(t) == 14 and t.isdigit() and t[:4] == ystr):
                continue
            wsr = parts[i_id]
            if not ID_RE.fullmatch(wsr):
                continue
            if wsr in ALIAS_IDS:
                aliases += 1
                continue
            v, m = parts[i_vil], parts[i_mr]
            if not (INT_RE.fullmatch(v) and INT_RE.fullmatch(m)):
                continue
            vi, mi = int(v), int(m)
            if vi > 255 or mi > 255:
                continue
            # VIL only gates row validity; it is not emitted.
            scan = current_scan.get(wsr)
            if scan is None or scan[0] != t:
                scan = (t, set())
                current_scan[wsr] = scan
            if line in scan[1]:
                dups += 1
                continue
            scan[1].add(line)
            prev = last.get(wsr)
            if prev is not None and prev[0] == t:
                pairs += 1
                if mi < prev[1]:
                    violations += 1
            last[wsr] = (t, mi)
            buf = out.get(wsr)
            if buf is None:
                buf = out[wsr] = bytearray()
            buf.append(mi)
    if not saw_header:
        fail(f"{path}: column header not found")
    return out, pairs, violations, dups, aliases


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--year-file", action="append", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--min-detections", type=int, default=1000)
    ap.add_argument("--min-radar-years-per-year", type=int, default=MIN_RADAR_YEARS_PER_YEAR)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    if not index_path.is_file():
        fail(f"missing index {index_path}")
    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_key = {}
    for r in rows:
        for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness", "element_size_bytes", "sample_size_bytes", "value_count"):
            if k not in r:
                fail(f"index row missing {k}: {r}")
        if r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "uint" or r["bit_width"] != 8 or r["element_size_bytes"] != 1 or r["endianness"] != "little":
            fail(f"bad index row typing: {r}")
        if r["series_id"] != SERIES_ID:
            fail(f"unexpected series {r['series_id']}")
        key = (int(r["year"]), r["wsr_id"])
        if r["wsr_id"] in ALIAS_IDS or any(a in Path(r["sample_path"]).name for a in ALIAS_IDS):
            fail(f"alias (non-WSR-88D) radar indexed: {r}")
        if key in by_key:
            fail(f"duplicate index key {key}")
        by_key[key] = r

    series_dirs = sorted(p.name for p in (data_root / "samples" / DATASET_ID).iterdir() if p.is_dir())
    if series_dirs != [SERIES_ID]:
        fail(f"unexpected series directories under samples/: {series_dirs}")
    bin_files = list((data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    alias_files = [p.name for p in bin_files if any(p.stem.endswith("_" + a) for a in ALIAS_IDS)]
    if alias_files:
        fail(f"alias (non-WSR-88D) sample files present: {alias_files}")
    on_disk = len(bin_files)
    if on_disk != len(rows):
        fail(f"{on_disk} sample files on disk but {len(rows)} index rows")

    matched = set()
    distinct: set[int] = set()
    year_files = sorted((int(y), Path(p)) for y, _, p in (s.partition("=") for s in args.year_file))
    for year, path in year_files:
        print(f"re-deriving year={year} from {path}", flush=True)
        derived, pairs, violations, dups, aliases = rederive(year, path)
        print(f"year={year} same_scan_pairs={pairs} max_reflect_order_violations={violations} "
              f"dropped_exact_duplicate_within_scan={dups} dropped_alias_id={aliases}", flush=True)
        if violations:
            fail(f"year {year}: {violations} within-scan MAX_REFLECT order violations (export not in the ascending regime)")
        if pairs == 0:
            fail(f"year {year}: no multi-cell volume scans found")
        kept = 0
        for wsr in sorted(derived):
            expected = bytes(derived[wsr])
            n = len(expected)
            key = (year, wsr)
            if n < args.min_detections:
                if key in by_key:
                    fail(f"radar-year {year} {wsr} has {n} < {args.min_detections} detections but is indexed")
                continue
            kept += 1
            r = by_key.get(key)
            if r is None:
                fail(f"missing index row for {key}")
            sp = data_root / r["sample_path"]
            if not sp.is_file():
                fail(f"missing sample {sp}")
            actual = sp.read_bytes()
            if actual != expected:
                fail(f"content mismatch for {key}: file={len(actual)} B re-derived={n} B")
            if r["value_count"] != n or r["sample_size_bytes"] != n:
                fail(f"index size mismatch for {key}")
            if r.get("sha256") != hashlib.sha256(expected).hexdigest():
                fail(f"index sha256 mismatch for {key}")
            if r.get("min") != min(expected) or r.get("max") != max(expected):
                fail(f"index min/max mismatch for {key}")
            if min(expected) == max(expected):
                fail(f"constant sample {key}")
            distinct.update(set(expected))
            matched.add(key)
        print(f"year={year} radar_years_kept={kept}", flush=True)
        if kept < args.min_radar_years_per_year:
            fail(f"year {year}: only {kept} radar-years kept (< {args.min_radar_years_per_year})")
        del derived

    extra = set(by_key) - matched
    if extra:
        fail(f"{len(extra)} indexed samples not re-derived, e.g. {sorted(extra)[:3]}")
    if len(distinct) < MIN_DISTINCT:
        fail(f"series {SERIES_ID} degenerate: only {len(distinct)} distinct values")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    mseries = manifest.get("series", [])
    if [s["id"] for s in mseries] != [SERIES_ID]:
        fail(f"manifest series ids {[s['id'] for s in mseries]} != [{SERIES_ID!r}]")
    s = mseries[0]
    total = sum(r["sample_size_bytes"] for r in rows)
    if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total:
        fail(f"manifest totals: manifest=({s.get('sample_count')}, {s.get('total_size_bytes')}) realized=({len(rows)}, {total})")
    counts = sorted(r["value_count"] for r in rows)
    print(f"series={SERIES_ID} samples={len(rows)} bytes={total} median_values={counts[len(counts)//2]} distinct_values={len(distinct)}")
    print(f"verify_ok samples={len(rows)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
