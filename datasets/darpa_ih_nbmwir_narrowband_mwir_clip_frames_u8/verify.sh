#!/usr/bin/env bash
# Independently re-derive every sample from the local ENVI .hdr/.raw files
# (own TSV and header parsers; build.sh code is not reused) and check the
# emitted bytes, the index fields, the degenerate-clip policy, the excluded
# upstream duplicates and the manifest scope.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DATASET_ID="darpa_ih_nbmwir_narrowband_mwir_clip_frames_u8"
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
import sys
import tomllib
from pathlib import Path

recipe = Path(sys.argv[1])
data_root = Path(sys.argv[2])
DATASET_ID = "darpa_ih_nbmwir_narrowband_mwir_clip_frames_u8"
SERIES_ID = "nbmwir_counts_u8"
FRAME = 320 * 240
dl = data_root / "downloads" / DATASET_ID
out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
errors: list[str] = []


def fail(msg: str) -> None:
    errors.append(msg)


key_re = re.compile(r"^IHTest_202009_DistStA/Path(\d+)_DistStA/Path\1_Step(\d+)_DistStA/"
                    r"(IHTest_202009_Path\1_Step\2_NBMWIR(?:_7deg)?_DistStA)\.raw$")
lines = (recipe / "scripts" / "selection.tsv").read_text(encoding="utf-8").splitlines()
cols = lines[0].split("\t")
sel = []
for ln in lines[1:]:
    if not ln.strip():
        continue
    v = ln.split("\t")
    if len(v) != len(cols):
        raise SystemExit(f"bad selection row: {ln!r}")
    r = dict(zip(cols, v))
    m = key_re.match(r["raw_key"])
    if not m or m.group(3) != r["stem"] or r["hdr_key"] != r["raw_key"][:-4] + ".hdr":
        raise SystemExit(f"selection key outside the 202009 NBMWIR set: {r['raw_key']}")
    sel.append(r)
if len(sel) != 29:
    fail(f"selection lists {len(sel)} NBMWIR files, expected 29")
# Duplicates: keep=0 exactly for the later copies of a repeated MD5 ETag.
seen: dict[str, str] = {}
for r in sel:
    first = seen.get(r["raw_md5_etag"])
    if first is None:
        seen[r["raw_md5_etag"]] = r["stem"]
        if r["keep"] != "1" or r["duplicate_of"] != "-":
            fail(f"{r['stem']} is unique but keep={r['keep']} duplicate_of={r['duplicate_of']}")
    elif r["keep"] != "0" or r["duplicate_of"] != first:
        fail(f"{r['stem']} duplicates {first} but keep={r['keep']} duplicate_of={r['duplicate_of']}")
kept = [r for r in sel if r["keep"] == "1"]


def header_fields(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    joined = re.sub(r"\{\s*\r?\n", "{", text)
    for raw_line in joined.splitlines():
        m = re.match(r"^\s*([^=]+?)\s*=\s*(.*?)\s*$", raw_line)
        if m:
            out[m.group(1).lower()] = m.group(2).strip("{}").strip().lower()
    return out


idx = {}
for ln in index_path.read_text(encoding="utf-8").splitlines():
    rec = json.loads(ln)
    if rec["sample_path"] in idx:
        fail(f"duplicate index path {rec['sample_path']}")
    idx[rec["sample_path"]] = rec

expected_paths = set()
total = 0
hashes = set()
frame_seen: dict[bytes, str] = {}
for r in kept:
    stem = r["stem"]
    h = header_fields((dl / "hdr" / f"{stem}.hdr").read_text(encoding="ascii"))
    bands = int(r["bands"])
    for k, v in {"samples": "320", "lines": "240", "bands": str(bands), "data type": "1",
                 "interleave": "bsq", "header offset": "0", "byte order": "0"}.items():
        if h.get(k) != v:
            fail(f"{stem}: header {k}={h.get(k)!r} != {v!r}")
    src = (dl / "raw" / f"{stem}.raw").read_bytes()
    if len(src) != bands * FRAME or len(src) != int(r["raw_size"]):
        fail(f"{stem}: source size {len(src)} != {bands}*76800")
    if hashlib.md5(src).hexdigest() != r["raw_md5_etag"]:
        fail(f"{stem}: source MD5 != pinned ETag")
    rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem.replace('_DistStA', '')}.u8"
    expected_paths.add(rel)
    p = data_root / rel
    if not p.is_file():
        fail(f"missing sample {rel}")
        continue
    smp = p.read_bytes()
    if smp != src:
        fail(f"{rel}: bytes differ from the source cube")
    total += len(smp)
    sha = hashlib.sha256(smp).hexdigest()
    if sha in hashes:
        fail(f"{rel}: duplicate payload")
    hashes.add(sha)
    hist = [smp.count(bytes((v,))) for v in range(256)]
    if sum(hist) != len(smp):
        fail(f"{rel}: histogram does not cover the sample")
    nz = [v for v in range(256) if hist[v]]
    lo, hi = nz[0], nz[-1]
    mode_n = max(hist)
    if lo == hi or len(nz) < 32 or mode_n / len(smp) > 0.5:
        fail(f"{rel}: degenerate clip (range {lo}..{hi}, distinct {len(nz)}, mode {mode_n/len(smp):.3f})")
    for f in range(bands):
        fr = smp[f * FRAME:(f + 1) * FRAME]
        if fr.count(fr[0]) == FRAME:
            fail(f"{rel}: constant frame {f}")
        d = hashlib.blake2b(fr, digest_size=16).digest()
        owner = frame_seen.setdefault(d, rel)
        if owner != rel:
            fail(f"{rel}: frame {f} duplicates a frame of {owner}")
    rec = idx.get(rel)
    if rec is None:
        fail(f"{rel}: not indexed")
        continue
    want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(smp),
            "value_count": len(smp), "sha256": sha, "min": lo, "max": hi, "distinct_values": len(nz),
            "sample_shape": [bands, 240, 320], "sample_axes": ["frame", "y", "x"], "sample_rank": 3,
            "zero_count": hist[0], "saturated_count": hist[255], "source_md5_etag": r["raw_md5_etag"],
            "frames": bands, "role": "primary"}
    for k, v in want.items():
        if rec.get(k) != v:
            fail(f"{rel}: index {k}={rec.get(k)!r} != {v!r}")
    if abs(rec.get("mode_fraction", -1) - mode_n / len(smp)) > 1e-6:
        fail(f"{rel}: index mode_fraction mismatch")

if set(idx) != expected_paths:
    fail(f"index/sample set mismatch: extra={sorted(set(idx) - expected_paths)} missing={sorted(expected_paths - set(idx))}")
on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{q.name}" for q in out_dir.iterdir()}
if on_disk != expected_paths:
    fail(f"stray or missing files in {out_dir}: {sorted(on_disk ^ expected_paths)}")
for r in sel:
    if r["keep"] != "1":
        dup_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{r['stem'].replace('_DistStA', '')}.u8"
        if dup_rel in on_disk:
            fail(f"excluded duplicate {r['stem']} was emitted")

stats = json.loads(stats_path.read_text(encoding="utf-8"))
if stats.get("clips") != len(kept) or stats.get("primary_bytes") != total:
    fail(f"ingest_stats mismatch: {stats.get('clips')} clips / {stats.get('primary_bytes')} bytes")

man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if man["dataset_id"] != DATASET_ID:
    fail("manifest dataset_id mismatch")
series = [s for s in man["series"] if s.get("role") == "primary"]
if len(series) != 1 or series[0]["id"] != SERIES_ID:
    fail("manifest must declare exactly the one primary series")
else:
    s = series[0]
    if s["sample_count"] != len(expected_paths) or s["total_size_bytes"] != total:
        fail(f"manifest scope {s['sample_count']}/{s['total_size_bytes']} != realized {len(expected_paths)}/{total}")
    if (s["numeric_kind"], s["bit_width"]) != ("uint", 8):
        fail("manifest numeric type mismatch")
if total > 1_000_000_000:
    fail("primary output exceeds 1 GB")

if errors:
    for e in errors[:50]:
        print("FAIL", e, file=sys.stderr)
    raise SystemExit(f"verify failed with {len(errors)} errors")
print(f"verify ok clips={len(expected_paths)} primary_bytes={total} excluded_duplicates={len(sel) - len(kept)}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
