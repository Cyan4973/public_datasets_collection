#!/usr/bin/env python3
"""GHS-BUILT-V R2023A E2020 1 km (ESRI:54009) tile decoder, builder and verifier.

Pure standard library. Subcommands:

  selftest        synthetic LZW + classic/BigTIFF uint32 round trips (no network, no data)
  check-download  validate range-fetched TIF zip members against pinned metadata
  build           decode every pinned tile to a native-shape little-endian uint32 grid
  verify          independently re-decode (second LZW implementation) and check output

Each downloaded resource is the first member of a producer tile zip (local file
header + deflate stream of the GeoTIFF), fetched with an HTTP range that stops
before the second member (an identical per-tile PDF data-package description).

Producer tiles sit on a 1000x1000-cell lattice of the 1 km Mollweide grid, but
JRC crops tiles touching the data-domain edge to their data extent, so a tile
is W x H with 1 <= W, H <= 1000 (multiples of 100 in practice). The tile is
the natural record and is emitted at its native shape.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import shutil
import struct
import sys
import zlib
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "jrc_ghsl_built_v_e2020_1km_volume_u32"
SERIES_ID = "ghs_built_v_e2020_1km_u32"
MAX_GRID = 1000
NODATA = 0xFFFFFFFF
NODATA_TAG_TEXT = "4294967295"
FILL_EXCLUDE_FRACTION = 0.65  # tiles whose (exact 0 + NoData) share exceeds this are excluded
EXPECTED_TILES = 375
EXPECTED_RANGE_BYTES = 98434895
MIN_KEPT_TILES = 15  # build fails if the fill rule leaves fewer tiles than this
# nondegeneracy floor for kept tiles (checked by verify)
# Nondegeneracy floors scale with the tile's native shape: cropped edge tiles
# (e.g. 300x300) are natural records too, so an absolute 50,000-cell floor
# would contradict the fill rule.
MIN_POSITIVE_FRACTION = 0.25
MIN_POSITIVE_CELLS = 10_000
MIN_DISTINCT = 10_000
CLEAR, EOI = 256, 257

if array("I").itemsize != 4:
    raise SystemExit("array('I') is not 32-bit on this platform")

# --------------------------------------------------------------------------- LZW


def lzw_decode(data: bytes, expected: int) -> bytes:
    """TIFF LZW (MSB-first, 9..12-bit codes, Clear=256, EOI=257, early change).

    Table-of-bytes implementation used by build.sh.
    """
    init = [bytes((i,)) for i in range(256)] + [b"", b""]
    table = init[:]
    out = bytearray()
    width = 9
    bitbuf = 0
    nbits = 0
    pos = 0
    n = len(data)
    prev = None
    while True:
        while nbits < width:
            if pos >= n:
                code = EOI
                break
            bitbuf = (bitbuf << 8) | data[pos]
            pos += 1
            nbits += 8
        else:
            nbits -= width
            code = bitbuf >> nbits
            bitbuf &= (1 << nbits) - 1
        if code == EOI:
            break
        if code == CLEAR:
            table = init[:]
            width = 9
            prev = None
            continue
        size = len(table)
        if prev is None:
            if code >= 256:
                raise ValueError(f"LZW: first code after Clear is {code}")
            entry = table[code]
        else:
            if code < size:
                entry = table[code]
                new = prev + entry[:1]
            elif code == size:
                new = entry = prev + prev[:1]
            else:
                raise ValueError(f"LZW: code {code} beyond table size {size}")
            if size < 4096:
                table.append(new)
                size += 1
                if size == 511:
                    width = 10
                elif size == 1023:
                    width = 11
                elif size == 2047:
                    width = 12
        out += entry
        prev = entry
        if len(out) >= expected:
            break
    return bytes(out)


def lzw_decode_ref(data: bytes, expected: int) -> bytes:
    """Independent TIFF LZW decoder used by verify.sh.

    Prefix/suffix arrays with backward chain walk and an integer bit cursor,
    sharing no code with lzw_decode.
    """
    prefix = [0] * 4096
    suffix = list(range(256)) + [0] * (4096 - 256)
    length = [1] * 256 + [0] * (4096 - 256)
    out = bytearray()
    total_bits = len(data) * 8
    bitpos = 0
    free = 258
    width = 9
    old = -1
    stack = bytearray(4096)
    while bitpos + width <= total_bits:
        byte_index = bitpos >> 3
        chunk = int.from_bytes(data[byte_index:byte_index + 3].ljust(3, b"\0"), "big")
        code = (chunk >> (24 - (bitpos & 7) - width)) & ((1 << width) - 1)
        bitpos += width
        if code == 257:
            break
        if code == 256:
            free = 258
            width = 9
            old = -1
            continue
        if old < 0:
            if code > 255:
                raise ValueError("LZW ref: bad first code")
            out.append(code)
            old = code
            continue
        if code < free:
            cur = code
            first_needed = False
        elif code == free:
            cur = old
            first_needed = True
        else:
            raise ValueError("LZW ref: code beyond table")
        n = length[cur]
        k = n
        c = cur
        while k > 0:
            k -= 1
            stack[k] = suffix[c]
            c = prefix[c]
        first = stack[0]
        out += stack[:n]
        if first_needed:
            out.append(first)
        if free < 4096:
            prefix[free] = old
            suffix[free] = first
            length[free] = length[old] + 1
            free += 1
            if free == 511:
                width = 10
            elif free == 1023:
                width = 11
            elif free == 2047:
                width = 12
        old = code
        if len(out) >= expected:
            break
    return bytes(out)


def lzw_encode(data: bytes) -> bytes:
    """Minimal TIFF LZW encoder, only for the synthetic self-test."""
    codes: list[tuple[int, int]] = []
    width = 9
    table = {bytes((i,)): i for i in range(256)}
    nxt = 258
    codes.append((CLEAR, width))
    w = b""
    for b in data:
        wc = w + bytes((b,))
        if wc in table:
            w = wc
            continue
        codes.append((table[w], width))
        table[wc] = nxt
        nxt += 1
        if nxt == 512:
            width = 10
        elif nxt == 1024:
            width = 11
        elif nxt == 2048:
            width = 12
        if nxt >= 4094:
            codes.append((CLEAR, width))
            table = {bytes((i,)): i for i in range(256)}
            nxt = 258
            width = 9
        w = bytes((b,))
    if w:
        codes.append((table[w], width))
        nxt += 1
        if nxt == 512:
            width = 10
        elif nxt == 1024:
            width = 11
        elif nxt == 2048:
            width = 12
    codes.append((EOI, width))
    acc = 0
    nbits = 0
    out = bytearray()
    for code, wbits in codes:
        acc = (acc << wbits) | code
        nbits += wbits
        while nbits >= 8:
            nbits -= 8
            out.append((acc >> nbits) & 0xFF)
        acc &= (1 << nbits) - 1
    if nbits:
        out.append((acc << (8 - nbits)) & 0xFF)
    return bytes(out)


# --------------------------------------------------------------------------- TIFF

TYPE_FMT = {1: "B", 2: "c", 3: "H", 4: "I", 5: "II", 6: "b", 7: "B", 8: "h", 9: "i",
            10: "ii", 11: "f", 12: "d", 16: "Q", 17: "q", 18: "Q"}
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8,
             16: 8, 17: 8, 18: 8}


def parse_tiff(tif: bytes) -> dict:
    if tif[:2] != b"II":
        raise ValueError("TIFF is not little-endian (II)")
    magic = struct.unpack_from("<H", tif, 2)[0]
    tags: dict[int, object] = {}
    if magic == 42:
        big = False
        ifd = struct.unpack_from("<I", tif, 4)[0]
        count = struct.unpack_from("<H", tif, ifd)[0]
        entry_size, head, inline = 12, 2, 4
    elif magic == 43:
        big = True
        if struct.unpack_from("<HH", tif, 4) != (8, 0):
            raise ValueError("bad BigTIFF header")
        ifd = struct.unpack_from("<Q", tif, 8)[0]
        count = struct.unpack_from("<Q", tif, ifd)[0]
        entry_size, head, inline = 20, 8, 8
    else:
        raise ValueError(f"TIFF magic {magic}")
    for i in range(count):
        off = ifd + head + i * entry_size
        if big:
            tag, ftype, n = struct.unpack_from("<HHQ", tif, off)
            valoff = off + 12
        else:
            tag, ftype, n = struct.unpack_from("<HHI", tif, off)
            valoff = off + 8
        if ftype not in TYPE_SIZE:
            continue
        nbytes = TYPE_SIZE[ftype] * n
        if nbytes > inline:
            valoff = struct.unpack_from("<Q" if big else "<I", tif, valoff)[0]
        raw = tif[valoff:valoff + nbytes]
        if len(raw) != nbytes:
            raise ValueError(f"tag {tag} value outside file")
        if ftype == 2:
            tags[tag] = raw.split(b"\0", 1)[0].decode("ascii", "replace")
        elif ftype in (5, 10):
            tags[tag] = list(struct.unpack("<" + TYPE_FMT[ftype][0] * (2 * n), raw))
        else:
            tags[tag] = list(struct.unpack("<" + TYPE_FMT[ftype] * n, raw))
    return {"bigtiff": big, "tags": tags}


def first(tags: dict, tag: int, default=None):
    v = tags.get(tag)
    if v is None:
        return default
    return v[0] if isinstance(v, list) else v


def tiff_layout(tif: bytes, check_product: bool = True) -> dict:
    info = parse_tiff(tif)
    t = info["tags"]
    width, height = first(t, 256), first(t, 257)
    checks = {
        "1<=ImageWidth<=1000": isinstance(width, int) and 1 <= width <= MAX_GRID,
        "1<=ImageLength<=1000": isinstance(height, int) and 1 <= height <= MAX_GRID,
        "BitsPerSample=32": t.get(258) == [32],
        "Compression=5": first(t, 259) == 5,
        "SamplesPerPixel=1": first(t, 277, 1) == 1,
        "PlanarConfiguration=1": first(t, 284, 1) == 1,
        "Predictor=1": first(t, 317, 1) == 1,
        "SampleFormat=1": t.get(339, [1]) == [1],
        "tiled": 322 in t and 323 in t and 324 in t and 325 in t,
    }
    if check_product:
        scale = t.get(33550)
        checks["GDAL_NODATA=4294967295"] = str(t.get(42113, "")).strip() == NODATA_TAG_TEXT
        checks["ModelPixelScale=1000m"] = bool(scale) and abs(scale[0] - 1000.0) < 1e-6 and abs(scale[1] - 1000.0) < 1e-6
        checks["Mollweide"] = "Mollweide" in str(t.get(34737, ""))
    bad = [k for k, ok in checks.items() if not ok]
    if bad:
        raise ValueError(f"TIFF layout assertions failed: {bad}")
    tw, tl = first(t, 322), first(t, 323)
    across, down = math.ceil(width / tw), math.ceil(height / tl)
    offsets, counts = t[324], t[325]
    if len(offsets) != across * down or len(counts) != across * down:
        raise ValueError(f"tile table size {len(offsets)} != {across}x{down}")
    for o, c in zip(offsets, counts):
        if c <= 0 or o + c > len(tif):
            raise ValueError("tile byte range outside file")
    tie = t.get(33922)
    return {"bigtiff": info["bigtiff"], "width": width, "height": height, "tile_width": tw,
            "tile_length": tl, "across": across, "down": down, "offsets": offsets, "counts": counts,
            "nodata": t.get(42113), "pixel_scale": t.get(33550),
            "origin_x": tie[3] if tie and len(tie) >= 6 else None,
            "origin_y": tie[4] if tie and len(tie) >= 6 else None}


def decode_grid(tif: bytes, decoder, check_product: bool = True) -> tuple[bytes, dict]:
    lay = tiff_layout(tif, check_product)
    w, h, tw, tl = lay["width"], lay["height"], lay["tile_width"], lay["tile_length"]
    row_bytes = w * 4
    frame = bytearray(row_bytes * h)
    block_bytes = tw * tl * 4
    for idx, (off, cnt) in enumerate(zip(lay["offsets"], lay["counts"])):
        by, bx = divmod(idx, lay["across"])
        block = decoder(tif[off:off + cnt], block_bytes)
        if len(block) != block_bytes:
            raise ValueError(f"block {idx}: decoded {len(block)} bytes, expected {block_bytes}")
        x0, y0 = bx * tw, by * tl
        cw, ch = min(tw, w - x0), min(tl, h - y0)
        src_stride = tw * 4
        span = cw * 4
        for r in range(ch):
            d = (y0 + r) * row_bytes + x0 * 4
            s = r * src_stride
            frame[d:d + span] = block[s:s + span]
    if sys.byteorder != "little":
        raise SystemExit("big-endian host not supported")
    if len(frame) != w * h * 4:
        raise ValueError("frame size mismatch")
    return bytes(frame), lay


# --------------------------------------------------------------------------- zip member


def read_member(path: Path, row: dict) -> bytes:
    """Validate a range-fetched zip local header + deflate stream and return the TIF bytes."""
    raw = path.read_bytes()
    if len(raw) != int(row["range_bytes"]):
        raise ValueError(f"{path.name}: {len(raw)} bytes, expected {row['range_bytes']}")
    sig, _ver, _flags, method, _t, _d, crc, csize, usize, fnl, exl = struct.unpack_from("<IHHHHHIIIHH", raw, 0)
    if sig != 0x04034B50:
        raise ValueError(f"{path.name}: no zip local file header")
    name = raw[30:30 + fnl].decode("utf-8", "replace")
    if name != row["tif_member"] or method != 8:
        raise ValueError(f"{path.name}: member {name!r} method {method}")
    if csize != int(row["tif_compressed_bytes"]) or usize != int(row["tif_bytes"]) or f"{crc:08x}" != row["tif_crc32"]:
        raise ValueError(f"{path.name}: local header sizes/CRC differ from pinned central-directory values")
    start = 30 + fnl + exl
    if start + csize > len(raw):
        raise ValueError(f"{path.name}: truncated deflate stream")
    d = zlib.decompressobj(-15)
    tif = d.decompress(raw[start:start + csize]) + d.flush()
    if not d.eof or len(tif) != usize:
        raise ValueError(f"{path.name}: deflate stream incomplete ({len(tif)} of {usize})")
    if f"{zlib.crc32(tif):08x}" != row["tif_crc32"]:
        raise ValueError(f"{path.name}: CRC32 mismatch after inflate")
    return tif


def load_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != EXPECTED_TILES:
        raise SystemExit(f"sources.tsv has {len(rows)} tiles, expected {EXPECTED_TILES}")
    if sum(int(r["range_bytes"]) for r in rows) != EXPECTED_RANGE_BYTES:
        raise SystemExit("sources.tsv range_bytes total changed")
    return rows


# --------------------------------------------------------------------------- stats


def grid_stats(frame: bytes) -> dict:
    """Value statistics on the stored uint32 values.

    min/max are over every stored value (the NoData sentinel 0xFFFFFFFF
    included when present); valid_min/valid_max exclude only NoData.
    """
    vals = array("I")
    vals.frombytes(frame)
    n = len(vals)
    zero = vals.count(0)
    nodata = vals.count(NODATA)
    valid = [v for v in vals if v != NODATA]
    positive = n - zero - nodata
    over16 = sum(1 for v in valid if v > 0xFFFF)
    over24 = sum(1 for v in valid if v > 0xFFFFFF)
    return {
        "value_count": n,
        "zero_count": zero,
        "nodata_count": nodata,
        "zero_fraction": zero / n,
        "nodata_fraction": nodata / n,
        "fill_fraction": (zero + nodata) / n,
        "positive_count": positive,
        "valid_min": min(valid) if valid else None,
        "valid_max": max(valid) if valid else None,
        "positive_min": min((v for v in valid if v), default=None),
        "volume_sum_m3": sum(valid),
        "distinct_values": len(set(vals)),
        "over_u16_fraction": over16 / n,
        "over_u24_fraction": over24 / n,
        "min": min(vals),
        "max": max(vals),
    }


# --------------------------------------------------------------------------- workers


def _build_one(args: tuple) -> dict:
    row, member_path, out_path = args
    tif = read_member(Path(member_path), row)
    frame, lay = decode_grid(tif, lzw_decode)
    st = grid_stats(frame)
    st.update({"tile": row["tile"], "bigtiff": lay["bigtiff"], "width": lay["width"], "height": lay["height"],
               "origin_x": lay["origin_x"], "origin_y": lay["origin_y"],
               "sha256": hashlib.sha256(frame).hexdigest()})
    st["excluded"] = st["fill_fraction"] > FILL_EXCLUDE_FRACTION
    if not st["excluded"]:
        tmp = Path(out_path + ".tmp")
        tmp.write_bytes(frame)
        tmp.replace(out_path)
    return st


def _verify_one(args: tuple) -> dict:
    row, member_path = args
    pinned = row.get("range_sha256")
    if pinned in (None, "", "-"):
        raise ValueError(f"{row['tile']}: range_sha256 not pinned in sources.tsv")
    raw_sha = hashlib.sha256(Path(member_path).read_bytes()).hexdigest()
    if raw_sha != pinned:
        raise ValueError(f"{row['tile']}: fetched range SHA-256 {raw_sha} != pinned {pinned}")
    tif = read_member(Path(member_path), row)
    frame, lay = decode_grid(tif, lzw_decode_ref)
    st = grid_stats(frame)
    st.update({"tile": row["tile"], "width": lay["width"], "height": lay["height"],
               "sha256": hashlib.sha256(frame).hexdigest()})
    return st


def paths(repo_root: Path, data_dir: str) -> dict:
    root = repo_root / data_dir
    return {
        "root": root,
        "members": root / "downloads" / DATASET_ID / "tif_members",
        "filtered": root / "filtered" / DATASET_ID,
        "index": root / "index" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
    }


def member_file(p: dict, row: dict) -> Path:
    return p["members"] / (row["zip_name"][:-4] + ".tif.zipmember")


def workers() -> int:
    return max(1, min(int(os.environ.get("GHSL_WORKERS", "24")), os.cpu_count() or 1))


def cmd_check_download(a) -> None:
    p = paths(Path(a.repo_root), a.data_dir)
    rows = load_sources(Path(a.sources))
    ledger = []
    for row in rows:
        mp = member_file(p, row)
        raw_sha = hashlib.sha256(mp.read_bytes()).hexdigest()
        if row.get("range_sha256") not in (None, "", "-") and row["range_sha256"] != raw_sha:
            raise SystemExit(f"{mp.name}: SHA-256 {raw_sha} != pinned {row['range_sha256']}")
        tif = read_member(mp, row)
        lay = tiff_layout(tif)
        ledger.append((row["tile"], raw_sha, len(tif), "BigTIFF" if lay["bigtiff"] else "TIFF",
                       lay["width"], lay["height"], len(lay["offsets"])))
    out = p["root"] / "downloads" / DATASET_ID / "download_ledger.tsv"
    with out.open("w", encoding="utf-8") as fh:
        fh.write("tile\trange_sha256\ttif_bytes\ttiff_kind\twidth\theight\tblocks\n")
        for rec in ledger:
            fh.write("\t".join(map(str, rec)) + "\n")
    full = sum(1 for r in ledger if r[4] == MAX_GRID and r[5] == MAX_GRID)
    print(f"validated {len(ledger)} TIF members ({full} full 1000x1000, {len(ledger) - full} cropped edge tiles); ledger {out}")


def cmd_build(a) -> None:
    p = paths(Path(a.repo_root), a.data_dir)
    rows = load_sources(Path(a.sources))
    if p["samples"].exists():
        shutil.rmtree(p["samples"])
    for k in ("filtered", "index", "samples"):
        p[k].mkdir(parents=True, exist_ok=True)
    jobs = [(row, str(member_file(p, row)), str(p["samples"] / f"{row['tile']}.bin")) for row in rows]
    with ProcessPoolExecutor(max_workers=workers()) as ex:
        results = list(ex.map(_build_one, jobs, chunksize=4))
    index_rows = []
    excluded = []
    for row, st in zip(rows, results):
        if st["excluded"]:
            excluded.append(st)
            continue
        print(f"{st['tile']}: {st['width']}x{st['height']} zero={st['zero_fraction']:.4f} "
              f"nodata={st['nodata_fraction']:.4f} fill={st['fill_fraction']:.4f} distinct={st['distinct_values']} "
              f">u16={st['over_u16_fraction']:.4f} valid_max={st['valid_max']} kept")
        rel = (p["samples"] / f"{row['tile']}.bin").relative_to(p["root"]).as_posix()
        n = st["value_count"]
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": n * 4, "value_count": n,
            "shape": [st["height"], st["width"]], "axes": ["y_north_to_south", "x_west_to_east"],
            "tile": row["tile"], "source_zip": row["zip_name"], "source_tif_crc32": row["tif_crc32"],
            "origin_x_m": st["origin_x"], "origin_y_m": st["origin_y"],
            "sha256": st["sha256"], "min": st["min"], "max": st["max"],
            "valid_min": st["valid_min"], "valid_max": st["valid_max"], "positive_min": st["positive_min"],
            "nodata_value": NODATA, "nodata_count": st["nodata_count"], "zero_count": st["zero_count"],
            "zero_fraction": round(st["zero_fraction"], 6), "nodata_fraction": round(st["nodata_fraction"], 6),
            "fill_fraction": round(st["fill_fraction"], 6),
            "volume_sum_m3": st["volume_sum_m3"], "distinct_values": st["distinct_values"],
            "over_u16_fraction": round(st["over_u16_fraction"], 6),
            "over_u24_fraction": round(st["over_u24_fraction"], 6),
        })
    print(f"excluded {len(excluded)} tiles with fill > {FILL_EXCLUDE_FRACTION}")
    if len(index_rows) < MIN_KEPT_TILES:
        raise SystemExit(f"only {len(index_rows)} tiles kept after fill exclusion")
    with (p["index"] / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    kept = [st for st in results if not st["excluded"]]
    n_vals = sum(st["value_count"] for st in kept)
    near = sorted((s["fill_fraction"], s["tile"]) for s in excluded)[:15]
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "pinned_tiles": len(rows),
        "kept_tiles": len(kept), "excluded_tiles": len(excluded),
        "fill_exclude_fraction": FILL_EXCLUDE_FRACTION, "total_values": n_vals, "total_bytes": n_vals * 4,
        "kept_full_1000x1000": sum(1 for s in kept if s["width"] == MAX_GRID and s["height"] == MAX_GRID),
        "zero_fraction": sum(s["zero_count"] for s in kept) / n_vals,
        "nodata_fraction": sum(s["nodata_count"] for s in kept) / n_vals,
        "over_u16_fraction": sum(s["over_u16_fraction"] * s["value_count"] for s in kept) / n_vals,
        "over_u24_fraction": sum(s["over_u24_fraction"] * s["value_count"] for s in kept) / n_vals,
        "max_kept_fill_fraction": max(s["fill_fraction"] for s in kept),
        "lowest_excluded_fill_fractions": [{"tile": t, "fill_fraction": round(f, 6)} for f, t in near],
        "per_tile": [{k: s[k] for k in ("tile", "width", "height", "zero_fraction", "nodata_fraction",
                                         "fill_fraction", "distinct_values", "valid_max", "over_u16_fraction",
                                         "volume_sum_m3", "excluded")} for s in results],
    }
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_tile"}, indent=1))


def cmd_verify(a) -> None:
    import tomllib
    p = paths(Path(a.repo_root), a.data_dir)
    rows = load_sources(Path(a.sources))
    manifest = tomllib.loads((Path(a.sources).parent / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    index = [json.loads(l) for l in (p["index"] / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_tile = {r["tile"]: r for r in index}
    if len(by_tile) != len(index):
        raise SystemExit("duplicate tiles in index")
    jobs = [(row, str(member_file(p, row))) for row in rows]
    with ProcessPoolExecutor(max_workers=workers()) as ex:
        results = list(ex.map(_verify_one, jobs, chunksize=4))
    failures = []
    kept = 0
    excluded = 0
    hashes = set()
    total_bytes = 0
    total_values = 0
    for row, st in zip(rows, results):
        tile = row["tile"]
        should_keep = st["fill_fraction"] <= FILL_EXCLUDE_FRACTION
        if should_keep != (tile in by_tile):
            failures.append(f"{tile}: fill {st['fill_fraction']:.4f} but index membership {tile in by_tile}")
            continue
        if not should_keep:
            excluded += 1
            continue
        r = by_tile[tile]
        sp = p["root"] / r["sample_path"]
        data = sp.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        n = st["width"] * st["height"]
        if len(data) != n * 4 or r["value_count"] != n or r["sample_size_bytes"] != len(data) \
                or r["shape"] != [st["height"], st["width"]]:
            failures.append(f"{tile}: size/shape mismatch")
        if sha != st["sha256"] or sha != r["sha256"]:
            failures.append(f"{tile}: sample bytes differ from independent re-decode")
        if r["numeric_kind"] != "uint" or r["bit_width"] != 32 or r["endianness"] != "little" or r["element_size_bytes"] != 4:
            failures.append(f"{tile}: index typing wrong")
        for k in ("min", "max", "valid_min", "valid_max", "nodata_count", "zero_count", "distinct_values"):
            if st[k] != r[k]:
                failures.append(f"{tile}: {k} {r[k]} != recomputed {st[k]}")
        if st["positive_count"] < max(MIN_POSITIVE_CELLS, MIN_POSITIVE_FRACTION * n) \
                or st["distinct_values"] < MIN_DISTINCT \
                or st["valid_min"] == st["valid_max"] or (st["valid_max"] or 0) <= 0xFFFF:
            failures.append(f"{tile}: degenerate grid (positive={st['positive_count']} "
                            f"distinct={st['distinct_values']} valid_max={st['valid_max']})")
        if sha in hashes:
            failures.append(f"{tile}: duplicate sample")
        hashes.add(sha)
        kept += 1
        total_bytes += len(data)
        total_values += n
        print(f"{tile}: ok {st['width']}x{st['height']} fill={st['fill_fraction']:.4f} "
              f"distinct={st['distinct_values']} sha256={sha[:16]}")
    if kept != len(index):
        failures.append(f"index has {len(index)} rows but {kept} verified")
    if series["sample_count"] != kept or series["total_size_bytes"] != total_bytes:
        failures.append(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                        f"!= {kept}/{total_bytes}")
    on_disk = sorted(x.name for x in p["samples"].glob("*"))
    if on_disk != sorted(f"{t}.bin" for t in by_tile):
        failures.append("stray or missing sample files")
    if failures:
        for f in failures:
            print("FAIL", f)
        raise SystemExit(1)
    print(f"verify ok: {kept} tiles kept, {excluded} excluded, {total_values} values, {total_bytes} bytes; "
          f"independent LZW decoder byte-exact")


# --------------------------------------------------------------------------- self-test


def _make_tiff(vals: array, w: int, h: int, tw: int, big: bool, nodata_tag: bool = False) -> bytes:
    across, down = math.ceil(w / tw), math.ceil(h / tw)
    blocks = []
    for by in range(down):
        for bx in range(across):
            buf = array("I", [0]) * (tw * tw)
            for r in range(tw):
                y = by * tw + r
                if y >= h:
                    continue
                for c in range(tw):
                    x = bx * tw + c
                    if x < w:
                        buf[r * tw + c] = vals[y * w + x]
            blocks.append(lzw_encode(buf.tobytes()))
    tags = [(256, 3, [w]), (257, 3, [h]), (258, 3, [32]), (259, 3, [5]), (262, 3, [1]), (277, 3, [1]),
            (284, 3, [1]), (317, 3, [1]), (322, 3, [tw]), (323, 3, [tw]), (339, 3, [1])]
    if nodata_tag:
        tags += [(33550, 12, [1000.0, 1000.0, 0.0]), (34737, 2, None), (42113, 2, None)]
    head = 16 if big else 8
    data = bytearray()
    offsets = []
    pos = head
    for b in blocks:
        offsets.append(pos)
        data += b
        pos += len(b)
    off_type = 16 if big else 4
    tags += [(324, off_type, offsets), (325, off_type, [len(b) for b in blocks])]
    tags.sort(key=lambda x: x[0])
    entry_size, cnt_size, inline = (20, 8, 8) if big else (12, 2, 4)
    ifd_off = pos
    ext_off = ifd_off + cnt_size + entry_size * len(tags) + (8 if big else 4)
    ifd = bytearray(struct.pack("<Q" if big else "<H", len(tags)))
    ext = bytearray()
    for tag, ft, vals_ in tags:
        if ft == 2:
            payload = (b"World_Mollweide|" if tag == 34737 else NODATA_TAG_TEXT.encode()) + b"\0"
            n = len(payload)
        else:
            payload = struct.pack("<" + TYPE_FMT[ft] * len(vals_), *vals_)
            n = len(vals_)
        ifd += struct.pack("<HHQ", tag, ft, n) if big else struct.pack("<HHI", tag, ft, n)
        if len(payload) <= inline:
            ifd += payload.ljust(inline, b"\0")
        else:
            ifd += struct.pack("<Q" if big else "<I", ext_off + len(ext))
            ext += payload
    ifd += b"\0" * (8 if big else 4)
    hdr = (b"II" + struct.pack("<HHHQ", 43, 8, 0, ifd_off)) if big else (b"II" + struct.pack("<HI", 42, ifd_off))
    return bytes(hdr + data + ifd + ext)


def _synthetic(rng, w: int, h: int) -> array:
    vals = array("I", [0]) * (w * h)
    for i in range(w * h):
        r = rng.random()
        if r < 0.3:
            vals[i] = 0
        elif r < 0.35:
            vals[i] = NODATA
        elif r < 0.9:
            vals[i] = rng.randrange(1, 70000)
        else:
            vals[i] = rng.randrange(70000, 25_000_000)
    return vals


def cmd_selftest(_a) -> None:
    import random
    rng = random.Random(20261216)
    cases = [b"", b"A", b"ABABABABABABAB", bytes(range(256)) * 3, bytes(rng.randrange(4) for _ in range(30000)),
             bytes(rng.randrange(256) for _ in range(20000)), b"\0" * 100000, b"\xff" * 70000]
    for c in cases:
        enc = lzw_encode(c)
        for dec in (lzw_decode, lzw_decode_ref):
            got = dec(enc, len(c) if c else 1)
            assert got == c, (dec.__name__, len(c), len(got))
    print(f"lzw round trips ok ({len(cases)} cases, incl. table resets past 4094 entries)")
    # Non-square partial-block rasters, classic and BigTIFF.
    for (w, h) in ((300, 270), (100, 600)):
        vals = _synthetic(rng, w, h)
        for big in (False, True):
            tif = _make_tiff(vals, w, h, 256, big)
            for dec in (lzw_decode, lzw_decode_ref):
                frame, lay = decode_grid(tif, dec, check_product=False)
                assert frame == vals.tobytes(), ("frame mismatch", w, h, big, dec.__name__)
                assert lay["bigtiff"] == big and lay["width"] == w and lay["height"] == h
    print("classic + BigTIFF 300x270 and 100x600 uint32 rasters with padded 256x256 edge blocks decode byte-exact")
    # Full 1000x1000 producer layout: 4x4 blocks, right/bottom edge blocks cropped 256 -> 232.
    w = h = 1000
    vals = array("I", [0]) * (w * h)
    for i in range(0, w * h, 7):
        vals[i] = rng.randrange(1, 30_000_000)
    for i in range(3, w * h, 101):
        vals[i] = NODATA
    tif = _make_tiff(vals, w, h, 256, True, nodata_tag=True)
    for dec in (lzw_decode, lzw_decode_ref):
        frame, lay = decode_grid(tif, dec, check_product=True)
        assert len(frame) == 4_000_000 and frame == vals.tobytes(), dec.__name__
        assert (lay["across"], lay["down"]) == (4, 4)
    st = grid_stats(frame)
    assert st["max"] == NODATA and st["valid_max"] < NODATA and st["value_count"] == 1_000_000
    print("1000x1000 BigTIFF with 4x4 blocks (edge crop 232) decodes to exactly 4,000,000 bytes with both decoders")
    try:
        tiff_layout(_make_tiff(_synthetic(rng, 300, 270), 300, 270, 256, False), check_product=True)
    except ValueError as exc:
        assert "GDAL_NODATA" in str(exc) and "Mollweide" in str(exc)
    else:
        raise AssertionError("product assertions did not fire")
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["selftest", "check-download", "build", "verify"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources", default=str(Path(__file__).resolve().parent.parent / "sources.tsv"))
    a = ap.parse_args()
    {"selftest": cmd_selftest, "check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify}[a.command](a)


if __name__ == "__main__":
    main()
