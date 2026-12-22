#!/usr/bin/env python3
"""Build FCC ULS l_LMpriv assigned-frequency samples (uint32 LE Hz, one sample per grant year).

Pure standard library, local files only (the member spans fetched by download.sh).

  HD.dat (59 fields): [1] unique_system_identifier, [5] license_status,
                      [6] radio_service_code, [7] grant_date (MM/DD/YYYY)
  FR.dat (30 fields): [1] unique_system_identifier, [8] class_station_code,
                      [10] frequency_assigned (decimal MHz, up to 8 places)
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

DATASET_ID = "fcc_uls_lmpriv_frequency_assigned_hz_u32"
SERIES_ID = "frequency_assigned_hz_u32"
HD_FIELDS = 30 + 29  # 59
FR_FIELDS = 30
U32_LIMIT = 2**32
MIN_SAMPLE_VALUES = 1000
# Radio services inside l_LMpriv that are not land-mobile communication channels.
EXCLUDED_SERVICES = {
    "RS": "Radiolocation Service (speed radar, wind profilers; 10.5-35.5 GHz)",
    "PA": "4.9 GHz public safety broadband service (4940-4990 MHz)",
    "PB": "4.9 GHz public safety band, second code (all assignments 4940-4990 MHz)",
    "IQ": "Intelligent Transportation Service, public safety (5.85-5.925 GHz DSRC)",
    "QQ": "Intelligent Transportation Service, non-public-safety (5.85-5.925 GHz DSRC)",
}
# After the service/class exclusions a handful of legacy land-mobile rows still
# carry microwave-band or mistyped frequencies (e.g. 10580 MHz radar entered as
# class MO, 486.73750007 MHz).  They are dropped as out-of-domain, each one is
# listed in ingest_stats.json, and the build is fatal if there are more than this.
MAX_OUT_OF_DOMAIN = 200
# Radiolocation station classes, excluded in whatever radio service they appear
# (base class plus any suffix letter, e.g. MR, MRT, LR, LRT, WDX, WDXT, WDXS).
EXCLUDED_CLASS_PREFIXES = ("MR", "LR", "WDX")
FREQ_RE = re.compile(r"^(?:[0-9]+\.?[0-9]*|\.[0-9]+)$")
DATE_RE = re.compile(r"^(0[1-9]|1[0-2])/(0[1-9]|[12][0-9]|3[01])/((?:19|20)[0-9]{2})$")


def class_excluded(cls: str) -> bool:
    return cls.startswith(EXCLUDED_CLASS_PREFIXES)


def load_hd(span: Path, member: dict, stats: dict) -> dict[bytes, tuple[str, str, int | None]]:
    hd: dict[bytes, tuple[str, str, int | None]] = {}
    ragged = 0
    dup = 0
    bad_date = collections.Counter()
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
        year = int(m.group(3)) if m else None
        if year is None:
            bad_date["empty" if gd == "" else "unparseable"] += 1
        hd[usi] = (f[5].decode("latin-1"), svc, year)
    if dup:
        raise SystemExit(f"HD.dat: {dup} duplicate unique_system_identifier values")
    stats["hd_records"] = len(hd)
    stats["hd_ragged_lines_dropped"] = ragged
    stats["hd_grant_date_missing"] = dict(bad_date)
    return hd


def to_hz(s: str, line_no: int) -> tuple[int | None, str]:
    """Exact Hz, or (None, reason) for a non-integral Hz or >= 2^32 value. Junk strings are fatal."""
    if not FREQ_RE.match(s):
        raise SystemExit(f"FR.dat line {line_no}: unparseable frequency_assigned {s!r}")
    hz = Decimal(s) * 10**6
    if hz != hz.to_integral_value():
        return None, "non_integral_hz"
    v = int(hz)
    if v >= U32_LIMIT:
        return None, "ge_2_32_hz"
    return v, ""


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
    stats: dict = {"snapshot": {k: meta[k] for k in ("url", "etag", "last_modified", "archive_size", "fetched_utc")}}
    hd = load_hd(a.downloads / "HD.dat.span", meta["members"]["HD.dat"], stats)
    print(f"HD records={stats['hd_records']} ragged={stats['hd_ragged_lines_dropped']} grant_date_missing={stats['hd_grant_date_missing']}")

    years = array.array("H")
    values = array.array("I")
    c = collections.Counter()
    excl_service = collections.Counter()
    excl_class = collections.Counter()
    no_grant = collections.Counter()
    missing_freq = collections.Counter()
    kept_by_service = collections.Counter()
    kept_by_status = collections.Counter()
    out_of_domain: list[dict] = []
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
        status, svc, year = h
        cls = f[8].decode("latin-1")
        if svc in EXCLUDED_SERVICES:
            excl_service[f"{svc}/{cls}"] += 1
            continue
        if class_excluded(cls):
            excl_class[f"{svc}/{cls}"] += 1
            continue
        if year is None:
            no_grant[status] += 1
            continue
        s = f[10].decode("latin-1").strip()
        if s == "":
            missing_freq["blank"] += 1
            continue
        v, why = to_hz(s, line_no)
        if v is None:
            out_of_domain.append({"fr_line": line_no, "reason": why, "radio_service": svc,
                                  "class_station": cls, "license_status": status,
                                  "grant_year": year, "frequency_assigned_mhz": s})
            continue
        if v == 0:
            missing_freq["zero"] += 1
            continue
        years.append(year)
        values.append(v)
        kept_by_service[svc] += 1
        kept_by_status[status] += 1
    stats["fr_lines"] = line_no
    stats.update(c)
    stats["fr_excluded_by_service"] = dict(sorted(excl_service.items()))
    stats["fr_excluded_by_service_total"] = sum(excl_service.values())
    stats["fr_excluded_by_class"] = dict(sorted(excl_class.items()))
    stats["fr_excluded_by_class_total"] = sum(excl_class.values())
    stats["fr_grant_date_missing_dropped_by_status"] = dict(no_grant)
    stats["fr_frequency_missing_dropped"] = dict(missing_freq)
    stats["fr_out_of_domain_dropped_total"] = len(out_of_domain)
    stats["fr_out_of_domain_dropped_by_reason"] = dict(collections.Counter(r["reason"] for r in out_of_domain))
    stats["fr_out_of_domain_dropped_by_service_class"] = dict(sorted(collections.Counter(
        f"{r['radio_service']}/{r['class_station']}" for r in out_of_domain).items()))
    stats["fr_out_of_domain_dropped_rows"] = out_of_domain
    if len(out_of_domain) > MAX_OUT_OF_DOMAIN:
        raise SystemExit(f"{len(out_of_domain)} out-of-domain frequencies after service/class exclusion "
                         f"(> {MAX_OUT_OF_DOMAIN}); exclude the responsible service/class by code instead")
    stats["fr_kept"] = len(values)
    stats["fr_kept_by_service"] = dict(kept_by_service.most_common())
    stats["fr_kept_by_license_status"] = dict(kept_by_status.most_common())

    year_counts = collections.Counter(years)
    stats["kept_by_grant_year"] = {str(y): year_counts[y] for y in sorted(year_counts)}
    buckets = bucket_years(year_counts)
    which = {}
    for i, (y0, y1) in enumerate(buckets):
        for y in range(y0, y1 + 1):
            which[y] = i
    out = [array.array("I") for _ in buckets]
    for y, v in zip(years, values):
        out[which[y]].append(v)

    series_dir = a.samples_dir / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for old in series_dir.glob("*.bin"):
        old.unlink()
    a.index.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for (y0, y1), arr in zip(buckets, out):
        path = series_dir / f"{sample_name(y0, y1)}.bin"
        data = array.array("I", arr)
        if sys.byteorder == "big":
            data.byteswap()
        path.write_bytes(data.tobytes())
        cnt = collections.Counter(arr)
        top_v, top_n = cnt.most_common(1)[0]
        share = top_n / len(arr)
        if share >= 0.8:
            print(f"WARNING: fill: {path.name} most frequent value {top_v} Hz fills {share:.1%}")
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(a.data_root)),
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": 4 * len(arr), "value_count": len(arr),
            "grant_year_first": y0, "grant_year_last": y1,
            "min_value": min(arr), "max_value": max(arr), "distinct_values": len(cnt),
            "top_value": top_v, "top_value_share": round(share, 6),
        })
        print(f"sample {path.name} years={y0}-{y1} values={len(arr)} min={min(arr)} max={max(arr)} distinct={len(cnt)} top={top_v}@{share:.2%}")
    with a.index.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats["samples"] = len(rows)
    stats["total_values"] = sum(r["value_count"] for r in rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    stats["buckets"] = [sample_name(y0, y1) for y0, y1 in buckets]
    a.stats.parent.mkdir(parents=True, exist_ok=True)
    a.stats.write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items()
                      if k not in ("kept_by_grant_year", "fr_out_of_domain_dropped_rows")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
