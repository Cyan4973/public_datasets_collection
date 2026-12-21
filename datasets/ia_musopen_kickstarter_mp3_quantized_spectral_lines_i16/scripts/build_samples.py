#!/usr/bin/env python3
"""Decode every pinned track and write channel-0 is[576] sequences as raw int16 LE.

usage: build_samples.py <sources.tsv> <files_dir> <samples_root> <index.jsonl> <stats.json> <jobs>
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from multiprocessing import Pool
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mp3l3  # noqa: E402

DATASET_ID = "ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16"
SERIES_ID = "mp3_quantized_spectral_lines_ch0_i16"
MIN_GRANULES = 1000


def slug(member: str) -> str:
    base = member.rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
    return re.sub(r"[^a-z0-9]+", "_", base).strip("_")[:72]


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{int(row['zip_index']):03d}_{slug(row['member'])}.bin"


def work(args: tuple) -> dict:
    row, files_dir, data_root = args
    path = Path(files_dir) / f"{int(row['zip_index']):03d}.mp3"
    data = path.read_bytes()
    if len(data) != int(row["size_bytes"]):
        raise SystemExit(f"{path}: size {len(data)} != pinned {row['size_bytes']}")
    try:
        res = mp3l3.decode_file(data, keep_channel=0)
    except mp3l3.Mp3FormatError as exc:
        raise SystemExit(f"FATAL {row['zip_index']} {row['member']}: {exc}")
    st = res["stats"]
    vals = res["values"]
    if st["audio_frames"] != int(row["info_frames"]):
        raise SystemExit(f"{row['member']}: {st['audio_frames']} audio frames != pinned Info count {row['info_frames']}")
    if len(vals) != st["audio_frames"] * 2 * 576 or st["audio_frames"] * 2 < MIN_GRANULES:
        raise SystemExit(f"{row['member']}: unexpected value count {len(vals)}")
    if sys.byteorder != "little":
        vals.byteswap()
    rel = sample_rel(row)
    out = Path(data_root) / rel
    tmp = out.with_suffix(".bin.part")
    tmp.write_bytes(vals.tobytes())
    tmp.rename(out)
    st.pop("lame", None)
    return {"row": row, "rel": rel, "stats": st, "min": min(vals), "max": max(vals), "bytes": len(vals) * 2}


def main(argv: list[str]) -> int:
    sources, files_dir, samples_root, index_path, stats_path, jobs = argv[1:7]
    lines = Path(sources).read_text().splitlines()
    hdr = lines[0].split("\t")
    rows = [dict(zip(hdr, l.split("\t"))) for l in lines[1:]]
    data_root = Path(samples_root).parent.parent
    series_dir = Path(samples_root) / SERIES_ID
    if Path(samples_root).exists():
        shutil.rmtree(samples_root)
    series_dir.mkdir(parents=True)
    Path(index_path).parent.mkdir(parents=True, exist_ok=True)
    Path(stats_path).parent.mkdir(parents=True, exist_ok=True)
    with Pool(int(jobs)) as pool:
        results = pool.map(work, [(r, files_dir, str(data_root)) for r in rows], chunksize=1)
    results.sort(key=lambda r: int(r["row"]["zip_index"]))
    tot = {"samples": 0, "values": 0, "bytes": 0, "zeros": 0, "over127": 0, "max_abs": 0, "audio_frames": 0,
           "ms_frames": 0, "block_type": [0, 0, 0, 0], "mixed_blocks": 0, "granule_channels_checked": 0,
           "part2_bits": 0, "huffman_bits": 0, "ancillary_bits": 0, "discarded_quads": 0}
    with open(index_path, "w") as f:
        for r in results:
            st, row = r["stats"], r["row"]
            f.write(json.dumps({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": r["rel"],
                "numeric_kind": "int", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": r["bytes"], "value_count": st["count"],
                "zip_index": int(row["zip_index"]), "source_member": row["member"],
                "audio_frames": st["audio_frames"], "granules": st["audio_frames"] * 2,
                "min": r["min"], "max": r["max"],
                "zero_fraction": round(st["zeros"] / st["count"], 6),
                "abs_over_127_fraction": round(st["over127"] / st["count"], 6),
                "ms_frame_fraction": round(st["ms_frames"] / st["audio_frames"], 6),
                "short_block_granules": st["block_type"][2],
            }) + "\n")
            tot["samples"] += 1
            tot["values"] += st["count"]
            tot["bytes"] += r["bytes"]
            for k in ("zeros", "over127", "audio_frames", "ms_frames", "mixed_blocks", "granule_channels_checked",
                      "part2_bits", "huffman_bits", "ancillary_bits", "discarded_quads"):
                tot[k] += st[k]
            tot["max_abs"] = max(tot["max_abs"], st["max_abs"])
            for i in range(4):
                tot["block_type"][i] += st["block_type"][i]
    g = sum(tot["block_type"])
    tot["zero_fraction"] = tot["zeros"] / tot["values"]
    tot["abs_over_127_fraction"] = tot["over127"] / tot["values"]
    tot["ms_frame_fraction"] = tot["ms_frames"] / tot["audio_frames"]
    tot["block_type_share"] = [b / g for b in tot["block_type"]]
    Path(stats_path).write_text(json.dumps({"totals": tot, "files": [
        {"zip_index": r["row"]["zip_index"], "member": r["row"]["member"], **r["stats"]} for r in results]}, indent=1))
    print(json.dumps(tot))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
