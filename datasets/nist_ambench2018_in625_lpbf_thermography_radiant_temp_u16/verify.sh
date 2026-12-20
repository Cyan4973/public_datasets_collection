#!/usr/bin/env bash
# Independently re-derive every emitted frame from the local layer records
# (scripts/verify_lib.py: own zip-record inflate, own MAT v5 walker, own HDF5
# chunk walker; own active-frame count and selection) and check sample
# bytes, index rows, ingest stats, degeneracy and manifest scope.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nist_ambench2018_in625_lpbf_thermography_radiant_temp_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I - "$RECIPE_DIR" "$DATA_ROOT" <<'PY'
from __future__ import annotations

import collections
import csv
import hashlib
import json
import sys
import tomllib
from pathlib import Path

recipe = Path(sys.argv[1])
sys.dont_write_bytecode = True
sys.path.insert(0, str(recipe / "scripts"))
import verify_lib as V

DATASET_ID = "nist_ambench2018_in625_lpbf_thermography_radiant_temp_u16"
SERIES_ID = "radiant_temp_frame_u16"
PER_LAYER = 12
MIN_LAYERS = 100
# Sanity band for nonzero radiant temperatures (degC); NIST's calibrated range
# observed in probes is 545..~1200. A decode error would scatter values widely.
NZ_MIN, NZ_MAX = 200, 3000

data_root = Path(sys.argv[2])
rec_dir = data_root / "downloads" / DATASET_ID / "records"
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
by_key = {(r["build"], r["layer"], r["frame_index"]): r for r in index}
if len(by_key) != len(index) or len({r["sample_path"] for r in index}) != len(index):
    raise SystemExit("duplicate frames or sample paths in index")

with (recipe / "scripts" / "members.tsv").open(newline="") as fh:
    members = list(csv.DictReader(fh, delimiter="\t"))

expected = set()
total = 0
hist = collections.Counter()
layers_emitting = 0
for m in members:
    b, l = int(m["build"]), int(m["layer"])
    raw = (rec_dir / f"b{b}_l{l:03d}.zrec").read_bytes()
    if len(raw) != int(m["range_end"]) - int(m["range_start"]) + 1:
        raise SystemExit(f"{m['member']}: record length differs from pin")
    mat = V.inflate_record(raw, m["member"], int(m["csize"]), int(m["usize"]), int(m["crc32"], 16))
    rt, (rows, cols, n), fmt = V.find_radiant_temp(mat)
    fb = 2 * rows * cols
    picks = V.select(V.active_frames(rt, rows, n), PER_LAYER)
    if picks:
        layers_emitting += 1
    for k in picks:
        key = (b, l, k + 1)
        expected.add(key)
        r = by_key.get(key)
        if r is None:
            raise SystemExit(f"{m['member']} frame {k + 1}: selected frame missing from index")
        frame = rt[k * fb:(k + 1) * fb]
        path = data_root / r["sample_path"]
        if path.read_bytes() != frame:
            raise SystemExit(f"{path}: bytes differ from re-derived frame")
        vals = memoryview(frame).cast("H").tolist()
        h = collections.Counter(vals)
        nz = len(vals) - h.get(0, 0)
        if len(h) < 2 or nz * 100 < len(vals):
            raise SystemExit(f"{path}: degenerate frame (distinct={len(h)}, nonzero={nz})")
        nzv = [v for v in h if v]
        if min(nzv) < NZ_MIN or max(nzv) > NZ_MAX:
            raise SystemExit(f"{path}: nonzero values {min(nzv)}..{max(nzv)} outside {NZ_MIN}..{NZ_MAX}")
        exp = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "value_count": rows * cols, "sample_size_bytes": fb,
            "sample_shape": [cols, rows], "mat_format": fmt, "frames_in_layer": n,
            "source_member": m["member"], "source_zip": m["zip"], "region": m["region"],
            "nonzero_count": nz, "min": min(h), "min_nonzero": min(nzv), "max": max(h),
            "distinct_values": len(h), "sha256": hashlib.sha256(frame).hexdigest(),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/b{b}_l{l:03d}_f{k + 1:04d}_{rows}x{cols}cm.u16le",
        }
        for f, v in exp.items():
            if r.get(f) != v:
                raise SystemExit(f"{path}: index field {f}={r.get(f)!r}, expected {v!r}")
        hist.update(h)
        total += fb
    print(f"ok b{b} L{l:03d} {fmt} {rows}x{cols}x{n} picks={len(picks)}", flush=True)

if set(by_key) != expected:
    raise SystemExit(f"index frames differ from re-derived selection ({len(by_key)} vs {len(expected)})")
names = {Path(r["sample_path"]).name for r in index}
if names != {p.name for p in out_dir.iterdir()}:
    raise SystemExit("sample directory contains files not in the index (or misses some)")
if len({r["sha256"] for r in index}) != len(index):
    raise SystemExit("duplicate frame payloads")
if layers_emitting < MIN_LAYERS:
    raise SystemExit(f"only {layers_emitting} layers emitted frames")
if total != stats["primary_bytes"] or len(index) != stats["frames"]:
    raise SystemExit("ingest stats disagree with re-derived output")
if total > 1_000_000_000:
    raise SystemExit("primary bytes exceed 1 GB cap")
if len(hist) < 100:
    raise SystemExit(f"only {len(hist)} distinct values across the series")
man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
if int(s["sample_count"]) != len(index) or int(s["total_size_bytes"]) != total:
    raise SystemExit(f"manifest scope {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total}")
zero = hist.get(0, 0) / sum(hist.values())
print(f"verified frames={len(index)} primary_bytes={total} layers={layers_emitting}/{len(members)} "
      f"zero_fraction={zero:.4f} distinct={len(hist)} nonzero_range={min(v for v in hist if v)}..{max(hist)}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
