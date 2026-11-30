#!/usr/bin/env python3
"""Independent verifier for nasa_pds_m2020_sherloc_raman_spectra_u16.

Does not import sherloc.py. Locates the region tables in each label with a
regex scan of the XML text, decodes each ERA CSV by walking all of its lines
(section title -> channel header -> run of integer lines) instead of jumping
to label offsets, cross-checks offsets and record counts with the label,
re-applies the quality policy, byte-compares every emitted sample, and checks
index fields and the manifest totals.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_m2020_sherloc_raman_spectra_u16"
CHANNELS = 2148
SERIES = {n: f"sherloc_era_region{n}_counts_u16" for n in (1, 2, 3)}
MIN_DISTINCT = 64
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def label_regions(xml: str) -> dict:
    out = {}
    for block in re.findall(r"<Table_Delimited>(.*?)</Table_Delimited>", xml, re.S):
        m = re.search(r"<name>ACTIVE SPECTRA REGION (\d)</name>", block)
        if not m:
            continue
        off = re.search(r'<offset unit="byte">(\d+)</offset>', block)
        rec = re.search(r"<records>(\d+)</records>", block)
        if not off or not rec:
            fail("region table without offset/records")
        rep = re.search(r"<repetitions>(\d+)</repetitions>", block)
        nfields = len(re.findall(r"<data_type>ASCII_Integer</data_type>", block))
        if not ((rep and rep.group(1) == str(CHANNELS) and nfields == 1) or (not rep and nfields == CHANNELS)):
            fail(f"region {m.group(1)}: label does not declare {CHANNELS} ASCII_Integer values per record")
        out[int(m.group(1))] = (int(rec.group(1)), int(off.group(1)))
    if sorted(out) != [1, 2, 3]:
        fail(f"label region tables {sorted(out)}")
    return out


def scan_csv(raw: bytes) -> dict:
    """Return {region: (first_data_byte_offset, array('H'))} by walking every line."""
    lines = raw.split(b"\r\n")
    starts, pos = [], 0
    for ln in lines:
        starts.append(pos)
        pos += len(ln) + 2
    out, i = {}, 0
    while i < len(lines):
        m = re.fullmatch(rb"ACTIVE_SPECTRA_REGION_(\d):", lines[i])
        if not m:
            i += 1
            continue
        n = int(m.group(1))
        if n in out:
            fail(f"duplicate region {n} section")
        hdr = lines[i + 1].split(b",")
        if hdr != [f"R{n}_Channel_{k}".encode() for k in range(CHANNELS)]:
            fail(f"region {n}: bad channel header")
        vals, j = array.array("H"), i + 2
        while j < len(lines) and lines[j] and all(t.isdigit() for t in lines[j].split(b",")):
            toks = lines[j].split(b",")
            if len(toks) != CHANNELS:
                fail(f"region {n} line {j}: {len(toks)} values")
            try:
                vals.extend(int(t) for t in toks)
            except OverflowError:
                fail(f"region {n} line {j}: value outside 0..65535")
            j += 1
        out[n] = (starts[i + 2], vals)
        i = j
    if sorted(out) != [1, 2, 3]:
        fail(f"CSV region sections {sorted(out)}")
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe, root = Path(a.recipe_dir), Path(a.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    rows = list(csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    ddir = root / "downloads" / DATASET_ID
    expected = {}
    zero_lead = {n: [] for n in SERIES}
    for r in rows:
        p = r["product"]
        craw = (ddir / f"{p}.CSV").read_bytes()
        xtxt = (ddir / f"{p}.xml").read_bytes()
        if hashlib.md5(craw).hexdigest() != r["csv_md5"] or hashlib.md5(xtxt).hexdigest() != r["xml_md5"]:
            fail(f"{p}: download MD5 mismatch")
        xml = xtxt.decode("utf-8")
        if f"<file_name>{p}.CSV</file_name>" not in xml:
            fail(f"{p}: label does not describe this CSV")
        lab = label_regions(xml)
        dec = scan_csv(craw)
        for n in SERIES:
            off, vals = dec[n]
            recs = len(vals) // CHANNELS
            if lab[n] != (recs, off):
                fail(f"{p} region {n}: label (records, offset) {lab[n]} != CSV scan {(recs, off)}")
            if recs == 0 or len(set(vals)) < MIN_DISTINCT:
                continue  # dropped by the quality policy
            lead = 0
            while lead < CHANNELS and not any(vals[k * CHANNELS + lead] for k in range(recs)):
                lead += 1
            zero_lead[n].append(lead)
            if sys.byteorder != "little":
                vals.byteswap()
            data = vals.tobytes()
            rel = f"samples/{DATASET_ID}/{SERIES[n]}/{int(r['ordinal']):03d}_{p.lower()}.bin"
            expected[rel] = (n, data, vals)

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(x) for x in idx_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(index) != len(expected) or {x["sample_path"] for x in index} != set(expected):
        fail(f"index has {len(index)} rows / paths differ from the {len(expected)} re-derived samples")
    for n, sid in SERIES.items():
        on_disk = {f"samples/{DATASET_ID}/{sid}/{f.name}" for f in (root / "samples" / DATASET_ID / sid).glob("*")}
        if on_disk != {k for k, v in expected.items() if v[0] == n}:
            fail(f"{sid}: sample directory contents differ from expectation")
    totals = {sid: [0, 0] for sid in SERIES.values()}
    hashes = set()
    for row in index:
        for k in REQUIRED_INDEX:
            if k not in row:
                fail(f"index row missing {k}")
        n, data, vals = expected[row["sample_path"]]
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES[n], "uint", 16, "little", 2):
            fail(f"{row['sample_path']}: bad index type fields")
        disk = (root / row["sample_path"]).read_bytes()
        if disk != data:
            fail(f"{row['sample_path']}: bytes differ from independent decode")
        if row["sample_size_bytes"] != len(data) or row["value_count"] != len(vals):
            fail(f"{row['sample_path']}: size fields wrong")
        if row["shape"] != [len(vals) // CHANNELS, CHANNELS]:
            fail(f"{row['sample_path']}: shape wrong")
        if (row["min"], row["max"]) != (min(vals), max(vals)) or row["max"] <= row["min"]:
            fail(f"{row['sample_path']}: min/max wrong or constant")
        if abs(row["zero_fraction"] - vals.count(0) / len(vals)) > 1e-6:
            fail(f"{row['sample_path']}: zero_fraction wrong")
        if row["sha256"] != hashlib.sha256(data).hexdigest():
            fail(f"{row['sample_path']}: sha256 wrong")
        hashes.add(row["sha256"])
        totals[SERIES[n]][0] += 1
        totals[SERIES[n]][1] += len(data)
    if len(hashes) != len(index):
        fail("duplicate samples")
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid, (cnt, size) in totals.items():
        if cnt < 20:
            fail(f"{sid}: only {cnt} samples")
        s = mseries.get(sid)
        if s is None or s["sample_count"] != cnt or s["total_size_bytes"] != size:
            fail(f"{sid}: manifest sample_count/total_size_bytes {s and (s['sample_count'], s['total_size_bytes'])} "
                 f"!= realized {(cnt, size)}")
        vc = sorted(x["value_count"] for x in index if x["series_id"] == sid)
        print(f"{sid}: samples={cnt} bytes={size} median_values={vc[len(vc) // 2]} "
              f"leading_zero_channels max={max(zero_lead[[k for k, v in SERIES.items() if v == sid][0]])}")
    print(f"verify_ok samples={len(index)} bytes={sum(t[1] for t in totals.values())}")


if __name__ == "__main__":
    main()
