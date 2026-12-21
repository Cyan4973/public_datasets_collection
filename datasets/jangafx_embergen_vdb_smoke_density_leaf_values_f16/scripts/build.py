"""Decode pinned EmberGen GroundExplosion VDB frames into raw binary16 density samples.

Usage: build.py <data_root> <recipe_dir>
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import zlib
from array import array
from pathlib import Path

RECIPE = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(RECIPE / "scripts"))
import vdb_half  # noqa: E402
from dl_check import load_members  # noqa: E402

DATA = Path(sys.argv[1]).resolve()
DATASET_ID = "jangafx_embergen_vdb_smoke_density_leaf_values_f16"
SERIES_ID = "embergen_ground_explosion_density_f16"
DL = DATA / "downloads" / DATASET_ID / "ground_explosion_VDB"
SAMPLES = DATA / "samples" / DATASET_ID / SERIES_ID
INDEX = DATA / "index" / DATASET_ID / "samples.jsonl"
FILTERED = DATA / "filtered" / DATASET_ID
EXPECTED_EMBERGEN = "0.7.5.7"


def fail(msg: str):
    raise SystemExit(f"FATAL: {msg}")


def half_to_float(h: int) -> float:
    import struct
    return struct.unpack("<e", h.to_bytes(2, "little"))[0]


def main():
    members = [m for m in load_members(RECIPE / "scripts" / "members.tsv") if m["name"].endswith(".vdb")]
    if len(members) != 42:
        fail(f"expected 42 pinned frames, found {len(members)}")
    if SAMPLES.parent.exists():
        shutil.rmtree(SAMPLES.parent)
    SAMPLES.mkdir(parents=True)
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    FILTERED.mkdir(parents=True, exist_ok=True)

    rows, stats = [], []
    for m in sorted(members, key=lambda x: x["name"]):
        base = os.path.basename(m["name"])
        frame = int(base.rsplit("_", 1)[1].split(".")[0])
        path = DL / base
        if not path.is_file():
            fail(f"missing local frame {path}; run download.sh")
        data = path.read_bytes()
        if len(data) != m["uncompressed"] or zlib.crc32(data) & 0xFFFFFFFF != m["crc32"]:
            fail(f"{base}: size/CRC32 differs from pinned central-directory entry")
        try:
            hdr, g = vdb_half.density_grid(data, want_bbox=True)
        except vdb_half.VDBError as exc:
            fail(f"{base}: {exc}")
        meta = g["meta"]
        if hdr["version"] != 224:
            fail(f"{base}: file version {hdr['version']}")
        if meta.get("embergen_version") != EXPECTED_EMBERGEN:
            fail(f"{base}: embergen_version {meta.get('embergen_version')!r}")
        if meta.get("grid_type", "density") != "density":
            fail(f"{base}: grid_type metadata {meta.get('grid_type')!r}")
        if g["background"] != 0.0 or g["root_tiles"] != 0:
            fail(f"{base}: background {g['background']} / root tiles {g['root_tiles']} not the expected 0/0")
        if g["active_voxels"] + g["active_tile_voxels"] != meta.get("file_voxel_count"):
            fail(f"{base}: active leaf voxels {g['active_voxels']} + active tile voxels "
                 f"{g['active_tile_voxels']} != file_voxel_count {meta.get('file_voxel_count')}")
        if g["active_tile_extents"] not in ([], [8]):
            fail(f"{base}: unexpected active tile extents {g['active_tile_extents']}")
        tile_vals = [half_to_float(int.from_bytes(w, "little")) for w in g["active_tile_half_words"]]
        if any(not (v >= 0.0) or v == float("inf") for v in tile_vals):
            fail(f"{base}: non-finite or negative active tile value")
        bb = g["active_bbox"]
        if bb != (tuple(meta.get("file_bbox_min")), tuple(meta.get("file_bbox_max"))):
            fail(f"{base}: active bbox {bb} != file_bbox metadata")
        if g["transform"]["voxel_size"] != (1.0, 1.0, 1.0):
            fail(f"{base}: voxel size {g['transform']['voxel_size']}")

        raw = g["leaf_half_bytes"]
        words = array("H")
        words.frombytes(raw)
        if sys.byteorder != "little":
            words.byteswap()
        n = len(words)
        nonfinite = sum(1 for w in words if (w & 0x7C00) == 0x7C00)
        negative = sum(1 for w in words if w & 0x8000 and w & 0x7FFF)
        if nonfinite or negative:
            fail(f"{base}: {nonfinite} non-finite and {negative} negative half values")
        neg_zero = words.count(0x8000)
        zeros = words.count(0) + neg_zero
        mx = max(words)  # non-negative halves order like their bit patterns
        positive = [w for w in words if w]
        mn_pos = min(positive) if positive else 0
        distinct = len(set(words))
        if distinct < 2:
            fail(f"{base}: constant density sample")
        # inactive voxels holding a nonzero value (expected 0 for EmberGen exports)
        inactive_nonzero = 0
        masks = g["leaf_masks"]
        for li, mask in enumerate(masks):
            mv = int.from_bytes(mask, "little")
            if mv == (1 << 512) - 1:
                continue
            seg = words[li * 512:(li + 1) * 512]
            for j in range(512):
                if not (mv >> j) & 1 and seg[j] & 0x7FFF:
                    inactive_nonzero += 1

        out = SAMPLES / f"ground_explosion_{frame:04d}.f16le.bin"
        tmp = out.with_suffix(".part")
        tmp.write_bytes(raw)
        tmp.replace(out)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(DATA)),
            "numeric_kind": "float",
            "bit_width": 16,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": n,
            "min": half_to_float(min(words) if not zeros else 0),
            "max": half_to_float(mx),
            "source_member": m["name"],
            "frame": frame,
            "timestep": meta.get("timestep"),
            "simulation_time": meta.get("simulation_time"),
            "leaf_count": g["n_leaves"],
            "active_voxels": g["active_voxels"],
            "active_tile_count": g["active_tile_count"],
            "active_tile_voxels": g["active_tile_voxels"],
        }
        rows.append(row)
        stats.append({
            "frame": frame, "member": m["name"], "crc32": f"{m['crc32']:08x}",
            "vdb_bytes": len(data), "grids": [x["name"] for x in hdr["grids"]],
            "embergen_version": meta.get("embergen_version"), "timestep": meta.get("timestep"),
            "simulation_time": meta.get("simulation_time"),
            "original_texture_resolution": meta.get("original_texture_resolution"),
            "leaf_count": g["n_leaves"], "internal_nodes": g["internal_nodes"],
            "active_voxels": g["active_voxels"], "active_bbox": bb,
            "active_tiles_8cube_not_emitted": g["active_tile_count"],
            "active_tile_voxels_not_emitted": g["active_tile_voxels"],
            "active_tile_value_range": [min(tile_vals), max(tile_vals)] if tile_vals else None,
            "values": n, "zero_values": zeros, "negative_zero_values": neg_zero,
            "inactive_nonzero_values": inactive_nonzero, "distinct_half_values": distinct,
            "min_positive": half_to_float(mn_pos), "max": half_to_float(mx),
        })
        print(f"frame={frame:04d} leaves={g['n_leaves']} values={n} active={g['active_voxels']} "
              f"zeros={zeros} distinct={distinct} max={half_to_float(mx):.5g} inactive_nonzero={inactive_nonzero} "
              f"active_tiles={g['active_tile_count']}")

    with INDEX.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    vals = sorted(r["value_count"] for r in rows)
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
               "total_size_bytes": total, "total_values": sum(vals),
               "median_values": vals[len(vals) // 2], "frames": stats}
    (FILTERED / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(f"build_summary samples={len(rows)} total_size_bytes={total} total_values={sum(vals)} "
          f"median_values={vals[len(vals) // 2]}")


if __name__ == "__main__":
    main()
