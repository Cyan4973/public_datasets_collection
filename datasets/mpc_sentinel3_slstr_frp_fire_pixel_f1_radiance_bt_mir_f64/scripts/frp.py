#!/usr/bin/env python3
"""Sentinel-3 SLSTR SL_2_FRP FRP_in.nc: F1_Fire_pixel_radiance extraction.

Subcommands:
  probe <prefix.bin>...                 parse a >= 32 KiB prefix of FRP_in.nc
                                        (fire count, baseline, processor) -> TSV
  span <head.bin> <eof> <n_fires>       from the 64 KiB header: byte range holding the
                                        Day_night and F1 chunks -> "start end_inclusive"
  validate <stem> <product> <eof> <n_fires>
                                        assemble <stem>.head + <stem>.span and run the
                                        full structural + payload validation -> JSON
  selftest                              synthetic checks of the chunk decoder
  build --data-root <dir> --plan <tsv>  emit samples + index + build summary

Partial-file model: download.sh fetches only the first HEAD_BYTES (64 KiB) of
each FRP_in.nc (superblock, root group, fractal heaps, object headers and the
version-1 chunk B-tree leaves of every per-fire variable) plus one byte range
covering the single Day_night chunk and the single F1_Fire_pixel_radiance
chunk (stored adjacently near the end of the per-fire block).  ``assemble``
places both parts at their file offsets in a zero-filled buffer of the exact
file size (HDF5 end-of-file = STAC file:size).  Any metadata the decoder needs
outside the fetched parts would read as zeros and fail an HDF5 signature or
lookup3 checksum check; chunk bytes are protected by zlib's Adler-32 and the
exact inflated length.

Pure standard library.  The HDF5 metadata walk uses scripts/h5lite.py; chunk
decoding (zlib inflate + HDF5 byte-shuffle reversal) lives here.  An
independent decode path lives in scripts/verify_frp.py.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import struct
import sys
import zlib
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import h5lite  # noqa: E402

DATASET_ID = "mpc_sentinel3_slstr_frp_fire_pixel_f1_radiance_bt_mir_f64"
SERIES_ID = "slstr_frp_f1_fire_pixel_radiance_f64"
VARIABLE = "F1_Fire_pixel_radiance"
BASELINE = "FRP_NTC.004.08.02"
PROCESSOR = "IPF-SL-2-FRP 01.09"
TITLE = "SLSTR Level 2 Product, Fire Radiative Power measurement"
UNITS = "W.m-2.sr-1.\u00b5m-1"
LONG_NAME = "Fire pixel radiance computed from F1 brightness Temperature"
MIN_FIRES = 1000
PREFIX_BYTES = 32768
HEAD_BYTES = 65536
MAX_SPAN_BYTES = 2_000_000
FORBIDDEN_ATTRS = ("_FillValue", "missing_value", "scale_factor", "add_offset", "valid_min", "valid_max")
SHUFFLE, DEFLATE = 2, 1


class FrpError(ValueError):
    pass


# --------------------------------------------------------------------- HDF5
class PrefixFile(h5lite.H5File):
    """H5File over the first bytes of a file (no end-of-file check)."""

    def __init__(self, raw: bytes):  # noqa: D401 - deliberately skips the parent check
        self.raw = raw
        self.checked_blocks = 0
        if raw[:8] != h5lite.HDF5_SIGNATURE or raw[8] not in (2, 3) or (raw[9], raw[10]) != (8, 8):
            raise FrpError("not an HDF5 superblock v2/v3 prefix")
        base, extension, self.eof, self.root_addr = struct.unpack_from("<4Q", raw, 12)
        if base != 0 or extension != h5lite.UNDEF:
            raise FrpError("unexpected superblock base/extension")
        self._checksum(0, 44, "superblock")


def unshuffle(data: bytes, element_size: int) -> bytes:
    """Reverse the HDF5 shuffle filter: byte plane k -> byte k of every element."""
    if element_size == 1:
        return bytes(data)
    if len(data) % element_size:
        raise FrpError("shuffled chunk length is not a multiple of the element size")
    count = len(data) // element_size
    out = bytearray(len(data))
    for k in range(element_size):
        out[k::element_size] = data[k * count:(k + 1) * count]
    return bytes(out)


def shuffle(data: bytes, element_size: int) -> bytes:
    """HDF5 shuffle filter (used by the self-test only)."""
    return b"".join(data[k::element_size] for k in range(element_size))


def check_ieee_f64_le(datatype: bytes) -> None:
    """Datatype message must be IEEE 754 binary64 little-endian."""
    klass = datatype[0] & 0x0F
    version = datatype[0] >> 4
    bits = datatype[1] | (datatype[2] << 8) | (datatype[3] << 16)
    size = struct.unpack_from("<I", datatype, 4)[0]
    if klass != 1 or size != 8 or version != 1:
        raise FrpError(f"datatype is not a version-1 8-byte float (class {klass}, size {size}, version {version})")
    if bits & 0x41 != 0:  # bit0 byte order (0 = LE), bit6 VAX order
        raise FrpError("float datatype is not little-endian")
    # Properties: bit offset, precision, exp loc, exp size, mant loc, mant size, bias
    props = struct.unpack_from("<HHBBBBI", datatype, 8)
    if props != (0, 64, 52, 11, 0, 52, 1023) or (bits >> 8) & 0xFF != 63:
        raise FrpError(f"float datatype is not IEEE binary64: props={props} sign={(bits >> 8) & 0xFF}")


def read_single_chunk(h5: h5lite.H5File, info: dict, element_size: int) -> bytes:
    """Inflate + unshuffle the only chunk of a 1-D chunked dataset."""
    (count,) = info["shape"]
    if info["layout_class"] != 2:
        raise FrpError("dataset is not chunked")
    if tuple(info["chunk_dims"]) != (count, element_size):
        raise FrpError(f"chunk dims {info['chunk_dims']} != ({count}, {element_size})")
    filters = [(fid, values) for fid, _flags, values in info["filters"]]
    if [fid for fid, _ in filters] != [SHUFFLE, DEFLATE] or tuple(filters[0][1]) != (element_size,):
        raise FrpError(f"unexpected filter pipeline {info['filters']}")
    entries, final_key = h5.chunk_index(info["chunk_btree"], 2)
    if len(entries) != 1:
        raise FrpError(f"expected exactly one chunk, found {len(entries)}")
    stored, mask, offsets, addr = entries[0]
    if mask != 0 or tuple(offsets) != (0, 0):
        raise FrpError(f"chunk has filter mask {mask} / offsets {offsets}")
    if addr + stored > len(h5.raw):
        raise FrpError("chunk extends past the end of the file")
    plain = zlib.decompress(h5.raw[addr:addr + stored])
    if len(plain) != count * element_size:
        raise FrpError(f"inflated chunk is {len(plain)} bytes, expected {count * element_size}")
    return unshuffle(plain, element_size)


def parse_prefix(raw: bytes) -> dict:
    """Fire count and processing identity from the first >= 32 KiB of FRP_in.nc."""
    h5 = PrefixFile(raw)
    attrs = h5.attributes(h5.root_addr)
    links = h5.links(h5.root_addr)
    if VARIABLE not in links:
        raise FrpError(f"{VARIABLE} link missing")
    shape = h5lite.decode_dataspace(h5.single(h5.messages(links[VARIABLE]), h5lite.MSG_DATASPACE))
    if len(shape) != 1:
        raise FrpError(f"{VARIABLE} is not 1-D: {shape}")
    return {
        "n_fires": shape[0],
        "processing_baseline": str(attrs.get("processing_baseline", "")),
        "source": str(attrs.get("source", "")),
        "product_name": str(attrs.get("product_name", "")),
        "institution": str(attrs.get("institution", "")),
        "eof": h5.eof,
    }


def chunk_span(head: bytes, eof: int, n_fires: int) -> tuple[int, int]:
    """[start, end) of the file region holding the Day_night and F1 chunks."""
    h5 = PrefixFile(head)
    if h5.eof != eof:
        raise FrpError(f"HDF5 end-of-file {h5.eof} != pinned size {eof}")
    links = h5.links(h5.root_addr)
    lo, hi = None, None
    for name, es in ((VARIABLE, 8), ("Day_night", 1)):
        info = h5.dataset(links[name])
        if tuple(info["shape"]) != (n_fires,):
            raise FrpError(f"{name} shape {info['shape']} != pinned ({n_fires},)")
        if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != (n_fires, es):
            raise FrpError(f"{name} is not one chunk of ({n_fires}, {es})")
        entries, _final = h5.chunk_index(info["chunk_btree"], 2)
        if len(entries) != 1:
            raise FrpError(f"{name}: expected one chunk, found {len(entries)}")
        stored, _mask, _offsets, addr = entries[0]
        lo = addr if lo is None else min(lo, addr)
        hi = addr + stored if hi is None else max(hi, addr + stored)
    if hi > eof or hi - lo > MAX_SPAN_BYTES or lo < 0:
        raise FrpError(f"implausible chunk span [{lo}, {hi}) for eof {eof}")
    return lo, hi


def assemble(head: bytes, span: bytes, span_start: int, eof: int) -> bytes:
    """Zero-filled file image of size eof with the fetched parts in place."""
    if len(head) != min(HEAD_BYTES, eof):
        raise FrpError(f"header part is {len(head)} bytes, expected {min(HEAD_BYTES, eof)}")
    if span_start < 0 or span_start + len(span) > eof or not span:
        raise FrpError("chunk span lies outside the file")
    buf = bytearray(eof)
    buf[:len(head)] = head
    buf[span_start:span_start + len(span)] = span
    return bytes(buf)


def load_parts(stem: str, eof: int) -> bytes:
    with open(stem + ".span.json", encoding="utf-8") as handle:
        meta = json.load(handle)
    if meta["eof"] != eof:
        raise FrpError(f"{stem}: span sidecar eof {meta['eof']} != {eof}")
    head = open(stem + ".head", "rb").read()
    span = open(stem + ".span", "rb").read()
    if len(span) != meta["span_end"] - meta["span_start"]:
        raise FrpError(f"{stem}: span part is {len(span)} bytes, sidecar says {meta['span_end'] - meta['span_start']}")
    return assemble(head, span, meta["span_start"], eof)


def decode_file(raw: bytes, product_name: str) -> dict:
    """Validate one complete FRP_in.nc and return the F1 values (LE bytes) and metadata."""
    h5 = h5lite.H5File(raw)
    attrs = h5.attributes(h5.root_addr)
    for key, want in (("processing_baseline", BASELINE), ("source", PROCESSOR), ("title", TITLE),
                      ("product_name", product_name)):
        if str(attrs.get(key, "")) != want:
            raise FrpError(f"global attribute {key}={attrs.get(key)!r}, expected {want!r}")
    institution = str(attrs.get("institution", ""))
    if institution not in ("PS1", "PS2"):
        raise FrpError(f"unexpected institution {institution!r}")
    if institution != {"S3A": "PS1", "S3B": "PS2"}[product_name[:3]]:
        raise FrpError(f"institution {institution} does not match platform {product_name[:3]}")
    links = h5.links(h5.root_addr)
    for name in (VARIABLE, "Day_night", "fires", "BT_MIR"):
        if name not in links:
            raise FrpError(f"link {name} missing")
    info = h5.dataset(links[VARIABLE])
    if len(info["shape"]) != 1:
        raise FrpError("F1 radiance is not 1-D")
    (count,) = info["shape"]
    check_ieee_f64_le(info["datatype"])
    var_attrs = h5.attributes(links[VARIABLE])
    for key in FORBIDDEN_ATTRS:
        if key in var_attrs:
            raise FrpError(f"{VARIABLE} carries unexpected attribute {key}")
    if var_attrs.get("units") != UNITS or var_attrs.get("long_name") != LONG_NAME:
        raise FrpError(f"{VARIABLE} units/long_name changed: {var_attrs.get('units')!r} {var_attrs.get('long_name')!r}")
    fires_shape = h5.dataset(links["fires"])["shape"]
    if tuple(fires_shape) != (count,):
        raise FrpError(f"fires dimension {fires_shape} != F1 shape ({count},)")
    if count < MIN_FIRES:
        raise FrpError(f"only {count} fires (< {MIN_FIRES})")
    data = read_single_chunk(h5, info, 8)
    values = array("d")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    bad = [i for i, v in enumerate(values) if not (math.isfinite(v) and v > 0.0)]
    if bad:
        raise FrpError(f"{len(bad)} non-finite or non-positive F1 radiances (first index {bad[0]})")
    dn_info = h5.dataset(links["Day_night"])
    dn_dt = dn_info["datatype"]
    if dn_dt[0] & 0x0F != 0 or struct.unpack_from("<I", dn_dt, 4)[0] != 1 or tuple(dn_info["shape"]) != (count,):
        raise FrpError("Day_night is not a uint8/int8 vector over fires")
    day_night = read_single_chunk(h5, dn_info, 1)
    if set(day_night) - {0, 1}:
        raise FrpError("Day_night holds values other than 0/1")
    return {
        "data": data,
        "values": values,
        "count": count,
        "n_day": sum(day_night),
        "institution": institution,
        "processing_baseline": BASELINE,
        "source": PROCESSOR,
        "creation_time": str(attrs.get("creation_time", "")),
    }


# ---------------------------------------------------------------- self-test
def _selftest() -> None:
    import random

    rng = random.Random(20261225)
    # 1. shuffle / unshuffle round trip on awkward lengths
    for n in (1, 7, 1000, 4937):
        raw = bytes(rng.getrandbits(8) for _ in range(8 * n))
        assert unshuffle(shuffle(raw, 8), 8) == raw
    # 2. a synthetic one-leaf version-1 chunk B-tree + shuffle(8)+deflate chunk
    values = [0.2080717944000001 * (1.0 + rng.random() * 70.0) for _ in range(1234)]
    plain = struct.pack(f"<{len(values)}d", *values)
    chunk = zlib.compress(shuffle(plain, 8), 2)
    tree_addr = 64
    node = bytearray(b"TREE" + bytes([1, 0]) + struct.pack("<H", 1) + struct.pack("<QQ", h5lite.UNDEF, h5lite.UNDEF))
    chunk_addr = tree_addr + len(node) + 2 * (8 + 16) + 8
    node += struct.pack("<II", len(chunk), 0) + struct.pack("<2Q", 0, 0) + struct.pack("<Q", chunk_addr)
    node += struct.pack("<II", 0, 0) + struct.pack("<2Q", len(values), 0)
    blob = bytes(64) + bytes(node)
    blob += bytes(chunk_addr - len(blob)) + chunk

    class Stub(h5lite.H5File):
        def __init__(self, raw):
            self.raw = raw
            self.checked_blocks = 0

    stub = Stub(blob)
    info = {"shape": (len(values),), "layout_class": 2, "chunk_dims": (len(values), 8),
            "filters": [(SHUFFLE, 1, (8,)), (DEFLATE, 1, (2,))], "chunk_btree": tree_addr}
    out = read_single_chunk(stub, info, 8)
    assert out == plain, "chunk decode mismatch"
    # 3. failure modes: wrong shuffle size, wrong chunk dims, wrong filter order, filter mask set
    for bad in ({"filters": [(SHUFFLE, 1, (4,)), (DEFLATE, 1, (2,))]},
                {"chunk_dims": (len(values) - 1, 8)},
                {"filters": [(DEFLATE, 1, (2,)), (SHUFFLE, 1, (8,))]}):
        try:
            read_single_chunk(stub, {**info, **bad}, 8)
        except FrpError:
            pass
        else:
            raise AssertionError(f"accepted bad layout {bad}")
    masked = bytearray(blob)
    struct.pack_into("<I", masked, tree_addr + 24 + 4, 1)
    try:
        read_single_chunk(Stub(bytes(masked)), info, 8)
    except FrpError:
        pass
    else:
        raise AssertionError("accepted a chunk with a filter mask")
    # 4. datatype check: IEEE LE binary64 accepted, BE and f32 rejected
    good = bytes([0x11, 0x20, 0x3F, 0x00]) + struct.pack("<I", 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
    check_ieee_f64_le(good)
    for bad in (bytes([0x11, 0x21, 0x3F, 0x00]) + good[4:],
                good[:4] + struct.pack("<I", 4) + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)):
        try:
            check_ieee_f64_le(bad)
        except FrpError:
            pass
        else:
            raise AssertionError("accepted a non-binary64-LE datatype")
    print("selftest ok: shuffle round trip, one-leaf v1 chunk B-tree decode, layout/filter/mask/datatype rejections")


# -------------------------------------------------------------------- build
def read_plan(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def stats(values: array) -> dict:
    return {
        "min": min(values),
        "max": max(values),
        "distinct_count": len(set(values)),
        "float32_exact_count": sum(1 for v in values if struct.unpack("<f", struct.pack("<f", v))[0] == v),
    }


def build(data_root: str, plan_path: str) -> None:
    plan = read_plan(plan_path)
    nc_dir = os.path.join(data_root, "downloads", DATASET_ID, "parts")
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (sample_dir, index_dir, filtered_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(sample_dir, name))
    rows = []
    for entry in plan:
        raw = load_parts(os.path.join(nc_dir, entry["item_id"]), int(entry["size_bytes"]))
        product = entry["url"].rsplit("/", 2)[1]
        dec = decode_file(raw, product)
        if dec["count"] != int(entry["n_fires"]):
            raise FrpError(f"{entry['item_id']}: {dec['count']} fires, discovery recorded {entry['n_fires']}")
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, entry["item_id"] + ".bin")
        with open(os.path.join(data_root, rel), "wb") as handle:
            handle.write(dec["data"])
        st = stats(dec["values"])
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(dec["data"]),
            "value_count": dec["count"],
            "item_id": entry["item_id"],
            "slot": entry["slot"],
            "platform": entry["item_id"][:3],
            "institution": dec["institution"],
            "start_utc": entry["start_utc"],
            "orbit_state": entry["orbit_state"],
            "relative_orbit": int(entry["relative_orbit"]),
            "footprint_centre_lon": float(entry["centre_lon"]),
            "footprint_centre_lat": float(entry["centre_lat"]),
            "n_day_fires": dec["n_day"],
            "n_night_fires": dec["count"] - dec["n_day"],
            "processing_baseline": dec["processing_baseline"],
            "processor": dec["source"],
            "stac_file_checksum_md5": entry["md5_hex"],
            "source_url": entry["url"],
            "sha256": hashlib.sha256(dec["data"]).hexdigest(),
            **st,
        })
        print(f"sample {entry['item_id']} slot={entry['slot']} fires={dec['count']} day={dec['n_day']} "
              f"min={st['min']!r} max={st['max']!r} distinct={st['distinct_count']}")
    with open(os.path.join(index_dir, "samples.jsonl.tmp"), "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.tmp"), os.path.join(index_dir, "samples.jsonl"))
    total_values = sum(r["value_count"] for r in rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": total_values,
        "total_size_bytes": 8 * total_values,
        "median_values": sorted(r["value_count"] for r in rows)[len(rows) // 2],
        "per_slot": {s: sum(1 for r in rows if r["slot"] == s) for s in sorted({r["slot"] for r in rows})},
        "platforms": {p: sum(1 for r in rows if r["platform"] == p) for p in ("S3A", "S3B")},
        "orbit_states": {o: sum(1 for r in rows if r["orbit_state"] == o) for o in ("ascending", "descending")},
        "day_fire_fraction": sum(r["n_day_fires"] for r in rows) / total_values,
        "processing_baseline": BASELINE,
        "processor": PROCESSOR,
    }
    with open(os.path.join(filtered_dir, "build_summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
    print("build summary " + json.dumps(summary, sort_keys=True))


# --------------------------------------------------------------------- main
def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("probe")
    p.add_argument("files", nargs="+")
    sp = sub.add_parser("span")
    sp.add_argument("head")
    sp.add_argument("eof", type=int)
    sp.add_argument("n_fires", type=int)
    v = sub.add_parser("validate")
    v.add_argument("stem")
    v.add_argument("product")
    v.add_argument("eof", type=int)
    v.add_argument("n_fires", type=int)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--plan", required=True)
    args = parser.parse_args()
    if args.cmd == "probe":
        for path in args.files:
            item = os.path.basename(path).rsplit(".", 1)[0]
            try:
                info = parse_prefix(open(path, "rb").read())
                print("\t".join([item, str(info["n_fires"]), info["processing_baseline"], info["source"],
                                 info["institution"], info["product_name"], str(info["eof"])]))
            except (FrpError, h5lite.H5Error, struct.error, KeyError, IndexError, UnicodeDecodeError) as exc:
                print("\t".join([item, "ERR", str(exc).replace("\t", " ")[:120], "", "", "", ""]))
    elif args.cmd == "span":
        lo, hi = chunk_span(open(args.head, "rb").read(), args.eof, args.n_fires)
        print(f"{lo} {hi - 1}")
    elif args.cmd == "validate":
        dec = decode_file(load_parts(args.stem, args.eof), args.product)
        if dec["count"] != args.n_fires:
            raise FrpError(f"{dec['count']} fires, pinned {args.n_fires}")
        print(json.dumps({"fires": dec["count"], "day_fires": dec["n_day"], "institution": dec["institution"],
                          "processing_baseline": dec["processing_baseline"], "processor": dec["source"],
                          "creation_time": dec["creation_time"]}, sort_keys=True))
    elif args.cmd == "selftest":
        _selftest()
    elif args.cmd == "build":
        build(args.data_root, args.plan)


if __name__ == "__main__":
    main()
