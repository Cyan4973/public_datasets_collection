#!/usr/bin/env python3
"""GHS-POP R2023A E2020 1 km (ESRI:54009) tile decoder, builder and verifier.

Pure standard library. Subcommands:

  selftest        synthetic LZW + classic/BigTIFF round trips (no network, no data)
  check-download  validate range-fetched TIF zip members against pinned metadata
  build           decode every pinned tile to a 1000x1000 little-endian float64 grid
  verify          independently re-decode (second LZW implementation) and check output

Each downloaded resource is the first member of a producer tile zip (local file
header + deflate stream of the GeoTIFF), fetched with an HTTP range that stops
before the second member (an identical per-tile PDF data-package description).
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

DATASET_ID = "jrc_ghsl_pop_e2020_1km_population_grid_f64"
SERIES_ID = "ghs_pop_e2020_1km_f64"
GRID = 1000
NODATA = -200.0
FILL_EXCLUDE_FRACTION = 0.65  # tiles whose (exact 0 + NoData) share exceeds this are excluded
EXPECTED_TILES = 80
MIN_KEPT_TILES = 20  # build fails if the fill rule leaves fewer tiles than this
CLEAR, EOI = 256, 257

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


def tiff_layout(tif: bytes, grid: int = GRID, check_product: bool = True) -> dict:
    info = parse_tiff(tif)
    t = info["tags"]
    width, height = first(t, 256), first(t, 257)
    bits = t.get(258)
    checks = {
        "ImageWidth": grid is None or width == grid,
        "ImageLength": grid is None or height == grid,
        "BitsPerSample=64": bits == [64],
        "Compression=5": first(t, 259) == 5,
        "SamplesPerPixel=1": first(t, 277, 1) == 1,
        "PlanarConfiguration=1": first(t, 284, 1) == 1,
        "Predictor=1": first(t, 317, 1) == 1,
        "SampleFormat=3": t.get(339) == [3],
        "tiled": 322 in t and 323 in t and 324 in t and 325 in t,
    }
    if check_product:
        scale = t.get(33550)
        checks["GDAL_NODATA=-200"] = str(t.get(42113, "")).strip() in ("-200", "-200.0")
        checks["ModelPixelScale=1000m"] = bool(scale) and abs(scale[0] - 1000.0) < 1e-6 and abs(scale[1] - 1000.0) < 1e-6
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
    return {"bigtiff": info["bigtiff"], "width": width, "height": height, "tile_width": tw,
            "tile_length": tl, "across": across, "down": down, "offsets": offsets, "counts": counts,
            "nodata": t.get(42113), "pixel_scale": t.get(33550)}


def decode_grid(tif: bytes, decoder, grid: int = GRID, check_product: bool = True) -> tuple[bytes, dict]:
    lay = tiff_layout(tif, grid, check_product)
    w, h, tw, tl = lay["width"], lay["height"], lay["tile_width"], lay["tile_length"]
    row_bytes = w * 8
    frame = bytearray(row_bytes * h)
    block_bytes = tw * tl * 8
    for idx, (off, cnt) in enumerate(zip(lay["offsets"], lay["counts"])):
        by, bx = divmod(idx, lay["across"])
        block = decoder(tif[off:off + cnt], block_bytes)
        if len(block) != block_bytes:
            raise ValueError(f"block {idx}: decoded {len(block)} bytes, expected {block_bytes}")
        x0, y0 = bx * tw, by * tl
        cw, ch = min(tw, w - x0), min(tl, h - y0)
        src_stride = tw * 8
        span = cw * 8
        for r in range(ch):
            d = (y0 + r) * row_bytes + x0 * 8
            s = r * src_stride
            frame[d:d + span] = block[s:s + span]
    if sys.byteorder != "little":
        raise SystemExit("big-endian host not supported")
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
    return rows


def tile_key(row: dict) -> str:
    return row["tile"]  # e.g. R4_C19


# --------------------------------------------------------------------------- stats


def grid_stats(frame: bytes) -> dict:
    vals = array("d")
    vals.frombytes(frame)
    zero = nodata = 0
    bad = 0
    vmin = math.inf
    vmax = -math.inf
    total = 0.0
    for v in vals:
        if v == 0.0:
            zero += 1
        elif v == NODATA:
            nodata += 1
        elif v > 0.0 and v < math.inf:
            if v < vmin:
                vmin = v
            if v > vmax:
                vmax = v
            total += v
        else:
            bad += 1
    f32 = array("f", vals)
    pos_exact = 0
    for a, b in zip(vals, f32):
        if a == b and a > 0.0:
            pos_exact += 1
    n = len(vals)
    positive = n - zero - nodata - bad
    return {
        "value_count": n,
        "zero_fraction": zero / n,
        "nodata_fraction": nodata / n,
        "fill_fraction": (zero + nodata) / n,
        "invalid_values": bad,
        "positive_count": positive,
        "positive_min": vmin if positive else None,
        "positive_max": vmax if positive else None,
        "population_sum": total,
        "distinct_values": len(set(vals)),
        "positive_f32_exact_fraction": (pos_exact / positive) if positive else None,
        "all_f32_exact_fraction": (pos_exact + zero + nodata) / n,
        "min": min(vals),
        "max": max(vals),
    }


# --------------------------------------------------------------------------- workers


def _build_one(args: tuple) -> dict:
    row, member_path, out_path = args
    tif = read_member(Path(member_path), row)
    frame, lay = decode_grid(tif, lzw_decode)
    st = grid_stats(frame)
    st.update({"tile": tile_key(row), "bigtiff": lay["bigtiff"], "sha256": hashlib.sha256(frame).hexdigest()})
    if st["invalid_values"]:
        raise ValueError(f"{row['tile']}: {st['invalid_values']} values outside {{-200}} U [0, inf)")
    st["excluded"] = st["fill_fraction"] > FILL_EXCLUDE_FRACTION
    if not st["excluded"]:
        tmp = Path(out_path + ".tmp")
        tmp.write_bytes(frame)
        tmp.replace(out_path)
    return st


def _verify_one(args: tuple) -> dict:
    row, member_path = args
    tif = read_member(Path(member_path), row)
    frame, lay = decode_grid(tif, lzw_decode_ref)
    st = grid_stats(frame)
    st.update({"tile": tile_key(row), "sha256": hashlib.sha256(frame).hexdigest()})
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
        ledger.append((row["tile"], raw_sha, len(tif), "BigTIFF" if lay["bigtiff"] else "TIFF", len(lay["offsets"])))
        print(f"ok {row['tile']} range_sha256={raw_sha} tif_bytes={len(tif)} "
              f"{'BigTIFF' if lay['bigtiff'] else 'classic'} blocks={len(lay['offsets'])}")
    out = p["root"] / "downloads" / DATASET_ID / "download_ledger.tsv"
    with out.open("w", encoding="utf-8") as fh:
        fh.write("tile\trange_sha256\ttif_bytes\ttiff_kind\tblocks\n")
        for rec in ledger:
            fh.write("\t".join(map(str, rec)) + "\n")
    print(f"validated {len(ledger)} TIF members; ledger {out}")


def cmd_build(a) -> None:
    p = paths(Path(a.repo_root), a.data_dir)
    rows = load_sources(Path(a.sources))
    if p["samples"].exists():
        shutil.rmtree(p["samples"])
    for k in ("filtered", "index", "samples"):
        p[k].mkdir(parents=True, exist_ok=True)
    jobs = [(row, str(member_file(p, row)), str(p["samples"] / f"{row['tile']}.bin")) for row in rows]
    with ProcessPoolExecutor(max_workers=workers()) as ex:
        results = list(ex.map(_build_one, jobs))
    index_rows = []
    excluded = []
    for row, st in zip(rows, results):
        print(f"{st['tile']}: zero={st['zero_fraction']:.4f} nodata={st['nodata_fraction']:.4f} "
              f"fill={st['fill_fraction']:.4f} distinct={st['distinct_values']} "
              f"f32_exact(pos)={st['positive_f32_exact_fraction']} max={st['positive_max']} "
              f"{'EXCLUDED' if st['excluded'] else 'kept'}")
        if st["excluded"]:
            excluded.append(st)
            continue
        rel = (p["samples"] / f"{row['tile']}.bin").relative_to(p["root"]).as_posix()
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": GRID * GRID * 8, "value_count": GRID * GRID,
            "shape": [GRID, GRID], "axes": ["y_north_to_south", "x_west_to_east"],
            "tile": row["tile"], "source_zip": row["zip_name"], "source_tif_crc32": row["tif_crc32"],
            "sha256": st["sha256"], "min": st["min"], "max": st["max"],
            "zero_fraction": round(st["zero_fraction"], 6), "nodata_fraction": round(st["nodata_fraction"], 6),
            "positive_min": st["positive_min"], "positive_max": st["positive_max"],
            "population_sum": round(st["population_sum"], 3), "distinct_values": st["distinct_values"],
            "positive_f32_exact_fraction": round(st["positive_f32_exact_fraction"], 6),
        })
    if len(index_rows) < MIN_KEPT_TILES:
        raise SystemExit(f"only {len(index_rows)} tiles kept after fill exclusion")
    with (p["index"] / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    kept = [st for st in results if not st["excluded"]]
    n_vals = sum(st["value_count"] for st in kept)
    pos = sum(st["positive_count"] for st in kept)
    pos_exact = sum(st["positive_count"] * (st["positive_f32_exact_fraction"] or 0) for st in kept)
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "pinned_tiles": len(rows),
        "kept_tiles": len(kept), "excluded_tiles": [{"tile": s["tile"], "fill_fraction": s["fill_fraction"]} for s in excluded],
        "fill_exclude_fraction": FILL_EXCLUDE_FRACTION, "total_values": n_vals, "total_bytes": n_vals * 8,
        "zero_fraction": sum(s["zero_fraction"] * s["value_count"] for s in kept) / n_vals,
        "nodata_fraction": sum(s["nodata_fraction"] * s["value_count"] for s in kept) / n_vals,
        "positive_values": pos, "positive_f32_exact_fraction": pos_exact / pos if pos else None,
        "max_tile_fill_fraction": max(s["fill_fraction"] for s in kept),
        "bigtiff_tiles": sum(1 for s in kept if s["bigtiff"]),
        "per_tile": [{k: s[k] for k in ("tile", "zero_fraction", "nodata_fraction", "fill_fraction",
                                         "distinct_values", "positive_f32_exact_fraction", "positive_max",
                                         "population_sum", "excluded")} for s in results],
    }
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_tile"}, indent=1))


def cmd_verify(a) -> None:
    p = paths(Path(a.repo_root), a.data_dir)
    rows = load_sources(Path(a.sources))
    manifest_text = (Path(a.sources).parent / "manifest.toml").read_text(encoding="utf-8")
    import tomllib
    manifest = tomllib.loads(manifest_text)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    index = [json.loads(l) for l in (p["index"] / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_tile = {r["tile"]: r for r in index}
    if len(by_tile) != len(index):
        raise SystemExit("duplicate tiles in index")
    jobs = [(row, str(member_file(p, row))) for row in rows]
    with ProcessPoolExecutor(max_workers=workers()) as ex:
        results = list(ex.map(_verify_one, jobs))
    failures = []
    kept = 0
    hashes = set()
    total_bytes = 0
    for row, st in zip(rows, results):
        tile = row["tile"]
        if st["invalid_values"]:
            failures.append(f"{tile}: {st['invalid_values']} invalid values")
        should_keep = st["fill_fraction"] <= FILL_EXCLUDE_FRACTION
        if should_keep != (tile in by_tile):
            failures.append(f"{tile}: fill {st['fill_fraction']:.4f} but index membership {tile in by_tile}")
            continue
        if not should_keep:
            print(f"{tile}: excluded (fill {st['fill_fraction']:.4f})")
            continue
        r = by_tile[tile]
        sp = p["root"] / r["sample_path"]
        data = sp.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if len(data) != GRID * GRID * 8 or r["value_count"] != GRID * GRID or r["sample_size_bytes"] != len(data):
            failures.append(f"{tile}: size mismatch")
        if sha != st["sha256"] or sha != r["sha256"]:
            failures.append(f"{tile}: sample bytes differ from independent re-decode")
        if r["numeric_kind"] != "float" or r["bit_width"] != 64 or r["endianness"] != "little" or r["element_size_bytes"] != 8:
            failures.append(f"{tile}: index typing wrong")
        if st["min"] != r["min"] or st["max"] != r["max"]:
            failures.append(f"{tile}: min/max mismatch")
        if st["positive_count"] < 100_000 or st["distinct_values"] < 10_000 or st["min"] == st["max"]:
            failures.append(f"{tile}: degenerate grid (positive={st['positive_count']} distinct={st['distinct_values']})")
        if sha in hashes:
            failures.append(f"{tile}: duplicate sample")
        hashes.add(sha)
        kept += 1
        total_bytes += len(data)
        print(f"{tile}: ok fill={st['fill_fraction']:.4f} distinct={st['distinct_values']} sha256={sha[:16]}")
    if kept != len(index):
        failures.append(f"index has {len(index)} rows but {kept} verified")
    if series["sample_count"] != kept or series["total_size_bytes"] != total_bytes:
        failures.append(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} != {kept}/{total_bytes}")
    on_disk = sorted(x.name for x in p["samples"].glob("*.bin"))
    if on_disk != sorted(f"{t}.bin" for t in by_tile):
        failures.append("stray or missing sample files")
    if failures:
        for f in failures:
            print("FAIL", f)
        raise SystemExit(1)
    print(f"verify ok: {kept} tiles, {total_bytes} bytes, independent LZW decoder byte-exact")


# --------------------------------------------------------------------------- self-test


def _make_tiff(grid_vals: array, w: int, h: int, tw: int, big: bool) -> bytes:
    across, down = math.ceil(w / tw), math.ceil(h / tw)
    blocks = []
    for by in range(down):
        for bx in range(across):
            buf = array("d", [0.0]) * (tw * tw)
            for r in range(tw):
                y = by * tw + r
                for c in range(tw):
                    x = bx * tw + c
                    buf[r * tw + c] = grid_vals[y * w + x] if (y < h and x < w) else NODATA
            blocks.append(lzw_encode(buf.tobytes()))
    tags = [(256, 3, [w]), (257, 3, [h]), (258, 3, [64]), (259, 3, [5]), (262, 3, [1]), (277, 3, [1]),
            (284, 3, [1]), (317, 3, [1]), (322, 3, [tw]), (323, 3, [tw]), (339, 3, [3])]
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
    tags.sort()
    entry_size, cnt_size, inline = (20, 8, 8) if big else (12, 2, 4)
    ifd_off = pos
    ext_off = ifd_off + cnt_size + entry_size * len(tags) + (8 if big else 4)
    ifd = bytearray(struct.pack("<Q" if big else "<H", len(tags)))
    ext = bytearray()
    for tag, ft, vals in tags:
        payload = struct.pack("<" + TYPE_FMT[ft] * len(vals), *vals)
        if big:
            ifd += struct.pack("<HHQ", tag, ft, len(vals))
        else:
            ifd += struct.pack("<HHI", tag, ft, len(vals))
        if len(payload) <= inline:
            ifd += payload.ljust(inline, b"\0")
        else:
            ifd += struct.pack("<Q" if big else "<I", ext_off + len(ext))
            ext += payload
    ifd += b"\0" * (8 if big else 4)
    hdr = (b"II" + struct.pack("<HHHQ", 43, 8, 0, ifd_off)) if big else (b"II" + struct.pack("<HI", 42, ifd_off))
    return bytes(hdr + data + ifd + ext)


def cmd_selftest(_a) -> None:
    import random
    rng = random.Random(20261130)
    cases = [b"", b"A", b"ABABABABABABAB", bytes(range(256)) * 3, bytes(rng.randrange(4) for _ in range(30000)),
             bytes(rng.randrange(256) for _ in range(20000)), b"\0" * 100000]
    for c in cases:
        enc = lzw_encode(c)
        for dec in (lzw_decode, lzw_decode_ref):
            got = dec(enc, len(c) if c else 1)
            assert got == c, (dec.__name__, len(c), len(got))
    print(f"lzw round trips ok ({len(cases)} cases, incl. table resets past 4094 entries)")
    w, h, tw = 300, 270, 256
    vals = array("d", [0.0]) * (w * h)
    for i in range(w * h):
        r = rng.random()
        vals[i] = 0.0 if r < 0.2 else (NODATA if r < 0.3 else rng.lognormvariate(1.0, 2.0))
    for big in (False, True):
        tif = _make_tiff(vals, w, h, tw, big)
        for dec in (lzw_decode, lzw_decode_ref):
            frame, lay = decode_grid(tif, dec, grid=None, check_product=False)
            assert frame == vals.tobytes(), ("frame mismatch", big, dec.__name__)
            assert lay["bigtiff"] == big
    print(f"classic + BigTIFF {w}x{h} with {tw}x{tw} padded edge blocks decode byte-exact with both decoders")
    try:
        tiff_layout(_make_tiff(vals, w, h, tw, False), grid=w, check_product=True)
    except ValueError as exc:
        assert "GDAL_NODATA" in str(exc) and "ImageLength" in str(exc)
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
