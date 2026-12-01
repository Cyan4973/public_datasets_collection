#!/usr/bin/env python3
"""Sentinel-3 OLCI L2 WFR chl_oc4me.nc reader for the CHL_OC4ME uint8 raster.

Pure standard library.  Commands:

  olci_chl.py validate <chl_oc4me.nc> <expected_product_name>   (download.sh)
  olci_chl.py build --data-root DIR                             (build.sh)
  olci_chl.py selftest                                          (synthetic test)

The HDF5 metadata walk uses scripts/h5lite.py (copied from the accepted
recipe datasets/mpc_sentinel3_sral_sar_ku_waveform_u16).  This module adds
the chunked-dataset decoder: version-1 chunk B-tree leaves -> per-chunk
filter pipeline reversal (deflate via zlib, then HDF5 byte shuffle, a no-op
for 1-byte elements) -> placement of each chunk into a C-order
[rows][columns] array, clipping the padded right/bottom edge chunks.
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

DATASET_ID = "mpc_sentinel3_olci_wfr_chl_oc4me_u8"
SERIES_ID = "olci_wfr_chl_oc4me_log10_code_u8"
VAR = "CHL_OC4ME"
FILL = 255
COLUMNS = 4865
ALLOWED_ROWS = (4090, 4091)
CHUNK_DIMS = (1364, 1622)
FILTER_DEFLATE = 1
FILTER_SHUFFLE = 2
BASELINE = "OL__L2M.003.05.01"
SOURCE = "IPF-OL-2 07.06"
LONG_NAME = "log10 scaled (OC4ME) Algal pigment concentration"
UNITS = "lg(re mg.m-3)"
SCALE = 0.015748031437397003
OFFSET = -2.0
# Missing-value / exclusion policy (identical in verify_chl.py):
MAX_FILL_FRACTION = 0.40   # granules with more 255 fill are excluded whole (structural glint+edge fill is ~10-25%)
MIN_DISTINCT_VALID = 50    # kept granules need >= 50 distinct non-fill codes
MEDIAN_RANGE = (20, 200)   # sanity: open-ocean median code ~0.02..14 mg m-3
MIN_KEPT = 30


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
    if gattrs.get("processing_baseline") != BASELINE:
        raise H5Error(f"processing_baseline {gattrs.get('processing_baseline')!r} != {BASELINE}")
    if gattrs.get("source") != SOURCE:
        raise H5Error(f"source {gattrs.get('source')!r} != {SOURCE}")
    if gattrs.get("institution") != "MAR":
        raise H5Error(f"institution {gattrs.get('institution')!r} != MAR")
    info = describe(f, root[VAR])
    if info["kind"] != "uint" or info["size"] != 1:
        raise H5Error(f"{VAR} is {info['kind']}{info['size'] * 8}, expected uint8")
    shape = info["shape"]
    if len(shape) != 2 or shape[0] not in ALLOWED_ROWS or shape[1] != COLUMNS:
        raise H5Error(f"{VAR} shape {shape} is not [{ALLOWED_ROWS}][{COLUMNS}]")
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != CHUNK_DIMS + (1,):
        raise H5Error(f"{VAR} chunking {info.get('chunk_dims')} != {CHUNK_DIMS}")
    if [fid for fid, _fl, _v in info["filters"]] != [FILTER_SHUFFLE, FILTER_DEFLATE]:
        raise H5Error(f"{VAR} filter pipeline {info['filters']} is not shuffle+deflate")
    attrs = f.attributes(root[VAR])
    if attrs.get("_FillValue") != [FILL]:
        raise H5Error(f"{VAR} _FillValue {attrs.get('_FillValue')!r} != {FILL}")
    if attrs.get("long_name") != LONG_NAME or attrs.get("units") != UNITS:
        raise H5Error(f"{VAR} long_name/units {attrs.get('long_name')!r}/{attrs.get('units')!r}")
    if attrs.get("scale_factor") != [SCALE] or attrs.get("add_offset") != [OFFSET]:
        raise H5Error(f"{VAR} packing {attrs.get('scale_factor')!r}/{attrs.get('add_offset')!r}")
    return {"info": info, "shape": tuple(shape), "processing_baseline": gattrs["processing_baseline"],
            "source": gattrs["source"], "product_name": gattrs.get("product_name"),
            "start_time": gattrs.get("start_time")}


# ------------------------------------------------------------------- stats
def code_stats(raw: bytes) -> dict:
    hist = [raw.count(bytes((v,))) for v in range(256)]
    n = len(raw)
    fill = hist[FILL]
    valid = n - fill
    distinct_valid = sum(1 for v in range(255) if hist[v])
    out = {"fill_count": fill, "fill_fraction": fill / n, "valid_count": valid,
           "distinct_valid_codes": distinct_valid}
    if valid:
        nz = [v for v in range(255) if hist[v]]
        out["min_valid_code"], out["max_valid_code"] = nz[0], nz[-1]
        acc, half = 0, (valid + 1) // 2
        for v in range(255):
            acc += hist[v]
            if acc >= half:
                out["median_valid_code"] = v
                break
        out["mean_valid_code"] = sum(v * hist[v] for v in range(255)) / valid
        out["median_chl_mg_m3"] = 10 ** (SCALE * out["median_valid_code"] + OFFSET)
    return out


def keep_reason(stats: dict) -> str | None:
    """None if the granule is kept, else the exclusion / failure reason."""
    if stats["fill_fraction"] > MAX_FILL_FRACTION:
        return f"fill_fraction {stats['fill_fraction']:.4f} > {MAX_FILL_FRACTION}"
    return None


def check_kept(stats: dict, label: str) -> None:
    if stats["distinct_valid_codes"] < MIN_DISTINCT_VALID:
        raise SystemExit(f"FATAL {label}: only {stats['distinct_valid_codes']} distinct valid codes")
    if not (MEDIAN_RANGE[0] <= stats["median_valid_code"] <= MEDIAN_RANGE[1]):
        raise SystemExit(f"FATAL {label}: median valid code {stats['median_valid_code']} outside {MEDIAN_RANGE}")


# --------------------------------------------------------------- commands
def cmd_validate(path: str, product_name: str) -> None:
    f, root, gattrs = open_product(Path(path))
    s = check_structure(f, root, gattrs)
    if s["product_name"] != product_name:
        raise SystemExit(f"FATAL: product_name {s['product_name']!r} != {product_name!r}")
    entries, _ = f.chunk_index(s["info"]["chunk_btree"], 3)
    if len(entries) != 9:
        raise SystemExit(f"FATAL: {len(entries)} CHL_OC4ME chunks, expected 9")
    print(json.dumps({"product_name": s["product_name"], "processing_baseline": s["processing_baseline"],
                      "source": s["source"], "shape": list(s["shape"]), "chunks": len(entries),
                      "stored_bytes": sum(e[0] for e in entries)}, sort_keys=True))


def read_plan(downloads: Path) -> list[dict]:
    with open(downloads / "download_plan.tsv", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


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
    rows, excluded = [], []
    for row in plan:
        path = downloads / "nc" / (row["item_id"] + ".nc")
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
        if len(raw) != nrows * ncols:
            raise SystemExit("FATAL: assembled size mismatch")
        stats = code_stats(raw)
        reason = keep_reason(stats)
        if reason:
            excluded.append({"item_id": row["item_id"], "reason": reason, **stats})
            print(f"exclude item={row['item_id']} {reason}", flush=True)
            continue
        check_kept(stats, row["item_id"])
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
            "value_count": nrows * ncols,
            "shape": [nrows, ncols],
            "axes": ["rows", "columns"],
            "fill_value": FILL,
            "scale_factor": SCALE,
            "add_offset": OFFSET,
            "decode_formula": "chl_mg_m3 = 10 ** (0.015748031437397003 * code - 2.0) for code != 255",
            "item_id": row["item_id"],
            "platform": row["platform"],
            "start_utc": row["start_utc"],
            "absolute_orbit": int(row["absolute_orbit"]),
            "relative_orbit": int(row["relative_orbit"]),
            "stac_saline_water_pct": float(row["saline_water_pct"]),
            "stac_cloud_cover_pct": float(row["cloud_cover_pct"]),
            "product_name": s["product_name"],
            "processing_baseline": s["processing_baseline"],
            "processor": s["source"],
            "source_file": path.relative_to(data_root).as_posix(),
            "source_md5": row["md5_hex"],
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        rec.update(stats)
        rows.append(rec)
        print(f"sample item={row['item_id']} shape={nrows}x{ncols} fill={stats['fill_fraction']:.4f} "
              f"distinct={stats['distinct_valid_codes']} codes={stats['min_valid_code']}..{stats['max_valid_code']} "
              f"median={stats['median_valid_code']} ({stats['median_chl_mg_m3']:.3f} mg/m3)", flush=True)
    if len(rows) < MIN_KEPT:
        raise SystemExit(f"FATAL: only {len(rows)} granules kept, need >= {MIN_KEPT}")
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for rec in rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    summary = {
        "planned": len(plan),
        "samples": len(rows),
        "excluded": excluded,
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "total_fill": sum(r["fill_count"] for r in rows),
        "processing_baseline": BASELINE,
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    print("summary " + json.dumps({k: v for k, v in summary.items() if k != "excluded"}, sort_keys=True)
          + f" excluded={len(excluded)}")


# ---------------------------------------------------------------- selftest
def _shuffle(data: bytes, es: int) -> bytes:
    return b"".join(data[lane::es] for lane in range(es))


def _synthetic_file(rows: int, cols: int, cr: int, cc: int, ref: bytes, fanout: int) -> tuple[bytes, int]:
    """Minimal HDF5 byte image: superblock v0 + a two-level v1 raw-data chunk
    B-tree (rank 2 + element dim) + shuffle/deflate chunk payloads."""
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
        payloads.append(zlib.compress(_shuffle(bytes(buf), 1), 5))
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

    # leaves of `fanout` chunks each, in reverse order to exercise ordering independence
    groups = [list(range(i, min(i + fanout, len(chunk_keys)))) for i in range(0, len(chunk_keys), fanout)]
    leaf_addrs = []
    for g in groups:
        ents = [((len(payloads[i]), 0, chunk_keys[i] + (0,)), addrs[i]) for i in reversed(g)]
        leaf_addrs.append((pos, chunk_keys[g[0]] + (0,)))
        blob = node(0, ents, (rows, cols, 1))
        image += blob
        pos += len(blob)
    root_addr = pos
    root = node(1, [((0, 0, k), a) for a, k in leaf_addrs], (rows, cols, 1))
    image += root
    struct.pack_into("<Q", image, 40, len(image))   # eof
    return bytes(image), root_addr


def cmd_selftest() -> None:
    import random
    rng = random.Random(11)
    rows, cols, cr, cc = 23, 17, 8, 6    # edge chunks on both axes (like 4090x4865 / 1364x1622)
    ref = bytes(rng.choice([FILL] + list(range(255))) for _ in range(rows * cols))
    image, root_addr = _synthetic_file(rows, cols, cr, cc, ref, fanout=4)
    f = H5File(image)
    info = {"layout_class": 2, "shape": (rows, cols), "chunk_dims": (cr, cc, 1), "size": 1,
            "chunk_btree": root_addr, "filters": [(FILTER_SHUFFLE, 1, (1,)), (FILTER_DEFLATE, 1, (5,))]}
    entries, final = f.chunk_index(root_addr, 3)
    assert len(entries) == 9 and final == (rows, cols, 1), (len(entries), final)
    got = read_array(f, info)
    assert got == ref, "synthetic B-tree/deflate/edge-clip decode mismatch"
    # 2-byte shuffle round trip (not used by CHL_OC4ME but exercised for completeness)
    raw = struct.pack("<4H", 1, 0x0203, 0xFFFE, 4)
    assert unshuffle(_shuffle(raw, 2), 2) == raw
    # filter mask: deflate skipped (bit 1)
    assert decode_chunk(b"\x01\x02\x03\x04", info["filters"], 0b10, 1, 4) == b"\x01\x02\x03\x04"
    # missing chunk must fail
    chunks = [((r0, c0), bytes(cr * cc)) for r0 in range(0, rows, cr) for c0 in range(0, cols, cc)]
    try:
        assemble((rows, cols), (cr, cc), 1, chunks[1:])
    except H5Error:
        pass
    else:
        raise AssertionError("missing chunk not detected")
    # stats and exclusion rule
    st = code_stats(bytes([FILL] * 31 + list(range(60, 129))))
    assert st["fill_count"] == 31 and st["distinct_valid_codes"] == 69 and st["median_valid_code"] == 94
    assert keep_reason(st) is None
    assert keep_reason(code_stats(bytes([FILL] * 41 + [7] * 59))) is not None
    assert keep_reason(code_stats(bytes([FILL] * 40 + [7] * 60))) is None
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
