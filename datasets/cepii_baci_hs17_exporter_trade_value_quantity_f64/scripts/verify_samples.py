#!/usr/bin/env python3
"""Independent verification of the BACI HS17 exporter-year float64 samples.

Re-inflates the downloaded members through io/csv (a different parse path
from build_samples.py), re-derives every exporter-year v and q array with
the same missing-value policy (q '' or 'NA' skipped, anything else
non-numeric fatal, v must be > 0), and checks against the files on disk, the
index and the manifest: SHA-256, value counts, stored-f64 min/max, the
0.001 lattice, contiguity of exporter blocks, the 1,000-flow threshold,
non-degeneracy, the median floor and the manifest totals.
"""
import argparse
import csv
import hashlib
import io
import json
import math
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "cepii_baci_hs17_exporter_trade_value_quantity_f64"
YEARS = {2019: "BACI_HS17_Y2019_V202601.csv", 2023: "BACI_HS17_Y2023_V202601.csv"}
SERIES_V = "trade_value_kusd_f64"
SERIES_Q = "trade_quantity_tonnes_f64"
MIN_FLOWS = 1000
MIN_DISTINCT = 50
MAX_OFF_LATTICE_FRACTION = 1e-4
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]

failures = []


def fail(msg):
    failures.append(msg)
    print(f"FAIL: {msg}", file=sys.stderr)


class InflateReader(io.RawIOBase):
    """Raw-DEFLATE file exposed as a readable byte stream, with CRC/size."""

    def __init__(self, path):
        self.fh = open(path, "rb")
        self.z = zlib.decompressobj(-15)
        self.buf = b""
        self.crc = 0
        self.size = 0
        self.done = False

    def readable(self):
        return True

    def readinto(self, b):
        while not self.buf and not self.done:
            chunk = self.fh.read(1 << 21)
            if chunk:
                self.buf = self.z.decompress(chunk)
            else:
                self.buf = self.z.flush()
                self.done = True
            self.crc = zlib.crc32(self.buf, self.crc)
            self.size += len(self.buf)
        n = min(len(b), len(self.buf))
        b[:n] = self.buf[:n]
        self.buf = self.buf[n:]
        return n


def lattice_ok(x):
    r = round(x * 1000.0)
    return math.isclose(x * 1000.0, r, rel_tol=1e-12, abs_tol=1e-6)


def parse_number(tok):
    # Plain decimal or exponent notation of a non-negative finite number.
    s = tok.strip()
    if not s or s[0] in "+-" or s.lower() in ("nan", "inf", "infinity") or "_" in s:
        return None
    try:
        x = float(s)
    except ValueError:
        return None
    return x if math.isfinite(x) else None


def describe(values):
    packed = struct.pack(f"<{len(values)}d", *values)
    # min/max of the stored float64 (identical to the parsed Python floats).
    return (hashlib.sha256(packed).hexdigest(), len(values), min(values), max(values), len(set(values)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--pinned", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    pins = {}
    with open(a.pinned) as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            pins[row["member"]] = row
    with open(a.manifest, "rb") as fh:
        manifest = tomllib.load(fh)

    index = {}
    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl")) as fh:
        for line in fh:
            r = json.loads(line)
            for k in INDEX_KEYS:
                if k not in r:
                    fail(f"index row missing {k}: {r.get('sample_path')}")
            if r["sample_path"] in index:
                fail(f"duplicate index row {r['sample_path']}")
            index[r["sample_path"]] = r

    expected = {}  # sample_path -> (series, year, exporter, packed bytes)
    off = {SERIES_V: 0, SERIES_Q: 0}
    nvals = {SERIES_V: 0, SERIES_Q: 0}
    for year, member in YEARS.items():
        reader = InflateReader(os.path.join(dl, member + ".deflate"))
        text = io.TextIOWrapper(io.BufferedReader(reader, 1 << 20), encoding="ascii", newline="")
        rows = csv.reader(text)
        if next(rows) != ["t", "i", "j", "k", "v", "q"]:
            fail(f"{member}: unexpected header")
            continue
        blocks_seen = set()
        cur = None
        v_list, q_list = [], []
        nrows = 0
        q_missing = 0

        def close_block():
            if cur is None:
                return
            if len(v_list) >= MIN_FLOWS:
                expected[f"samples/{DATASET_ID}/{SERIES_V}/y{year}_e{cur:03d}.bin"] = (
                    SERIES_V, year, cur, describe(v_list))
                if len(q_list) >= MIN_FLOWS:
                    expected[f"samples/{DATASET_ID}/{SERIES_Q}/y{year}_e{cur:03d}.bin"] = (
                        SERIES_Q, year, cur, describe(q_list))

        for rec in rows:
            nrows += 1
            if len(rec) != 6:
                fail(f"{member} row {nrows}: {len(rec)} fields")
                break
            if int(rec[0]) != year:
                fail(f"{member} row {nrows}: year {rec[0]}")
                break
            exp = int(rec[1])
            if exp != cur:
                close_block()
                if exp in blocks_seen:
                    fail(f"{member}: exporter {exp} not contiguous")
                blocks_seen.add(exp)
                cur = exp
                v_list, q_list = [], []
            v = parse_number(rec[4])
            if v is None or not v > 0:
                fail(f"{member} row {nrows}: invalid v {rec[4]!r}")
                break
            nvals[SERIES_V] += 1
            if not lattice_ok(v):
                off[SERIES_V] += 1
            v_list.append(v)
            qt = rec[5].strip()
            if qt in ("", "NA"):
                q_missing += 1
            else:
                q = parse_number(qt)
                if q is None or q < 0:
                    fail(f"{member} row {nrows}: invalid q {rec[5]!r}")
                    break
                nvals[SERIES_Q] += 1
                if not lattice_ok(q):
                    off[SERIES_Q] += 1
                q_list.append(q)
        close_block()
        pin = pins[member]
        if reader.size != int(pin["uncompressed_size"]) or f"{reader.crc & 0xFFFFFFFF:08x}" != pin["crc32"]:
            fail(f"{member}: inflated size/CRC mismatch")
        print(f"verify year {year}: rows={nrows} q_missing={q_missing} ({q_missing / max(1, nrows):.2%}) "
              f"exporters={len(blocks_seen)}")

    for sid in (SERIES_V, SERIES_Q):
        frac = off[sid] / max(1, nvals[sid])
        print(f"verify {sid}: parsed_values={nvals[sid]} off_lattice={off[sid]} ({frac:.2e})")
        if frac > MAX_OFF_LATTICE_FRACTION:
            fail(f"{sid}: off-lattice fraction {frac:.2e}")

    # Files on disk must equal the re-derived set exactly.
    on_disk = set()
    sroot = os.path.join(root, "samples", DATASET_ID)
    for dirpath, _, files in os.walk(sroot):
        for f in files:
            on_disk.add(os.path.relpath(os.path.join(dirpath, f), root))
    if on_disk != set(expected):
        fail(f"sample files differ from re-derivation: extra={sorted(on_disk - set(expected))[:5]} "
             f"missing={sorted(set(expected) - on_disk)[:5]}")
    if set(index) != set(expected):
        fail("index rows differ from re-derived sample set")

    per_series = {SERIES_V: [], SERIES_Q: []}
    for rel, (sid, year, exp, (digest, n, lo, hi, distinct)) in sorted(expected.items()):
        p = os.path.join(root, rel)
        if not os.path.exists(p):
            continue
        disk = open(p, "rb").read()
        if len(disk) != 8 * n or hashlib.sha256(disk).hexdigest() != digest:
            fail(f"{rel}: bytes differ from re-derivation")
            continue
        if lo == hi or distinct < MIN_DISTINCT:
            fail(f"{rel}: degenerate (distinct={distinct})")
        r = index.get(rel)
        if r:
            checks = {"series_id": sid, "value_count": n, "sample_size_bytes": len(disk), "numeric_kind": "float",
                      "bit_width": 64, "endianness": "little", "element_size_bytes": 8, "float_format": "ieee754",
                      "sha256": digest, "min": lo, "max": hi, "year": year, "exporter_code": exp,
                      "dataset_id": DATASET_ID}
            for k, want in checks.items():
                if r.get(k) != want:
                    fail(f"{rel}: index {k}={r.get(k)!r} != {want!r}")
        per_series[sid].append((n, len(disk), lo, hi))

    total = 0
    mseries = {s["id"]: s for s in manifest.get("series", [])}
    for sid, items in per_series.items():
        counts = sorted(x[0] for x in items)
        size = sum(x[1] for x in items)
        total += size
        med = counts[len(counts) // 2] if counts else 0
        print(f"verify series {sid}: samples={len(items)} bytes={size} values={sum(counts)} median={med} "
              f"min={min(x[2] for x in items) if items else None} max={max(x[3] for x in items) if items else None}")
        if med < 1000:
            fail(f"{sid}: median sample {med} < 1000 values")
        m = mseries.get(sid)
        if m is None:
            fail(f"manifest lacks series {sid}")
        elif m.get("sample_count") != len(items) or m.get("total_size_bytes") != size:
            fail(f"{sid}: manifest sample_count/total_size_bytes {m.get('sample_count')}/{m.get('total_size_bytes')} "
                 f"!= realized {len(items)}/{size}")
    if set(mseries) != set(per_series):
        fail(f"manifest series {sorted(mseries)} != {sorted(per_series)}")
    if total > 1_000_000_000:
        fail("primary bytes exceed 1,000,000,000")
    print(f"verify primary_total_bytes={total} samples={len(expected)}")
    if failures:
        print(f"VERIFY FAILED: {len(failures)} problem(s)", file=sys.stderr)
        sys.exit(1)
    print("VERIFY OK")


if __name__ == "__main__":
    main()
