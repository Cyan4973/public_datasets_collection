#!/usr/bin/env python3
"""Independent verification of the Juno MWR receiver-count samples.

Re-derives every sample from the local CSV with a different code path from
the build (csv module, header lookup by name, struct.pack per value),
re-applies the same row and overflow policy, byte-compares each sample,
re-checks index fields and manifest totals, and rejects degenerate series.
"""
import argparse
import collections
import csv
import hashlib
import io
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "nasa_pds_juno_mwr_perijove_receiver_counts_u16"
# R5Count is excluded on purpose (exceeds uint16 in half the hours; see mwr_edr.py).
COLUMNS = {
    "juno_mwr_r1_low_gain_counts_u16": "R1_1Count",
    "juno_mwr_r1_high_gain_counts_u16": "R1_2Count",
    "juno_mwr_r2_low_gain_counts_u16": "R2_1Count",
    "juno_mwr_r2_high_gain_counts_u16": "R2_2Count",
    "juno_mwr_r3_counts_u16": "R3Count",
    "juno_mwr_r4_counts_u16": "R4Count",
    "juno_mwr_r6_counts_u16": "R6Count",
}
# Edge-of-window hours of the high-gain R1/R2 paths see mostly cold sky plus
# calibration levels: 63-92 distinct values but 3.3-4.6 bits of entropy and no
# value above 30% of rows.  The floor rejects few-level/fill output, and a
# dominant-value check (> MAX_TOP_FRACTION of rows) catches fill-like samples.
MIN_DISTINCT = 32
MAX_TOP_FRACTION = 0.5
MIN_VALUES = 1000
MAX_WITHHELD_FRACTION = 0.10


def fail(msg):
    sys.exit("VERIFY FATAL: " + msg)


def label_keywords(path):
    kw = {}
    for line in open(path, encoding="ascii"):
        if "=" in line:
            k, v = line.split("=", 1)
            k = k.strip()
            if k not in kw:  # first occurrence (HEADER BYTES precedes nothing else named BYTES)
                kw[k] = v.strip().strip('"')
    return kw


def derive(csv_path, label_rows):
    with open(csv_path, "rb") as fh:
        text = fh.read().decode("ascii")
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader)
    if len(header) != 147:
        fail("%s: header fields %d" % (csv_path, len(header)))
    at = {name: header.index(name) for name in ["pktType", *COLUMNS.values()]}
    out = {c: [] for c in COLUMNS.values()}
    n = drop_pkt = drop_blank = 0
    for row in reader:
        n += 1
        if len(row) != 147:
            fail("%s: row %d has %d fields" % (csv_path, n, len(row)))
        if row[at["pktType"]].strip() != "0":
            drop_pkt += 1
            continue
        cells = {c: row[at[c]] for c in COLUMNS.values()}
        if any(cells[c] == "" for c in cells):
            drop_blank += 1
            continue
        for c, s in cells.items():
            if not s.isdigit() or not s.isascii():
                fail("%s: row %d bad %s %r" % (csv_path, n, c, s))
            out[c].append(int(s, 10))
    if n != label_rows:
        fail("%s: %d rows != label ROWS %d" % (csv_path, n, label_rows))
    if drop_pkt + drop_blank > 0.01 * n:
        fail("%s: dropped %d rows" % (csv_path, drop_pkt + drop_blank))
    return out, drop_pkt, drop_blank


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--inventory", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)

    with open(a.inventory, newline="") as fh:
        inv = list(csv.DictReader(fh, delimiter="\t"))
    index_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    for line in open(index_path, encoding="ascii"):
        r = json.loads(line)
        key = (r["series_id"], r["source_file"])
        if key in index:
            fail("duplicate index row %r" % (key,))
        index[key] = r
    stats = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")))
    withheld_build = {(w["series_id"], w["file"]) for w in stats["withheld_samples"]}

    seen = set()
    withheld = set()
    totals = {sid: [0, 0] for sid in COLUMNS}
    for rec in inv:
        f = rec["file"]
        csv_path = os.path.join(dl, "csv", f)
        kw = label_keywords(os.path.join(dl, "lbl", f[:-4] + ".LBL"))
        if kw["PRODUCT_ID"] != f or kw["MD5_CHECKSUM"] != rec["md5"] or \
                int(kw["ROWS"]) != int(rec["rows"]) or int(kw["FILE_RECORDS"]) != int(rec["rows"]) + 1:
            fail("%s: label disagrees with files.tsv" % f)
        h = hashlib.md5()
        with open(csv_path, "rb") as fh:
            h.update(fh.read())
        if h.hexdigest() != rec["md5"] or os.path.getsize(csv_path) != int(rec["size_bytes"]):
            fail("%s: md5/size mismatch" % f)
        cols, drop_pkt, drop_blank = derive(csv_path, int(kw["ROWS"]))
        for sid, col in COLUMNS.items():
            vals = cols[col]
            if max(vals) > 65535:
                withheld.add((sid, f))
                if (sid, f) in index:
                    fail("%s %s exceeds 65535 but was emitted" % (sid, f))
                continue
            r = index.get((sid, f))
            if r is None:
                fail("missing index row %s %s" % (sid, f))
            seen.add((sid, f))
            expect = b"".join(struct.pack("<H", v) for v in vals)
            sp = os.path.join(root, r["sample_path"])
            with open(sp, "rb") as fh:
                got = fh.read()
            if got != expect:
                fail("%s: sample bytes differ from re-derivation" % sp)
            checks = {
                "dataset_id": DATASET_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(expect), "value_count": len(vals),
                "source_column": col, "source_md5": rec["md5"],
                "min": min(vals), "max": max(vals), "distinct_values": len(set(vals)),
                "sha256": hashlib.sha256(expect).hexdigest(),
                "dropped_non_science_rows": drop_pkt, "dropped_blank_count_rows": drop_blank,
                "label_rows": int(kw["ROWS"]),
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    fail("%s %s: index %s=%r expected %r" % (sid, f, k, r.get(k), v))
            if r["sample_path"] != os.path.join("samples", DATASET_ID, sid, f[:-4] + ".u16"):
                fail("unexpected sample_path %s" % r["sample_path"])
            if len(vals) < MIN_VALUES or len(set(vals)) < MIN_DISTINCT or min(vals) == max(vals):
                fail("%s %s degenerate: n=%d distinct=%d" % (sid, f, len(vals), len(set(vals))))
            top = max(collections.Counter(vals).values())
            if top > MAX_TOP_FRACTION * len(vals):
                fail("%s %s dominated by one value: %d of %d" % (sid, f, top, len(vals)))
            mean = sum(vals) / len(vals)
            if sum((v - mean) ** 2 for v in vals) <= 0:
                fail("%s %s zero variance" % (sid, f))
            totals[sid][0] += 1
            totals[sid][1] += len(expect)
        print("verified %s" % f)

    if set(index) != seen:
        fail("index has rows not backed by inventory: %r" % sorted(set(index) - seen)[:5])
    if withheld != withheld_build:
        fail("withheld set differs from build: %r vs %r" % (withheld, withheld_build))
    for sid in COLUMNS:
        if sum(1 for w in withheld if w[0] == sid) > MAX_WITHHELD_FRACTION * len(inv):
            fail("%s: too many samples above 65535" % sid)
    # On-disk sample files must match the index exactly.
    for sid in COLUMNS:
        d = os.path.join(root, "samples", DATASET_ID, sid)
        on_disk = set(os.listdir(d))
        indexed = {os.path.basename(r["sample_path"]) for (s, _), r in index.items() if s == sid}
        if on_disk != indexed:
            fail("%s: stray or missing sample files" % sid)

    man = tomllib.load(open(a.manifest, "rb"))
    mseries = {s["id"]: s for s in man["series"]}
    if set(mseries) != set(COLUMNS):
        fail("manifest series ids differ")
    for sid, (cnt, size) in totals.items():
        s = mseries[sid]
        if s["sample_count"] != cnt or s["total_size_bytes"] != size:
            fail("manifest %s sample_count/total_size %d/%d != realized %d/%d"
                 % (sid, s["sample_count"], s["total_size_bytes"], cnt, size))
        if s["role"] != "primary" or s["numeric_kind"] != "uint" or s["bit_width"] != 16:
            fail("manifest %s typing" % sid)
        print("series %s samples=%d bytes=%d" % (sid, cnt, size))
    print("verify ok: %d samples, %d bytes, %d withheld"
          % (len(seen), sum(t[1] for t in totals.values()), len(withheld)))


if __name__ == "__main__":
    main()
