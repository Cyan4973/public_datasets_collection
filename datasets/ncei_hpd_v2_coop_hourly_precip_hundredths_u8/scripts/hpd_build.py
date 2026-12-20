#!/usr/bin/env python3
"""Build NCEI HPD v2 (COOP hourly precipitation) station-year uint8 samples.

Usage: hpd_build.py <DATA_ROOT>

Input (local only):
  downloads/<id>/HPD_v02r02_POR_s19400101_e20261112_c20261208.tar.gz
  downloads/<id>/HPD_v02r02_stationinv_c20261208.csv.gz

The tar is streamed (tarfile mode 'r|gz'); nothing is extracted to disk.
Each member is one station CSV (one row per day, 24 hourly groups
HRhhVal/MF/QF/S1/S2, then DlySum*). Rows are pre-filtered on the DATE field
before the full split.

Policy (one sample = one station-calendar-year in YEAR_MIN..YEAR_MAX):
  * every hour of the year, present or missing, must have MF blank and QF
    blank; a present hour (Val != -9999) must have S1 == 'H' and S2 == 'C'
    (digital 15-min Fischer-Porter data, 0.01 in lattice); a missing hour may
    have S1 in {'H', ' '}. Anything else (legacy DSI-3240 source '4',
    accumulation flags a . A, carry-over flags g Z T, any QC flag) excludes
    the whole station-year.
  * present values must be integers 0..255; a value > 255 excludes the whole
    station-year (never clipped); a negative value other than -9999 excludes it.
  * DlySum must equal the sum of the present hourly values of each row that
    has at least one present hour.
  * dates must be valid and unique within the station-year.
  * valid hours >= MIN_VALID_FRAC * hours_in_year (8760 or 8784). Missing
    hours (-9999, or days without a row) are dropped, never filled: the
    sample is the present hours in date-then-hour order.
  * at least MIN_NONZERO hours > 0 (rejects stuck / all-zero gauges).
  * coarse lattice: among otherwise-qualifying station-years, exclude those
    whose wet hours are mostly multiples of 10 (m10 = #(v>0, v%10==0) /
    #(v>0) >= COARSE_M10_MAX). Some S1='H' digital stations (OR/WA/CA) still
    quantize to 0.10 in; the kept population is < 0.10 on this measure and
    the excluded ones >= 0.83.
  * cross-station duplicates: upstream HPD files some gauge records under two
    StnIDs. Each kept sample gets an alignment-free storm-onset signature
    S = {b[i:i+24] : b[i] > 0, b[i-1] == 0, >= 3 nonzero in the window};
    for every same-year pair with |Sa & Sb| / min(|Sa|, |Sb|) >= DUP_SHARED_MIN
    the sample whose StnID sorts later is dropped (duplicate_of:<StnID>).
Output: samples/<id>/hourly_precip_hundredths_u8/<StnID>_<year>.bin (raw
uint8), index/<id>/samples.jsonl, filtered/<id>/build_stats.json and
filtered/<id>/station_years.tsv.
"""
from __future__ import annotations

import calendar
import collections
import datetime
import gzip
import hashlib
import json
import re
import shutil
import statistics
import sys
import tarfile
from pathlib import Path

DATASET_ID = "ncei_hpd_v2_coop_hourly_precip_hundredths_u8"
SERIES_ID = "hourly_precip_hundredths_u8"
ARCHIVE = "HPD_v02r02_POR_s19400101_e20261112_c20261208.tar.gz"
INVENTORY = "HPD_v02r02_stationinv_c20261208.csv.gz"
YEAR_MIN = 2010
YEAR_MAX = 2025
MIN_VALID_FRAC = 0.98
MIN_NONZERO = 10
MISSING = -9999
COARSE_M10_MAX = 0.5
DUP_WINDOW = 24
DUP_MIN_NONZERO = 3
DUP_SHARED_MIN = 0.5
NAME_RE = re.compile(r"^([A-Z]{2}[CW][0-9]{8})\.csv$")
REASONS = ["malformed_row", "station_mismatch", "duplicate_date", "legacy_or_other_source",
           "secondary_source_not_C", "measurement_flag", "quality_flag", "negative_value",
           "overflow_gt_255", "dlysum_mismatch", "coarse_0p10_lattice", "incomplete", "degenerate"]


def expected_header() -> bytes:
    cols = ["STATION", "NAME", "LATITUDE", "LONGITUDE", "ELEVATION", "DATE"]
    for h in range(24):
        cols += [f"HR{h:02d}{s}" for s in ("Val", "MF", "QF", "S1", "S2")]
    cols += ["DlySum", "DlySumMF", "DlySumQF", "DlySumS1", "DlySumS2"]
    return ",".join(f'"{c}"' for c in cols).encode()


HEADER = expected_header()
NFIELDS = 131


class Year:
    __slots__ = ("days", "reasons")

    def __init__(self):
        self.days: dict[int, list[int]] = {}
        self.reasons: set[str] = set()


def load_inventory(path: Path) -> dict[str, str]:
    import csv
    with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    if rows[0][:2] != ["StnID", "Lat"]:
        sys.exit(f"unexpected inventory header {rows[0][:4]}")
    return {r[0]: r[4] for r in rows[1:] if r}


def process_member(stn: str, data: bytes, years: dict[int, Year]) -> None:
    lines = data.split(b"\n")
    if lines[0].rstrip(b"\r") != HEADER:
        sys.exit(f"{stn}: unexpected CSV header {lines[0][:120]!r}")
    stn_q = f'"{stn}"'.encode()
    for ln in lines[1:]:
        if not ln:
            continue
        ln = ln.rstrip(b"\r")
        # 187 stations leave NAME as an empty unquoted field
        # ("USC00018325",,"31.8351",...); it is the only unquoted field in the
        # archive (full scan, 2,504,553 rows). Re-quote it for the byte split.
        if ln[13:15] == b",," and ln[:13] == stn_q:
            ln = ln[:14] + b'""' + ln[14:]
        head = ln.split(b'","', 6)
        if len(head) < 7 or len(head[5]) != 10:
            sys.exit(f"{stn}: cannot locate DATE in row {ln[:120]!r}")
        try:
            year = int(head[5][:4])
        except ValueError:
            sys.exit(f"{stn}: bad DATE {head[5]!r}")
        if year < YEAR_MIN or year > YEAR_MAX:
            continue
        y = years.get(year)
        if y is None:
            y = years[year] = Year()
        if not (ln.startswith(b'"') and ln.endswith(b'"')):
            y.reasons.add("malformed_row")
            continue
        fl = ln[1:-1].split(b'","')
        if len(fl) != NFIELDS:
            y.reasons.add("malformed_row")
            continue
        if fl[0].decode() != stn:
            y.reasons.add("station_mismatch")
            continue
        try:
            d = datetime.date.fromisoformat(fl[5].decode())
        except ValueError:
            y.reasons.add("malformed_row")
            continue
        doy = d.timetuple().tm_yday
        if doy in y.days:
            y.reasons.add("duplicate_date")
            continue
        vals_b = fl[6:126:5]
        mfs = fl[7:126:5]
        qfs = fl[8:126:5]
        s1s = fl[9:126:5]
        s2s = fl[10:126:5]
        try:
            vals = [int(v) for v in vals_b]
        except ValueError:
            y.reasons.add("malformed_row")
            continue
        if any(m.strip() for m in mfs):
            y.reasons.add("measurement_flag")
        if any(q.strip() for q in qfs):
            y.reasons.add("quality_flag")
        total = 0
        present = 0
        for v, s1, s2 in zip(vals, s1s, s2s):
            if v == MISSING:
                if s1.strip() not in (b"H", b""):
                    y.reasons.add("legacy_or_other_source")
                continue
            present += 1
            total += v
            if s1 != b"H":
                y.reasons.add("legacy_or_other_source")
            elif s2 != b"C":
                y.reasons.add("secondary_source_not_C")
            if v < 0:
                y.reasons.add("negative_value")
            elif v > 255:
                y.reasons.add("overflow_gt_255")
        if present:
            try:
                dly = int(fl[126])
            except ValueError:
                dly = None
            if dly != total:
                y.reasons.add("dlysum_mismatch")
        y.days[doy] = vals


def finalize(year: int, y: Year) -> tuple[bytes | None, dict]:
    ndays = 366 if calendar.isleap(year) else 365
    hours = 24 * ndays
    out = bytearray()
    for doy in sorted(y.days):
        for v in y.days[doy]:
            if v != MISSING and 0 <= v <= 255:
                out.append(v)
    valid = len(out)
    nonzero = sum(1 for b in out if b)
    reasons = set(y.reasons)
    if valid < MIN_VALID_FRAC * hours:
        reasons.add("incomplete")
    if nonzero < MIN_NONZERO or len(set(out)) < 2:
        reasons.add("degenerate")
    m10 = (sum(1 for b in out if b and b % 10 == 0) / nonzero) if nonzero else 0.0
    if not reasons and m10 >= COARSE_M10_MAX:
        reasons.add("coarse_0p10_lattice")
    info = {"hours_in_year": hours, "valid_hours": valid, "nonzero_hours": nonzero, "m10": m10,
            "max_value": max(out) if out else None, "reasons": sorted(reasons, key=REASONS.index)}
    return (bytes(out) if not reasons else None), info


def onset_signature(b: bytes) -> set[bytes]:
    sig = set()
    for i in range(1, len(b) - DUP_WINDOW + 1):
        if b[i] and not b[i - 1]:
            w = b[i:i + DUP_WINDOW]
            if len(w) - w.count(0) >= DUP_MIN_NONZERO:
                sig.add(w)
    return sig


def find_duplicates(kept: list[dict]) -> dict[int, dict]:
    """Return {index into kept: drop record} for later-sorting duplicates."""
    sigs = [onset_signature(k["payload"]) for k in kept]
    inverted: dict[tuple[int, bytes], list[int]] = collections.defaultdict(list)
    for idx, k in enumerate(kept):
        for w in sigs[idx]:
            inverted[(k["year"], w)].append(idx)
    pair_shared = collections.Counter()
    for ids in inverted.values():
        if len(ids) < 2:
            continue
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                pair_shared[(ids[x], ids[y])] += 1
    cands = []
    for (a, b), c in pair_shared.items():
        frac = c / min(len(sigs[a]), len(sigs[b]))
        if kept[a]["stn"] > kept[b]["stn"]:
            a, b = b, a
        cands.append((kept[a]["year"], kept[a]["stn"], kept[b]["stn"], frac, a, b))
    cands.sort()
    dropped: dict[int, dict] = {}
    for year, sa, sb, frac, a, b in cands:
        if frac < DUP_SHARED_MIN or a in dropped or b in dropped:
            continue
        dropped[b] = {"station_id": sb, "year": year, "reason": f"duplicate_of:{sa}",
                      "shared_fraction": round(frac, 6), "signature_sizes": [len(sigs[a]), len(sigs[b])]}
    top_other = sorted((c[3] for c in cands if c[3] < DUP_SHARED_MIN), reverse=True)[:5]
    dropped[-1] = {"highest_shared_below_threshold": [round(f, 6) for f in top_other]}
    return dropped


def main() -> int:
    data_root = Path(sys.argv[1]).resolve()
    dl = data_root / "downloads" / DATASET_ID
    archive = dl / ARCHIVE
    if not archive.is_file():
        sys.exit(f"missing {archive}; run download.sh")
    states = load_inventory(dl / INVENTORY)
    sample_root = data_root / "samples" / DATASET_ID
    sdir = sample_root / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt = data_root / "filtered" / DATASET_ID
    if sample_root.exists():
        shutil.rmtree(sample_root)
    sdir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt.mkdir(parents=True, exist_ok=True)

    primary = collections.Counter()
    any_reason = collections.Counter()
    overflow_only_by_state = collections.Counter()
    overflow_any_by_state = collections.Counter()
    coarse_by_state = collections.Counter()
    coarse_list = []
    kept = []
    hist = [0] * 256
    index_rows = []
    tsv = ["station_id\tstate\tyear\thours_in_year\tvalid_hours\tnonzero_hours\tmax_value\tsha256"]
    members = 0
    stations_with_window_rows = 0
    station_years_seen = 0
    seen_names = set()
    with tarfile.open(archive, "r|gz", bufsize=1 << 20) as tf:
        for m in tf:
            if m.isdir():
                continue
            if not m.isfile():
                sys.exit(f"unexpected tar member type: {m.name}")
            mm = NAME_RE.match(m.name)
            if not mm:
                sys.exit(f"unexpected tar member name: {m.name}")
            stn = mm.group(1)
            if stn in seen_names:
                sys.exit(f"duplicate tar member {m.name}")
            seen_names.add(stn)
            members += 1
            data = tf.extractfile(m).read()
            years: dict[int, Year] = {}
            process_member(stn, data, years)
            if years:
                stations_with_window_rows += 1
            state = states.get(stn, "??")
            for year in sorted(years):
                station_years_seen += 1
                payload, info = finalize(year, years[year])
                rs = info["reasons"]
                for r in rs:
                    any_reason[r] += 1
                if "overflow_gt_255" in rs:
                    overflow_any_by_state[state] += 1
                    if rs == ["overflow_gt_255"]:
                        overflow_only_by_state[state] += 1
                if payload is None:
                    primary[rs[0]] += 1
                    if rs == ["coarse_0p10_lattice"]:
                        coarse_by_state[state] += 1
                        coarse_list.append(f"{stn}_{year} ({state}) m10={info['m10']:.3f}")
                    continue
                kept.append({"stn": stn, "year": year, "state": state, "info": info, "payload": payload})
            if members % 200 == 0:
                print(f"members={members} kept={len(kept)}", flush=True)

    dup = find_duplicates(kept)
    dup_meta = dup.pop(-1)
    for idx in sorted(dup, key=lambda i: (kept[i]["stn"], kept[i]["year"])):
        print(f"drop duplicate {dup[idx]}", flush=True)
    for idx, k in enumerate(kept):
        if idx in dup:
            continue
        stn, year, state, info, payload = k["stn"], k["year"], k["state"], k["info"], k["payload"]
        name = f"{stn}_{year}.bin"
        (sdir / name).write_bytes(payload)
        for b in payload:
            hist[b] += 1
        sha = hashlib.sha256(payload).hexdigest()
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(payload), "value_count": len(payload),
            "station_id": stn, "state": state, "year": year,
            "hours_in_year": info["hours_in_year"], "missing_hours_dropped": info["hours_in_year"] - len(payload),
            "nonzero_hours": info["nonzero_hours"],
            "nonzero_fraction": round(info["nonzero_hours"] / len(payload), 6),
            "min": min(payload), "max": max(payload), "sha256": sha,
        })
        tsv.append(f"{stn}\t{state}\t{year}\t{info['hours_in_year']}\t{len(payload)}\t"
                   f"{info['nonzero_hours']}\t{max(payload)}\t{sha}")

    if not index_rows:
        sys.exit("no station-years qualified")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    (filt / "station_years.tsv").write_text("\n".join(tsv) + "\n", encoding="utf-8")
    total = sum(r["value_count"] for r in index_rows)
    nzf = sorted(r["nonzero_fraction"] for r in index_rows)
    lengths = sorted(r["value_count"] for r in index_rows)
    stats = {
        "archive": ARCHIVE, "year_window": [YEAR_MIN, YEAR_MAX], "min_valid_frac": MIN_VALID_FRAC,
        "min_nonzero": MIN_NONZERO, "tar_members": members,
        "stations_with_rows_in_window": stations_with_window_rows,
        "station_years_with_rows_in_window": station_years_seen,
        "qualifying_before_dedup": len(kept),
        "kept_station_years": len(index_rows),
        "kept_stations": len({r["station_id"] for r in index_rows}),
        "kept_by_year": dict(sorted(collections.Counter(r["year"] for r in index_rows).items())),
        "kept_by_state": dict(sorted(collections.Counter(r["state"] for r in index_rows).items())),
        "excluded_primary_reason": dict(primary.most_common()),
        "excluded_any_reason": dict(any_reason.most_common()),
        "overflow_only_station_years_by_state": dict(overflow_only_by_state.most_common()),
        "overflow_any_station_years_by_state": dict(overflow_any_by_state.most_common()),
        "coarse_0p10_lattice_threshold_m10": COARSE_M10_MAX,
        "coarse_0p10_lattice_by_state": dict(coarse_by_state.most_common()),
        "coarse_0p10_lattice_stations": len({c.split("_")[0] for c in coarse_list}),
        "coarse_0p10_lattice_station_years": coarse_list,
        "kept_m10_max": round(max(r["info"]["m10"] for r in kept), 6),
        "duplicate_rule": {"window": DUP_WINDOW, "min_nonzero_in_window": DUP_MIN_NONZERO,
                           "shared_min": DUP_SHARED_MIN, **dup_meta},
        "duplicates_dropped": [dup[i] for i in sorted(dup, key=lambda i: (kept[i]["stn"], kept[i]["year"]))],
        "total_values": total, "total_bytes": total,
        "sample_length_min_median_max": [lengths[0], statistics.median(lengths), lengths[-1]],
        "complete_8760_or_8784": sum(1 for r in index_rows if r["missing_hours_dropped"] == 0),
        "nonzero_fraction_min_p10_median_p90_max": [nzf[0], nzf[len(nzf) // 10], statistics.median(nzf),
                                                    nzf[(9 * len(nzf)) // 10], nzf[-1]],
        "zero_share": round(hist[0] / total, 6),
        "value_histogram_head": {str(v): hist[v] for v in range(0, 21)},
        "values_ge_100": sum(hist[100:]), "values_ge_200": sum(hist[200:]),
        "distinct_values": sum(1 for c in hist if c),
    }
    (filt / "build_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=1))
    print(f"sample_count={len(index_rows)} total_size_bytes={total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
