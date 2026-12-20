#!/usr/bin/env bash
# Independently re-derive every QUAL sample from the downloaded prefixes
# (scripts/qual_walk.py: own gzip-member inflater and fixed-offset record
# walker; does not import scripts/revio_bam.py) and check samples, index,
# lattice, scope, manifest totals and degeneracy.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg002_pacbio_revio_hifi_binned_qv_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DATA_ROOT="$DATA_ROOT" MANIFEST="$RECIPE_DIR/manifest.toml" SCRIPTS="$RECIPE_DIR/scripts" python3 -I -B - <<'PY'
import csv
import hashlib
import json
import os
import re
import statistics
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, os.environ["SCRIPTS"])
import qual_walk as qw

DATASET_ID = "giab_hg002_pacbio_revio_hifi_binned_qv_u8"
SERIES_ID = "hifi_read_binned_qv_u8"
PREFIX_BYTES = 67108864
LATTICE = (3, 10, 17, 22, 27, 35, 40)
LATTICE_SET = frozenset(LATTICE)
NEEDLES = (
    "DS:READTYPE=CCS;",
    "BINDINGKIT=102-739-100;",
    "SEQUENCINGKIT=102-118-800;",
    "BASECALLERVERSION=5.0;",
    "FRAMERATEHZ=100.000000",
    "\tPL:PACBIO",
    "\tPM:REVIO",
    "\tCM:R/P1-C1/5.0-25M",
)
PG_NEEDLES = ("ID:ccs\tPN:ccs\tVN:7.0.0 ", "ID:lima\tVN:2.7.1 ", "ID:primrose\tVN:1.4.0 ", "revio_v1.onnx")

root = Path(os.environ["DATA_ROOT"])
download_dir = root / "downloads" / DATASET_ID
sample_dir = root / "samples" / DATASET_ID / SERIES_ID
index_path = root / "index" / DATASET_ID / "samples.jsonl"
manifest = tomllib.loads(Path(os.environ["MANIFEST"]).read_text(encoding="utf-8"))
pinned = list(csv.DictReader(open(Path(os.environ["SCRIPTS"]) / "sources.tsv", encoding="utf-8"), delimiter="\t"))
inventory = list(csv.DictReader(open(download_dir / "prefix_inventory.tsv", encoding="utf-8"), delimiter="\t"))
assert len(pinned) == 2 and len(inventory) == 2
assert [(r["file_name"], r["full_size_bytes"], r["md5"]) for r in pinned] == [
    (r["file_name"], r["full_size_bytes"], r["md5"]) for r in inventory
], "inventory does not match sources.tsv"
assert all(".hifi_reads.bam" in r["file_name"] for r in pinned), "only unaligned hifi_reads BAMs may be used"
md5_text = (download_dir / "checksums.md5").read_text(encoding="ascii")
readme = (download_dir / "README_HG002-PacBio-Revio.md").read_text(encoding="utf-8")
assert "You may improve, modify, and create derivative works of the data" in readme
for r in pinned:
    assert f"{r['md5']}  {r['file_name']}" in md5_text, f"checksums.md5 lacks {r['file_name']}"

# 1. Re-derive the expected samples from the raw prefixes.
expected = []  # (relative path, bytes, movie, ordinal, record_ordinal, zmw)
per_file_counts = {}
for inv, pin in zip(inventory, pinned):
    path = download_dir / inv["prefix_file"]
    data = path.read_bytes()
    assert len(data) == PREFIX_BYTES, f"{path.name}: size {len(data)}"
    sha = hashlib.sha256(data).hexdigest()
    assert sha == inv["prefix_sha256"], f"{path.name}: sha256 != inventory"
    if pin["prefix_sha256"] not in ("", "-"):
        assert sha == pin["prefix_sha256"], f"{path.name}: sha256 != sources.tsv pin"
    header, n_ref, recs = qw.walk(data)
    del data
    movie = inv["movie"]
    rg = [line for line in header.splitlines() if line.startswith("@RG")]
    assert n_ref == 0, f"{movie}: aligned BAM ({n_ref} references)"
    assert len(rg) == 1 and all(nd in rg[0] for nd in NEEDLES) and f"\tPU:{movie}" in rg[0], f"{movie}: @RG outside contract"
    assert all(nd in header for nd in PG_NEEDLES), f"{movie}: @PG outside contract"
    rg_id = re.search(r"\tID:([^\t]+)", rg[0]).group(1)
    name_re = re.compile("^" + re.escape(movie) + r"/(\d+)/ccs$")
    zmws = set()
    kept = 0
    for r in recs:
        m = name_re.match(r["name"])
        assert m, f"{movie} record {r['ordinal']}: bad name"
        zmw = int(m.group(1))
        assert zmw not in zmws, f"{movie}: duplicate ZMW"
        zmws.add(zmw)
        assert r["flag"] == 4 and r["ref_id"] == -1, f"{movie} record {r['ordinal']}: not unaligned"
        assert r["rg"] == rg_id, f"{movie} record {r['ordinal']}: wrong RG"
        assert r["rq"] is not None and r["rq"] >= 0.99, f"{movie} record {r['ordinal']}: rq {r['rq']}"
        q = r["qual"]
        assert len(q) > 0
        if all(v == 0xFF for v in q[:64]) and q == b"\xff" * len(q):
            continue  # missing QUAL (none expected)
        assert set(q) <= LATTICE_SET, f"{movie} record {r['ordinal']}: off-lattice QUAL {sorted(set(q) - LATTICE_SET)}"
        if q == q[:1] * len(q):
            continue  # constant read dropped (same policy as build.sh)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{inv['ordinal']}_{movie}_r{r['ordinal']:05d}.bin"
        expected.append((rel, q, movie, int(inv["ordinal"]), r["ordinal"], zmw))
        kept += 1
    per_file_counts[movie] = kept
    del recs
    print(f"rederived {inv['ordinal']} {movie}: samples={kept}")

# 2. Compare with the index and the sample files.
rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(rows) == len(expected), f"index has {len(rows)} rows, re-derived {len(expected)}"
on_disk = sorted(p.name for p in sample_dir.iterdir())
assert len(on_disk) == len(expected), f"{len(on_disk)} sample files on disk, expected {len(expected)}"
hist = {v: 0 for v in LATTICE}
lengths = []
nonconstant_seen = 0
for row, (rel, q, movie, ordinal, rec_no, zmw) in zip(rows, expected):
    assert row["sample_path"] == rel, f"order/path mismatch: {row['sample_path']} vs {rel}"
    blob = (root / rel).read_bytes()
    assert blob == q, f"{rel}: bytes differ from re-derived QUAL"
    for k, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"), ("bit_width", 8),
                    ("endianness", "little"), ("element_size_bytes", 1), ("sample_size_bytes", len(q)),
                    ("value_count", len(q)), ("movie", movie), ("source_file_ordinal", ordinal),
                    ("record_ordinal", rec_no), ("zmw", zmw), ("qv_min", min(q)), ("qv_max", max(q)),
                    ("natural_record_kind", "pacbio_hifi_read_bam_record_qual"), ("role", "primary")):
        assert row.get(k) == want, f"{rel}: index {k}={row.get(k)!r} != {want!r}"
    for v in LATTICE:
        hist[v] += q.count(v)
    lengths.append(len(q))
    nonconstant_seen += 1

# 3. Scope, degeneracy and manifest totals.
total = sum(lengths)
assert all(n >= 1000 for n in per_file_counts.values()), f"per-cell scope too small: {per_file_counts}"
assert statistics.median(lengths) >= 1000, "median sample below 1000 values"
assert total >= 10000
assert all(hist[v] > 0 for v in LATTICE), f"lattice levels missing: {hist}"
top = max(hist.values()) / total
assert top < 0.98, f"series is near-constant (top level {top:.3f})"
series = [s for s in manifest["series"] if s["role"] == "primary"]
assert len(series) == 1 and series[0]["id"] == SERIES_ID
assert series[0]["sample_count"] == len(lengths), f"manifest sample_count {series[0]['sample_count']} != {len(lengths)}"
assert series[0]["total_size_bytes"] == total, f"manifest total_size_bytes {series[0]['total_size_bytes']} != {total}"
assert total <= 1_000_000_000
print(json.dumps({
    "samples": len(lengths), "primary_bytes": total, "per_cell_samples": per_file_counts,
    "median_length": statistics.median(lengths), "qv_fraction": {str(k): round(v / total, 6) for k, v in hist.items()},
}, indent=1))
print("verify=ok")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
