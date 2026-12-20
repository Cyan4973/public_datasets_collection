"""Independent verification of the built Phred quality samples.

Re-derives every expected sample from the pinned prefixes with a separate
one-shot decoder (whole-prefix inflate + line split, not the streaming parser
used by build), then compares against the index, the sample files and the
manifest. Usage: python3 -I -B verify_samples.py DATA_ROOT RECIPE_DIR
"""

import csv
import hashlib
import json
import os
import sys
import tomllib
import zlib

DATASET_ID = "giab_hg002_ucsc_promethion_ont_read_phred_u8"
SERIES_ID = "ont_read_phred_u8"
PREFIX_BYTES = 100663296
HEAD_BYTES = 16777216
MIN_READ_LENGTH = 1000


def fail(msg):
    raise SystemExit("VERIFY FAILED: " + msg)


def inflate_prefix(raw):
    out = []
    while raw:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out.append(d.decompress(raw))
        raw = d.unused_data if d.eof else b""
    return b"".join(out)


def expected_samples(text, label, ordinal_str):
    lines = text.split(b"\n")
    # The last element is the unterminated tail (possibly empty); only
    # newline-terminated lines can belong to complete records.
    complete = lines[:-1]
    nrec = len(complete) // 4
    want_sample = b"sampleid=GM24185_" + ordinal_str.encode()
    for i in range(nrec):
        h, s, p, q = complete[4 * i:4 * i + 4]
        if h[:1] != b"@" or p[:1] != b"+" or len(s) != len(q):
            fail(f"{label} record {i + 1}: malformed FASTQ record")
        tokens = h.split(b" ")
        if not any(t == want_sample or t.startswith(want_sample + b"_") for t in tokens):
            fail(f"{label} record {i + 1}: unexpected sampleid in {h[:120]!r}")
        if len(q) < MIN_READ_LENGTH:
            continue
        vals = bytes(c - 33 for c in q) if min(q) >= 33 and max(q) <= 126 else None
        if vals is None:
            continue
        if min(vals) == max(vals):
            continue
        yield i + 1, len(s), vals


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    ddir = os.path.join(data_root, "downloads", DATASET_ID)
    sdir_rel = os.path.join("samples", DATASET_ID, SERIES_ID)
    sdir = os.path.join(data_root, sdir_rel)
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")

    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    ser = series[0]

    rows = [json.loads(line) for line in open(index_path, encoding="utf-8") if line.strip()]
    if not rows:
        fail("empty index")
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1)):
            if r.get(k) != v:
                fail(f"index row {r.get('sample_path')}: {k}={r.get(k)!r} expected {v!r}")
        if r["sample_size_bytes"] != r["value_count"]:
            fail(f"{r['sample_path']}: sample_size_bytes != value_count")

    sources = list(csv.DictReader(open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8"), delimiter="\t"))
    inv = list(csv.DictReader(open(os.path.join(ddir, "prefix_inventory.tsv"), encoding="utf-8"), delimiter="\t"))
    if len(sources) != 3 or len(inv) != 3:
        fail("expected 3 sources and 3 inventory rows")

    pos = 0
    hist = [0] * 256
    per_file = {}
    for src, r in zip(sources, inv):
        raw = open(os.path.join(ddir, r["prefix_file"]), "rb").read()
        if len(raw) != PREFIX_BYTES:
            fail(f"{r['prefix_file']}: size {len(raw)}")
        if hashlib.sha256(raw[:HEAD_BYTES]).hexdigest() != src["head16m_sha256"]:
            fail(f"{r['prefix_file']}: first 16 MiB sha256 mismatch vs sources.tsv")
        if hashlib.sha256(raw).hexdigest() != r["prefix_sha256"]:
            fail(f"{r['prefix_file']}: prefix sha256 mismatch vs inventory")
        text = inflate_prefix(raw)
        del raw
        n = 0
        for ordinal, read_len, vals in expected_samples(text, src["sample_label"], src["ordinal"]):
            if pos >= len(rows):
                fail("index has fewer rows than re-derived samples")
            row = rows[pos]
            pos += 1
            name = f"{src['sample_label']}_r{ordinal:07d}.bin"
            if row["sample_path"] != os.path.join(sdir_rel, name):
                fail(f"row {pos}: path {row['sample_path']} expected {name}")
            if row["record_ordinal"] != ordinal or row["read_length"] != read_len or row["value_count"] != len(vals):
                fail(f"row {pos}: ordinal/length mismatch")
            if row["flowcell_id"] != src["flowcell_id"] or row["source_file"] != src["file"]:
                fail(f"row {pos}: provenance mismatch")
            digest = hashlib.sha256(vals).hexdigest()
            with open(os.path.join(data_root, row["sample_path"]), "rb") as fh:
                stored = fh.read()
            if stored != vals or row["sha256"] != digest:
                fail(f"{row['sample_path']}: stored bytes differ from re-derived qualities")
            lo, hi = min(vals), max(vals)
            if lo == hi:
                fail(f"{row['sample_path']}: constant sample")
            if hi > 93 or row["min_value"] != lo or row["max_value"] != hi:
                fail(f"{row['sample_path']}: value range {lo}..{hi} / index {row['min_value']}..{row['max_value']}")
            for v in range(lo, hi + 1):
                c = vals.count(v)
                if c:
                    hist[v] += c
            n += 1
        del text
        per_file[src["sample_label"]] = n
        if n < 500:
            fail(f"{src['sample_label']}: only {n} samples")
        print(f"{src['sample_label']}: re-derived {n} samples, byte-identical")
    if pos != len(rows):
        fail(f"index has {len(rows)} rows, re-derived {pos}")

    on_disk = set(os.listdir(sdir))
    indexed = {os.path.basename(r["sample_path"]) for r in rows}
    if on_disk != indexed:
        fail(f"sample dir has {len(on_disk - indexed)} unindexed / {len(indexed - on_disk)} missing files")

    total = sum(r["value_count"] for r in rows)
    lengths = sorted(r["value_count"] for r in rows)
    median = lengths[len(lengths) // 2]
    distinct = sum(1 for c in hist if c)
    top = max(hist)
    if total < 10000 or median < 1000:
        fail(f"floor: total={total} median={median}")
    if total > 1_000_000_000:
        fail(f"primary bytes {total} exceed 1e9")
    if distinct < 40:
        fail(f"only {distinct} distinct Phred values (degenerate)")
    if top >= 0.8 * total:
        fail(f"one value holds {top / total:.1%} of all values")
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    print(f"verify ok: samples={len(rows)} total_bytes={total} median={median} max={lengths[-1]} "
          f"distinct={distinct} top_value_share={top / total:.4f} per_file={per_file}")


if __name__ == "__main__":
    main()
