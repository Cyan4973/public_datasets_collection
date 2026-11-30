#!/usr/bin/env bash
# Independently re-derive every label-position sample from the downloaded CMAP
# files (own byte-level parser; does not import scripts/cmap.py) and check
# sample bytes, order, index fields, scope, manifest totals and degeneracy.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_bionano_saphyr_dle1_cmap_label_position_f64"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DATA_ROOT="$DATA_ROOT" MANIFEST="$RECIPE_DIR/manifest.toml" PINS="$RECIPE_DIR/scripts/cmaps.tsv" python3 -I -B - <<'PY'
import csv
import hashlib
import json
import math
import os
import statistics
import struct
import tomllib
from pathlib import Path

DATASET_ID = "hprc_bionano_saphyr_dle1_cmap_label_position_f64"
SERIES_ID = "dle1_consensus_map_label_position_f64"
MIN_LABELS = 1000
EXPECTED_FILES = 30
NEEDED_HEADER = (
    b"# CMAP File Version:\t0.2",
    b"# Label Channels:\t1",
    b"# Nickase Recognition Site 1:\tcttaag;bngflgr001",
)
NEEDED_SUBSTR = (b"SVNversion=10436", b"RefAligner.cpp 10409")

root = Path(os.environ["DATA_ROOT"])
ddir = root / "downloads" / DATASET_ID
manifest = tomllib.loads(Path(os.environ["MANIFEST"]).read_text(encoding="utf-8"))
pins = list(csv.DictReader(open(os.environ["PINS"], encoding="utf-8"), delimiter="\t"))
if len(pins) != EXPECTED_FILES:
    raise SystemExit(f"{len(pins)} pinned files")
inventory = {r["ordinal"]: r for r in csv.DictReader(open(ddir / "inventory.tsv", encoding="utf-8"), delimiter="\t")}

index_rows = [json.loads(l) for l in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
by_path = {}
for r in index_rows:
    if r["sample_path"] in by_path:
        raise SystemExit(f"duplicate index row {r['sample_path']}")
    by_path[r["sample_path"]] = r


def derive(path: Path):
    """Return (n_maps_header, maps) with maps = list of (cmap_id, contig_text, num_sites, [pos_text...])."""
    raw = path.read_bytes()
    if not raw.endswith(b"\n"):
        raise SystemExit(f"{path.name}: no final newline")
    lines = raw.split(b"\n")[:-1]
    hdr = [l for l in lines if l.startswith(b"#")]
    body_start = len(hdr)
    if any(l.startswith(b"#") for l in lines[body_start:]) or lines[:body_start] != hdr:
        raise SystemExit(f"{path.name}: header lines not all at top")
    for need in NEEDED_HEADER:
        if need not in hdr:
            raise SystemExit(f"{path.name}: missing header {need!r}")
    blob = b"\n".join(hdr)
    for need in NEEDED_SUBSTR:
        if need not in blob:
            raise SystemExit(f"{path.name}: header lacks {need!r}")
    if not any(l.startswith(b"#h CMapId\tContigLength\tNumSites\tSiteID\tLabelChannel\tPosition\t") for l in hdr):
        raise SystemExit(f"{path.name}: unexpected column layout")
    n_hdr = [int(l.split(b"\t")[1]) for l in hdr if l.startswith(b"# Number of Consensus Maps:")]
    maps = []
    order = []
    cur = None
    for l in lines[body_start:]:
        c = l.split(b"\t")
        if len(c) != 17:
            raise SystemExit(f"{path.name}: row with {len(c)} fields")
        cid = int(c[0])
        if cur is None:
            cur = [cid, c[1], int(c[2]), [], False]
        elif cur[0] != cid or cur[4]:
            if not cur[4]:
                raise SystemExit(f"{path.name}: map {cur[0]} has no sentinel")
            maps.append(cur)
            cur = [cid, c[1], int(c[2]), [], False]
        if cur[4]:
            raise SystemExit(f"{path.name}: row after sentinel in map {cid}")
        if c[1] != cur[1] or int(c[2]) != cur[2]:
            raise SystemExit(f"{path.name}: inconsistent map header fields in map {cid}")
        ch = c[4]
        if ch == b"1":
            if int(c[3]) != len(cur[3]) + 1:
                raise SystemExit(f"{path.name}: SiteID gap in map {cid}")
            cur[3].append(c[5])
        elif ch == b"0":
            if c[5] != cur[1] or int(c[3]) != cur[2] + 1 or len(cur[3]) != cur[2]:
                raise SystemExit(f"{path.name}: bad sentinel in map {cid}")
            cur[4] = True
        else:
            raise SystemExit(f"{path.name}: LabelChannel {ch!r}")
    if cur is None or not cur[4]:
        raise SystemExit(f"{path.name}: last map incomplete")
    maps.append(cur)
    ids = [m[0] for m in maps]
    if len(set(ids)) != len(ids):
        raise SystemExit(f"{path.name}: CMapId repeated")
    if n_hdr != [len(maps)]:
        raise SystemExit(f"{path.name}: {len(maps)} maps vs header {n_hdr}")
    return maps


seen_paths = set()
lengths = []
total_bytes = 0
samples_seen = set()
dropped = 0
for p in pins:
    inv = inventory.get(p["ordinal"])
    if inv is None or inv["key"] != p["key"] or inv["etag"] != p["etag"] or inv["size_bytes"] != p["size_bytes"]:
        raise SystemExit(f"inventory mismatch for {p['ordinal']}")
    path = ddir / inv["local_file"]
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 24), b""):
            h.update(chunk)
    if h.hexdigest() != inv["sha256"]:
        raise SystemExit(f"{path.name}: sha256 mismatch")
    maps = derive(path)
    kept = 0
    for ordinal_in_file, (cid, contig_text, nsites, ptexts, _) in enumerate(maps, 1):
        if nsites < MIN_LABELS:
            dropped += 1
            continue
        vals = [float(t) for t in ptexts]
        clen = float(contig_text)
        for a, b in zip(vals, vals[1:]):
            if b < a:
                raise SystemExit(f"{p['sample']} map {cid}: positions decrease")
        if not all(math.isfinite(v) and 0 <= v <= clen for v in vals):
            raise SystemExit(f"{p['sample']} map {cid}: position out of range")
        expected = struct.pack(f"<{len(vals)}d", *vals)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{p['ordinal']}_{p['sample']}_cmap{cid:05d}.bin"
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"missing index row for {rel}")
        got = (root / rel).read_bytes()
        if got != expected:
            raise SystemExit(f"{rel}: bytes differ from re-derivation")
        stored = struct.unpack(f"<{len(got) // 8}d", got)
        if min(stored) == max(stored):
            raise SystemExit(f"{rel}: constant sample")
        if len(set(stored)) < len(stored) // 2:
            raise SystemExit(f"{rel}: degenerate (too many repeated values)")
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(got), "value_count": len(stored), "cmap_id": cid, "num_sites": nsites,
            "hprc_sample": p["sample"], "source_key": p["key"], "map_ordinal_in_file": ordinal_in_file,
            "contig_length_bp": clen, "min": min(stored), "max": max(stored),
            "sha256": hashlib.sha256(got).hexdigest(), "role": "primary",
            "natural_record_kind": "bionano_de_novo_consensus_genome_map",
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"{rel}: index field {k}={row.get(k)!r}, expected {v!r}")
        seen_paths.add(rel)
        lengths.append(len(stored))
        total_bytes += len(got)
        kept += 1
    if kept == 0:
        raise SystemExit(f"{p['sample']}: no maps kept")
    samples_seen.add(p["sample"])
    print(f"verified {p['ordinal']} {p['sample']}: maps={len(maps)} kept={kept}")

extra = set(by_path) - seen_paths
if extra:
    raise SystemExit(f"{len(extra)} index rows not re-derived, e.g. {sorted(extra)[:3]}")
on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f.name}" for f in (root / "samples" / DATASET_ID / SERIES_ID).iterdir()}
if on_disk != seen_paths:
    raise SystemExit(f"sample directory has {len(on_disk - seen_paths)} unexpected / {len(seen_paths - on_disk)} missing files")
if len(samples_seen) != EXPECTED_FILES:
    raise SystemExit(f"only {len(samples_seen)} HPRC samples realized")
if statistics.median(lengths) < 1000 or sum(lengths) < 10000:
    raise SystemExit("below floor")
if total_bytes > 1_000_000_000:
    raise SystemExit("over 1 GB cap")
series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
if len(series) != 1:
    raise SystemExit("manifest series missing")
s = series[0]
if s["sample_count"] != len(lengths) or s["total_size_bytes"] != total_bytes:
    raise SystemExit(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(lengths)}/{total_bytes}")
print(f"verify_ok samples={len(lengths)} values={sum(lengths)} bytes={total_bytes} median={statistics.median(lengths)} "
      f"maps_dropped_below_{MIN_LABELS}={dropped} hprc_samples={len(samples_seen)}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
