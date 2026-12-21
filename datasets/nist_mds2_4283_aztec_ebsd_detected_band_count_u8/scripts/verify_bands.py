#!/usr/bin/env python3
"""Verify: independently re-derive every Bands sample from its local .h5oina.

Independent of build's assembly path: the pinned download sha256 is
re-hashed; the Bands chunk index is walked and every chunk is inflated here
with zlib directly (deflate-only or deflate+shuffle on 1-byte elements, where
shuffle is the identity) and compared byte for byte against the sample at the
chunk's offset, with edge-chunk padding excluded.  Statistics, the value
domain (0 or 1..cap), the degenerate-content policy, the sample index, the
floors, the 1 GB cap and manifest sample_count/total_size_bytes are
re-checked.  Header X/Y Cells and the band cap are re-read from the file.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bands_common as C  # noqa: E402
import h5oina as H  # noqa: E402

REQUIRED_ROW_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                     "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def gather_check(buf, sample: bytes, xc: int, yc: int, label: str) -> int:
    """Compare every Bands chunk of the file with the sample; return chunk count."""
    reader = H.Reader(buf)
    if (H.read_scalar(reader, C.P_XCELLS), H.read_scalar(reader, C.P_YCELLS)) != (xc, yc):
        fail(f"{label}: header X/Y Cells differ from the expected {xc}x{yc}")
    ds = reader.dataset(C.P_BANDS)
    n = xc * yc
    if ds.kind != "uint" or ds.element_size != 1 or ds.shape != (n,):
        fail(f"{label}: Bands is {ds.kind}{8 * ds.element_size} shape {ds.shape}, expected uint8 ({n},)")
    if len(sample) != n:
        fail(f"{label}: sample has {len(sample)} bytes, expected {n}")
    if ds.layout_class != 2 or ds.chunk_shape is None or ds.btree_address is None:
        fail(f"{label}: Bands is not chunked")
    ids = [f for f, _fl, _v in ds.filters]
    if FILTERS_OK.get(tuple(ids)) is None:
        fail(f"{label}: unexpected filter pipeline {ids}")
    clen = ds.chunk_shape[0]
    entries = reader.chunk_entries(ds.btree_address, 2)
    offsets = sorted(o[0] for _s, _m, o, _a in entries)
    if offsets != list(range(0, n, clen)):
        fail(f"{label}: chunk offsets do not tile [0, {n}) in steps of {clen}")
    covered = 0
    for stored, mask, off, addr in entries:
        if mask:
            fail(f"{label}: chunk at {off[0]} has filter mask {mask:#x}")
        data = reader.read(addr, stored)
        if ids:
            dec = zlib.decompressobj()
            data = dec.decompress(data)
            if not dec.eof or dec.unused_data:
                fail(f"{label}: chunk at {off[0]} is not one complete deflate stream")
        if len(data) != clen:
            fail(f"{label}: chunk at {off[0]} inflates to {len(data)} bytes, expected {clen}")
        start = off[0]
        keep = min(clen, n - start)
        if data[:keep] != sample[start:start + keep]:
            diff = next(i for i in range(keep) if data[i] != sample[start + i])
            fail(f"{label}: sample differs from source at pixel {start + diff}")
        covered += keep
    if covered != n:
        fail(f"{label}: chunks cover {covered} of {n} pixels")
    return len(entries)


# Allowed filter pipelines: deflate only, or shuffle+deflate (identity on 1-byte elements), or none.
FILTERS_OK = {(1,): True, (2, 1): True, (): True}


def load_manifest_series(recipe_dir: Path) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None
    text = (recipe_dir / "manifest.toml").read_text()
    if tomllib is not None:
        man = tomllib.loads(text)
        series = [s for s in man["series"] if s["id"] == C.SERIES_ID]
        if len(series) != 1:
            fail("manifest lacks exactly one series entry for " + C.SERIES_ID)
        return series[0]
    m = re.search(r"sample_count\s*=\s*(\d+)\s*\ntotal_size_bytes\s*=\s*(\d+)", text)
    if not m:
        fail("cannot parse manifest sample_count/total_size_bytes")
    return {"sample_count": int(m.group(1)), "total_size_bytes": int(m.group(2))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    maps = {m["map_id"]: m for m in C.load_maps(recipe_dir)}
    idx = data_root / "index" / C.DATASET_ID / "samples.jsonl"
    if not idx.is_file():
        fail(f"missing sample index {idx}")
    rows = [json.loads(line) for line in idx.read_text().splitlines() if line.strip()]
    if sorted(r.get("map_id") for r in rows) != sorted(maps):
        fail("index map_ids differ from the 44 pinned maps")
    sample_dir = data_root / "samples" / C.DATASET_ID / C.SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*.bin"))
    if on_disk != sorted(f"{k}.bin" for k in maps):
        fail(f"sample directory holds {len(on_disk)} .bin files, expected exactly the {len(maps)} map samples")

    total = 0
    sizes = []
    fills = []
    caps = set()
    hist_all = [0] * 256
    for r in rows:
        for key in REQUIRED_ROW_KEYS:
            if key not in r:
                fail(f"index row lacks {key}: {r}")
        label = r["map_id"]
        m = maps[label]
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (C.DATASET_ID, C.SERIES_ID, "uint", 8, "little", 1):
            fail(f"{label}: index row type fields wrong")
        if r["sample_path"] != f"samples/{C.DATASET_ID}/{C.SERIES_ID}/{label}.bin":
            fail(f"{label}: unexpected sample_path {r['sample_path']}")
        n = m["x_cells"] * m["y_cells"]
        if r["value_count"] != n or r["sample_size_bytes"] != n or r["shape"] != [m["y_cells"], m["x_cells"]]:
            fail(f"{label}: index size/shape disagree with {m['x_cells']}x{m['y_cells']}")
        sample = (data_root / r["sample_path"]).read_bytes()
        if len(sample) != n:
            fail(f"{label}: sample file has {len(sample)} bytes, expected {n}")
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            fail(f"{label}: sample sha256 differs from index")

        src = data_root / "downloads" / C.DATASET_ID / m["remote_path"]
        h = hashlib.sha256()
        with open(src, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 22), b""):
                h.update(block)
        if h.hexdigest() != m["sha256"]:
            fail(f"{label}: download sha256 differs from the pinned RMM checksum")
        fh, mm = H.open_file(str(src))
        try:
            nch = gather_check(mm, sample, m["x_cells"], m["y_cells"], label)
            cap = H.read_scalar(H.Reader(mm), C.P_CAP)
        except H.H5Error as exc:
            fail(f"{label}: {exc}")
        finally:
            mm.close()
            fh.close()
        try:
            st = C.check_content(sample, cap, label)
        except C.MapError as exc:
            fail(str(exc))
        if r["band_cap"] != cap or (r["min"], r["max"]) != (st["min"], st["max"]) \
                or r["mode_value"] != st["mode_value"] or abs(r["mode_fraction"] - st["mode_fraction"]) > 1e-6 \
                or abs(r["zero_fraction"] - st["zero_fraction"]) > 1e-6:
            fail(f"{label}: index statistics differ from recomputation")
        nonzero_vals = [int(k) for k in st["histogram"] if k != "0"]
        if nonzero_vals and min(nonzero_vals) < 1:
            fail(f"{label}: impossible value")
        for k, v in st["histogram"].items():
            hist_all[int(k)] += v
        caps.add(cap)
        total += n
        sizes.append(n)
        if st["mode_fraction"] >= 0.8:
            fills.append(f"{label}({st['mode_value']}@{st['mode_fraction']:.3f})")
        print(f"ok {label:28s} chunks={nch} cap={cap} max={st['max']} distinct={st['distinct']} "
              f"zero={st['zero_fraction']:.4f} mode={st['mode_value']}@{st['mode_fraction']:.3f}")

    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if total < 10_000 or median < 1_000:
        fail(f"below floor: total={total} median={median}")
    if total > 1_000_000_000:
        fail(f"primary output {total} exceeds 1 GB")
    present = [v for v in range(256) if hist_all[v]]
    if len(present) < 5:
        fail(f"series uses only {len(present)} distinct values across all maps")
    series = load_manifest_series(recipe_dir)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(rows)}/{total}")
    print(f"series {C.SERIES_ID}: samples={len(rows)} bytes={total} median={median} band_caps={sorted(caps)}")
    print("overall histogram: " + " ".join(f"{v}:{hist_all[v]}" for v in present))
    print(f"fill warnings (one value >= 80%): {len(fills)}: {', '.join(fills) or '-'}")
    print("verify passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
