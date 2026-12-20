#!/usr/bin/env python3
"""Parse every pinned chapter MP3 and emit its per-granule global_gain as raw uint8."""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mp3_side_info as m  # noqa: E402

DATASET_ID = "internetarchive_librivox_mp3_granule_global_gain_u8"
SERIES_ID = "mp3_granule_global_gain_u8"
EXPECTED_PROFILE = ("Info", "LAME3.99r", 0, 1, 11000, 20, 64, 66, 64)
MIN_FRAMES = 1000


def sample_name(ident: str, fn: str) -> str:
    return f"{ident}__{fn[:-len('.mp3')]}.u8"


def process(args: tuple) -> dict:
    row, files_dir, out_dir = args
    ident, fn, size, md5 = row[0], row[1], int(row[2]), row[3]
    xing_frames, xing_bytes = int(row[7]), int(row[8])
    data = (Path(files_dir) / ident / fn).read_bytes()
    if len(data) != size:
        raise SystemExit(f"{ident}/{fn}: size {len(data)} != pinned {size}")
    if hashlib.md5(data).hexdigest() != md5:
        raise SystemExit(f"{ident}/{fn}: md5 mismatch")
    try:
        res = m.parse_file(data)
    except m.Mp3FormatError as exc:
        raise SystemExit(f"{ident}/{fn}: {exc}") from exc
    lame = res["lame"]
    if m.lame_profile_key(lame) != EXPECTED_PROFILE:
        raise SystemExit(f"{ident}/{fn}: LAME profile {m.lame_profile_key(lame)}")
    gains = res["gains"]
    if lame["xing_frames"] != len(gains) or lame["xing_frames"] != xing_frames:
        raise SystemExit(f"{ident}/{fn}: audio frames {len(gains)} != Info frame count {lame['xing_frames']}")
    if lame["xing_bytes"] != res["audio_end"] - res["audio_start"] or lame["xing_bytes"] != xing_bytes:
        raise SystemExit(f"{ident}/{fn}: audio bytes {res['audio_end'] - res['audio_start']} != Info byte count")
    if res["crc_frames"]:
        raise SystemExit(f"{ident}/{fn}: {res['crc_frames']} CRC-protected frames (profile expects none)")
    if len(gains) < MIN_FRAMES:
        raise SystemExit(f"{ident}/{fn}: only {len(gains)} granules")
    if len(set(gains)) < 8:
        raise SystemExit(f"{ident}/{fn}: degenerate global_gain stream")
    name = sample_name(ident, fn)
    (Path(out_dir) / name).write_bytes(gains)
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": len(gains),
        "value_count": len(gains),
        "min": min(gains),
        "max": max(gains),
        "distinct_values": len(set(gains)),
        "sha256": hashlib.sha256(gains).hexdigest(),
        "source_identifier": ident,
        "source_file": fn,
        "source_md5": md5,
        "addeddate": row[4],
        "language": row[5],
        "licenseurl": row[6],
        "lame_encoder": lame["encoder"],
        "encoder_delay": lame["encoder_delay"],
        "encoder_padding": lame["encoder_padding"],
        "id3v2_tags": len(res["id3v2_tags"]),
        "trailing_tags": res["trailing_tags"],
        "duration_seconds": round(len(gains) * m.SAMPLES_PER_FRAME / m.SAMPLE_RATE, 3),
    }


def main() -> int:
    sources, files_dir, samples_root, index_path, stats_path, jobs = sys.argv[1:7]
    rows = [line.split("\t") for line in Path(sources).read_text().splitlines()[1:] if line]
    out_dir = Path(samples_root) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u8"):
        old.unlink()
    with concurrent.futures.ProcessPoolExecutor(int(jobs)) as pool:
        results = list(pool.map(process, [(r, files_dir, str(out_dir)) for r in rows], chunksize=2))
    results.sort(key=lambda r: r["sample_path"])
    Path(index_path).parent.mkdir(parents=True, exist_ok=True)
    with open(index_path, "w", encoding="utf-8") as fh:
        for r in results:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = [r["value_count"] for r in results]
    agg = hashlib.sha256()
    for r in results:
        agg.update(r["sha256"].encode())
    stats = {
        "sample_count": len(results),
        "total_values": sum(sizes),
        "total_size_bytes": sum(sizes),
        "median_values": statistics.median(sizes),
        "min_values": min(sizes),
        "max_values": max(sizes),
        "global_min": min(r["min"] for r in results),
        "global_max": max(r["max"] for r in results),
        "aggregate_sha256": agg.hexdigest(),
        "source_bytes": sum(int(r[2]) for r in rows),
    }
    Path(stats_path).parent.mkdir(parents=True, exist_ok=True)
    Path(stats_path).write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps(stats))
    return 0


if __name__ == "__main__":
    sys.exit(main())
