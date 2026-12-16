#!/usr/bin/env python3
"""Independently re-derive and check the key-size samples.

Usage: verify_key_sizes.py <data_root> <recipe_dir>

Re-decodes every downloaded prefix with its own line parser (left split,
key_size = 5th field from the right), re-applies the fixed 80% modal-share
exclusion rule to all clusters, and byte-compares every emitted sample. Also
checks the index, the manifest counts, the floors, and rejects constant or
degenerate streams.
"""
from __future__ import annotations

import collections
import hashlib
import json
import sys
import tomllib
from pathlib import Path

from compression import zstd

DATASET_ID = "cmu_pdl_twemcache_2020_request_key_size_u8"
SERIES_ID = "request_key_size_u8"
PREFIX_BYTES = 12_582_912
MODAL_SHARE_MAX = 0.80
MAX_MALFORMED_FRACTION = 1e-3
MIN_ELIGIBLE_CLUSTERS = 20
VALID_OPS = {b"get", b"gets", b"set", b"add", b"replace", b"cas", b"append",
             b"prepend", b"delete", b"incr", b"decr"}

errors: list[str] = []


def fail(msg: str) -> None:
    errors.append(msg)
    print("ERROR:", msg, flush=True)


def decode_prefix(path: Path) -> bytes:
    """Return the decoded text up to and including the last newline."""
    out = bytearray()
    dec = zstd.ZstdDecompressor()
    with path.open("rb") as fh:
        buf = fh.read(4 << 20)
        while buf:
            out += dec.decompress(buf)
            buf = b""
            if dec.eof:
                buf, dec = dec.unused_data, zstd.ZstdDecompressor()
            if not buf:
                buf = fh.read(4 << 20)
    cut = out.rfind(b"\n")
    return bytes(out[: cut + 1])


def key_sizes(text: bytes) -> tuple[bytearray, int]:
    vals = bytearray()
    bad = 0
    for line in text.splitlines():
        f = line.split(b",")
        if len(f) < 7:
            bad += 1
            continue
        key = b",".join(f[1:-5])
        try:
            int(f[0]); k = int(f[-5]); int(f[-4]); int(f[-3]); int(f[-1])
        except ValueError:
            bad += 1
            continue
        if f[-2] not in VALID_OPS or not key or len(key) != k:
            bad += 1
            continue
        if not 1 <= k <= 250:
            fail(f"key_size {k} out of range in row {line[:100]!r}")
            continue
        vals.append(k)
    return vals, bad


def main() -> int:
    data_root = Path(sys.argv[1])
    recipe_dir = Path(sys.argv[2])
    prefix_dir = data_root / "downloads" / DATASET_ID / "prefixes"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())

    clusters = [l.split("\t")[0] for l in (recipe_dir / "scripts" / "clusters.tsv").read_text().splitlines()[1:] if l]
    pins = {}
    pin_path = recipe_dir / "scripts" / "prefix_sha256.tsv"
    if pin_path.is_file():
        for l in pin_path.read_text().splitlines():
            if l and not l.startswith("cluster\t"):
                pins[l.split("\t")[0]] = l.split("\t")[1]
    if len(clusters) != 54:
        fail(f"clusters.tsv lists {len(clusters)} clusters, expected 54")

    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_cluster = {r["cluster"]: r for r in rows}
    if len(by_cluster) != len(rows):
        fail("duplicate cluster rows in index")

    expected_kept = []
    for name in clusters:
        path = prefix_dir / f"{name}.sort.zst.prefix"
        raw = path.read_bytes()
        if len(raw) != PREFIX_BYTES:
            fail(f"{name}: prefix size {len(raw)}")
            continue
        sha = hashlib.sha256(raw).hexdigest()
        if pins and pins.get(name) != sha:
            fail(f"{name}: prefix sha256 {sha} != pin {pins.get(name)}")
        vals, bad = key_sizes(decode_prefix(path))
        if not vals or bad / (len(vals) + bad) > MAX_MALFORMED_FRACTION:
            fail(f"{name}: malformed fraction too high ({bad} of {len(vals) + bad})")
            continue
        hist = collections.Counter(vals)
        share = hist.most_common(1)[0][1] / len(vals)
        keep = share <= MODAL_SHARE_MAX
        print(f"{name}: rows={len(vals)} bad={bad} distinct={len(hist)} share={share:.4f} keep={keep}", flush=True)
        row = by_cluster.get(name)
        if not keep:
            if row is not None:
                fail(f"{name}: near-constant cluster (share {share:.4f}) is present in index")
            continue
        expected_kept.append(name)
        if row is None:
            fail(f"{name}: eligible cluster missing from index")
            continue
        sample = data_root / row["sample_path"]
        data = sample.read_bytes() if sample.is_file() else b""
        if data != bytes(vals):
            fail(f"{name}: sample bytes differ from independent re-derivation")
        if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(vals):
            fail(f"{name}: index counts {row['value_count']}/{row['sample_size_bytes']} != {len(vals)}")
        if row.get("prefix_sha256") != sha or row.get("sha256") != hashlib.sha256(data).hexdigest():
            fail(f"{name}: index checksums disagree")
        if (row["numeric_kind"], row["bit_width"], row["element_size_bytes"], row["endianness"]) != ("uint", 8, 1, "little"):
            fail(f"{name}: index type fields wrong")
        if row["series_id"] != SERIES_ID or row["dataset_id"] != DATASET_ID:
            fail(f"{name}: index ids wrong")
        if len(hist) < 2:
            fail(f"{name}: constant series")
        if row.get("min") != min(hist) or row.get("max") != max(hist):
            fail(f"{name}: index min/max disagree")

    extra = set(by_cluster) - set(expected_kept)
    if extra:
        fail(f"index has unexpected clusters {sorted(extra)}")
    files = sorted(p.name for p in sample_dir.iterdir()) if sample_dir.is_dir() else []
    if files != sorted(f"{c}.bin" for c in expected_kept):
        fail(f"sample directory contents {len(files)} files do not match eligible clusters {len(expected_kept)}")
    if len(expected_kept) < MIN_ELIGIBLE_CLUSTERS:
        fail(f"only {len(expected_kept)} eligible clusters")

    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    total = sum(r["sample_size_bytes"] for r in rows)
    counts = sorted(r["value_count"] for r in rows)
    if len(series) != 1:
        fail("manifest must declare exactly one series request_key_size_u8")
    else:
        s = series[0]
        if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total:
            fail(f"manifest counts {s.get('sample_count')}/{s.get('total_size_bytes')} != realized {len(rows)}/{total}")
    if not counts or total < 100_000 or counts[len(counts) // 2] < 1000:
        fail("primary floor not met")
    if total > 1_000_000_000:
        fail("primary bytes exceed 1 GB cap")

    print(f"verified samples={len(rows)} bytes={total} median_values={counts[len(counts) // 2] if counts else 0} "
          f"excluded={sorted(set(clusters) - set(expected_kept), key=lambda c: int(c[7:]))}")
    if errors:
        print(f"FAIL: {len(errors)} errors")
        return 1
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
