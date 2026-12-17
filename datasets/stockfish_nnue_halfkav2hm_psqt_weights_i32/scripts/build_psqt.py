#!/usr/bin/env python3
"""Build: decode the PSQT tensor of every pinned HalfKAv2_hm net from local
pieces, drop byte-identical duplicates, and write raw little-endian int32
samples plus the sample index. Local files only.

Two deterministic dedupe passes, nets in file-name order:
1. exact: drop a net whose decoded PSQT bytes equal an earlier kept net's;
2. near: drop a net if, against ANY earlier kept net, the fraction of
   positions with |a[i]-b[i]| <= NEAR_TOL is >= NEAR_FRAC (fine-tunes that
   barely moved the PSQT tensor)."""
import hashlib
import json
import os
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nnue_psqt as nn  # noqa: E402

DATASET_ID = "stockfish_nnue_halfkav2hm_psqt_weights_i32"
SERIES_ID = "psqt_weights_i32"
NEAR_TOL = 16
NEAR_FRAC = 0.50


def near_stats(a, b):
    within = 0
    absdiff = 0
    for x, y in zip(a, b):
        d = x - y
        if d < 0:
            d = -d
        absdiff += d
        if d <= NEAR_TOL:
            within += 1
    return within / len(a), absdiff / len(a)

data_root = Path(os.environ["DATA_ROOT"])
recipe_dir = Path(os.environ["RECIPE_DIR"])
dl = data_root / "downloads" / DATASET_ID / "pieces"
series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_dir = data_root / "index" / DATASET_ID
filt_dir = data_root / "filtered" / DATASET_ID

nets = nn.load_nets(recipe_dir / "scripts" / "nets.tsv")
if len(nets) != 59:
    raise SystemExit(f"pinned net list has {len(nets)} rows, expected 59")

if series_dir.exists():
    shutil.rmtree(series_dir)
series_dir.mkdir(parents=True)
index_dir.mkdir(parents=True, exist_ok=True)
filt_dir.mkdir(parents=True, exist_ok=True)

seen = {}
kept_vals = []
rows = []
dropped = []
near_dropped = []
for net in sorted(nets, key=lambda r: r["name"]):
    name = net["name"]
    hdr = (dl / f"{name}.header.bin").read_bytes()
    piece = (dl / f"{name}.psqt.bin").read_bytes()
    vals = nn.decode_psqt(net, hdr, piece)
    raw = struct.pack(f"<{nn.NVAL}i", *vals)
    digest = hashlib.sha256(raw).hexdigest()
    if digest in seen:
        dropped.append({"net": name, "duplicate_of": seen[digest]})
        print(f"drop {name}: PSQT identical to {seen[digest]}")
        continue
    near = None
    for kname, kv in kept_vals:
        frac, mad = near_stats(vals, kv)
        if frac >= NEAR_FRAC:
            near = {"net": name, "near_duplicate_of": kname,
                    "frac_within_16": round(frac, 6), "mean_abs_diff": round(mad, 3)}
            break
    if near is not None:
        near_dropped.append(near)
        print(f"drop {name}: near-duplicate of {near['near_duplicate_of']} "
              f"frac_within_16={near['frac_within_16']} mean_abs_diff={near['mean_abs_diff']}")
        continue
    seen[digest] = name
    kept_vals.append((name, vals))
    if len(set(vals)) < 2:
        raise SystemExit(f"{name}: constant PSQT tensor")
    stem = name[:-len(".nnue")]
    out = series_dir / f"{stem}.bin"
    out.write_bytes(raw)
    stored = struct.unpack(f"<{nn.NVAL}i", out.read_bytes())
    rows.append({
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": str(out.relative_to(data_root)),
        "numeric_kind": "int",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": len(raw),
        "value_count": nn.NVAL,
        "sample_shape": [nn.NFEAT, nn.NPSQT],
        "sample_axes": ["halfkav2_hm_feature", "psqt_bucket"],
        "min": min(stored),
        "max": max(stored),
        "sha256": digest,
        "source_net": name,
        "aux_l1": net["l1"],
        "aux_arch_hash": f"0x{net['arch']:08x}",
        "aux_ft_hash": f"0x{net['ft']:08x}",
        "aux_source_encoding": net["fmt"],
        "aux_git_blob_sha1": net["blob"],
    })
    print(f"keep {name} L1={net['l1']} fmt={net['fmt']} min={min(stored)} max={max(stored)}")

for r in rows:
    r["duplicates_dropped"] = [d["net"] for d in dropped if d["duplicate_of"] == r["source_net"]]
    r["near_duplicates_dropped"] = [d["net"] for d in near_dropped
                                    if d["near_duplicate_of"] == r["source_net"]]

with open(index_dir / "samples.jsonl", "w") as fh:
    for r in rows:
        fh.write(json.dumps(r, sort_keys=True) + "\n")

total = sum(r["sample_size_bytes"] for r in rows)
stats = {
    "dataset_id": DATASET_ID,
    "pinned_nets": len(nets),
    "kept_samples": len(rows),
    "dropped_exact_duplicates": dropped,
    "near_duplicate_rule": {"tolerance": NEAR_TOL, "min_fraction_within": NEAR_FRAC,
                            "compare_against": "every earlier kept net, file-name order"},
    "near_duplicates_dropped": near_dropped,
    "total_size_bytes": total,
    "value_count_per_sample": nn.NVAL,
}
(filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2) + "\n")
print(f"samples={len(rows)} dropped_duplicates={len(dropped)} "
      f"dropped_near_duplicates={len(near_dropped)} total_size_bytes={total}")
