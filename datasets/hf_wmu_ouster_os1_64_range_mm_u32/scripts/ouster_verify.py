"""Independent verification of the WMU Ouster range_mm samples.

Re-derives every sample from the local footer + column-chunk downloads and
checks, without using ouster_range.py:
  * pins coverage: 47 files, 11 drives, one 50-scan row group each
  * footer sha256 and chunk sha256 (download record) match
  * page decode (owpq.read_column_chunk), then a separate row splitter that
    walks repetition/definition levels slot by slot: 50 rows x 65,536 values,
    no null elements -> byte-identical to the sample file on disk
  * per-sample index fields, sizes, sha256, min/max/zero/gt-u16 counts
  * same missing-value policy as build: 0 = no return, kept as-is; nulls fatal
  * per-scan degeneracy: not constant, >= 1,000 distinct non-zero values,
    no-return fraction in [0.05, 0.95], lag-64 smoothness >= max(0.30, 1.5 x lag-1 smoothness)
  * no duplicate scans (sha256), no stray files in the sample directory
  * collection-level: no-return fraction in [0.20, 0.80], max >= 100,000 mm,
    >= 0.2 % of values above 65,535 (the upper bytes are used)
  * manifest sample_count / total_size_bytes / type fields match the output
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tomllib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import owpq  # noqa: E402

DATASET_ID = "hf_wmu_ouster_os1_64_range_mm_u32"
SERIES_ID = "range_mm_u32"
ROW_LEN = 65536


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def read_pins(path):
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        rows = [dict(zip(head, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]
    for r in rows:
        for k in ("file_size", "footer_bytes", "rg_index", "rg_rows", "chunk_offset", "chunk_bytes", "num_values"):
            r[k] = int(r[k])
    return rows


def split_rows_slotwise(reps, defs, values, max_def, nrows):
    rows = []
    starts = []
    for i, (r, d) in enumerate(zip(reps, defs)):
        if d != max_def:
            fail(f"null list/element at slot {i} (def level {d})")
        if r == 0:
            starts.append(i)
        elif r != 1:
            fail(f"repetition level {r} at slot {i}")
    if len(starts) != nrows:
        fail(f"{len(starts)} rows, expected {nrows}")
    starts.append(len(reps))
    for a, b in zip(starts, starts[1:]):
        if b - a != ROW_LEN:
            fail(f"row of {b - a} values")
        rows.append(values[a * 4 : b * 4])
    return rows


def main(data_root, manifest_path):
    recipe = os.path.dirname(os.path.abspath(manifest_path))
    manifest = tomllib.load(open(manifest_path, "rb"))
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the range_mm_u32 series")
    s = series[0]
    for k, v in (("numeric_kind", "uint"), ("bit_width", 32), ("endianness", "little"), ("role", "primary")):
        if s.get(k) != v:
            fail(f"manifest series {k}={s.get(k)!r}, expected {v!r}")

    pins = read_pins(os.path.join(recipe, "pins.tsv"))
    if len(pins) != 47 or len({p["path"].split("/")[1] for p in pins}) != 11:
        fail("pins must cover 47 files across 11 drives")
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sums = dict(ln.rstrip("\n").split("\t") for ln in open(os.path.join(dl, "chunk_sha256.tsv")) if ln.strip())

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(ln) for ln in open(idx_path) if ln.strip()]
    by_path = {}
    for row in index:
        if row["sample_path"] in by_path:
            fail(f"duplicate index row {row['sample_path']}")
        by_path[row["sample_path"]] = row

    seen = set()
    digests = set()
    tot = {"values": 0, "zero": 0, "gt16": 0, "max": 0, "bytes": 0}
    for pin in pins:
        _, drive, _, fname = pin["path"].split("/")
        stem = fname[:-8]
        footer = open(os.path.join(dl, drive, f"{stem}.footer.bin"), "rb").read()
        crel = f"{drive}/{stem}.rg{pin['rg_index']}.range_mm.chunk.bin"
        chunk = open(os.path.join(dl, crel), "rb").read()
        if hashlib.sha256(footer).hexdigest() != pin["footer_sha256"] or len(footer) != pin["footer_bytes"]:
            fail(f"{pin['path']}: footer differs from pin")
        if len(chunk) != pin["chunk_bytes"] or hashlib.sha256(chunk).hexdigest() != sums.get(crel):
            fail(f"{crel}: chunk differs from the download record")
        meta, _ = owpq.read_footer(footer)
        leaf = owpq.schema_leaves(meta)["range_mm.list.element"]
        col = owpq.row_groups(meta)[pin["rg_index"]]["columns"]["range_mm.list.element"]
        if (col["chunk_start"], col["compressed"]) != (pin["chunk_offset"], pin["chunk_bytes"]):
            fail(f"{pin['path']}: chunk offsets differ from the footer")
        reps, defs, values = owpq.read_column_chunk(chunk, col, leaf)
        rows = split_rows_slotwise(reps, defs, values, leaf["max_def"], pin["rg_rows"])
        for k, raw in enumerate(rows):
            sif = pin["rg_index"] * 50 + k
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{drive}__{stem}__scan{sif:03d}.bin"
            row = by_path.get(rel)
            if row is None:
                fail(f"{rel} missing from the index")
            disk = open(os.path.join(data_root, rel), "rb").read()
            if disk != raw:
                fail(f"{rel}: bytes differ from the re-decoded scan")
            a = array("I")
            a.frombytes(disk)
            zeros = a.count(0)
            mn, mx = min(a), max(a)
            gt16 = sum(1 for x in a if x > 0xFFFF)
            nz_distinct = len(set(a)) - (1 if zeros else 0)
            sm = {}
            for lag in (1, 64):
                pairs = [(x, y) for x, y in zip(a, a[lag:]) if x and y]
                close = sum(1 for x, y in pairs if 100 * abs(x - y) <= 3 * max(x, y))
                sm[lag] = close / len(pairs) if pairs else 0.0
            digest = hashlib.sha256(disk).hexdigest()
            expect = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": ROW_LEN * 4,
                "value_count": ROW_LEN, "source_path": pin["path"], "row_group": pin["rg_index"],
                "row_in_group": k, "scan_in_file": sif, "drive": drive, "min": mn, "max": mx,
                "zero_count": zeros, "count_gt_u16": gt16, "sha256": digest,
            }
            for key, val in expect.items():
                if row.get(key) != val:
                    fail(f"{rel}: index {key}={row.get(key)!r}, recomputed {val!r}")
            if mx >= 1 << 20:
                fail(f"{rel}: value beyond 20 bits")
            if mn == mx or nz_distinct < 1000:
                fail(f"{rel}: degenerate scan")
            if not 0.05 <= zeros / ROW_LEN <= 0.95:
                fail(f"{rel}: no-return fraction {zeros / ROW_LEN:.3f}")
            if sm[64] < 0.30 or sm[64] < 1.5 * sm[1]:
                fail(f"{rel}: not azimuth-major (lag-64 smoothness {sm[64]:.3f}, lag-1 {sm[1]:.3f})")
            if digest in digests:
                fail(f"{rel}: duplicate scan")
            digests.add(digest)
            seen.add(rel)
            tot["values"] += ROW_LEN
            tot["zero"] += zeros
            tot["gt16"] += gt16
            tot["max"] = max(tot["max"], mx)
            tot["bytes"] += len(disk)
    if seen != set(by_path):
        fail(f"index has {len(set(by_path) - seen)} rows not derived from the pins")
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{n}" for n in os.listdir(sdir)}
    if on_disk != seen:
        fail(f"sample directory has {len(on_disk - seen)} stray / {len(seen - on_disk)} missing files")
    others = set(os.listdir(os.path.join(data_root, "samples", DATASET_ID))) - {SERIES_ID}
    if others:
        fail(f"unexpected series directories {sorted(others)}")
    n = len(seen)
    zf = tot["zero"] / tot["values"]
    gf = tot["gt16"] / tot["values"]
    if n != 2350:
        fail(f"{n} samples, expected 2350")
    if not 0.20 <= zf <= 0.80:
        fail(f"collection no-return fraction {zf:.4f}")
    if tot["max"] < 100000 or gf < 0.002:
        fail(f"upper bytes barely used (max {tot['max']}, frac>65535 {gf:.5f})")
    if s["sample_count"] != n or s["total_size_bytes"] != tot["bytes"]:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {n}/{tot['bytes']}")
    print(json.dumps({"verify": "ok", "samples": n, "bytes": tot["bytes"], "zero_fraction": round(zf, 5),
                      "fraction_gt_65535": round(gf, 5), "max_value": tot["max"]}, sort_keys=True))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        fail("usage: ouster_verify.py DATA_ROOT MANIFEST")
    main(*sys.argv[1:])
