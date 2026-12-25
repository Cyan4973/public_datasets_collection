#!/usr/bin/env python3
"""Independent re-derivation and checks for the eCLIP log2FC samples.

Does not import eclip_bed.py: re-hashes each download (md5 against
sources.tsv), inflates it with zlib (multi-member aware), splits the raw
bytes itself and converts column 7 with float(bytes), then compares the
result byte-for-byte with the stored sample and recomputes every index field.
"""
import argparse
import collections
import hashlib
import json
import math
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "encode_eclip_rbp_input_normalized_peak_log2_enrichment_f64"
SERIES_ID = "eclip_peak_log2_fold_enrichment_f64"
EXPECTED_FILES = 446
ANALYSIS_STEP = "eclip-normalization-step-v-1-0"
MAX_SIG_DIGITS = 15


def sig_digits(tok: bytes) -> int:
    mant = tok.lstrip(b"+-").lower().split(b"e")[0].replace(b".", b"")
    return len(mant.strip(b"0"))


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def inflate_gzip(data: bytes, where: str) -> bytes:
    out = []
    while data:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out.append(d.decompress(data))
        if not d.eof:
            fail(f"{where}: truncated gzip stream")
        data = d.unused_data
    return b"".join(out)


def derive(path: str, where: str):
    raw = open(path, "rb").read()
    text = inflate_gzip(raw, where)
    if not text.endswith(b"\n"):
        fail(f"{where}: no trailing newline")
    vals = []
    blocks = 0
    prev_key = prev_p = None
    for i, line in enumerate(text[:-1].split(b"\n")):
        f = line.split(b"\t")
        if len(f) != 10 or f[8] != b"-1" or f[9] != b"-1" or f[5] not in (b"+", b"-"):
            fail(f"{where} row {i}: bad layout {f!r}")
        if not (f[1].isdigit() and f[2].isdigit() and int(f[2]) > int(f[1])):
            fail(f"{where} row {i}: bad coordinates")
        v = float(f[6])
        p = float(f[7])
        if not (math.isfinite(v) and math.isfinite(p) and p >= 0.0):
            fail(f"{where} row {i}: non-finite or negative field {f[6]!r}/{f[7]!r}")
        if sig_digits(f[6]) > MAX_SIG_DIGITS:
            fail(f"{where} row {i}: log2FC token {f[6]!r} exceeds {MAX_SIG_DIGITS} significant digits")
        key = (f[0], f[5])
        if key != prev_key:
            blocks += 1
            prev_key = key
        elif p > prev_p:
            fail(f"{where} row {i}: -log10 p increases within (chrom, strand) block {key!r}")
        prev_p = p
        vals.append(v)
    return hashlib.md5(raw).hexdigest(), vals, blocks


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()

    man = tomllib.loads(open(os.path.join(a.recipe_dir, "manifest.toml"), encoding="utf-8").read())
    if len(man["series"]) != 1 or man["series"][0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    ser = man["series"][0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"], ser.get("role")) != ("float", 64, "little", "primary"):
        fail("manifest series typing")

    src = []
    with open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            src.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    if len(src) != EXPECTED_FILES:
        fail(f"sources.tsv has {len(src)} rows")
    keys = {(r["experiment"], r["biological_replicate"]) for r in src}
    if len(keys) != len(src) or {r["biological_replicate"] for r in src} != {"1", "2"}:
        fail("sources.tsv must hold exactly one file per (experiment, replicate 1/2)")
    if any(r["analysis_step"] != ANALYSIS_STEP for r in src):
        fail(f"sources.tsv rows must all be analysis_step {ANALYSIS_STEP}")
    if {r["biosample_term_name"] for r in src} != {"K562", "HepG2"}:
        fail("sources.tsv biosamples must be K562 and HepG2 only")

    idx_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    idx = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    if len(idx) != len(src):
        fail(f"index has {len(idx)} rows, sources {len(src)}")
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sdir))
    names = [f"{r['experiment']}.rep{r['biological_replicate']}.{r['accession']}.bin" for r in src]
    if on_disk != sorted(names):
        fail("sample files on disk do not match sources.tsv")

    dl = os.path.join(a.data_root, "downloads", DATASET_ID, "files")
    seen = set()
    total_bytes = total_values = total_neg = 0
    max_top = 0.0
    block_counts = []
    nonincr_fracs = []
    gmin, gmax = math.inf, -math.inf
    for r, row, name in zip(src, idx, names):
        acc = r["accession"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        req = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "float",
               "bit_width": 64, "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
               "source_accession": acc}
        for k, v in req.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} != {v!r}")
        gz = os.path.join(dl, acc + ".bed.gz")
        if os.path.getsize(gz) != int(r["file_size"]):
            fail(f"{acc}: download size")
        md5, vals, blocks = derive(gz, acc)
        block_counts.append(blocks)
        nonincr = sum(1 for x, y in zip(vals, vals[1:]) if y <= x) / max(1, len(vals) - 1)
        nonincr_fracs.append(nonincr)
        if md5 != r["md5sum"]:
            fail(f"{acc}: md5 {md5} != pinned {r['md5sum']}")
        expect = struct.pack("<%dd" % len(vals), *vals)
        got = open(os.path.join(a.data_root, rel), "rb").read()
        if got != expect:
            fail(f"{name}: bytes differ from independent re-derivation")
        stored = struct.unpack("<%dd" % (len(got) // 8), got)
        sha = hashlib.sha256(got).hexdigest()
        if sha in seen:
            fail(f"{name}: duplicate sample")
        seen.add(sha)
        cnt = collections.Counter(stored)
        distinct = len(cnt)
        top = cnt.most_common(1)[0][1] / len(stored)
        neg = sum(1 for v in stored if v < 0.0)
        if distinct < 20 or top >= 0.8:
            fail(f"{name}: degenerate distinct={distinct} top_fraction={top:.3f}")
        checks = {"sha256": sha, "sample_size_bytes": len(got), "value_count": len(stored), "min": min(stored),
                  "max": max(stored), "negative_count": neg, "distinct_count": distinct,
                  "top_value_fraction": round(top, 6)}
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} != recomputed {v!r}")
        total_bytes += len(got)
        total_values += len(stored)
        total_neg += neg
        max_top = max(max_top, top)
        gmin, gmax = min(gmin, min(stored)), max(gmax, max(stored))
    if ser["sample_count"] != len(idx) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(idx)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    vc = sorted(r["value_count"] for r in idx)
    print(f"verify ok samples={len(idx)} values={total_values} bytes={total_bytes} "
          f"median_values={vc[len(vc) // 2]} min_values={vc[0]} negative_fraction={total_neg / total_values:.4f} "
          f"max_top_value_fraction={max_top:.4f} range=[{gmin}, {gmax}]")
    nf = sorted(nonincr_fracs)
    print(f"regime ok: all files {ANALYSIS_STEP}, <= {MAX_SIG_DIGITS} significant digits, -log10 p non-increasing "
          f"within (chrom, strand) blocks; blocks/file {min(block_counts)}-{max(block_counts)}; "
          f"log2FC non-increasing adjacent-pair fraction min={nf[0]:.3f} median={nf[len(nf) // 2]:.3f} max={nf[-1]:.3f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
