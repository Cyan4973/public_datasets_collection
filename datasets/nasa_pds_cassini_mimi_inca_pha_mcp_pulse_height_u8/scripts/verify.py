#!/usr/bin/env python3
"""Independent verification (does not import the build parser).

For every pinned day: md5/size of the local CSV, a byte-level re-parse
(bytes.split on CRLF and comma) of the 'sci' rows' Pulse_Height_Front /
Pulse_Height_Rear columns, byte-exact comparison with the emitted samples,
index row fields and sha256, value range 0..255, >1 distinct value per
sample, series-level non-degeneracy, floors, and manifest totals.
"""
import argparse
import hashlib
import json
import os
import statistics
import tomllib

DATASET_ID = "nasa_pds_cassini_mimi_inca_pha_mcp_pulse_height_u8"
SERIES = [("inca_pha_front_start_mcp_pulse_height_u8", "Pulse_Height_Front", 16),
          ("inca_pha_rear_stop_mcp_pulse_height_u8", "Pulse_Height_Rear", 17)]


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def reparse(path):
    data = open(path, "rb").read()
    lines = data.split(b"\r\n")
    if lines[-1] != b"":
        fail(f"{path}: does not end with CRLF")
    lines.pop()
    head = lines[0].split(b",")
    if head[16] != b'"Pulse_Height_Front"' or head[17] != b'"Pulse_Height_Rear"' or len(head) != 22:
        fail(f"{path}: header layout {head[16:18]!r}")
    purposes = [ln.split(b",", 1)[0] for ln in lines[1:7]]
    if purposes != [b'"valid_min"', b'"valid_max"', b'"min"', b'"max"', b'"mean"', b'"stdev"']:
        fail(f"{path}: summary rows {purposes!r}")
    cols = (bytearray(), bytearray())
    for ln in lines[7:]:
        p = ln.split(b",")
        if p[0] != b'"sci"' or len(p) != 22:
            fail(f"{path}: unexpected data row {ln[:60]!r}")
        for k, c in enumerate((16, 17)):
            if not p[c].isdigit() or not 0 <= int(p[c]) <= 255:
                fail(f"{path}: value {p[c]!r} out of 0..255")
            cols[k].append(int(p[c]))
    return data, cols


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root, rdir = args.data_root, args.recipe_dir
    manifest = tomllib.loads(open(os.path.join(rdir, "manifest.toml"), encoding="utf-8").read())
    days = [ln.rstrip("\n").split("\t") for ln in open(os.path.join(rdir, "days.tsv"), encoding="utf-8") if ln.strip()][1:]
    if len(days) != 60 or len({d[0] for d in days}) != 60:
        fail("days.tsv must list 60 distinct days")
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(ln) for ln in open(idx_path, encoding="utf-8")]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index) or len(index) != 2 * len(days):
        fail(f"index has {len(index)} rows, expected {2 * len(days)}")

    dl = os.path.join(root, "downloads", DATASET_ID)
    per_series = {sid: {"n": 0, "bytes": 0, "sizes": [], "hist": [0] * 256} for sid, _, _ in SERIES}
    for day, fname, _year, size, md5, records, _lsha in days:
        data, cols = reparse(os.path.join(dl, fname))
        if len(data) != int(size) or hashlib.md5(data).hexdigest() != md5:
            fail(f"{fname}: size/md5 differs from days.tsv pin")
        for (sid, field, _c), col in zip(SERIES, cols):
            if len(col) != int(records):
                fail(f"{fname}: {len(col)} sci rows != pinned {records}")
            rel = f"samples/{DATASET_ID}/{sid}/IPHA0_{day}_{field.lower()}.bin"
            row = by_path.get(rel) or fail(f"index lacks {rel}")
            blob = open(os.path.join(root, rel), "rb").read()
            if blob != bytes(col):
                fail(f"{rel}: bytes differ from independent re-parse")
            expect = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "uint", "bit_width": 8,
                      "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(blob),
                      "value_count": len(blob), "sha256": hashlib.sha256(blob).hexdigest(),
                      "min": min(blob), "max": max(blob), "source_file": fname, "source_field": field}
            for k, v in expect.items():
                if row.get(k) != v:
                    fail(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
            if len(set(blob)) < 2:
                fail(f"{rel}: constant sample")
            s = per_series[sid]
            s["n"] += 1
            s["bytes"] += len(blob)
            s["sizes"].append(len(blob))
            for b in blob:
                s["hist"][b] += 1
        print(f"ok day={day} events={records}")

    ms = {s["id"]: s for s in manifest["series"]}
    total_primary = 0
    sizes_all = []
    for sid, field, _c in SERIES:
        s = per_series[sid]
        m = ms.get(sid) or fail(f"manifest lacks series {sid}")
        if m.get("role") != "primary" or m.get("bit_width") != 8 or m.get("numeric_kind") != "uint":
            fail(f"{sid}: manifest role/width/kind")
        if m.get("source_field") != field:
            fail(f"{sid}: manifest source_field {m.get('source_field')!r}")
        if m.get("sample_count") != s["n"] or m.get("total_size_bytes") != s["bytes"]:
            fail(f"{sid}: manifest sample_count/total_size_bytes {m.get('sample_count')}/{m.get('total_size_bytes')} "
                 f"!= realized {s['n']}/{s['bytes']}")
        top = max(s["hist"]) / s["bytes"]
        distinct = sum(1 for h in s["hist"] if h)
        if distinct < 16 or top >= 0.8:
            fail(f"{sid}: degenerate series (distinct={distinct}, mode share={top:.3f})")
        total_primary += s["bytes"]
        sizes_all += s["sizes"]
        print(f"series={sid} samples={s['n']} bytes={s['bytes']} distinct={distinct} mode_share={top:.3f} "
              f"median_values={statistics.median(s['sizes'])}")
    if total_primary < 100_000 or statistics.median(sizes_all) < 1000 or total_primary > 1_000_000_000:
        fail("acceptance floors / cap not met")
    print(f"VERIFY OK primary_bytes={total_primary} samples={len(sizes_all)}")


if __name__ == "__main__":
    main()
