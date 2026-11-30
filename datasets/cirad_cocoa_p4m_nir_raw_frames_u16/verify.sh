#!/usr/bin/env bash
# Independently re-derive every NIR frame from the local archives (own zlib
# tar walker + own TIFF IFD reader, no tarfile) and check the emitted samples,
# the index, the skip list and the manifest scope.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="cirad_cocoa_p4m_nir_raw_frames_u16"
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
import os
import re
import struct
import sys
import tomllib
from pathlib import Path

recipe = Path(sys.argv[1])
sys.dont_write_bytecode = True
sys.path.insert(0, str(recipe / "scripts"))
import verify_lib as V
from p4m_lib import (DATASET_ID, SERIES_ID, PLOTS, MAX_MODE_FRACTION, NEAR_FULL_SCALE,
                     MAX_NEAR_FULL_SCALE_FRACTION, MIN_FRAMES_TOTAL)

data_root = Path(sys.argv[2])
download_dir = data_root / "downloads" / DATASET_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
CHECK_MANIFEST = os.environ.get("P4M_SKIP_MANIFEST_CHECK", "0") != "1"
W, H = 1600, 1300
NPIX = W * H

index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
stats = json.loads(stats_path.read_text(encoding="utf-8"))
by_member = {r["source_member"]: r for r in index}
if len(by_member) != len(index) or len({r["sample_path"] for r in index}) != len(index):
    raise SystemExit("duplicate members or sample paths in index")
skipped = {s["source_member"]: s["reason"] for s in stats["skipped"]}
if set(skipped) & set(by_member):
    raise SystemExit("member both skipped and emitted")
if len(index) < MIN_FRAMES_TOTAL:
    raise SystemExit(f"only {len(index)} frames (< {MIN_FRAMES_TOTAL})")

member_re = re.compile(r"^plot_B\d\d/Image multi/DJI_\d{4}\.TIF$")
total = 0
seen_members = set()
seen_files = set()
for plot, fid, size, md5 in PLOTS:
    arc = download_dir / f"{plot}.tar.gz"
    if arc.stat().st_size != size:
        raise SystemExit(f"{arc}: size differs from pin")
    for name, typ, msize, data in V.walk_tar_gz(arc, lambda n: bool(member_re.match(n))):
        if data is None:
            continue
        if not name.startswith(plot + "/"):
            raise SystemExit(f"{name}: wrong plot directory")
        ifd = V.read_ifd(data)
        b1, b2 = V.band_from_xmp(data, ifd)
        if b1 != b2:
            raise SystemExit(f"{name}: XMP band names disagree {b1!r}/{b2!r}")
        if b1 != "NIR":
            if name in by_member or name in skipped:
                raise SystemExit(f"{name}: non-NIR band {b1!r} was collected")
            continue
        seen_members.add(name)
        for tag, want in ((256, W), (257, H), (258, 16), (259, 1), (262, 1), (277, 1)):
            if ifd[tag][2] != want:
                raise SystemExit(f"{name}: tag {tag}={ifd[tag][2]} expected {want}")
        if ifd[273][1] != 1 or ifd[279][1] != 1 or ifd[279][2] != 2 * NPIX:
            raise SystemExit(f"{name}: not a single {2*NPIX}-byte strip")
        off = ifd[273][2]
        vals = struct.unpack_from(f"<{NPIX}H", data, off)
        counts = collections.Counter(vals)
        mode_value, mode_count = max(counts.items(), key=lambda t: (t[1], -t[0]))
        if any(v & 0x3F for v in counts):
            raise SystemExit(f"{name}: value not a multiple of 64 (expected 10-bit MSB-aligned)")
        near_fs = sum(c for v, c in counts.items() if v >= NEAR_FULL_SCALE)
        degenerate = (len(counts) == 1 or mode_count / NPIX > MAX_MODE_FRACTION
                      or near_fs / NPIX > MAX_NEAR_FULL_SCALE_FRACTION)
        if degenerate:
            if name not in skipped:
                raise SystemExit(f"{name}: degenerate frame was not skipped")
            continue
        if name in skipped:
            raise SystemExit(f"{name}: valid frame was skipped ({skipped[name]})")
        r = by_member.get(name)
        if r is None:
            raise SystemExit(f"{name}: NIR frame missing from index")
        stem = name.rsplit("/", 1)[1][:-4]
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "value_count": NPIX, "sample_size_bytes": 2 * NPIX,
            "sample_shape": [H, W], "plot": plot, "band_name": "NIR",
            "min": min(counts), "max": max(counts), "distinct_values": len(counts),
            "mode_value": mode_value, "near_full_scale_count": near_fs,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{plot}_{stem}_nir_1300x1600.u16le",
        }
        for k, v in expect.items():
            if r.get(k) != v:
                raise SystemExit(f"{name}: index field {k}={r.get(k)!r} expected {v!r}")
        path = data_root / r["sample_path"]
        raw = path.read_bytes()
        if raw != struct.pack(f"<{NPIX}H", *vals):
            raise SystemExit(f"{path}: sample bytes differ from re-derived strip")
        if hashlib.sha256(raw).hexdigest() != r["sha256"]:
            raise SystemExit(f"{path}: sha256 mismatch")
        seen_files.add(path.name)
        total += len(raw)

if set(by_member) - seen_members or set(skipped) - seen_members:
    raise SystemExit("index/skip list names members not found as NIR frames in the archives")
if seen_files != {p.name for p in out_dir.iterdir()}:
    raise SystemExit("sample directory contains files not in the index")
if len({r["sha256"] for r in index}) != len(index):
    raise SystemExit("duplicate frame payloads")
if total != stats["primary_bytes"] or len(index) != stats["frames"]:
    raise SystemExit("ingest stats disagree with re-derived output")
if total > 1_000_000_000:
    raise SystemExit("primary bytes exceed 1 GB cap")
if CHECK_MANIFEST:
    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
    if int(s["sample_count"]) != len(index) or int(s["total_size_bytes"]) != total:
        raise SystemExit(f"manifest scope {s['sample_count']}/{s['total_size_bytes']} != realized {len(index)}/{total}")
per_plot = collections.Counter(r["plot"] for r in index)
print(f"verified frames={len(index)} skipped={len(skipped)} primary_bytes={total} per_plot={dict(per_plot)}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
