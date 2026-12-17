#!/usr/bin/env python3
"""WebTRIS MIDAS 15-minute 'Avg mph' recipe helper (stdlib only).

Subcommands:
  check-one  <payload.gz> <site_id> <site_name>   validate one downloaded payload
  check-all  --data-root R --sites sites.tsv      validate every present payload, write status tsv
  build      --data-root R --sites sites.tsv      emit uint8 samples + index + build stats

Payload = raw gzip body of
  GET https://webtris.nationalhighways.co.uk/api/v1/reports/Daily?sites=<id>
      &start_date=01012024&end_date=31122024&page=1&page_size=40000
saved without --compressed (Content-Encoding: gzip kept on disk).
"""
import argparse
import datetime
import gzip
import hashlib
import json
import os
import re
import sys

DATASET_ID = "webtris_midas_motorway_15min_avg_speed_mph_u8"
SERIES_ID = "avg_speed_mph_u8"
EXPECTED_ROWS = 35040
START_DATE = "01012024"
END_DATE = "31122024"
MIN_KEPT_FRACTION = 0.95
INT_RE = re.compile(r"^[0-9]+$")


def expected_keys():
    """(Report Date, Time Interval) sequence WebTRIS returns for calendar 2024.

    Probed on 8 sites (2026-12-16): 2024-02-25 is absent for every site;
    2024-03-31 (BST starts) lacks intervals 4..7; 2024-10-27 (BST ends) repeats
    intervals 4..7 (each twice, consecutive). 363*96 + 92 + 100 = 35040.
    """
    keys = []
    d = datetime.date(2024, 1, 1)
    while d.year == 2024:
        ds = d.isoformat() + "T00:00:00"
        if d == datetime.date(2024, 2, 25):
            pass
        elif d == datetime.date(2024, 3, 31):
            keys += [(ds, i) for i in list(range(0, 4)) + list(range(8, 96))]
        elif d == datetime.date(2024, 10, 27):
            seq = [0, 1, 2, 3, 4, 4, 5, 5, 6, 6, 7, 7] + list(range(8, 96))
            keys += [(ds, i) for i in seq]
        else:
            keys += [(ds, i) for i in range(96)]
        d += datetime.timedelta(days=1)
    return keys


EXPECTED_KEYS = None


def load_payload(path):
    raw = open(path, "rb").read()
    if len(raw) == 0:
        raise ValueError("empty body")
    if raw[:2] != b"\x1f\x8b":
        raise ValueError("not gzip (magic %r)" % raw[:4])
    body = gzip.decompress(raw)
    if not body.strip():
        raise ValueError("empty JSON body")
    try:
        doc = json.loads(body)
    except json.JSONDecodeError as e:
        raise ValueError("not JSON: %s" % e)
    return raw, doc


def validate(doc, site_name):
    global EXPECTED_KEYS
    if EXPECTED_KEYS is None:
        EXPECTED_KEYS = expected_keys()
    if not isinstance(doc, dict) or "Header" not in doc or "Rows" not in doc:
        raise ValueError("missing Header/Rows")
    h = doc["Header"]
    if h.get("row_count") != EXPECTED_ROWS:
        raise ValueError("Header.row_count=%r != %d" % (h.get("row_count"), EXPECTED_ROWS))
    if h.get("start_date") != START_DATE or h.get("end_date") != END_DATE:
        raise ValueError("Header dates %r..%r" % (h.get("start_date"), h.get("end_date")))
    if h.get("links"):
        raise ValueError("unexpected pagination links %r" % h.get("links"))
    rows = doc["Rows"]
    if not isinstance(rows, list) or len(rows) != EXPECTED_ROWS:
        raise ValueError("len(Rows)=%r" % (len(rows) if isinstance(rows, list) else type(rows)))
    for i, (r, k) in enumerate(zip(rows, EXPECTED_KEYS)):
        if r.get("Site Name") != site_name:
            raise ValueError("row %d Site Name %r != %r" % (i, r.get("Site Name"), site_name))
        ti = r.get("Time Interval")
        if not isinstance(ti, str) or not INT_RE.match(ti):
            raise ValueError("row %d bad Time Interval %r" % (i, ti))
        if (r.get("Report Date"), int(ti)) != k:
            raise ValueError("row %d key %r != expected %r" % (i, (r.get("Report Date"), ti), k))
        for f in ("Avg mph", "Total Volume"):
            v = r.get(f)
            if not isinstance(v, str):
                raise ValueError("row %d field %r not a string: %r" % (i, f, v))
    return rows


def cmd_check_one(a):
    try:
        _, doc = load_payload(a.payload)
        validate(doc, a.site_name)
    except Exception as e:  # semantic rejection
        print("INVALID site=%s: %s" % (a.site_id, e))
        return 2
    print("ok site=%s" % a.site_id)
    return 0


def read_sites(path):
    sites = []
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            if not line.strip():
                continue
            rec = dict(zip(header, line.rstrip("\n").split("\t")))
            sites.append(rec)
    return sites


def payload_path(root, site_id):
    return os.path.join(root, "downloads", DATASET_ID, "site_%s_2024_daily.json.gz" % site_id)


def cmd_check_all(a):
    sites = read_sites(a.sites)
    out = os.path.join(a.data_root, "downloads", DATASET_ID, "download_status.tsv")
    ok = bad = absent = 0
    total = 0
    lines = ["site_id\tsite_name\tstatus\tbytes\tsha256\n"]
    for s in sites:
        p = payload_path(a.data_root, s["site_id"])
        if not os.path.exists(p):
            absent += 1
            lines.append("%s\t%s\tabsent\t0\t\n" % (s["site_id"], s["site_name"]))
            continue
        try:
            raw, doc = load_payload(p)
            validate(doc, s["site_name"])
        except Exception as e:
            bad += 1
            print("INVALID site=%s: %s -> deleting" % (s["site_id"], e))
            os.remove(p)
            lines.append("%s\t%s\tinvalid\t0\t\n" % (s["site_id"], s["site_name"]))
            continue
        ok += 1
        total += len(raw)
        lines.append("%s\t%s\tok\t%d\t%s\n" % (s["site_id"], s["site_name"], len(raw), hashlib.sha256(raw).hexdigest()))
    with open(out, "w") as f:
        f.writelines(lines)
    print("check-all pinned=%d ok=%d invalid=%d absent=%d ok_bytes=%d" % (len(sites), ok, bad, absent, total))
    if ok < a.min_ok_fraction * len(sites):
        print("too few valid payloads (%d < %.0f%% of %d)" % (ok, 100 * a.min_ok_fraction, len(sites)))
        return 1
    return 0


def extract(rows):
    """Return (values, blank_dropped, zero_volume_dropped, reject_reason)."""
    vals = []
    blank = zerovol = 0
    for r in rows:
        v = r["Avg mph"]
        if v == "":
            blank += 1
            continue
        if r["Total Volume"] == "0":
            # Mean speed of zero vehicles is undefined; WebTRIS writes 0 here.
            zerovol += 1
            continue
        if not INT_RE.match(v):
            return None, blank, zerovol, "non-integer Avg mph %r" % v
        iv = int(v)
        if iv > 255:
            return None, blank, zerovol, "Avg mph %d > 255" % iv
        vals.append(iv)
    return vals, blank, zerovol, None


def cmd_build(a):
    sites = read_sites(a.sites)
    root = a.data_root
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sample_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(sample_dir):
        if fn.endswith(".u8"):
            os.remove(os.path.join(sample_dir, fn))
    index_rows = []
    decisions = []
    for s in sites:
        sid, name = s["site_id"], s["site_name"]
        p = payload_path(root, sid)
        dec = {"site_id": sid, "site_name": name}
        if not os.path.exists(p):
            dec["decision"] = "skip_no_payload"
            decisions.append(dec)
            continue
        raw, doc = load_payload(p)
        rows = validate(doc, name)  # fatal if a payload became invalid
        vals, blank, zerovol, reason = extract(rows)
        dec.update(blank_dropped=blank, zero_volume_dropped=zerovol)
        if reason:
            dec["decision"] = "skip_bad_value"
            dec["reason"] = reason
            decisions.append(dec)
            continue
        frac = len(vals) / EXPECTED_ROWS
        dec["kept_values"] = len(vals)
        dec["kept_fraction"] = round(frac, 6)
        if frac < MIN_KEPT_FRACTION:
            dec["decision"] = "skip_low_coverage"
            decisions.append(dec)
            continue
        if len(set(vals)) < 10:
            dec["decision"] = "skip_degenerate"
            decisions.append(dec)
            continue
        data = bytes(vals)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, "site_%s.u8" % sid)
        with open(os.path.join(root, rel), "wb") as f:
            f.write(data)
        dec["decision"] = "kept"
        decisions.append(dec)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "site_id": sid,
            "site_name": name,
            "motorway": s["motorway"],
            "carriageway": s["carriageway"],
            "direction": s["direction"],
            "year": 2024,
            "source_row_count": EXPECTED_ROWS,
            "blank_dropped": blank,
            "zero_volume_dropped": zerovol,
            "min": min(vals),
            "max": max(vals),
            "sha256": hashlib.sha256(data).hexdigest(),
            "source_payload_sha256": hashlib.sha256(raw).hexdigest(),
        })
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    counts = {}
    for d in decisions:
        counts[d["decision"]] = counts.get(d["decision"], 0) + 1
    total = sum(r["sample_size_bytes"] for r in index_rows)
    stats = {"pinned_sites": len(sites), "decision_counts": counts,
             "sample_count": len(index_rows), "total_size_bytes": total,
             "decisions": decisions}
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print("build pinned=%d %s samples=%d bytes=%d" % (len(sites), json.dumps(counts, sort_keys=True), len(index_rows), total))
    if not index_rows:
        return 1
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-one")
    p.add_argument("payload")
    p.add_argument("site_id")
    p.add_argument("site_name")
    p = sub.add_parser("check-all")
    p.add_argument("--data-root", required=True)
    p.add_argument("--sites", required=True)
    p.add_argument("--min-ok-fraction", type=float, default=0.95)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--sites", required=True)
    a = ap.parse_args()
    return {"check-one": cmd_check_one, "check-all": cmd_check_all, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
