#!/usr/bin/env bash
# Independently re-derive every sample from the pinned .gfa.gz files with a separate
# zlib/byte-level GFA reader (does not import scripts/gfa_paths.py), recompute the
# value-independent selection (stride K from stored order + step counts), and compare
# bytes, index fields, scope and manifest totals. Rejects constant or degenerate samples.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_pggb_v1_chrom_gfa_path_node_id_walk_u32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DATA_ROOT="$DATA_ROOT" RECIPE_DIR="$RECIPE_DIR" python3 -I -B - <<'PY'
import csv, hashlib, json, os, statistics, struct, sys, tomllib, zlib
from array import array
from pathlib import Path

DATASET_ID = "hprc_pggb_v1_chrom_gfa_path_node_id_walk_u32"
SERIES_ID = "pggb_path_step_node_id_u32"
AUTOSOMES = ("chr19", "chr20", "chr21", "chr22")
CHROMS = AUTOSOMES + ("chrY",)
MIN_STEPS = 1000
AUTOSOME_BUDGET_VALUES = 75_000_000

root = Path(os.environ["DATA_ROOT"])
recipe = Path(os.environ["RECIPE_DIR"])
ddir = root / "downloads" / DATASET_ID
manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
pins = list(csv.DictReader(open(recipe / "scripts" / "files.tsv", encoding="utf-8"), delimiter="\t"))
rows = [json.loads(l) for l in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
by_key = {}
for r in rows:
    k = (r["chrom_graph"], r["path_name"])
    if k in by_key:
        raise SystemExit(f"duplicate index row {k}")
    by_key[k] = r

def lines_of(path):
    """zlib-based gz line reader (handles multi-member gzip)."""
    tail = b""
    with open(path, "rb") as fh:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        while True:
            chunk = fh.read(1 << 22)
            if not chunk:
                break
            while chunk:
                data = d.decompress(chunk)
                if data:
                    parts = (tail + data).split(b"\n")
                    tail = parts.pop()
                    yield from parts
                if d.eof:
                    chunk = d.unused_data
                    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                else:
                    chunk = b""
        data = d.flush()
        if data:
            parts = (tail + data).split(b"\n")
            tail = parts.pop()
            yield from parts
    if tail:
        yield tail

all_paths = []   # (chrom, p_ordinal, name, steps, is_ref, hap_ordinal)
seen = set()
for pin in pins:
    chrom = pin["chrom"]
    path = ddir / os.path.basename(pin["key"])
    if path.stat().st_size != int(pin["size_bytes"]):
        raise SystemExit(f"{path}: size mismatch")
    n_s = p_ord = hap = 0
    for line in lines_of(path):
        c = line[:1]
        if c == b"S":
            n_s += 1
            continue
        if c != b"P":
            continue
        _, name_b, steps_b, *_ = line.split(b"\t")
        name = name_b.decode()
        toks = steps_b.split(b",")
        is_ref = name.startswith("chm13#") or name.startswith("grch38#")
        all_paths.append((chrom, p_ord, name, len(toks), is_ref, None if is_ref else hap))
        r = by_key.get((chrom, name))
        if r is not None:
            vals = []
            for t in toks:
                if t[-1:] not in (b"+", b"-"):
                    raise SystemExit(f"{chrom} {name}: step {t!r} lacks orientation")
                vals.append(int(t[:-1]))
            if min(vals) < 1 or max(vals) > n_s:   # S lines precede P lines in these files
                raise SystemExit(f"{chrom} {name}: node id outside [1, {n_s}]")
            n_rev = sum(1 for t in toks if t[-1:] == b"-")
            blob = struct.pack(f"<{len(vals)}I", *vals)
            sp = root / r["sample_path"]
            disk = sp.read_bytes()
            if disk != blob:
                raise SystemExit(f"{sp}: bytes differ from re-derived walk")
            checks = {"value_count": len(vals), "sample_size_bytes": 4 * len(vals), "min": min(vals),
                      "max": max(vals), "reverse_steps": n_rev, "p_ordinal": p_ord, "is_reference": is_ref,
                      "hap_ordinal": None if is_ref else hap, "sha256": hashlib.sha256(blob).hexdigest()}
            for f, v in checks.items():
                if r[f] != v:
                    raise SystemExit(f"{sp}: index {f}={r[f]!r} != {v!r}")
            if len(set(vals)) < 100:
                raise SystemExit(f"{sp}: degenerate walk ({len(set(vals))} distinct ids)")
            seen.add((chrom, name))
        p_ord += 1
        if not is_ref:
            hap += 1
    for r in rows:
        if r["chrom_graph"] == chrom and r["graph_node_count"] != n_s:
            raise SystemExit(f"{r['sample_path']}: graph_node_count mismatch")
    print(f"{chrom}: S={n_s} P={p_ord} verified={sum(1 for k in seen if k[0] == chrom)}")

# Recompute the selection independently.
auto = [p for p in all_paths if p[0] in AUTOSOMES and p[3] >= MIN_STEPS]
K = None
for k in range(1, 100000):
    if sum(p[3] for p in auto if p[4] or p[5] % k == 0) <= AUTOSOME_BUDGET_VALUES:
        K = k
        break
if K is None:
    raise SystemExit("no stride fits the budget")
expect = {(p[0], p[2]) for p in all_paths
          if p[3] >= MIN_STEPS and (p[0] not in AUTOSOMES or p[4] or p[5] % K == 0)}
if expect != set(by_key) or seen != set(by_key):
    raise SystemExit(f"selection mismatch: expected {len(expect)}, indexed {len(by_key)}, verified {len(seen)}")
for chrom in CHROMS:
    refs = [r for r in rows if r["chrom_graph"] == chrom and r["is_reference"]]
    if not refs:
        raise SystemExit(f"{chrom}: no reference path kept")

# Index fields, files on disk, manifest totals, floors.
sample_dir = root / "samples" / DATASET_ID / SERIES_ID
on_disk = {p.relative_to(root).as_posix() for p in sample_dir.iterdir()}
if on_disk != {r["sample_path"] for r in rows}:
    raise SystemExit("sample files on disk differ from index")
for r in rows:
    for f, v in {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                 "endianness": "little", "element_size_bytes": 4, "role": "primary"}.items():
        if r[f] != v:
            raise SystemExit(f"{r['sample_path']}: {f}={r[f]!r}")
    if r["min"] == r["max"]:
        raise SystemExit(f"{r['sample_path']}: constant")
series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
if len(series) != 1 or len(manifest["series"]) != 1:
    raise SystemExit("manifest must declare exactly the one primary series")
s = series[0]
total = sum(r["sample_size_bytes"] for r in rows)
values = [r["value_count"] for r in rows]
if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
    raise SystemExit(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
if total > 1_000_000_000 or sum(values) < 10000 or statistics.median(values) < 1000:
    raise SystemExit("floor/cap violated")
print(f"verify ok: K={K} samples={len(rows)} values={sum(values)} bytes={total} "
      f"median={statistics.median(values)} max_id={max(r['max'] for r in rows)}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
