#!/usr/bin/env python3
"""Digitraffic rata per-stop passenger delay (seconds, int16): validate / build / verify.

Pure standard library. Input: one gzip JSON body per operating day, as served
by https://rata.digitraffic.fi/api/v1/trains/{YYYY-MM-DD}, stored as
downloads/<id>/trains-YYYY-MM-DD.json.gz.

Value = actualTime - scheduledTime (integer seconds) of every timeTableRows
entry that carries both fields, for trains whose trainCategory is
"Commuter" or "Long-distance". Trains are ordered by trainNumber ascending
(stable, so API order is kept for any equal numbers), rows in API route order.

build and verify use deliberately different parse paths:
  build : json.load + datetime.fromisoformat, sorted() by trainNumber
  verify: json.loads with object_pairs_hook, regex + calendar.timegm,
          dict-of-lists grouping by trainNumber
"""
from __future__ import annotations

import argparse
import array
import calendar
import collections
import datetime
import gzip
import hashlib
import json
import math
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "digitraffic_rata_passenger_stop_delay_seconds_i16"
SERIES_ID = "stop_delay_seconds_i16"
FIRST_DATE = datetime.date(2023, 1, 1)
LAST_DATE = datetime.date(2024, 12, 31)
KEEP_CATEGORIES = ("Commuter", "Long-distance")
I16_MIN, I16_MAX = -32768, 32767
# Days on which fewer than half of the passenger timetable rows carry an
# actualTime are excluded, not emitted. In 2023-2024 these are 7 days without
# regular passenger service (near-total cancellation: >=94% of passenger
# timetable rows flagged cancelled; actualTime coverage 0.2-5.2%, against 64.6%
# on the next lowest day and a 96.6% median). build_stats.json records the
# per-day passenger/cancelled train counts and cancelled-row share.
MIN_ACTUAL_COVERAGE = 0.5
TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})\.(\d{3})Z$")
TSV_HEADER = ["date", "gz_bytes", "json_bytes", "json_sha256", "trains", "passenger_trains", "passenger_values"]


def all_dates() -> list[str]:
    out = []
    d = FIRST_DATE
    while d <= LAST_DATE:
        out.append(d.isoformat())
        d += datetime.timedelta(days=1)
    return out


def day_path(data_root: Path, date: str) -> Path:
    return data_root / "downloads" / DATASET_ID / f"trains-{date}.json.gz"


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- build path

def parse_ts_build(s: str, where: str) -> datetime.datetime:
    if not isinstance(s, str) or not s.endswith("Z") or len(s) != 24:
        raise ValueError(f"{where}: unexpected timestamp format {s!r}")
    dt = datetime.datetime.fromisoformat(s[:-1] + "+00:00")
    if dt.microsecond != 0:
        raise ValueError(f"{where}: non-zero milliseconds in {s!r}")
    return dt


def extract_day_build(raw_json: bytes, date: str) -> tuple[list[int], dict]:
    doc = json.loads(raw_json)
    if not isinstance(doc, list) or not doc:
        raise ValueError(f"{date}: payload is not a non-empty JSON list")
    for t in doc:
        if not isinstance(t, dict):
            raise ValueError(f"{date}: list element is not an object")
        if t.get("departureDate") != date:
            raise ValueError(f"{date}: train with departureDate {t.get('departureDate')!r}")
        if not isinstance(t.get("trainNumber"), int) or not isinstance(t.get("timeTableRows"), list):
            raise ValueError(f"{date}: train without integer trainNumber / timeTableRows list")
    trains = sorted(doc, key=lambda t: t["trainNumber"])
    vals: list[int] = []
    st = collections.Counter()
    st["trains"] = len(doc)
    for t in trains:
        if t.get("trainCategory") not in KEEP_CATEGORIES:
            continue
        st["passenger_trains"] += 1
        if t.get("cancelled") is True:
            st["passenger_trains_cancelled"] += 1
        for i, r in enumerate(t["timeTableRows"]):
            st["passenger_rows"] += 1
            if r.get("cancelled") is True:
                st["passenger_rows_flagged_cancelled"] += 1
            if "actualTime" not in r or "scheduledTime" not in r:
                st["rows_without_actual_or_scheduled"] += 1
                continue
            where = f"{date} train {t['trainNumber']} row {i}"
            a = parse_ts_build(r["actualTime"], where)
            s = parse_ts_build(r["scheduledTime"], where)
            v = int((a - s).total_seconds())
            if v < I16_MIN or v > I16_MAX:
                st["rows_out_of_int16_excluded"] += 1
                continue
            if r.get("cancelled"):
                st["kept_rows_flagged_cancelled"] += 1
            vals.append(v)
    st["passenger_values"] = len(vals)
    return vals, dict(st)


def read_day(data_root: Path, date: str) -> tuple[bytes, int]:
    p = day_path(data_root, date)
    if not p.is_file():
        fail(f"missing local download {p}")
    gz = p.read_bytes()
    if gz[:2] != b"\x1f\x8b":
        fail(f"{p} is not gzip")
    return gzip.decompress(gz), len(gz)


def cmd_validate(args) -> int:
    """Validate one freshly downloaded .part file; print a TSV row on success."""
    p = Path(args.file)
    gz = p.read_bytes()
    try:
        if gz[:2] != b"\x1f\x8b":
            raise ValueError("body is not gzip (server ignored Accept-Encoding?)")
        raw = gzip.decompress(gz)
        vals, st = extract_day_build(raw, args.date)
        if st.get("passenger_trains", 0) == 0:
            raise ValueError("no Commuter/Long-distance trains in payload")
    except (ValueError, OSError, EOFError, json.JSONDecodeError, KeyError, TypeError) as exc:
        print(f"INVALID {args.date}: {exc}", file=sys.stderr)
        return 2
    print("\t".join(str(x) for x in [args.date, len(gz), len(raw), hashlib.sha256(raw).hexdigest(),
                                     st["trains"], st.get("passenger_trains", 0), len(vals)]))
    return 0


def cmd_check_download(args) -> int:
    """Validate every expected day file; write the per-day TSV; delete invalid files when asked."""
    data_root = Path(args.data_root)
    bad = []
    out_rows = ["\t".join(TSV_HEADER)]
    for date in all_dates():
        p = day_path(data_root, date)
        if not p.is_file():
            bad.append((date, "missing"))
            continue
        gz = p.read_bytes()
        try:
            if gz[:2] != b"\x1f\x8b":
                raise ValueError("not gzip")
            raw = gzip.decompress(gz)
            vals, st = extract_day_build(raw, date)
            if st.get("passenger_trains", 0) == 0:
                raise ValueError("no Commuter/Long-distance trains")
        except (ValueError, OSError, EOFError, json.JSONDecodeError, KeyError, TypeError) as exc:
            bad.append((date, str(exc)))
            if args.delete_bad:
                p.unlink()
            continue
        out_rows.append("\t".join(str(x) for x in [date, len(gz), len(raw), hashlib.sha256(raw).hexdigest(),
                                                    st["trains"], st.get("passenger_trains", 0), len(vals)]))
    Path(args.out).write_text("\n".join(out_rows) + "\n", encoding="utf-8")
    for date, why in bad:
        print(f"INVALID {date}: {why}", file=sys.stderr)
    print(f"check-download: ok={len(out_rows) - 1} bad={len(bad)}")
    return 1 if bad else 0


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.i16"):
        old.unlink()
    rows = []
    totals = collections.Counter()
    skipped_empty = []
    skipped_low_cov = []
    for date in all_dates():
        raw, _ = read_day(data_root, date)
        try:
            vals, st = extract_day_build(raw, date)
        except ValueError as exc:
            fail(str(exc))
        cov = (st.get("passenger_rows", 0) - st.get("rows_without_actual_or_scheduled", 0)) / max(1, st.get("passenger_rows", 0))
        if cov < MIN_ACTUAL_COVERAGE:
            prow = st.get("passenger_rows", 0)
            entry = {"date": date, "actual_coverage": round(cov, 5), "values": len(vals),
                     "passenger_rows": prow,
                     "passenger_trains": st.get("passenger_trains", 0),
                     "cancelled_trains": st.get("passenger_trains_cancelled", 0),
                     "cancelled_row_share": round(st.get("passenger_rows_flagged_cancelled", 0) / max(1, prow), 5)}
            skipped_low_cov.append(entry)
            print(f"{date} SKIP low actualTime coverage {cov:.4f} ({len(vals)} values; "
                  f"cancelled trains {entry['cancelled_trains']}/{entry['passenger_trains']}, "
                  f"cancelled row share {entry['cancelled_row_share']:.4f})")
            continue
        for k, v in st.items():
            totals[k] += v
        if not vals:
            skipped_empty.append(date)
            continue
        arr = array.array("h", vals)
        if sys.byteorder != "little":
            arr.byteswap()
        blob = arr.tobytes()
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{date}.i16"
        (data_root / rel).write_bytes(blob)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(blob),
            "value_count": len(vals),
            "departure_date": date,
            "trains": st["trains"],
            "passenger_trains": st.get("passenger_trains", 0),
            "min": min(vals),
            "max": max(vals),
            "sha256": hashlib.sha256(blob).hexdigest(),
        })
        print(f"{date} trains={st['trains']} passenger={st.get('passenger_trains', 0)} values={len(vals)} "
              f"min={min(vals)} max={max(vals)} oor={st.get('rows_out_of_int16_excluded', 0)}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "days_expected": len(all_dates()),
        "sample_count": len(rows),
        "days_without_values": skipped_empty,
        "min_actual_coverage": MIN_ACTUAL_COVERAGE,
        "days_excluded_low_actual_coverage": skipped_low_cov,
        "days_excluded_note": ("days with <50% of passenger timetable rows carrying actualTime; in 2023-2024 these "
                               "are days without regular passenger service (near-total cancellation), see "
                               "cancelled_trains / cancelled_row_share"),
        "totals_note": "totals cover emitted days only",
        "value_count": sum(counts),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "median_value_count": counts[len(counts) // 2] if counts else 0,
        "min_value": min(r["min"] for r in rows) if rows else None,
        "max_value": max(r["max"] for r in rows) if rows else None,
        "totals": dict(totals),
    }
    (filt_dir / "build_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print(json.dumps(summary, sort_keys=True))
    return 0


# --------------------------------------------------------------- verify path

def ts_seconds_verify(s, where: str) -> int:
    m = TS_RE.match(s) if isinstance(s, str) else None
    if not m:
        raise ValueError(f"{where}: bad timestamp {s!r}")
    y, mo, d, h, mi, se, ms = (int(g) for g in m.groups())
    if ms != 0:
        raise ValueError(f"{where}: non-zero milliseconds {s!r}")
    return calendar.timegm((y, mo, d, h, mi, se, 0, 0, 0))


def extract_day_verify(raw_json: bytes, date: str) -> tuple[list[int], int, float]:
    doc = json.loads(raw_json.decode("utf-8"), object_pairs_hook=dict)
    if type(doc) is not list or len(doc) == 0:
        raise ValueError(f"{date}: not a non-empty list")
    groups: dict[int, list[dict]] = {}
    for t in doc:
        if t["departureDate"] != date:
            raise ValueError(f"{date}: foreign departureDate")
        groups.setdefault(t["trainNumber"], []).append(t)
    out: list[int] = []
    oor = 0
    n_rows = n_act = 0
    for num in sorted(groups):
        for t in groups[num]:
            if t.get("trainCategory") not in KEEP_CATEGORIES:
                continue
            for i, r in enumerate(t["timeTableRows"]):
                n_rows += 1
                if "actualTime" not in r or "scheduledTime" not in r:
                    continue
                n_act += 1
                a = r["actualTime"]
                s = r["scheduledTime"]
                where = f"{date} train {num} row {i}"
                v = ts_seconds_verify(a, where) - ts_seconds_verify(s, where)
                if not (I16_MIN <= v <= I16_MAX):
                    oor += 1
                    continue
                out.append(v)
    return out, oor, (n_act / n_rows if n_rows else 0.0)


def cmd_verify(args) -> int:
    data_root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    idx_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_date = {r["departure_date"]: r for r in rows}
    if len(by_date) != len(rows):
        fail("duplicate departure_date in index")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    if on_disk != sorted(f"{d}.i16" for d in by_date):
        fail("sample directory contents do not match index")
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    global_hist = collections.Counter()
    total_values = 0
    total_bytes = 0
    oor_total = 0
    constant = []
    low_cov = []
    pinned_path = Path(args.manifest).parent / "sources.tsv"
    pinned: dict[str, str] = {}
    if pinned_path.is_file():
        for line in pinned_path.read_text(encoding="utf-8").splitlines():
            f = line.split("\t")
            if len(f) >= 4 and f[0] != "date":
                pinned[f[0]] = f[3]
    drifted = []
    for date in all_dates():
        raw, _ = read_day(data_root, date)
        if pinned and pinned.get(date) != hashlib.sha256(raw).hexdigest():
            drifted.append(date)
        try:
            vals, oor, cov = extract_day_verify(raw, date)
        except (ValueError, KeyError, TypeError) as exc:
            fail(f"verify parse: {exc}")
        if cov < MIN_ACTUAL_COVERAGE:
            if date in by_date:
                fail(f"{date}: index row for a low-actual-coverage day ({cov:.4f})")
            low_cov.append(date)
            continue
        oor_total += oor
        if not vals:
            if date in by_date:
                fail(f"{date}: index row for a day without values")
            continue
        r = by_date.get(date)
        if r is None:
            fail(f"{date}: values present but no index row")
        for k in required:
            if k not in r:
                fail(f"{date}: index row missing {k}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                  "endianness": "little", "element_size_bytes": 2,
                  "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{date}.i16"}
        for k, v in expect.items():
            if r[k] != v:
                fail(f"{date}: index {k}={r[k]!r} expected {v!r}")
        blob = b"".join(int(v).to_bytes(2, "little", signed=True) for v in vals)
        disk = (data_root / r["sample_path"]).read_bytes()
        if disk != blob:
            fail(f"{date}: sample bytes differ from independent re-derivation")
        if r["value_count"] != len(vals) or r["sample_size_bytes"] != len(blob):
            fail(f"{date}: index counts wrong")
        if r["sha256"] != hashlib.sha256(blob).hexdigest() or r["min"] != min(vals) or r["max"] != max(vals):
            fail(f"{date}: index sha256/min/max wrong")
        if len(set(vals)) < 2:
            constant.append(date)
        global_hist.update(vals)
        total_values += len(vals)
        total_bytes += len(blob)
    if constant:
        fail(f"constant samples: {constant}")
    n = len(rows)
    counts = sorted(r["value_count"] for r in rows)
    median = counts[(n - 1) // 2] if n % 2 else (counts[n // 2 - 1] + counts[n // 2]) / 2
    if total_values < 10_000 and total_bytes < 100_000:
        fail("below aggregate floor")
    if median < 1000:
        fail(f"median sample value count {median} < 1000")
    distinct = len(global_hist)
    zero_share = global_hist[0] / total_values
    top_share = global_hist.most_common(1)[0][1] / total_values
    if distinct < 1000:
        fail(f"only {distinct} distinct delay values")
    if top_share >= 0.5:
        fail(f"most common value covers {top_share:.3f} of all values")
    mean = sum(v * c for v, c in global_hist.items()) / total_values
    var = sum(c * (v - mean) ** 2 for v, c in global_hist.items()) / total_values
    hi = sum(c for v, c in global_hist.items() if v > 255 or v < -256) / total_values
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1 or len([s for s in manifest["series"] if s.get("role") == "primary"]) != 1:
        fail("manifest must declare exactly one primary series stop_delay_seconds_i16")
    s = series[0]
    if s.get("sample_count") != n or s.get("total_size_bytes") != total_bytes:
        fail(f"manifest scope mismatch: manifest sample_count={s.get('sample_count')} total_size_bytes="
             f"{s.get('total_size_bytes')} realized {n} / {total_bytes}")
    print(json.dumps({
        "verified_samples": n, "values": total_values, "bytes": total_bytes, "median_values": median,
        "distinct_values": distinct, "zero_share": round(zero_share, 5), "top_value_share": round(top_share, 5),
        "mean": round(mean, 3), "std": round(math.sqrt(var), 3), "share_outside_i8ish_range": round(hi, 5),
        "min": min(global_hist), "max": max(global_hist), "rows_out_of_int16_excluded": oor_total,
        "days_excluded_low_actual_coverage": low_cov,
        "sources_tsv_days": len(pinned), "days_json_sha256_differs_from_sources_tsv": len(drifted),
    }, sort_keys=True))
    if not pinned:
        print("WARNING: no sources.tsv next to the manifest; drift not checked")
    for d in drifted:
        print(f"WARNING: {d}: local json_sha256 differs from pinned sources.tsv (live API revision)")
    print("VERIFY OK")
    return 0


def cmd_dates(args) -> int:
    print("\n".join(all_dates()))
    return 0


def cmd_compare_sources(args) -> int:
    """Warn (never fail) when re-downloaded days differ from the pinned sources.tsv."""
    def load(p):
        out = {}
        for line in Path(p).read_text(encoding="utf-8").splitlines():
            f = line.split("\t")
            if f and f[0] != "date" and len(f) >= 4:
                out[f[0]] = f
        return out
    pinned, got = load(args.pinned), load(args.current)
    drift = [d for d in sorted(got) if d in pinned and pinned[d][3] != got[d][3]]
    missing = [d for d in sorted(pinned) if d not in got]
    for d in drift:
        print(f"WARNING: drift {d}: pinned json_sha256={pinned[d][3]} values={pinned[d][6]} "
              f"now json_sha256={got[d][3]} values={got[d][6]}")
    print(f"sources compare: pinned={len(pinned)} current={len(got)} drifted={len(drift)} missing={len(missing)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate"); p.add_argument("--file", required=True); p.add_argument("--date", required=True)
    p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("check-download"); p.add_argument("--data-root", required=True); p.add_argument("--out", required=True)
    p.add_argument("--delete-bad", action="store_true"); p.set_defaults(fn=cmd_check_download)
    p = sub.add_parser("build");p.add_argument("--data-root", required=True); p.set_defaults(fn=cmd_build)
    p = sub.add_parser("verify"); p.add_argument("--data-root", required=True); p.add_argument("--manifest", required=True)
    p.set_defaults(fn=cmd_verify)
    p = sub.add_parser("dates"); p.set_defaults(fn=cmd_dates)
    p = sub.add_parser("compare-sources"); p.add_argument("--pinned", required=True); p.add_argument("--current", required=True)
    p.set_defaults(fn=cmd_compare_sources)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
