#!/usr/bin/env bash
# Independently re-derive every QUAL sample from the downloaded windows (own
# gzip-member walk via zlib's gzip mode and own BAM record parser, not
# scripts/sbx_bam.py) and check the samples, the index and the manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg008_roche_sbx_duplex_base_quality_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import hashlib
import json
import os
import struct
import tomllib
import zlib
from pathlib import Path

DATASET_ID = os.environ["DATASET_ID"]
recipe_dir = Path(os.environ["RECIPE_DIR"])
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
sample_dir = data_root / "samples" / DATASET_ID / DATASET_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
ALLOWED = {5, 22, 39}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def inflate_members(raw: bytes) -> bytes:
    """Decompress a concatenation of gzip members; zlib checks CRC32/ISIZE.
    The window must consist of complete members only."""
    out = []
    rest = raw
    while rest:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        out.append(d.decompress(rest))
        if not d.eof:
            fail("window ends inside a gzip member")
        rest = d.unused_data
    return b"".join(out)


def expected_qual(raw: bytes, boff: int, rid: int) -> bytes:
    data = inflate_members(raw)
    out = bytearray()
    p = boff
    n = len(data)
    while True:
        if p + 4 > n:
            break
        (bs,) = struct.unpack("<i", data[p:p + 4])
        if p + 4 + bs > n:
            break  # partial trailing record
        rec = data[p + 4:p + 4 + bs]
        ref, _pos, lrn, _mq, _bin, ncig, flag, lseq = struct.unpack("<iiBBHHHi", rec[:20])
        if ref != rid:
            fail(f"record refID {ref} != {rid}")
        qstart = 32 + lrn + 4 * ncig + (lseq + 1) // 2
        qual = rec[qstart:qstart + lseq]
        if len(qual) != lseq:
            fail("QUAL truncated inside record")
        if (flag & 0x100) == 0 and (flag & 0x800) == 0 and lseq > 0 and qual[0] != 0xFF:
            out += qual
        p += 4 + bs
    return bytes(out)


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text(encoding="ascii").splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
by_path = {r["sample_path"]: r for r in rows}
if len(by_path) != len(rows):
    fail("duplicate sample paths in index")
on_disk = {p.relative_to(data_root).as_posix() for p in sample_dir.iterdir()}
if on_disk != set(by_path):
    fail(f"sample files and index differ ({len(on_disk)} files, {len(rows)} rows)")

windows = read_tsv(recipe_dir / "windows.tsv")
if len(windows) != 92:
    fail("windows.tsv must list 92 windows")
if sum(1 for w in windows if w["bam"] == "normal") != 46:
    fail("expected 46 normal and 46 tumour windows")

total_vals = 0
total_bytes = 0
hist = {5: 0, 22: 0, 39: 0}
for w in windows:
    stem = f"{w['bam']}_{w['chrom']}_f{w['fraction']}_coff{w['start_coff']}"
    raw = (dl / "windows" / f"{stem}.bgzf").read_bytes()
    if len(raw) != int(w["range_bytes"]) or int(w["end_coff"]) - int(w["start_coff"]) != len(raw):
        fail(f"{stem}: window size mismatch")
    if int(w["start_voffset"]) >> 16 != int(w["start_coff"]) or int(w["start_voffset"]) & 0xFFFF != int(w["block_offset"]):
        fail(f"{stem}: virtual offset decomposition mismatch")
    wsha = hashlib.sha256(raw).hexdigest()
    if w["sha256"] != "-" and w["sha256"] != wsha:
        fail(f"{stem}: window sha256 differs from pin")
    exp = expected_qual(raw, int(w["block_offset"]), int(w["ref_id"]))
    rel = f"samples/{DATASET_ID}/{DATASET_ID}/{stem}.u8"
    row = by_path.get(rel)
    if row is None:
        fail(f"{rel}: missing from index")
    got = (data_root / rel).read_bytes()
    if got != exp:
        fail(f"{rel}: bytes differ from independent re-derivation ({len(got)} vs {len(exp)})")
    present = set(got)
    if not present <= ALLOWED:
        fail(f"{rel}: values outside {{5,22,39}}: {sorted(present - ALLOWED)[:10]}")
    if len(present) < 2:
        fail(f"{rel}: constant stream")
    if len(got) < 1_000_000:
        fail(f"{rel}: degenerate sample ({len(got)} values)")
    c = {v: got.count(bytes((v,))) for v in ALLOWED}
    if max(c.values()) / len(got) > 0.95:
        fail(f"{rel}: one QUAL level exceeds 95% of values")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 8, "little", 1):
        fail(f"{rel}: wrong numeric representation in index")
    if row["value_count"] != len(got) or row["sample_size_bytes"] != len(got) or row["role"] != "primary":
        fail(f"{rel}: wrong size/role in index")
    if row["series_id"] != DATASET_ID or row["dataset_id"] != DATASET_ID:
        fail(f"{rel}: wrong ids in index")
    if row["sha256"] != hashlib.sha256(got).hexdigest() or row["window_sha256"] != wsha:
        fail(f"{rel}: index sha256 mismatch")
    if (row["count_q5"], row["count_q22"], row["count_q39"]) != (c[5], c[22], c[39]):
        fail(f"{rel}: index histogram mismatch")
    if row["min"] != min(got) or row["max"] != max(got):
        fail(f"{rel}: index min/max mismatch")
    for v in ALLOWED:
        hist[v] += c[v]
    total_vals += len(got)
    total_bytes += len(got)

if len(rows) != 92:
    fail(f"expected 92 samples, index has {len(rows)}")

manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(prim) != 1:
    fail("manifest must declare exactly one primary series")
s = prim[0]
if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
    fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
if total_bytes > 1_000_000_000:
    fail("primary output exceeds 1 GB")
print(json.dumps({"samples": len(rows), "values": total_vals, "bytes": total_bytes,
                  "histogram": hist, "shares": {k: round(v / total_vals, 6) for k, v in hist.items()}}))
print("VERIFY OK")
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
