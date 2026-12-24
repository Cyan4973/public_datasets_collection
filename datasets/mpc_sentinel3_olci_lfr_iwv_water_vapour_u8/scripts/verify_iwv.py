#!/usr/bin/env python3
"""Independent verification of the Sentinel-3A OLCI LFR IWV uint8 samples.

Does not import iwv.py.  For every planned granule it re-reads the local
iwv.nc through h5lite's creation-order link index, re-checks the dataset
messages and the IWV attributes here (uint8, _FillValue 255, scale_factor
float32 bits 0x3e999999, add_offset 0, units, long_name), inflates every
chunk with a streaming zlib decompressor and compares each valid chunk row
with the corresponding run of the emitted sample (edge padding excluded).
Code statistics are recomputed from the sample file with collections.Counter
(the build uses bytes.count); the same per-slot content rule (rank 1, else
rank-2 backup) is re-applied, rejected candidates are re-decoded and must
really fail it, and the index rows, build summary and manifest totals are
compared.

Usage: verify_iwv.py --data-root DIR --manifest manifest.toml
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5File  # noqa: E402  (metadata walk only)

DATASET_ID = "mpc_sentinel3_olci_lfr_iwv_water_vapour_u8"
SERIES_ID = "olci_lfr_iwv_code_u8"
MIN_VALID_SHARE = 0.30
MAX_MODAL_SHARE = 0.70
MIN_DISTINCT = 20
MIN_KEPT = 22
MAX_TOTAL_BYTES = 1_000_000_000
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def open_iwv(path: Path):
    f = H5File(path.read_bytes())
    links = f.links(f.root_addr, index="creation_order")
    if "IWV" not in links:
        fail(f"{path.name}: IWV missing")
    g = f.attributes(f.root_addr)
    if g.get("processing_baseline") not in ("OL__L2L.003.00.01", "OL__L2L.003.00.02") \
            or g.get("source") != "IPF-OL-2 06.21" or g.get("institution") != "PS1" \
            or g.get("title") != "OLCI Level 2 LAND Product, Integrated Water Vapour Data Set":
        fail(f"{path.name}: baseline/processor/institution/title {g.get('processing_baseline')!r} "
             f"{g.get('source')!r} {g.get('institution')!r} {g.get('title')!r}")
    a = f.attributes(links["IWV"])
    if a.get("_FillValue") != [255] or a.get("add_offset") != [0.0] or a.get("units") != "kg.m-2" \
            or a.get("long_name") != "Integrated water vapour column above the current pixel":
        fail(f"{path.name}: IWV attributes {a!r}")
    sf = a.get("scale_factor")
    if not (isinstance(sf, list) and len(sf) == 1 and struct.pack("<f", sf[0]) == b"\x99\x99\x99\x3e"):
        fail(f"{path.name}: scale_factor {sf!r}")
    ds = f.dataset(links["IWV"])
    dt = ds["datatype"]
    if (dt[0] & 0x0F) != 0 or (dt[1] & 0x09) != 0 or struct.unpack_from("<I", dt, 4)[0] != 1:
        fail(f"{path.name}: IWV is not unsigned 8-bit")
    nrows, ncols = ds["shape"]
    if ncols != 4865 or nrows not in (4090, 4091):
        fail(f"{path.name}: shape {ds['shape']}")
    if ds["layout_class"] != 2 or ds["chunk_dims"][2] != 1:
        fail(f"{path.name}: layout {ds['layout_class']} chunk dims {ds['chunk_dims']}")
    flt = [(fid, vals) for fid, _fl, vals in ds["filters"]]
    if [fid for fid, _ in flt] != [2, 1] or (flt[0][1] and flt[0][1][0] != 1):
        fail(f"{path.name}: filters {ds['filters']}")
    return f, ds, g


def iter_chunks(path: Path):
    """Yield (shape, chunk_dims, r0, c0, inflated) for every IWV chunk."""
    f, ds, _g = open_iwv(path)
    nrows, ncols = ds["shape"]
    crow, ccol, _es = ds["chunk_dims"]
    leaves, _ = f.chunk_index(ds["chunk_btree"], 3)
    placed = set()
    for stored, mask, key, addr in leaves:
        if mask:
            fail(f"{path.name}: chunk {key} has filter mask {mask}")
        r0, c0, e0 = key
        if e0 or r0 % crow or c0 % ccol or r0 >= nrows or c0 >= ncols or (r0, c0) in placed:
            fail(f"{path.name}: bad chunk key {key}")
        d = zlib.decompressobj()
        inflated = d.decompress(f.raw[addr:addr + stored]) + d.flush()
        if not d.eof or len(inflated) != crow * ccol:
            fail(f"{path.name}: chunk {key} inflated to {len(inflated)} bytes")
        placed.add((r0, c0))
        yield (nrows, ncols), (crow, ccol), r0, c0, inflated
    want = {(r, c) for r in range(0, nrows, crow) for c in range(0, ncols, ccol)}
    if placed != want:
        fail(f"{path.name}: {len(want - placed)} chunks missing")


def check_sample_against_source(path: Path, sample: bytes) -> tuple[int, int]:
    shape = None
    for shape, (crow, ccol), r0, c0, inflated in iter_chunks(path):
        nrows, ncols = shape
        if len(sample) != nrows * ncols:
            fail(f"{path.name}: sample has {len(sample)} bytes, expected {nrows * ncols}")
        width = min(ccol, ncols - c0)
        for r in range(min(crow, nrows - r0)):
            base = (r0 + r) * ncols + c0
            if sample[base:base + width] != inflated[r * ccol:r * ccol + width]:
                fail(f"{path.name}: chunk {(r0, c0)} row {r} differs from the sample")
    return shape


def decode_codes(path: Path) -> bytes:
    grid = None
    for (nrows, ncols), (crow, ccol), r0, c0, inflated in iter_chunks(path):
        if grid is None:
            grid = bytearray(nrows * ncols)
        width = min(ccol, ncols - c0)
        for r in range(min(crow, nrows - r0)):
            base = (r0 + r) * ncols + c0
            grid[base:base + width] = inflated[r * ccol:r * ccol + width]
    return bytes(grid)


def stats(raw: bytes) -> dict:
    counts = collections.Counter(raw)
    n = len(raw)
    fill = counts.get(255, 0)
    valid = sorted(v for v in counts if v != 255)
    top = max(counts.values())
    modal = min(v for v, c in counts.items() if c == top)
    return {"value_count": n, "fill_count": fill, "valid_count": n - fill, "valid_share": (n - fill) / n,
            "distinct_valid_codes": len(valid), "modal_code": modal, "modal_count": top, "modal_share": top / n,
            "min_valid_code": valid[0] if valid else None, "max_valid_code": valid[-1] if valid else None,
            "valid_code_sum": sum(v * c for v, c in counts.items() if v != 255),
            "zero_code_count": counts.get(0, 0)}


def passes(st: dict) -> bool:
    return (st["valid_share"] >= MIN_VALID_SHARE and st["modal_share"] <= MAX_MODAL_SHARE
            and st["distinct_valid_codes"] >= MIN_DISTINCT)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    downloads = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    with open(downloads / "download_plan.tsv", encoding="utf-8") as fh:
        plan = list(csv.DictReader(fh, delimiter="\t"))
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_item = {r["item_id"]: r for r in rows}
    if len(by_item) != len(rows):
        fail("duplicate item_id in index")
    summary = json.loads((root / "filtered" / DATASET_ID / "build_summary.json").read_text())

    slots: dict[tuple, list[dict]] = {}
    for prow in plan:
        slots.setdefault((prow["month"], prow["sector"]), []).append(prow)
    kept, rejected, total_bytes, total_values, total_fill = [], [], 0, 0, 0
    for (month, sector), cands in slots.items():
        cands.sort(key=lambda r: int(r["rank"]))
        chosen = None
        for prow in cands:
            item = prow["item_id"]
            src = downloads / "nc" / f"{item}.nc"
            sample = sample_dir / f"{item}.bin"
            if item in by_item:
                data = sample.read_bytes()
                nrows, ncols = check_sample_against_source(src, data)
                st = stats(data)
                if not passes(st):
                    fail(f"{item}: kept sample violates the content rule {st}")
                chosen = (prow, data, st, nrows, ncols)
                break
            if sample.exists():
                fail(f"{item}: sample file without index row")
            st = stats(decode_codes(src))
            if passes(st):
                fail(f"{item}: rank {prow['rank']} candidate satisfies the content rule but was not kept")
            rejected.append(item)
            print(f"rejected month={month} sector={sector} rank={prow['rank']} item={item} "
                  f"valid={st['valid_share']:.4f} modal={st['modal_share']:.4f} distinct={st['distinct_valid_codes']}")
        if chosen is None:
            if f"{month}/{sector}" not in summary["empty_slots"]:
                fail(f"slot {month}/{sector} has no sample but is not listed as empty")
            continue
        prow, data, st, nrows, ncols = chosen
        rec = by_item[prow["item_id"]]
        for key in REQUIRED_KEYS:
            if key not in rec:
                fail(f"{prow['item_id']}: index row lacks {key}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                  "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": nrows * ncols,
                  "value_count": nrows * ncols, "shape": [nrows, ncols], "month": month, "sector": sector,
                  "plan_rank": int(prow["rank"]), "fill_value": 255}
        for key, value in expect.items():
            if rec.get(key) != value:
                fail(f"{prow['item_id']}: index {key}={rec.get(key)!r} expected {value!r}")
        for key, value in st.items():
            if rec.get(key) != value:
                fail(f"{prow['item_id']}: index {key}={rec.get(key)!r} recomputed {value!r}")
        if (root / rec["sample_path"]).resolve() != (sample_dir / f"{prow['item_id']}.bin").resolve():
            fail(f"{prow['item_id']}: sample_path {rec['sample_path']}")
        if hashlib.sha256(data).hexdigest() != rec["sha256"]:
            fail(f"{prow['item_id']}: sha256 mismatch")
        kept.append(prow["item_id"])
        total_bytes += len(data)
        total_values += nrows * ncols
        total_fill += st["fill_count"]
        print(f"ok month={month} sector={sector} rank={prow['rank']} item={prow['item_id']} {nrows}x{ncols} "
              f"valid={st['valid_share']:.4f} distinct={st['distinct_valid_codes']} "
              f"modal={st['modal_code']}@{st['modal_share']:.4f} range={st['min_valid_code']}..{st['max_valid_code']}")
    if [r["item_id"] for r in rows] != kept:
        fail("index rows are not exactly the kept granules in plan order")
    extra = {p.stem for p in sample_dir.glob("*.bin")} - set(kept)
    if extra:
        fail(f"unexpected sample files {sorted(extra)}")
    if sorted(e["item_id"] for e in summary["rejected"]) != sorted(rejected):
        fail(f"build rejected {[e['item_id'] for e in summary['rejected']]} but verify rejected {rejected}")
    if len(kept) < MIN_KEPT:
        fail(f"only {len(kept)} kept granules")
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate sample content")
    if total_bytes > MAX_TOTAL_BYTES:
        fail(f"primary bytes {total_bytes} exceed {MAX_TOTAL_BYTES}")
    if summary["total_size_bytes"] != total_bytes or summary["total_values"] != total_values \
            or summary["total_fill"] != total_fill or summary["samples"] != len(kept):
        fail("build summary totals disagree with the samples")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(kept) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(kept)}/{total_bytes}")
    if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("uint", 8, "little", "primary"):
        fail("manifest series type fields")
    print(f"verify ok samples={len(kept)} rejected={len(rejected)} bytes={total_bytes} values={total_values} "
          f"fill_share={total_fill / max(total_values, 1):.4f}")


if __name__ == "__main__":
    main()
