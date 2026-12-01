#!/usr/bin/env python3
"""Independent verification of the Sentinel-3 OLCI CHL_OC4ME uint8 samples.

Re-derives every planned granule from its local chl_oc4me.nc through a
second decode path that does not import olci_chl.py: the variable is located
through the group's creation-order link lookup, the dataset messages are
re-read and checked here, chunks are inflated with a streaming zlib
decompressor (shuffle is a no-op for 1-byte elements and is asserted to be
declared with element size 1), and placed column-block by column-block with
memoryview slicing.  The same exclusion rule (fill share > 0.40 -> granule
excluded whole) is re-applied; kept granules must be byte-identical to the
emitted sample, excluded ones must have no sample.  Statistics, the index
rows and the manifest totals are recomputed and compared.

Usage: verify_chl.py --data-root DIR --manifest manifest.toml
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

DATASET_ID = "mpc_sentinel3_olci_wfr_chl_oc4me_u8"
SERIES_ID = "olci_wfr_chl_oc4me_log10_code_u8"
FILL = 0xFF
MAX_FILL_FRACTION = 0.40
MIN_DISTINCT_VALID = 50
MEDIAN_RANGE = (20, 200)
MIN_KEPT = 30
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def decode(path: Path) -> tuple[bytes, int, int, str]:
    f = H5File(path.read_bytes())
    links = f.links(f.root_addr, index="creation_order")
    if "CHL_OC4ME" not in links:
        fail(f"{path.name}: CHL_OC4ME missing")
    gattrs = f.attributes(f.root_addr)
    if gattrs.get("processing_baseline") != "OL__L2M.003.05.01":
        fail(f"{path.name}: baseline {gattrs.get('processing_baseline')!r}")
    ds = f.dataset(links["CHL_OC4ME"])
    dt = ds["datatype"]
    if (dt[0] & 0x0F) != 0 or (dt[1] & 0x09) != 0 or struct.unpack_from("<I", dt, 4)[0] != 1:
        fail(f"{path.name}: CHL_OC4ME is not unsigned 8-bit")
    attrs = f.attributes(links["CHL_OC4ME"])
    if attrs.get("_FillValue") != [FILL] or attrs.get("add_offset") != [-2.0] \
            or abs(attrs.get("scale_factor", [0])[0] - 2.0 / 127.0) > 1e-9:
        fail(f"{path.name}: CHL_OC4ME attributes {attrs}")
    nrows, ncols = ds["shape"]
    crow, ccol, celem = ds["chunk_dims"]
    if celem != 1 or ds["layout_class"] != 2:
        fail(f"{path.name}: layout {ds['layout_class']} chunk element dim {celem}")
    flt = [(fid, vals) for fid, _fl, vals in ds["filters"]]
    if [fid for fid, _ in flt] != [2, 1] or (flt[0][1] and flt[0][1][0] != 1):
        fail(f"{path.name}: filters {ds['filters']}")
    leaves, _ = f.chunk_index(ds["chunk_btree"], 3)
    grid = bytearray(nrows * ncols)
    view = memoryview(grid)
    placed = set()
    per_chunk = crow * ccol
    for stored, mask, key, addr in leaves:
        if mask:
            fail(f"{path.name}: chunk {key} has filter mask {mask}")
        r0, c0, e0 = key
        if e0 or r0 % crow or c0 % ccol or r0 >= nrows or c0 >= ncols or (r0, c0) in placed:
            fail(f"{path.name}: bad chunk key {key}")
        d = zlib.decompressobj()
        inflated = d.decompress(f.raw[addr:addr + stored]) + d.flush()
        if not d.eof or len(inflated) != per_chunk:
            fail(f"{path.name}: chunk {key} inflated to {len(inflated)} bytes")
        width = min(ccol, ncols - c0)
        height = min(crow, nrows - r0)
        src = memoryview(inflated)
        for r in range(height):
            base = (r0 + r) * ncols + c0
            view[base:base + width] = src[r * ccol:r * ccol + width]
        placed.add((r0, c0))
    want = {(r, c) for r in range(0, nrows, crow) for c in range(0, ncols, ccol)}
    if placed != want:
        fail(f"{path.name}: {len(want - placed)} chunks missing")
    return bytes(grid), nrows, ncols, gattrs.get("product_name", "")


def stats(raw: bytes) -> dict:
    n = len(raw)
    fill = raw.count(b"\xff")
    present = set(raw)
    present.discard(FILL)
    valid = n - fill
    out = {"fill_count": fill, "fill_fraction": fill / n, "valid_count": valid,
           "distinct_valid_codes": len(present)}
    if valid:
        codes = sorted(present)
        out["min_valid_code"], out["max_valid_code"] = codes[0], codes[-1]
        acc, half = 0, (valid + 1) // 2
        for v in codes:
            acc += raw.count(bytes((v,)))
            if acc >= half:
                out["median_valid_code"] = v
                break
    return out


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
    excluded_build = {e["item_id"] for e in summary["excluded"]}

    kept, excluded, total_bytes, total_values = [], [], 0, 0
    order = []
    for prow in plan:
        item = prow["item_id"]
        src = downloads / "nc" / f"{item}.nc"
        raw, nrows, ncols, product = decode(src)
        if product != prow["url"].split("/")[-2]:
            fail(f"{item}: product_name {product!r}")
        st = stats(raw)
        sample = sample_dir / f"{item}.bin"
        if st["fill_fraction"] > MAX_FILL_FRACTION:
            if item in by_item or sample.exists() or item not in excluded_build:
                fail(f"{item}: fill {st['fill_fraction']:.4f} must be excluded and has a sample/index row")
            excluded.append(item)
            print(f"excluded item={item} fill={st['fill_fraction']:.4f}")
            continue
        if item not in by_item or item in excluded_build:
            fail(f"{item}: kept granule missing from index")
        if st["distinct_valid_codes"] < MIN_DISTINCT_VALID:
            fail(f"{item}: degenerate ({st['distinct_valid_codes']} distinct valid codes)")
        if not (MEDIAN_RANGE[0] <= st["median_valid_code"] <= MEDIAN_RANGE[1]):
            fail(f"{item}: implausible median code {st['median_valid_code']}")
        rec = by_item[item]
        for key in REQUIRED_KEYS:
            if key not in rec:
                fail(f"{item}: index row lacks {key}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                  "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": nrows * ncols,
                  "value_count": nrows * ncols, "shape": [nrows, ncols]}
        for key, value in expect.items():
            if rec[key] != value:
                fail(f"{item}: index {key}={rec[key]!r} expected {value!r}")
        for key, value in st.items():
            if rec.get(key) != value:
                fail(f"{item}: index {key}={rec.get(key)!r} recomputed {value!r}")
        if (root / rec["sample_path"]).resolve() != sample.resolve():
            fail(f"{item}: sample_path {rec['sample_path']}")
        data = sample.read_bytes()
        if data != raw:
            fail(f"{item}: sample bytes differ from independent decode")
        if hashlib.sha256(data).hexdigest() != rec["sha256"]:
            fail(f"{item}: sha256 mismatch")
        kept.append(item)
        order.append(rec)
        total_bytes += len(data)
        total_values += nrows * ncols
        print(f"ok item={item} {nrows}x{ncols} fill={st['fill_fraction']:.4f} distinct={st['distinct_valid_codes']} "
              f"median={st['median_valid_code']}")
    if [r["item_id"] for r in rows] != kept:
        fail("index rows are not exactly the kept plan granules in plan order")
    extra = {p.stem for p in sample_dir.glob("*.bin")} - set(kept)
    if extra:
        fail(f"unexpected sample files {sorted(extra)}")
    if excluded_build != set(excluded):
        fail(f"build excluded {sorted(excluded_build)} but verify excluded {sorted(excluded)}")
    if len(kept) < MIN_KEPT:
        fail(f"only {len(kept)} kept granules")
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate sample content")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(kept) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
             f"!= realized {len(kept)}/{total_bytes}")
    if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("uint", 8, "little", "primary"):
        fail("manifest series type fields")
    print(f"verify ok samples={len(kept)} excluded={len(excluded)} bytes={total_bytes} values={total_values}")


if __name__ == "__main__":
    main()
