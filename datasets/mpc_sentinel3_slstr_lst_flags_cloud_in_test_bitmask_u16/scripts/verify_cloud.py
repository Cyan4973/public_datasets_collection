#!/usr/bin/env python3
"""Independent verification of the Sentinel-3 SLSTR LST cloud_in uint16 samples.

Does not import slstr_cloud.py.  For every planned granule it re-reads the
local flags_in.nc through h5lite's creation-order link index, re-checks the
dataset messages and both 16-entry flag tables here, inflates every chunk with
a streaming zlib decompressor, and checks the emitted sample against the
*shuffled* chunk bytes: for each valid chunk row, byte lane k (k = 0, 1) of
the sample's little-endian words must equal the k-th shuffle plane of the
inflated chunk.  This is the inverse direction of the build's unshuffle and
shares no code with it.  The confidence_in day share is decoded on the same
independent path (strided memoryview writes), word statistics are recomputed
from the sample file through memoryview.cast('H'), the same per-cell rule
(rank 1, else rank 2, else rank 3) is re-applied, and the index rows, build
summary and manifest totals are compared.

Usage: verify_cloud.py --data-root DIR --manifest manifest.toml
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5File  # noqa: E402  (metadata walk only)

DATASET_ID = "mpc_sentinel3_slstr_lst_flags_cloud_in_test_bitmask_u16"
SERIES_ID = "slstr_lst_cloud_in_u16"
CLOUD_NAMES = ["visible", "1.37_threshold", "1.6_small_histogram", "1.6_large_histogram", "2.25_small_histogram",
               "2.25_large_histogram", "11_spatial_coherence", "gross_cloud", "thin_cirrus", "medium_high",
               "fog_low_stratus", "11_12_view_difference", "3.7_11_view_difference", "thermal_histogram",
               "spare", "spare"]
CONF_NAMES = ["coastline", "ocean", "tidal", "land", "inland_water", "unfilled", "spare", "spare", "cosmetic",
              "duplicate", "day", "twilight", "sun_glint", "snow", "summary_cloud", "summary_pointing"]
MASKS = [2 ** b for b in range(16)]
MIN_DAY_SHARE = 0.99
MAX_MODAL_SHARE = 0.75
MIN_DISTINCT = 30
MIN_HIGH_SHARE = 0.02
MIN_KEPT = 84
MAX_TOTAL_BYTES = 1_000_000_000
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def open_flags(path: Path):
    raw = path.read_bytes()
    if raw[:8] != b"\x89HDF\r\n\x1a\n":
        fail(f"{path.name}: not HDF5")
    f = H5File(raw)
    links = f.links(f.root_addr, index="creation_order")
    g = f.attributes(f.root_addr)
    if not re.fullmatch(r"SL__LST\.004\.\d\d\.\d\d", str(g.get("processing_baseline"))) \
            or not re.fullmatch(r"IPF-SL-2 06\.\d\d", str(g.get("source"))) or g.get("institution") != "PS1":
        fail(f"{path.name}: baseline/processor/institution {g.get('processing_baseline')!r} "
             f"{g.get('source')!r} {g.get('institution')!r}")
    if not str(g.get("product_name", "")).startswith("S3A_SL_2_LST____") \
            or not str(g.get("product_name", "")).endswith("_PS1_O_NT_004.SEN3"):
        fail(f"{path.name}: product_name {g.get('product_name')!r}")
    out = {}
    for name, names in (("cloud_in", CLOUD_NAMES), ("confidence_in", CONF_NAMES)):
        if name not in links:
            fail(f"{path.name}: {name} missing")
        attrs = f.attributes(links[name])
        if attrs.get("flag_masks") != MASKS or str(attrs.get("flag_meanings", "")).split(" ") != names:
            fail(f"{path.name}: {name} flag table differs")
        if "_FillValue" in attrs:
            fail(f"{path.name}: {name} has _FillValue")
        ds = f.dataset(links[name])
        dt = ds["datatype"]
        if (dt[0] & 0x0F) != 0 or (dt[1] & 0x09) != 0 or struct.unpack_from("<I", dt, 4)[0] != 2:
            fail(f"{path.name}: {name} is not little-endian unsigned 16-bit")
        nrows, ncols = ds["shape"]
        if ncols != 1500 or nrows not in (1200, 1201, 1202):
            fail(f"{path.name}: {name} shape {ds['shape']}")
        if ds["layout_class"] != 2 or ds["chunk_dims"][2] != 2:
            fail(f"{path.name}: {name} layout {ds['layout_class']} chunk dims {ds['chunk_dims']}")
        flt = [(fid, vals) for fid, _fl, vals in ds["filters"]]
        if [fid for fid, _ in flt] != [2, 1] or (flt[0][1] and flt[0][1][0] != 2):
            fail(f"{path.name}: {name} filters {ds['filters']}")
        out[name] = ds
    if out["cloud_in"]["shape"] != out["confidence_in"]["shape"]:
        fail(f"{path.name}: cloud_in / confidence_in shapes differ")
    return f, out, g


def inflate_chunks(f, ds, name: str):
    nrows, ncols = ds["shape"]
    crow, ccol, _es = ds["chunk_dims"]
    leaves, _ = f.chunk_index(ds["chunk_btree"], 3)
    plane = crow * ccol
    placed = set()
    for stored, mask, key, addr in leaves:
        if mask:
            fail(f"{name}: chunk {key} has filter mask {mask}")
        r0, c0, e0 = key
        if e0 or r0 % crow or c0 % ccol or r0 >= nrows or c0 >= ncols or (r0, c0) in placed:
            fail(f"{name}: bad chunk key {key}")
        d = zlib.decompressobj()
        inflated = d.decompress(f.raw[addr:addr + stored]) + d.flush()
        if not d.eof or len(inflated) != plane * 2:
            fail(f"{name}: chunk {key} inflated to {len(inflated)} bytes")
        placed.add((r0, c0))
        yield r0, c0, inflated
    want = {(r, c) for r in range(0, nrows, crow) for c in range(0, ncols, ccol)}
    if placed != want:
        fail(f"{name}: {len(want - placed)} chunks missing")


def check_sample_against_source(f, ds, sample: bytes, label: str) -> tuple[int, int]:
    """Compare sample bytes with the shuffle planes of every inflated chunk."""
    nrows, ncols = ds["shape"]
    crow, ccol, _es = ds["chunk_dims"]
    if len(sample) != nrows * ncols * 2:
        fail(f"{label}: sample has {len(sample)} bytes, expected {nrows * ncols * 2}")
    plane = crow * ccol
    for r0, c0, inflated in inflate_chunks(f, ds, label):
        width = min(ccol, ncols - c0)
        for r in range(min(crow, nrows - r0)):
            base = ((r0 + r) * ncols + c0) * 2
            seg = sample[base:base + width * 2]
            for lane in range(2):
                start = lane * plane + r * ccol
                if seg[lane::2] != inflated[start:start + width]:
                    fail(f"{label}: chunk {(r0, c0)} row {r} byte lane {lane} differs from the sample")
    return nrows, ncols


def decode_words(f, ds, label: str) -> bytes:
    """Decode a uint16 variable: unshuffle via strided memoryview writes."""
    nrows, ncols = ds["shape"]
    crow, ccol, _es = ds["chunk_dims"]
    grid = bytearray(nrows * ncols * 2)
    view = memoryview(grid)
    plane = crow * ccol
    for r0, c0, inflated in inflate_chunks(f, ds, label):
        width = min(ccol, ncols - c0)
        for r in range(min(crow, nrows - r0)):
            base = ((r0 + r) * ncols + c0) * 2
            for lane in range(2):
                start = lane * plane + r * ccol
                view[base + lane:base + width * 2:2] = inflated[start:start + width]
    return bytes(grid)


def histogram(raw: bytes) -> dict[int, int]:
    if sys.byteorder != "little":
        fail("verification assumes a little-endian host")
    counts: dict[int, int] = {}
    for w in memoryview(raw).cast("H"):
        counts[w] = counts.get(w, 0) + 1
    return counts


def stats(raw: bytes) -> dict:
    counts = histogram(raw)
    n = len(raw) // 2
    top = max(counts.values())
    modal = min(w for w, c in counts.items() if c == top)
    high = sum(c for w, c in counts.items() if w >> 8)
    return {"value_count": n, "distinct_words": len(counts), "modal_word": modal, "modal_count": top,
            "modal_share": top / n, "high_byte_count": high, "high_byte_share": high / n,
            "spare_bit_count": sum(c for w, c in counts.items() if w >> 14),
            "min_word": min(counts), "max_word": max(counts), "zero_word_count": counts.get(0, 0),
            "bit_counts": [sum(c for w, c in counts.items() if w & (1 << b)) for b in range(16)]}


def day_share(raw_conf: bytes) -> float:
    counts = histogram(raw_conf)
    return sum(c for w, c in counts.items() if w & 1024) / (len(raw_conf) // 2)


def passes(st: dict, dshare: float) -> bool:
    return (dshare >= MIN_DAY_SHARE and st["spare_bit_count"] == 0 and st["modal_share"] <= MAX_MODAL_SHARE
            and st["distinct_words"] >= MIN_DISTINCT and st["high_byte_share"] >= MIN_HIGH_SHARE)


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

    cells: dict[tuple, list[dict]] = {}
    for prow in plan:
        cells.setdefault((prow["month"], prow["band"]), []).append(prow)
    kept, rejected, total_bytes, total_values = [], [], 0, 0
    for (month, band), cands in cells.items():
        cands.sort(key=lambda r: int(r["rank"]))
        chosen = None
        for prow in cands:
            item = prow["item_id"]
            src = downloads / "nc" / f"{item}.nc"
            sample = sample_dir / f"{item}.bin"
            f, dss, g = open_flags(src)
            if g.get("product_name") != prow["url"].split("/")[-2]:
                fail(f"{item}: product_name {g.get('product_name')!r}")
            dshare = day_share(decode_words(f, dss["confidence_in"], f"{item}/confidence_in"))
            if item in by_item:
                data = sample.read_bytes()
                nrows, ncols = check_sample_against_source(f, dss["cloud_in"], data, f"{item}/cloud_in")
                st = stats(data)
                if not passes(st, dshare):
                    fail(f"{item}: kept sample violates the rule day={dshare:.4f} modal={st['modal_share']:.4f} "
                         f"distinct={st['distinct_words']} high={st['high_byte_share']:.4f}")
                chosen = (prow, data, st, dshare, nrows, ncols, g)
                break
            if sample.exists():
                fail(f"{item}: sample file without index row")
            st = stats(decode_words(f, dss["cloud_in"], f"{item}/cloud_in"))
            if passes(st, dshare):
                fail(f"{item}: rank {prow['rank']} candidate satisfies the rule but was not kept")
            rejected.append(item)
            print(f"rejected cell={month}/{band} rank={prow['rank']} item={item} day={dshare:.4f} "
                  f"modal={st['modal_share']:.4f} distinct={st['distinct_words']} high={st['high_byte_share']:.4f}")
        if chosen is None:
            if f"{month}/{band}" not in summary["empty_cells"]:
                fail(f"cell {month}/{band} has no sample but is not listed as empty")
            continue
        prow, data, st, dshare, nrows, ncols, g = chosen
        rec = by_item[prow["item_id"]]
        for key in REQUIRED_KEYS:
            if key not in rec:
                fail(f"{prow['item_id']}: index row lacks {key}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                  "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": nrows * ncols * 2,
                  "value_count": nrows * ncols, "shape": [nrows, ncols], "month": month, "band": band,
                  "plan_rank": int(prow["rank"]), "processing_baseline": g.get("processing_baseline"),
                  "processor": g.get("source"), "day_share": dshare}
        for key, value in expect.items():
            if rec.get(key) != value:
                fail(f"{prow['item_id']}: index {key}={rec.get(key)!r} expected {value!r}")
        for key, value in st.items():
            if rec.get(key) != value:
                fail(f"{prow['item_id']}: index {key}={rec.get(key)!r} recomputed {value!r}")
        ratio = len(data) / len(zlib.compress(data, 6))
        if abs(rec.get("zlib6_ratio", -1) - ratio) > 1e-3:
            fail(f"{prow['item_id']}: zlib6_ratio {rec.get('zlib6_ratio')} recomputed {ratio:.4f}")
        if (root / rec["sample_path"]).resolve() != (sample_dir / f"{prow['item_id']}.bin").resolve():
            fail(f"{prow['item_id']}: sample_path {rec['sample_path']}")
        if hashlib.sha256(data).hexdigest() != rec["sha256"]:
            fail(f"{prow['item_id']}: sha256 mismatch")
        kept.append(prow["item_id"])
        total_bytes += len(data)
        total_values += nrows * ncols
        print(f"ok cell={month}/{band} rank={prow['rank']} item={prow['item_id']} {nrows}x{ncols} "
              f"distinct={st['distinct_words']} modal={st['modal_word']}@{st['modal_share']:.4f} "
              f"high={st['high_byte_share']:.4f} zlib={ratio:.2f} day={dshare:.4f}")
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
    if summary["samples"] != len(kept) or summary["total_size_bytes"] != total_bytes:
        fail("build summary totals differ")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if len(manifest["series"]) != 1 or manifest["series"][0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    s = manifest["series"][0]
    if s["sample_count"] != len(kept) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(kept)}/{total_bytes}")
    if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("uint", 16, "little", "primary"):
        fail("manifest series type fields")
    print(f"verify ok samples={len(kept)} rejected={len(rejected)} bytes={total_bytes} values={total_values}")


if __name__ == "__main__":
    main()
