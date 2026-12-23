#!/usr/bin/env python3
"""Independent verifier for olmo_pes2o_dolma2_token_ids_u32.

Re-derives every sample from the local 10 MiB prefixes with a different code
path than build (byte-pattern EOS search at 4-byte-aligned offsets and
memoryview casts instead of array.index), then checks every sample byte,
every index field, the filters, the manifest totals and degeneracy rules.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import statistics
import sys
import tomllib
from pathlib import Path

DATASET_ID = "olmo_pes2o_dolma2_token_ids_u32"
SERIES_ID = "pes2o_s2orc_dolma2_token_ids_u32"
EOS_LE = (100257).to_bytes(4, "little")
VOCAB = 100278
PREFIX = 10485760
MIN_TOKENS = 1000
EXCLUDED_ABSTRACT_PARTS = {"06", "12", "16", "17", "18", "19", "20", "24"}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def eos_offsets(blob: bytes) -> list[int]:
    out = []
    pos = blob.find(EOS_LE)
    while pos != -1:
        if pos % 4 == 0:
            out.append(pos)
            pos = blob.find(EOS_LE, pos + 4)
        else:
            pos = blob.find(EOS_LE, pos + 1)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe", type=Path, required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        fail("verifier uses native memoryview casts; run on a little-endian host")
    root, recipe = a.data_root, a.recipe

    parts = []
    for line in (recipe / "parts.tsv").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            f = line.split("\t")
            parts.append((f[0], f[3]))
    names = [p for p, _ in parts]
    if len(names) != 18 or set(names) & EXCLUDED_ABSTRACT_PARTS or set(names) | EXCLUDED_ABSTRACT_PARTS != {f"{i:02d}" for i in range(26)}:
        fail("parts.tsv must hold exactly the 18 full-text parts (26 minus the 8 abstract-only parts)")

    # 1. independent re-derivation
    expected = {}
    order = []
    seen = set()
    for part, head_sha in parts:
        blob = (root / "downloads" / DATASET_ID / f"part-{part}-00000.prefix.bin").read_bytes()
        if len(blob) != PREFIX:
            fail(f"part-{part} prefix size {len(blob)}")
        if hashlib.sha256(blob[:65536]).hexdigest() != head_sha:
            fail(f"part-{part} head SHA-256 mismatch")
        start = 0
        for ordinal, off in enumerate(eos_offsets(blob)):
            body = blob[start:off]
            start = off + 4
            if len(body) < 4 * MIN_TOKENS:
                continue
            digest = hashlib.sha256(body).hexdigest()
            if digest in seen:
                continue
            seen.add(digest)
            key = f"samples/{DATASET_ID}/{SERIES_ID}/part-{part}_doc-{ordinal:05d}.bin"
            expected[key] = (part, ordinal, (off - len(body)) // 4, body, digest)
            order.append(key)

    # 2. index
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if [r["sample_path"] for r in rows] != order:
        fail(f"index sample list differs from re-derivation ({len(rows)} indexed vs {len(order)} expected)")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(k).name for k in order):
        fail("sample directory holds files not in the re-derivation")

    above_total = 0
    total_values = 0
    lengths = []
    global_counts = collections.Counter()
    for r in rows:
        part, ordinal, tok_off, body, digest = expected[r["sample_path"]]
        data = (root / r["sample_path"]).read_bytes()
        if data != body:
            fail(f"{r['sample_path']}: bytes differ from the source slice")
        vals = memoryview(data).cast("I")
        n = len(vals)
        mn, mx = min(vals), max(vals)
        distinct = len(set(vals))
        above = sum(1 for v in vals if v > 65535)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": n,
            "source_part": part, "doc_ordinal": ordinal, "token_offset": tok_off, "min": mn, "max": mx,
            "distinct_ids": distinct, "ids_above_65535": above, "sha256": digest,
            "source_url": f"http://olmo-data.org/preprocessed/pes2o/allenai/dolma2-tokenizer/part-{part}-00000.npy",
        }
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{r['sample_path']}: index field {k}={r.get(k)!r}, re-derived {v!r}")
        if mx >= VOCAB or mx == 100257:
            fail(f"{r['sample_path']}: id {mx} out of vocabulary or EOS inside a document")
        if n < MIN_TOKENS:
            fail(f"{r['sample_path']}: {n} tokens below {MIN_TOKENS}")
        if distinct < 100 or mn == mx:
            fail(f"{r['sample_path']}: degenerate ({distinct} distinct ids)")
        half = (n // 2) * 4
        if data[:half] == data[half:2 * half]:
            fail(f"{r['sample_path']}: first half repeats as second half")
        above_total += above
        total_values += n
        lengths.append(n)
        if len(global_counts) < 200000:
            global_counts.update(vals[:2000])

    # 3. aggregate rules
    median = statistics.median(lengths)
    frac = above_total / total_values
    if len(rows) < 1000:
        fail(f"only {len(rows)} samples")
    if median < MIN_TOKENS:
        fail(f"median sample {median} values below floor")
    if not (0.005 <= frac <= 0.10):
        fail(f"fraction of ids above 65535 = {frac:.4f}; expected the 17-bit dolma2 tail")
    if len(global_counts) < 20000:
        fail(f"only {len(global_counts)} distinct ids in sampled heads; vocabulary use looks degenerate")
    parts_hit = {expected[r['sample_path']][0] for r in rows}
    if parts_hit != set(names):
        fail(f"parts without samples: {sorted(set(names) - parts_hit)}")

    m = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in m["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(m["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != 4 * total_values:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{4 * total_values}")
    print(f"verify_ok samples={len(rows)} values={total_values} bytes={4 * total_values} median={median} "
          f"above_65535={frac:.4f} parts={len(parts_hit)}")


if __name__ == "__main__":
    main()
