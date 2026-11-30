#!/usr/bin/env bash
# Independently re-derive every FORMAT/GQ sample from the downloaded ranges
# (own BGZF member walk and own field parser, not scripts/pf7_gq.py) and check
# the emitted samples, the index and the manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="malariagen_pf7_vcf_genotype_quality_u8"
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
import re
import statistics
import tomllib
import zlib
from pathlib import Path

N = 20864
MISSING = 255
DATASET_ID = os.environ["DATASET_ID"]
recipe_dir = Path(os.environ["RECIPE_DIR"])
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
sample_dir = data_root / "samples" / DATASET_ID / DATASET_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
ALLOWED = set(range(100)) | {MISSING}
GQ_TOKEN = re.compile(rb"[0-9]{1,2}")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def members(data: bytes):
    """Yield decompressed gzip members; stop at the member cut by the range end."""
    rest = data
    while rest:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            out = d.decompress(rest)
        except zlib.error:
            return
        if not d.eof:
            return  # truncated final member
        yield out
        rest = d.unused_data


def expected_records(rng: Path, chrom: str, boff: int):
    it = members(rng.read_bytes())
    first = next(it, None)
    if first is None:
        fail(f"{rng.name}: no complete gzip member")
    text = first[boff:] + b"".join(it)
    text = text[: text.rfind(b"\n") + 1]
    for li, line in enumerate(text.splitlines()):
        cols = line.split(b"\t")
        if len(cols) != 9 + N:
            fail(f"{rng.name} line {li}: {len(cols)} columns")
        if cols[0].decode() != chrom:
            fail(f"{rng.name} line {li}: chrom {cols[0]!r}")
        info = dict(kv.split(b"=", 1) if b"=" in kv else (kv, b"") for kv in cols[7].split(b";"))
        keys = cols[8].split(b":")
        if info.get(b"RegionType") != b"Core" or b"GQ" not in keys:
            yield li, int(cols[1]), None
            continue
        g = keys.index(b"GQ")
        vals = bytearray()
        for field in cols[9:]:
            sub = field.split(b":")
            tok = sub[g] if g < len(sub) else b"."
            if tok == b".":
                vals.append(MISSING)
            elif GQ_TOKEN.fullmatch(tok):
                vals.append(int(tok))
            else:
                fail(f"{rng.name} pos {cols[1].decode()}: GQ token {tok!r} outside 0-99/'.'")
        if len(set(vals)) < 2:
            yield li, int(cols[1]), None  # constant record: build must have skipped it
            continue
        yield li, int(cols[1]), bytes(vals)


rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
by_path = {r["sample_path"]: r for r in rows}
if len(by_path) != len(rows):
    fail("duplicate sample paths in index")
on_disk = {p.relative_to(data_root).as_posix() for p in sample_dir.iterdir()}
if on_disk != set(by_path):
    fail(f"sample files and index differ ({len(on_disk)} files, {len(rows)} rows)")

tsv = (recipe_dir / "windows.tsv").read_text(encoding="ascii").splitlines()
head = tsv[0].split("\t")
windows = [dict(zip(head, row.split("\t"))) for row in tsv[1:] if row.strip()]
if len(windows) != 28:
    fail("windows.tsv must list 28 windows")
seen = set()
values_total = 0
hist = [0] * 256
for w in windows:
    rng = dl / "ranges" / f"{w['chrom']}_f{w['fraction']}_w{w['tabix_window']}.bgzf"
    if rng.stat().st_size != int(w["range_bytes"]):
        fail(f"{rng.name}: wrong size")
    if w["sha256"] != hashlib.sha256(rng.read_bytes()).hexdigest():
        fail(f"{rng.name}: sha256 does not match windows.tsv pin")
    n_win = 0
    for li, pos, vals in expected_records(rng, w["chrom"], int(w["block_offset"])):
        if li == 0 and pos != int(w["first_pos"]):
            fail(f"{rng.name}: first pos {pos} != {w['first_pos']}")
        rel = f"samples/{DATASET_ID}/{DATASET_ID}/{w['chrom']}_f{w['fraction']}_l{li:04d}_pos{pos}.u8"
        if vals is None:
            if rel in by_path:
                fail(f"{rel}: emitted but should have been skipped")
            continue
        row = by_path.get(rel)
        if row is None:
            fail(f"{rel}: expected sample missing")
        got = (data_root / rel).read_bytes()
        if got != vals:
            fail(f"{rel}: bytes differ from independent re-derivation")
        if set(got) - ALLOWED:
            fail(f"{rel}: values outside 0-99/255")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 8, "little", 1):
            fail(f"{rel}: wrong numeric representation in index")
        if row["value_count"] != N or row["sample_size_bytes"] != N or row["role"] != "primary":
            fail(f"{rel}: wrong size/role in index")
        if row["series_id"] != DATASET_ID or row["dataset_id"] != DATASET_ID:
            fail(f"{rel}: wrong ids in index")
        if row["sha256"] != hashlib.sha256(got).hexdigest() or row["pos"] != pos:
            fail(f"{rel}: index sha256/pos mismatch")
        if row["missing_count"] != got.count(MISSING):
            fail(f"{rel}: index missing_count mismatch")
        for v in got:
            hist[v] += 1
        values_total += N
        seen.add(rel)
        n_win += 1
    if n_win < 50:
        fail(f"{rng.name}: only {n_win} samples")
if seen != set(by_path):
    fail("index rows not accounted for by re-derivation")

n = len(rows)
total = sum(r["sample_size_bytes"] for r in rows)
median = statistics.median(r["value_count"] for r in rows)
if n < 1000 or total < 100 * 1024 or median < 1000 or total > 1_000_000_000:
    fail(f"floor/cap: samples={n} bytes={total} median={median}")
distinct = sum(1 for k in hist if k)
if distinct < 50:
    fail(f"degenerate value distribution: {distinct} distinct values")
share99 = hist[99] / values_total
share255 = hist[MISSING] / values_total
if share255 > 0.5 or share99 > 0.9:
    fail(f"degenerate aggregate shares: GQ99={share99:.3f} missing={share255:.3f}")

manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(prim) != 1 or prim[0]["id"] != DATASET_ID:
    fail("manifest must declare exactly one primary series")
if prim[0]["sample_count"] != n or prim[0]["total_size_bytes"] != total:
    fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {n}/{total}")

print(json.dumps({"verified_samples": n, "total_bytes": total, "median_values": median,
                  "distinct_values": distinct, "share_gq99": round(share99, 4),
                  "share_missing_255": round(share255, 4),
                  "max_record_dominant_share": max(r["dominant_share"] for r in rows)}))
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
