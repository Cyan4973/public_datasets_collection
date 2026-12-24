#!/usr/bin/env python3
"""Helpers for fra_form57_grade_crossing_collision_speed_mph_u8.

Pure standard library. Subcommands:
  check-view      validate the Socrata view metadata (id, license, publisher, column types)
  parse-count     print n from a SODA count(*) JSON result
  parse-groups    validate the per-year group table, write year_groups.tsv, print kept "year n"
  validate-year   validate one per-year CSV result, print "rows e_nonnull vehicle_nonnull"
  year-meta       write <year>.meta.json for a validated year CSV
  snapshot        write snapshot.tsv / snapshot.json and report drift vs authoring counts
  build           build samples + index from local CSVs (csv module)
  verify          independently re-derive samples with a hand-written parser and check everything
"""
import argparse
import array
import collections
import csv
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "fra_form57_grade_crossing_collision_speed_mph_u8"
VIEW_ID = "7wn6-i5b9"
FIRST_YEAR = 1975
LAST_YEAR = 2025
FIELDS = ["year", "date", "reportkey", "railroadcode", "incidentnumber", "hour", "minute",
          "gradecrossingid", "trainspeed", "estimatedrecordedspeedcode", "estimatedvehiclespeed"]
HEADER = ",".join('"%s"' % f for f in FIELDS)
I_YEAR, I_DATE, I_KEY = 0, 1, 2
I_TS, I_CODE, I_VS = 8, 9, 10
EXPECTED_TYPES = {
    "year": "text", "date": "calendar_date", "reportkey": "text",
    "trainspeed": "number", "estimatedrecordedspeedcode": "text", "estimatedvehiclespeed": "number",
}
NUM_RE = re.compile(r"^([0-9]+)(?:\.([0-9]+))?$")
MIN_VALUES = 1000
MAX_TOP_SHARE = 0.80
MIN_DISTINCT = 10
SERIES = {
    "train_speed_estimated_mph_u8": "trainspeed where estimatedrecordedspeedcode = 'E'",
    "vehicle_speed_estimated_mph_u8": "estimatedvehiclespeed",
}


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- download helpers

def cmd_check_view(a):
    v = json.loads(Path(a.file).read_text(encoding="utf-8"))
    if v.get("id") != VIEW_ID:
        die("view id %r != %s" % (v.get("id"), VIEW_ID))
    if v.get("licenseId") != "PUBLIC_DOMAIN":
        die("licenseId changed: %r (expected PUBLIC_DOMAIN)" % v.get("licenseId"))
    cc = (v.get("metadata") or {}).get("custom_fields", {}).get("Common Core 3", {})
    if cc.get("Publisher") != "Federal Railroad Administration" or cc.get("Rights") != "public":
        die("Common Core publisher/rights changed: %r" % cc)
    types = {c.get("fieldName"): c.get("dataTypeName") for c in v.get("columns", [])}
    for f, t in EXPECTED_TYPES.items():
        if types.get(f) != t:
            die("column %s type %r != %r" % (f, types.get(f), t))
    for f in FIELDS:
        if f not in types:
            die("column %s missing from view" % f)
    print(v.get("rowsUpdatedAt"))


def cmd_parse_count(a):
    d = json.loads(Path(a.file).read_text(encoding="utf-8"))
    if not isinstance(d, list) or len(d) != 1 or not re.fullmatch(r"[0-9]+", str(d[0].get("n", ""))):
        die("bad count result in %s: %r" % (a.file, d))
    print(int(d[0]["n"]))


def cmd_parse_groups(a):
    d = json.loads(Path(a.file).read_text(encoding="utf-8"))
    total = int(a.total)
    if not isinstance(d, list) or not d:
        die("bad group result %s" % a.file)
    groups = {}
    for r in d:
        y = r.get("y")
        n = str(r.get("n", ""))
        if y is None or not re.fullmatch(r"[0-9]+", n):
            die("bad group row %r (null or malformed year group)" % r)
        groups[y] = int(n)
    if sum(groups.values()) != total:
        die("group sum %d != count(*) %d" % (sum(groups.values()), total))
    kept = {str(y): groups.get(str(y)) for y in range(FIRST_YEAR, LAST_YEAR + 1)}
    missing = [y for y, n in kept.items() if not n]
    if missing:
        die("years without rows: %s" % missing)
    excluded = {y: n for y, n in groups.items() if y not in kept}
    lines = ["# year\trows\tstatus", "# count(*) total = %d" % total]
    for y in sorted(groups, key=lambda s: (len(s), s)):
        lines.append("%s\t%d\t%s" % (y, groups[y], "kept" if y in kept else "excluded"))
    Path(a.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    for y, n in excluded.items():
        print("excluded group year=%s rows=%d" % (y, n), file=sys.stderr)
    for y in sorted(kept, key=int):
        print(y, kept[y])


def parse_csv_text(text):
    """Hand-written parser for Socrata CSV (quoted values, empty unquoted nulls).

    Independent of the csv module; used by validate-year and verify."""
    rows = []
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    field_re = re.compile(r'"((?:[^"]|"")*)"|([^,"]*)')
    for ln, line in enumerate(lines, 1):
        if line.endswith("\r"):
            line = line[:-1]
        out = []
        pos = 0
        while True:
            m = field_re.match(line, pos)
            if m is None:
                die("csv parse error line %d: %r" % (ln, line[:120]))
            if m.group(1) is not None:
                out.append(m.group(1).replace('""', '"'))
            else:
                out.append(m.group(2))
            pos = m.end()
            if pos == len(line):
                break
            if line[pos] != ",":
                die("csv parse error line %d col %d: %r" % (ln, pos, line[:120]))
            pos += 1
            if pos == len(line):
                out.append("")
                break
        rows.append((line, out))
    return rows


def cmd_validate_year(a):
    raw = Path(a.file).read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        die("%s is not UTF-8" % a.file)
    rows = parse_csv_text(text)
    if not rows or rows[0][0] != HEADER:
        die("%s: unexpected header %r" % (a.file, rows[0][0][:300] if rows else None))
    body = rows[1:]
    if len(body) >= int(a.limit):
        die("%s: %d rows >= limit %s (year would need paging)" % (a.file, len(body), a.limit))
    n_e = n_v = 0
    for i, (_, r) in enumerate(body, 2):
        if len(r) != len(FIELDS):
            die("%s line %d: %d fields" % (a.file, i, len(r)))
        if r[I_YEAR] != a.year:
            die("%s line %d: year %r != %s" % (a.file, i, r[I_YEAR], a.year))
        if not r[I_KEY]:
            die("%s line %d: empty reportkey" % (a.file, i))
        if r[I_DATE] and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T00:00:00\.000", r[I_DATE]):
            die("%s line %d: bad date %r" % (a.file, i, r[I_DATE]))
        for k in (I_TS, I_VS):
            if r[k] and not NUM_RE.match(r[k]):
                die("%s line %d: malformed number %r in %s" % (a.file, i, r[k], FIELDS[k]))
        if r[I_CODE] not in ("E", "R", ""):
            die("%s line %d: unexpected estimatedrecordedspeedcode %r" % (a.file, i, r[I_CODE]))
        if r[I_CODE] == "E" and r[I_TS]:
            n_e += 1
        if r[I_VS]:
            n_v += 1
    print(len(body), n_e, n_v)


def cmd_year_meta(a):
    p = Path(a.file)
    meta = {
        "year": int(a.year), "file": p.name, "size_bytes": p.stat().st_size, "sha256": sha256_file(p),
        "rows": int(a.rows), "train_e_nonnull": int(a.n_e), "vehicle_nonnull": int(a.n_v),
        "server_count_before": int(a.count_before), "server_count_after": int(a.count_after),
        "rows_updated_at": a.rua, "fetched_utc": a.fetched_utc,
    }
    Path(a.out).write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    print(meta["sha256"])


def load_authoring_counts():
    out = {}
    path = Path(__file__).with_name("authoring_counts.tsv")
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#") or line.startswith("year"):
            continue
        y, n, ne, nv = line.split("\t")
        out[int(y)] = (int(n), int(ne), int(nv))
    return out


def cmd_snapshot(a):
    d = Path(a.downloads)
    auth = load_authoring_counts()
    lines = ["year\trows\ttrain_e_nonnull\tvehicle_nonnull\tsize_bytes\tsha256\tfetched_utc\trows_updated_at"]
    combined = hashlib.sha256()
    tot = collections.Counter()
    drift = []
    for y in range(FIRST_YEAR, LAST_YEAR + 1):
        m = json.loads((d / "years" / ("%d.meta.json" % y)).read_text(encoding="utf-8"))
        if sha256_file(d / "years" / m["file"]) != m["sha256"]:
            die("year %d CSV changed after fetch" % y)
        lines.append("%d\t%d\t%d\t%d\t%d\t%s\t%s\t%s" % (y, m["rows"], m["train_e_nonnull"], m["vehicle_nonnull"],
                                                     m["size_bytes"], m["sha256"], m["fetched_utc"], m["rows_updated_at"]))
        combined.update(("%d %s\n" % (y, m["sha256"])).encode())
        tot["rows"] += m["rows"]; tot["e"] += m["train_e_nonnull"]; tot["v"] += m["vehicle_nonnull"]; tot["bytes"] += m["size_bytes"]
        got = (m["rows"], m["train_e_nonnull"], m["vehicle_nonnull"])
        if auth.get(y) != got:
            drift.append("year %d: authoring %s now %s" % (y, auth.get(y), got))
    (d / "snapshot.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    snap = {"view": VIEW_ID, "years": [FIRST_YEAR, LAST_YEAR], "rows_updated_at_start": a.rua_start,
            "rows_updated_at_end": a.rua_end, "count_all_years": int(a.total), "rows_kept_years": tot["rows"],
            "train_e_nonnull": tot["e"], "vehicle_nonnull": tot["v"], "csv_bytes": tot["bytes"],
            "combined_sha256": combined.hexdigest(), "drift_vs_authoring": drift}
    (d / "snapshot.json").write_text(json.dumps(snap, indent=1) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(json.dumps({k: v for k, v in snap.items() if k != "drift_vs_authoring"}))
    if drift:
        print("NOTE: %d years differ from the authoring-time counts (FRA revises rows; recorded, not fatal):" % len(drift))
        for x in drift:
            print("  " + x)
    else:
        print("per-year counts identical to the authoring-time snapshot")


# ---------------------------------------------------------------- shared policy

def classify(raw):
    """Return (kind, value): kind in kept/nonint/over_u8. raw is a non-empty NUM_RE string."""
    m = NUM_RE.match(raw)
    if m is None:
        die("malformed number %r" % raw)
    ip, fp = m.group(1), m.group(2)
    if fp is not None and fp.strip("0"):
        return "nonint", None
    v = int(ip)
    if v > 255:
        return "over_u8", None
    return "kept", v


def derive(rows):
    """rows: list of 11-field lists for one year. Applies the documented policy.

    Returns dict series_id -> {values, stats...} plus dedupe info."""
    rows = sorted((tuple(r) for r in rows), key=lambda r: r[1:])
    dedup = []
    dup_keys = []
    for r in rows:
        if dedup and dedup[-1] == r:
            dup_keys.append(r[I_KEY])
            continue
        dedup.append(r)
    out = {"source_rows": len(rows), "exact_duplicate_rows_dropped": dup_keys, "series": {}}
    for sid in SERIES:
        vals, nonint, over, nulls, eligible = [], [], [], 0, 0
        for r in dedup:
            if sid.startswith("train"):
                if r[I_CODE] != "E":
                    continue
                raw = r[I_TS]
            else:
                raw = r[I_VS]
            eligible += 1
            if raw == "":
                nulls += 1
                continue
            kind, v = classify(raw)
            if kind == "kept":
                vals.append(v)
            elif kind == "nonint":
                nonint.append({"reportkey": r[I_KEY], "raw": raw})
            else:
                over.append({"reportkey": r[I_KEY], "raw": raw})
        out["series"][sid] = {"values": vals, "eligible_rows": eligible, "null_skipped": nulls,
                              "nonint_dropped": nonint, "over_u8_dropped": over}
    return out


def stats_of(values):
    c = collections.Counter(values)
    top, topn = c.most_common(1)[0]
    return {"min": min(values), "max": max(values), "distinct": len(c), "zero_count": c.get(0, 0),
            "top_value": top, "top_share": round(topn / len(values), 6),
            "mult5_share": round(sum(n for v, n in c.items() if v % 5 == 0) / len(values), 6)}


def check_sample(sid, year, values):
    if len(values) < MIN_VALUES:
        die("%s %d: %d values < %d" % (sid, year, len(values), MIN_VALUES))
    s = stats_of(values)
    if s["distinct"] < MIN_DISTINCT or s["top_share"] >= MAX_TOP_SHARE or s["min"] == s["max"]:
        die("%s %d degenerate: %s" % (sid, year, s))
    return s


# ---------------------------------------------------------------- build

def cmd_build(a):
    d = Path(a.downloads)
    root = Path(a.data_root)
    samples = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filt = root / "filtered" / DATASET_ID
    for p in (samples, index_dir, filt):
        p.mkdir(parents=True, exist_ok=True)
    for sid in SERIES:
        sd = samples / sid
        sd.mkdir(parents=True, exist_ok=True)
        for old in sd.glob("*.bin"):
            old.unlink()
    index_rows = []
    totals = collections.Counter()
    for y in range(FIRST_YEAR, LAST_YEAR + 1):
        meta = json.loads((d / "years" / ("%d.meta.json" % y)).read_text(encoding="utf-8"))
        csv_path = d / "years" / meta["file"]
        if sha256_file(csv_path) != meta["sha256"]:
            die("year %d CSV sha256 differs from download record" % y)
        with open(csv_path, newline="", encoding="utf-8") as fh:
            rd = csv.reader(fh)
            header = next(rd)
            if header != FIELDS:
                die("year %d header %r" % (y, header))
            rows = [r for r in rd]
        if len(rows) != meta["rows"]:
            die("year %d: %d rows != recorded %d" % (y, len(rows), meta["rows"]))
        res = derive(rows)
        totals["dups"] += len(res["exact_duplicate_rows_dropped"])
        for sid, s in res["series"].items():
            vals = s["values"]
            st = check_sample(sid, y, vals)
            arr = array.array("B", vals)
            rel = "samples/%s/%s/%d.bin" % (DATASET_ID, sid, y)
            data = arr.tobytes()
            (root / rel).write_bytes(data)
            totals[sid + "_values"] += len(vals)
            totals[sid + "_nonint"] += len(s["nonint_dropped"])
            totals[sid + "_over"] += len(s["over_u8_dropped"])
            totals[sid + "_null"] += s["null_skipped"]
            row = {
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(vals),
                "report_year": y, "source_field": SERIES[sid], "unit": "mph",
                "source_csv": "downloads/%s/years/%s" % (DATASET_ID, meta["file"]),
                "source_csv_sha256": meta["sha256"], "source_rows": res["source_rows"],
                "exact_duplicate_rows_dropped": res["exact_duplicate_rows_dropped"],
                "eligible_rows": s["eligible_rows"], "null_skipped": s["null_skipped"],
                "nonint_dropped": s["nonint_dropped"], "over_u8_dropped": s["over_u8_dropped"],
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            row.update(st)
            index_rows.append(row)
            print("%s %d values=%d nulls=%d nonint=%d over255=%d top=%d(%.3f) zero=%d distinct=%d mult5=%.3f" % (
                sid, y, len(vals), s["null_skipped"], len(s["nonint_dropped"]), len(s["over_u8_dropped"]),
                st["top_value"], st["top_share"], st["zero_count"], st["distinct"], st["mult5_share"]))
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {"years": [FIRST_YEAR, LAST_YEAR], "exact_duplicate_rows_dropped": totals["dups"]}
    for sid in SERIES:
        rs = [r for r in index_rows if r["series_id"] == sid]
        summary[sid] = {"samples": len(rs), "values": totals[sid + "_values"],
                        "bytes": sum(r["sample_size_bytes"] for r in rs),
                        "null_skipped": totals[sid + "_null"], "nonint_dropped": totals[sid + "_nonint"],
                        "over_u8_dropped": totals[sid + "_over"],
                        "median_values": sorted(r["value_count"] for r in rs)[len(rs) // 2]}
    (filt / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))


# ---------------------------------------------------------------- verify

def cmd_verify(a):
    d = Path(a.downloads)
    root = Path(a.data_root)
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        die("manifest dataset_id")
    snap_lines = (d / "snapshot.tsv").read_text(encoding="utf-8").splitlines()[1:]
    snap = {int(l.split("\t")[0]): l.split("\t") for l in snap_lines}
    if sorted(snap) != list(range(FIRST_YEAR, LAST_YEAR + 1)):
        die("snapshot.tsv years %s" % sorted(snap))
    index = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_key = {(r["series_id"], r["report_year"]): r for r in index}
    if len(by_key) != len(index) or len(index) != len(SERIES) * (LAST_YEAR - FIRST_YEAR + 1):
        die("index has %d rows (%d unique)" % (len(index), len(by_key)))
    per_series = collections.defaultdict(lambda: [0, 0])
    for y in range(FIRST_YEAR, LAST_YEAR + 1):
        s = snap[y]
        csv_path = d / "years" / ("%d.csv" % y)
        if sha256_file(csv_path) != s[5]:
            die("year %d CSV sha256 != snapshot.tsv" % y)
        text = csv_path.read_bytes().decode("utf-8")
        parsed = parse_csv_text(text)
        if parsed[0][0] != HEADER:
            die("year %d header" % y)
        rows = [r for _, r in parsed[1:]]
        if len(rows) != int(s[1]):
            die("year %d rows %d != snapshot %s" % (y, len(rows), s[1]))
        for r in rows:
            if len(r) != len(FIELDS) or r[I_YEAR] != str(y):
                die("year %d bad row %r" % (y, r[:3]))
        # Independent re-derivation: dedupe by a set of full-row tuples, order by (date, reportkey, rest).
        seen = set()
        uniq = []
        dup_keys = []
        for r in sorted(rows, key=lambda r: tuple(r[1:])):
            t = tuple(r)
            if t in seen:
                dup_keys.append(r[I_KEY])
                continue
            seen.add(t)
            uniq.append(r)
        for sid in SERIES:
            want = bytearray()
            nonint = over = nulls = 0
            for r in uniq:
                if sid.startswith("train") and r[I_CODE] != "E":
                    continue
                raw = r[I_TS] if sid.startswith("train") else r[I_VS]
                if not raw:
                    nulls += 1
                    continue
                if "." in raw:
                    whole, frac = raw.split(".", 1)
                    if not (whole.isdigit() and frac.isdigit()):
                        die("malformed %r" % raw)
                    if int(frac) != 0:
                        nonint += 1
                        continue
                else:
                    whole = raw
                    if not whole.isdigit():
                        die("malformed %r" % raw)
                v = int(whole)
                if v > 255:
                    over += 1
                    continue
                want.append(v)
            row = by_key.get((sid, y))
            if row is None:
                die("index missing %s %d" % (sid, y))
            sp = root / row["sample_path"]
            got = sp.read_bytes()
            if got != bytes(want):
                die("%s %d: sample bytes differ from independent re-derivation (%d vs %d)" % (sid, y, len(got), len(want)))
            if (row["value_count"] != len(got) or row["sample_size_bytes"] != len(got)
                    or row["sha256"] != hashlib.sha256(got).hexdigest()
                    or row["null_skipped"] != nulls or len(row["nonint_dropped"]) != nonint
                    or len(row["over_u8_dropped"]) != over
                    or sorted(row["exact_duplicate_rows_dropped"]) != sorted(dup_keys)
                    or row["source_csv_sha256"] != s[5]):
                die("%s %d: index row disagrees with re-derivation" % (sid, y))
            for k in ("numeric_kind", "bit_width", "endianness", "element_size_bytes"):
                if row[k] != {"numeric_kind": "uint", "bit_width": 8, "endianness": "little", "element_size_bytes": 1}[k]:
                    die("index %s" % k)
            vals = list(got)
            st = check_sample(sid, y, vals)
            for k, v in st.items():
                if row.get(k) != v:
                    die("%s %d: index %s=%r recomputed %r" % (sid, y, k, row.get(k), v))
            per_series[sid][0] += 1
            per_series[sid][1] += len(got)
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    for sid in SERIES:
        ms = mseries.get(sid)
        if ms is None:
            die("manifest lacks series %s" % sid)
        if ms.get("sample_count") != per_series[sid][0] or ms.get("total_size_bytes") != per_series[sid][1]:
            die("manifest %s sample_count/total_size_bytes %s/%s != realized %d/%d" % (
                sid, ms.get("sample_count"), ms.get("total_size_bytes"), per_series[sid][0], per_series[sid][1]))
    # Cross-series guard: the two series must not be byte-identical in any year.
    for y in range(FIRST_YEAR, LAST_YEAR + 1):
        if by_key[("train_speed_estimated_mph_u8", y)]["sha256"] == by_key[("vehicle_speed_estimated_mph_u8", y)]["sha256"]:
            die("year %d: train and vehicle samples identical" % y)
    for sid, (n, b) in per_series.items():
        print("verified %s: %d samples, %d values/bytes" % (sid, n, b))
    print("verify OK")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("check-view"); p.add_argument("--file", required=True)
    p = sp.add_parser("parse-count"); p.add_argument("--file", required=True)
    p = sp.add_parser("parse-groups"); p.add_argument("--file", required=True); p.add_argument("--total", required=True); p.add_argument("--out", required=True)
    p = sp.add_parser("validate-year"); p.add_argument("--file", required=True); p.add_argument("--year", required=True); p.add_argument("--limit", required=True)
    p = sp.add_parser("year-meta")
    for k in ("file", "year", "rows", "n-e", "n-v", "count-before", "count-after", "rua", "fetched-utc", "out"):
        p.add_argument("--" + k, required=True)
    p = sp.add_parser("snapshot")
    for k in ("downloads", "rua-start", "rua-end", "total"):
        p.add_argument("--" + k, required=True)
    p = sp.add_parser("build"); p.add_argument("--downloads", required=True); p.add_argument("--data-root", required=True)
    p = sp.add_parser("verify"); p.add_argument("--downloads", required=True); p.add_argument("--data-root", required=True); p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"check-view": cmd_check_view, "parse-count": cmd_parse_count, "parse-groups": cmd_parse_groups,
     "validate-year": cmd_validate_year, "year-meta": cmd_year_meta, "snapshot": cmd_snapshot,
     "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
