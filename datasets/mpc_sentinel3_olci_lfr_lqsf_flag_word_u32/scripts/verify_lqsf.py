#!/usr/bin/env python3
"""Independent verification of the Sentinel-3 OLCI LFR LQSF uint32 samples.

Does not import lqsf.py.  For every planned granule it re-reads the local
lqsf.nc through h5lite's creation-order link index, re-checks the dataset
messages and the 25-entry flag table here, inflates every chunk with a
streaming zlib decompressor, and checks the emitted sample against the
*shuffled* chunk bytes: for each valid chunk row, byte lane k (k = 0..3) of
the sample's little-endian words must equal the k-th shuffle plane of the
inflated chunk.  This is the inverse direction of the build's unshuffle and
shares no code with it.  Word statistics are recomputed from the sample file
through memoryview.cast('I'); the same per-month content rule (rank 1, else
rank-2 backup) is re-applied; the index rows, build summary and manifest
totals are compared.

Usage: verify_lqsf.py --data-root DIR --manifest manifest.toml
"""
from __future__ import annotations

import argparse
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

DATASET_ID = "mpc_sentinel3_olci_lfr_lqsf_flag_word_u32"
SERIES_ID = "olci_lfr_lqsf_flag_word_u32"
MASKS = [1 << b for b in (0, 1, 2, 21, 3, 23, 24, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 22)]
NAMES = ["INVALID", "WATER", "LAND", "COASTLINE", "CLOUD", "CLOUD_AMBIGUOUS", "CLOUD_MARGIN", "SNOW_ICE",
         "INLAND_WATER", "TIDAL", "COSMETIC", "SUSPECT", "HISOLZEN", "SATURATED", "WV_FAIL", "GIFAPAR_FAIL",
         "OTCI_FAIL", "LRAYFAIL", "GIFAPAR_CLASS_BAD", "GIFAPAR_CLASS_WS", "GIFAPAR_CLASS_CSI",
         "GIFAPAR_CLASS_BRIGHT", "GIFAPAR_CLASS_INVAL_REC", "OTCI_BAD_IN", "OTCI_CLASS_CLSN"]
MAX_MODAL_SHARE = 0.70
MIN_HIGH_SHARE = 0.05
MIN_DISTINCT = 20
MIN_KEPT = 11
MAX_TOTAL_BYTES = 1_000_000_000
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def open_lqsf(path: Path):
    f = H5File(path.read_bytes())
    links = f.links(f.root_addr, index="creation_order")
    if "LQSF" not in links:
        fail(f"{path.name}: LQSF missing")
    gattrs = f.attributes(f.root_addr)
    if gattrs.get("processing_baseline") not in ("OL__L2L.003.00.01", "OL__L2L.003.00.02") \
            or gattrs.get("source") != "IPF-OL-2 06.21" or gattrs.get("institution") != "PS1":
        fail(f"{path.name}: baseline/processor/institution {gattrs.get('processing_baseline')!r} "
             f"{gattrs.get('source')!r} {gattrs.get('institution')!r}")
    attrs = f.attributes(links["LQSF"])
    if attrs.get("flag_masks") != MASKS or attrs.get("flag_meanings", "").split(" ") != NAMES:
        fail(f"{path.name}: flag table differs")
    if "_FillValue" in attrs:
        fail(f"{path.name}: unexpected _FillValue")
    ds = f.dataset(links["LQSF"])
    dt = ds["datatype"]
    if (dt[0] & 0x0F) != 0 or (dt[1] & 0x09) != 0 or struct.unpack_from("<I", dt, 4)[0] != 4:
        fail(f"{path.name}: LQSF is not little-endian unsigned 32-bit")
    nrows, ncols = ds["shape"]
    if ncols != 4865 or nrows not in (4090, 4091):
        fail(f"{path.name}: shape {ds['shape']}")
    if ds["layout_class"] != 2 or ds["chunk_dims"][2] != 4:
        fail(f"{path.name}: layout {ds['layout_class']} chunk dims {ds['chunk_dims']}")
    flt = [(fid, vals) for fid, _fl, vals in ds["filters"]]
    if [fid for fid, _ in flt] != [2, 1] or (flt[0][1] and flt[0][1][0] != 4):
        fail(f"{path.name}: filters {ds['filters']}")
    return f, ds, gattrs


def check_sample_against_source(path: Path, sample: bytes) -> tuple[int, int]:
    """Compare sample bytes with the shuffle planes of every inflated chunk."""
    f, ds, _g = open_lqsf(path)
    nrows, ncols = ds["shape"]
    crow, ccol, _es = ds["chunk_dims"]
    if len(sample) != nrows * ncols * 4:
        fail(f"{path.name}: sample has {len(sample)} bytes, expected {nrows * ncols * 4}")
    leaves, _ = f.chunk_index(ds["chunk_btree"], 3)
    plane = crow * ccol
    placed = set()
    for stored, mask, key, addr in leaves:
        if mask:
            fail(f"{path.name}: chunk {key} has filter mask {mask}")
        r0, c0, e0 = key
        if e0 or r0 % crow or c0 % ccol or r0 >= nrows or c0 >= ncols or (r0, c0) in placed:
            fail(f"{path.name}: bad chunk key {key}")
        d = zlib.decompressobj()
        inflated = d.decompress(f.raw[addr:addr + stored]) + d.flush()
        if not d.eof or len(inflated) != plane * 4:
            fail(f"{path.name}: chunk {key} inflated to {len(inflated)} bytes")
        width = min(ccol, ncols - c0)
        height = min(crow, nrows - r0)
        for r in range(height):
            base = ((r0 + r) * ncols + c0) * 4
            seg = sample[base:base + width * 4]
            for lane in range(4):
                start = lane * plane + r * ccol
                if seg[lane::4] != inflated[start:start + width]:
                    fail(f"{path.name}: chunk {key} row {r} byte lane {lane} differs from the sample")
        placed.add((r0, c0))
    want = {(r, c) for r in range(0, nrows, crow) for c in range(0, ncols, ccol)}
    if placed != want:
        fail(f"{path.name}: {len(want - placed)} chunks missing")
    return nrows, ncols


def decode_words(path: Path) -> bytes:
    """Decode the LQSF words of a (rejected) candidate: unshuffle via strided memoryview writes."""
    f, ds, _g = open_lqsf(path)
    nrows, ncols = ds["shape"]
    crow, ccol, _es = ds["chunk_dims"]
    grid = bytearray(nrows * ncols * 4)
    view = memoryview(grid)
    plane = crow * ccol
    leaves, _ = f.chunk_index(ds["chunk_btree"], 3)
    for stored, _mask, (r0, c0, _e), addr in leaves:
        d = zlib.decompressobj()
        inflated = d.decompress(f.raw[addr:addr + stored]) + d.flush()
        if len(inflated) != plane * 4:
            fail(f"{path.name}: chunk {(r0, c0)} inflated to {len(inflated)} bytes")
        width = min(ccol, ncols - c0)
        for r in range(min(crow, nrows - r0)):
            base = ((r0 + r) * ncols + c0) * 4
            for lane in range(4):
                start = lane * plane + r * ccol
                view[base + lane:base + width * 4:4] = inflated[start:start + width]
    return bytes(grid)


def stats(raw: bytes) -> dict:
    words = memoryview(raw).cast("I")
    if sys.byteorder != "little":
        fail("verification assumes a little-endian host")
    counts: dict[int, int] = {}
    for w in words:
        counts[w] = counts.get(w, 0) + 1
    n = len(words)
    top = max(counts.values())
    modal = min(w for w, c in counts.items() if c == top)
    high = sum(c for w, c in counts.items() if w >> 16)
    return {"value_count": n, "distinct_words": len(counts), "modal_word": modal, "modal_count": top,
            "modal_share": top / n, "high_word_count": high, "high_word_share": high / n,
            "undefined_bit_count": sum(c for w, c in counts.items() if w >> 25),
            "min_word": min(counts), "max_word": max(counts), "zero_word_count": counts.get(0, 0),
            "bit_counts": [sum(c for w, c in counts.items() if w & (1 << b)) for b in range(25)]}


def passes(st: dict) -> bool:
    return (st["modal_share"] <= MAX_MODAL_SHARE and st["high_word_share"] >= MIN_HIGH_SHARE
            and st["distinct_words"] >= MIN_DISTINCT)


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

    months: dict[str, list[dict]] = {}
    for prow in plan:
        months.setdefault(prow["month"], []).append(prow)
    kept, rejected, total_bytes, total_values = [], [], 0, 0
    for month, cands in months.items():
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
                    fail(f"{item}: kept sample violates the content rule {st['modal_share']:.4f} "
                         f"{st['high_word_share']:.4f} {st['distinct_words']}")
                chosen = (prow, data, st, nrows, ncols)
                break
            if sample.exists():
                fail(f"{item}: sample file without index row")
            st = stats(decode_words(src))
            if passes(st):
                fail(f"{item}: rank {prow['rank']} candidate satisfies the content rule but was not kept")
            rejected.append(item)
            print(f"rejected month={month} rank={prow['rank']} item={item} modal={st['modal_share']:.4f} "
                  f"high={st['high_word_share']:.4f} distinct={st['distinct_words']}")
        if chosen is None:
            if month not in summary["empty_months"]:
                fail(f"month {month} has no sample but is not listed as empty")
            continue
        prow, data, st, nrows, ncols = chosen
        rec = by_item[prow["item_id"]]
        for key in REQUIRED_KEYS:
            if key not in rec:
                fail(f"{prow['item_id']}: index row lacks {key}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": nrows * ncols * 4,
                  "value_count": nrows * ncols, "shape": [nrows, ncols], "month": month,
                  "plan_rank": int(prow["rank"])}
        for key, value in expect.items():
            if rec.get(key) != value:
                fail(f"{prow['item_id']}: index {key}={rec.get(key)!r} expected {value!r}")
        for key, value in st.items():
            if rec.get(key) != value:
                fail(f"{prow['item_id']}: index {key}={rec.get(key)!r} recomputed {value!r}")
        if st["undefined_bit_count"]:
            fail(f"{prow['item_id']}: words with bits 25..31 set")
        if (root / rec["sample_path"]).resolve() != (sample_dir / f"{prow['item_id']}.bin").resolve():
            fail(f"{prow['item_id']}: sample_path {rec['sample_path']}")
        if hashlib.sha256(data).hexdigest() != rec["sha256"]:
            fail(f"{prow['item_id']}: sha256 mismatch")
        kept.append(prow["item_id"])
        total_bytes += len(data)
        total_values += nrows * ncols
        print(f"ok month={month} rank={prow['rank']} item={prow['item_id']} {nrows}x{ncols} "
              f"distinct={st['distinct_words']} modal=0x{st['modal_word']:x}@{st['modal_share']:.4f} "
              f"high={st['high_word_share']:.4f}")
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

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(kept) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(kept)}/{total_bytes}")
    if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("uint", 32, "little", "primary"):
        fail("manifest series type fields")
    print(f"verify ok samples={len(kept)} rejected={len(rejected)} bytes={total_bytes} values={total_values}")


if __name__ == "__main__":
    main()
