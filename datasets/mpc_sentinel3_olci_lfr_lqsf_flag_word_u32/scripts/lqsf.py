#!/usr/bin/env python3
"""Sentinel-3 OLCI L2 LFR lqsf.nc reader for the LQSF uint32 flag-word raster.

Pure standard library.  Commands:

  lqsf.py validate <lqsf.nc> <expected_product_name>   (download.sh)
  lqsf.py build --data-root DIR                        (build.sh)
  lqsf.py selftest                                     (synthetic test)

The HDF5 metadata walk uses scripts/h5lite.py (copied from the accepted
recipe datasets/mpc_sentinel3_olci_wfr_chl_oc4me_u8).  This module adds the
chunked-dataset decoder: version-1 chunk B-tree leaves -> per-chunk filter
pipeline reversal (deflate via zlib, then the HDF5 byte shuffle with 4-byte
elements) -> placement of each chunk into a C-order [rows][columns] uint32
array, clipping the padded right/bottom edge chunks.  The words are written
unchanged as little-endian uint32 (no bit splitting, masking or remapping).
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5Error, H5File, UNDEF, HDF5_SIGNATURE  # noqa: E402

DATASET_ID = "mpc_sentinel3_olci_lfr_lqsf_flag_word_u32"
SERIES_ID = "olci_lfr_lqsf_flag_word_u32"
VAR = "LQSF"
COLUMNS = 4865
ALLOWED_ROWS = (4090, 4091)
ELEMENT_SIZE = 4
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
BASELINES = ("OL__L2L.003.00.01", "OL__L2L.003.00.02")
SOURCE = "IPF-OL-2 06.21"
INSTITUTION = "PS1"
LONG_NAME = "Classification flags, quality and science flags for Land pixels"
TITLE = "OLCI Level 2 LAND Product, Classification, Quality and Science Flags Data Set"
FLAG_MASKS = [1, 2, 4, 2097152, 8, 8388608, 16777216, 16, 32, 64, 128, 256, 512, 1024, 2048, 4096, 8192,
              16384, 32768, 65536, 131072, 262144, 524288, 1048576, 4194304]
FLAG_MEANINGS = ("INVALID WATER LAND COASTLINE CLOUD CLOUD_AMBIGUOUS CLOUD_MARGIN SNOW_ICE INLAND_WATER TIDAL "
                 "COSMETIC SUSPECT HISOLZEN SATURATED WV_FAIL GIFAPAR_FAIL OTCI_FAIL LRAYFAIL GIFAPAR_CLASS_BAD "
                 "GIFAPAR_CLASS_WS GIFAPAR_CLASS_CSI GIFAPAR_CLASS_BRIGHT GIFAPAR_CLASS_INVAL_REC OTCI_BAD_IN "
                 "OTCI_CLASS_CLSN")
DEFINED_BITS = (1 << 25) - 1      # the 25 flag masks are exactly bits 0..24
# Content rule (identical in verify_lqsf.py).  A candidate granule that fails
# it is skipped and the month's rank-2 backup is tried; failing both leaves
# the month empty.
MAX_MODAL_SHARE = 0.70     # no single word may cover more than 70 % of the granule
MIN_HIGH_SHARE = 0.05      # >= 5 % of words must use bits 16..24 (otherwise a hollow u16 in u32)
MIN_DISTINCT = 20          # >= 20 distinct words
MIN_KEPT = 11              # at least 11 of the 12 months must yield a sample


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


def unshuffle(data: bytes, element_size: int) -> bytes:
    if element_size == 1:
        return data
    if len(data) % element_size:
        raise H5Error("shuffled chunk length is not a multiple of the element size")
    n = len(data) // element_size
    out = bytearray(len(data))
    for lane in range(element_size):
        out[lane::element_size] = data[lane * n:(lane + 1) * n]
    return bytes(out)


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
            data = unshuffle(data, element_size)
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
        raise H5Error(f"{VAR} is {info['kind']}{info['size'] * 8}, expected uint32")
    shape = info["shape"]
    if len(shape) != 2 or shape[0] not in ALLOWED_ROWS or shape[1] != COLUMNS:
        raise H5Error(f"{VAR} shape {shape} is not [{ALLOWED_ROWS}][{COLUMNS}]")
    if info["layout_class"] != 2 or len(info["chunk_dims"]) != 3 or info["chunk_dims"][2] != ELEMENT_SIZE:
        raise H5Error(f"{VAR} layout {info.get('layout_class')} chunking {info.get('chunk_dims')}")
    if [fid for fid, _fl, _v in info["filters"]] != [FILTER_SHUFFLE, FILTER_DEFLATE]:
        raise H5Error(f"{VAR} filter pipeline {info['filters']} is not shuffle+deflate")
    attrs = f.attributes(root[VAR])
    if attrs.get("flag_masks") != FLAG_MASKS:
        raise H5Error(f"{VAR} flag_masks {attrs.get('flag_masks')!r} differ from the 25-bit table")
    if attrs.get("flag_meanings") != FLAG_MEANINGS:
        raise H5Error(f"{VAR} flag_meanings {attrs.get('flag_meanings')!r} differ from the 25-name table")
    if attrs.get("long_name") != LONG_NAME:
        raise H5Error(f"{VAR} long_name {attrs.get('long_name')!r}")
    if "_FillValue" in attrs or "scale_factor" in attrs or "add_offset" in attrs:
        raise H5Error(f"{VAR} unexpectedly declares fill/packing attributes {sorted(attrs)}")
    return {"info": info, "shape": tuple(shape), "processing_baseline": gattrs["processing_baseline"],
            "source": gattrs["source"], "product_name": gattrs.get("product_name"),
            "start_time": gattrs.get("start_time"), "chunk_dims": list(info["chunk_dims"][:2])}


# ------------------------------------------------------------------- stats
def word_stats(raw: bytes) -> dict:
    """Statistics of the stored little-endian uint32 words."""
    a = array.array("I")
    if a.itemsize != 4:
        raise SystemExit("array('I') is not 32-bit on this platform")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    n = len(a)
    hist = collections.Counter(a)
    modal_word, modal_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    high = sum(c for w, c in hist.items() if w >= 0x10000)
    undefined = sum(c for w, c in hist.items() if w & ~DEFINED_BITS)
    bit_counts = [sum(c for w, c in hist.items() if (w >> b) & 1) for b in range(25)]
    return {
        "value_count": n,
        "distinct_words": len(hist),
        "modal_word": modal_word,
        "modal_count": modal_count,
        "modal_share": modal_count / n,
        "high_word_count": high,
        "high_word_share": high / n,
        "undefined_bit_count": undefined,
        "min_word": min(hist),
        "max_word": max(hist),
        "zero_word_count": hist.get(0, 0),
        "bit_counts": bit_counts,
    }


def reject_reason(stats: dict) -> str | None:
    """None if the granule satisfies the content rule, else the reason."""
    if stats["modal_share"] > MAX_MODAL_SHARE:
        return f"modal_share {stats['modal_share']:.4f} > {MAX_MODAL_SHARE}"
    if stats["high_word_share"] < MIN_HIGH_SHARE:
        return f"high_word_share {stats['high_word_share']:.4f} < {MIN_HIGH_SHARE}"
    if stats["distinct_words"] < MIN_DISTINCT:
        return f"distinct_words {stats['distinct_words']} < {MIN_DISTINCT}"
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
        raise SystemExit(f"FATAL: {len(entries)} LQSF chunks, expected {want}")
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
    months: dict[str, list[dict]] = {}
    for row in plan:
        months.setdefault(row["month"], []).append(row)
    rows, rejected, empty_months = [], [], []
    for month, cands in months.items():
        cands.sort(key=lambda r: int(r["rank"]))
        chosen = None
        for row in cands:
            raw, s = decode_planned(data_root, row)
            stats = word_stats(raw)
            if stats["undefined_bit_count"]:
                raise SystemExit(f"FATAL {row['item_id']}: {stats['undefined_bit_count']} words set bits 25..31")
            reason = reject_reason(stats)
            if reason:
                rejected.append({"month": month, "item_id": row["item_id"], "rank": int(row["rank"]),
                                 "reason": reason, **{k: v for k, v in stats.items() if k != "bit_counts"}})
                print(f"reject month={month} rank={row['rank']} item={row['item_id']} {reason}", flush=True)
                continue
            chosen = (row, raw, s, stats)
            break
        if chosen is None:
            empty_months.append(month)
            print(f"month {month}: no candidate satisfies the content rule", flush=True)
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
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(raw),
            "shape": [nrows, ncols],
            "axes": ["rows", "columns"],
            "month": month,
            "plan_rank": int(row["rank"]),
            "item_id": row["item_id"],
            "start_utc": row["start_utc"],
            "absolute_orbit": int(row["absolute_orbit"]),
            "relative_orbit": int(row["relative_orbit"]),
            "stac_land_pct": float(row["land_pct"]),
            "stac_cloud_cover_pct": float(row["cloud_cover_pct"]),
            "stac_saline_water_pct": float(row["saline_water_pct"]),
            "stac_inland_water_pct": float(row["inland_water_pct"]),
            "product_name": s["product_name"],
            "processing_baseline": s["processing_baseline"],
            "processor": s["source"],
            "hdf5_chunk_dims": s["chunk_dims"],
            "flag_masks": FLAG_MASKS,
            "flag_meanings": FLAG_MEANINGS,
            "source_file": s["source_file"],
            "source_md5": row["md5_hex"],
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        rec.update(stats)
        if rec["value_count"] != nrows * ncols:
            raise SystemExit("FATAL: value_count mismatch")
        rows.append(rec)
        print(f"sample month={month} rank={row['rank']} item={row['item_id']} shape={nrows}x{ncols} "
              f"distinct={stats['distinct_words']} modal=0x{stats['modal_word']:x}@{stats['modal_share']:.4f} "
              f"high={stats['high_word_share']:.4f} max=0x{stats['max_word']:x} baseline={s['processing_baseline']}",
              flush=True)
    if len(rows) < MIN_KEPT:
        raise SystemExit(f"FATAL: only {len(rows)} months yielded a sample, need >= {MIN_KEPT}")
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate sample content")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    summary = {
        "planned_files": len(plan),
        "months": len(months),
        "samples": len(rows),
        "backups_used": sum(1 for r in rows if r["plan_rank"] != 1),
        "rejected": rejected,
        "empty_months": empty_months,
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "content_rule": {"max_modal_share": MAX_MODAL_SHARE, "min_high_word_share": MIN_HIGH_SHARE,
                         "min_distinct_words": MIN_DISTINCT},
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print("summary " + json.dumps({k: v for k, v in summary.items() if k != "rejected"}, sort_keys=True)
          + f" rejected={len(rejected)}")


# ---------------------------------------------------------------- selftest
def _shuffle(data: bytes, es: int) -> bytes:
    return b"".join(data[lane::es] for lane in range(es))


def _synthetic_file(rows: int, cols: int, cr: int, cc: int, ref: bytes, fanout: int) -> tuple[bytes, int]:
    """Minimal HDF5 byte image: superblock v0 + a two-level v1 raw-data chunk
    B-tree (rank 2 + element dim) + shuffle(4)/deflate chunk payloads."""
    es = ELEMENT_SIZE
    rank = 3
    key_size = 8 + 8 * rank
    chunk_keys = [(r0, c0) for r0 in range(0, rows, cr) for c0 in range(0, cols, cc)]
    payloads = []
    for r0, c0 in chunk_keys:
        buf = bytearray(b"\xAB\xCD\xEF\x7F" * (cr * cc))   # padding outside the dataset extent
        for r in range(cr):
            for c in range(cc):
                if r0 + r < rows and c0 + c < cols:
                    src = ((r0 + r) * cols + c0 + c) * es
                    buf[(r * cc + c) * es:(r * cc + c + 1) * es] = ref[src:src + es]
        payloads.append(zlib.compress(_shuffle(bytes(buf), es), 2))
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
    rng = random.Random(25)
    rows, cols, cr, cc = 23, 17, 8, 6    # edge chunks on both axes (like 4091x4865 / 819x973)
    words = [rng.choice([4, 8, 0x142004, 0x523004, 0x1000004, 0x800004, 1]) | (rng.getrandbits(25) if rng.random() < 0.2 else 0)
             for _ in range(rows * cols)]
    ref = struct.pack(f"<{rows * cols}I", *words)
    image, root_addr = _synthetic_file(rows, cols, cr, cc, ref, fanout=4)
    f = H5File(image)
    info = {"layout_class": 2, "shape": (rows, cols), "chunk_dims": (cr, cc, 4), "size": 4,
            "chunk_btree": root_addr, "filters": [(FILTER_SHUFFLE, 1, (4,)), (FILTER_DEFLATE, 1, (2,))]}
    entries, final = f.chunk_index(root_addr, 3)
    assert len(entries) == 9 and final == (rows, cols, 4), (len(entries), final)
    got = read_array(f, info)
    assert got == ref, "synthetic B-tree/shuffle/deflate/edge-clip decode mismatch"
    # shuffle round trips for 4-byte elements
    raw = struct.pack("<4I", 1, 0x01020304, 0xFFFFFFFE, 0x1523004)
    assert unshuffle(_shuffle(raw, 4), 4) == raw
    assert _shuffle(raw, 4)[:4] == bytes([1, 4, 0xFE, 4])   # lane 0 = least significant bytes
    # filter mask: deflate skipped (bit 1) -> only unshuffle applied
    assert decode_chunk(_shuffle(raw, 4), info["filters"], 0b10, 4, 16) == raw
    # wrong shuffle element size must fail
    try:
        decode_chunk(zlib.compress(raw), [(FILTER_SHUFFLE, 1, (2,)), (FILTER_DEFLATE, 1, (2,))], 0, 4, 16)
    except H5Error:
        pass
    else:
        raise AssertionError("shuffle element size mismatch not detected")
    # missing chunk must fail
    chunks = [((r0, c0), bytes(cr * cc * 4)) for r0 in range(0, rows, cr) for c0 in range(0, cols, cc)]
    try:
        assemble((rows, cols), (cr, cc), 4, chunks[1:])
    except H5Error:
        pass
    else:
        raise AssertionError("missing chunk not detected")
    # stats and content rule
    st = word_stats(struct.pack("<10I", 4, 4, 4, 4, 4, 4, 4, 0x142004, 0x1000008, 1 << 26))
    assert st["modal_word"] == 4 and st["modal_count"] == 7 and abs(st["modal_share"] - 0.7) < 1e-12
    assert st["high_word_count"] == 3 and st["undefined_bit_count"] == 1 and st["distinct_words"] == 4
    assert st["bit_counts"][2] == 8 and st["bit_counts"][24] == 1 and st["bit_counts"][3] == 1
    assert reject_reason(st) is not None                       # only 4 distinct words
    many = [0x142004] * 70 + [0x10000 + i for i in range(30)]
    assert reject_reason(word_stats(struct.pack("<100I", *many))) is None
    assert reject_reason(word_stats(struct.pack("<100I", *([0x142004] * 71 + many[71:])))) is not None
    low = [4] * 60 + [i for i in range(40)]
    assert reject_reason(word_stats(struct.pack("<100I", *low))).startswith("high_word_share")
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
