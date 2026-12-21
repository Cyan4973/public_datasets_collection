#!/usr/bin/env python3
"""Independent verification: re-extract every recording with verify_reader and compare bytes.

Re-applies the same policy as the build (files with < 1000 packets or where one
code covers >= 50% are excluded, 255 only as the floor-unused sentinel) without
importing the build reader, then checks index fields, manifest counts, floors
and degeneracy.
"""
from __future__ import annotations

import collections
import concurrent.futures
import hashlib
import json
import statistics
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_reader as vr  # noqa: E402

DATASET_ID = "wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8"
SERIES_ID = "vorbis_floor1_y0_u8"
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")
ALLOWED_LICENSES = {"CC BY-SA 2.5", "CC BY-SA 3.0", "CC BY-SA 4.0", "CC BY 3.0", "CC BY 4.0", "CC0", "Public domain"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def rederive(args):
    src, files_dir = args
    raw = (Path(files_dir) / f"{src['sha1']}.ogg").read_bytes()
    if hashlib.sha1(raw).hexdigest() != src["sha1"]:
        return src, None, "source sha1 mismatch"
    try:
        ch, rate, vendor, codes = vr.read_file(raw)
    except (vr.ReaderError, IndexError, KeyError, ValueError) as exc:
        return src, None, f"reader error: {exc}"
    if (ch, rate, vendor) != (1, 44100, src["vendor"]):
        return src, None, f"ident {ch} {rate} {vendor!r}"
    if any(v != 255 and v > 127 for v in set(codes)):
        return src, None, "code outside 0..127 that is not the 255 sentinel"
    return src, codes, ""


def main() -> int:
    recipe_dir, data_root, jobs = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    s = series[0]
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    hdr = lines[0].split("\t")
    sources = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l]
    for src in sources:
        if src["license_short_name"] not in ALLOWED_LICENSES:
            fail(f"{src['title']}: license {src['license_short_name']} not allowed")
    files_dir = data_root / "downloads" / DATASET_ID / "files"
    expected = {}
    excluded = []
    with concurrent.futures.ProcessPoolExecutor(jobs) as pool:
        for src, codes, err in pool.map(rederive, [(r, str(files_dir)) for r in sources], chunksize=1):
            if err:
                fail(f"{src['title']}: {err}")
            top = collections.Counter(codes).most_common(1)[0][1] / len(codes) if codes else 1.0
            if len(codes) < 1000 or top >= 0.5:
                excluded.append(src["title"])
                continue
            name = f"samples/{DATASET_ID}/{SERIES_ID}/{int(src['pageid']):09d}_{src['sha1'][:12]}.u8"
            expected[name] = (src, codes)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l]
    if {r["sample_path"] for r in rows} != set(expected) or len(rows) != len(expected):
        fail(f"index rows ({len(rows)}) do not match independently derived sample set ({len(expected)})")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != set(expected):
        fail("sample directory contents do not match the index")
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row lacks {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"index type fields wrong: {r['sample_path']}")
        src, codes = expected[r["sample_path"]]
        sample = (data_root / r["sample_path"]).read_bytes()
        if sample != codes:
            fail(f"{r['sample_path']}: bytes differ from independent re-extraction")
        if len(sample) != r["value_count"] or len(sample) != r["sample_size_bytes"]:
            fail(f"{r['sample_path']}: size fields wrong")
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            fail(f"{r['sample_path']}: sha256")
        if min(sample) != r["min"] or max(sample) != r["max"] or sample.count(255) != r["sentinel_count"]:
            fail(f"{r['sample_path']}: min/max/sentinel_count")
        if r["source_sha1"] != src["sha1"] or r["license_short_name"] != src["license_short_name"]:
            fail(f"{r['sample_path']}: provenance fields")
        counts = collections.Counter(sample)
        counts.pop(255, None)
        if len(counts) < 8:
            fail(f"{r['sample_path']}: only {len(counts)} distinct non-sentinel codes")
    sizes = [r["value_count"] for r in rows]
    total = sum(sizes)
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    if total < 10000 or statistics.median(sizes) < 1000:
        fail("acceptance floors not met")
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate sample payloads")
    print(json.dumps({"verify": "ok", "samples": len(rows), "excluded_short_or_dominant": len(excluded),
                      "total_values": total, "median_values": statistics.median(sizes),
                      "min_values": min(sizes), "max_values": max(sizes),
                      "sentinel_255_share": round(sum(r["sentinel_count"] for r in rows) / total, 4)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
