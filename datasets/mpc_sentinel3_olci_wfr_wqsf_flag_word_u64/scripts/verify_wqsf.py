#!/usr/bin/env python3
"""Independent verification of the Sentinel-3 OLCI WFR WQSF uint64 samples.

Does not import wqsf.py.  For every planned frame it re-reads the local
wqsf.nc through h5lite's creation-order link index, re-checks the dataset
messages, the processing baseline and the 57-entry flag table here, inflates
every chunk with a streaming zlib decompressor, and checks the emitted sample
against the *shuffled* chunk bytes: for each valid chunk row, byte lane k
(k = 0..7) of the sample's little-endian words must equal the k-th shuffle
plane of the inflated chunk.  This is the inverse direction of the build's
unshuffle and shares no code with it.  Word statistics are recomputed from the
sample file through memoryview.cast('Q'); the same per-slot content rule
(rank 1, else rank 2, else rank 3) is re-applied, rejected candidates are
re-decoded to confirm they fail it; the index rows, build summary and
manifest totals are compared.

Usage: verify_wqsf.py --data-root DIR --manifest manifest.toml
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

DATASET_ID = "mpc_sentinel3_olci_wfr_wqsf_flag_word_u64"
SERIES_ID = "olci_wfr_wqsf_flag_word_u64"
ES = 8
BIT_ORDER = (0, 1, 2, 3, 22, 23, 24) + tuple(range(4, 22)) + tuple(range(25, 57))
MASKS = [1 << b for b in BIT_ORDER]
NAMES = ("INVALID WATER LAND CLOUD TURBID_ATM CLOUD_AMBIGUOUS CLOUD_MARGIN SNOW_ICE INLAND_WATER COASTLINE TIDAL "
         "COSMETIC SUSPECT HISOLZEN SATURATED MEGLINT HIGHGLINT WHITECAPS ADJAC WV_FAIL PAR_FAIL AC_FAIL "
         "CHLOR_A_FAIL OCNN_FAIL KD_FAIL BPAC_ON WHITE_SCATT LOWRW HIGHRW IOP_LSD_FAIL BRDF_OOR CLOUD_SHADOW "
         "ANNOT_ALPHA HIGH_ABS_WATER CHLOR_A_TURBID UNCORR_GLINT OWC_LOW_PROB ANNOT_ABSOA ANNOT_MIXR1 TURBID_WATER "
         "ANNOT_HIGH_AOT RWNEG_O1 RWNEG_O2 RWNEG_O3 RWNEG_O4 RWNEG_O5 RWNEG_O6 RWNEG_O7 RWNEG_O8 RWNEG_O9 "
         "RWNEG_O10 RWNEG_O11 RWNEG_O12 RWNEG_O16 RWNEG_O17 RWNEG_O18 RWNEG_O21").split(" ")
NBITS = 57
MAX_MODAL_SHARE = 0.40
MIN_UPPER_SHARE = 0.35
MIN_DISTINCT = 10000
MIN_KEPT = 5
MAX_TOTAL_BYTES = 1_000_000_000
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def open_wqsf(path: Path):
    f = H5File(path.read_bytes())
    links = f.links(f.root_addr, index="creation_order")
    if "WQSF" not in links:
        fail(f"{path.name}: WQSF missing")
    gattrs = f.attributes(f.root_addr)
    if (gattrs.get("processing_baseline"), gattrs.get("source"), gattrs.get("institution")) != \
            ("OL__L2M.004.01.00", "IPF-OL-2 08.01", "MAR"):
        fail(f"{path.name}: baseline/processor/institution {gattrs.get('processing_baseline')!r} "
             f"{gattrs.get('source')!r} {gattrs.get('institution')!r}")
    attrs = f.attributes(links["WQSF"])
    if len(NAMES) != NBITS or attrs.get("flag_masks") != MASKS or attrs.get("flag_meanings", "").split(" ") != NAMES:
        fail(f"{path.name}: flag table differs")
    if "_FillValue" in attrs or "scale_factor" in attrs:
        fail(f"{path.name}: unexpected _FillValue/scale_factor")
    ds = f.dataset(links["WQSF"])
    dt = ds["datatype"]
    if (dt[0] & 0x0F) != 0 or (dt[1] & 0x09) != 0 or struct.unpack_from("<I", dt, 4)[0] != ES:
        fail(f"{path.name}: WQSF is not little-endian unsigned 64-bit")
    nrows, ncols = ds["shape"]
    if ncols != 4865 or nrows not in (4090, 4091):
        fail(f"{path.name}: shape {ds['shape']}")
    if ds["layout_class"] != 2 or ds["chunk_dims"][2] != ES:
        fail(f"{path.name}: layout {ds['layout_class']} chunk dims {ds['chunk_dims']}")
    flt = [(fid, vals) for fid, _fl, vals in ds["filters"]]
    if [fid for fid, _ in flt] != [2, 1] or (flt[0][1] and flt[0][1][0] != ES):
        fail(f"{path.name}: filters {ds['filters']}")
    return f, ds, gattrs


def check_sample_against_source(path: Path, sample: bytes) -> tuple[int, int]:
    """Compare sample bytes with the shuffle planes of every inflated chunk."""
    f, ds, _g = open_wqsf(path)
    nrows, ncols = ds["shape"]
    crow, ccol, _es = ds["chunk_dims"]
    if len(sample) != nrows * ncols * ES:
        fail(f"{path.name}: sample has {len(sample)} bytes, expected {nrows * ncols * ES}")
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
        if not d.eof or len(inflated) != plane * ES:
            fail(f"{path.name}: chunk {key} inflated to {len(inflated)} bytes")
        width = min(ccol, ncols - c0)
        height = min(crow, nrows - r0)
        for r in range(height):
            base = ((r0 + r) * ncols + c0) * ES
            seg = sample[base:base + width * ES]
            for lane in range(ES):
                start = lane * plane + r * ccol
                if seg[lane::ES] != inflated[start:start + width]:
                    fail(f"{path.name}: chunk {key} row {r} byte lane {lane} differs from the sample")
        placed.add((r0, c0))
    want = {(r, c) for r in range(0, nrows, crow) for c in range(0, ncols, ccol)}
    if placed != want:
        fail(f"{path.name}: {len(want - placed)} chunks missing")
    return nrows, ncols


def decode_words(path: Path) -> bytes:
    """Decode the WQSF words of a (rejected) candidate: unshuffle via strided memoryview writes."""
    f, ds, _g = open_wqsf(path)
    nrows, ncols = ds["shape"]
    crow, ccol, _es = ds["chunk_dims"]
    grid = bytearray(nrows * ncols * ES)
    view = memoryview(grid)
    plane = crow * ccol
    leaves, _ = f.chunk_index(ds["chunk_btree"], 3)
    for stored, _mask, (r0, c0, _e), addr in leaves:
        d = zlib.decompressobj()
        inflated = d.decompress(f.raw[addr:addr + stored]) + d.flush()
        if len(inflated) != plane * ES:
            fail(f"{path.name}: chunk {(r0, c0)} inflated to {len(inflated)} bytes")
        width = min(ccol, ncols - c0)
        for r in range(min(crow, nrows - r0)):
            base = ((r0 + r) * ncols + c0) * ES
            for lane in range(ES):
                start = lane * plane + r * ccol
                view[base + lane:base + width * ES:ES] = inflated[start:start + width]
    return bytes(grid)


def stats(raw: bytes) -> dict:
    if sys.byteorder != "little":
        fail("verification assumes a little-endian host")
    words = memoryview(raw).cast("Q")
    counts: dict[int, int] = {}
    for w in words:
        counts[w] = counts.get(w, 0) + 1
    n = len(words)
    top = max(counts.values())
    modal = min(w for w, c in counts.items() if c == top)
    upper = sum(c for w, c in counts.items() if w >= 1 << 32)
    return {"value_count": n, "distinct_words": len(counts), "modal_word": modal, "modal_count": top,
            "modal_share": top / n, "upper_word_count": upper, "upper_word_share": upper / n,
            "undefined_bit_count": sum(c for w, c in counts.items() if w >= 1 << NBITS),
            "min_word": min(counts), "max_word": max(counts), "zero_word_count": counts.get(0, 0),
            "bit_counts": [sum(c for w, c in counts.items() if w & (1 << b)) for b in range(NBITS)]}


def passes(st: dict) -> bool:
    return (st["modal_share"] <= MAX_MODAL_SHARE and st["upper_word_share"] >= MIN_UPPER_SHARE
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

    slots: dict[str, list[dict]] = {}
    for prow in plan:
        slots.setdefault(prow["slot"], []).append(prow)
    kept, rejected, total_bytes, total_values, total_upper = [], [], 0, 0, 0
    for slot, cands in slots.items():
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
                         f"{st['upper_word_share']:.4f} {st['distinct_words']}")
                chosen = (prow, data, st, nrows, ncols)
                break
            if sample.exists():
                fail(f"{item}: sample file without index row")
            st = stats(decode_words(src))
            if passes(st):
                fail(f"{item}: rank {prow['rank']} candidate satisfies the content rule but was not kept")
            rejected.append(item)
            print(f"rejected slot={slot} rank={prow['rank']} item={item} modal={st['modal_share']:.4f} "
                  f"upper={st['upper_word_share']:.4f} distinct={st['distinct_words']}")
        if chosen is None:
            if slot not in summary["empty_slots"]:
                fail(f"slot {slot} has no sample but is not listed as empty")
            continue
        prow, data, st, nrows, ncols = chosen
        rec = by_item[prow["item_id"]]
        for key in REQUIRED_KEYS:
            if key not in rec:
                fail(f"{prow['item_id']}: index row lacks {key}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 64,
                  "endianness": "little", "element_size_bytes": ES, "sample_size_bytes": nrows * ncols * ES,
                  "value_count": nrows * ncols, "shape": [nrows, ncols], "slot": slot,
                  "plan_rank": int(prow["rank"]), "processing_baseline": "OL__L2M.004.01.00"}
        for key, value in expect.items():
            if rec.get(key) != value:
                fail(f"{prow['item_id']}: index {key}={rec.get(key)!r} expected {value!r}")
        for key, value in st.items():
            if rec.get(key) != value:
                fail(f"{prow['item_id']}: index {key}={rec.get(key)!r} recomputed {value!r}")
        if st["undefined_bit_count"]:
            fail(f"{prow['item_id']}: words with bits 57..63 set")
        if st["distinct_words"] < 2 or st["min_word"] == st["max_word"]:
            fail(f"{prow['item_id']}: constant sample")
        if (root / rec["sample_path"]).resolve() != (sample_dir / f"{prow['item_id']}.bin").resolve():
            fail(f"{prow['item_id']}: sample_path {rec['sample_path']}")
        if hashlib.sha256(data).hexdigest() != rec["sha256"]:
            fail(f"{prow['item_id']}: sha256 mismatch")
        kept.append(prow["item_id"])
        total_bytes += len(data)
        total_values += nrows * ncols
        total_upper += st["upper_word_count"]
        print(f"ok slot={slot} rank={prow['rank']} item={prow['item_id']} {nrows}x{ncols} "
              f"distinct={st['distinct_words']} modal=0x{st['modal_word']:x}@{st['modal_share']:.4f} "
              f"upper={st['upper_word_share']:.4f}")
    if [r["item_id"] for r in rows] != kept:
        fail("index rows are not exactly the kept frames in plan order")
    extra = {p.stem for p in sample_dir.glob("*.bin")} - set(kept)
    if extra:
        fail(f"unexpected sample files {sorted(extra)}")
    if sorted(e["item_id"] for e in summary["rejected"]) != sorted(rejected):
        fail(f"build rejected {[e['item_id'] for e in summary['rejected']]} but verify rejected {rejected}")
    if len(kept) < MIN_KEPT:
        fail(f"only {len(kept)} kept frames")
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate sample content")
    if total_bytes > MAX_TOTAL_BYTES:
        fail(f"primary bytes {total_bytes} exceed {MAX_TOTAL_BYTES}")
    if summary["total_size_bytes"] != total_bytes or summary["total_values"] != total_values:
        fail("build summary totals differ")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(kept) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(kept)}/{total_bytes}")
    if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("uint", 64, "little", "primary"):
        fail("manifest series type fields")
    print(f"verify ok samples={len(kept)} rejected={len(rejected)} bytes={total_bytes} values={total_values} "
          f"overall_upper_word_share={total_upper / total_values:.4f}")


if __name__ == "__main__":
    main()
