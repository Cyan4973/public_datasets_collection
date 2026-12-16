#!/usr/bin/env bash
# Independently re-derive every sample from the downloaded BGZF file using a
# separate decode path (own BGZF block walker with CRC checks + regex row
# parser), compare byte for byte, and reject degenerate tracks.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="gnomad_v21_exomes_coverage_median_depth_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import array
import collections
import hashlib
import json
import math
import operator
import os
import statistics
import sys
import tomllib
from pathlib import Path

recipe_dir = Path(os.environ["RECIPE_DIR"])
sys.path.insert(0, str(recipe_dir / "scripts"))
import gnomad_cov as G  # noqa: E402

DATASET_ID = os.environ["DATASET_ID"]
PRIMARY = "gnomad_v21_exomes_coverage_median_depth_u8"
AUX = "gnomad_v21_exomes_coverage_contig_runs_u32"
data_root = Path(os.environ["DATA_ROOT"])
src = data_root / "downloads" / DATASET_ID / "gnomad.exomes.coverage.summary.tsv.bgz"
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
series_cfg = {s["id"]: s for s in manifest["series"]}

fail: list[str] = []
rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
by_series = collections.defaultdict(list)
for r in rows:
    by_series[r["series_id"]].append(r)
if set(by_series) != {PRIMARY, AUX}:
    raise SystemExit(f"FATAL: unexpected series in index: {sorted(by_series)}")

print("re-decoding source with the independent BGZF/regex path ...", flush=True)
try:
    col = G.verify_tracks(str(src))
except G.FormatError as e:
    raise SystemExit(f"FATAL: {e}")
print(f"excluded non-autosome rows: {col.other_rows}")
for ch in ("X", "Y", "MT"):
    if col.other_rows.get(ch, 0) <= 0:
        fail.append(f"chromosome {ch} absent from source (file incomplete?)")

prim = {r["chrom"]: r for r in by_series[PRIMARY]}
aux = {r["chrom"]: r for r in by_series[AUX]}
want = [f"chr{c}" for c in G.AUTOSOMES]
if sorted(prim) != sorted(want) or sorted(aux) != sorted(want) or len(by_series[PRIMARY]) != 22:
    fail.append("index must hold exactly one primary and one auxiliary row per autosome chr1..chr22")

agg_entropy = []
for c in G.AUTOSOMES:
    key = f"chr{c}"
    tr = col.tracks[c]
    exp_vals = bytes(tr.values)
    exp_runs = tr.runs.tobytes() if sys.byteorder == "little" else None
    r = prim.get(key)
    a = aux.get(key)
    if r is None or a is None:
        continue
    p = data_root / r["sample_path"]
    got = p.read_bytes()
    if got != exp_vals:
        fail.append(f"{key}: primary bytes differ from independent re-decode")
    n = len(got)
    for k, v in (("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                 ("element_size_bytes", 1), ("sample_size_bytes", n), ("value_count", n)):
        if r.get(k) != v:
            fail.append(f"{key}: index {k}={r.get(k)!r} expected {v!r}")
    if hashlib.sha256(got).hexdigest() != r.get("sha256"):
        fail.append(f"{key}: sha256 mismatch with index")
    if r.get("first_pos") != tr.first_pos or r.get("last_pos") != tr.last_pos:
        fail.append(f"{key}: first/last pos mismatch")
    hist = collections.Counter(got)
    if min(got) != r.get("min") or max(got) != r.get("max"):
        fail.append(f"{key}: min/max mismatch with index")
    # Degeneracy checks.
    h0 = -sum(v / n * math.log2(v / n) for v in hist.values())
    agg_entropy.append(h0)
    if n < 1000:
        fail.append(f"{key}: only {n} values")
    if len(hist) < 50:
        fail.append(f"{key}: only {len(hist)} distinct medians")
    if max(hist.values()) / n >= 0.5:
        fail.append(f"{key}: one value covers {max(hist.values()) / n:.3f} of the track")
    if hist[0] / n >= 0.2:
        fail.append(f"{key}: zero fraction {hist[0] / n:.3f}")
    if max(got) > G.MEDIAN_MAX:
        fail.append(f"{key}: value above {G.MEDIAN_MAX}")
    if h0 < 4.0:
        fail.append(f"{key}: order-0 entropy {h0:.2f} bits too low")
    steps = sum(map(operator.ne, memoryview(got)[1:], memoryview(got)[:-1]))
    if steps / n < 0.05:
        fail.append(f"{key}: track nearly piecewise constant (step fraction {steps / n:.4f})")
    # Auxiliary run table.
    ab = (data_root / a["sample_path"]).read_bytes()
    runs = array.array("I")
    runs.frombytes(ab)
    if sys.byteorder != "little":
        runs.byteswap()
    if list(runs) != list(tr.runs):
        fail.append(f"{key}: auxiliary run table differs from re-decode")
    if sum(runs[1::2]) != n:
        fail.append(f"{key}: run lengths do not sum to primary value count")
    starts = runs[0::2]
    lens = runs[1::2]
    for i in range(1, len(starts)):
        if starts[i] <= starts[i - 1] + lens[i - 1]:
            fail.append(f"{key}: runs overlap or touch at run {i}")
            break
    if a.get("value_count") != len(runs) or a.get("sample_size_bytes") != len(ab):
        fail.append(f"{key}: auxiliary index sizes wrong")
    print(f"{key}: n={n} distinct={len(hist)} zero={hist[0] / n:.4f} cap100={hist[100] / n:.4f} "
          f"H0={h0:.3f} step_frac={steps / n:.3f} runs={len(runs) // 2}")

# Cross-sample checks: no duplicate tracks.
shas = [r["sha256"] for r in by_series[PRIMARY]]
if len(set(shas)) != len(shas):
    fail.append("duplicate primary tracks")

# Manifest consistency.
for sid, lst in by_series.items():
    cfg = series_cfg.get(sid)
    if cfg is None:
        fail.append(f"series {sid} missing from manifest")
        continue
    cnt = len(lst)
    size = sum(r["sample_size_bytes"] for r in lst)
    if cfg.get("sample_count") != cnt or cfg.get("total_size_bytes") != size:
        fail.append(f"manifest {sid}: sample_count/total_size_bytes {cfg.get('sample_count')}/"
                    f"{cfg.get('total_size_bytes')} != realized {cnt}/{size}")
    if cfg.get("role") != lst[0].get("role"):
        fail.append(f"manifest {sid}: role mismatch")

prim_bytes = sum(r["sample_size_bytes"] for r in by_series[PRIMARY])
med = statistics.median(r["value_count"] for r in by_series[PRIMARY])
if prim_bytes < 100_000 or med < 1000 or prim_bytes > 1_000_000_000:
    fail.append(f"primary floor/cap violated: bytes={prim_bytes} median={med}")
print(f"primary_samples={len(by_series[PRIMARY])} primary_bytes={prim_bytes} median_values={med}")

if fail:
    print("VERIFY FAILED:")
    for f in fail:
        print("  -", f)
    raise SystemExit(1)
print("verify ok")
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
