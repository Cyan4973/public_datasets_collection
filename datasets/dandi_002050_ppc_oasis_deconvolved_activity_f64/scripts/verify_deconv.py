#!/usr/bin/env python3
"""Independent verifier for the DANDI:002050 OASIS deconvolved-activity samples.

Deliberately avoids ppc_deconv.py's decode path:
  * re-locates Deconvolved/data of every pinned session by direct HDF5 path
    resolution, re-checks dtype / shape / chunk geometry / deflate level and
    re-walks the chunk B-tree, comparing the column-block-0 chunks with
    chunks.tsv;
  * re-inflates every cached chunk with plain zlib.decompress, checks its
    SHA-256 against inventory.tsv, and re-derives each selected column as raw
    64-bit words through a strided memoryview (no float decode), cropping
    edge-chunk padding rows;
  * classifies non-finite, negative and zero values from the IEEE-754 bit
    patterns and re-applies the shared drop rule (finite, nothing below
    -1e-12, nonzero * 1000 >= frames);
  * byte-compares every sample, checks every index field, min/max from the
    stored float64, duplicates, constant samples, stray files, the build stats
    and the manifest sample_count / total_size_bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_002050_ppc_oasis_deconvolved_activity_f64"
SERIES_ID = "ppc_oasis_deconvolved_activity_f64"
DATA_PATH = "/processing/ophys/Deconvolved/Deconvolved/data"
K_CELLS = 10
CROWS, CCOLS = 2000, 64
CHUNK_BYTES = CROWS * CCOLS * 8
EXP_MASK = 0x7FF0000000000000
ABS_MASK = 0x7FFFFFFFFFFFFFFF
SIGN = 0x8000000000000000
NEGATIVE_TOLERANCE = -1e-12  # solver round-off below zero is kept; anything lower drops the column
NAME_RE = re.compile(r"^sub-[A-Za-z0-9-]+_ses-[0-9]{8}_n[0-9]{3}\.f64$")
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def tsv(path: Path) -> list[dict[str, str]]:
    lines = [line for line in path.read_text().splitlines() if line.strip()]
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:]]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--recipe-dir", required=True)
    parser.add_argument("--block-size", type=int, default=H.BLOCK_SIZE)
    parser.add_argument("--no-manifest", action="store_true", help="self-test only")
    args = parser.parse_args()
    if sys.byteorder != "little":
        fail("this verifier reads raw little-endian words and must run on a little-endian host")
    data_root, recipe = Path(args.data_root), Path(args.recipe_dir)
    downloads = data_root / "downloads" / DATASET_ID
    sessions = tsv(recipe / "sessions.tsv")
    pinned: dict[str, list[tuple[int, int, int]]] = {}
    for c in tsv(recipe / "chunks.tsv"):
        pinned.setdefault(c["asset_id"], []).append((int(c["row_offset"]), int(c["address"]), int(c["stored_bytes"])))
    inventory = {(r["asset_id"], int(r["row_offset"])): r for r in tsv(downloads / "inventory.tsv")}
    if set(pinned) != {s["asset_id"] for s in sessions}:
        fail("chunks.tsv and sessions.tsv disagree on the asset set")

    expected: dict[str, dict[str, object]] = {}
    drops: dict[str, int] = {}
    for s in sessions:
        aid, size = s["asset_id"], int(s["size_bytes"])
        frames, cells = int(s["frames"]), int(s["cells"])
        # 1. Independent HDF5 location by direct path.
        f = H.H5File(H.BlockStore(downloads / "sessions" / aid / "meta", size, args.block_size), size)
        if f.scalar_string(f.resolve("/identifier")) != s["nwb_identifier"]:
            fail(f"{aid}: NWB identifier changed")
        info = f.dataset(f.resolve(DATA_PATH))
        dtype = bytes(info["datatype"])
        if (tuple(info["shape"]) != (frames, cells) or info["layout_class"] != 2
                or tuple(info["chunk_shape"]) != (CROWS, CCOLS) or int(info["element_size"]) != 8
                or dtype[:20] != H.H5T_IEEE_F64LE or any(dtype[20:])
                or [(fid, vals) for fid, _, vals in info["filters"]] != [(H.FILTER_DEFLATE, (4,))]
                or int(info["chunk_btree"]) != int(s["chunk_btree"])):
            fail(f"{aid}: Deconvolved/data layout differs from sessions.tsv")
        tree = f.chunks(int(info["chunk_btree"]), 2)
        if len(tree) != int(s["chunk_count"]) or len(tree) != -(-frames // CROWS) * -(-cells // CCOLS):
            fail(f"{aid}: chunk count {len(tree)} differs from the pinned / implied grid")
        col0 = sorted((int(t["offsets"][0]), int(t["address"]), int(t["stored_bytes"]))
                      for t in tree if t["offsets"][1] == 0 and t["offsets"][2] == 0 and t["filter_mask"] == 0)
        if col0 != sorted(pinned[aid]) or [r for r, _, _ in col0] != list(range(0, frames, CROWS)):
            fail(f"{aid}: column-block-0 chunks differ from chunks.tsv")
        # 2. Raw-word re-derivation of the first K columns.
        words_by_col: list[list[int]] = [[] for _ in range(K_CELLS)]
        for r0, _, stored in col0:
            raw = (downloads / "sessions" / aid / "chunks" / f"r{r0:06d}.zlib").read_bytes()
            if len(raw) != stored or hashlib.sha256(raw).hexdigest() != inventory[(aid, r0)]["sha256"]:
                fail(f"{aid} r{r0}: chunk file size/SHA-256 differs from chunks.tsv / inventory.tsv")
            plain = zlib.decompress(raw)
            if len(plain) != CHUNK_BYTES:
                fail(f"{aid} r{r0}: inflated to {len(plain)} bytes")
            words = memoryview(plain).cast("Q")
            valid = min(CROWS, frames - r0)
            for j in range(K_CELLS):
                words_by_col[j].extend(words[j : valid * CCOLS : CCOLS].tolist())
        for j, words in enumerate(words_by_col):
            if len(words) != frames:
                fail(f"{aid} column {j}: {len(words)} values != {frames}")
            nonfinite = sum(1 for w in words if (w & EXP_MASK) == EXP_MASK)
            zeros = sum(1 for w in words if (w & ABS_MASK) == 0)
            negative = sum(1 for w in words if (w & SIGN) and (w & ABS_MASK))
            nonzero = frames - zeros
            floats_all = struct.unpack(f"<{frames}d", struct.pack(f"<{frames}Q", *words)) if not nonfinite else ()
            if nonfinite:
                reason = "non_finite"
            elif negative and min(floats_all) < NEGATIVE_TOLERANCE:
                reason = "negative"
            elif nonzero == 0:
                reason = "all_zero"
            elif nonzero * 1000 < frames:
                reason = "under_0.1pct_nonzero"
            else:
                reason = ""
            if reason:
                drops[reason] = drops.get(reason, 0) + 1
                continue
            payload = struct.pack(f"<{frames}Q", *words)
            floats = floats_all
            name = f"samples/{DATASET_ID}/{SERIES_ID}/sub-{s['subject_id']}_ses-{s['session_date']}_n{j:03d}.f64"
            expected[name] = {"sha": hashlib.sha256(payload).hexdigest(), "frames": frames, "zeros": zeros,
                              "nonzero": nonzero, "negative": negative, "min": min(floats), "max": max(floats), "asset": aid, "j": j,
                              "roi": int(s["selected_roi_ids"].split(",")[j])}

    # 3. Index rows and sample files.
    rows = [json.loads(line) for line in
            (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if line.strip()]
    seen_paths, seen_sha = set(), set()
    total_bytes = total_values = total_zeros = total_negative = 0
    for row in rows:
        for key in REQUIRED:
            if key not in row:
                fail(f"index row lacks {key}: {row.get('sample_path')}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
            fail(f"index row constants wrong: {row['sample_path']}")
        name = row["sample_path"]
        if not NAME_RE.match(name.rsplit("/", 1)[-1]) or name in seen_paths:
            fail(f"bad or duplicate index path {name}")
        seen_paths.add(name)
        want = expected.get(name)
        if want is None:
            fail(f"indexed sample {name} should not exist (dropped or unknown)")
        data = (data_root / name).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha != want["sha"] or row["sha256"] != sha:
            fail(f"{name}: bytes differ from the independently re-derived column")
        if sha in seen_sha:
            fail(f"{name}: duplicate sample content")
        seen_sha.add(sha)
        if (row["value_count"] != want["frames"] or row["sample_size_bytes"] != 8 * want["frames"]
                or len(data) != 8 * want["frames"] or row["zero_count"] != want["zeros"]
                or row["nonzero_count"] != want["nonzero"] or row["negative_count"] != want["negative"]
                or row["min"] != want["min"]
                or row["max"] != want["max"] or row["asset_id"] != want["asset"]
                or row["paper_neuron_index"] != want["j"] or row["suite2p_roi_id"] != want["roi"]):
            fail(f"{name}: index fields differ from re-derived values")
        if want["min"] == want["max"] or want["min"] < NEGATIVE_TOLERANCE or want["max"] <= 0.0:
            fail(f"{name}: constant, negative or non-positive sample")
        total_bytes += len(data)
        total_values += want["frames"]
        total_zeros += want["zeros"]
        total_negative += want["negative"]
    missing = set(expected) - seen_paths
    if missing:
        fail(f"{len(missing)} expected samples missing from the index, e.g. {sorted(missing)[:2]}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    if on_disk != seen_paths:
        fail(f"sample directory has {len(on_disk - seen_paths)} stray / {len(seen_paths - on_disk)} missing files")
    if not rows:
        fail("no samples")

    # 4. Build stats, floors and manifest.
    stats = json.loads((data_root / "filtered" / DATASET_ID / "build_stats.json").read_text())
    if (stats["samples"] != len(rows) or stats["total_bytes"] != total_bytes or stats["dropped"] != drops
            or stats["negative_roundoff_values"] != total_negative):
        fail(f"build_stats.json disagrees (samples={stats['samples']} dropped={stats['dropped']} vs {drops})")
    values_sorted = sorted(r["value_count"] for r in rows)
    median = values_sorted[len(values_sorted) // 2]
    if total_values < 10000 or median < 1000:
        fail("below acceptance floor")
    if not args.no_manifest:
        manifest = tomllib.loads((recipe / "manifest.toml").read_text())
        series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
        if len(series) != 1:
            fail("manifest series missing")
        if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
            fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
                 f"!= realized {len(rows)}/{total_bytes}")
    print(f"verify ok samples={len(rows)} bytes={total_bytes} values={total_values} median_values={median} "
          f"zero_fraction={total_zeros / total_values:.4f} negative_roundoff_values={total_negative} "
          f"dropped={drops} sessions={len(sessions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
