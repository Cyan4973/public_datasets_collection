#!/usr/bin/env python3
"""Build FCC ULS l_micro assigned-frequency samples (uint64 LE Hz, one sample per grant year).

Pure standard library, local files only (the member spans fetched by download.sh).

  HD.dat (59 fields): [1] unique_system_identifier, [5] license_status,
                      [6] radio_service_code, [7] grant_date (MM/DD/YYYY)
  FR.dat (30 fields): [1] unique_system_identifier, [8] class_station_code,
                      [10] frequency_assigned, [11] frequency_upper_band
                      (decimal MHz, up to 8 places)

Selection is by code and record shape only, never by value:
  * HD radio_service_code in {CF, MG, MW} (Part 101 fixed point-to-point
    microwave); every other service in l_micro (Part 74 TV/aural broadcast
    auxiliary TP/TI/TS/TT/AS/AI/AB/TB, Part 78 CARS CT/CE, WA, PE, ...) is
    excluded and counted.
  * FR rows that authorise a band range (frequency_upper_band set and different
    from frequency_assigned) are excluded and counted: their frequency_assigned
    is a band edge, not a channel centre.
  * One value = one distinct licensed frequency assignment, keyed on
    (unique_system_identifier [1], location_number [6], antenna_number [7],
    integer Hz). Adaptive-modulation (ACM) equipment files one FR record per
    transmitter mode (new frequency_number [26], transmitter model [22], EIRP
    [20]); those repeats of an already-kept key are collapsed to the first
    occurrence in published FR.dat order and counted. Never deduped on value
    alone: the same channel on another antenna or location is kept.
"""
from __future__ import annotations

import argparse
import array
import collections
import json
import re
import sys
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from ulszip import iter_member_lines  # noqa: E402

DATASET_ID = "fcc_uls_micro_frequency_assigned_hz_u64"
SERIES_ID = "frequency_assigned_hz_u64"
HD_FIELDS = 59
FR_FIELDS = 30
U64_LIMIT = 2**64
MIN_SAMPLE_VALUES = 1000
KEPT_SERVICES = {
    "CF": "Common carrier fixed point-to-point microwave (Part 101)",
    "MG": "Microwave industrial/business pool (Part 101)",
    "MW": "Microwave public safety pool (Part 101)",
}
# FCC created in 1934; earlier grant years (01/01/1900 in the file) are placeholders.
MIN_GRANT_YEAR = 1934
# Part 101 fixed microwave spans roughly 0.928-95 GHz. Values outside this
# window are KEPT as published, but each one is listed in ingest_stats.json;
# build and verify fail if there are more than MAX_OUT_OF_BAND (schema change).
BAND_LO_HZ = 900_000_000
BAND_HI_HZ = 95_000_000_000
MAX_OUT_OF_BAND = 2000
# Values that are not a whole number of Hz cannot be stored exactly; they are
# dropped and listed. Fatal above this count.
MAX_NON_INTEGRAL = 200
FREQ_RE = re.compile(r"^(?:[0-9]+\.?[0-9]*|\.[0-9]+)$")
DATE_RE = re.compile(r"^(0[1-9]|1[0-2])/(0[1-9]|[12][0-9]|3[01])/((?:19|20)[0-9]{2})$")


def load_hd(span: Path, member: dict, stats: dict) -> dict[bytes, tuple[str, str, int | None, str]]:
    hd: dict[bytes, tuple[str, str, int | None, str]] = {}
    ragged = 0
    dup = 0
    by_service = collections.Counter()
    for line in iter_member_lines(span, member):
        f = line.split(b"|")
        if len(f) != HD_FIELDS or f[0] != b"HD":
            ragged += 1
            continue
        usi = f[1]
        if usi in hd:
            dup += 1
        svc = f[6].decode("latin-1")
        gd = f[7].decode("latin-1")
        m = DATE_RE.match(gd)
        if gd == "":
            year, why = None, "empty"
        elif not m:
            year, why = None, "unparseable"
        elif int(m.group(3)) < MIN_GRANT_YEAR:
            year, why = None, "placeholder_pre_1934"
        else:
            year, why = int(m.group(3)), ""
        hd[usi] = (f[5].decode("latin-1"), svc, year, why)
        by_service[svc] += 1
    if dup:
        raise SystemExit(f"HD.dat: {dup} duplicate unique_system_identifier values")
    stats["hd_records"] = len(hd)
    stats["hd_ragged_lines_dropped"] = ragged
    stats["hd_records_by_service"] = dict(by_service.most_common())
    return hd


def parse_hz(s: str, line_no: int, what: str) -> Decimal:
    if not FREQ_RE.match(s):
        raise SystemExit(f"FR.dat line {line_no}: unparseable {what} {s!r}")
    return Decimal(s) * 10**6


def bucket_years(year_counts: dict[int, int]) -> list[tuple[int, int]]:
    """Pool consecutive grant years until a pool holds >= MIN_SAMPLE_VALUES; a short trailing pool joins the last sample."""
    buckets: list[list[int]] = []
    pool: list[int] = []
    n = 0
    for y in sorted(year_counts):
        pool.append(y)
        n += year_counts[y]
        if n >= MIN_SAMPLE_VALUES:
            buckets.append(pool)
            pool, n = [], 0
    if pool:
        if not buckets:
            raise SystemExit("fewer than MIN_SAMPLE_VALUES kept values in total")
        buckets[-1].extend(pool)
    return [(b[0], b[-1]) for b in buckets]


def sample_name(first: int, last: int) -> str:
    return f"grant_{first}" if first == last else f"grant_{first}_{last}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--samples-dir", required=True, type=Path)
    ap.add_argument("--index", required=True, type=Path)
    ap.add_argument("--stats", required=True, type=Path)
    a = ap.parse_args()

    meta = json.loads((a.downloads / "download_meta.json").read_text())
    stats: dict = {"snapshot": {k: meta.get(k) for k in ("url", "etag", "last_modified", "archive_size",
                                                         "counts_file_creation_date", "fetched_utc")}}
    hd = load_hd(a.downloads / "HD.dat.span", meta["members"]["HD.dat"], stats)
    print(f"HD records={stats['hd_records']} ragged={stats['hd_ragged_lines_dropped']} by_service={stats['hd_records_by_service']}")

    years = array.array("H")
    values = array.array("Q")
    c = collections.Counter({"fr_ragged_lines_dropped": 0, "fr_no_hd_match_dropped": 0})
    excl_service = collections.Counter()
    excl_range = collections.Counter()
    no_grant = collections.Counter()
    missing_freq = collections.Counter()
    kept_by_service = collections.Counter()
    kept_by_status = collections.Counter()
    kept_by_class = collections.Counter()
    non_integral: list[dict] = []
    out_of_band: list[dict] = []
    seen_keys: set[tuple[bytes, bytes, bytes, int]] = set()
    dup_by_year = collections.Counter()
    dup_by_service = collections.Counter()
    line_no = 0
    for line in iter_member_lines(a.downloads / "FR.dat.span", meta["members"]["FR.dat"]):
        line_no += 1
        f = line.split(b"|")
        if len(f) != FR_FIELDS or f[0] != b"FR":
            c["fr_ragged_lines_dropped"] += 1
            continue
        h = hd.get(f[1])
        if h is None:
            c["fr_no_hd_match_dropped"] += 1
            continue
        status, svc, year, why = h
        cls = f[8].decode("latin-1")
        if svc not in KEPT_SERVICES:
            excl_service[svc] += 1
            continue
        if year is None:
            no_grant[why] += 1
            continue
        s = f[10].decode("latin-1").strip()
        if s == "":
            missing_freq["blank"] += 1
            continue
        hz = parse_hz(s, line_no, "frequency_assigned")
        u = f[11].decode("latin-1").strip()
        if u != "":
            uhz = parse_hz(u, line_no, "frequency_upper_band")
            if uhz != 0 and uhz != hz:
                excl_range[f"{svc}/{cls}"] += 1
                continue
        if hz != hz.to_integral_value():
            non_integral.append({"fr_line": line_no, "radio_service": svc, "class_station": cls,
                                 "license_status": status, "grant_year": year, "frequency_assigned_mhz": s})
            continue
        v = int(hz)
        if v == 0:
            missing_freq["zero"] += 1
            continue
        if v >= U64_LIMIT:
            raise SystemExit(f"FR.dat line {line_no}: {s} MHz does not fit uint64 Hz")
        key = (f[1], f[6], f[7], v)
        if key in seen_keys:
            dup_by_year[year] += 1
            dup_by_service[svc] += 1
            continue
        seen_keys.add(key)
        if v < BAND_LO_HZ or v > BAND_HI_HZ:
            out_of_band.append({"fr_line": line_no, "radio_service": svc, "class_station": cls,
                                "license_status": status, "grant_year": year, "frequency_assigned_mhz": s,
                                "hz": v, "handling": "kept as published"})
        years.append(year)
        values.append(v)
        kept_by_service[svc] += 1
        kept_by_status[status] += 1
        kept_by_class[cls] += 1
    stats["fr_lines"] = line_no
    stats.update(c)
    stats["fr_excluded_by_service"] = dict(excl_service.most_common())
    stats["fr_excluded_by_service_total"] = sum(excl_service.values())
    stats["fr_excluded_range_assignment"] = dict(excl_range.most_common())
    stats["fr_excluded_range_assignment_total"] = sum(excl_range.values())
    stats["fr_grant_date_missing_dropped"] = dict(no_grant)
    stats["fr_frequency_missing_dropped"] = dict(missing_freq)
    stats["fr_duplicate_assignment_mode_rows_dropped_total"] = sum(dup_by_year.values())
    stats["fr_duplicate_assignment_mode_rows_dropped_by_grant_year"] = {str(y): dup_by_year[y] for y in sorted(dup_by_year)}
    stats["fr_duplicate_assignment_mode_rows_dropped_by_service"] = dict(dup_by_service.most_common())
    stats["fr_non_integral_hz_dropped_total"] = len(non_integral)
    stats["fr_non_integral_hz_dropped_rows"] = non_integral
    stats["fr_out_of_band_kept_total"] = len(out_of_band)
    stats["fr_out_of_band_kept_by_service_class"] = dict(collections.Counter(
        f"{r['radio_service']}/{r['class_station']}" for r in out_of_band).most_common())
    stats["fr_out_of_band_kept_rows"] = out_of_band
    if len(non_integral) > MAX_NON_INTEGRAL:
        raise SystemExit(f"{len(non_integral)} non-integral-Hz frequencies (> {MAX_NON_INTEGRAL}); schema change?")
    if len(out_of_band) > MAX_OUT_OF_BAND:
        raise SystemExit(f"{len(out_of_band)} kept values outside 0.9-95 GHz (> {MAX_OUT_OF_BAND}); "
                         "a non-Part-101 regime entered the kept services")
    stats["fr_kept"] = len(values)
    stats["fr_kept_by_service"] = dict(kept_by_service.most_common())
    stats["fr_kept_by_license_status"] = dict(kept_by_status.most_common())
    stats["fr_kept_by_class_station"] = dict(kept_by_class.most_common())

    year_counts = collections.Counter(years)
    stats["kept_by_grant_year"] = {str(y): year_counts[y] for y in sorted(year_counts)}
    buckets = bucket_years(year_counts)
    which = {}
    for i, (y0, y1) in enumerate(buckets):
        for y in range(y0, y1 + 1):
            which[y] = i
    out = [array.array("Q") for _ in buckets]
    for y, v in zip(years, values):
        out[which[y]].append(v)

    series_dir = a.samples_dir / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for old in series_dir.glob("*.bin"):
        old.unlink()
    a.index.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    allc = collections.Counter()
    for (y0, y1), arr in zip(buckets, out):
        path = series_dir / f"{sample_name(y0, y1)}.bin"
        data = array.array("Q", arr)
        if data.itemsize != 8:
            raise SystemExit("array('Q') is not 8 bytes on this platform")
        if sys.byteorder == "big":
            data.byteswap()
        path.write_bytes(data.tobytes())
        cnt = collections.Counter(arr)
        allc.update(cnt)
        top_v, top_n = cnt.most_common(1)[0]
        share = top_n / len(arr)
        if share >= 0.8:
            print(f"WARNING: fill: {path.name} most frequent value {top_v} Hz fills {share:.1%}")
        ge32 = sum(1 for v in arr if v >= 2**32)
        adj = sum(1 for i in range(1, len(arr)) if arr[i] == arr[i - 1]) / max(1, len(arr) - 1)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(a.data_root)),
            "numeric_kind": "uint", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": 8 * len(arr), "value_count": len(arr),
            "grant_year_first": y0, "grant_year_last": y1,
            "min_value": min(arr), "max_value": max(arr), "distinct_values": len(cnt),
            "top_value": top_v, "top_value_share": round(share, 6),
            "share_ge_2_32": round(ge32 / len(arr), 6),
            "adjacent_repeat_share": round(adj, 6),
        })
        print(f"sample {path.name} years={y0}-{y1} values={len(arr)} min={min(arr)} max={max(arr)} "
              f"distinct={len(cnt)} top={top_v}@{share:.2%} ge2^32={ge32 / len(arr):.1%} adj_repeat={adj:.2%}")
    with a.index.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats["samples"] = len(rows)
    stats["total_values"] = sum(r["value_count"] for r in rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    stats["distinct_values_overall"] = len(allc)
    stats["share_ge_2_32_overall"] = round(sum(n for v, n in allc.items() if v >= 2**32) / max(1, stats["total_values"]), 6)
    stats["top_values_overall"] = [[v, n] for v, n in allc.most_common(10)]
    bands = collections.Counter()
    for v, n in allc.items():
        bands[f"{v // 10**9} GHz"] += n
    stats["kept_by_ghz_floor"] = dict(sorted(bands.items(), key=lambda kv: int(kv[0].split()[0])))
    stats["buckets"] = [sample_name(y0, y1) for y0, y1 in buckets]
    a.stats.parent.mkdir(parents=True, exist_ok=True)
    a.stats.write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items()
                      if k not in ("kept_by_grant_year", "fr_out_of_band_kept_rows",
                                  "fr_duplicate_assignment_mode_rows_dropped_by_grant_year", "fr_non_integral_hz_dropped_rows")},
                     indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
