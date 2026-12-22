#!/usr/bin/env python3
"""Independently re-derive every sample and check index + manifest (verify path).

usage: verify_samples.py RECIPE_DIR DATA_ROOT
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tomllib
from collections import Counter
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import verify_parse  # noqa: E402

DATASET_ID = "ia_open_wtc_ishizaka_lame_vbr_mp3_scalefactors_u8"
SERIES_ID = "mp3_long_block_scalefactors_u8"
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    sys.exit(f"FATAL: {msg}")


def main() -> None:
    recipe, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    rows = [l.split("\t") for l in (recipe / "sources.tsv").read_text().splitlines()[1:]]
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    if len(index) != len(rows) or len(rows) != 48:
        fail(f"index has {len(index)} rows, sources {len(rows)}, expected 48")
    by_path = {}
    for row in index:
        for k in REQUIRED:
            if k not in row:
                fail(f"index row lacks {k}: {row}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"index row has wrong typing: {row}")
        by_path[row["sample_path"]] = row
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*"))
    if on_disk != sorted(f"track_{r[0]}.bin" for r in rows):
        fail(f"sample directory content mismatch ({len(on_disk)} files)")
    hist = Counter()
    total = 0
    sizes = []
    for r in rows:
        track, size, md5 = r[0], int(r[2]), r[3]
        src = data_root / "downloads" / DATASET_ID / "files" / f"{track}.mp3"
        data = src.read_bytes()
        if len(data) != size or hashlib.md5(data).hexdigest() != md5:
            fail(f"track {track} source does not match pinned size/md5")
        expected, st = verify_parse.reextract(data)
        if st["encoder"] != "LAME3.99r":
            fail(f"track {track} encoder {st['encoder']}")
        if st["frames"] != st["xing_frames"] or st["stream_bytes"] != st["xing_bytes"]:
            fail(f"track {track}: frame/byte count disagrees with the Xing tag: {st}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/track_{track}.bin"
        got = (data_root / rel).read_bytes()
        if got != expected:
            fail(f"track {track}: sample bytes differ from the independent re-extraction")
        row = by_path.get(rel)
        if row is None:
            fail(f"index lacks {rel}")
        if row["sample_size_bytes"] != len(got) or row["value_count"] != len(got) \
                or row["min"] != min(got) or row["max"] != max(got):
            fail(f"index row for {rel} disagrees with the sample")
        if row.get("dropped_short_granule_channels", -1) + row.get("dropped_mixed_granule_channels", -1) \
                != st["dropped_short_or_mixed"] \
                or row.get("dropped_scalefac_scale_granule_channels", -1) != st["dropped_scalefac_scale"]:
            fail(f"index drop counts for {rel} disagree with the independent parser")
        n = len(got)
        if n < 1000 or n % 21:
            fail(f"track {track}: value count {n} not a multiple of 21 or below 1,000")
        for b in range(21):
            lim = 15 if b <= 10 else 7
            if max(got[b::21]) > lim:
                fail(f"track {track}: band {b} exceeds slen limit {lim}")
        c = Counter(got)
        if len(c) < 6:
            fail(f"track {track}: only {len(c)} distinct values (degenerate)")
        if c.most_common(1)[0][1] >= 0.9 * n:
            fail(f"track {track}: one value fills >= 90% of the sample")
        hist.update(c)
        total += n
        sizes.append(n)
        print(f"track={track} values={n} frames={st['frames']} skipped={st['skipped_frames']} "
              f"dropped_short_or_mixed={st['dropped_short_or_mixed']} "
              f"dropped_scalefac_scale={st['dropped_scalefac_scale']} ok")
    if hist.most_common(1)[0][1] >= 0.8 * total:
        fail("one value fills >= 80% of the series")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly one series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    sizes.sort()
    print(f"histogram {dict(sorted(hist.items()))}")
    print(f"verify=ok samples={len(rows)} values={total} median={sizes[len(sizes) // 2]}")


if __name__ == "__main__":
    main()
