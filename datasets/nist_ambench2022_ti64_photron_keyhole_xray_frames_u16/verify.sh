#!/usr/bin/env bash
# Independently re-derive every frame from the local zips (sequential
# local-header walk + strip-gathering TIFF reader in scripts/verify_lib.py,
# own p1 beam-on/stride logic) and check samples, index, ingest stats and
# manifest scope.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="nist_ambench2022_ti64_photron_keyhole_xray_frames_u16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

python3 -I - "$RECIPE_DIR" "$DATA_ROOT" <<'PY'
from __future__ import annotations

import collections
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

recipe = Path(sys.argv[1])
sys.dont_write_bytecode = True
sys.path.insert(0, str(recipe / "scripts"))
import verify_lib as V
from ambench_lib import DATASET_ID, SERIES_ID, RUNS, STRIDE, BEAM_ON_P1_MIN, MAX_MODE_FRACTION

data_root = Path(sys.argv[2])
download_dir = data_root / "downloads" / DATASET_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID

index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
stats = json.loads(stats_path.read_text(encoding="utf-8"))
by_key = {(r["run"], r["frame_number"]): r for r in index}
if len(by_key) != len(index) or len({r["sample_path"] for r in index}) != len(index):
    raise SystemExit("duplicate frames or sample paths in index")

total = 0
seen_files = set()
expected_keys = set()
per_run = {}
for run in RUNS:
    arc = download_dir / run["local"]
    if arc.stat().st_size != run["size"]:
        raise SystemExit(f"{arc}: size differs from pin")
    rx = re.compile(r"^" + re.escape(run["dir"]) + "/" + re.escape(run["stem"]) + r"(\d{5})\.tif$")
    W, H = run["width"], run["height"]
    n = W * H
    seen_frames, beam_on, beam_off = [], [], []
    for name, data in V.walk_local_headers(arc, lambda nm: bool(rx.match(nm))):
        if data is None:
            base = name.rsplit("/", 1)[-1]
            if base != "Thumbs.db" and not base.endswith(".cih"):
                raise SystemExit(f"{name}: unexpected non-frame member")
            continue
        fn = int(rx.match(name).group(1))
        seen_frames.append(fn)
        w, h, pix = V.tiff_pixels(data)
        if (w, h) != (W, H):
            raise SystemExit(f"{name}: geometry {w}x{h} != {W}x{H}")
        vals = struct.unpack(f"<{n}H", pix)
        srt = sorted(vals)
        median = srt[(n - 1) // 2]
        p1 = srt[(n - 1) // 100]
        if any(v & 15 for v in set(vals)):
            raise SystemExit(f"{name}: values not 12-bit MSB-aligned (low nibble set)")
        if p1 < BEAM_ON_P1_MIN:
            beam_off.append(fn)
            if (run["run"], fn) in by_key:
                raise SystemExit(f"{name}: beam-off/shutter-fade frame (p1 {p1}) was emitted")
            continue
        beam_on.append(fn)
        if (fn - 1) % STRIDE:
            if (run["run"], fn) in by_key:
                raise SystemExit(f"{name}: off-stride frame emitted")
            continue
        expected_keys.add((run["run"], fn))
        r = by_key.get((run["run"], fn))
        if r is None:
            raise SystemExit(f"{name}: selected beam-on frame missing from index")
        counts = collections.Counter(vals)
        mode_count = max(counts.values())
        if len(counts) < 2 or mode_count / n > MAX_MODE_FRACTION:
            raise SystemExit(f"{name}: degenerate frame emitted")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "value_count": n, "sample_size_bytes": 2 * n,
            "sample_shape": [H, W], "roi_geometry": f"{W}x{H}", "source_member": name,
            "min": srt[0], "max": srt[-1], "median": median, "p1": p1, "distinct_values": len(counts),
            "saturated_count": counts.get(65520, 0),
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{run['run']}_f{fn:03d}_{H}x{W}.u16le",
        }
        for k, v in expect.items():
            if r.get(k) != v:
                raise SystemExit(f"{name}: index field {k}={r.get(k)!r} expected {v!r}")
        path = data_root / r["sample_path"]
        raw = path.read_bytes()
        if raw != pix:
            raise SystemExit(f"{path}: sample bytes differ from re-derived pixels")
        if hashlib.sha256(raw).hexdigest() != r["sha256"]:
            raise SystemExit(f"{path}: sha256 mismatch")
        seen_files.add(path.name)
        total += len(raw)
    if sorted(seen_frames) != list(range(1, run["frames"] + 1)):
        raise SystemExit(f"{run['run']}: frames in zip are not 1..{run['frames']}")
    rs = stats["runs"][run["run"]]
    if rs["beam_on_frames"] != len(beam_on) or rs["beam_off_frames"] != beam_off:
        raise SystemExit(f"{run['run']}: ingest stats beam-on/off disagree with re-derivation")
    per_run[run["run"]] = (len(beam_on), len(beam_off), sum(1 for k in expected_keys if k[0] == run["run"]))

if set(by_key) != expected_keys:
    raise SystemExit("index frames differ from re-derived selection")
if seen_files != {p.name for p in out_dir.iterdir()}:
    raise SystemExit("sample directory contains files not in the index")
if len({r["sha256"] for r in index}) != len(index):
    raise SystemExit("duplicate frame payloads")
if total != stats["primary_bytes"] or len(index) != stats["frames"]:
    raise SystemExit("ingest stats disagree with re-derived output")
if total > 1_000_000_000:
    raise SystemExit("primary bytes exceed 1 GB cap")
man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
if int(s["sample_count"]) != len(index) or int(s["total_size_bytes"]) != total:
    raise SystemExit(f"manifest scope {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total}")
print(f"verified frames={len(index)} primary_bytes={total} per_run(beam_on,beam_off,emitted)={per_run}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
