#!/usr/bin/env bash
# Independently re-derive every FORMAT/DP sample from the downloaded ranges
# (own gzip-member walk and own field parser, not scripts/gnomad_dp.py) and
# check the emitted samples, the index and the manifest totals. Also rejects
# duplicate samples and adjacent-site near-duplicates.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_hgdp1kg_v312_format_dp_read_depth_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I -B - <<'PY'
from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import tomllib
import zlib
from pathlib import Path

N = 4151
MISSING = 255
CAP = 254
WIN = 16384
EXPECTED_RANGES = 20664
MAX_RECORD_MISSING = 0.5
MAX_RECORD_SATURATED = 0.01
MAX_ADJ_IDENTICAL_MEDIAN = 0.25
DATASET_ID = os.environ["DATASET_ID"]
recipe_dir = Path(os.environ["RECIPE_DIR"])
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
sample_dir = data_root / "samples" / DATASET_ID / DATASET_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
DP_TOKEN = re.compile(rb"[0-9]+")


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


def expected_sample(rng: Path, chrom: str, win: int, boff: int, first_pos: int):
    """Return (pos, bytes or None, saturated, skip_reason) for one site range."""
    blocks = list(members(rng.read_bytes()))
    if not blocks:
        fail(f"{rng.name}: no complete gzip member")
    if boff and blocks[0][boff - 1 : boff] != b"\n":
        fail(f"{rng.name}: virtual offset is not a line start")
    text = blocks[0][boff:] + b"".join(blocks[1:])
    nl = text.find(b"\n")
    head = text.split(b"\t", 2)
    if head[0].decode() != chrom or int(head[1]) != first_pos:
        fail(f"{rng.name}: first record {head[0][:10]!r}:{head[1][:12]!r} != pinned {chrom}:{first_pos}")
    pos = int(head[1])
    if nl < 0:
        return pos, None, 0, "first_record_incomplete_in_range"
    if not (win * WIN < pos <= (win + 1) * WIN):
        return pos, None, 0, "first_record_outside_tabix_window"
    cols = text[:nl].split(b"\t")
    if len(cols) != 9 + N:
        fail(f"{rng.name}: {len(cols)} columns")
    keys = cols[8].split(b":")
    if b"DP" not in keys:
        fail(f"{rng.name} pos {pos}: FORMAT lacks DP")
    g = keys.index(b"DP")
    vals = bytearray()
    sat = 0
    for field in cols[9:]:
        sub = field.split(b":")
        tok = sub[g] if g < len(sub) else b"."
        if tok in (b".", b""):
            vals.append(MISSING)
        elif DP_TOKEN.fullmatch(tok):
            v = int(tok)
            if v > CAP:
                v = CAP
                sat += 1
            vals.append(v)
        else:
            fail(f"{rng.name} pos {pos}: DP token {tok!r}")
    if len(set(vals)) < 2:
        return pos, None, 0, "constant_record"
    if vals.count(MISSING) > MAX_RECORD_MISSING * N:
        return pos, None, 0, "missing_share_above_0.5"
    if sat > MAX_RECORD_SATURATED * N:
        return pos, None, 0, "saturated_share_above_0.01"
    return pos, bytes(vals), sat, None


rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
by_path = {r["sample_path"]: r for r in rows}
if len(by_path) != len(rows):
    fail("duplicate sample paths in index")
on_disk = {p.relative_to(data_root).as_posix() for p in sample_dir.iterdir()}
if on_disk != set(by_path):
    fail(f"sample files and index differ ({len(on_disk)} files, {len(rows)} rows)")

tsv = (recipe_dir / "windows.tsv").read_text(encoding="ascii").splitlines()
head = tsv[0].split("\t")
plan = [dict(zip(head, row.split("\t"))) for row in tsv[1:] if row.strip()]
if len(plan) != EXPECTED_RANGES or {w["chrom"] for w in plan} != {f"chr{i}" for i in range(1, 23)}:
    fail(f"windows.tsv must list {EXPECTED_RANGES} ranges covering chr1..chr22")
expected_order = []
skips: dict[str, int] = {}
values_total = 0
sat_total = 0
hist = [0] * 256
for w in plan:
    chrom, win = w["chrom"], int(w["tabix_window"])
    rng = dl / "sites" / f"{chrom}_w{win:05d}.bgzf"
    raw = rng.read_bytes()
    if len(raw) != int(w["range_bytes"]) or w["sha256"] != hashlib.sha256(raw).hexdigest():
        fail(f"{rng.name}: size/sha256 does not match windows.tsv pin")
    if (int(w["virtual_offset"]) >> 16, int(w["virtual_offset"]) & 0xFFFF) != (int(w["compressed_offset"]), int(w["block_offset"])):
        fail(f"{rng.name}: inconsistent virtual offset columns")
    pos, vals, sat, reason = expected_sample(rng, chrom, win, int(w["block_offset"]), int(w["first_pos"]))
    rel = f"samples/{DATASET_ID}/{DATASET_ID}/{chrom}_w{win:05d}_pos{pos}.u8"
    if reason:
        skips[reason] = skips.get(reason, 0) + 1
        if rel in by_path:
            fail(f"{rel}: emitted but should have been skipped ({reason})")
        continue
    row = by_path.get(rel)
    if row is None:
        fail(f"{rel}: expected sample missing")
    got = (data_root / rel).read_bytes()
    if got != vals:
        fail(f"{rel}: bytes differ from independent re-derivation")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 8, "little", 1):
        fail(f"{rel}: wrong numeric representation in index")
    if row["value_count"] != N or row["sample_size_bytes"] != N or row["role"] != "primary":
        fail(f"{rel}: wrong size/role in index")
    if row["series_id"] != DATASET_ID or row["dataset_id"] != DATASET_ID:
        fail(f"{rel}: wrong ids in index")
    if row["sha256"] != hashlib.sha256(got).hexdigest() or row["pos"] != pos:
        fail(f"{rel}: index sha256/pos mismatch")
    if row["missing_count"] != got.count(MISSING) or row["saturated_count"] != sat:
        fail(f"{rel}: index missing/saturated count mismatch")
    if got.count(MISSING) > MAX_RECORD_MISSING * N:
        fail(f"{rel}: missing share above {MAX_RECORD_MISSING}")
    if sat > MAX_RECORD_SATURATED * N:
        fail(f"{rel}: saturated share above {MAX_RECORD_SATURATED}")
    for v in got:
        hist[v] += 1
    values_total += N
    sat_total += sat
    expected_order.append(rel)
if expected_order != [r["sample_path"] for r in rows]:
    fail("index rows are not exactly the re-derived samples in plan order")
stats = json.loads(stats_path.read_text(encoding="utf-8"))
if stats["skipped_ranges"] != skips:
    fail(f"skip counts {skips} != ingest_stats {stats['skipped_ranges']}")

# Anti-duplication: unique sample content, and adjacent sites (same chromosome,
# consecutive emitted ranges, >= ~115 kb apart by construction) must not be
# near-copies of each other.
shas = [r["sha256"] for r in rows]
n_dup = len(shas) - len(set(shas))
if n_dup:
    fail(f"{n_dup} samples duplicate another sample's bytes")
adj = []
prev = None
for r in rows:
    cur = (data_root / r["sample_path"]).read_bytes()
    if prev is not None and prev[0] == r["chrom"]:
        adj.append(sum(a == b for a, b in zip(prev[1], cur)) / N)
    prev = (r["chrom"], cur)
adj.sort()
adj_median = statistics.median(adj)
adj_p90 = adj[int(0.9 * (len(adj) - 1))]
print(f"duplicate_sha256_samples={n_dup} adjacent_pairs={len(adj)} "
      f"adjacent_identical_fraction median={adj_median:.4f} p90={adj_p90:.4f} max={adj[-1]:.4f}")
if adj_median > MAX_ADJ_IDENTICAL_MEDIAN:
    fail(f"median adjacent identical-byte fraction {adj_median:.3f} > {MAX_ADJ_IDENTICAL_MEDIAN}")

n = len(rows)
total = sum(r["sample_size_bytes"] for r in rows)
median = statistics.median(r["value_count"] for r in rows)
if n < 5000 or total < 100 * 1024 or median < 1000 or total > 1_000_000_000:
    fail(f"floor/cap: samples={n} bytes={total} median={median}")
if len({r["chrom"] for r in rows}) != 22:
    fail("some autosome has no emitted sample")
distinct = sum(1 for k in hist if k)
if distinct < 50:
    fail(f"degenerate value distribution: {distinct} distinct values")
share255 = hist[MISSING] / values_total
top_share = max(hist[:255]) / values_total
valid_n = values_total - hist[MISSING]
cum, median_dp = 0, None
for v in range(255):
    cum += hist[v]
    if cum * 2 >= valid_n:
        median_dp = v
        break
if share255 > 0.10 or top_share > 0.5 or not (15 <= median_dp <= 60):
    fail(f"degenerate aggregate: missing={share255:.3f} top_share={top_share:.3f} median_dp={median_dp}")
if sat_total > values_total * 1e-4:
    fail(f"too many saturated DP values ({sat_total}); 254 cap would distort the series")

manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(prim) != 1 or prim[0]["id"] != DATASET_ID:
    fail("manifest must declare exactly one primary series")
if prim[0]["sample_count"] != n or prim[0]["total_size_bytes"] != total:
    fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {n}/{total}")

print(json.dumps({"verified_samples": n, "total_bytes": total, "median_values": median,
                  "planned_ranges": len(plan), "skipped_ranges": skips,
                  "distinct_values": distinct, "median_valid_dp": median_dp,
                  "share_missing_255": round(share255, 5), "top_value_share": round(top_share, 5),
                  "saturated_to_254": sat_total,
                  "duplicate_sha256_samples": n_dup,
                  "adjacent_identical_fraction_median": round(adj_median, 5),
                  "max_record_dominant_share": max(r["dominant_share"] for r in rows)}))
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
