#!/usr/bin/env python3
"""Build darus_spring_flow_fw_left_f16 from local files only.

For every row of sources.tsv: check the downloaded .flo5 member against its
sidecar and the pinned size/CRC-32, decode the HDF5 dataset ``flow``
(float16[2160, 3840, 2]) and write its binary16 words unchanged, in C order
(row, column, component u/v interleaved as stored), little-endian, as one
sample per frame.  Writes the sample index and filtered/<id>/build_stats.json.

Missing-value policy (shared with verify.py through policy()): nothing is
filtered, rounded, clipped or imputed.  NaN and Inf words are kept with their
stored bit patterns and counted; min/max are taken over finite stored
binary16 values only.  Fatal (build fails): a member that does not match its
sidecar or pins, or does not decode to float16[2160, 3840, 2]; more than 5%
non-finite values; any finite |value| > 8192 px (not a plausible displacement
at 3840 px width, would indicate a decode error).  Dropped and recorded
(degenerate content): one 16-bit word covering more than 90% of the frame,
or fewer than 256 distinct words.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flowstats  # noqa: E402
import spring_h5  # noqa: E402

DATASET_ID = "darus_spring_flow_fw_left_f16"
SERIES_ID = "flow_fw_left_f16"
SHAPE = (2160, 3840, 2)
VALUES = SHAPE[0] * SHAPE[1] * SHAPE[2]
EXPECTED_ROWS = 25
MAX_NONFINITE_FRACTION = 0.05
MAX_ABS = 8192.0
MAX_TOP_WORD_FRACTION = 0.9
MIN_DISTINCT_WORDS = 256
DOMINANT_FLAG_FRACTION = 0.5


def member_base(row: dict) -> str:
    return f"{row['scene_id']}.flow_FW_left_{row['frame_id']}"


def sample_name(row: dict) -> str:
    return f"scene_{row['scene_id']}_frame_{row['frame_id']}.f16"


def policy(st: dict) -> tuple[list[str], list[str]]:
    """Return (fatal errors, drop reasons) for one frame's statistics."""
    errors, drops = [], []
    nonfinite = (st["nan_value_count"] + st["inf_value_count"]) / VALUES
    if nonfinite > MAX_NONFINITE_FRACTION:
        errors.append(f"non-finite fraction {nonfinite:.6f} > {MAX_NONFINITE_FRACTION}")
    if st["min"] is None or max(abs(st["min"]), abs(st["max"])) > MAX_ABS:
        errors.append(f"finite range {st['min']}..{st['max']} outside +-{MAX_ABS}")
    if st["top_word_fraction"] > MAX_TOP_WORD_FRACTION:
        drops.append(f"word {st['top_word']} covers {st['top_word_fraction']} of the frame")
    if st["distinct_word_count"] < MIN_DISTINCT_WORDS:
        drops.append(f"only {st['distinct_word_count']} distinct words")
    return errors, drops


def load_rows(recipe_dir: Path) -> list[dict]:
    with open(recipe_dir / "sources.tsv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if len(rows) != EXPECTED_ROWS:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_ROWS}")
    return rows


def load_member(member_dir: Path, row: dict) -> tuple[bytes, dict]:
    base = member_base(row)
    path = member_dir / f"{base}.flo5"
    meta = json.loads((member_dir / f"{base}.json").read_text())
    data = path.read_bytes()
    if (meta["member_name"] != row["member_name"] or meta["member_size_bytes"] != len(data)
            or len(data) != int(row["uncompressed_size"])
            or meta["member_sha256"] != hashlib.sha256(data).hexdigest()
            or f"{zlib.crc32(data) & 0xFFFFFFFF:08x}" != row["crc32"] or meta["member_crc32"] != row["crc32"]):
        raise SystemExit(f"FATAL: {path} does not match its sidecar / sources.tsv pins")
    return data, meta


def decode(data: bytes, label: str) -> bytes:
    dec = spring_h5.decode_file(data, "flow")
    ds = dec.dataset
    if dec.root_links != ["flow"] or ds.shape != SHAPE or ds.typecode != "e" or len(dec.raw) != VALUES * 2:
        raise SystemExit(f"FATAL: {label}: links={dec.root_links} shape={ds.shape} type={ds.typecode}")
    return dec.raw


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-dir", default=".data")
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = args.repo_root / data_root
    member_dir = data_root / "downloads" / DATASET_ID / "members"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)

    rows = load_rows(args.recipe_dir)
    expected_names = {sample_name(r) for r in rows}
    for stale in out_dir.iterdir():
        if stale.name not in expected_names:
            stale.unlink()

    index_rows, flagged, errors, dropped = [], [], [], []
    for n, row in enumerate(rows, 1):
        base = member_base(row)
        data, meta = load_member(member_dir, row)
        raw = decode(data, base)
        st = flowstats.word_stats(raw)
        bad, drop = policy(st)
        out = out_dir / sample_name(row)
        if bad:
            errors.append(f"{base}: {'; '.join(bad)}")
            continue
        if drop:
            dropped.append({"sample": sample_name(row), "scene_id": row["scene_id"], "reasons": drop})
            print(f"DROP {base}: {'; '.join(drop)}")
            if out.exists():
                out.unlink()
            continue
        if st["top_word_fraction"] > DOMINANT_FLAG_FRACTION:
            flagged.append({"sample": sample_name(row), "top_word_fraction": st["top_word_fraction"]})
        tmp = out.with_suffix(".part")
        tmp.write_bytes(raw)
        tmp.replace(out)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 16,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": VALUES,
            "shape": list(SHAPE),
            "axes": ["image_row", "image_column", "flow_component_uv"],
            "scene_id": row["scene_id"],
            "frame_id": int(row["frame_id"]),
            "scene_frame_count": int(row["scene_frame_count"]),
            "member_name": row["member_name"],
            "member_sha256": meta["member_sha256"],
            "sample_sha256": hashlib.sha256(raw).hexdigest(),
            **st,
        })
        print(f"built {n}/{len(rows)} {base} nan={st['nan_value_count']} range={st['min']}..{st['max']} "
              f"distinct={st['distinct_word_count']} top={st['top_word_fraction']}")
    if errors:
        for e in errors:
            print(f"POLICY FAIL {e}", file=sys.stderr)
        raise SystemExit(f"FATAL: {len(errors)} frames violate the missing-value policy")

    index_path = index_dir / "samples.jsonl"
    with open(index_path.with_suffix(".part"), "w", encoding="utf-8") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    index_path.with_suffix(".part").replace(index_path)
    total_values = sum(r["value_count"] for r in index_rows)
    stats = {
        "samples": len(index_rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "total_values": total_values,
        "nan_value_count": sum(r["nan_value_count"] for r in index_rows),
        "nan_fraction": round(sum(r["nan_value_count"] for r in index_rows) / max(total_values, 1), 8),
        "inf_value_count": sum(r["inf_value_count"] for r in index_rows),
        "frames_with_nan": sum(1 for r in index_rows if r["nan_value_count"]),
        "min": min(r["min"] for r in index_rows),
        "max": max(r["max"] for r in index_rows),
        "max_top_word_fraction": max(r["top_word_fraction"] for r in index_rows),
        "min_distinct_word_count": min(r["distinct_word_count"] for r in index_rows),
        "dominant_value_flagged_over_0.5": flagged,
        "dropped_degenerate": dropped,
    }
    (filtered_dir / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("dominant_value_flagged_over_0.5", "dropped_degenerate")}, sort_keys=True))
    print(f"dropped degenerate frames: {len(dropped)}")
    print(f"dominant-value flags (top word > {DOMINANT_FLAG_FRACTION}): {len(flagged)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
