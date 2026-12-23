#!/usr/bin/env python3
"""Independent verifier for fasttext_cc_crawl_word_vectors_f64.

Re-derives every sample with a different decode path than the builder (gzip.GzipFile
line reader, rsplit, exact integer-code parse: value = code / 10**4, which Python rounds
correctly, so it equals the correctly rounded decimal parse) and compares bytes.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "fasttext_cc_crawl_word_vectors_f64"
SERIES_ID = "cc_word_vectors_f64"
ROWS, DIMS = 2000, 300
NUM = re.compile(rb"(-?)([0-9]+)\.([0-9]{4})")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def rederive(prefix: bytes) -> tuple[bytes, bytes, int]:
    gz = gzip.GzipFile(fileobj=io.BytesIO(prefix))
    lines = []
    for _ in range(ROWS + 1):
        try:
            line = gz.readline()
        except EOFError:
            fail("gzip prefix ended before header + 2000 rows")
        if not line.endswith(b"\n"):
            fail("prefix does not hold header + 2000 complete rows")
        lines.append(line)
    slice_bytes = b"".join(lines)
    head = lines[0].strip().split(b" ")
    if len(head) != 2 or int(head[1]) != DIMS or int(head[0]) < ROWS:
        fail(f"bad header {lines[0][:40]!r}")
    vals = []
    for i, line in enumerate(lines[1:], start=1):
        parts = line.rstrip(b"\n").rstrip(b" ").rsplit(b" ", DIMS)
        if len(parts) != DIMS + 1 or not parts[0]:
            fail(f"row {i}: cannot isolate word + {DIMS} components")
        for tok in parts[1:]:
            m = NUM.fullmatch(tok)
            if not m:
                fail(f"row {i}: token {tok[:20]!r} off the 4-decimal lattice")
            code = int(m.group(2) + m.group(3))
            v = code / 10000
            if m.group(1):
                v = -v
            vals.append(v)
    return slice_bytes, struct.pack(f"<{len(vals)}d", *vals), int(head[0])


def main() -> int:
    ap = argparse.ArgumentParser()
    for name in ("manifest", "languages", "downloads", "index", "data-root"):
        ap.add_argument(f"--{name}", required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    dl = Path(a.downloads)
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series")
    ser = series[0]

    langs = []
    for line in Path(a.languages).read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#"):
            f = line.split("\t")
            langs.append((f[0], int(f[1]), f[2], None if f[4] == "-" else f[4]))
    records = {}
    for line in (dl / "prefix_manifest.jsonl").read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        records[r["lang"]] = r
    index = [json.loads(l) for l in Path(a.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_lang = {r["language"]: r for r in index}
    if len(index) != len(langs) or set(by_lang) != {l[0] for l in langs}:
        fail(f"index has {len(index)} rows / languages mismatch vs {len(langs)} pinned")

    sample_dir = data_root / ser["output_path"]
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"cc_{l[0]}.bin" for l in langs):
        fail("sample directory contents do not match the pinned language list")

    total_bytes = 0
    digests = set()
    f32_exact = 0
    total_vals = 0
    for lang, length, etag, pin in langs:
        row = by_lang[lang]
        rec = records.get(lang)
        if rec is None:
            fail(f"{lang}: no download record")
        prefix = (dl / f"cc.{lang}.300.vec.gz.prefix").read_bytes()
        slice_bytes, expected, vocab = rederive(prefix)
        sha_slice = hashlib.sha256(slice_bytes).hexdigest()
        if sha_slice != rec["slice_sha256"] or sha_slice != row["slice_sha256"]:
            fail(f"{lang}: slice sha256 mismatch")
        if pin and sha_slice != pin:
            fail(f"{lang}: slice sha256 differs from authoring pin")
        if row["source_etag"] != etag or row["source_content_length"] != length or row["vocab_header"] != vocab:
            fail(f"{lang}: source identity fields mismatch")
        path = data_root / row["sample_path"]
        payload = path.read_bytes()
        if payload != expected:
            fail(f"{lang}: sample bytes differ from independent re-derivation")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
            "float_format": "ieee754", "sample_size_bytes": len(payload),
            "value_count": ROWS * DIMS, "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{lang}: index field {k}={row.get(k)!r} expected {v!r}")
        vals = struct.unpack(f"<{ROWS * DIMS}d", payload)
        if any(not math.isfinite(v) for v in vals):
            fail(f"{lang}: non-finite value")
        lo, hi = min(vals), max(vals)
        if row["min"] != lo or row["max"] != hi:
            fail(f"{lang}: index min/max mismatch")
        if not (-20.0 < lo < 0.0 < hi < 20.0):
            fail(f"{lang}: implausible range {lo}..{hi}")
        distinct = len(set(vals))
        if distinct < 1000 or row["distinct_values"] != distinct:
            fail(f"{lang}: degenerate or mismatched distinct count {distinct}")
        rows = {payload[i * DIMS * 8:(i + 1) * DIMS * 8] for i in range(ROWS)}
        if len(rows) < ROWS * 0.99:
            fail(f"{lang}: too many duplicate word vectors ({ROWS - len(rows)})")
        if checks["sha256"] in digests:
            fail(f"{lang}: duplicate sample payload")
        digests.add(checks["sha256"])
        f32_exact += sum(1 for v in vals if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        total_vals += len(vals)
        total_bytes += len(payload)

    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest counts ({ser['sample_count']}, {ser['total_size_bytes']}) != realized ({len(index)}, {total_bytes})")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify_ok samples={len(index)} values={total_vals} bytes={total_bytes} "
          f"f32_exact_share={f32_exact / total_vals:.5f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
