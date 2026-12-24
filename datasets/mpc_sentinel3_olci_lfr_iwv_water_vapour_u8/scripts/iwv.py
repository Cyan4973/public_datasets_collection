#!/usr/bin/env python3
"""Sentinel-3A OLCI L2 LFR iwv.nc reader for the native uint8 IWV raster.

Pure standard library.  Commands:

  iwv.py validate <iwv.nc> <expected_product_name>   (download.sh)
  iwv.py build --data-root DIR                       (build.sh)
  iwv.py selftest                                    (synthetic test)

The HDF5 metadata walk uses scripts/h5lite.py (copied unchanged from the
accepted recipe datasets/mpc_sentinel3_olci_lfr_lqsf_flag_word_u32).  This
module adds the chunked-dataset decoder: version-1 chunk B-tree leaves ->
per-chunk filter pipeline reversal (deflate via zlib; the HDF5 shuffle filter
is declared with element size 1 and is the identity for 1-byte data) ->
placement of each chunk into a C-order [rows][columns] uint8 array, clipping
the padded right and bottom edge chunks (chunks are 1364 x 1622, the raster
4090|4091 x 4865).  The stored codes are written unchanged: no scaling
(code x 0.29999998 = kg/m^2), no fill replacement (255 stays 255), no
remapping.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5Error, H5File, UNDEF, HDF5_SIGNATURE  # noqa: E402

DATASET_ID = "mpc_sentinel3_olci_lfr_iwv_water_vapour_u8"
SERIES_ID = "olci_lfr_iwv_code_u8"
VAR = "IWV"
COLUMNS = 4865
ALLOWED_ROWS = (4090, 4091)
ELEMENT_SIZE = 1
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
BASELINES = ("OL__L2L.003.00.01", "OL__L2L.003.00.02")
SOURCE = "IPF-OL-2 06.21"
INSTITUTION = "PS1"
TITLE = "OLCI Level 2 LAND Product, Integrated Water Vapour Data Set"
LONG_NAME = "Integrated water vapour column above the current pixel"
UNITS = "kg.m-2"
SCALE_BITS = "3e999999"            # float32 0.29999998 (big-endian hex of the IEEE bits)
ADD_OFFSET = 0.0
FILL = 255
# Content rule (identical in verify_iwv.py).  A rank-1 granule that fails it
# is skipped and the slot's rank-2 backup is tried; failing both leaves the
# slot empty.
MIN_VALID_SHARE = 0.30     # at least 30 % of the pixels must be retrievals (code != 255)
MAX_MODAL_SHARE = 0.70     # no single code (fill included) may cover more than 70 %
MIN_DISTINCT = 20          # at least 20 distinct valid codes
MIN_KEPT = 22              # at least 22 of the 24 slots must yield a sample


# --------------------------------------------------------------------- decode
def describe(f: H5File, addr: int) -> dict:
    info = f.dataset(addr)
    dt = info["datatype"]
    klass = dt[0] & 0x0F
    size = struct.unpack_from("<I", dt, 4)[0]
    if klass != 0:
        raise H5Error(f"datatype class {klass} is not fixed-point")
    if dt[1] & 0x01:
        raise H5Error("big-endian integer dataset")
    info.update(kind="int" if dt[1] & 0x08 else "uint", size=size)
    return info


def decode_chunk(stored: bytes, filters: list, mask: int, element_size: int, expected: int) -> bytes:
    data = stored
    for index in range(len(filters) - 1, -1, -1):
        if mask & (1 << index):
            continue
        filter_id, _flags, values = filters[index]
        if filter_id == FILTER_DEFLATE:
            data = zlib.decompress(data)
        elif filter_id == FILTER_SHUFFLE:
            if values and values[0] != element_size:
                raise H5Error("shuffle element size disagrees with datatype")
            if element_size != 1:
                raise H5Error("only 1-byte elements are in scope (shuffle is the identity)")
        else:
            raise H5Error(f"filter {filter_id} out of scope")
    if len(data) != expected:
        raise H5Error(f"decoded chunk has {len(data)} bytes, expected {expected}")
    return data


def assemble(shape: tuple, chunk_dims: tuple, es: int, chunks) -> bytes:
    """Rank-2 C-order assembly; chunks: iterable of ((r0, c0), decoded bytes)."""
    rows, cols = shape
    crows, ccols = chunk_dims
    out = bytearray(rows * cols * es)
    expected_chunks = {(r, c) for r in range(0, rows, crows) for c in range(0, cols, ccols)}
    seen = set()
    for (r0, c0), data in chunks:
        if (r0, c0) not in expected_chunks or (r0, c0) in seen:
            raise H5Error(f"unexpected or duplicate chunk at {(r0, c0)}")
        seen.add((r0, c0))
        vr = min(crows, rows - r0)
        vc = min(ccols, cols - c0)
        row_bytes = ccols * es
        take = vc * es
        for r in range(vr):
            dst = ((r0 + r) * cols + c0) * es
            src = r * row_bytes
            out[dst:dst + take] = data[src:src + take]
    if seen != expected_chunks:
        raise H5Error(f"{len(expected_chunks) - len(seen)} chunks missing (unwritten chunks are out of scope)")
    return bytes(out)


def read_array(f: H5File, info: dict) -> bytes:
    if info["layout_class"] != 2:
        raise H5Error("dataset is not chunked")
    shape = info["shape"]
    if len(shape) != 2:
        raise H5Error("only rank-2 datasets are supported")
    chunk_dims = tuple(info["chunk_dims"][:2])
    if info["chunk_dims"][2] != info["size"]:
        raise H5Error("chunk element-size dimension disagrees with datatype")
    entries, _final = f.chunk_index(info["chunk_btree"], 3)
    expected = info["size"] * chunk_dims[0] * chunk_dims[1]

    def gen():
        for stored_size, mask, offsets, addr in entries:
            if offsets[2] != 0:
                raise H5Error("chunk key has nonzero element offset")
            if addr + stored_size > len(f.raw):
                raise H5Error("chunk exceeds file")
            yield offsets[:2], decode_chunk(f.raw[addr:addr + stored_size], info["filters"], mask, info["size"], expected)

    return assemble(shape, chunk_dims, info["size"], gen())


def open_product(path: Path) -> tuple[H5File, dict, dict]:
    f = H5File(path.read_bytes())
    return f, f.links(f.root_addr), f.attributes(f.root_addr)


def float32_bits(value) -> str:
    return struct.pack(">f", value).hex()


def check_structure(f: H5File, root: dict, gattrs: dict) -> dict:
    """Semantic checks shared by download validation and build."""
    if VAR not in root:
        raise H5Error(f"variable {VAR} missing")
    if gattrs.get("processing_baseline") not in BASELINES:
        raise H5Error(f"processing_baseline {gattrs.get('processing_baseline')!r} not in {BASELINES}")
    if gattrs.get("source") != SOURCE:
        raise H5Error(f"source {gattrs.get('source')!r} != {SOURCE}")
    if gattrs.get("institution") != INSTITUTION:
        raise H5Error(f"institution {gattrs.get('institution')!r} != {INSTITUTION}")
    if gattrs.get("title") != TITLE:
        raise H5Error(f"title {gattrs.get('title')!r}")
    info = describe(f, root[VAR])
    if info["kind"] != "uint" or info["size"] != ELEMENT_SIZE:
        raise H5Error(f"{VAR} is {info['kind']}{info['size'] * 8}, expected uint8")
    shape = info["shape"]
    if len(shape) != 2 or shape[0] not in ALLOWED_ROWS or shape[1] != COLUMNS:
        raise H5Error(f"{VAR} shape {shape} is not [{ALLOWED_ROWS}][{COLUMNS}]")
    if info["layout_class"] != 2 or len(info["chunk_dims"]) != 3 or info["chunk_dims"][2] != ELEMENT_SIZE:
        raise H5Error(f"{VAR} layout {info.get('layout_class')} chunking {info.get('chunk_dims')}")
    if [fid for fid, _fl, _v in info["filters"]] != [FILTER_SHUFFLE, FILTER_DEFLATE]:
        raise H5Error(f"{VAR} filter pipeline {info['filters']} is not shuffle+deflate")
    attrs = f.attributes(root[VAR])
    if attrs.get("long_name") != LONG_NAME:
        raise H5Error(f"{VAR} long_name {attrs.get('long_name')!r}")
    if attrs.get("units") != UNITS:
        raise H5Error(f"{VAR} units {attrs.get('units')!r}")
    if attrs.get("_FillValue") != [FILL]:
        raise H5Error(f"{VAR} _FillValue {attrs.get('_FillValue')!r}")
    sf = attrs.get("scale_factor")
    if not (isinstance(sf, list) and len(sf) == 1 and float32_bits(sf[0]) == SCALE_BITS):
        raise H5Error(f"{VAR} scale_factor {sf!r} is not float32 0x{SCALE_BITS}")
    if attrs.get("add_offset") != [ADD_OFFSET]:
        raise H5Error(f"{VAR} add_offset {attrs.get('add_offset')!r}")
    return {"info": info, "shape": tuple(shape), "processing_baseline": gattrs["processing_baseline"],
            "source": gattrs["source"], "product_name": gattrs.get("product_name"),
            "start_time": gattrs.get("start_time"), "chunk_dims": list(info["chunk_dims"][:2])}


# ------------------------------------------------------------------- stats
def code_stats(raw: bytes) -> dict:
    """Statistics of the stored uint8 codes (fill 255 counted separately)."""
    hist = [raw.count(bytes([v])) for v in range(256)]
    n = len(raw)
    if sum(hist) != n:
        raise SystemExit("histogram does not cover the raster")
    fill = hist[FILL]
    valid_codes = [v for v in range(255) if hist[v]]
    top = max(hist)
    modal = min(v for v in range(256) if hist[v] == top)
    return {
        "value_count": n,
        "fill_count": fill,
        "valid_count": n - fill,
        "valid_share": (n - fill) / n,
        "distinct_valid_codes": len(valid_codes),
        "modal_code": modal,
        "modal_count": top,
        "modal_share": top / n,
        "min_valid_code": valid_codes[0] if valid_codes else None,
        "max_valid_code": valid_codes[-1] if valid_codes else None,
        "valid_code_sum": sum(v * hist[v] for v in range(255)),
        "zero_code_count": hist[0],
    }


def reject_reason(stats: dict) -> str | None:
    """None if the granule satisfies the content rule, else the reason."""
    if stats["valid_share"] < MIN_VALID_SHARE:
        return f"valid_share {stats['valid_share']:.4f} < {MIN_VALID_SHARE}"
    if stats["modal_share"] > MAX_MODAL_SHARE:
        return f"modal_share {stats['modal_share']:.4f} > {MAX_MODAL_SHARE}"
    if stats["distinct_valid_codes"] < MIN_DISTINCT:
        return f"distinct_valid_codes {stats['distinct_valid_codes']} < {MIN_DISTINCT}"
    return None


# --------------------------------------------------------------- commands
def cmd_validate(path: str, product_name: str) -> None:
    f, root, gattrs = open_product(Path(path))
    s = check_structure(f, root, gattrs)
    if s["product_name"] != product_name:
        raise SystemExit(f"FATAL: product_name {s['product_name']!r} != {product_name!r}")
    entries, _ = f.chunk_index(s["info"]["chunk_btree"], 3)
    rows, cols = s["shape"]
    cr, cc = s["chunk_dims"]
    want = (-(-rows // cr)) * (-(-cols // cc))
    if len(entries) != want:
        raise SystemExit(f"FATAL: {len(entries)} IWV chunks, expected {want}")
    for stored, _mask, _off, addr in entries:
        if addr + stored > len(f.raw):
            raise SystemExit("FATAL: IWV chunk beyond end of file")
    print(json.dumps({"product_name": s["product_name"], "processing_baseline": s["processing_baseline"],
                      "source": s["source"], "shape": list(s["shape"]), "chunk_dims": s["chunk_dims"],
                      "chunks": len(entries), "stored_bytes": sum(e[0] for e in entries)}, sort_keys=True))


def read_plan(downloads: Path) -> list[dict]:
    with open(downloads / "download_plan.tsv", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def decode_planned(data_root: Path, row: dict) -> tuple[bytes, dict]:
    path = data_root / "downloads" / DATASET_ID / "nc" / (row["item_id"] + ".nc")
    if not path.is_file() or path.stat().st_size != int(row["size_bytes"]):
        raise SystemExit(f"FATAL: missing or wrong-size download {path}")
    f, root, gattrs = open_product(path)
    s = check_structure(f, root, gattrs)
    product = row["url"].split("/")[-2]
    if s["product_name"] != product:
        raise SystemExit(f"FATAL: product_name {s['product_name']!r} != {product}")
    if "x".join(map(str, s["shape"])) != row["shape"]:
        raise SystemExit(f"FATAL: shape {s['shape']} != STAC {row['shape']}")
    raw = read_array(f, s["info"])
    nrows, ncols = s["shape"]
    if len(raw) != nrows * ncols * ELEMENT_SIZE:
        raise SystemExit("FATAL: assembled size mismatch")
    s["source_file"] = path.relative_to(data_root).as_posix()
    return raw, s


def cmd_build(data_root: Path) -> None:
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    plan = read_plan(downloads)
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    slots: dict[tuple, list[dict]] = {}
    for row in plan:
        slots.setdefault((row["month"], row["sector"]), []).append(row)
    rows, rejected, empty_slots = [], [], []
    for (month, sector), cands in slots.items():
        cands.sort(key=lambda r: int(r["rank"]))
        chosen = None
        for row in cands:
            raw, s = decode_planned(data_root, row)
            stats = code_stats(raw)
            reason = reject_reason(stats)
            if reason:
                rejected.append({"month": month, "sector": sector, "item_id": row["item_id"],
                                 "rank": int(row["rank"]), "reason": reason, **stats})
                print(f"reject month={month} sector={sector} rank={row['rank']} item={row['item_id']} {reason}",
                      flush=True)
                continue
            chosen = (row, raw, s, stats)
            break
        if chosen is None:
            empty_slots.append(f"{month}/{sector}")
            print(f"slot {month}/{sector}: no candidate satisfies the content rule", flush=True)
            continue
        row, raw, s, stats = chosen
        nrows, ncols = s["shape"]
        out = out_dir / f"{row['item_id']}.bin"
        out.write_bytes(raw)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(raw),
            "shape": [nrows, ncols],
            "axes": ["rows", "columns"],
            "month": month,
            "sector": sector,
            "plan_rank": int(row["rank"]),
            "item_id": row["item_id"],
            "start_utc": row["start_utc"],
            "absolute_orbit": int(row["absolute_orbit"]),
            "relative_orbit": int(row["relative_orbit"]),
            "stac_land_pct": float(row["land_pct"]),
            "stac_cloud_cover_pct": float(row["cloud_cover_pct"]),
            "bbox_center_lat": float(row["center_lat"]),
            "bbox_center_lon": float(row["center_lon"]),
            "product_name": s["product_name"],
            "processing_baseline": s["processing_baseline"],
            "processor": s["source"],
            "hdf5_chunk_dims": s["chunk_dims"],
            "fill_value": FILL,
            "scale_factor_float32_hex": SCALE_BITS,
            "add_offset": ADD_OFFSET,
            "units_after_scaling": UNITS,
            "source_file": s["source_file"],
            "source_md5": row["md5_hex"],
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        rec.update(stats)
        if rec["value_count"] != nrows * ncols:
            raise SystemExit("FATAL: value_count mismatch")
        rows.append(rec)
        print(f"sample month={month} sector={sector} rank={row['rank']} item={row['item_id']} shape={nrows}x{ncols} "
              f"valid={stats['valid_share']:.4f} distinct={stats['distinct_valid_codes']} "
              f"modal={stats['modal_code']}@{stats['modal_share']:.4f} range={stats['min_valid_code']}.."
              f"{stats['max_valid_code']} baseline={s['processing_baseline']}", flush=True)
    if len(rows) < MIN_KEPT:
        raise SystemExit(f"FATAL: only {len(rows)} slots yielded a sample, need >= {MIN_KEPT}")
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate sample content")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in rows)
    total_fill = sum(r["fill_count"] for r in rows)
    summary = {
        "planned_files": len(plan),
        "slots": len(slots),
        "samples": len(rows),
        "backups_used": sum(1 for r in rows if r["plan_rank"] != 1),
        "rejected": rejected,
        "empty_slots": empty_slots,
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": total_values,
        "total_fill": total_fill,
        "overall_fill_share": total_fill / total_values if total_values else 0.0,
        "content_rule": {"min_valid_share": MIN_VALID_SHARE, "max_modal_share": MAX_MODAL_SHARE,
                         "min_distinct_valid_codes": MIN_DISTINCT},
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print("summary " + json.dumps({k: v for k, v in summary.items() if k != "rejected"}, sort_keys=True)
          + f" rejected={len(rejected)}")


# ---------------------------------------------------------------- selftest
def _synthetic_file(rows: int, cols: int, cr: int, cc: int, ref: bytes, fanout: int) -> tuple[bytes, int]:
    """Minimal HDF5 byte image: superblock v0 + a two-level v1 raw-data chunk
    B-tree (rank 2 + element dim) + deflate chunk payloads (shuffle(1) is the
    identity, so the payload is just the deflated padded chunk)."""
    es = ELEMENT_SIZE
    rank = 3
    key_size = 8 + 8 * rank
    chunk_keys = [(r0, c0) for r0 in range(0, rows, cr) for c0 in range(0, cols, cc)]
    payloads = []
    for r0, c0 in chunk_keys:
        buf = bytearray(b"\xAB" * (cr * cc))   # padding outside the dataset extent
        for r in range(cr):
            for c in range(cc):
                if r0 + r < rows and c0 + c < cols:
                    buf[r * cc + c] = ref[(r0 + r) * cols + c0 + c]
        payloads.append(zlib.compress(bytes(buf), 2))
    image = bytearray(HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + b"\x04\x00\x10\x00" + b"\x00" * 4)
    image += struct.pack("<4Q", 0, UNDEF, 0, UNDEF) + struct.pack("<QQ", 0, 0)
    pos = len(image)
    addrs = []
    for p in payloads:
        addrs.append(pos)
        image += p
        pos += len(p)

    def node(level: int, entries: list, final_key: tuple) -> bytes:
        out = bytearray(b"TREE" + bytes([1, level]) + struct.pack("<H", len(entries)) + struct.pack("<QQ", UNDEF, UNDEF))
        for (size, mask, offs), child in entries:
            out += struct.pack("<II", size, mask) + struct.pack(f"<{rank}Q", *offs) + struct.pack("<Q", child)
        out += struct.pack("<II", 0, 0) + struct.pack(f"<{rank}Q", *final_key)
        assert len(out) == 24 + len(entries) * (key_size + 8) + key_size
        return bytes(out)

    groups = [list(range(i, min(i + fanout, len(chunk_keys)))) for i in range(0, len(chunk_keys), fanout)]
    leaf_addrs = []
    for g in groups:
        ents = [((len(payloads[i]), 0, chunk_keys[i] + (0,)), addrs[i]) for i in reversed(g)]
        leaf_addrs.append((pos, chunk_keys[g[0]] + (0,)))
        blob = node(0, ents, (rows, cols, es))
        image += blob
        pos += len(blob)
    root_addr = pos
    root = node(1, [((0, 0, k), a) for a, k in leaf_addrs], (rows, cols, es))
    image += root
    struct.pack_into("<Q", image, 40, len(image))   # eof
    return bytes(image), root_addr


def cmd_selftest() -> None:
    import random
    rng = random.Random(8)
    rows, cols, cr, cc = 23, 17, 8, 6    # edge chunks on both axes (like 4091x4865 / 1364x1622)
    codes = [255 if rng.random() < 0.3 else rng.randrange(1, 80) for _ in range(rows * cols)]
    ref = bytes(codes)
    image, root_addr = _synthetic_file(rows, cols, cr, cc, ref, fanout=4)
    f = H5File(image)
    filters = [(FILTER_SHUFFLE, 1, (1,)), (FILTER_DEFLATE, 1, (2,))]
    info = {"layout_class": 2, "shape": (rows, cols), "chunk_dims": (cr, cc, 1), "size": 1,
            "chunk_btree": root_addr, "filters": filters}
    entries, final = f.chunk_index(root_addr, 3)
    assert len(entries) == 9 and final == (rows, cols, 1), (len(entries), final)
    got = read_array(f, info)
    assert got == ref, "synthetic B-tree/deflate/edge-clip decode mismatch"
    assert b"\xAB" not in got, "chunk padding leaked into the raster"
    # filter mask: deflate skipped (bit 1) -> data passed through unchanged
    raw = bytes(range(16))
    assert decode_chunk(raw, filters, 0b10, 1, 16) == raw
    # wrong shuffle element size must fail
    try:
        decode_chunk(zlib.compress(raw), [(FILTER_SHUFFLE, 1, (4,)), (FILTER_DEFLATE, 1, (2,))], 0, 1, 16)
    except H5Error:
        pass
    else:
        raise AssertionError("shuffle element size mismatch not detected")
    # wrong decoded length must fail
    try:
        decode_chunk(zlib.compress(raw), filters, 0, 1, 15)
    except H5Error:
        pass
    else:
        raise AssertionError("chunk length mismatch not detected")
    # missing chunk must fail
    chunks = [((r0, c0), bytes(cr * cc)) for r0 in range(0, rows, cr) for c0 in range(0, cols, cc)]
    try:
        assemble((rows, cols), (cr, cc), 1, chunks[1:])
    except H5Error:
        pass
    else:
        raise AssertionError("missing chunk not detected")
    # float32 scale bits as in the product
    assert float32_bits(struct.unpack("<f", bytes.fromhex("9999993e"))[0]) == SCALE_BITS
    # stats and content rule boundaries
    st = code_stats(bytes([255] * 7 + [10, 20, 30]))
    assert st["fill_count"] == 7 and abs(st["valid_share"] - 0.3) < 1e-12 and st["modal_code"] == 255
    assert st["valid_code_sum"] == 60 and st["min_valid_code"] == 10 and st["max_valid_code"] == 30
    assert reject_reason(st).startswith("distinct")            # 30 % valid, 70 % modal: only distinct fails
    ok = bytes([255] * 70 + list(range(1, 31)))
    assert reject_reason(code_stats(ok)) is None
    assert reject_reason(code_stats(bytes([255] * 71 + list(range(1, 30))))).startswith("valid_share")
    assert reject_reason(code_stats(bytes([255] * 10 + [25] * 71 + list(range(1, 20))))).startswith("modal_share")
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("path")
    v.add_argument("product_name")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    if args.cmd == "validate":
        cmd_validate(args.path, args.product_name)
    elif args.cmd == "build":
        cmd_build(Path(args.data_root))
    else:
        cmd_selftest()


if __name__ == "__main__":
    main()
