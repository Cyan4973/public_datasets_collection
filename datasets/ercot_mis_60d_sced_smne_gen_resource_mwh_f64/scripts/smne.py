#!/usr/bin/env python3
"""ERCOT 60-Day SCED Disclosure: 60d_SCED_SMNE_GEN_RES 'Interval Value' -> float64.

Pure standard library. Subcommands:
  discover  --listing list.json --count N     print days.tsv for a fresh listing
  selftest                                    synthetic accept / reject tests
  inspect   --data-root D --days days.tsv     semantic validation of downloads
  build     --data-root D --days days.tsv     emit samples + index
  verify    --data-root D --days days.tsv --manifest manifest.toml
"""
import argparse
import csv
import datetime
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import zipfile

DATASET_ID = "ercot_mis_60d_sced_smne_gen_resource_mwh_f64"
SERIES_ID = "smne_gen_res_interval_value_f64"
HEADER = ["Interval Time", "Interval Number", "Resource Code", "Interval Value"]
HEADER_LINE = '"Interval Time","Interval Number","Resource Code","Interval Value"'
MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
TIME_RE = re.compile(r"^(\d\d)/(\d\d)/(\d{4}) (\d\d):(\d\d):(\d\d)$")
NUM_RE = re.compile(r"^-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?$")
ZERO_FRACTION_MAX = 0.80
MIN_DISTINCT = 1000
MIN_VALUES = 1000
LAG_MIN, LAG_MAX = 55, 65  # publish date minus operating day, in days
DAYS_COLUMNS = ["index", "publish_date", "doc_id", "content_size", "sha256", "constructed_name"]


class FormatError(Exception):
    pass


# ---------------------------------------------------------------- helpers

def nth_sunday(year, month, n):
    d = datetime.date(year, month, 1)
    d += datetime.timedelta(days=(6 - d.weekday()) % 7)
    return d + datetime.timedelta(days=7 * (n - 1))


def expected_intervals(day):
    """15-minute settlement intervals in an ERCOT (US Central) operating day."""
    if day == nth_sunday(day.year, 3, 2):
        return 92
    if day == nth_sunday(day.year, 11, 1):
        return 100
    return 96


def member_name(publish_date):
    return "60d_SCED_SMNE_GEN_RES-%02d-%s-%02d.csv" % (
        publish_date.day, MONTHS[publish_date.month - 1], publish_date.year % 100)


def parse_ymd(s):
    if not re.fullmatch(r"\d{8}", s):
        raise FormatError("bad date %r" % s)
    return datetime.date(int(s[:4]), int(s[4:6]), int(s[6:]))


def read_days(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        lines = [ln.rstrip("\n") for ln in fh if ln.strip()]
    if lines[0].split("\t") != DAYS_COLUMNS:
        raise FormatError("days.tsv header mismatch: %r" % lines[0])
    for ln in lines[1:]:
        f = ln.split("\t")
        if len(f) != len(DAYS_COLUMNS):
            raise FormatError("days.tsv row has %d fields: %r" % (len(f), ln))
        row = dict(zip(DAYS_COLUMNS, f))
        row["publish"] = parse_ymd(row["publish_date"])
        row["content_size"] = int(row["content_size"])
        if row["sha256"] == "-":
            row["sha256"] = ""
        elif not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
            raise FormatError("days.tsv sha256 must be 64 hex digits or '-': %r" % ln)
        if row["constructed_name"].split(".")[3] != row["publish_date"]:
            raise FormatError("constructed name / publish date mismatch: %r" % ln)
        rows.append(row)
    return rows


def zip_path(data_root, row):
    return os.path.join(data_root, "downloads", DATASET_ID,
                        "%s_%s.zip" % (row["publish_date"], row["doc_id"]))


def sample_rel(row, op_date):
    return "samples/%s/%s/smne_op%s_pub%s.bin" % (
        DATASET_ID, SERIES_ID, op_date.strftime("%Y%m%d"), row["publish_date"])


def read_member(zpath, row):
    want = member_name(row["publish"])
    with zipfile.ZipFile(zpath) as z:
        names = z.namelist()
        smne = [n for n in names if n.startswith("60d_SCED_SMNE_GEN_RES")]
        if smne != [want]:
            raise FormatError("%s: expected exactly member %s, found %r" % (zpath, want, smne))
        return z.read(want)


# ---------------------------------------------------------------- primary parser (csv module)

def parse_member(data, publish_date=None):
    """Parse an SMNE CSV member. Returns dict with values (row order) and stats."""
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise FormatError("member is not ASCII: %s" % exc)
    reader = csv.reader(io.StringIO(text, newline=""))
    try:
        header = next(reader)
    except StopIteration:
        raise FormatError("empty member")
    if header != HEADER:
        raise FormatError("header mismatch: %r" % header)
    values = []
    op_date = None
    prev_interval = 0
    seen = set()
    intervals = []
    resources_per_interval = {}
    resource_ascending = True
    prev_res = None
    for lineno, rec in enumerate(reader, start=2):
        if len(rec) != 4:
            raise FormatError("line %d: %d fields" % (lineno, len(rec)))
        t, inum, res, val = rec
        m = TIME_RE.match(t)
        if not m:
            raise FormatError("line %d: bad Interval Time %r" % (lineno, t))
        d = datetime.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        if op_date is None:
            op_date = d
        elif d != op_date:
            raise FormatError("line %d: second operating date %s (first %s)" % (lineno, d, op_date))
        if not re.fullmatch(r"[1-9]\d{0,2}", inum):
            raise FormatError("line %d: bad Interval Number %r" % (lineno, inum))
        n = int(inum)
        if n < prev_interval:
            raise FormatError("line %d: Interval Number decreases (%d after %d)" % (lineno, n, prev_interval))
        if n != prev_interval:
            if n != prev_interval + 1:
                raise FormatError("line %d: interval gap %d -> %d" % (lineno, prev_interval, n))
            intervals.append(n)
            seen = set()
            prev_res = None
        prev_interval = n
        if not res or res != res.strip():
            raise FormatError("line %d: bad Resource Code %r" % (lineno, res))
        if res in seen:
            raise FormatError("line %d: duplicate resource %s in interval %d" % (lineno, res, n))
        seen.add(res)
        if prev_res is not None and res < prev_res:
            resource_ascending = False
        prev_res = res
        resources_per_interval[n] = resources_per_interval.get(n, 0) + 1
        if not NUM_RE.match(val):
            raise FormatError("line %d: Interval Value is not a decimal number: %r" % (lineno, val))
        x = float(val)
        if not math.isfinite(x):
            raise FormatError("line %d: non-finite value %r" % (lineno, val))
        values.append(x)
    if op_date is None:
        raise FormatError("member has no data rows")
    k = len(intervals)
    exp = expected_intervals(op_date)
    if k != exp:
        raise FormatError("operating day %s has %d intervals, expected %d" % (op_date, k, exp))
    if publish_date is not None:
        lag = (publish_date - op_date).days
        if not LAG_MIN <= lag <= LAG_MAX:
            raise FormatError("publish %s / operating day %s lag %d days" % (publish_date, op_date, lag))
    stats = summarize(values)
    if len(values) < MIN_VALUES:
        raise FormatError("only %d values" % len(values))
    if stats["zero_fraction"] >= ZERO_FRACTION_MAX:
        raise FormatError("zero fraction %.4f >= %.2f" % (stats["zero_fraction"], ZERO_FRACTION_MAX))
    if stats["distinct_values"] < MIN_DISTINCT:
        raise FormatError("only %d distinct values" % stats["distinct_values"])
    rc = sorted(set(resources_per_interval.values()))
    stats.update({
        "operating_date": op_date.isoformat(),
        "interval_count": k,
        "resource_count_min": rc[0],
        "resource_count_max": rc[-1],
        "rectangular": len(rc) == 1,
        "resource_code_ascending_within_interval": resource_ascending,
    })
    return {"values": values, "op_date": op_date, "stats": stats}


def summarize(values):
    n = len(values)
    zeros = sum(1 for v in values if v == 0.0)
    neg = sum(1 for v in values if v < 0.0)
    return {
        "value_count": n,
        "zero_fraction": zeros / n if n else 0.0,
        "negative_count": neg,
        "min": min(values) if values else None,
        "max": max(values) if values else None,
        "distinct_values": len(set(values)),
        "nan_count": 0,
    }


def pack(values):
    return struct.pack("<%dd" % len(values), *values)


# ---------------------------------------------------------------- independent parser (verify)

def parse_member_plain(data):
    """Second, csv-module-free decode used by verify: split quoted lines by hand."""
    lines = data.decode("ascii").splitlines()
    if lines[0] != HEADER_LINE:
        raise FormatError("verify: header line mismatch")
    out = []
    for ln in lines[1:]:
        if not ln:
            continue
        if not (ln.startswith('"') and ln.endswith('"')):
            raise FormatError("verify: unquoted line %r" % ln)
        parts = ln[1:-1].split('","')
        if len(parts) != 4:
            raise FormatError("verify: %d fields in %r" % (len(parts), ln))
        out.append(float(parts[3]))
    return out


# ---------------------------------------------------------------- commands

def cmd_discover(args):
    with open(args.listing, encoding="utf-8") as fh:
        doc = json.load(fh)
    docs = [d["Document"] for d in doc["ListDocsByRptTypeRes"]["DocumentList"]]
    reg = [d for d in docs if d["FriendlyName"] == "60_Day_SCED_Disclosure"
           and d["SecurityStatus"] == "P" and d["Extension"] == "zip"]
    reg.sort(key=lambda d: d["PublishDate"])
    m = len(reg)
    idx = [round(i * (m - 1) / (args.count - 1)) for i in range(args.count)]
    if len(set(idx)) != args.count:
        raise SystemExit("selection produced duplicate indices")
    print("\t".join(DAYS_COLUMNS))
    for i in idx:
        d = reg[i]
        pub = d["ConstructedName"].split(".")[3]
        print("\t".join([str(i), pub, d["DocID"], d["ContentSize"], "-", d["ConstructedName"]]))
    total = sum(int(reg[i]["ContentSize"]) for i in idx)
    print("# regular_docs=%d selected=%d total_bytes=%d" % (m, args.count, total), file=sys.stderr)


def cmd_inspect(args):
    rows = read_days(args.days)
    for row in rows:
        zp = zip_path(args.data_root, row)
        parsed = parse_member(read_member(zp, row), row["publish"])
        s = parsed["stats"]
        print("inspect_ok pub=%s op=%s intervals=%d values=%d zero_frac=%.4f neg=%d max=%.6f" % (
            row["publish_date"], s["operating_date"], s["interval_count"], s["value_count"],
            s["zero_fraction"], s["negative_count"], s["max"]))
    print("inspect_ok files=%d" % len(rows))


def cmd_build(args):
    rows = read_days(args.days)
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(args.data_root, "index", DATASET_ID)
    flt_dir = os.path.join(args.data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    index_rows = []
    per_day = []
    op_dates = set()
    for row in rows:
        zp = zip_path(args.data_root, row)
        parsed = parse_member(read_member(zp, row), row["publish"])
        op = parsed["op_date"]
        if op in op_dates:
            raise FormatError("duplicate operating day %s" % op)
        op_dates.add(op)
        blob = pack(parsed["values"])
        stored = struct.unpack("<%dd" % len(parsed["values"]), blob)
        rel = sample_rel(row, op)
        with open(os.path.join(args.data_root, rel), "wb") as fh:
            fh.write(blob)
        s = parsed["stats"]
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(blob),
            "value_count": len(stored),
            "min": min(stored),
            "max": max(stored),
            "nan_count": 0,
            "zero_fraction": round(s["zero_fraction"], 6),
            "negative_count": s["negative_count"],
            "distinct_values": s["distinct_values"],
            "operating_date": s["operating_date"],
            "publish_date": row["publish"].isoformat(),
            "doc_id": row["doc_id"],
            "interval_count": s["interval_count"],
            "resource_count_min": s["resource_count_min"],
            "resource_count_max": s["resource_count_max"],
            "sha256": hashlib.sha256(blob).hexdigest(),
            "source_member": member_name(row["publish"]),
        }
        index_rows.append(rec)
        per_day.append(dict(s, publish_date=row["publish_date"], doc_id=row["doc_id"]))
        print("built %s values=%d intervals=%d zero_frac=%.4f neg=%d" % (
            rel, rec["value_count"], rec["interval_count"], s["zero_fraction"], s["negative_count"]))
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for rec in index_rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {
        "sample_count": len(index_rows),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": sorted(r["value_count"] for r in index_rows)[len(index_rows) // 2],
        "negative_values_total": sum(r["negative_count"] for r in index_rows),
        "zero_fraction_max": max(r["zero_fraction"] for r in index_rows),
        "zero_fraction_min": min(r["zero_fraction"] for r in index_rows),
        "non_rectangular_days": [p["operating_date"] for p in per_day if not p["rectangular"]],
        "dst_days": [p["operating_date"] for p in per_day if p["interval_count"] != 96],
        "days": per_day,
    }
    with open(os.path.join(flt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print("build_summary samples=%d values=%d bytes=%d negatives=%d zero_frac_range=[%.4f, %.4f] dst_days=%s" % (
        len(index_rows), total_values, total_bytes, summary["negative_values_total"],
        summary["zero_fraction_min"], summary["zero_fraction_max"], summary["dst_days"]))


def load_toml(path):
    import tomllib
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def cmd_verify(args):
    rows = read_days(args.days)
    manifest = load_toml(args.manifest)
    idx_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = [json.loads(ln) for ln in fh if ln.strip()]
    if len(index) != len(rows):
        raise FormatError("index has %d rows, days.tsv %d" % (len(index), len(rows)))
    sums_path = os.path.join(args.data_root, "downloads", DATASET_ID, "SHA256SUMS")
    recorded = {}
    if os.path.exists(sums_path):
        with open(sums_path, encoding="utf-8") as fh:
            for ln in fh:
                if ln.strip():
                    h, name = ln.split()
                    recorded[name] = h
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(out_dir) if n.endswith(".bin"))
    expected_names = []
    total_bytes = 0
    total_values = 0
    for row, rec in zip(rows, index):
        zp = zip_path(args.data_root, row)
        if os.path.getsize(zp) != row["content_size"]:
            raise FormatError("%s size changed" % zp)
        zh = hashlib.sha256(open(zp, "rb").read()).hexdigest()
        if row["sha256"] and zh != row["sha256"]:
            raise FormatError("%s sha256 mismatch vs days.tsv" % zp)
        name = os.path.basename(zp)
        if name in recorded and recorded[name] != zh:
            raise FormatError("%s sha256 mismatch vs SHA256SUMS" % zp)
        values = parse_member_plain(read_member(zp, row))
        blob = pack(values)
        path = os.path.join(args.data_root, rec["sample_path"])
        with open(path, "rb") as fh:
            got = fh.read()
        if got != blob:
            raise FormatError("%s differs from independent re-decode" % rec["sample_path"])
        stored = struct.unpack("<%dd" % (len(got) // 8), got)
        n = len(stored)
        zeros = sum(1 for v in stored if v == 0.0)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": n,
            "min": min(stored), "max": max(stored), "nan_count": 0,
            "sha256": hashlib.sha256(got).hexdigest(), "doc_id": row["doc_id"],
            "publish_date": row["publish"].isoformat(),
        }
        for k, v in checks.items():
            if rec.get(k) != v:
                raise FormatError("%s: index %s=%r, recomputed %r" % (rec["sample_path"], k, rec.get(k), v))
        if any(not math.isfinite(v) for v in stored):
            raise FormatError("%s: non-finite value" % rec["sample_path"])
        if n < MIN_VALUES or len(set(stored)) < MIN_DISTINCT or min(stored) == max(stored):
            raise FormatError("%s: degenerate sample" % rec["sample_path"])
        if zeros / n >= ZERO_FRACTION_MAX:
            raise FormatError("%s: zero fraction %.4f" % (rec["sample_path"], zeros / n))
        op = datetime.date.fromisoformat(rec["operating_date"])
        if n % expected_intervals(op) != 0 and rec.get("resource_count_min") == rec.get("resource_count_max"):
            raise FormatError("%s: rectangular day but value count not divisible by intervals" % rec["sample_path"])
        if rec["sample_path"] != sample_rel(row, op):
            raise FormatError("%s: unexpected sample path" % rec["sample_path"])
        expected_names.append(os.path.basename(rec["sample_path"]))
        total_bytes += len(got)
        total_values += n
        print("verified %s values=%d zero_frac=%.4f" % (rec["sample_path"], n, zeros / n))
    if sorted(expected_names) != on_disk:
        raise FormatError("sample directory holds unexpected files")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise FormatError("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        raise FormatError("manifest sample_count/total_size_bytes %d/%d != realized %d/%d" % (
            s["sample_count"], s["total_size_bytes"], len(index), total_bytes))
    med = sorted(r["value_count"] for r in index)[len(index) // 2]
    if total_values < 10000 or med < 1000:
        raise FormatError("below floor")
    print("verify_ok samples=%d values=%d bytes=%d median_values=%d" % (len(index), total_values, total_bytes, med))


# ---------------------------------------------------------------- self-test

def _synthetic_csv(day, intervals, resources, value_fn, header=HEADER_LINE):
    out = [header]
    for n in range(1, intervals + 1):
        minutes = n * 15
        hh, mm = divmod(minutes - 1, 60)
        if hh >= 24:
            hh, mm = 23, 59
        t = "%02d/%02d/%04d %02d:%02d:59" % (day.month, day.day, day.year, hh, mm)
        for r in resources:
            out.append('"%s","%d","%s","%s"' % (t, n, r, value_fn(n, r)))
    return ("\n".join(out) + "\n").encode("ascii")


def cmd_selftest(_args):
    assert expected_intervals(datetime.date(2024, 3, 10)) == 92
    assert expected_intervals(datetime.date(2024, 11, 3)) == 100
    assert expected_intervals(datetime.date(2025, 3, 9)) == 92
    assert expected_intervals(datetime.date(2025, 11, 2)) == 100
    assert expected_intervals(datetime.date(2026, 3, 8)) == 92
    assert expected_intervals(datetime.date(2026, 11, 1)) == 100
    assert expected_intervals(datetime.date(2026, 10, 24)) == 96
    assert member_name(datetime.date(2024, 3, 24)) == "60d_SCED_SMNE_GEN_RES-24-MAR-24.csv"
    resources = ["R%04d" % i for i in range(40)]

    def vf(n, r):
        i = int(r[1:])
        if i % 3 == 0:
            return "0"
        return "%d.%06d" % (i, (n * 7919 + i * 104729) % 1000000) + ("9999" if (n + i) % 5 == 0 else "")

    day = datetime.date(2026, 10, 24)
    pub = day + datetime.timedelta(days=60)
    good = _synthetic_csv(day, 96, resources, vf)
    p = parse_member(good, pub)
    assert p["stats"]["interval_count"] == 96 and p["stats"]["value_count"] == 96 * 40
    expect = []
    for n in range(1, 97):
        for r in resources:
            expect.append(float(vf(n, r)))
    assert pack(p["values"]) == pack(expect), "primary decode mismatch"
    assert pack(parse_member_plain(good)) == pack(expect), "plain decode mismatch"
    # zip round trip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("60d_SCED_Gen_Resource_Data-23-DEC-26.csv", "x")
        z.writestr(member_name(pub), good)
    tmp = "/tmp/autocollect_smne_selftest_%d.zip" % os.getpid()
    with open(tmp, "wb") as fh:
        fh.write(buf.getvalue())
    try:
        row = {"publish": pub}
        assert read_member(tmp, row) == good
        try:
            read_member(tmp, {"publish": pub + datetime.timedelta(days=1)})
            raise AssertionError("wrong member date accepted")
        except FormatError:
            pass
    finally:
        os.remove(tmp)
    # DST days
    fall = datetime.date(2026, 11, 1)
    parse_member(_synthetic_csv(fall, 100, resources, vf), fall + datetime.timedelta(days=60))
    spring = datetime.date(2026, 3, 8)
    parse_member(_synthetic_csv(spring, 92, resources, vf), spring + datetime.timedelta(days=60))
    rejects = {
        "header": _synthetic_csv(day, 96, resources, vf, header=HEADER_LINE.replace("Interval Value", "Value")),
        "dst_mismatch": _synthetic_csv(fall, 96, resources, vf),
        "blank": _synthetic_csv(day, 96, resources, lambda n, r: "" if (n, r) == (5, "R0001") else vf(n, r)),
        "nan": _synthetic_csv(day, 96, resources, lambda n, r: "NaN" if (n, r) == (5, "R0001") else vf(n, r)),
        "underscore": _synthetic_csv(day, 96, resources, lambda n, r: "1_0" if (n, r) == (5, "R0001") else vf(n, r)),
        "all_zero": _synthetic_csv(day, 96, resources, lambda n, r: "0"),
        "zero_heavy": _synthetic_csv(day, 96, resources, lambda n, r: vf(n, r) if int(r[1:]) < 6 else "0"),
        "gap": good.replace(b',"7","', b',"8","'),
        "dup_resource": good.replace(b'"R0002"', b'"R0001"'),
        "two_dates": good.replace(b'"10/24/2026 23:59:59"', b'"10/25/2026 23:59:59"'),
        "five_fields": good.replace(b'"R0004","', b'"R0004","x","', 1),
        "decreasing": good.replace(b'"10/24/2026 00:14:59","1","R0000"', b'"10/24/2026 00:14:59","3","R0000"', 1),
    }
    for name, blob in rejects.items():
        try:
            parse_member(blob, pub)
        except FormatError:
            continue
        raise AssertionError("reject case accepted: %s" % name)
    try:
        parse_member(good, pub + datetime.timedelta(days=30))
        raise AssertionError("bad lag accepted")
    except FormatError:
        pass
    print("selftest_ok accept=4 reject=%d" % (len(rejects) + 3))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--listing", required=True)
    p.add_argument("--count", type=int, default=64)
    sub.add_parser("selftest")
    for name in ("inspect", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--days", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    try:
        {"discover": cmd_discover, "selftest": cmd_selftest, "inspect": cmd_inspect,
         "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except FormatError as exc:
        print("FATAL: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
