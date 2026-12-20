#!/usr/bin/env python3
"""WA FuelWatch monthly retail CSVs -> per-station daily ULP price histories (uint16).

Subcommands
  check-list --list JSON --sources TSV   compare the live list API JSON with the pinned
                                          sources.tsv (names, sizes, URLs); exit 1 on drift
  validate --file CSV --bytes N            semantic check of one downloaded monthly CSV
  build --data-root DIR --sources TSV      build samples, index and summaries

Pure standard library.  Prices are parsed with decimal.Decimal; the stored value is
the exact number of tenths of a cent per litre (184.9 c/L -> 1849).
"""
import argparse
import array
import csv
import datetime as dt
import hashlib
import json
import os
import re
import statistics
import struct
import sys
from collections import Counter
from decimal import Decimal, InvalidOperation

DATASET_ID = "wa_fuelwatch_station_daily_ulp_price_u16"
SERIES_ID = "station_daily_ulp_price_tenth_cent_u16"
BLOB = "https://warsydprdstafuelwatch.blob.core.windows.net/historical-reports/"
REQUIRED = ["PUBLISH_DATE", "PRODUCT_DESCRIPTION", "PRODUCT_PRICE", "ADDRESS", "LOCATION", "POSTCODE"]
OPTIONAL = ["TRADING_NAME", "BRAND_DESCRIPTION"]
PRODUCT = "ULP"
PRICE_RE = re.compile(r"^[0-9]+(\.[0-9]{1,2})?$")

# Station rules (shared verbatim with verify; see README / manifest).
MIN_HISTORY_DAYS = 365          # minimum de-duplicated reported days per station key
MAX_CONFLICT_SHARE = 0.05       # key excluded if > 5% of its days carry conflicting prices
MIN_DISTINCT = 10               # degeneracy rule
MIN_KEPT_MEDIAN = 1000          # protocol median floor, checked on the kept set (fatal)
MIN_KEPT_SAMPLES = 50
# Global sanity limits (fatal when exceeded).
MAX_MALFORMED_SHARE = 1e-4      # rows with too few fields, of all rows
MAX_OFFLATTICE_SHARE = 1e-4     # ULP prices with non-zero hundredths / unparsable, of ULP rows
MAX_CONFLICT_DAY_SHARE = 0.01   # conflicting key-days, of all key-days


def norm(s):
    return " ".join(s.split()).upper()


def station_key(address, location, postcode):
    return norm(address) + "|" + norm(location) + "|" + norm(postcode)


def key_file_stem(key):
    postcode = key.rsplit("|", 1)[1]
    pc = re.sub(r"[^0-9A-Z]", "", postcode) or "NOPC"
    return "%s_%s" % (pc, hashlib.sha1(key.encode("utf-8")).hexdigest()[:12])


def parse_date(s):
    s = s.strip()
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)
    if m:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})(?:[ T]00:00(?::00)?)?", s)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    raise ValueError("unrecognised PUBLISH_DATE %r" % s)


def parse_price_tenths(s):
    """Return tenths of a cent, or None if empty; raise ValueError if off-lattice."""
    s = s.strip()
    if s == "":
        return None
    if not PRICE_RE.match(s):
        raise ValueError("bad price %r" % s)
    try:
        p = Decimal(s)
    except InvalidOperation:
        raise ValueError("bad price %r" % s)
    t = p * 10
    if t != t.to_integral_value():
        raise ValueError("off-lattice price %r" % s)
    return int(t)


def read_header(row):
    names = [h.strip().lstrip("\ufeff").lstrip("\xef\xbb\xbf") for h in row]
    while names and names[-1] == "":
        names.pop()
    idx = {}
    for i, n in enumerate(names):
        if n in idx:
            raise ValueError("duplicate column %s" % n)
        idx[n] = i
    missing = [c for c in REQUIRED if c not in idx]
    if missing:
        raise ValueError("missing columns %s in header %r" % (missing, names))
    return names, idx


def open_csv(path):
    # latin-1 is a total byte->char mapping: deterministic keys whatever the encoding.
    return open(path, "r", encoding="latin-1", newline="")


def load_sources(path):
    rows = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            rows.append({"year": int(r["year"]), "month": int(r["month"]),
                         "file_name": r["file_name"], "bytes": int(r["bytes"])})
    return rows


# --------------------------------------------------------------------------- check-list
def cmd_check_list(a):
    with open(a.list, "rb") as f:
        raw = f.read()
    try:
        live = json.loads(raw)
    except Exception as e:
        print("FATAL: list API body is not JSON: %s" % e)
        return 1
    if not isinstance(live, list):
        print("FATAL: list API body is not a JSON list")
        return 1
    by_name = {}
    for x in live:
        by_name[x.get("fileName")] = x
    bad = 0
    srcs = load_sources(a.sources)
    for s in srcs:
        x = by_name.get(s["file_name"])
        if x is None:
            print("MISSING pinned file %s" % s["file_name"])
            bad += 1
            continue
        if int(x.get("bytes", -1)) != s["bytes"]:
            print("SIZE CHANGED %s pinned=%d live=%s" % (s["file_name"], s["bytes"], x.get("bytes")))
            bad += 1
        if x.get("url") != BLOB + s["file_name"]:
            print("URL CHANGED %s live=%s" % (s["file_name"], x.get("url")))
            bad += 1
    print("pinned=%d live_entries=%d mismatches=%d pinned_bytes=%d"
          % (len(srcs), len(live), bad, sum(s["bytes"] for s in srcs)))
    return 1 if bad else 0


# --------------------------------------------------------------------------- validate
def cmd_validate(a):
    size = os.path.getsize(a.file)
    if size != a.bytes:
        print("FAIL size %d != pinned %d" % (size, a.bytes))
        return 1
    with open(a.file, "rb") as f:
        head = f.read(512)
    if not head.lstrip(b"\xef\xbb\xbf").startswith(b"PUBLISH_DATE,"):
        print("FAIL header does not start with PUBLISH_DATE: %r" % head[:120])
        return 1
    rows = ulp = ulp_ok = malformed = 0
    dates = Counter()
    with open_csv(a.file) as f:
        r = csv.reader(f)
        try:
            names, idx = read_header(next(r))
        except ValueError as e:
            print("FAIL %s" % e)
            return 1
        need = max(idx[c] for c in REQUIRED) + 1
        ip, ipr, idate = idx["PRODUCT_DESCRIPTION"], idx["PRODUCT_PRICE"], idx["PUBLISH_DATE"]
        for row in r:
            if not row:
                continue
            rows += 1
            if len(row) < need:
                malformed += 1
                continue
            if row[ip].strip() == PRODUCT:
                ulp += 1
                try:
                    if parse_price_tenths(row[ipr]) is not None:
                        ulp_ok += 1
                    d = parse_date(row[idate])
                    dates[(d.year, d.month)] += 1
                except ValueError:
                    pass
    if rows < 10000 or ulp < 2000:
        print("FAIL too few rows rows=%d ulp=%d" % (rows, ulp))
        return 1
    if malformed > rows * 0.001 or ulp_ok < ulp * 0.99:
        print("FAIL malformed=%d rows=%d ulp=%d ulp_ok=%d" % (malformed, rows, ulp, ulp_ok))
        return 1
    if a.year and dates.most_common(1)[0][0] != (a.year, a.month):
        print("FAIL dominant month %s != file month %d-%02d" % (dates.most_common(1), a.year, a.month))
        return 1
    print("OK %s bytes=%d rows=%d ulp=%d malformed=%d" % (os.path.basename(a.file), size, rows, ulp, malformed))
    return 0


# --------------------------------------------------------------------------- build
def runs_of(ordinals):
    out = []
    start = prev = None
    n = 0
    for o in ordinals:
        if start is None:
            start, prev, n = o, o, 1
        elif o == prev + 1:
            prev, n = o, n + 1
        else:
            out.append([dt.date.fromordinal(start).isoformat(), n])
            start, prev, n = o, o, 1
    if start is not None:
        out.append([dt.date.fromordinal(start).isoformat(), n])
    return out


def cmd_build(a):
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID, "monthly")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(sample_dir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(sample_dir, fn))

    srcs = load_sources(a.sources)
    packed = {}          # key -> array('q') of ordinal*100000 + tenths
    names = {}           # key -> Counter of TRADING_NAME (last seen first)
    last_name = {}
    stats = Counter()
    products = Counter()
    header_variants = Counter()
    out_of_month = 0
    for s in srcs:
        path = os.path.join(dl, s["file_name"])
        if not os.path.isfile(path) or os.path.getsize(path) != s["bytes"]:
            raise SystemExit("FATAL: missing or wrong-size local file %s" % path)
        with open_csv(path) as f:
            r = csv.reader(f)
            hn, idx = read_header(next(r))
            header_variants[",".join(hn)] += 1
            need = max(idx[c] for c in REQUIRED) + 1
            idate, ip, ipr = idx["PUBLISH_DATE"], idx["PRODUCT_DESCRIPTION"], idx["PRODUCT_PRICE"]
            ia, il, ipc = idx["ADDRESS"], idx["LOCATION"], idx["POSTCODE"]
            itn = idx.get("TRADING_NAME")
            for row in r:
                if not row:
                    continue
                stats["rows"] += 1
                if len(row) < need:
                    stats["malformed_rows"] += 1
                    continue
                prod = row[ip].strip()
                products[prod] += 1
                if prod != PRODUCT:
                    continue
                stats["ulp_rows"] += 1
                try:
                    v = parse_price_tenths(row[ipr])
                except ValueError:
                    stats["ulp_offlattice_or_unparsable"] += 1
                    continue
                if v is None:
                    stats["ulp_empty_price"] += 1
                    continue
                if v <= 0:
                    stats["ulp_nonpositive_price"] += 1
                    continue
                if v > 65535:
                    raise SystemExit("FATAL: ULP price %r exceeds uint16 in %s" % (row[ipr], s["file_name"]))
                d = parse_date(row[idate])  # unrecognised format is fatal
                if (d.year, d.month) != (s["year"], s["month"]):
                    out_of_month += 1
                k = station_key(row[ia], row[il], row[ipc])
                arr = packed.get(k)
                if arr is None:
                    arr = packed[k] = array.array("q")
                    names[k] = Counter()
                arr.append(d.toordinal() * 100000 + v)
                if itn is not None:
                    tn = " ".join(row[itn].split())
                    names[k][tn] += 1
                    last_name[k] = tn
                stats["ulp_rows_accepted"] += 1

    if stats["malformed_rows"] > stats["rows"] * MAX_MALFORMED_SHARE:
        raise SystemExit("FATAL: malformed rows %d of %d" % (stats["malformed_rows"], stats["rows"]))
    if stats["ulp_offlattice_or_unparsable"] > stats["ulp_rows"] * MAX_OFFLATTICE_SHARE:
        raise SystemExit("FATAL: off-lattice ULP prices %d of %d" % (stats["ulp_offlattice_or_unparsable"], stats["ulp_rows"]))

    census = []
    kept = []
    total_key_days = total_conflict_days = 0
    for k in sorted(packed):
        vals = sorted(packed[k])
        days = []      # (ordinal, value)
        conflict = dup = 0
        i = 0
        n = len(vals)
        while i < n:
            o = vals[i] // 100000
            j = i
            distinct = set()
            while j < n and vals[j] // 100000 == o:
                distinct.add(vals[j] % 100000)
                j += 1
            if j - i > 1:
                dup += 1
            if len(distinct) == 1:
                days.append((o, vals[i] % 100000))
            else:
                conflict += 1
            i = j
        total_key_days += len(days) + conflict
        total_conflict_days += conflict
        values = [v for _, v in days]
        rec = {"station_key": k, "days": len(days), "conflict_days": conflict,
               "duplicate_days_collapsed": dup, "raw_rows": n,
               "distinct": len(set(values))}
        reasons = []
        if conflict > MAX_CONFLICT_SHARE * (len(days) + conflict):
            reasons.append("conflicting_same_day_prices")
        if len(days) < MIN_HISTORY_DAYS:
            reasons.append("history_below_%d_days" % MIN_HISTORY_DAYS)
        if len(set(values)) < MIN_DISTINCT:
            reasons.append("fewer_than_%d_distinct" % MIN_DISTINCT)
        rec["excluded"] = reasons
        census.append(rec)
        if not reasons:
            kept.append((k, days))
        packed[k] = None

    if total_conflict_days > total_key_days * MAX_CONFLICT_DAY_SHARE:
        raise SystemExit("FATAL: conflicting key-days %d of %d" % (total_conflict_days, total_key_days))

    # Byte-identical histories under two keys (double listing): keep the first key.
    seen = {}
    final = []
    for k, days in kept:
        payload = struct.pack("<%dH" % len(days), *[v for _, v in days])
        dig = hashlib.sha256(payload + b"|" + repr([o for o, _ in days]).encode()).hexdigest()
        if dig in seen:
            for rec in census:
                if rec["station_key"] == k:
                    rec["excluded"].append("identical_history_to:" + seen[dig])
            continue
        seen[dig] = k
        final.append((k, days, payload))

    lengths = [len(d) for _, d, _ in final]
    all_lengths = [r["days"] for r in census]
    if len(final) < MIN_KEPT_SAMPLES:
        raise SystemExit("FATAL: only %d kept stations" % len(final))
    med = statistics.median(lengths)
    if med < MIN_KEPT_MEDIAN:
        raise SystemExit("FATAL: kept median history %.1f < %d" % (med, MIN_KEPT_MEDIAN))

    index_rows = []
    with open(os.path.join(filt_dir, "date_runs.jsonl"), "w") as fr:
        for k, days, payload in final:
            stem = key_file_stem(k)
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, stem + ".bin")
            with open(os.path.join(root, rel), "wb") as fo:
                fo.write(payload)
            values = [v for _, v in days]
            ords = [o for o, _ in days]
            runs = runs_of(ords)
            fr.write(json.dumps({"sample_path": rel, "station_key": k, "runs": runs}) + "\n")
            nm = names[k]
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(payload),
                "value_count": len(values),
                "unit": "tenth of an Australian cent per litre",
                "station_key": k,
                "trading_name_latest": last_name.get(k, ""),
                "trading_name_count": len(nm),
                "first_date": dt.date.fromordinal(ords[0]).isoformat(),
                "last_date": dt.date.fromordinal(ords[-1]).isoformat(),
                "span_days": ords[-1] - ords[0] + 1,
                "gap_runs": len(runs) - 1,
                "min": min(values), "max": max(values), "distinct": len(set(values)),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "station_census.jsonl"), "w") as f:
        for rec in census:
            f.write(json.dumps(rec, sort_keys=True) + "\n")
    excl = Counter()
    for rec in census:
        for rr in rec["excluded"]:
            excl[rr.split(":")[0]] += 1
    summary = {
        "files": len(srcs), "stats": dict(stats), "products": dict(products.most_common()),
        "header_variants": dict(header_variants), "ulp_rows_out_of_file_month": out_of_month,
        "station_keys": len(census), "census_median_days_all_keys": statistics.median(all_lengths),
        "census_mean_days_all_keys": sum(all_lengths) / len(all_lengths),
        "keys_ge_1000_days": sum(1 for x in all_lengths if x >= 1000),
        "total_key_days": total_key_days, "conflict_key_days": total_conflict_days,
        "exclusions": dict(excl), "kept_samples": len(final),
        "kept_values": sum(lengths), "kept_bytes": 2 * sum(lengths),
        "kept_median_days": med, "kept_min_days": min(lengths), "kept_max_days": max(lengths),
        "rules": {"MIN_HISTORY_DAYS": MIN_HISTORY_DAYS, "MAX_CONFLICT_SHARE": MAX_CONFLICT_SHARE,
                  "MIN_DISTINCT": MIN_DISTINCT},
    }
    with open(os.path.join(filt_dir, "build_summary.json"), "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in summary.items() if k not in ("products", "header_variants")}, sort_keys=True))
    print("products:", dict(products.most_common()))
    print("header variants:", dict(header_variants))
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-list")
    p.add_argument("--list", required=True)
    p.add_argument("--sources", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--bytes", type=int, required=True)
    p.add_argument("--year", type=int, default=0)
    p.add_argument("--month", type=int, default=0)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--sources", required=True)
    a = ap.parse_args()
    return {"check-list": cmd_check_list, "validate": cmd_validate, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
