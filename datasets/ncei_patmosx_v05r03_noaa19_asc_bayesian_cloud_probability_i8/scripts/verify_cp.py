#!/usr/bin/env python3
"""Verify: independently re-derive every sample and check index, profile and manifest totals.

Independent of build_cp.py in the parts that matter:
* the variable is resolved through the creation-order link index (build uses the name index);
* chunks are re-inflated and the grid is assembled row by row from per-tile row
  slices (build pastes tile by tile), then byte-compared with the sample file;
* statistics are recomputed from the stored sample bytes, not from the decode;
* the same missing-value policy as build: fill -128 kept in place, fatal when a grid is
  more than 50 % fill, one code covers >= 80 %, fewer than 200 distinct codes, or the
  valid range is narrower than -120..120.
"""
from __future__ import annotations

import hashlib
import json
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import patmosx_cp as m  # noqa: E402

SERIES_ID = "cloud_probability_i8"


def assemble_rows(tiles: dict[tuple[int, int], bytes]) -> bytes:
    out = bytearray()
    for y in range(m.NY):
        r0 = (y // m.CHUNK) * m.CHUNK
        i = y - r0
        for c0 in m.COL_OFFSETS:
            w = min(m.CHUNK, m.NX - c0)
            tile = tiles[(r0, c0)]
            out += tile[i * m.CHUNK:i * m.CHUNK + w]
    return bytes(out)


def rederive(rdir: Path, row: dict) -> bytes:
    img = m.load_image(rdir, row["size"])
    h5 = m.CoveredH5(img)
    ds = m.check_metadata(h5, row, index="creation_order")
    entries = m.chunk_btree(img, ds["chunk_btree"], 4)
    m.check_chunk_entries(row["name"], entries, row["size"])
    tiles = {}
    for stored, mask, offs, addr in entries:
        img.require(addr, addr + stored, "chunk")
        raw = bytes(img.buf[addr:addr + stored])
        data = raw if mask & 0x2 else zlib.decompressobj().decompress(raw)
        if mask & ~0x3 or len(data) != m.CHUNK_BYTES:
            raise SystemExit(f"FATAL: {row['name']} chunk {offs} mask {mask} -> {len(data)} bytes")
        tiles[(offs[1], offs[2])] = data
    return assemble_rows(tiles)


def stats(blob: bytes) -> dict:
    counts = [0] * 256
    for code in range(256):
        counts[code] = blob.count(bytes((code,)))
    present = [c - 256 if c >= 128 else c for c in range(256) if counts[c]]
    present.sort()
    valid = [v for v in present if v != m.FILL]
    top = max(range(256), key=lambda c: counts[c])
    return {
        "counts": counts,
        "fill_count": counts[0x80],
        "distinct": len(present),
        "min": present[0],
        "max": present[-1],
        "valid_min": valid[0] if valid else None,
        "valid_max": valid[-1] if valid else None,
        "top_code": top - 256 if top >= 128 else top,
        "top_share": counts[top] / len(blob),
    }


def main() -> int:
    data_root = Path(sys.argv[1])
    sources = m.load_sources(Path(sys.argv[2]))
    manifest = tomllib.loads(Path(sys.argv[3]).read_text())
    dl = data_root / "downloads" / m.DATASET_ID
    index = data_root / "index" / m.DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index.read_text().splitlines() if line.strip()]
    if len(rows) != len(sources):
        raise SystemExit(f"FATAL: index has {len(rows)} rows, sources.tsv {len(sources)}")
    by_name = {r["source_file"]: r for r in rows}
    if set(by_name) != set(sources):
        raise SystemExit("FATAL: index source files differ from sources.tsv")
    sample_dir = data_root / "samples" / m.DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    expected_files = sorted(f"cloud_probability_{s['date']}.bin" for s in sources.values())
    if on_disk != expected_files:
        raise SystemExit("FATAL: sample files on disk differ from the expected set")
    hashes = set()
    total = 0
    grand = [0] * 256
    for name, src in sorted(sources.items(), key=lambda kv: kv[1]["date"]):
        rec = by_name[name]
        fixed = {
            "dataset_id": m.DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": m.GRID_BYTES,
            "value_count": m.GRID_BYTES, "date": src["date"], "fill_value": m.FILL,
            "sample_path": f"samples/{m.DATASET_ID}/{SERIES_ID}/cloud_probability_{src['date']}.bin",
        }
        for key, want in fixed.items():
            if rec.get(key) != want:
                raise SystemExit(f"FATAL: {name} index {key}={rec.get(key)!r}, expected {want!r}")
        blob = (data_root / rec["sample_path"]).read_bytes()
        if len(blob) != m.GRID_BYTES:
            raise SystemExit(f"FATAL: {name} sample has {len(blob)} bytes")
        if rederive(dl / f"{name}.ranges", src) != blob:
            raise SystemExit(f"FATAL: {name} sample differs from the independent re-derivation")
        digest = hashlib.sha256(blob).hexdigest()
        if digest != rec["sha256"] or digest in hashes:
            raise SystemExit(f"FATAL: {name} sha256 mismatch or duplicate sample")
        hashes.add(digest)
        st = stats(blob)
        for key in ("fill_count", "min", "max", "valid_min", "valid_max", "top_code"):
            if rec[key] != st[key]:
                raise SystemExit(f"FATAL: {name} index {key}={rec[key]} != recomputed {st[key]}")
        if rec["distinct_values"] != st["distinct"]:
            raise SystemExit(f"FATAL: {name} distinct mismatch")
        fill_fraction = st["fill_count"] / len(blob)
        if fill_fraction > m.MAX_FILL_FRACTION:
            raise SystemExit(f"FATAL: {name} fill fraction {fill_fraction:.3f}")
        if st["top_share"] >= m.MAX_TOP_SHARE:
            raise SystemExit(f"FATAL: {name} code {st['top_code']} covers {st['top_share']:.3f}")
        if st["distinct"] < m.MIN_DISTINCT or st["valid_min"] > -120 or st["valid_max"] < 120:
            raise SystemExit(f"FATAL: {name} degenerate value set")
        for c in range(256):
            grand[c] += st["counts"][c]
        total += len(blob)
        print(f"ok {src['date']} fill={fill_fraction:.4f} top={st['top_code']}:{st['top_share']:.4f}", flush=True)
    if max(grand) / total >= m.MAX_TOP_SHARE:
        raise SystemExit("FATAL: one code dominates the whole series")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("FATAL: manifest must declare exactly the one series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        raise SystemExit(f"FATAL: manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    if s["numeric_kind"] != "int" or s["bit_width"] != 8 or s["role"] != "primary":
        raise SystemExit("FATAL: manifest series type/role mismatch")
    top = max(range(256), key=lambda c: grand[c])
    print(f"verify ok samples={len(rows)} bytes={total} global_fill={grand[0x80] / total:.4f} "
          f"global_top={top - 256 if top >= 128 else top}:{grand[top] / total:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
