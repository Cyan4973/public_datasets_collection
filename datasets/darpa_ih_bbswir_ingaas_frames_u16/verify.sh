#!/usr/bin/env bash
# Independently re-derive every sample from the local frame byte ranges and
# ENVI headers (own TSV/header parsers and a 4096-bin histogram; ih_lib.py is
# not imported) and check the emitted samples, the index, the skip list and
# the manifest scope.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="darpa_ih_bbswir_ingaas_frames_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I - "$RECIPE_DIR" "$DATA_ROOT" <<'PY'
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

recipe = Path(sys.argv[1])
data_root = Path(sys.argv[2])
DATASET_ID = "darpa_ih_bbswir_ingaas_frames_u16"
SERIES_ID = "bbswir_dn_u16"
W, H = 1280, 1024
NPIX = W * H
FB = 2 * NPIX
dl = data_root / "downloads" / DATASET_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID

key_re = re.compile(r"^IHTest_202104_DistStA/Path(\d+)_DistStA/(?:[^/]+/)?(IHTest_202104_Path\1(?:_Step(\d+))?(?:_Collect\d+)?_BBSWIR_DistStA)\.raw$")
sel = []
tsv = (recipe / "scripts" / "selection.tsv").read_text(encoding="utf-8").splitlines()
for ln in tsv[1:]:
    if not ln.strip():
        continue
    path, step, collect, key, size, etag, bands, k, hsize, hetag = ln.split("\t")
    m = key_re.match(key)
    if not m:
        raise SystemExit(f"selection key outside 202104 BBSWIR set: {key}")
    if int(size) != int(bands) * FB or int(k) != int(bands) // 2:
        raise SystemExit(f"{key}: pinned size/frame index inconsistent")
    sel.append((int(path), int(step) if step else None, m.group(2), int(bands), int(k), key))
if len({(p, s) for p, s, *_ in sel}) != len(sel):
    raise SystemExit("selection has two collects of one scene")

index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
stats = json.loads(stats_path.read_text(encoding="utf-8"))
by_key = {r["source_key"]: r for r in index}
skipped = {s["source_key"]: s["reason"] for s in stats["skipped"]}
if len(by_key) != len(index) or set(by_key) & set(skipped):
    raise SystemExit("duplicate or both-emitted-and-skipped source keys")
if set(by_key) | set(skipped) != {s[5] for s in sel}:
    raise SystemExit("index + skip list do not cover exactly the pinned selection")

def envi(text: str) -> dict:
    assert text.startswith("ENVI"), "missing ENVI magic"
    d = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([A-Za-z ]+?)\s*=\s*(.*?)\s*$", line)
        if m:
            d[m.group(1).lower()] = m.group(2)
    return d

total = 0
seen_files = set()
for path, step, stem, bands, k, key in sel:
    hd = envi((dl / "hdr" / f"{stem}.hdr").read_text(encoding="ascii"))
    want = {"samples": "1280", "lines": "1024", "bands": str(bands), "header offset": "0",
            "data type": "12", "interleave": "bsq", "byte order": "0"}
    for kk, vv in want.items():
        got = hd.get(kk, "")
        if (got.lower() if kk == "interleave" else got) != vv:
            raise SystemExit(f"{stem}.hdr: {kk}={got!r} expected {vv!r}")
    raw = (dl / "frames" / f"{stem}_f{k:04d}.u16le").read_bytes()
    if len(raw) != FB:
        raise SystemExit(f"{stem}: frame byte range has {len(raw)} bytes")
    vals = struct.unpack(f"<{NPIX}H", raw)
    hist = [0] * 65536
    for v in vals:
        hist[v] += 1
    present = [v for v in range(65536) if hist[v]]
    vmin, vmax = present[0], present[-1]

    def q(frac: float) -> int:
        idx = int(frac * (NPIX - 1))
        acc = 0
        for v in present:
            acc += hist[v]
            if acc > idx:
                return v
        return vmax

    p1, p5, p95, p99 = q(0.01), q(0.05), q(0.95), q(0.99)
    occ = sum(1 for v in present if p5 <= v <= p95) / (p95 - p5 + 1)
    mode_count = max(hist)
    sat, zero = hist[4095], hist[0]
    if vmax > 4095:
        reason = "above_12bit_full_scale"
    elif len(present) <= 1:
        reason = "constant"
    elif sat > 0.02 * NPIX:
        reason = "saturated"
    elif zero > 0.01 * NPIX:
        reason = "zero_dominated"
    elif mode_count > 0.20 * NPIX:
        reason = "mode_dominated"
    elif p99 - p1 < 20:
        reason = "flat"
    elif occ < 0.90:
        reason = "sparse_code_lattice_digital_gain"
    else:
        reason = None
    if reason:
        if skipped.get(key) != reason:
            raise SystemExit(f"{stem}: re-derived skip reason {reason!r}, build said {skipped.get(key)!r}")
        continue
    if key in skipped:
        raise SystemExit(f"{stem}: valid frame was skipped ({skipped[key]})")
    r = by_key[key]
    scene = f"Path{path}" + (f"_Step{step}" if step is not None else "")
    expect = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
        "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
        "element_size_bytes": 2, "value_count": NPIX, "sample_size_bytes": FB,
        "sample_shape": [H, W], "path": path, "step": step, "frame_index": k,
        "byte_offset": k * FB, "source_bands": bands,
        "min": vmin, "max": vmax, "p1": p1, "p99": p99, "distinct_values": len(present),
        "saturated_count": sat, "zero_count": zero,
        "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/IHTest_202104_{scene}_BBSWIR_f{k:04d}_{H}x{W}.u16le",
    }
    for kk, vv in expect.items():
        if r.get(kk) != vv:
            raise SystemExit(f"{stem}: index {kk}={r.get(kk)!r} expected {vv!r}")
    if abs(r["dense_occupancy"] - occ) > 1e-5 or abs(r["mode_fraction"] - mode_count / NPIX) > 1e-5:
        raise SystemExit(f"{stem}: occupancy/mode fraction mismatch")
    sp = data_root / r["sample_path"]
    sbytes = sp.read_bytes()
    if sbytes != raw:
        raise SystemExit(f"{sp}: sample bytes differ from the source frame byte range")
    if hashlib.sha256(sbytes).hexdigest() != r["sha256"]:
        raise SystemExit(f"{sp}: sha256 mismatch")
    seen_files.add(sp.name)
    total += len(sbytes)

if seen_files != {p.name for p in out_dir.iterdir()}:
    raise SystemExit("sample directory contents differ from the index")
if len({r["sha256"] for r in index}) != len(index):
    raise SystemExit("duplicate frame payloads")
if total != stats["primary_bytes"] or len(index) != stats["frames"]:
    raise SystemExit("ingest stats disagree with re-derived output")
if total > 1_000_000_000:
    raise SystemExit("primary bytes exceed the 1 GB cap")
if len(index) < 120:
    raise SystemExit(f"only {len(index)} frames")
man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
if int(s["sample_count"]) != len(index) or int(s["total_size_bytes"]) != total:
    raise SystemExit(f"manifest scope {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total}")
print(f"verified frames={len(index)} skipped={len(skipped)} paths={len({r['path'] for r in index})} primary_bytes={total}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
