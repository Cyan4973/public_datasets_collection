#!/usr/bin/env python3
"""Independent verifier for cms_partd_prescriber_total_day_supply_u32.

Re-derives every sample from the downloaded API pages with a separate parser
(regex over the raw page text instead of json.loads), applies the same
missing-value policy as build (no blank / non-integer / out-of-range value is
tolerated, row counts must equal the pinned found_rows), and compares the
result byte-for-byte with the emitted sample files. Also checks the index
fields, manifest sample_count / total_size_bytes, and rejects constant or
degenerate series.
"""
import argparse
import array
import hashlib
import json
import os
import re
import sys
import tomllib

DATASET_ID = "cms_partd_prescriber_total_day_supply_u32"
SERIES_ID = "tot_day_suply_u32"
PAGE_SIZE = 5000
REC_RE = re.compile(rb'\{"Prscrbr_NPI":"([^"]*)","Tot_Day_Suply":"([^"]*)"\}')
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


def rederive(pages_dir, n):
    vals = array.array("I")
    if vals.itemsize != 4:
        fail("platform array('I') is not 4 bytes")
    seen_npi = set()
    for off in range(0, n, PAGE_SIZE):
        expect = min(PAGE_SIZE, n - off)
        with open(os.path.join(pages_dir, f"p{off:07d}.json"), "rb") as fh:
            raw = fh.read().strip()
        recs = REC_RE.findall(raw)
        # Every byte of the page must be covered by the expected record shape.
        rebuilt = b"[" + b",".join(b'{"Prscrbr_NPI":"%s","Tot_Day_Suply":"%s"}' % r for r in recs) + b"]"
        if rebuilt != raw:
            fail(f"{pages_dir} offset {off}: page text is not a plain array of {{NPI, Tot_Day_Suply}} records")
        if len(recs) != expect:
            fail(f"{pages_dir} offset {off}: {len(recs)} records, expected {expect}")
        for npi, v in recs:
            if len(npi) != 10 or not npi.isdigit():
                fail(f"{pages_dir} offset {off}: bad NPI {npi!r}")
            if not v.isdigit() or len(v) > 10:
                fail(f"{pages_dir} offset {off}: missing or non-integer value {v!r}")
            iv = int(v)
            if not 11 <= iv <= 0xFFFFFFFF:
                fail(f"{pages_dir} offset {off}: value {iv} outside 11..2^32-1")
            seen_npi.add(npi)
            vals.append(iv)
    if len(vals) != n or len(seen_npi) != n:
        fail(f"{pages_dir}: {len(vals)} values / {len(seen_npi)} unique NPIs, expected {n}")
    if sys.byteorder != "little":
        vals.byteswap()
    return vals


def main():
    ap = argparse.ArgumentParser()
    for k in ("--downloads", "--index", "--data-root", "--manifest"):
        ap.add_argument(k, required=True)
    a = ap.parse_args()

    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(man["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    ms = series[0]

    with open(a.index, encoding="utf-8") as fh:
        idx = [json.loads(l) for l in fh if l.strip()]
    years = pinned_years()
    if len(idx) != len(years):
        fail(f"index has {len(idx)} rows, expected {len(years)} data years")

    total_bytes = 0
    total_values = 0
    for row, (year, uuid, n) in zip(idx, years):
        exp_fields = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                      "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                      "data_year": year, "api_dataset_uuid": uuid, "value_count": n,
                      "sample_size_bytes": 4 * n}
        for k, v in exp_fields.items():
            if row.get(k) != v:
                fail(f"DY{year}: index {k}={row.get(k)!r}, expected {v!r}")
        path = os.path.join(a.data_root, row["sample_path"])
        with open(path, "rb") as fh:
            blob = fh.read()
        if len(blob) != 4 * n:
            fail(f"DY{year}: sample file has {len(blob)} bytes, expected {4 * n}")
        vals = rederive(os.path.join(a.downloads, "api", f"dy{year}"), n)
        if vals.tobytes() != blob:
            fail(f"DY{year}: sample bytes differ from independent re-derivation")
        if hashlib.sha256(blob).hexdigest() != row.get("sha256"):
            fail(f"DY{year}: sha256 mismatch with index")
        if sys.byteorder != "little":
            vals.byteswap()
        lo, hi = min(vals), max(vals)
        distinct = len(set(vals))
        gt16 = sum(1 for v in vals if v > 65535)
        if row.get("min") != lo or row.get("max") != hi or row.get("distinct_values") != distinct:
            fail(f"DY{year}: index min/max/distinct disagree with data")
        if lo == hi or distinct < 1000:
            fail(f"DY{year}: degenerate series (distinct={distinct})")
        counts = {}
        for v in vals:
            counts[v] = counts.get(v, 0) + 1
        top = max(counts.values()) / n
        if top >= 0.05:
            fail(f"DY{year}: one value fills {top:.1%} of the series")
        if gt16 / n < 0.01:
            fail(f"DY{year}: only {gt16} values exceed 65,535; uint32 would be a hollow width")
        print(f"verify_ok DY{year} values={n} min={lo} max={hi} distinct={distinct} "
              f"gt65535={gt16} ({gt16 / n:.1%}) top_value_share={top:.3%}")
        total_bytes += len(blob)
        total_values += n

    if ms.get("sample_count") != len(idx):
        fail(f"manifest sample_count {ms.get('sample_count')} != realized {len(idx)}")
    if ms.get("total_size_bytes") != total_bytes:
        fail(f"manifest total_size_bytes {ms.get('total_size_bytes')} != realized {total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify_total samples={len(idx)} values={total_values} bytes={total_bytes}")


if __name__ == "__main__":
    main()
