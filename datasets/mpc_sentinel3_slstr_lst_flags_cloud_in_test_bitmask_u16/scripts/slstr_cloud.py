#!/usr/bin/env python3
"""Sentinel-3 SLSTR SL_2_LST flags_in.nc reader for the cloud_in uint16 cloud-test word.

Pure standard library.  Commands:

  slstr_cloud.py validate <flags_in.nc> <expected_product_name>   (download.sh)
  slstr_cloud.py build --data-root DIR                            (build.sh)
  slstr_cloud.py selftest                                         (synthetic test)

The HDF5 metadata walk uses scripts/h5lite.py (copied from the accepted
recipe datasets/mpc_sentinel3_olci_lfr_lqsf_flag_word_u32).  The chunk decoder
follows that recipe's lqsf.py: version-1 chunk B-tree leaves -> per-chunk
filter pipeline reversal (deflate via zlib, then the HDF5 byte shuffle, here
with 2-byte elements) -> placement into a C-order [rows][1500] array, clipping
padded edge chunks.  cloud_in words are written unchanged as little-endian
uint16 (no bit splitting, masking or remapping).  confidence_in is decoded only
to test the 'day' bit (1024); it is never emitted.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5Error, H5File, UNDEF, HDF5_SIGNATURE  # noqa: E402

DATASET_ID = "mpc_sentinel3_slstr_lst_flags_cloud_in_test_bitmask_u16"
SERIES_ID = "slstr_lst_cloud_in_u16"
VAR = "cloud_in"
DAY_VAR = "confidence_in"
COLUMNS = 1500
ALLOWED_ROWS = (1200, 1201, 1202)
ELEMENT_SIZE = 2
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
BASELINE_RE = re.compile(r"SL__LST\.004\.\d{2}\.\d{2}")
SOURCE_RE = re.compile(r"IPF-SL-2 06\.\d{2}")
INSTITUTION = "PS1"
FLAG_MASKS = [1 << b for b in range(16)]
CLOUD_MEANINGS = ("visible 1.37_threshold 1.6_small_histogram 1.6_large_histogram 2.25_small_histogram "
                  "2.25_large_histogram 11_spatial_coherence gross_cloud thin_cirrus medium_high fog_low_stratus "
                  "11_12_view_difference 3.7_11_view_difference thermal_histogram spare spare")
CONF_MEANINGS = ("coastline ocean tidal land inland_water unfilled spare spare cosmetic duplicate day twilight "
                 "sun_glint snow summary_cloud summary_pointing")
DAY_BIT = 1024
SPARE_BITS = 0xC000            # cloud_in bits 14, 15 are 'spare'
# Per-granule rule (identical in verify_cloud.py).  A granule that fails it is
# skipped and the next-ranked backup of its (month, band) cell is tried.
MIN_DAY_SHARE = 0.99      # confidence_in 'day' bit on >= 99 % of pixels (daytime regime only)
MAX_MODAL_SHARE = 0.75    # no single word may cover more than 75 % of the granule
MIN_DISTINCT = 30         # >= 30 distinct words
MIN_HIGH_SHARE = 0.02     # >= 2 % of words use bits 8..13 (not a hollow u8 in u16)
MIN_KEPT = 84             # at least 84 of the 96 cells must yield a sample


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
    raw = path.read_bytes()
    if not raw.startswith(HDF5_SIGNATURE):
        raise H5Error(f"{path.name}: no HDF5 signature")
    f = H5File(raw)
    return f, f.links(f.root_addr), f.attributes(f.root_addr)


def check_u16_var(f: H5File, root: dict, name: str, meanings: str) -> dict:
    if name not in root:
        raise H5Error(f"variable {name} missing")
    info = describe(f, root[name])
    if info["kind"] != "uint" or info["size"] != ELEMENT_SIZE:
        raise H5Error(f"{name} is {info['kind']}{info['size'] * 8}, expected uint16")
    shape = info["shape"]
    if len(shape) != 2 or shape[0] not in ALLOWED_ROWS or shape[1] != COLUMNS:
        raise H5Error(f"{name} shape {shape} is not [{ALLOWED_ROWS}][{COLUMNS}]")
    if info["layout_class"] != 2 or len(info["chunk_dims"]) != 3 or info["chunk_dims"][2] != ELEMENT_SIZE:
        raise H5Error(f"{name} layout {info.get('layout_class')} chunking {info.get('chunk_dims')}")
    if [fid for fid, _fl, _v in info["filters"]] != [FILTER_SHUFFLE, FILTER_DEFLATE]:
        raise H5Error(f"{name} filter pipeline {info['filters']} is not shuffle+deflate")
    attrs = f.attributes(root[name])
    if attrs.get("flag_masks") != FLAG_MASKS:
        raise H5Error(f"{name} flag_masks {attrs.get('flag_masks')!r} differ from the 16-bit table")
    if attrs.get("flag_meanings") != meanings:
        raise H5Error(f"{name} flag_meanings {attrs.get('flag_meanings')!r} differ from the expected table")
    if "_FillValue" in attrs or "scale_factor" in attrs or "add_offset" in attrs:
        raise H5Error(f"{name} unexpectedly declares fill/packing attributes {sorted(attrs)}")
    return info


def check_structure(f: H5File, root: dict, gattrs: dict) -> dict:
    """Semantic checks shared by download validation and build."""
    baseline = gattrs.get("processing_baseline")
    if not isinstance(baseline, str) or not BASELINE_RE.fullmatch(baseline):
        raise H5Error(f"processing_baseline {baseline!r} is not SL__LST.004.xx.xx")
    source = gattrs.get("source")
    if not isinstance(source, str) or not SOURCE_RE.fullmatch(source):
        raise H5Error(f"source {source!r} is not IPF-SL-2 06.xx")
    if gattrs.get("institution") != INSTITUTION:
        raise H5Error(f"institution {gattrs.get('institution')!r} != {INSTITUTION}")
    info = check_u16_var(f, root, VAR, CLOUD_MEANINGS)
    dinfo = check_u16_var(f, root, DAY_VAR, CONF_MEANINGS)
    if tuple(dinfo["shape"]) != tuple(info["shape"]):
        raise H5Error(f"{DAY_VAR} shape {dinfo['shape']} != {VAR} shape {info['shape']}")
    return {"info": info, "day_info": dinfo, "shape": tuple(info["shape"]), "processing_baseline": baseline,
            "source": source, "product_name": gattrs.get("product_name"),
            "start_time": gattrs.get("start_time"), "chunk_dims": list(info["chunk_dims"][:2])}


# ------------------------------------------------------------------- stats
def u16_array(raw: bytes) -> array.array:
    a = array.array("H")
    if a.itemsize != 2:
        raise SystemExit("array('H') is not 16-bit on this platform")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def word_stats(raw: bytes) -> dict:
    """Statistics of the stored little-endian uint16 cloud_in words."""
    a = u16_array(raw)
    n = len(a)
    hist = collections.Counter(a)
    modal_word, modal_count = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    high = sum(c for w, c in hist.items() if w > 0xFF)
    return {
        "value_count": n,
        "distinct_words": len(hist),
        "modal_word": modal_word,
        "modal_count": modal_count,
        "modal_share": modal_count / n,
        "high_byte_count": high,
        "high_byte_share": high / n,
        "spare_bit_count": sum(c for w, c in hist.items() if w & SPARE_BITS),
        "min_word": min(hist),
        "max_word": max(hist),
        "zero_word_count": hist.get(0, 0),
        "bit_counts": [sum(c for w, c in hist.items() if (w >> b) & 1) for b in range(16)],
    }


def day_share(raw_conf: bytes) -> float:
    a = u16_array(raw_conf)
    hist = collections.Counter(a)
    return sum(c for w, c in hist.items() if w & DAY_BIT) / len(a)


def zlib_ratio(raw: bytes) -> float:
    return round(len(raw) / len(zlib.compress(raw, 6)), 4)


def reject_reason(stats: dict, dshare: float) -> str | None:
    """None if the granule satisfies the per-granule rule, else the reason."""
    if dshare < MIN_DAY_SHARE:
        return f"day_share {dshare:.4f} < {MIN_DAY_SHARE}"
    if stats["spare_bit_count"]:
        return f"spare bits 14/15 set on {stats['spare_bit_count']} words"
    if stats["modal_share"] > MAX_MODAL_SHARE:
        return f"modal_share {stats['modal_share']:.4f} > {MAX_MODAL_SHARE}"
    if stats["distinct_words"] < MIN_DISTINCT:
        return f"distinct_words {stats['distinct_words']} < {MIN_DISTINCT}"
    if stats["high_byte_share"] < MIN_HIGH_SHARE:
        return f"high_byte_share {stats['high_byte_share']:.4f} < {MIN_HIGH_SHARE}"
    return None


# --------------------------------------------------------------- commands
def cmd_validate(path: str, product_name: str) -> None:
    f, root, gattrs = open_product(Path(path))
    s = check_structure(f, root, gattrs)
    if s["product_name"] != product_name:
        raise SystemExit(f"FATAL: product_name {s['product_name']!r} != {product_name!r}")
    out = {"product_name": s["product_name"], "processing_baseline": s["processing_baseline"],
           "source": s["source"], "shape": list(s["shape"]), "chunk_dims": s["chunk_dims"]}
    for key, info in (("cloud_in", s["info"]), ("confidence_in", s["day_info"])):
        entries, _ = f.chunk_index(info["chunk_btree"], 3)
        rows, cols = info["shape"]
        cr, cc = info["chunk_dims"][:2]
        want = (-(-rows // cr)) * (-(-cols // cc))
        if len(entries) != want:
            raise SystemExit(f"FATAL: {len(entries)} {key} chunks, expected {want}")
        out[f"{key}_chunks"] = len(entries)
    print(json.dumps(out, sort_keys=True))


def read_plan(downloads: Path) -> list[dict]:
    with open(downloads / "download_plan.tsv", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def decode_planned(data_root: Path, row: dict) -> tuple[bytes, float, dict]:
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
    conf = read_array(f, s["day_info"])
    nrows, ncols = s["shape"]
    if len(raw) != nrows * ncols * ELEMENT_SIZE or len(conf) != len(raw):
        raise SystemExit("FATAL: assembled size mismatch")
    s["source_file"] = path.relative_to(data_root).as_posix()
    return raw, day_share(conf), s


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
    cells: dict[tuple, list[dict]] = {}
    for row in plan:
        cells.setdefault((row["month"], row["band"]), []).append(row)
    rows, rejected, empty_cells = [], [], []
    for (month, band), cands in cells.items():
        cands.sort(key=lambda r: int(r["rank"]))
        chosen = None
        for row in cands:
            raw, dshare, s = decode_planned(data_root, row)
            stats = word_stats(raw)
            reason = reject_reason(stats, dshare)
            if reason:
                rejected.append({"month": month, "band": band, "item_id": row["item_id"], "rank": int(row["rank"]),
                                 "reason": reason, "day_share": dshare,
                                 **{k: v for k, v in stats.items() if k != "bit_counts"}})
                print(f"reject month={month} band={band} rank={row['rank']} item={row['item_id']} {reason}", flush=True)
                continue
            chosen = (row, raw, dshare, s, stats)
            break
        if chosen is None:
            empty_cells.append(f"{month}/{band}")
            print(f"cell {month}/{band}: no candidate satisfies the rule", flush=True)
            continue
        row, raw, dshare, s, stats = chosen
        nrows, ncols = s["shape"]
        out = out_dir / f"{row['item_id']}.bin"
        out.write_bytes(raw)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "shape": [nrows, ncols],
            "axes": ["rows", "columns"],
            "month": month,
            "band": band,
            "plan_rank": int(row["rank"]),
            "item_id": row["item_id"],
            "start_utc": row["start_utc"],
            "absolute_orbit": int(row["absolute_orbit"]),
            "relative_orbit": int(row["relative_orbit"]),
            "stac_center_lat": float(row["center_lat"]),
            "stac_land_pct": float(row["land_pct"]),
            "stac_cloud_cover_pct": float(row["cloud_cover_pct"]),
            "product_name": s["product_name"],
            "processing_baseline": s["processing_baseline"],
            "processor": s["source"],
            "institution": INSTITUTION,
            "hdf5_chunk_dims": s["chunk_dims"],
            "flag_masks": FLAG_MASKS,
            "flag_meanings": CLOUD_MEANINGS,
            "day_share": dshare,
            "zlib6_ratio": zlib_ratio(raw),
            "source_file": s["source_file"],
            "source_md5": row["md5_hex"],
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        rec.update(stats)
        if rec["value_count"] != nrows * ncols:
            raise SystemExit("FATAL: value_count mismatch")
        rows.append(rec)
        print(f"sample month={month} band={band} rank={row['rank']} item={row['item_id']} shape={nrows}x{ncols} "
              f"lat={float(row['center_lat']):.1f} cloud={float(row['cloud_cover_pct']):.0f} "
              f"distinct={stats['distinct_words']} modal={stats['modal_word']}@{stats['modal_share']:.4f} "
              f"high={stats['high_byte_share']:.4f} zlib={rec['zlib6_ratio']} day={dshare:.4f} "
              f"baseline={s['processing_baseline']}", flush=True)
    if len(rows) < MIN_KEPT:
        raise SystemExit(f"FATAL: only {len(rows)} cells yielded a sample, need >= {MIN_KEPT}")
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate sample content")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    summary = {
        "planned_files": len(plan),
        "cells": len(cells),
        "samples": len(rows),
        "backups_used": sum(1 for r in rows if r["plan_rank"] != 1),
        "rejected": rejected,
        "empty_cells": empty_cells,
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "processing_baselines": sorted({r["processing_baseline"] for r in rows}),
        "processors": sorted({r["processor"] for r in rows}),
        "rule": {"min_day_share": MIN_DAY_SHARE, "max_modal_share": MAX_MODAL_SHARE,
                 "min_distinct_words": MIN_DISTINCT, "min_high_byte_share": MIN_HIGH_SHARE,
                 "spare_bits_must_be_zero": True},
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print("summary " + json.dumps({k: v for k, v in summary.items() if k != "rejected"}, sort_keys=True)
          + f" rejected={len(rejected)}")


# ---------------------------------------------------------------- selftest
def _shuffle(data: bytes, es: int) -> bytes:
    return b"".join(data[lane::es] for lane in range(es))


def _synthetic_file(rows: int, cols: int, cr: int, cc: int, ref: bytes, fanout: int) -> tuple[bytes, int]:
    """Minimal HDF5 byte image: superblock v0 + a two-level v1 raw-data chunk
    B-tree (rank 2 + element dim) + shuffle(2)/deflate chunk payloads."""
    es = ELEMENT_SIZE
    rank = 3
    key_size = 8 + 8 * rank
    chunk_keys = [(r0, c0) for r0 in range(0, rows, cr) for c0 in range(0, cols, cc)]
    payloads = []
    for r0, c0 in chunk_keys:
        buf = bytearray(b"\xAB\xCD" * (cr * cc))   # padding outside the dataset extent
        for r in range(cr):
            for c in range(cc):
                if r0 + r < rows and c0 + c < cols:
                    src = ((r0 + r) * cols + c0 + c) * es
                    buf[(r * cc + c) * es:(r * cc + c + 1) * es] = ref[src:src + es]
        payloads.append(zlib.compress(_shuffle(bytes(buf), es), 1))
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
    rng = random.Random(16)
    filters = [(FILTER_SHUFFLE, 1, (2,)), (FILTER_DEFLATE, 1, (1,))]
    # (a) multi-chunk grid with edge chunks on both axes, two-level B-tree with reversed leaves
    # (b) single chunk covering the whole array (the real flags_in.nc layout)
    for rows, cols, cr, cc, n_chunks in ((23, 17, 8, 6, 9), (12, 15, 12, 15, 1)):
        words = [rng.choice([0, 0, 64, 40, 448, 192, 320, 2112, 8192, 8233, 387])
                 | (rng.getrandbits(14) if rng.random() < 0.2 else 0) for _ in range(rows * cols)]
        ref = struct.pack(f"<{rows * cols}H", *words)
        image, root_addr = _synthetic_file(rows, cols, cr, cc, ref, fanout=4)
        f = H5File(image)
        info = {"layout_class": 2, "shape": (rows, cols), "chunk_dims": (cr, cc, 2), "size": 2,
                "chunk_btree": root_addr, "filters": filters}
        entries, final = f.chunk_index(root_addr, 3)
        assert len(entries) == n_chunks and final == (rows, cols, 2), (len(entries), final)
        got = read_array(f, info)
        assert got == ref, f"synthetic decode mismatch for {rows}x{cols}/{cr}x{cc}"
    # shuffle round trip for 2-byte elements; lane 0 = low bytes
    raw = struct.pack("<4H", 1, 0x0102, 0xFFFE, 0x2041)
    assert unshuffle(_shuffle(raw, 2), 2) == raw
    assert _shuffle(raw, 2) == bytes([1, 2, 0xFE, 0x41, 0, 1, 0xFF, 0x20])
    # filter mask: deflate skipped (bit 1) -> only unshuffle applied
    assert decode_chunk(_shuffle(raw, 2), filters, 0b10, 2, 8) == raw
    # wrong shuffle element size must fail
    try:
        decode_chunk(zlib.compress(raw), [(FILTER_SHUFFLE, 1, (4,)), (FILTER_DEFLATE, 1, (1,))], 0, 2, 8)
    except H5Error:
        pass
    else:
        raise AssertionError("shuffle element size mismatch not detected")
    # missing chunk must fail
    chunks = [((r0, c0), bytes(8 * 6 * 2)) for r0 in range(0, 23, 8) for c0 in range(0, 17, 6)]
    try:
        assemble((23, 17), (8, 6), 2, chunks[1:])
    except H5Error:
        pass
    else:
        raise AssertionError("missing chunk not detected")
    # stats and rule
    st = word_stats(struct.pack("<8H", 0, 0, 0, 0, 0, 0, 256, 0x8001))
    assert st["modal_word"] == 0 and st["modal_count"] == 6 and st["modal_share"] == 0.75
    assert st["high_byte_count"] == 2 and st["spare_bit_count"] == 1 and st["distinct_words"] == 3
    assert st["bit_counts"][0] == 1 and st["bit_counts"][8] == 1 and st["bit_counts"][15] == 1
    assert reject_reason(st, 1.0).startswith("spare")
    good = [0] * 150 + [1 + i for i in range(46)] + [256 + i for i in range(4)]   # modal 0.75, high 0.02
    assert reject_reason(word_stats(struct.pack("<200H", *good)), 0.99) is None
    assert reject_reason(word_stats(struct.pack("<200H", *good)), 0.9899).startswith("day_share")
    assert reject_reason(word_stats(struct.pack("<200H", *([0] * 151 + good[151:]))), 1.0).startswith("modal")
    assert reject_reason(word_stats(struct.pack("<200H", *(good[:196] + [1] * 3 + [256]))), 1.0).startswith("high_byte")
    few = [0] * 50 + [1 + (i % 10) for i in range(45)] + [256 + i for i in range(5)]
    assert reject_reason(word_stats(struct.pack("<100H", *few)), 1.0).startswith("distinct")
    low = [0] * 50 + [1 + i for i in range(49)] + [256]
    assert reject_reason(word_stats(struct.pack("<100H", *low)), 1.0).startswith("high_byte")
    assert day_share(struct.pack("<4H", 1032, 1026, 17416, 2050)) == 0.75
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
