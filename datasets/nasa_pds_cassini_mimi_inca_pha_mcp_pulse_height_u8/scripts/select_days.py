#!/usr/bin/env python3
"""Deterministic day selection for the Cassini MIMI INCA PHA recipe.

Used only by discover.sh (documentation of how days.tsv was resolved).

  select_days.py candidates <listing_dir> <n_days> <chain>
      Parse the Apache yearly listings data-pha/<YYYY>/ saved as
      <listing_dir>/<YYYY>.html, keep IPHA0_<yyyyddd>_<vvvv>.CSV products of
      the Saturn orbital tour (2004-183 = 2004-07-01 .. 2017-257 = 2017-09-14),
      keep only the latest version of each day, drop days whose listed size
      is below 2.0 MB (fewer than ~15k events; a cheap prefilter, the label
      record count is the real test), and pick <n_days> evenly spaced slots
      (index round(i*(n-1)/(n_days-1))). For every slot print a chain of
      <chain> successive eligible products as fallbacks.
      Output TSV: slot, rank, filename, year.

  select_days.py finalize <candidates.tsv> <label_dir> <min_records>
      For every slot take the first chain member (not already used) whose
      PDS4 label <label_dir>/<name>.xml reports Table_Delimited records
      (= number of 'sci' event rows) >= <min_records>. Prints days.tsv.
"""
import hashlib
import os
import re
import sys

TOUR_START = 2004183
TOUR_END = 2017257
MIN_LISTED_BYTES = 2.0 * 1024 * 1024

LISTING_RE = re.compile(
    r'href="(IPHA0_(\d{7})_(\d{4})\.CSV)">[^<]*</a>\s+\S+ \S+\s+([0-9.]+)([KMG]?)\s')


def listed_bytes(num, unit):
    return float(num) * {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[unit]


def candidates(listing_dir, n_days, chain):
    latest = {}
    for name in sorted(os.listdir(listing_dir)):
        if not name.endswith(".html"):
            continue
        year = name[:-5]
        text = open(os.path.join(listing_dir, name), encoding="utf-8", errors="replace").read()
        for m in LISTING_RE.finditer(text):
            fname, day, ver, num, unit = m.groups()
            if day[:4] != year:
                raise SystemExit(f"product {fname} listed under {year}")
            d = int(day)
            if not TOUR_START <= d <= TOUR_END:
                continue
            prev = latest.get(d)
            if prev is None or ver > prev[1]:
                latest[d] = (fname, ver, listed_bytes(num, unit), year)
    days = sorted(latest)
    elig = [d for d in days if latest[d][2] >= MIN_LISTED_BYTES]
    sys.stderr.write(f"tour products={len(days)} eligible(>=2MB listed)={len(elig)}\n")
    n = len(elig)
    if n < n_days * chain:
        raise SystemExit("too few eligible products")
    for slot in range(n_days):
        base = round(slot * (n - 1) / (n_days - 1))
        for rank in range(chain):
            j = base + rank if slot < n_days - 1 else base - rank
            d = elig[j]
            print(f"{slot}\t{rank}\t{latest[d][0]}\t{latest[d][3]}")


def label_fields(path):
    text = open(path, encoding="utf-8").read()

    def one(pattern):
        m = re.search(pattern, text, re.S)
        if not m:
            raise SystemExit(f"{path}: missing {pattern}")
        return m.group(1).strip()

    return {
        "file_name": one(r"<file_name>([^<]+)</file_name>"),
        "file_size": int(one(r'<file_size unit="byte">(\d+)</file_size>')),
        "md5": one(r"<md5_checksum>([0-9a-fA-F]{32})</md5_checksum>").lower(),
        "records": int(one(r"<Table_Delimited>.*?<records>(\d+)</records>")),
        "label_sha256": hashlib.sha256(open(path, "rb").read()).hexdigest(),
    }


def finalize(cand_path, label_dir, min_records):
    slots = {}
    for line in open(cand_path, encoding="utf-8"):
        slot, rank, fname, year = line.rstrip("\n").split("\t")
        slots.setdefault(int(slot), []).append((int(rank), fname, year))
    used = set()
    print("day\tfilename\tyear\tcsv_size_bytes\tcsv_md5\tsci_records\tlabel_sha256")
    for slot in sorted(slots):
        chosen = None
        for rank, fname, year in sorted(slots[slot]):
            if fname in used:
                continue
            lab = label_fields(os.path.join(label_dir, fname[:-4] + ".xml"))
            if lab["file_name"] != fname:
                raise SystemExit(f"label file_name mismatch {fname}")
            if lab["records"] >= min_records:
                chosen = (fname, year, lab)
                break
            sys.stderr.write(f"slot {slot}: skip {fname} records={lab['records']}\n")
        if chosen is None:
            raise SystemExit(f"slot {slot}: no eligible product in chain")
        fname, year, lab = chosen
        used.add(fname)
        print(f"{fname[6:13]}\t{fname}\t{year}\t{lab['file_size']}\t{lab['md5']}\t{lab['records']}\t{lab['label_sha256']}")


def main():
    if len(sys.argv) == 5 and sys.argv[1] == "candidates":
        candidates(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    elif len(sys.argv) == 5 and sys.argv[1] == "finalize":
        finalize(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
