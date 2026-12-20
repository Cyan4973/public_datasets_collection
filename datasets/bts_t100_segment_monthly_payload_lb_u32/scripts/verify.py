#!/usr/bin/env python3
"""Independent re-derivation and checks for bts_t100_segment_monthly_payload_lb_u32.

Re-reads every downloaded year zip with a plain line splitter (no csv module;
quoted fields are rejected), applies the same filter (DATA_SOURCE DU/IU) and
the same order via a separator-joined string key, re-encodes uint32 LE with
struct, and compares byte-for-byte with each sample. Also checks the index
fields, the canonical sha256 ledger written by download.sh, manifest totals,
and rejects degenerate samples.
"""
import argparse
import hashlib
import io
import json
import os
import re
import struct
import sys
import tomllib
import zipfile

DATASET_ID = "bts_t100_segment_monthly_payload_lb_u32"
SERIES_ID = "payload_lb_u32"
YEARS = list(range(1990, 2026))
KEY_ORDER = ["UNIQUE_CARRIER", "ORIGIN", "DEST", "AIRCRAFT_TYPE", "AIRCRAFT_CONFIG",
             "CLASS", "DATA_SOURCE"]
CANON = ["YEAR", "MONTH", "UNIQUE_CARRIER", "ORIGIN", "DEST", "AIRCRAFT_TYPE",
         "AIRCRAFT_CONFIG", "CLASS", "DATA_SOURCE", "PAYLOAD"]
PAY = re.compile(r"\A[0-9]+\.[0-9][0-9]\Z")
errors = []


def err(msg):
    errors.append(msg)
    print("verify: ERROR " + msg, file=sys.stderr)


def derive(zip_path, year):
    with zipfile.ZipFile(zip_path) as zf:
        text = zf.read("T_T100_SEGMENT_ALL_CARRIER.csv").decode("utf-8")
    lines = text.split("\r\n")
    if lines and lines[-1] == "":
        lines.pop()
    header = lines[0].split(",")
    pos = {c: header.index(c) for c in CANON}
    keyed = []
    canon_rows = []
    nonint = 0
    for ln in lines[1:]:
        if '"' in ln:
            raise ValueError("quoted field in %s: %r" % (zip_path, ln[:80]))
        f = ln.split(",")
        if len(f) != len(header):
            raise ValueError("field count %d in %s" % (len(f), zip_path))
        canon_rows.append(",".join(f[pos[c]] for c in CANON))
        if f[pos["YEAR"]] != str(year):
            raise ValueError("YEAR %r in %s" % (f[pos["YEAR"]], zip_path))
        if f[pos["DATA_SOURCE"]] not in ("DU", "IU"):
            continue
        p = f[pos["PAYLOAD"]]
        if not PAY.match(p):
            raise ValueError("PAYLOAD %r in %s" % (p, zip_path))
        if not p.endswith(".00"):
            nonint += 1
            continue
        v = int(p[:-3])
        if v > 0xFFFFFFFF:
            raise ValueError("PAYLOAD overflow %d" % v)
        key = "\x00".join([f[pos[c]] for c in KEY_ORDER]
                          + ["%02d" % int(f[pos["MONTH"]]), "%010d" % v])
        keyed.append((key, v))
    if nonint * 10000 > max(250000, len(canon_rows)):
        raise ValueError("%d non-integer PAYLOAD rows in %s exceed the anomaly cap" % (nonint, zip_path))
    keyed.sort(key=lambda kv: kv[0])
    canon_rows.sort()
    canon = hashlib.sha256("\n".join(canon_rows).encode("utf-8")).hexdigest()
    return [v for _, v in keyed], canon, len(lines) - 1, nonint


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = args.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    ledger = {}
    with open(os.path.join(dl, "canonical_sha256.tsv")) as fh:
        next(fh)
        for ln in fh:
            y, rows, us_rows, sha, _zb = ln.rstrip("\n").split("\t")
            ledger[int(y)] = (int(rows), int(us_rows), sha)
    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl")) as fh:
        index = [json.loads(ln) for ln in fh if ln.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(index) != len(YEARS) or len(by_path) != len(YEARS):
        err("index has %d rows, expected %d" % (len(index), len(YEARS)))
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(sample_dir))
    if on_disk != sorted("%d.bin" % y for y in YEARS):
        err("unexpected sample files %r" % on_disk[:5])
    total_bytes = 0
    total_vals = 0
    counts = []
    for y in YEARS:
        rel = "samples/%s/%s/%d.bin" % (DATASET_ID, SERIES_ID, y)
        row = by_path.get(rel)
        if row is None:
            err("no index row for %s" % rel)
            continue
        vals, canon, nrows, nonint = derive(os.path.join(dl, "T100_SEGMENT_ALL_CARRIER_%d.zip" % y), y)
        exp = struct.pack("<%dI" % len(vals), *vals)
        with open(os.path.join(root, rel), "rb") as fh:
            got = fh.read()
        if got != exp:
            err("%s bytes differ from re-derivation" % rel)
        if y not in ledger or ledger[y][2] != canon or ledger[y][0] != nrows:
            err("%d canonical sha/rows disagree with download ledger" % y)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(exp), "value_count": len(vals),
                "min": min(vals), "max": max(vals),
                "non_integer_payload_rows_dropped": nonint,
                "sha256": hashlib.sha256(exp).hexdigest()}
        for k, v in want.items():
            if row.get(k) != v:
                err("%s index %s=%r expected %r" % (rel, k, row.get(k), v))
        n = len(vals)
        freq = {}
        for v in vals:
            freq[v] = freq.get(v, 0) + 1
        top = max(freq.values())
        big = sum(1 for v in vals if v > 0xFFFF)
        if n < 1000:
            err("%s has only %d values" % (rel, n))
        if len(freq) < 1000:
            err("%s has only %d distinct values" % (rel, len(freq)))
        if top / n >= 0.5:
            err("%s dominated by one value (%.1f%%)" % (rel, 100.0 * top / n))
        if big / n < 0.2:
            err("%s only %.1f%% values above 65535 (width honesty)" % (rel, 100.0 * big / n))
        print("ok %s values=%d distinct=%d top_share=%.4f gt65535=%.3f max=%d"
              % (rel, n, len(freq), top / n, big / n, max(vals)))
        total_bytes += len(exp)
        total_vals += n
        counts.append(n)
    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        err("manifest primary series mismatch")
    else:
        s = prim[0]
        if s["sample_count"] != len(YEARS) or s["total_size_bytes"] != total_bytes:
            err("manifest sample_count/total_size_bytes %s/%s != realized %d/%d"
                % (s["sample_count"], s["total_size_bytes"], len(YEARS), total_bytes))
    counts.sort()
    median = counts[len(counts) // 2] if counts else 0
    if total_vals < 10000 or median < 1000:
        err("floor not met total=%d median=%d" % (total_vals, median))
    print("samples=%d total_values=%d total_size_bytes=%d median_values=%d"
          % (len(counts), total_vals, total_bytes, median))
    if errors:
        print("verify: FAILED with %d error(s)" % len(errors), file=sys.stderr)
        sys.exit(1)
    print("verify: PASS")


if __name__ == "__main__":
    main()
