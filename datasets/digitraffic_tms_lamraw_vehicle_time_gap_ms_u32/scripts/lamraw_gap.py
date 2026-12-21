#!/usr/bin/env python3
"""Digitraffic TMS (LAM) raw per-vehicle files -> uint32 same-lane time gaps.

Subcommands:
  check-download  size + MD5 (single-part S3 ETag) + first-row schema check
  build           parse every pinned station-day file, emit one uint32 sample
  verify          independent re-derivation (csv module) plus output checks
  selftest        synthetic-input test of both parse paths

Row layout (16 semicolon-separated fields, no header), 1-based:
  1 TMS number, 2 year (yy), 3 ordinal day, 4 hour, 5 minute, 6 second,
  7 sub-second (ms), 8 length (m), 9 lane, 10 direction, 11 vehicle class,
  12 speed (km/h), 13 faulty (0 valid / 1 faulty), 14 total time
  (technical, 1/100 s since midnight), 15 time interval (technical, ms),
  16 technical.
Field 15 = time from the previous vehicle's timestamp in the same lane to
this vehicle's timestamp minus this vehicle's occupancy (length / speed),
i.e. the rear-of-previous to front-of-this gap in ms. verify re-checks that
relation per sample.

Policy:
  * every row: 16 fields; fields 1-3 equal the filename's station/24/doy;
    time of day valid and never decreasing; lane 1..20; direction 1|2;
    class 1..9; faulty flag 0|1; field 15 a decimal integer. Else fatal.
  * faulty == 1 rows are dropped.
  * faulty == 0 rows with field 15 >= 2^32 are the per-lane "first vehicle"
    sentinels (a Unix epoch in ms). They must lie within one day of the
    file's day (else fatal) and are dropped.
  * faulty == 0 rows with field 15 == 99999 carry the provider's
    "undefined gap" code: on the 2024 files 99.97% of them have a same-lane
    headway shorter than the vehicle's own occupancy (negative gap: overlapping
    detections, mostly class 1) and none matches a real 99999 ms gap.
    They are dropped (verify re-checks the negative-gap association).
  * every other faulty == 0 row: 0 <= field 15 < 2^32, written as uint32 LE
    in file order (lanes interleaved, as recorded).
  * station-days with fewer than MIN_VALID kept values are excluded whole.
"""
import argparse
import array
import collections
import csv
import datetime
import hashlib
import io
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "digitraffic_tms_lamraw_vehicle_time_gap_ms_u32"
SERIES_ID = "tms_vehicle_time_gap_ms_u32"
FIELDS = 16
YEAR = "24"
MIN_VALID = 5000
U32 = 1 << 32
DAY_MS = 86_400_000
RELATION_TOL_MS = 15
MIN_RELATION_SHARE = 0.97
UNDEFINED_GAP = 99999
MIN_UNDEFINED_NEGATIVE_SHARE = 0.95
MIN_DISTINCT_PER_SAMPLE = 500
MAX_MODE_SHARE = 0.05

if sys.byteorder != "little":
    raise SystemExit("little-endian host required")


class SourceError(Exception):
    pass


def read_sources(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rec = dict(zip(header, line.rstrip("\n").split("\t")))
            rec["size_bytes"] = int(rec["size_bytes"])
            rows.append(rec)
    if not rows:
        raise SourceError("sources.tsv is empty")
    names = [r["filename"] for r in rows]
    if len(set(names)) != len(names):
        raise SourceError("duplicate filenames in sources.tsv")
    for r in rows:
        if r["filename"] != f"lamraw_{r['tms_number']}_{YEAR}_{r['doy']}.csv":
            raise SourceError(f"filename/station/day mismatch in sources.tsv: {r['filename']}")
    return rows


def paths(data_root):
    root = Path(data_root)
    return {
        "downloads": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "stats": root / "filtered" / DATASET_ID / "build_stats.json",
        "root": root,
    }


def day_window(doy):
    start = datetime.datetime(2000 + int(YEAR), 1, 1, tzinfo=datetime.timezone.utc) + datetime.timedelta(days=int(doy) - 1)
    ms = int(start.timestamp()) * 1000
    return ms - DAY_MS, ms + 2 * DAY_MS


# ---------------------------------------------------------------- download


def cmd_check_download(args):
    p = paths(args.data_root)
    bad = []
    total = 0
    sources = read_sources(args.sources)
    for rec in sources:
        f = p["downloads"] / rec["filename"]
        problem = None
        if not f.is_file():
            problem = "missing"
        elif f.stat().st_size != rec["size_bytes"]:
            problem = f"size {f.stat().st_size} != {rec['size_bytes']}"
        else:
            md5 = hashlib.md5()
            with open(f, "rb") as fh:
                first = fh.readline()
                md5.update(first)
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    md5.update(chunk)
            if md5.hexdigest() != rec["etag_md5"]:
                problem = f"md5 {md5.hexdigest()} != pinned ETag {rec['etag_md5']}"
            else:
                parts = first.rstrip(b"\n").split(b";")
                expect = [rec["tms_number"].encode(), YEAR.encode(), rec["doy"].encode()]
                if len(parts) != FIELDS or parts[:3] != expect:
                    problem = f"first row schema mismatch: {first[:120]!r}"
        if problem:
            bad.append((rec["filename"], problem))
            if args.delete_bad and f.is_file():
                f.unlink()
        else:
            total += rec["size_bytes"]
    for name, problem in bad:
        print(f"BAD {name}: {problem}", file=sys.stderr)
    if bad:
        print(f"{len(bad)} invalid files", file=sys.stderr)
        return 1
    print(f"check-download ok files={len(sources)} bytes={total}")
    return 0


# ------------------------------------------------------------------- build


def parse_build(data, name, tms, doy):
    """Primary parse path on raw bytes. Returns (array('I'), stats dict)."""
    if not data.endswith(b"\n"):
        raise SourceError(f"{name}: missing trailing newline (truncated?)")
    if b"\r" in data:
        raise SourceError(f"{name}: unexpected CR bytes")
    lo, hi = day_window(doy)
    expect = (tms.encode(), YEAR.encode(), doy.encode())
    out = array.array("I")
    rows = faulty = sentinels = undefined = 0
    prev_t = -1
    for lineno, line in enumerate(data[:-1].split(b"\n"), 1):
        parts = line.split(b";")
        if len(parts) != FIELDS:
            raise SourceError(f"{name}:{lineno}: {len(parts)} fields")
        if (parts[0], parts[1], parts[2]) != expect:
            raise SourceError(f"{name}:{lineno}: station/year/day {parts[:3]} != {expect}")
        for i in (3, 4, 5, 6, 8, 9, 10, 14):
            if not parts[i].isdigit():
                raise SourceError(f"{name}:{lineno}: field {i + 1} not a decimal integer: {parts[i]!r}")
        hh, mm, ss, sub = int(parts[3]), int(parts[4]), int(parts[5]), int(parts[6])
        if hh > 23 or mm > 59 or ss > 59 or sub > 999:
            raise SourceError(f"{name}:{lineno}: invalid time {hh}:{mm}:{ss}.{sub}")
        t = ((hh * 60 + mm) * 60 + ss) * 1000 + sub
        if t < prev_t:
            raise SourceError(f"{name}:{lineno}: time goes backwards")
        prev_t = t
        if not 1 <= int(parts[8]) <= 20:
            raise SourceError(f"{name}:{lineno}: lane {parts[8]!r}")
        if parts[9] not in (b"1", b"2"):
            raise SourceError(f"{name}:{lineno}: direction {parts[9]!r}")
        if not 1 <= int(parts[10]) <= 9:
            raise SourceError(f"{name}:{lineno}: class {parts[10]!r}")
        rows += 1
        flag = parts[12]
        if flag == b"1":
            faulty += 1
            continue
        if flag != b"0":
            raise SourceError(f"{name}:{lineno}: faulty flag {flag!r}")
        gap = int(parts[14])
        if gap >= U32:
            if not lo <= gap < hi:
                raise SourceError(f"{name}:{lineno}: oversized time interval {gap} is not an epoch-ms sentinel of this day")
            sentinels += 1
            continue
        if gap == UNDEFINED_GAP:
            undefined += 1
            continue
        out.append(gap)
    return out, {"source_rows": rows, "faulty_rows": faulty, "epoch_sentinels": sentinels,
                 "undefined_gap_codes": undefined}


def sample_rel(rec):
    return f"samples/{DATASET_ID}/{SERIES_ID}/lamraw_{rec['tms_number']}_{YEAR}_{rec['doy']}.u32"


def cmd_build(args):
    p = paths(args.data_root)
    sources = read_sources(args.sources)
    if p["samples"].exists():
        for old in p["samples"].iterdir():
            old.unlink()
    p["samples"].mkdir(parents=True, exist_ok=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    index_rows, excluded = [], []
    tot = collections.Counter()
    bitlen = collections.Counter()
    for rec in sources:
        f = p["downloads"] / rec["filename"]
        if not f.is_file() or f.stat().st_size != rec["size_bytes"]:
            raise SourceError(f"{rec['filename']}: missing or wrong size; run download.sh")
        gaps, st = parse_build(f.read_bytes(), rec["filename"], rec["tms_number"], rec["doy"])
        tot.update(st)
        if len(gaps) < MIN_VALID:
            excluded.append({"filename": rec["filename"], "kept": len(gaps), **st})
            print(f"exclude {rec['filename']}: {len(gaps)} kept values < {MIN_VALID}")
            continue
        raw = gaps.tobytes()
        counts = collections.Counter(gaps)
        bitlen.update(collections.Counter(v.bit_length() for v in gaps))
        mode, mode_n = counts.most_common(1)[0]
        rel = sample_rel(rec)
        (p["root"] / rel).write_bytes(raw)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "value_count": len(gaps),
            "tms_number": int(rec["tms_number"]),
            "station_name": rec["station_name"],
            "date": rec["date"],
            "doy": int(rec["doy"]),
            "source_file": rec["filename"],
            "source_etag_md5": rec["etag_md5"],
            **st,
            "min": min(gaps),
            "max": max(gaps),
            "share_gt_65535": round(sum(1 for v in gaps if v > 65535) / len(gaps), 6),
            "distinct_values": len(counts),
            "mode_value": mode,
            "mode_share": round(mode_n / len(gaps), 6),
            "sha256": hashlib.sha256(raw).hexdigest(),
        })
        tot["kept_values"] += len(gaps)
        tot["kept_gt_65535"] += sum(1 for v in gaps if v > 65535)
    index_rows.sort(key=lambda r: (r["tms_number"], r["doy"]))
    with open(p["index"], "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")
    counts_sorted = sorted(r["value_count"] for r in index_rows)
    shares = sorted(r["share_gt_65535"] for r in index_rows)
    stats = {
        "source_files": len(sources),
        "samples": len(index_rows),
        "excluded_station_days": excluded,
        **dict(tot),
        "total_bytes": 4 * tot["kept_values"],
        "median_sample_values": counts_sorted[len(counts_sorted) // 2] if counts_sorted else 0,
        "max_value": max((r["max"] for r in index_rows), default=0),
        "share_gt_65535_overall": round(tot["kept_gt_65535"] / max(1, tot["kept_values"]), 6),
        "share_gt_65535_per_sample_min_median_max": [shares[0], shares[len(shares) // 2], shares[-1]] if shares else [],
        "bit_length_histogram": {str(k): bitlen[k] for k in sorted(bitlen)},
    }
    p["stats"].write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(f"build ok samples={len(index_rows)} excluded={len(excluded)} values={tot['kept_values']} "
          f"bytes={4 * tot['kept_values']} rows={tot['source_rows']} faulty={tot['faulty_rows']} "
          f"sentinels={tot['epoch_sentinels']} undefined={tot['undefined_gap_codes']} share_gt_65535={stats['share_gt_65535_overall']} max={stats['max_value']}")
    return 0


# ------------------------------------------------------------------ verify


def parse_verify(text, name, tms, doy):
    """Independent path: csv.reader on decoded text. Also measures how many
    kept gaps satisfy gap == (t - t_prev_same_lane) - length / speed."""
    lo, hi = day_window(doy)
    out = []
    last = {}
    rel_ok = rel_n = 0
    und_neg = und_n = 0
    prev_t = None
    for n, row in enumerate(csv.reader(io.StringIO(text, newline=""), delimiter=";"), 1):
        if len(row) != FIELDS:
            raise SourceError(f"verify {name}:{n}: {len(row)} fields")
        if (int(row[0]), int(row[1]), int(row[2])) != (int(tms), int(YEAR), int(doy)):
            raise SourceError(f"verify {name}:{n}: station/year/day {row[:3]}")
        tod = datetime.time(int(row[3]), int(row[4]), int(row[5]), int(row[6]) * 1000)
        t = (tod.hour * 3600 + tod.minute * 60 + tod.second) * 1000 + tod.microsecond // 1000
        if prev_t is not None and t < prev_t:
            raise SourceError(f"verify {name}:{n}: time order")
        prev_t = t
        lane, direction, vclass = int(row[8]), int(row[9]), int(row[10])
        if lane not in range(1, 21) or direction not in (1, 2) or vclass not in range(1, 10):
            raise SourceError(f"verify {name}:{n}: lane/direction/class {row[8:11]}")
        if row[12] not in ("0", "1"):
            raise SourceError(f"verify {name}:{n}: faulty flag {row[12]!r}")
        if row[12] == "1":
            continue
        if not row[14].isascii() or not row[14].isdigit():
            raise SourceError(f"verify {name}:{n}: time interval {row[14]!r}")
        gap = int(row[14], 10)
        key = (lane, direction)
        if gap > 0xFFFFFFFF:
            if gap < lo or gap >= hi:
                raise SourceError(f"verify {name}:{n}: sentinel {gap} outside day window")
            last[key] = (t, row)
            continue
        speed = int(row[11])
        if gap == UNDEFINED_GAP:
            if key in last and speed > 0:
                und_n += 1
                if (t - last[key][0]) - float(row[7]) / (speed / 3.6) * 1000.0 < 0:
                    und_neg += 1
            last[key] = (t, row)
            continue
        out.append(gap)
        if key in last and speed > 0:
            occupancy = float(row[7]) / (speed / 3.6) * 1000.0
            rel_n += 1
            if abs(gap - ((t - last[key][0]) - occupancy)) <= RELATION_TOL_MS:
                rel_ok += 1
        last[key] = (t, row)
    return out, rel_ok, rel_n, und_neg, und_n


def cmd_verify(args):
    p = paths(args.data_root)
    sources = read_sources(args.sources)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    index = [json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SourceError("duplicate sample_path in index")
    expected_paths = set()
    errors = []
    hashes = set()
    rel_tot_ok = rel_tot_n = 0
    und_tot_neg = und_tot_n = 0
    for rec in sources:
        f = p["downloads"] / rec["filename"]
        derived, rel_ok, rel_n, und_neg, und_n = parse_verify(f.read_text(encoding="ascii"), rec["filename"],
                                              rec["tms_number"], rec["doy"])
        rel = sample_rel(rec)
        if len(derived) < MIN_VALID:
            if rel in by_path:
                errors.append(f"{rel}: indexed but has only {len(derived)} kept values")
            continue
        expected_paths.add(rel)
        row = by_path.get(rel)
        if row is None:
            errors.append(f"{rel}: missing from index")
            continue
        stored_raw = (p["root"] / rel).read_bytes()
        if len(stored_raw) % 4:
            errors.append(f"{rel}: size not a multiple of 4")
            continue
        stored = list(memoryview(stored_raw).cast("I"))
        if stored != derived:
            errors.append(f"{rel}: sample values differ from independent re-derivation")
            continue
        share = rel_ok / rel_n if rel_n else 0.0
        rel_tot_ok += rel_ok
        rel_tot_n += rel_n
        und_tot_neg += und_neg
        und_tot_n += und_n
        if share < MIN_RELATION_SHARE:
            errors.append(f"{rel}: only {share:.4f} of gaps match headway - length/speed")
        counts = collections.Counter(stored)
        mode_n = counts.most_common(1)[0][1]
        sha = hashlib.sha256(stored_raw).hexdigest()
        if sha in hashes:
            errors.append(f"{rel}: duplicate sample content")
        hashes.add(sha)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(stored_raw), "value_count": len(stored),
            "min": min(stored), "max": max(stored), "distinct_values": len(counts),
            "sha256": sha,
        }
        for k, v in checks.items():
            if row.get(k) != v:
                errors.append(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
        if len(counts) < MIN_DISTINCT_PER_SAMPLE:
            errors.append(f"{rel}: only {len(counts)} distinct gaps")
        if mode_n / len(stored) > MAX_MODE_SHARE:
            errors.append(f"{rel}: mode share {mode_n / len(stored):.3f} > {MAX_MODE_SHARE}")
    if und_tot_n and und_tot_neg / und_tot_n < MIN_UNDEFINED_NEGATIVE_SHARE:
        errors.append(f"only {und_tot_neg}/{und_tot_n} field-15 == {UNDEFINED_GAP} rows have a negative computed gap")
    extra = set(by_path) - expected_paths
    if extra:
        errors.append(f"unexpected index rows: {sorted(extra)[:5]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{x.name}" for x in p["samples"].iterdir()}
    if on_disk != expected_paths:
        errors.append(f"sample directory differs from expected set ({len(on_disk)} vs {len(expected_paths)})")
    values = sorted(r["value_count"] for r in index)
    total_bytes = 4 * sum(values)
    median = values[len(values) // 2] if values else 0
    if not (sum(values) >= 10_000 and median >= 1_000):
        errors.append(f"floor: values={sum(values)} median={median}")
    if total_bytes > 1_000_000_000:
        errors.append("primary bytes exceed 1 GB cap")
    if index and max(r["max"] for r in index) <= 65535:
        errors.append("no value uses the upper 16 bits; uint32 not justified")
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        errors.append("manifest must declare the primary series once")
    else:
        s = series[0]
        if s.get("sample_count") != len(index) or s.get("total_size_bytes") != total_bytes:
            errors.append(f"manifest scope sample_count={s.get('sample_count')} total_size_bytes="
                          f"{s.get('total_size_bytes')} != realized {len(index)} / {total_bytes}")
    for e in errors[:50]:
        print("ERROR", e, file=sys.stderr)
    if errors:
        print(f"verify FAILED with {len(errors)} errors", file=sys.stderr)
        return 1
    stations = {r["tms_number"] for r in index}
    dates = sorted({r["date"] for r in index})
    print(f"verify ok samples={len(index)} stations={len(stations)} dates={dates} values={sum(values)} "
          f"bytes={total_bytes} median={median} relation_share={rel_tot_ok / max(1, rel_tot_n):.5f} "
          f"undefined_code_rows={und_tot_n} negative_share={und_tot_neg / max(1, und_tot_n):.5f}")
    return 0


# ---------------------------------------------------------------- selftest


def cmd_selftest(_args):
    lo, _ = day_window("100")
    rows = [
        # lane 1 first vehicle: epoch sentinel
        f"101;24;100;0;0;10;0;4.000;1;1;1;72;0;1000;{lo + DAY_MS + 9800};0",
        # lane 2 first vehicle
        f"101;24;100;0;0;11;500;3.600;2;1;1;80;0;1150;{lo + DAY_MS + 11338};0",
        # lane 1: headway 2000 ms, occupancy 5.0 m @ 90 km/h = 200 ms -> 1800
        "101;24;100;0;0;12;0;5.000;1;1;1;90;0;1200;1800;0",
        # faulty row dropped
        "101;24;100;0;0;12;10;1.000;1;1;1;1;1;1201;7;0",
        # lane 2: big gap needing > 16 bits, 70000 ms headway, 3.6 m @ 72 km/h = 180 ms
        "101;24;100;0;1;21;500;3.600;2;1;1;72;0;8150;69820;0",
        # zero gap
        "101;24;100;0;1;21;500;3.600;1;1;1;72;0;8150;0;0",
        # undefined-gap code: headway 300 ms < occupancy 16 m @ 72 km/h = 800 ms
        "101;24;100;0;1;21;800;16.000;1;1;5;72;0;8150;99999;0",
    ]
    data = ("\n".join(rows) + "\n").encode()
    got, st = parse_build(data, "synthetic", "101", "100")
    assert list(got) == [1800, 69820, 0], list(got)
    assert st == {"source_rows": 7, "faulty_rows": 1, "epoch_sentinels": 2, "undefined_gap_codes": 1}, st
    assert got.tobytes()[:4] == (1800).to_bytes(4, "little")
    vgot, ok, n, uneg, un = parse_verify(data.decode(), "synthetic", "101", "100")
    assert vgot == list(got), vgot
    assert uneg == 1 and un == 1, (uneg, un)
    assert n == 3 and ok == 2, (ok, n)  # the zero gap after faulty row breaks the relation
    bad_cases = {
        "field count": rows[:2] + ["101;24;100;0;0;12;0;5.000;1;1;1;90;0;1200;1800"],
        "station": ["102;24;100;0;0;12;0;5.000;1;1;1;90;0;1200;1800;0"],
        "day": ["101;24;101;0;0;12;0;5.000;1;1;1;90;0;1200;1800;0"],
        "order": ["101;24;100;0;0;12;0;5.000;1;1;1;90;0;1200;1800;0", "101;24;100;0;0;11;0;5.000;1;1;1;90;0;1100;1800;0"],
        "foreign epoch": [f"101;24;100;0;0;12;0;5.000;1;1;1;90;0;1200;{lo + 60 * DAY_MS};0"],
        "lane": ["101;24;100;0;0;12;0;5.000;95;1;1;90;0;1200;1800;0"],
        "negative": ["101;24;100;0;0;12;0;5.000;1;1;1;90;0;1200;-5;0"],
        "hour": ["101;24;100;27;0;12;0;5.000;1;1;1;90;0;1200;1800;0"],
    }
    for label, case in bad_cases.items():
        blob = ("\n".join(case) + "\n").encode()
        for fn, arg in ((parse_build, blob), (parse_verify, blob.decode())):
            try:
                fn(arg, "synthetic", "101", "100")
            except (SourceError, ValueError):
                continue
            raise AssertionError(f"{fn.__name__} accepted bad case {label}")
    try:
        parse_build(data[:-1], "synthetic", "101", "100")
        raise AssertionError("accepted truncated file")
    except SourceError:
        pass
    print("selftest ok")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check-download", "build", "verify", "selftest"):
        sp = sub.add_parser(name)
        if name == "selftest":
            continue
        sp.add_argument("--data-root", required=True)
        sp.add_argument("--sources", required=True)
        if name == "check-download":
            sp.add_argument("--delete-bad", action="store_true")
        if name == "verify":
            sp.add_argument("--manifest", required=True)
    args = ap.parse_args()
    fn = {"check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify,
          "selftest": cmd_selftest}[args.cmd]
    try:
        return fn(args)
    except (SourceError, ValueError, UnicodeDecodeError, OSError) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
