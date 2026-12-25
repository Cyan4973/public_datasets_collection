#!/usr/bin/env python3
"""Independent verification of the SLSTR FRP F1 fire-pixel radiance samples.

Does not import frp.py.  For every pinned granule (granules.tsv) it re-assembles
the fetched parts of FRP_in.nc (64 KiB header + Day_night/F1 chunk span) into
a zero-filled image of the pinned file size with its own code, resolves
F1_Fire_pixel_radiance and Day_night through h5lite's *creation-order* link
index (the build uses the name index), re-checks the global processing
identity and the dataset messages here, walks the version-1 chunk B-tree with
its own reader, inflates the single chunk with a streaming zlib decompressor
and checks the emitted sample against the *shuffled* chunk bytes: byte lane k
(k = 0..7) of the sample's little-endian doubles must equal the k-th shuffle
plane.  This is the inverse direction of the build's unshuffle and shares no
code with it.  Values are re-read from the sample through
memoryview.cast('d') (little-endian host asserted): every value must be
finite and > 0 (missing-value policy: none allowed); min/max/distinct/
float32-exact counts, Day_night counts, sha256 and every index field are
recomputed; series-level degeneracy checks and manifest/build-summary totals
close the run.

Usage: verify_frp.py --data-root DIR --manifest manifest.toml --plan granules.tsv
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
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5File, decode_dataspace  # noqa: E402  (metadata walk only)

DATASET_ID = "mpc_sentinel3_slstr_frp_fire_pixel_f1_radiance_bt_mir_f64"
SERIES_ID = "slstr_frp_f1_fire_pixel_radiance_f64"
IDENTITY = {"processing_baseline": "FRP_NTC.004.08.02", "source": "IPF-SL-2-FRP 01.09",
            "title": "SLSTR Level 2 Product, Fire Radiative Power measurement"}
MIN_FIRES = 1000
MIN_DISTINCT_SHARE = 0.10
MAX_TOTAL_BYTES = 1_000_000_000
REQUIRED_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                 "element_size_bytes", "sample_size_bytes", "value_count", "float_format")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def message_payloads(f: H5File, addr: int, mtype: int) -> list[bytes]:
    return [payload for kind, _flags, payload in f.messages(addr) if kind == mtype]


def single_chunk_planes(f: H5File, addr: int, count: int, es: int, name: str) -> list[bytes]:
    """Return the es shuffle planes of the only chunk of a 1-D dataset."""
    layout = message_payloads(f, addr, 0x08)
    if len(layout) != 1 or layout[0][0] != 3 or layout[0][1] != 2 or layout[0][2] != 2:
        fail(f"{name}: layout is not a v3 chunked rank-2 (incl. element) layout")
    btree = struct.unpack_from("<Q", layout[0], 3)[0]
    dims = struct.unpack_from("<2I", layout[0], 11)
    if dims != (count, es):
        fail(f"{name}: chunk dims {dims} != ({count}, {es})")
    pipeline = message_payloads(f, addr, 0x0B)
    if len(pipeline) != 1:
        fail(f"{name}: no single filter pipeline")
    raw_pipe = pipeline[0]
    ids = []
    if raw_pipe[0] == 2:
        pos = 2
        for _ in range(raw_pipe[1]):
            fid, flags, nvals = struct.unpack_from("<HHH", raw_pipe, pos)
            if fid >= 256:
                fail(f"{name}: unexpected named filter {fid}")
            vals = struct.unpack_from(f"<{nvals}I", raw_pipe, pos + 6)
            ids.append((fid, vals))
            pos += 6 + 4 * nvals
    elif raw_pipe[0] == 1:
        pos = 8
        for _ in range(raw_pipe[1]):
            fid, name_len, flags, nvals = struct.unpack_from("<4H", raw_pipe, pos)
            pos += 8 + ((name_len + 7) & ~7)
            vals = struct.unpack_from(f"<{nvals}I", raw_pipe, pos)
            pos += 4 * nvals + (4 if nvals % 2 else 0)
            ids.append((fid, vals))
    else:
        fail(f"{name}: filter pipeline version {raw_pipe[0]}")
    if [i for i, _ in ids] != [2, 1] or ids[0][1] != (es,):
        fail(f"{name}: filters {ids} are not shuffle({es}) + deflate")
    raw = f.raw
    if raw[btree:btree + 4] != b"TREE" or raw[btree + 4] != 1 or raw[btree + 5] != 0:
        fail(f"{name}: chunk index root is not a leaf raw-data TREE node")
    used = struct.unpack_from("<H", raw, btree + 6)[0]
    if used != 1:
        fail(f"{name}: {used} chunks, expected 1")
    stored, mask, off0, off1, caddr = struct.unpack_from("<IIQQQ", raw, btree + 24)
    if mask or off0 or off1:
        fail(f"{name}: chunk mask/offset {mask} {off0} {off1}")
    inflater = zlib.decompressobj()
    plain = bytearray()
    pos = caddr
    end = caddr + stored
    if end > len(raw):
        fail(f"{name}: chunk past end of file")
    while pos < end:
        plain += inflater.decompress(raw[pos:min(end, pos + 4096)])
        pos += 4096
    plain += inflater.flush()
    if not inflater.eof or inflater.unused_data or len(plain) != count * es:
        fail(f"{name}: inflated chunk {len(plain)} bytes, expected {count * es} (eof={inflater.eof})")
    return [bytes(plain[k * count:(k + 1) * count]) for k in range(es)]


def assemble_parts(stem: Path, size: int) -> bytes:
    meta = json.loads(Path(f"{stem}.span.json").read_text(encoding="utf-8"))
    head = Path(f"{stem}.head").read_bytes()
    span = Path(f"{stem}.span").read_bytes()
    start, end = meta["span_start"], meta["span_end"]
    if meta["eof"] != size or len(head) != min(65536, size) or len(span) != end - start or not 0 < start < end <= size:
        fail(f"{stem.name}: parts do not match the pinned file size {size}")
    image = bytearray(size)
    image[0:len(head)] = head
    image[start:end] = span
    return bytes(image)


def check_granule(stem: Path, product: str, size: int) -> tuple[list[bytes], int, int]:
    f = H5File(assemble_parts(stem, size))
    gattrs = f.attributes(f.root_addr)
    for key, want in IDENTITY.items():
        if gattrs.get(key) != want:
            fail(f"{stem.name}: {key}={gattrs.get(key)!r}, expected {want!r}")
    if gattrs.get("product_name") != product:
        fail(f"{stem.name}: product_name {gattrs.get('product_name')!r} != {product}")
    links = f.links(f.root_addr, index="creation_order")
    addr = links.get("F1_Fire_pixel_radiance")
    if addr is None or "Day_night" not in links:
        fail(f"{stem.name}: F1_Fire_pixel_radiance or Day_night missing")
    shape = decode_dataspace(message_payloads(f, addr, 0x01)[0])
    if len(shape) != 1 or shape[0] < MIN_FIRES:
        fail(f"{stem.name}: F1 shape {shape}")
    count = shape[0]
    dt = message_payloads(f, addr, 0x03)[0]
    if (dt[0] & 0x0F) != 1 or (dt[1] & 0x01) != 0 or struct.unpack_from("<I", dt, 4)[0] != 8:
        fail(f"{stem.name}: F1 is not little-endian float64")
    attrs = f.attributes(addr)
    for key in ("_FillValue", "missing_value", "scale_factor", "add_offset"):
        if key in attrs:
            fail(f"{stem.name}: F1 carries {key}")
    planes = single_chunk_planes(f, addr, count, 8, f"{stem.name}:F1")
    dn_addr = links["Day_night"]
    if decode_dataspace(message_payloads(f, dn_addr, 0x01)[0]) != (count,):
        fail(f"{stem.name}: Day_night shape differs")
    day_night = single_chunk_planes(f, dn_addr, count, 1, f"{stem.name}:Day_night")[0]
    if set(day_night) - {0, 1}:
        fail(f"{stem.name}: Day_night values {sorted(set(day_night))}")
    return planes, count, sum(day_night)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--plan", required=True)
    args = ap.parse_args()
    if sys.byteorder != "little":
        fail("verification assumes a little-endian host for memoryview.cast('d')")
    root = Path(args.data_root)
    plan = list(csv.DictReader(open(args.plan, encoding="utf-8"), delimiter="\t"))
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(plan):
        fail(f"index has {len(rows)} rows, plan has {len(plan)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected = sorted(f"{p['item_id']}.bin" for p in plan)
    if on_disk != expected:
        fail(f"sample directory holds {len(on_disk)} files, expected exactly the {len(expected)} planned samples")
    parts_dir = root / "downloads" / DATASET_ID / "parts"
    total_values = 0
    total_bytes = 0
    total_day = 0
    global_min, global_max = math.inf, -math.inf
    sample_shas = set()
    for entry, row in zip(plan, rows):
        for key in REQUIRED_KEYS:
            if key not in row:
                fail(f"index row for {entry['item_id']} lacks {key}")
        want_path = f"samples/{DATASET_ID}/{SERIES_ID}/{entry['item_id']}.bin"
        if row["sample_path"] != want_path or row["item_id"] != entry["item_id"]:
            fail(f"index row order/path mismatch at {entry['item_id']}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["float_format"]) != (DATASET_ID, SERIES_ID, "float", 64, "little", 8,
                                                                    "ieee754"):
            fail(f"index typing fields wrong for {entry['item_id']}")
        product = entry["url"].rsplit("/", 2)[1]
        planes, count, n_day = check_granule(parts_dir / entry["item_id"], product, int(entry["size_bytes"]))
        sample = (root / want_path).read_bytes()
        if len(sample) != 8 * count:
            fail(f"{entry['item_id']}: sample has {len(sample)} bytes, expected {8 * count}")
        for k in range(8):
            if sample[k::8] != planes[k]:
                fail(f"{entry['item_id']}: byte lane {k} differs from shuffle plane {k}")
        values = memoryview(sample).cast("d")
        bad = sum(1 for v in values if not (math.isfinite(v) and v > 0.0))
        if bad:
            fail(f"{entry['item_id']}: {bad} non-finite or non-positive values")
        distinct = len(set(values))
        f32_exact = sum(1 for v in values if struct.unpack("<f", struct.pack("<f", v))[0] == v)
        vmin, vmax = min(values), max(values)
        if distinct < MIN_DISTINCT_SHARE * count or vmin == vmax:
            fail(f"{entry['item_id']}: degenerate sample (distinct {distinct} of {count})")
        recomputed = {
            "value_count": count, "sample_size_bytes": 8 * count, "min": vmin, "max": vmax,
            "distinct_count": distinct, "float32_exact_count": f32_exact, "n_day_fires": n_day,
            "n_night_fires": count - n_day, "sha256": hashlib.sha256(sample).hexdigest(),
            "platform": entry["item_id"][:3], "slot": entry["slot"], "stac_file_checksum_md5": entry["md5_hex"],
            "orbit_state": entry["orbit_state"], "start_utc": entry["start_utc"],
            "institution": {"S3A": "PS1", "S3B": "PS2"}[entry["item_id"][:3]],
            "processing_baseline": IDENTITY["processing_baseline"], "processor": IDENTITY["source"],
        }
        for key, value in recomputed.items():
            if row.get(key) != value:
                fail(f"{entry['item_id']}: index {key}={row.get(key)!r}, recomputed {value!r}")
        if int(entry["n_fires"]) != count:
            fail(f"{entry['item_id']}: plan n_fires {entry['n_fires']} != {count}")
        if recomputed["sha256"] in sample_shas:
            fail(f"{entry['item_id']}: duplicate sample content")
        sample_shas.add(recomputed["sha256"])
        total_values += count
        total_bytes += len(sample)
        total_day += n_day
        global_min, global_max = min(global_min, vmin), max(global_max, vmax)
    if total_bytes > MAX_TOTAL_BYTES:
        fail(f"total bytes {total_bytes} exceed the cap")
    summary = json.loads((root / "filtered" / DATASET_ID / "build_summary.json").read_text(encoding="utf-8"))
    if (summary["sample_count"], summary["total_values"], summary["total_size_bytes"]) != \
            (len(rows), total_values, total_bytes):
        fail("build summary totals differ from the recomputed totals")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals differ: realized samples={len(rows)} bytes={total_bytes}")
    median = sorted(r["value_count"] for r in rows)[len(rows) // 2]
    print(json.dumps({"verified_samples": len(rows), "total_values": total_values, "total_bytes": total_bytes,
                      "median_values": median, "day_fire_fraction": round(total_day / total_values, 4),
                      "min": global_min, "max": global_max}, sort_keys=True))


if __name__ == "__main__":
    main()
