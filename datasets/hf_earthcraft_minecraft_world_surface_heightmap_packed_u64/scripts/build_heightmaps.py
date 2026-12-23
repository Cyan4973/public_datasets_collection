#!/usr/bin/env python3
"""Build: emit Heightmaps.WORLD_SURFACE packed words, one sample per region.

For each region in selection.tsv (download order = numeric (x, z) order):
  * re-check size and SHA-256 against the pinned regions index;
  * walk the 1,024-entry chunk table in index order (x + 32*z), skipping
    absent chunks; require compression type 2 (zlib);
  * parse the chunk NBT with anvil_nbt.parse_nbt and take
    Heightmaps.WORLD_SURFACE (TAG_Long_Array);
  * structural checks (fatal): exactly 52 longs; word >> 55 == 0; every
    11-bit field <= 1024; fields 1..4 of word 51 are zero (256 = 51*5 + 1);
  * region policy (whole region excluded and logged, never partially kept):
      - any chunk whose DataVersion != 3955 (re-saved by the game, see README)
      - any chunk whose Status != "minecraft:full"
      - any chunk lacking Heightmaps.WORLD_SURFACE
      - the region's most common word covers >= 80% of its words
        (near-uniform flat/water tile)
  * write the words whole, as uint64 little-endian, concatenated in chunk
    table order: samples/<id>/<series>/r.<x>.<z>.u64le.bin
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import anvil_nbt as A  # noqa: E402

DATASET_ID = "hf_earthcraft_minecraft_world_surface_heightmap_packed_u64"
SERIES_ID = "earthcraft_world_surface_heightmap_packed_u64"
GENERATOR_DATA_VERSION = 3955
KNOWN_DATA_VERSIONS = {3955, 4556}
WORDS_PER_CHUNK = 52
BITS = 11
FIELDS_PER_WORD = 5
MAX_FIELD = 1024
MODE_SHARE_LIMIT = 0.80


class StructureError(Exception):
    pass


def check_words(words, where: str) -> list[int]:
    if len(words) != WORDS_PER_CHUNK:
        raise StructureError(f"{where}: WORLD_SURFACE has {len(words)} longs, expected {WORDS_PER_CHUNK}")
    out = []
    for k, w in enumerate(words):
        if w < 0 or w >> 55:
            raise StructureError(f"{where}: word {k} uses bits 55-63 ({w & 0xFFFFFFFFFFFFFFFF:#x})")
        for j in range(FIELDS_PER_WORD):
            f = (w >> (BITS * j)) & 0x7FF
            if f > MAX_FIELD:
                raise StructureError(f"{where}: word {k} field {j} = {f} > {MAX_FIELD}")
            if k == WORDS_PER_CHUNK - 1 and j > 0 and f:
                raise StructureError(f"{where}: padding field {j} of last word is nonzero")
        out.append(w)
    return out


def process_region(path: Path):
    data = path.read_bytes()
    words: list[int] = []
    chunk_indices: list[int] = []
    versions = collections.Counter()
    reasons = collections.Counter()
    for idx, ctype, payload in A.iter_region_chunks(data):
        if ctype != 2:
            raise StructureError(f"{path.name} chunk {idx}: compression type {ctype}, only zlib (2) accepted")
        _, root = A.parse_nbt(zlib.decompress(payload))
        dv = root.get("DataVersion")
        if dv not in KNOWN_DATA_VERSIONS:
            raise StructureError(f"{path.name} chunk {idx}: unexpected DataVersion {dv!r}")
        versions[dv] += 1
        if dv != GENERATOR_DATA_VERSION:
            reasons["game_resaved_data_version"] += 1
        if root.get("Status") != "minecraft:full":
            reasons["status_not_full"] += 1
        ws = (root.get("Heightmaps") or {}).get("WORLD_SURFACE")
        if ws is None:
            reasons["missing_world_surface"] += 1
            continue
        if not isinstance(ws, A.LongArray):
            raise StructureError(f"{path.name} chunk {idx}: WORLD_SURFACE is not a TAG_Long_Array")
        words.extend(check_words(ws, f"{path.name} chunk {idx}"))
        chunk_indices.append(idx)
    mode_share = 0.0
    if words:
        mode_share = collections.Counter(words).most_common(1)[0][1] / len(words)
        if mode_share >= MODE_SHARE_LIMIT:
            reasons["near_uniform_tile"] += 1
    else:
        reasons["no_chunks"] += 1
    return words, chunk_indices, versions, reasons, mode_share


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    selection = dl / "meta" / "selection.tsv"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    rows = [line.split("\t") for line in selection.read_text(encoding="utf-8").splitlines() if line]
    index_rows = []
    excluded = []
    agg = hashlib.sha256()
    total_values = 0
    for n, (rpath, rbytes, rsha, rchunks, _bitmap) in enumerate(rows, 1):
        path = dl / "region" / Path(rpath).name
        if path.stat().st_size != int(rbytes):
            raise SystemExit(f"{path}: size mismatch")
        if hashlib.sha256(path.read_bytes()).hexdigest() != rsha:
            raise SystemExit(f"{path}: SHA-256 mismatch")
        words, chunk_idx, versions, reasons, share = process_region(path)
        if len(chunk_idx) + reasons.get("missing_world_surface", 0) != int(rchunks):
            raise SystemExit(f"{path.name}: chunk count disagrees with regions.json ({rchunks})")
        info = {
            "region_path": rpath,
            "chunks_present": int(rchunks),
            "data_versions": {str(k): v for k, v in sorted(versions.items())},
            "mode_share": round(share, 6),
        }
        if reasons:
            excluded.append({**info, "reasons": dict(reasons)})
            print(f"[{n}/{len(rows)}] EXCLUDE {path.name} reasons={dict(reasons)} share={share:.3f} dv={dict(versions)}", flush=True)
            continue
        raw = struct.pack(f"<{len(words)}Q", *words)
        sample_name = Path(rpath).name[: -len(".mca")] + ".u64le.bin"
        (out_dir / sample_name).write_bytes(raw)
        sha = hashlib.sha256(raw).hexdigest()
        agg.update(sha.encode() + b"\n")
        heights = [(w >> (BITS * j)) & 0x7FF for w in words for j in range(FIELDS_PER_WORD)]
        # Drop the 4 padding fields of each chunk's last word for the stats.
        real = [h for i, h in enumerate(heights) if i % (WORDS_PER_CHUNK * FIELDS_PER_WORD) < 256]
        x, z = (int(v) for v in Path(rpath).name.split(".")[1:3])
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str((out_dir / sample_name).relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": len(words),
            "region_x": x,
            "region_z": z,
            "source_path": rpath,
            "source_sha256": rsha,
            "chunk_count": len(chunk_idx),
            "words_per_chunk": WORDS_PER_CHUNK,
            "chunk_order": "chunk table index x + 32*z, absent chunks skipped",
            "data_version": GENERATOR_DATA_VERSION,
            "min": min(words),
            "max": max(words),
            "distinct_words": len(set(words)),
            "mode_share": round(share, 6),
            "height_field_min": min(real),
            "height_field_max": max(real),
            "sha256": sha,
        })
        total_values += len(words)
        print(f"[{n}/{len(rows)}] keep {path.name} chunks={len(chunk_idx)} words={len(words)} distinct={len(set(words))} share={share:.3f} h={min(real)}-{max(real)}", flush=True)

    with index_path.open("w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "regions_selected": len(rows),
        "samples": len(index_rows),
        "excluded_regions": len(excluded),
        "exclusions": excluded,
        "total_values": total_values,
        "total_bytes": total_values * 8,
        "median_values": sizes[len(sizes) // 2] if sizes else 0,
        "aggregate_sha256": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "exclusions"}))
    if not index_rows:
        raise SystemExit("no samples emitted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
