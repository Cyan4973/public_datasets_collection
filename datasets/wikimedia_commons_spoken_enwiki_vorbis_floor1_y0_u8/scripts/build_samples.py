#!/usr/bin/env python3
"""Build one raw uint8 sample per pinned Spoken Wikipedia recording.

Each sample is the per-audio-packet sequence of channel-0 floor1 Y[0] codes
(0..127, multiplier 2) with 255 where the packet's channel-0 floor is unused.
"""
from __future__ import annotations

import collections
import concurrent.futures
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import vorbis_floor1 as vf  # noqa: E402

DATASET_ID = "wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8"
SERIES_ID = "vorbis_floor1_y0_u8"
MIN_PACKETS = 1000
DOMINANT_SHARE_EXCLUDE = 0.5  # files where one code (e.g. the 255 sentinel) covers >= 50% are dropped


def sample_name(row: dict) -> str:
    return f"{int(row['pageid']):09d}_{row['sha1'][:12]}.u8"


def load_sources(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    hdr = lines[0].split("\t")
    return [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l]


def dominant_share(b: bytes) -> tuple[int, float]:
    v, n = collections.Counter(b).most_common(1)[0]
    return v, n / len(b)


def process(args):
    row, files_dir = args
    path = Path(files_dir) / f"{row['sha1']}.ogg"
    data = path.read_bytes()
    if len(data) != int(row["size_bytes"]) or hashlib.sha1(data).hexdigest() != row["sha1"]:
        return row, None, "size/sha1 mismatch with sources.tsv", None
    try:
        info, y0, st = vf.extract_y0(data)
    except vf.VorbisError as exc:
        return row, None, f"decode error: {exc}", None
    if info["channels"] != 1 or info["rate"] != 44100 or info["vendor"] != row["vendor"]:
        return row, None, f"ident/vendor mismatch {info['channels']} {info['rate']} {info['vendor']!r}", None
    if any(p != (p[0], 1, 2) for p in vf.channel0_floor_plan(info)) or {f for f in info["floors"]} != {(1, 2)}:
        return row, None, "floor configuration is not floor1 multiplier 2 throughout", None
    if not y0:
        return row, None, "no audio packets", None
    st["dominant_value"], st["dominant_share"] = dominant_share(y0)
    st["sentinel_count"] = y0.count(vf.SENTINEL_UNUSED)
    return row, y0, "", st


def main() -> int:
    sources, files_dir, samples_root, index_path, stats_path, jobs = sys.argv[1:7]
    rows = load_sources(Path(sources))
    out_dir = Path(samples_root) / SERIES_ID
    if Path(samples_root).exists():
        shutil.rmtree(samples_root)
    out_dir.mkdir(parents=True)
    Path(index_path).parent.mkdir(parents=True, exist_ok=True)
    Path(stats_path).parent.mkdir(parents=True, exist_ok=True)
    index, excluded, errors = [], [], []
    total = sentinel = nshort = nlong = 0
    with concurrent.futures.ProcessPoolExecutor(int(jobs)) as pool:
        for row, y0, err, st in pool.map(process, [(r, files_dir) for r in rows], chunksize=1):
            if err:
                errors.append(f"{row['title']}: {err}")
                continue
            if len(y0) < MIN_PACKETS or st["dominant_share"] >= DOMINANT_SHARE_EXCLUDE:
                excluded.append({"title": row["title"], "sha1": row["sha1"], "packets": len(y0),
                                 "dominant_value": st["dominant_value"],
                                 "dominant_share": round(st["dominant_share"], 4)})
                continue
            name = sample_name(row)
            (out_dir / name).write_bytes(y0)
            codes = [v for v in set(y0) if v != vf.SENTINEL_UNUSED]
            index.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(y0), "value_count": len(y0),
                "min": min(y0), "max": max(y0), "min_code": min(codes), "max_code": max(codes),
                "sentinel_value": vf.SENTINEL_UNUSED, "sentinel_count": st["sentinel_count"],
                "short_blocks": st["short_blocks"], "long_blocks": st["long_blocks"],
                "sha256": hashlib.sha256(y0).hexdigest(),
                "source_title": row["title"], "source_pageid": int(row["pageid"]), "source_sha1": row["sha1"],
                "source_url": row["url"], "license_short_name": row["license_short_name"],
                "vendor": row["vendor"], "bitrate_nominal": int(row["bitrate_nominal"]),
            })
            total += len(y0)
            sentinel += st["sentinel_count"]
            nshort += st["short_blocks"]
            nlong += st["long_blocks"]
    if errors:
        print("FATAL: %d files failed:\n  %s" % (len(errors), "\n  ".join(errors[:20])), file=sys.stderr)
        return 1
    with open(index_path, "w") as f:
        for r in index:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in index)
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sources": len(rows), "samples": len(index),
        "excluded_short_or_dominant": excluded, "total_values": total, "sentinel_255_values": sentinel,
        "short_block_packets": nshort, "long_block_packets": nlong,
        "median_values": sizes[len(sizes) // 2] if sizes else 0, "min_values": sizes[0] if sizes else 0,
        "max_values": sizes[-1] if sizes else 0,
    }
    Path(stats_path).write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded_short_or_dominant"} | {"excluded": len(excluded)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
