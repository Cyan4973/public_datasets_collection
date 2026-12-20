#!/usr/bin/env python3
"""Independent verifier for ooi_ce01issm_zplsc_azfp_125khz_echo_counts_u16.

Does not import azfp.py: re-reads the header fields at fixed byte offsets,
re-extracts the 125 kHz block with a byte-slice swap, and compares against the
emitted samples, the index and the manifest. Applies the same quality rule
(share of 65535 <= 0.30, median >= 16000, >= 1000 distinct values).
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "ooi_ce01issm_zplsc_azfp_125khz_echo_counts_u16"
SERIES_ID = "azfp_125khz_echo_counts_u16"
NB = 2650
REC = 124 + 4 * NB * 2
NREC = 240
CH_OFF = 124 + 1 * NB * 2  # 125 kHz block offset inside a record
# (byte offset, struct code, expected) of the pinned setting key fields.
FIELDS = [
    (0, ">H", 0xFD02),
    (8, ">I", 900),
    (26, ">4H", (64000,) * 4),
    (34, ">4H", (0,) * 4),
    (42, ">4H", (NB,) * 4),
    (50, ">4H", (1,) * 4),
    (58, ">H", 60),
    (60, ">H", 0),
    (64, ">H", 3),
    (70, ">4B", (0,) * 4),
    (78, ">B", 4),
    (84, ">4H", (1000,) * 4),
    (92, ">4H", (0, 1, 2, 3)),
    (100, ">4H", (38, 125, 200, 455)),
]


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_tsv(path):
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(header, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]


def rederive(data, serial, filename):
    if len(data) != NREC * REC:
        fail(f"{filename}: size {len(data)}")
    yy, mm, dd, hh = (int(filename[i:i + 2]) for i in (0, 2, 4, 6))
    out = bytearray()
    for i in range(NREC):
        base = i * REC
        for off, code, want in FIELDS:
            got = struct.unpack_from(code, data, base + off)
            got = got[0] if len(got) == 1 else got
            if got != want:
                fail(f"{filename} record {i}: field@{off}={got} expected {want}")
        if struct.unpack_from(">H", data, base + 4)[0] != serial:
            fail(f"{filename} record {i}: serial")
        y, mo, d, h = struct.unpack_from(">4H", data, base + 12)
        if (y, mo, d) != (2000 + yy, mm, dd) or h not in (hh, (hh + 1) % 24):
            fail(f"{filename} record {i}: timestamp {(y, mo, d, h)}")
        blk = data[base + CH_OFF: base + CH_OFF + 2 * NB]
        sw = bytearray(len(blk))
        sw[0::2] = blk[1::2]
        sw[1::2] = blk[0::2]
        out += sw
    return bytes(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = a.data_root
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly one series")
    ser = series[0]
    for k, v in (("role", "primary"), ("numeric_kind", "uint"), ("bit_width", 16), ("endianness", "little")):
        if ser.get(k) != v:
            fail(f"manifest {k}={ser.get(k)}")
    sources = read_tsv(os.path.join(a.recipe_dir, "sources.tsv"))
    plan = {(r["deployment"], r["filename"]): r for r in read_tsv(os.path.join(root, "downloads", DATASET_ID, "download_plan.tsv"))}
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    for line in open(idx_path):
        r = json.loads(line)
        if r["sample_path"] in index:
            fail(f"duplicate index row {r['sample_path']}")
        index[r["sample_path"]] = r
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f}" for f in os.listdir(sample_dir)}
    if on_disk != set(index):
        fail(f"sample files and index differ: {sorted(on_disk ^ set(index))[:5]}")
    expected_paths = set()
    hashes = set()
    total = 0
    sats = []
    n_excl = 0
    for row in sources:
        key = (row["deployment"], row["filename"])
        if key not in plan:
            fail(f"{key} not in download_plan.tsv")
        if row.get("sha256") and row["sha256"] != plan[key]["sha256"]:
            fail(f"{key}: pinned sha256 differs from download_plan")
        data = open(os.path.join(root, "downloads", DATASET_ID, row["deployment"], row["filename"]), "rb").read()
        if hashlib.sha256(data).hexdigest() != plan[key]["sha256"]:
            fail(f"{key}: download sha256 changed")
        le = rederive(data, int(row["serial"]), row["filename"])
        vals = struct.unpack(f"<{len(le) // 2}H", le)
        n = len(vals)
        sv = sorted(vals)
        median = sv[n // 2]
        sat = sv.count(65535) / n
        distinct = len(set(vals))
        ok = sat <= 0.30 and median >= 16000 and distinct >= 1000
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['deployment']}_{row['filename'][:8]}.bin"
        if not ok:
            n_excl += 1
            if rel in index:
                fail(f"{rel} fails the quality rule but was emitted")
            print(f"excluded {key} median={median} sat={sat:.4f} distinct={distinct}")
            continue
        if rel not in index:
            fail(f"{rel} passes the quality rule but is missing")
        expected_paths.add(rel)
        blob = open(os.path.join(root, rel), "rb").read()
        if blob != le:
            fail(f"{rel}: bytes differ from independent re-derivation")
        h = hashlib.sha256(blob).hexdigest()
        if h in hashes:
            fail(f"{rel}: duplicate sample content")
        hashes.add(h)
        if sv[0] == sv[-1]:
            fail(f"{rel}: constant")
        r = index[rel]
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(blob),
            "value_count": n, "min": sv[0], "max": sv[-1], "sha256": h,
        }
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{rel}: index {k}={r.get(k)} expected {v}")
        if n != NREC * NB:
            fail(f"{rel}: value count {n}")
        total += len(blob)
        sats.append(sat)
    if expected_paths != set(index):
        fail("index contains samples not derived from sources.tsv")
    if ser["sample_count"] != len(index):
        fail(f"manifest sample_count {ser['sample_count']} != {len(index)}")
    if ser["total_size_bytes"] != total:
        fail(f"manifest total_size_bytes {ser['total_size_bytes']} != {total}")
    if len(index) < 100:
        fail(f"only {len(index)} samples")
    print(f"verify ok samples={len(index)} excluded={n_excl} total_size_bytes={total} "
          f"sat_mean={sum(sats) / len(sats):.4f} sat_max={max(sats):.4f}")


if __name__ == "__main__":
    main()
