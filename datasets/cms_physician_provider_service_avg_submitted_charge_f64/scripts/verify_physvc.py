#!/usr/bin/env python3
"""Independent verifier for cms_physician_provider_service_avg_submitted_charge_f64.

Re-derives every sample from the downloaded API pages with a separate parser
(regex over the raw page text instead of json.loads, decimal.Decimal instead of
float() for the value), applies the same missing-value policy as build (no
blank / non-decimal / non-positive value, exactly 200 full pages = 1,000,000
rows per year, unique (NPI, HCPCS, POS) keys, NPI non-decreasing), and compares
the result byte-for-byte with the emitted sample files. It also re-checks the
published-order evidence extracts (CSV head == first API rows; the CSV anchor
window contains the last kept row), the index fields, the manifest
sample_count / total_size_bytes, and rejects constant, degenerate or
width-hollow series.
"""
import argparse
import array
import decimal
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "cms_physician_provider_service_avg_submitted_charge_f64"
SERIES_ID = "avg_sbmtd_chrg_f64"
PAGE_SIZE = 5000
ROWS = 1_000_000
REC_RE = re.compile(rb'\{"Rndrng_NPI":"([0-9]{10})","HCPCS_Cd":"([0-9A-Z]{5})",'
                    rb'"Place_Of_Srvc":"([FO])","Avg_Sbmtd_Chrg":"([^"]*)"\}')
NUM_RE = re.compile(rb"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][-+]?[0-9]+)?")
HERE = os.path.dirname(os.path.abspath(__file__))


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def pinned_years():
    out = []
    with open(os.path.join(HERE, "years.tsv"), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            out.append((int(f[0]), f[1], int(f[2])))
    return out


def rederive(pages_dir):
    vals = array.array("d")
    keys = set()
    recs_all = []
    prev_npi = b""
    for off in range(0, ROWS, PAGE_SIZE):
        with open(os.path.join(pages_dir, f"p{off:07d}.json"), "rb") as fh:
            raw = fh.read().strip()
        recs = REC_RE.findall(raw)
        rebuilt = b"[" + b",".join(
            b'{"Rndrng_NPI":"%s","HCPCS_Cd":"%s","Place_Of_Srvc":"%s","Avg_Sbmtd_Chrg":"%s"}' % r
            for r in recs) + b"]"
        if rebuilt != raw:
            fail(f"{pages_dir} offset {off}: page text is not a plain array of the 4-field records")
        if len(recs) != PAGE_SIZE:
            fail(f"{pages_dir} offset {off}: {len(recs)} records, expected {PAGE_SIZE}")
        for npi, hcpcs, pos, v in recs:
            if npi < prev_npi:
                fail(f"{pages_dir} offset {off}: NPI order broken ({prev_npi!r} then {npi!r})")
            prev_npi = npi
            if not NUM_RE.fullmatch(v):
                fail(f"{pages_dir} offset {off}: missing or non-decimal value {v!r}")
            d = decimal.Decimal(v.decode("ascii"))
            x = float(d)
            if not (d > 0 and math.isfinite(x) and x > 0.0):
                fail(f"{pages_dir} offset {off}: value {v!r} is not a positive finite amount")
            keys.add((npi, hcpcs, pos))
            vals.append(x)
        recs_all.append(recs)
    if len(vals) != ROWS or len(keys) != ROWS:
        fail(f"{pages_dir}: {len(vals)} values / {len(keys)} unique keys, expected {ROWS}")
    first = recs_all[0]
    last = recs_all[-1]
    return vals, first, last


def check_evidence(ydir, first, last, year):
    def load(name):
        p = os.path.join(ydir, name)
        if not os.path.isfile(p):
            fail(f"DY{year}: missing order evidence {p}")
        with open(p, "rb") as fh:
            return [tuple(l.split(b"\t")) for l in fh.read().splitlines() if l]
    head = load("csv_head.tsv")
    if len(head) < 100 or [tuple(r) for r in first[:len(head)]] != head:
        fail(f"DY{year}: CSV head extract does not equal the first API rows")
    win = load("csv_anchor.tsv")
    tail = [tuple(r) for r in last]
    if tail[-1] not in win:
        fail(f"DY{year}: CSV anchor extract lacks the last kept row")
    j = win.index(tail[-1])
    n = min(j + 1, len(tail))
    if n < 2000 or win[j + 1 - n:j + 1] != tail[-n:]:
        fail(f"DY{year}: CSV anchor extract does not match the last {n} API rows")
    for name in os.listdir(ydir):
        if name.endswith((".raw", ".bin", ".part")):
            fail(f"DY{year}: unexpected raw file {name} left in {ydir}")
    return len(head), n


def main():
    ap = argparse.ArgumentParser()
    for k in ("--downloads", "--index", "--data-root", "--manifest"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    if len(man["series"]) != 1 or man["series"][0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    ms = man["series"][0]

    with open(a.index, encoding="utf-8") as fh:
        idx = [json.loads(l) for l in fh if l.strip()]
    years = pinned_years()
    if len(idx) != len(years):
        fail(f"index has {len(idx)} rows, expected {len(years)} data years")

    total_bytes = 0
    total_values = 0
    for row, (year, uuid, found) in zip(idx, years):
        exp_fields = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                      "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                      "element_size_bytes": 8, "data_year": year, "api_dataset_uuid": uuid,
                      "value_count": ROWS, "sample_size_bytes": 8 * ROWS, "table_rows": found}
        for k, v in exp_fields.items():
            if row.get(k) != v:
                fail(f"DY{year}: index {k}={row.get(k)!r}, expected {v!r}")
        path = os.path.join(a.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            blob = fh.read()
        if len(blob) != 8 * ROWS:
            fail(f"DY{year}: sample file has {len(blob)} bytes, expected {8 * ROWS}")
        ydir = os.path.join(a.downloads, "api", f"dy{year}")
        vals, first, last = rederive(ydir)
        if sys.byteorder != "little":
            vals.byteswap()
        if vals.tobytes() != blob:
            fail(f"DY{year}: sample bytes differ from independent re-derivation")
        if hashlib.sha256(blob).hexdigest() != row.get("sha256"):
            fail(f"DY{year}: sha256 mismatch with index")
        head_n, anchor_n = check_evidence(ydir, first, last, year)
        stored = struct.unpack(f"<{ROWS}d", blob)
        lo, hi = min(stored), max(stored)
        counts = {}
        for v in stored:
            counts[v] = counts.get(v, 0) + 1
        distinct = len(counts)
        if row.get("min") != lo or row.get("max") != hi or row.get("distinct_values") != distinct:
            fail(f"DY{year}: index min/max/distinct disagree with data")
        if not lo > 0.0:
            fail(f"DY{year}: non-positive minimum {lo}")
        if lo == hi or distinct < 1000:
            fail(f"DY{year}: degenerate series (distinct={distinct})")
        top = max(counts.values()) / ROWS
        if top >= 0.05:
            fail(f"DY{year}: one value fills {top:.1%} of the series")
        f32_exact = sum(c for v, c in counts.items() if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        if row.get("f32_exact_count") != f32_exact:
            fail(f"DY{year}: index f32_exact_count disagrees with data")
        if (ROWS - f32_exact) / ROWS < 0.10:
            fail(f"DY{year}: only {ROWS - f32_exact} values need float64; the width would be hollow")
        print(f"verify_ok DY{year} values={ROWS} min={lo} max={hi} distinct={distinct} "
              f"top_value_share={top:.3%} not_f32_exact={(ROWS - f32_exact) / ROWS:.1%} "
              f"csv_head_rows={head_n} csv_anchor_rows={anchor_n}")
        total_bytes += len(blob)
        total_values += ROWS

    if ms.get("sample_count") != len(idx):
        fail(f"manifest sample_count {ms.get('sample_count')} != realized {len(idx)}")
    if ms.get("total_size_bytes") != total_bytes:
        fail(f"manifest total_size_bytes {ms.get('total_size_bytes')} != realized {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify_total samples={len(idx)} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    main()
