#!/usr/bin/env python3
"""Independent verifier for dandi_001337_zebrafish_hindbrain_2p_photon_counts_u8.

Re-derives every sample from the fetched byte spans and the pinned chunk
addresses in chunks.tsv without the build code path: it cuts each time-row-0
chunk out of its span, inflates it with plain zlib.decompress (requiring
exactly chunk_t*tile*tile bytes), reassembles frames 0..chunk_t-1 tile row by
tile row (a different loop from build's strided copy), and then requires:

  * the sample file to be byte-identical to the re-derived frames, and its
    SHA-256, size, value count, histogram-derived stats and metadata to match
    the index row;
  * the drop rule (>= 1% nonzero and >= 5 distinct values) to give the same
    kept/dropped split as the index;
  * the sample directory to hold exactly the indexed files, and the manifest's
    sample_count / total_size_bytes to equal the realized output;
  * at least 5 kept files, all 13 fish represented, no two samples identical,
    no constant sample (constant or degenerate series are rejected).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "dandi_001337_zebrafish_hindbrain_2p_photon_counts_u8"
SERIES_ID = "zebrafish_hindbrain_2p_photon_counts_u8"
RATE_HZ = 2.3866348448687353
SESSION_FRAMES = 2576
MIN_NONZERO_PER_MILLE = 10
MIN_DISTINCT = 5
EXPECTED_FISH = 13
SPAN_RE = re.compile(r"^span_(\d{12})_(\d{12})\.bin$")


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def tsv(path: Path) -> list[dict[str, str]]:
    lines = [line for line in path.read_text().splitlines() if line.strip()]
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:]]


def rederive(span_dir: Path, pinned: list[dict[str, str]], chunk_t: int, side: int, tile: int) -> bytes:
    spans = []
    for path in sorted(span_dir.glob("span_*.bin")):
        match = SPAN_RE.match(path.name)
        if not match:
            fail(f"unexpected file {path}")
        start, end = int(match.group(1)), int(match.group(2))
        data = path.read_bytes()
        if len(data) != end - start + 1:
            fail(f"{path} has {len(data)} bytes, name says {end - start + 1}")
        spans.append((start, end, data))
    if len(pinned) != (side // tile) ** 2:
        fail(f"{len(pinned)} pinned time-row-0 chunks, expected {(side // tile) ** 2}")
    frame = side * side
    out = bytearray(chunk_t * frame)
    seen = set()
    for p in pinned:
        t0, y0, x0 = int(p["t0"]), int(p["y0"]), int(p["x0"])
        address, stored = int(p["address"]), int(p["stored_bytes"])
        if t0 != 0 or y0 % tile or x0 % tile or not (0 <= y0 < side and 0 <= x0 < side) or (y0, x0) in seen:
            fail(f"bad or duplicate tile origin {(t0, y0, x0)}")
        seen.add((y0, x0))
        hits = [d[address - s : address - s + stored] for s, e, d in spans if s <= address and address + stored - 1 <= e]
        if len(hits) != 1:
            fail(f"chunk at {address} covered by {len(hits)} spans in {span_dir}")
        data = zlib.decompress(hits[0])
        if len(data) != chunk_t * tile * tile:
            fail(f"chunk at {address} inflated to {len(data)} bytes, expected {chunk_t * tile * tile}")
        for t in range(chunk_t):
            for i in range(tile):
                src = (t * tile + i) * tile
                dst = t * frame + (y0 + i) * side + x0
                out[dst : dst + tile] = data[src : src + tile]
    return bytes(out)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-root", required=True)
    parser.add_argument("--recipe-dir", required=True)
    parser.add_argument("--geometry", default="161,512,32", help="chunk_t,side,tile (self-test override)")
    parser.add_argument("--min-samples", type=int, default=5)
    parser.add_argument("--no-manifest", action="store_true", help="self-test: skip manifest totals and fish coverage")
    args = parser.parse_args()
    chunk_t, side, tile = (int(v) for v in args.geometry.split(","))
    data_root, recipe = Path(args.data_root), Path(args.recipe_dir)
    values = chunk_t * side * side
    files = tsv(recipe / "files.tsv")
    pins: dict[str, list[dict[str, str]]] = {}
    for row in tsv(recipe / "chunks.tsv"):
        pins.setdefault(row["asset_id"], []).append(row)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_asset = {r["asset_id"]: r for r in rows}
    if len(by_asset) != len(rows):
        fail("duplicate asset in index")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    downloads = data_root / "downloads" / DATASET_ID
    kept, dropped, digests, fish = 0, 0, set(), set()
    total_bytes = 0
    for s in files:
        aid = s["asset_id"]
        frames = rederive(downloads / "files" / aid / "spans", pins.get(aid, []), chunk_t, side, tile)
        hist = [frames.count(v) for v in range(256)]
        distinct = sum(1 for c in hist if c)
        keep = (values - hist[0]) * 1000 >= values * MIN_NONZERO_PER_MILLE and distinct >= MIN_DISTINCT
        row = by_asset.get(aid)
        if not keep:
            if row is not None:
                fail(f"{aid}: should have been dropped but is indexed")
            dropped += 1
            continue
        if row is None:
            fail(f"{aid}: kept file missing from index")
        name = f"{s['fish']}_Z{int(s['plane_z']):02d}_{aid[:8]}.u8"
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}":
            fail(f"{aid}: sample_path {row['sample_path']}")
        if (data_root / row["sample_path"]).read_bytes() != frames:
            fail(f"{aid}: sample bytes differ from the re-derived frames")
        digest = hashlib.sha256(frames).hexdigest()
        present = [v for v in range(256) if hist[v]]
        if len(present) < 2:
            fail(f"{aid}: constant sample")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": values, "value_count": values,
            "shape": [chunk_t, side, side], "axes": ["frame", "row", "col"], "fish": s["fish"],
            "plane_z": int(s["plane_z"]), "nwb_identifier": s["nwb_identifier"], "series_name": s["series_name"],
            "indicator": s["indicator"], "session_frames": int(s["frames"]), "frame_start": 0,
            "frame_stop": chunk_t, "rate_hz": RATE_HZ, "zero_count": hist[0], "distinct_values": distinct,
            "min": present[0], "max": present[-1], "sha256": digest,
        }
        for key, want in expect.items():
            if row.get(key) != want:
                fail(f"{aid}: index {key}={row.get(key)!r}, expected {want!r}")
        if digest in digests:
            fail(f"{aid}: duplicate sample content")
        digests.add(digest)
        fish.add(s["fish"])
        kept += 1
        total_bytes += values
    if kept != len(rows):
        fail(f"index has {len(rows)} rows, {kept} files kept")
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory does not match the index")
    if kept < args.min_samples:
        fail(f"only {kept} samples kept")
    if not args.no_manifest:
        if len(fish) != EXPECTED_FISH:
            fail(f"{len(fish)} fish represented, expected {EXPECTED_FISH}")
        if any(int(s["frames"]) != SESSION_FRAMES for s in files):
            fail("a pinned file is not a 2,576-frame recording")
        manifest = tomllib.loads((recipe / "manifest.toml").read_text())
        series = [x for x in manifest["series"] if x["id"] == SERIES_ID]
        if len(series) != 1:
            fail("manifest lacks the series")
        if series[0]["sample_count"] != kept or series[0]["total_size_bytes"] != total_bytes:
            fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
                 f"!= realized {kept}/{total_bytes}")
        if total_bytes > 1_000_000_000:
            fail("primary output exceeds 1,000,000,000 bytes")
    print(f"verify ok samples={kept} dropped={dropped} bytes={total_bytes} fish={len(fish)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
