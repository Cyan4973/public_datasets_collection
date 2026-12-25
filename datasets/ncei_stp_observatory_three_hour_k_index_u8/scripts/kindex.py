#!/usr/bin/env python3
"""Parse the NGDC/NCEI observatory K-index files and emit uint8 K samples.

Two source layouts exist in the K_INDICES directory (indices.doc:
"OBS YYMMDD K1 K2 K3 K4 K5 K6 K7 K8 SUM AK"):

spaced (19 long-span files), fixed 34-character lines, 0-based columns:
    0-2   OBS code         3      blank
    4-9   YYMMDD (month/day may be space padded, e.g. "57 1 1")
    10-11 blank
    12,14,16,...,26  K1..K8, one digit each, separated by blanks at 13..25
    27    blank        28-29 SUM      30-33 AK
  A day with no K at all may be cut to a 10-character line ("KAK 570101").

packed (Nagycenk.94..98), fixed 20-character lines:
    0-5 YYMMDD   6-7 blank   8-15 K1..K8 (eight digits)   16-17 blank   18-19 SUM

Rules (spaced), applied per line in stored order:
  * a trailing '\r' is removed; empty lines are skipped (counted);
  * characters beyond column 34 must be blanks and are cut (one line in
    portmoresby has 22 trailing blanks); after that the length must be 10 or
    34, anything else is fatal;
  * OBS (cols 0-2) not in the pinned code set -> dropped (obs_mismatch);
  * a line whose full 34-char text equals an earlier line in the same file
    -> dropped (duplicate_line; mawson repeats the whole 1975 block);
  * any non-blank separator column (3, 10, 11, 13, 15, ..., 25, 27)
    -> dropped (malformed; e.g. "KAK 700328  2 211 5 2 4 2 2 30****");
  * all 8 K slots digits -> kept; all blank (or 10-char line) -> blank_day;
    otherwise -> partial_day (dropped whole).
  The date label is not used for selection (it carries keying typos such as
  out-of-order or impossible labels); label irregularities are only counted.
  SUM and AK are never emitted; SUM disagreement with the K sum is counted.

Rules (packed): every line must match the layout exactly (any deviation is
fatal), the file must start at YY0101, end at YY1231 and hold exactly one line
per day of that year. One label typo exists (Nagycenk.94 '940929' in place of
940919); label irregularities are counted, not fatal.

Output: samples/<id>/k_index_u8/<sample_name>.bin, the K digits of every kept
day (K1..K8), one uint8 per value, stored order.
"""
import argparse
import datetime
import hashlib
import json
import math
import os
import sys

DATASET_ID = "ncei_stp_observatory_three_hour_k_index_u8"
SERIES_ID = "k_index_u8"
K_COLS = [12 + 2 * i for i in range(8)]
SEP_COLS = [3, 10, 11] + [13 + 2 * i for i in range(7)] + [27]


def read_pins(path):
    rows = []
    with open(path, encoding="ascii") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def label_date(label):
    """Parse a YYMMDD label that may be space padded; None if impossible."""
    try:
        yy, mm, dd = int(label[0:2]), int(label[2:4]), int(label[4:6])
        return datetime.date(1900 + yy, mm, dd)
    except ValueError:
        return None


def parse_spaced(text, codes):
    stats = {k: 0 for k in ("lines", "empty_lines", "trailing_blank_trimmed",
                            "obs_mismatch", "duplicate_line", "malformed",
                            "blank_day", "partial_day", "kept_days",
                            "sum_mismatch", "date_label_unparseable",
                            "date_label_not_successor")}
    values = []
    seen = set()
    prev = None
    first_label = last_label = None
    lines = text.split("\n")
    for raw in lines:
        line = raw[:-1] if raw.endswith("\r") else raw
        if line == "":
            stats["empty_lines"] += 1
            continue
        stats["lines"] += 1
        if len(line) > 34:
            if line[34:].strip():
                raise SystemExit(f"FATAL: non-blank text beyond column 34: {line!r}")
            line = line[:34]
            stats["trailing_blank_trimmed"] += 1
        if len(line) not in (10, 34):
            raise SystemExit(f"FATAL: unexpected line length {len(line)}: {line!r}")
        if line[0:3] not in codes:
            stats["obs_mismatch"] += 1
            continue
        if line in seen:
            stats["duplicate_line"] += 1
            continue
        seen.add(line)
        label = line[4:10]
        d = label_date(label)
        if d is None:
            stats["date_label_unparseable"] += 1
        else:
            if prev is not None and d != prev + datetime.timedelta(days=1):
                stats["date_label_not_successor"] += 1
            prev = d
        if len(line) == 10:
            stats["blank_day"] += 1
            continue
        if any(line[c] != " " for c in SEP_COLS):
            stats["malformed"] += 1
            continue
        slots = [line[c] for c in K_COLS]
        ndig = sum(1 for s in slots if s in "0123456789")
        nblank = sum(1 for s in slots if s == " ")
        if ndig + nblank != 8:
            stats["malformed"] += 1
            continue
        if ndig == 0:
            stats["blank_day"] += 1
            continue
        if ndig != 8:
            stats["partial_day"] += 1
            continue
        ks = [ord(s) - 48 for s in slots]
        tok = line[28:30].strip()
        if not tok.isdigit() or int(tok) != sum(ks):
            stats["sum_mismatch"] += 1
        values.extend(ks)
        stats["kept_days"] += 1
        if first_label is None:
            first_label = label
        last_label = label
    return values, stats, first_label, last_label


def parse_packed(text):
    stats = {"lines": 0, "empty_lines": 0, "kept_days": 0, "sum_mismatch": 0,
             "date_label_not_successor": 0}
    values = []
    prev = None
    first_label = last_label = None
    for raw in text.split("\n"):
        line = raw[:-1] if raw.endswith("\r") else raw
        if line == "":
            stats["empty_lines"] += 1
            continue
        stats["lines"] += 1
        if (len(line) != 20 or not line[0:6].isdigit() or line[6:8] != "  "
                or not line[8:16].isdigit() or line[16:18] != "  "
                or not line[18:20].strip().isdigit()):
            raise SystemExit(f"FATAL: packed line does not match layout: {line!r}")
        d = label_date(line[0:6])
        if d is None:
            raise SystemExit(f"FATAL: packed date label unparseable: {line!r}")
        if prev is not None and d != prev + datetime.timedelta(days=1):
            stats["date_label_not_successor"] += 1
        prev = d
        ks = [ord(c) - 48 for c in line[8:16]]
        if int(line[18:20]) != sum(ks):
            stats["sum_mismatch"] += 1
        values.extend(ks)
        stats["kept_days"] += 1
        if first_label is None:
            first_label = line[0:6]
        last_label = line[0:6]
    if first_label is None:
        raise SystemExit("FATAL: empty packed file")
    year = label_date(first_label).year
    ndays = (datetime.date(year + 1, 1, 1) - datetime.date(year, 1, 1)).days
    if (label_date(first_label) != datetime.date(year, 1, 1)
            or label_date(last_label) != datetime.date(year, 12, 31)
            or stats["kept_days"] != ndays):
        raise SystemExit("FATAL: packed file is not one line per day of a calendar year")
    return values, stats, first_label, last_label


def entropy(hist, n):
    return -sum(c / n * math.log2(c / n) for c in hist if c)


def build(args):
    pins = read_pins(args.pins)
    data_dir = args.data_dir
    out_dir = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_dir, "index", DATASET_ID)
    flt_dir = os.path.join(data_dir, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    records = []
    totals = {"samples": 0, "values": 0, "bytes": 0}
    for pin in pins:
        path = os.path.join(args.downloads, pin["filename"])
        blob = open(path, "rb").read()
        if len(blob) != int(pin["size_bytes"]) or hashlib.sha256(blob).hexdigest() != pin["sha256"]:
            raise SystemExit(f"FATAL: {pin['filename']} does not match pinned size/sha256")
        text = blob.decode("ascii")
        if pin["format"] == "spaced":
            values, stats, first, last = parse_spaced(text, set(pin["obs_codes"].split(",")))
        elif pin["format"] == "packed":
            values, stats, first, last = parse_packed(text)
        else:
            raise SystemExit(f"FATAL: unknown format {pin['format']}")
        if not values:
            raise SystemExit(f"FATAL: {pin['filename']} has no kept days")
        if max(values) > 9 or min(values) < 0:
            raise SystemExit(f"FATAL: K value outside 0..9 in {pin['filename']}")
        hist = [0] * 10
        for v in values:
            hist[v] += 1
        if sum(1 for c in hist if c) < 3:
            raise SystemExit(f"FATAL: degenerate series in {pin['filename']}")
        payload = bytes(values)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, pin["sample_name"] + ".bin")
        with open(os.path.join(data_dir, rel), "wb") as fh:
            fh.write(payload)
        n = len(values)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": pin["sample_name"],
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "role": "primary",
            "source_file": pin["filename"],
            "source_sha256": pin["sha256"],
            "source_format": pin["format"],
            "observatory": pin["observatory"],
            "obs_codes": pin["obs_codes"],
            "first_kept_label": first,
            "last_kept_label": last,
            "kept_days": stats["kept_days"],
            "drop_counts": {k: v for k, v in stats.items()
                            if k in ("obs_mismatch", "duplicate_line", "malformed",
                                     "blank_day", "partial_day")},
            "info_counts": {k: v for k, v in stats.items()
                            if k not in ("obs_mismatch", "duplicate_line", "malformed",
                                         "blank_day", "partial_day", "kept_days")},
            "min": min(values),
            "max": max(values),
            "histogram_0_9": hist,
            "h0_entropy_bits": round(entropy(hist, n), 4),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        records.append(rec)
        totals["samples"] += 1
        totals["values"] += n
        totals["bytes"] += n
        print(f"{pin['sample_name']}: days={stats['kept_days']} values={n} "
              f"drops={rec['drop_counts']} H0={rec['h0_entropy_bits']} hist={hist}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    agg = [0] * 10
    for rec in records:
        for i, c in enumerate(rec["histogram_0_9"]):
            agg[i] += c
    drops = {}
    for rec in records:
        for k, v in rec["drop_counts"].items():
            drops[k] = drops.get(k, 0) + v
    summary = {"totals": totals, "histogram_0_9": agg,
               "h0_entropy_bits": round(entropy(agg, totals["values"]), 4),
               "drop_counts": drops,
               "values": sorted(r["value_count"] for r in records)}
    with open(os.path.join(flt_dir, "build_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))


def validate(args):
    """download.sh payload check: pinned size/sha256 plus a full parse."""
    pins = {p["filename"]: p for p in read_pins(args.pins)}
    pin = pins[args.filename]
    blob = open(args.file, "rb").read()
    if len(blob) != int(pin["size_bytes"]):
        raise SystemExit(f"FATAL: size {len(blob)} != pinned {pin['size_bytes']}")
    if hashlib.sha256(blob).hexdigest() != pin["sha256"]:
        raise SystemExit("FATAL: sha256 differs from pin")
    text = blob.decode("ascii")
    if pin["format"] == "spaced":
        values, stats, _, _ = parse_spaced(text, set(pin["obs_codes"].split(",")))
    else:
        values, stats, _, _ = parse_packed(text)
    if len(values) < 1000:
        raise SystemExit("FATAL: fewer than 1000 K values parsed")
    print(f"ok {args.filename}: {stats['kept_days']} complete days")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--pins", required=True)
    b.add_argument("--downloads", required=True)
    b.add_argument("--data-dir", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--pins", required=True)
    v.add_argument("--filename", required=True)
    v.add_argument("--file", required=True)
    args = ap.parse_args()
    build(args) if args.cmd == "build" else validate(args)


if __name__ == "__main__":
    sys.exit(main())
