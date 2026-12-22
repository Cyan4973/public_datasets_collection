#!/usr/bin/env python3
"""Globe at Night Monitoring Network (GaN-MN) SQM-LE night-sky brightness.

Pure standard library. Subcommands:
  selftest                 synthetic round trip of build + verify logic
  check-csv                semantic check of one downloaded monthly CSV
  build                    station-month uint16 centi-mag samples + index
  verify                   independent re-derivation and consistency checks

Source: official monthly CSVs GaN-MN_<Month>_<Year>.csv (CRLF, UTF-8 with
BOM) with header
  id,created,received_utc,received_adjusted,sqmle_serial_number,nsb,
  sensor_frequency,sensor_period_count,sensor_period_second,temperature,
  device_code
nsb is the SQM-LE zenith sky brightness in mag/arcsec^2, written with at most
2 decimals by the standard units and with trailing zeros stripped ('13.4' =
13.40, '0' = daylight / saturated). It is stored exactly as integer
centi-mag/arcsec^2 (int(whole)*100 + fraction padded to 2 digits).

One sample = one station (device_code) over one monthly file, rows sorted by
(received_utc, id) after dropping repeated ids. A station-month is kept only if
ALL of its nsb values are non-negative decimals with <= 2 fraction digits,
it has >= MIN_ROWS rows, its median step is a ~30 s cadence, it is < 80 %
zeros, its maximum is <= 30.00 mag and it has >= MIN_DISTINCT distinct values.
Rejected station-months are dropped whole (never rounded or trimmed) and listed
with their reason in filtered/<id>/station_month_decisions.jsonl.
"""
from __future__ import annotations

import argparse
import array
import calendar
import collections
import csv
import datetime
import decimal
import hashlib
import io
import json
import multiprocessing
import os
import re
import sys
import tempfile
import tomllib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "globeatnight_ganmn_sqmle_night_sky_brightness_centimag_u16"
SERIES_ID = "ganmn_sqmle_nsb_centimag_u16"
BOM = b"\xef\xbb\xbf"
HEADER = (
    "id,created,received_utc,received_adjusted,sqmle_serial_number,nsb,"
    "sensor_frequency,sensor_period_count,sensor_period_second,temperature,device_code"
)
HEADER_LINE = BOM + HEADER.encode() + b"\r\n"
NFIELDS = 11
TSV_COLUMNS = ["tag", "file_name", "drive_id", "size_bytes", "sha256", "last_modified"]

MIN_ROWS = 20000
CADENCE_LO_S = 25
CADENCE_HI_S = 35
MAX_ZERO_FRACTION = 0.80  # reject when zero fraction >= this
MAX_CENTI = 3000  # 30.00 mag/arcsec^2; SQM-LE physical readings are < ~24
MIN_DISTINCT = 50
GAP_S = 45  # steps above this are counted as gaps (reported, not filtered)

# error codes for nsb text that cannot be stored (station-month is rejected)
E_MALFORMED = -1
E_NEGATIVE = -2
E_DECIMALS = -3
REASON_BY_CODE = {E_MALFORMED: "malformed_nsb", E_NEGATIVE: "negative_nsb", E_DECIMALS: "gt2_decimals"}

STATION_RE = re.compile(r"^[A-Za-z0-9]{1,16}$")
TS_RE = re.compile(rb"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}):(\d{2})$")


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


class BuildError(Exception):
    pass


def read_table(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != TSV_COLUMNS:
        fail(f"{path}: unexpected columns {lines[0]!r}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        vals = line.split("\t")
        if len(vals) != len(TSV_COLUMNS):
            fail(f"{path}: bad row {line!r}")
        row = dict(zip(TSV_COLUMNS, vals))
        row["size_bytes"] = int(row["size_bytes"])
        if row["sha256"] == "-":
            row["sha256"] = ""  # not pinned yet: checked against download_manifest.tsv
        elif not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            fail(f"{path}: bad sha256 {row['sha256']!r}")
        rows.append(row)
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def month_bounds(tag: str) -> tuple[int, int]:
    y, m = int(tag[:4]), int(tag[5:7])
    start = calendar.timegm((y, m, 1, 0, 0, 0))
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return start, calendar.timegm((ny, nm, 1, 0, 0, 0))


# --------------------------------------------------------------------------
# build-side parser (byte split, digit arithmetic)
# --------------------------------------------------------------------------

def centi_from_bytes(s: bytes) -> int:
    """Exact centi-mag from the nsb text, or a negative error code."""
    if not s:
        return E_MALFORMED
    if s[:1] == b"-":
        return E_NEGATIVE
    if b"." in s:
        whole, _, frac = s.partition(b".")
        if not whole or not frac or not whole.isdigit() or not frac.isdigit():
            return E_MALFORMED
        if len(frac) > 2:
            return E_DECIMALS
        if len(frac) == 1:
            frac += b"0"
        return int(whole) * 100 + int(frac)
    if not s.isdigit():
        return E_MALFORMED
    return int(s) * 100


class Station:
    __slots__ = ("t", "ids", "v", "errors", "serials")

    def __init__(self) -> None:
        self.t = array.array("q")
        self.ids = array.array("q")
        self.v = array.array("l")
        self.errors = collections.Counter()
        self.serials: set[str] = set()


def parse_csv_bytes(stream) -> dict[str, Station]:
    first = stream.readline()
    if first != HEADER_LINE:
        raise BuildError(f"unexpected header line {first[:200]!r}")
    stations: dict[str, Station] = {}
    day_cache: dict[bytes, int] = {}
    lineno = 1
    for line in stream:
        lineno += 1
        if not line.endswith(b"\r\n"):
            raise BuildError(f"line {lineno}: not CRLF-terminated (truncated file?)")
        f = line[:-2].split(b",")
        if len(f) != NFIELDS:
            raise BuildError(f"line {lineno}: {len(f)} fields")
        ts = f[2]
        if len(ts) != 19 or ts[10:11] != b" " or ts[13:14] != b":" or ts[16:17] != b":":
            raise BuildError(f"line {lineno}: bad received_utc {ts!r}")
        day = ts[:10]
        base = day_cache.get(day)
        if base is None:
            m = TS_RE.match(ts)
            if not m:
                raise BuildError(f"line {lineno}: bad received_utc {ts!r}")
            y, mo, d = int(day[:4]), int(day[5:7]), int(day[8:10])
            datetime.date(y, mo, d)  # validates calendar
            base = calendar.timegm((y, mo, d, 0, 0, 0))
            day_cache[day] = base
        hh, mi, ss = ts[11:13], ts[14:16], ts[17:19]
        if not (hh.isdigit() and mi.isdigit() and ss.isdigit()):
            raise BuildError(f"line {lineno}: bad received_utc {ts!r}")
        h, mn, sc = int(hh), int(mi), int(ss)
        if h > 23 or mn > 59 or sc > 59:
            raise BuildError(f"line {lineno}: bad received_utc {ts!r}")
        if not f[0].isdigit():
            raise BuildError(f"line {lineno}: bad id {f[0]!r}")
        code = f[10].decode("ascii", "strict")
        if not STATION_RE.match(code):
            raise BuildError(f"line {lineno}: bad device_code {code!r}")
        st = stations.get(code)
        if st is None:
            st = stations[code] = Station()
        c = centi_from_bytes(f[5])
        if c < 0:
            st.errors[REASON_BY_CODE[c]] += 1
        st.t.append(base + h * 3600 + mn * 60 + sc)
        st.ids.append(int(f[0]))
        st.v.append(c)
        st.serials.add(f[4].decode("ascii", "replace"))
    if not stations:
        raise BuildError("no data rows")
    return stations


def order_and_dedupe(t, ids, v):
    """Sort by (received_utc, id), drop repeated ids (keep first)."""
    order = sorted(range(len(t)), key=lambda i: (t[i], ids[i]))
    seen: set[int] = set()
    tt, vv = array.array("q"), array.array("l")
    dups = 0
    for i in order:
        if ids[i] in seen:
            dups += 1
            continue
        seen.add(ids[i])
        tt.append(t[i])
        vv.append(v[i])
    return tt, vv, dups


def median_int(xs) -> float:
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return 0.0
    return float(s[n // 2]) if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def decide(code: str, tag: str, t, v, errors: dict, dups: int, params: dict) -> dict:
    """Return the decision record for one station-month (same logic in verify)."""
    n = len(v)
    rec = {"tag": tag, "station": code, "rows": n, "dup_ids_dropped": dups}
    if errors:
        rec["errors"] = dict(sorted(errors.items()))
        rec["decision"] = "reject"
        rec["reason"] = "gt2_decimals" if "gt2_decimals" in errors else sorted(errors)[0]
        return rec
    steps = [b - a for a, b in zip(t, t[1:])]
    med = median_int(steps)
    zeros = sum(1 for x in v if x == 0)
    zf = zeros / n if n else 1.0
    distinct = len(set(v))
    rec.update({"median_step_s": med, "zero_fraction": round(zf, 6), "distinct": distinct,
                "max": max(v) if n else None})
    if n < params["min_rows"]:
        reason = "too_few_rows"
    elif not (params["cadence_lo"] <= med <= params["cadence_hi"]):
        reason = "not_30s_cadence"
    elif zf >= MAX_ZERO_FRACTION:
        reason = "mostly_zero"
    elif max(v) > MAX_CENTI:
        reason = "implausible_max"
    elif distinct < params["min_distinct"]:
        reason = "degenerate"
    else:
        reason = ""
    rec["decision"] = "reject" if reason else "keep"
    if reason:
        rec["reason"] = reason
    else:
        rec["steps"] = steps  # popped by caller
    return rec


def iso(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sample_name(tag: str, code: str) -> str:
    return f"{tag}_{code}.u16"


def stats_for(t, v, steps) -> dict:
    zeros = sum(1 for x in v if x == 0)
    return {
        "min": min(v),
        "max": max(v),
        "zero_count": zeros,
        "distinct_count": len(set(v)),
        "start_utc": iso(t[0]),
        "end_utc": iso(t[-1]),
        "gap_count": sum(1 for s in steps if s > GAP_S),
        "max_step_s": max(steps),
        "nonpositive_steps": sum(1 for s in steps if s <= 0),
    }


DEFAULT_PARAMS = {"min_rows": MIN_ROWS, "cadence_lo": CADENCE_LO_S, "cadence_hi": CADENCE_HI_S,
                  "min_distinct": MIN_DISTINCT}


def build_month(job) -> dict:
    tag, csv_path, out_dir, rel_dir, params = job
    lo, hi = month_bounds(tag)
    with open(csv_path, "rb", buffering=1 << 22) as fh:
        try:
            stations = parse_csv_bytes(fh)
        except BuildError as e:
            raise BuildError(f"{csv_path}: {e}") from None
    decisions, rows = [], []
    total_rows = 0
    for code in sorted(stations):
        st = stations[code]
        total_rows += len(st.v)
        t, v, dups = order_and_dedupe(st.t, st.ids, st.v)
        rec = decide(code, tag, t, v, st.errors, dups, params)
        rec["serials"] = sorted(st.serials)
        rec["out_of_month_rows"] = sum(1 for x in t if x < lo or x >= hi)
        if rec["decision"] == "keep":
            steps = rec.pop("steps")
            data = array.array("H", v)
            if sys.byteorder != "little":
                data.byteswap()
            raw = data.tobytes()
            name = sample_name(tag, code)
            (out_dir / name).write_bytes(raw)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"{rel_dir}/{name}",
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(v),
                "month": tag,
                "source_file": Path(csv_path).name,
                "station": code,
                "sqmle_serials": sorted(st.serials),
                "dup_ids_dropped": dups,
                "out_of_month_rows": rec["out_of_month_rows"],
                "sha256": hashlib.sha256(raw).hexdigest(),
            }
            row.update(stats_for(t, v, steps))
            rows.append(row)
        decisions.append(rec)
    return {"tag": tag, "rows": rows, "decisions": decisions, "csv_rows": total_rows,
            "stations": len(stations)}


def cmd_build(args) -> None:
    table = read_table(Path(args.table))
    dl = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir)
    series_dir = samples_dir / SERIES_ID
    if series_dir.exists():
        for p in series_dir.glob("*.u16"):
            p.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    rel_dir = series_dir.relative_to(data_root).as_posix()
    recorded = read_recorded_sums(dl)
    jobs = []
    for r in table:
        p = dl / r["file_name"]
        if not p.is_file():
            fail(f"missing local file {p} (run download.sh)")
        if p.stat().st_size != r["size_bytes"]:
            fail(f"{p}: size {p.stat().st_size} != pinned {r['size_bytes']}")
        want = r["sha256"] or recorded.get(r["file_name"], "")
        if not want:
            fail(f"{p}: no pinned or recorded sha256 (run download.sh)")
        got = sha256_file(p)
        if got != want:
            fail(f"{p}: sha256 {got} != {want}")
        jobs.append((r["tag"], str(p), series_dir, rel_dir, dict(DEFAULT_PARAMS)))
    results = []
    with ProcessPoolExecutor(max_workers=min(args.jobs, len(jobs)), mp_context=multiprocessing.get_context("fork")) as ex:
        for res in ex.map(build_month, jobs):
            results.append(res)
            kept = sum(1 for d in res["decisions"] if d["decision"] == "keep")
            print(f"month {res['tag']}: csv_rows={res['csv_rows']} stations={res['stations']} kept={kept}", flush=True)
    rows = [row for res in results for row in res["rows"]]
    if not rows:
        fail("no station-month passed the filters")
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with open(index, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    with open(stats_path.parent / "station_month_decisions.jsonl", "w", encoding="utf-8") as fh:
        for res in results:
            for d in res["decisions"]:
                fh.write(json.dumps(d, sort_keys=True) + "\n")
    reasons = collections.Counter(d.get("reason", "keep") for res in results for d in res["decisions"])
    summary = {
        "months": [res["tag"] for res in results],
        "csv_rows": sum(res["csv_rows"] for res in results),
        "station_months_seen": sum(len(res["decisions"]) for res in results),
        "decisions": dict(sorted(reasons.items())),
        "samples": len(rows),
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "stations_kept": sorted({r["station"] for r in rows}),
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "stations_kept"}, sort_keys=True))
    print(f"stations_kept={len(summary['stations_kept'])} {' '.join(summary['stations_kept'])}")


def read_recorded_sums(dl: Path) -> dict:
    p = dl / "download_manifest.tsv"
    out = {}
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines()[1:]:
            parts = line.split("\t")
            if len(parts) >= 2:
                out[parts[0]] = parts[1]
    return out


# --------------------------------------------------------------------------
# verify-side parser (csv module, Decimal, strptime) -- independent code path
# --------------------------------------------------------------------------

D100 = decimal.Decimal(100)
NSB_TEXT_RE = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def centi_decimal(text: str):
    """Independent conversion: Decimal; returns int or a reason string."""
    if text.startswith("-"):
        return "negative_nsb"
    if not NSB_TEXT_RE.fullmatch(text):
        return "malformed_nsb"
    try:
        d = decimal.Decimal(text)
    except decimal.InvalidOperation:
        return "malformed_nsb"
    if not d.is_finite() or "e" in text.lower():
        return "malformed_nsb"
    if d.is_signed():
        return "negative_nsb"
    exp = d.as_tuple().exponent
    if exp < -2:
        return "gt2_decimals"
    scaled = d * D100
    if scaled != scaled.to_integral_value():
        return "gt2_decimals"
    return int(scaled)


def verify_parse(csv_path: str):
    with open(csv_path, "rb") as fb:
        if fb.read(len(BOM)) != BOM:
            raise BuildError("missing BOM")
    per = collections.defaultdict(lambda: {"rows": [], "errors": collections.Counter()})
    with open(csv_path, "r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.reader(fh)
        head = next(reader)
        if ",".join(head) != HEADER:
            raise BuildError(f"header {head!r}")
        for rec in reader:
            if len(rec) != NFIELDS:
                raise BuildError(f"row with {len(rec)} fields: {rec!r}")
            ts = calendar.timegm(datetime.datetime.strptime(rec[2], "%Y-%m-%d %H:%M:%S").timetuple())
            ent = per[rec[10]]
            val = centi_decimal(rec[5])
            if isinstance(val, str):
                ent["errors"][val] += 1
                val = -1
            ent["rows"].append((ts, int(rec[0]), val))
    return per


def verify_month(job) -> dict:
    tag, csv_path, params = job
    per = verify_parse(csv_path)
    out = {}
    for code, ent in per.items():
        rows = sorted(ent["rows"])
        seen = set()
        t, v = [], []
        dups = 0
        for ts, rid, val in rows:
            if rid in seen:
                dups += 1
                continue
            seen.add(rid)
            t.append(ts)
            v.append(val)
        errors = dict(ent["errors"])
        n = len(v)
        if errors:
            out[code] = {"decision": "reject", "reason": "gt2_decimals" if "gt2_decimals" in errors else sorted(errors)[0]}
            continue
        steps = [b - a for a, b in zip(t, t[1:])]
        ss = sorted(steps)
        med = 0.0 if not ss else (float(ss[len(ss) // 2]) if len(ss) % 2 else (ss[len(ss) // 2 - 1] + ss[len(ss) // 2]) / 2.0)
        zeros = v.count(0)
        if n < params["min_rows"]:
            reason = "too_few_rows"
        elif med < params["cadence_lo"] or med > params["cadence_hi"]:
            reason = "not_30s_cadence"
        elif zeros / n >= MAX_ZERO_FRACTION:
            reason = "mostly_zero"
        elif max(v) > MAX_CENTI:
            reason = "implausible_max"
        elif len(set(v)) < params["min_distinct"]:
            reason = "degenerate"
        else:
            reason = ""
        if reason:
            out[code] = {"decision": "reject", "reason": reason}
        else:
            out[code] = {
                "decision": "keep",
                "values": v,
                "stats": {
                    "min": min(v), "max": max(v), "zero_count": zeros, "distinct_count": len(set(v)),
                    "start_utc": iso(t[0]), "end_utc": iso(t[-1]),
                    "gap_count": sum(1 for s in steps if s > GAP_S), "max_step_s": max(steps),
                    "nonpositive_steps": sum(1 for s in steps if s <= 0),
                    "value_count": n, "dup_ids_dropped": dups,
                },
            }
    return {"tag": tag, "stations": out}


def check_month_against_outputs(res: dict, index_rows: dict, data_root: Path) -> list[str]:
    errs = []
    tag = res["tag"]
    for code, d in sorted(res["stations"].items()):
        key = (tag, code)
        if d["decision"] != "keep":
            if key in index_rows:
                errs.append(f"{tag} {code}: indexed but verify rejects ({d['reason']})")
            continue
        row = index_rows.get(key)
        if row is None:
            errs.append(f"{tag} {code}: verify keeps but not indexed")
            continue
        v = d["values"]
        expect = b"".join(int(x).to_bytes(2, "little") for x in v)
        path = data_root / row["sample_path"]
        got = path.read_bytes()
        if got != expect:
            errs.append(f"{tag} {code}: sample bytes differ from independent re-derivation")
        if hashlib.sha256(got).hexdigest() != row["sha256"]:
            errs.append(f"{tag} {code}: sha256 mismatch vs index")
        for k, val in d["stats"].items():
            if row.get(k) != val:
                errs.append(f"{tag} {code}: index {k}={row.get(k)!r} != verify {val!r}")
        if row["sample_size_bytes"] != 2 * len(v) or row["value_count"] != len(v):
            errs.append(f"{tag} {code}: size fields inconsistent")
        if d["stats"]["min"] == d["stats"]["max"]:
            errs.append(f"{tag} {code}: constant series")
        if d["stats"]["zero_count"] / len(v) >= MAX_ZERO_FRACTION:
            errs.append(f"{tag} {code}: zero fraction >= {MAX_ZERO_FRACTION}")
        if d["stats"]["distinct_count"] < MIN_DISTINCT:
            errs.append(f"{tag} {code}: fewer than {MIN_DISTINCT} distinct values")
    for (t, code) in index_rows:
        if t == tag and code not in res["stations"]:
            errs.append(f"{tag} {code}: indexed station absent from source CSV")
    return errs


def cmd_verify(args) -> None:
    table = read_table(Path(args.table))
    dl = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = Path(args.index)
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    index_rows = {}
    for row in rows:
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            fail(f"bad index row ids {row}")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 16, "little", 2):
            fail(f"bad index row type {row}")
        key = (row["month"], row["station"])
        if key in index_rows:
            fail(f"duplicate index row {key}")
        index_rows[key] = row
        p = data_root / row["sample_path"]
        if not p.is_file() or p.stat().st_size != row["sample_size_bytes"]:
            fail(f"sample file missing or wrong size: {p}")
    tags = {r["tag"] for r in table}
    if {k[0] for k in index_rows} - tags:
        fail("index has months outside months.tsv")
    on_disk = {p.name for p in (data_root / f"samples/{DATASET_ID}/{SERIES_ID}").glob("*")}
    indexed = {Path(r["sample_path"]).name for r in rows}
    if on_disk != indexed:
        fail(f"sample dir and index disagree: extra={sorted(on_disk - indexed)[:5]} missing={sorted(indexed - on_disk)[:5]}")
    recorded = read_recorded_sums(dl)
    jobs = []
    for r in table:
        p = dl / r["file_name"]
        if not p.is_file() or p.stat().st_size != r["size_bytes"]:
            fail(f"missing or wrong-size {p}")
        want = r["sha256"] or recorded.get(r["file_name"], "")
        if not want or sha256_file(p) != want:
            fail(f"{p}: sha256 does not match pinned/recorded value")
        jobs.append((r["tag"], str(p), dict(DEFAULT_PARAMS)))
    errs = []
    months_with_samples = 0
    with ProcessPoolExecutor(max_workers=min(args.jobs, len(jobs)), mp_context=multiprocessing.get_context("fork")) as ex:
        for res in ex.map(verify_month, jobs):
            e = check_month_against_outputs(res, index_rows, data_root)
            kept = sum(1 for d in res["stations"].values() if d["decision"] == "keep")
            months_with_samples += 1 if kept else 0
            print(f"verify month {res['tag']}: stations={len(res['stations'])} kept={kept} errors={len(e)}", flush=True)
            errs.extend(e)
    if errs:
        for e in errs[:50]:
            print("ERROR:", e, file=sys.stderr)
        fail(f"{len(errs)} verification errors")
    if months_with_samples != len(table):
        fail(f"only {months_with_samples}/{len(table)} months produced samples")
    # manifest totals
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one series")
    s = series[0]
    total = sum(r["sample_size_bytes"] for r in rows)
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    values = [r["value_count"] for r in rows]
    print(f"verify_ok samples={len(rows)} values={sum(values)} bytes={total} "
          f"median_values={sorted(values)[len(values) // 2]} stations={len({r['station'] for r in rows})}")


# --------------------------------------------------------------------------
# download-side semantic check
# --------------------------------------------------------------------------

def cmd_check_csv(args) -> None:
    p = Path(args.file)
    size = p.stat().st_size
    if size != args.size:
        fail(f"{p}: size {size} != pinned {args.size}")
    with open(p, "rb") as fh:
        head = fh.read(4096)
        fh.seek(max(0, size - 4096))
        tail = fh.read()
    low = head.lstrip().lower()
    if low.startswith(b"<!doctype") or low.startswith(b"<html") or b"quota" in low[:4096] and b"<" in low[:10]:
        fail(f"{p}: HTML page instead of CSV (Drive quota/virus-scan page?)")
    if not head.startswith(HEADER_LINE):
        fail(f"{p}: first line is not the exact BOM-prefixed GaN-MN header: {head[:160]!r}")
    if not tail.endswith(b"\r\n"):
        fail(f"{p}: does not end with CRLF (truncated?)")
    lo, hi = month_bounds(args.tag)
    for label, chunk in (("first", head[len(HEADER_LINE):]), ("last", tail)):
        lines = chunk.split(b"\r\n")
        lines = lines[:-1] if label == "first" else lines[1:-1]
        lines = [ln for ln in lines if ln.count(b",") == NFIELDS - 1]
        if not lines:
            fail(f"{p}: no complete data rows in {label} 4 KiB")
        ln = lines[0] if label == "first" else lines[-1]
        ts = ln.split(b",")[2].decode()
        t = calendar.timegm(datetime.datetime.strptime(ts, "%Y-%m-%d %H:%M:%S").timetuple())
        if not (lo <= t < hi):
            fail(f"{p}: {label} row received_utc {ts} outside month {args.tag}")
    print(f"csv_ok {p.name} bytes={size}")


# --------------------------------------------------------------------------
# self-test on synthetic CSVs
# --------------------------------------------------------------------------

def synth_csv(rows: list[tuple]) -> bytes:
    out = [HEADER_LINE]
    for rid, ts, nsb, code in rows:
        out.append(f"{rid},x,{ts},x,1234,{nsb},1,2,3.0,20.5,{code}\r\n".encode())
    return b"".join(out)


def selftest() -> None:
    # conversion
    cases = {b"17.45": 1745, b"13.4": 1340, b"0": 0, b"18": 1800, b"0.0": 0, b"21.05": 2105,
             b"18.396": E_DECIMALS, b"-1.2": E_NEGATIVE, b"": E_MALFORMED, b"abc": E_MALFORMED,
             b"1.": E_MALFORMED, b".5": E_MALFORMED, b"1e3": E_MALFORMED}
    for s, want in cases.items():
        got = centi_from_bytes(s)
        assert got == want, (s, got, want)
        alt = centi_decimal(s.decode())
        if want >= 0:
            assert alt == want, (s, alt)
        else:
            assert isinstance(alt, str), (s, alt)
    base = calendar.timegm((2025, 1, 1, 0, 0, 0))

    def ts(x):
        return datetime.datetime.fromtimestamp(base + x, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

    rows = []
    rid = 1000
    n = 400
    import random
    rng = random.Random(7)
    good_vals = []
    for i in range(n):
        # GOOD: 30 s, mixed zeros, stripped trailing zeros
        val = 0 if i % 3 == 0 else 1500 + rng.randrange(0, 300)
        good_vals.append(val)
        txt = "0" if val == 0 else (f"{val // 100}.{val % 100:02d}".rstrip("0").rstrip("."))
        rows.append((rid, ts(30 * i), txt, "GOOD")); rid += 1
        # PAOF-like: one 3-decimal value -> reject whole station-month
        rows.append((rid, ts(30 * i + 1), "18.396" if i == 5 else "18.39", "THREE")); rid += 1
        # mostly zero -> reject
        rows.append((rid, ts(30 * i + 2), "0" if i % 10 else f"17.{i % 90 + 10}", "ZERO")); rid += 1
        # 60 s cadence -> reject
        if i % 2 == 0:
            rows.append((rid, ts(30 * i + 3), f"19.{i % 90 + 10}", "SLOW")); rid += 1
        # negative -> reject
        rows.append((rid, ts(30 * i + 4), "-1" if i == 9 else f"16.{i % 90 + 10}", "NEG")); rid += 1
    # duplicate id row for GOOD (exact duplicate) and an out-of-order row
    rows.append((1000, ts(0), "0", "GOOD"))
    rows.insert(50, rows.pop(100))
    blob = synth_csv(rows)
    params = {"min_rows": 150, "cadence_lo": CADENCE_LO_S, "cadence_hi": CADENCE_HI_S, "min_distinct": 20}
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        csvp = tdp / "GaN-MN_January_2025.csv"
        csvp.write_bytes(blob)
        out = tdp / "samples"
        out.mkdir()
        res = build_month(("2025_01", str(csvp), out, "samples", params))
        dec = {d["station"]: d.get("reason", "keep") for d in res["decisions"]}
        assert dec == {"GOOD": "keep", "THREE": "gt2_decimals", "ZERO": "mostly_zero",
                       "SLOW": "not_30s_cadence", "NEG": "negative_nsb"}, dec
        assert len(res["rows"]) == 1 and res["rows"][0]["dup_ids_dropped"] == 1
        raw = (out / "2025_01_GOOD.u16").read_bytes()
        assert raw == b"".join(x.to_bytes(2, "little") for x in good_vals)
        vres = verify_month(("2025_01", str(csvp), params))
        idx = {("2025_01", r["station"]): r for r in res["rows"]}
        for r in idx.values():
            r["sample_path"] = "samples/" + Path(r["sample_path"]).name
        errs = check_month_against_outputs(vres, idx, tdp)
        assert not errs, errs
        # tamper detection
        (out / "2025_01_GOOD.u16").write_bytes(raw[:-2] + b"\x07\x07")
        assert check_month_against_outputs(vres, idx, tdp)
        # truncated file and bad header are fatal
        for bad in (blob[:-1], blob.replace(b"device_code", b"station", 1)):
            csvp.write_bytes(bad)
            try:
                build_month(("2025_01", str(csvp), out, "samples", params))
            except BuildError:
                pass
            else:
                raise AssertionError("bad CSV accepted")
    print("selftest_ok")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-csv")
    c.add_argument("--file", required=True)
    c.add_argument("--size", type=int, required=True)
    c.add_argument("--tag", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--table", required=True)
        b.add_argument("--downloads", required=True)
        b.add_argument("--data-root", required=True)
        b.add_argument("--index", required=True)
        b.add_argument("--jobs", type=int, default=min(5, os.cpu_count() or 1))
        if name == "build":
            b.add_argument("--samples-dir", required=True)
            b.add_argument("--stats", required=True)
        else:
            b.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-csv":
        cmd_check_csv(args)
    elif args.cmd == "build":
        try:
            cmd_build(args)
        except BuildError as e:
            fail(str(e))
    elif args.cmd == "verify":
        try:
            cmd_verify(args)
        except BuildError as e:
            fail(str(e))


if __name__ == "__main__":
    main()
