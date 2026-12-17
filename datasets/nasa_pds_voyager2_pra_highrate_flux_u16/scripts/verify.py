#!/usr/bin/env python3
"""Independent verification of the Voyager 2 PRA high-rate channel samples.

usage: verify.py <recipe_dir> <data_root>

Re-derives every expected sample from the downloaded DAT files with a separate
decoder (struct big-endian unpack + slicing, not build.py's array byteswap),
applies the same emission rule, byte-compares every sample, and checks the
index, manifest totals, floors and degeneracy.
"""
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "nasa_pds_voyager2_pra_highrate_flux_u16"
DAT_SIZE = 1280028
N = 160000
CHANNELS = {  # series_id -> (F index 1..4, frequency)
    "pra_f1_921khz_mb_u16": (1, 921600),
    "pra_f4_307khz_mb_u16": (4, 307200),
}
REQUIRED_INDEX = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def channel(data, findex):
    # F1/F2 pairs start at byte 28 (label pointer 29), F3/F4 at 640028 (pointer 640029).
    base = 28 if findex in (1, 2) else 640028
    words = struct.unpack(">320000H", data[base:base + 640000])
    return words[(findex - 1) % 2::2]


def emitted(vals):
    c = collections.Counter(vals)
    return not (2 * c.get(0, 0) >= N or 5 * max(c.values()) >= 4 * N or len(c) < 16), c


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    srcs = [l.rstrip("\n").split("\t") for l in open(os.path.join(recipe_dir, "sources.tsv"), encoding="ascii")]
    hdr, srcs = srcs[0], srcs[1:]
    col = {k: i for i, k in enumerate(hdr)}
    if len(srcs) != 153 or len({r[col["product_id"]] for r in srcs}) != 153:
        fail("sources.tsv must list 153 distinct frames")

    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(index_path, encoding="ascii")]
    by_path = {}
    for row in index:
        missing = REQUIRED_INDEX - set(row)
        if missing:
            fail(f"index row lacks {missing}")
        if (row["dataset_id"] != DATASET_ID or row["numeric_kind"] != "uint" or row["bit_width"] != 16
                or row["endianness"] != "little" or row["element_size_bytes"] != 2
                or row["value_count"] != N or row["sample_size_bytes"] != 2 * N
                or row["series_id"] not in CHANNELS):
            fail(f"bad index row {row['sample_path']}")
        if row["sample_path"] in by_path:
            fail(f"duplicate index path {row['sample_path']}")
        by_path[row["sample_path"]] = row

    expected = {}
    series_vals = {s: collections.Counter() for s in CHANNELS}
    hashes = set()
    dl = os.path.join(data_root, "downloads", DATASET_ID, "frames")
    for r in srcs:
        product = r[col["product_id"]]
        raw = open(os.path.join(dl, product + ".DAT"), "rb").read()
        if len(raw) != DAT_SIZE or hashlib.md5(raw).hexdigest() != r[col["dat_md5"]]:
            fail(f"{product}.DAT size/MD5 mismatch with sources.tsv")
        if raw[7] != 2 or struct.unpack(">4I", raw[11:27]) != (921600, 614400, 614400, 307200) or raw[27] != 200:
            fail(f"{product}: header")
        chans = {}
        for sid, (fi, freq) in CHANNELS.items():
            vals = channel(raw, fi)
            chans[sid] = vals
            keep, counts = emitted(vals)
            path = f"samples/{DATASET_ID}/{sid}/{product}.u16"
            if not keep:
                if path in by_path:
                    fail(f"{path} should have been dropped by the emission rule")
                continue
            expected[path] = True
            row = by_path.get(path)
            if row is None:
                fail(f"missing index row for {path}")
            payload = open(os.path.join(data_root, path), "rb").read()
            if payload != struct.pack("<160000H", *vals):
                fail(f"{path}: bytes differ from re-derived channel")
            sha = hashlib.sha256(payload).hexdigest()
            if sha != row.get("sha256"):
                fail(f"{path}: sha256 mismatch")
            if sha in hashes:
                fail(f"{path}: duplicate sample content")
            hashes.add(sha)
            nonzero = [v for v in counts if v]
            if (row.get("zero_count") != counts.get(0, 0) or row.get("distinct_values") != len(counts)
                    or row.get("max") != max(counts) or row.get("min_nonzero") != min(nonzero)
                    or row.get("center_frequency_hz") != freq or row.get("product_id") != product
                    or row.get("start_time") != r[col["start_time"]] or row.get("shape") != [400, 400]):
                fail(f"{path}: index statistics mismatch")
            series_vals[sid].update(counts)
        if chans["pra_f1_921khz_mb_u16"] == chans["pra_f4_307khz_mb_u16"]:
            fail(f"{product}: F1 and F4 identical")
    extra = set(by_path) - set(expected)
    if extra:
        fail(f"index rows without expected sample: {sorted(extra)[:3]}")
    for sid in CHANNELS:
        on_disk = {f"samples/{DATASET_ID}/{sid}/{f}" for f in os.listdir(os.path.join(data_root, "samples", DATASET_ID, sid))}
        want = {p for p in expected if f"/{sid}/" in p}
        if on_disk != want:
            fail(f"{sid}: files on disk differ from expected set")

    total_bytes = 0
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid in CHANNELS:
        rows = [x for x in index if x["series_id"] == sid]
        size = sum(x["sample_size_bytes"] for x in rows)
        total_bytes += size
        c = series_vals[sid]
        tot = sum(c.values())
        if len(rows) < 20:
            fail(f"{sid}: only {len(rows)} samples")
        if len([v for v in c if v]) < 40:
            fail(f"{sid}: fewer than 40 distinct nonzero levels overall")
        if max(c.values()) * 2 > tot:
            fail(f"{sid}: one value above 50 % of the series")
        if c.get(0, 0) * 10 > tot:
            fail(f"{sid}: zero (no data) above 10 % of the series")
        m = mseries.get(sid)
        if m is None or m.get("role") != "primary":
            fail(f"{sid}: manifest primary series missing")
        if m["sample_count"] != len(rows) or m["total_size_bytes"] != size:
            fail(f"{sid}: manifest sample_count/total_size_bytes {m['sample_count']}/{m['total_size_bytes']} "
                 f"!= realized {len(rows)}/{size}")
        print(f"verify series={sid} samples={len(rows)} bytes={size} distinct_nonzero={len([v for v in c if v])} "
              f"zero_fraction={c.get(0, 0) / tot:.4f} top={c.most_common(1)[0]}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB cap")
    if len(index) * N < 10000:
        fail("below value floor")
    print(f"verify ok samples={len(index)} bytes={total_bytes}")


if __name__ == "__main__":
    main()
