#!/usr/bin/env python3
"""CTrees California 2020 0.6 m tree-height COGs -> raw uint8 rasters.

Pure standard library. Each pinned source is a GDAL Cloud-Optimized GeoTIFF:
BigTIFF (magic 43), IFD 0 = full-resolution band, uint8, Compression 5 (LZW),
Predictor 2 (horizontal differencing), 512 x 512 tiles, TileOffsets LONG8,
TileByteCounts LONG (LONG8 also accepted), GDAL_NODATA "255",
GDAL metadata SCALE_FACTOR 2.5; IFD 1..5 are reduced-resolution overviews
(NewSubfileType 1) that are never decoded.

Subcommands:
  selftest              synthetic LZW / predictor / BigTIFF round trips
  check-header PATH ... layout check of one downloaded file (used by download.sh)
  etag PATH             S3 ETag of a single-part multipart upload: md5(md5(file))-1
  build                 decode every pinned tile into samples + index
  verify                re-derive every sample and check the index/manifest
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import multiprocessing
import os
import random
import struct
import sys
import time
from itertools import accumulate
from pathlib import Path

DATASET_ID = "ctrees_ca2020_naip_tree_height_u8"
SERIES_ID = "tree_height_x2p5_u8"
NODATA = 255
TILE = 512
SCALE_FACTOR_XML = '<Item name="SCALE_FACTOR">2.5</Item>'
MAX_NODATA_FRACTION = 0.05
MAX_ZERO_FRACTION = 0.60
MIN_DISTINCT = 50
MIN_VALID_MEAN = 10.0  # mean code over valid pixels (4 m mean height)
XCHECK_TILES_PER_IMAGE = 24

if sys.byteorder != "little" or array.array("I").itemsize != 4:
    raise SystemExit("this script needs a little-endian host with 4-byte array('I')")


class CogError(Exception):
    pass


# --------------------------------------------------------------------------
# TIFF-LZW (Compression=5): MSB-first codes, 256 = Clear, 257 = EOI, first free
# code 258, 9..12-bit codes, "early change" (the decoder widens the code when
# its table size reaches 2**width - 1).
# --------------------------------------------------------------------------
_BASE_TABLE = [bytes([i]) for i in range(256)] + [b"", b""]


def lzw_decode(data: bytes, expected_len: int) -> bytes:
    """Fast table-of-strings decoder. Requires EOI and the exact output size."""
    table = list(_BASE_TABLE)
    append = table.append
    out = bytearray()
    n = len(data)
    pos = 0
    acc = 0
    nbits = 0
    width = 9
    mask = 511
    limit = 511
    size = 258
    prev = None
    saw_eoi = False
    while True:
        if nbits < width:
            if pos + 1 < n:
                acc = ((acc << 16) | (data[pos] << 8) | data[pos + 1]) & 0xFFFFFFFF
                pos += 2
                nbits += 16
            elif pos < n:
                acc = ((acc << 8) | data[pos]) & 0xFFFFFF
                pos += 1
                nbits += 8
            if nbits < width:
                break
        nbits -= width
        code = (acc >> nbits) & mask
        if code == 256:
            table = list(_BASE_TABLE)
            append = table.append
            size = 258
            width = 9
            mask = 511
            limit = 511
            prev = None
            continue
        if code == 257:
            saw_eoi = True
            break
        if prev is None:
            if code >= 256:
                raise CogError(f"LZW: first code after clear is {code}")
            entry = table[code]
        elif code < size:
            entry = table[code]
            if size < 4096:
                append(prev + entry[:1])
                size += 1
        elif code == size and size < 4096:
            entry = prev + prev[:1]
            append(entry)
            size += 1
        else:
            raise CogError(f"LZW: invalid code {code} with table size {size}")
        out += entry
        prev = entry
        if size >= limit and width < 12:
            width += 1
            mask = (1 << width) - 1
            limit = mask
    if not saw_eoi:
        raise CogError("LZW: stream ended without EOI code")
    if len(out) != expected_len:
        raise CogError(f"LZW: decoded {len(out)} bytes, expected {expected_len}")
    # bytes still unread after EOI must be padding only (at most 2 bytes,
    # because the reader fetches 16 bits at a time)
    if n - pos > 2:
        raise CogError(f"LZW: {n - pos} unused bytes after EOI")
    return bytes(out)


def lzw_decode_ref(data: bytes, expected_len: int) -> bytes:
    """Independent reference decoder: bit-serial reader, prefix/suffix table."""
    prefix = [-1] * 4096
    suffix = [0] * 4096
    first = [0] * 4096
    for i in range(256):
        suffix[i] = i
        first[i] = i
    out = bytearray()
    total_bits = len(data) * 8
    bitpos = 0
    next_code = 258
    width = 9
    old = -1
    saw_eoi = False

    def expand(code: int) -> bytes:
        chars = []
        while code != -1:
            chars.append(suffix[code])
            code = prefix[code]
        chars.reverse()
        return bytes(chars)

    while bitpos + width <= total_bits:
        code = 0
        for _ in range(width):
            byte = data[bitpos >> 3]
            bit = (byte >> (7 - (bitpos & 7))) & 1
            code = (code << 1) | bit
            bitpos += 1
        if code == 256:
            next_code = 258
            width = 9
            old = -1
            continue
        if code == 257:
            saw_eoi = True
            break
        if old == -1:
            if code > 255:
                raise CogError("LZW-ref: bad first code")
            out += expand(code)
            old = code
        else:
            if code < next_code:
                s = expand(code)
                fc = s[0]
            elif code == next_code:
                s = None
                fc = first[old]
            else:
                raise CogError("LZW-ref: code beyond table")
            if next_code < 4096:
                prefix[next_code] = old
                suffix[next_code] = fc
                first[next_code] = first[old]
                next_code += 1
            if s is None:
                s = expand(code)
            out += s
            old = code
        if next_code + 1 >= (1 << width) and width < 12:
            width += 1
    if not saw_eoi:
        raise CogError("LZW-ref: no EOI")
    if len(out) != expected_len:
        raise CogError(f"LZW-ref: decoded {len(out)} bytes, expected {expected_len}")
    return bytes(out)


def lzw_encode(data: bytes, clear_every: int | None = None) -> bytes:
    """Reference TIFF-LZW encoder (early change), used only by the self-test."""
    out = bytearray()
    acc = 0
    nbits = 0

    def emit(code: int, width: int) -> None:
        nonlocal acc, nbits
        acc = (acc << width) | code
        nbits += width
        while nbits >= 8:
            nbits -= 8
            out.append((acc >> nbits) & 0xFF)
        acc &= (1 << nbits) - 1

    def reset():
        return {bytes([i]): i for i in range(256)}, 258, 9

    table, next_code, width = reset()
    emit(256, width)
    if data:
        w = data[0:1]
        emitted = 0
        for byte in data[1:]:
            wc = w + bytes([byte])
            if wc in table:
                w = wc
                continue
            emit(table[w], width)
            emitted += 1
            table[wc] = next_code
            next_code += 1
            if next_code >= (1 << width) and width < 12:
                width += 1
            w = bytes([byte])
            if next_code >= 4094 or (clear_every and emitted % clear_every == 0):
                emit(256, width)
                table, next_code, width = reset()
        emit(table[w], width)
        next_code += 1
        if next_code >= (1 << width) and width < 12:
            width += 1
    emit(257, width)
    if nbits:
        out.append((acc << (8 - nbits)) & 0xFF)
    return bytes(out)


# --------------------------------------------------------------------------
# Predictor 2 for 8-bit samples: per row, running sum of differences mod 256.
# --------------------------------------------------------------------------
def undo_predictor2(tile: bytes, tw: int, th: int) -> bytes:
    """Fast path: C-level accumulate into uint32, keep the low byte of each."""
    parts = []
    for r in range(th):
        row = tile[r * tw:(r + 1) * tw]
        parts.append(array.array("I", accumulate(row)).tobytes()[0::4])
    return b"".join(parts)


def undo_predictor2_ref(tile: bytes, tw: int, th: int) -> bytes:
    out = bytearray(tile)
    for r in range(th):
        base = r * tw
        a = out[base]
        for i in range(base + 1, base + tw):
            a = (a + out[i]) & 0xFF
            out[i] = a
    return bytes(out)


def apply_predictor2(raw: bytes, tw: int, th: int) -> bytes:
    out = bytearray(raw)
    for r in range(th):
        base = r * tw
        for i in range(base + tw - 1, base, -1):
            out[i] = (raw[i] - raw[i - 1]) & 0xFF
    return bytes(out)


# --------------------------------------------------------------------------
# BigTIFF parsing
# --------------------------------------------------------------------------
_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8,
              16: 8, 17: 8, 18: 8}
_TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d",
             16: "Q", 17: "q", 18: "Q"}


def parse_bigtiff(data: bytes, max_ifds: int = 16) -> list[dict[int, object]]:
    if len(data) < 16 or data[:4] != b"II+\x00":
        raise CogError(f"not a little-endian BigTIFF (magic {data[:4]!r})")
    bytesize, zero = struct.unpack_from("<HH", data, 4)
    if bytesize != 8 or zero != 0:
        raise CogError("bad BigTIFF offset size")
    off = struct.unpack_from("<Q", data, 8)[0]
    ifds = []
    seen = set()
    while off:
        if off in seen or len(ifds) >= max_ifds:
            raise CogError("IFD chain loop or too many IFDs")
        seen.add(off)
        if off + 8 > len(data):
            raise CogError(f"IFD offset {off} beyond available data")
        count = struct.unpack_from("<Q", data, off)[0]
        end = off + 8 + 20 * count + 8
        if count == 0 or count > 100 or end > len(data):
            raise CogError(f"bad IFD entry count {count} at {off}")
        tags: dict[int, object] = {}
        for i in range(count):
            tag, typ, cnt = struct.unpack_from("<HHQ", data, off + 8 + 20 * i)
            valfield = data[off + 8 + 20 * i + 12: off + 8 + 20 * i + 20]
            if typ not in _TYPE_SIZE:
                raise CogError(f"tag {tag}: unknown type {typ}")
            nbytes = _TYPE_SIZE[typ] * cnt
            if nbytes <= 8:
                raw = valfield[:nbytes]
            else:
                p = struct.unpack("<Q", valfield)[0]
                if p + nbytes > len(data):
                    raise CogError(f"tag {tag}: value beyond available data")
                raw = data[p:p + nbytes]
            if typ == 2:
                tags[tag] = raw.split(b"\x00", 1)[0].decode("latin-1")
            elif typ in _TYPE_FMT:
                tags[tag] = list(struct.unpack("<%d%s" % (cnt, _TYPE_FMT[typ]), raw))
            else:
                tags[tag] = raw
        ifds.append(tags)
        off = struct.unpack_from("<Q", data, end - 8)[0]
    return ifds


def _one(tags: dict, tag: int, default=None) -> int:
    v = tags.get(tag)
    if v is None:
        if default is None:
            raise CogError(f"missing tag {tag}")
        return default
    if not isinstance(v, list) or len(v) != 1:
        raise CogError(f"tag {tag}: expected one value, got {v!r}")
    return int(v[0])


def check_layout(data: bytes, width: int | None = None, height: int | None = None) -> dict:
    """Validate the pinned COG layout and return IFD 0 tile geometry."""
    ifds = parse_bigtiff(data)
    t = ifds[0]
    w, h = _one(t, 256), _one(t, 257)
    want = {258: 8, 259: 5, 262: 1, 277: 1, 284: 1, 317: 2, 322: TILE, 323: TILE}
    for tag, val in want.items():
        got = _one(t, tag)
        if got != val:
            raise CogError(f"IFD0 tag {tag} = {got}, expected {val}")
    if _one(t, 339, 1) != 1:
        raise CogError("SampleFormat is not unsigned integer")
    if _one(t, 254, 0) != 0:
        raise CogError("IFD0 is not the full-resolution image")
    if width is not None and (w, h) != (width, height):
        raise CogError(f"size {w}x{h} differs from pinned {width}x{height}")
    nodata = t.get(42113)
    if not isinstance(nodata, str) or nodata.strip() != str(NODATA):
        raise CogError(f"GDAL_NODATA is {nodata!r}, expected '{NODATA}'")
    meta = t.get(42112)
    if not isinstance(meta, str) or SCALE_FACTOR_XML not in meta:
        raise CogError("GDAL metadata lacks SCALE_FACTOR 2.5")
    across = (w + TILE - 1) // TILE
    down = (h + TILE - 1) // TILE
    offsets, counts = t.get(324), t.get(325)
    if not isinstance(offsets, list) or not isinstance(counts, list):
        raise CogError("missing TileOffsets / TileByteCounts")
    if len(offsets) != across * down or len(counts) != across * down:
        raise CogError(f"{len(offsets)} tiles, expected {across * down}")
    for k, sub in enumerate(ifds[1:], start=1):
        if _one(sub, 254, 0) & 1 != 1:
            raise CogError(f"IFD {k} is not a reduced-resolution overview")
    return {"width": w, "height": h, "across": across, "down": down,
            "offsets": offsets, "counts": counts, "n_ifds": len(ifds)}


def tile_payload(data: bytes, info: dict, idx: int) -> bytes:
    off, cnt = info["offsets"][idx], info["counts"][idx]
    if cnt == 0:
        return b""
    if off < 4 or off + cnt + 4 > len(data):
        raise CogError(f"tile {idx}: offset/count out of range")
    # GDAL COG: BLOCK_LEADER=SIZE_AS_UINT4, BLOCK_TRAILER=LAST_4_BYTES_REPEATED
    if struct.unpack_from("<I", data, off - 4)[0] != cnt:
        raise CogError(f"tile {idx}: block leader size mismatch")
    if cnt >= 4 and data[off + cnt:off + cnt + 4] != data[off + cnt - 4:off + cnt]:
        raise CogError(f"tile {idx}: block trailer mismatch")
    return data[off:off + cnt]


def decode_image(data: bytes, info: dict) -> bytearray:
    w, h, across, down = info["width"], info["height"], info["across"], info["down"]
    out = bytearray(w * h)
    tsize = TILE * TILE
    for ty in range(down):
        rows = min(TILE, h - ty * TILE)
        for tx in range(across):
            idx = ty * across + tx
            payload = tile_payload(data, info, idx)
            if not payload:
                raise CogError(f"tile {idx}: sparse (empty) tile not expected")
            tile = undo_predictor2(lzw_decode(payload, tsize), TILE, TILE)
            cols = min(TILE, w - tx * TILE)
            x0 = tx * TILE
            for r in range(rows):
                dst = (ty * TILE + r) * w + x0
                out[dst:dst + cols] = tile[r * TILE:r * TILE + cols]
    return out


def decode_tile_ref(data: bytes, info: dict, idx: int) -> bytes:
    payload = tile_payload(data, info, idx)
    return undo_predictor2_ref(lzw_decode_ref(payload, TILE * TILE), TILE, TILE)


# --------------------------------------------------------------------------
# Statistics and semantic checks
# --------------------------------------------------------------------------
def raster_stats(raster: bytes) -> dict:
    hist = collections.Counter(raster)
    n = len(raster)
    nod = hist.get(NODATA, 0)
    valid = n - nod
    s = sum(v * c for v, c in hist.items() if v != NODATA)
    valid_vals = [v for v in hist if v != NODATA]
    top_v, top_c = hist.most_common(1)[0]
    return {
        "value_count": n,
        "min": min(hist),
        "max": max(hist),
        "valid_min": min(valid_vals) if valid_vals else None,
        "valid_max": max(valid_vals) if valid_vals else None,
        "distinct": len(hist),
        "nodata_count": nod,
        "nodata_fraction": nod / n,
        "zero_fraction": hist.get(0, 0) / n,
        "valid_mean_code": (s / valid) if valid else 0.0,
        "valid_mean_height_m": (s / valid / 2.5) if valid else 0.0,
        "dominant_value": top_v,
        "dominant_fraction": top_c / n,
    }


def check_semantics(st: dict, name: str) -> None:
    problems = []
    if st["nodata_fraction"] > MAX_NODATA_FRACTION:
        problems.append(f"nodata fraction {st['nodata_fraction']:.4f} > {MAX_NODATA_FRACTION}")
    if st["zero_fraction"] > MAX_ZERO_FRACTION:
        problems.append(f"zero fraction {st['zero_fraction']:.4f} > {MAX_ZERO_FRACTION}")
    if st["distinct"] < MIN_DISTINCT:
        problems.append(f"only {st['distinct']} distinct values")
    if st["valid_mean_code"] < MIN_VALID_MEAN:
        problems.append(f"valid mean code {st['valid_mean_code']:.2f} < {MIN_VALID_MEAN}")
    if st["valid_max"] is None or st["valid_max"] > 254:
        problems.append("no valid pixels")
    if problems:
        raise CogError(f"{name}: " + "; ".join(problems))


# --------------------------------------------------------------------------
# Paths, sources, manifest
# --------------------------------------------------------------------------
def read_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        if line.strip():
            row = dict(zip(head, line.split("\t")))
            row["size_bytes"] = int(row["size_bytes"])
            row["width"] = int(row["width"])
            row["height"] = int(row["height"])
            rows.append(row)
    names = [r["filename"] for r in rows]
    if len(set(names)) != len(names):
        raise CogError("duplicate filename in sources.tsv")
    return rows


def sample_name(filename: str) -> str:
    return filename[:-len("_tree_height.tif")] if filename.endswith("_tree_height.tif") else filename


def s3_multipart1_etag(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return hashlib.md5(h.digest()).hexdigest() + "-1"


def manifest_series(recipe_dir: Path) -> dict:
    import tomllib
    man = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    for s in man["series"]:
        if s["id"] == SERIES_ID:
            return s
    raise CogError("series missing from manifest")


def load_plan(download_dir: Path) -> dict:
    plan = download_dir / "download_plan.tsv"
    if not plan.is_file():
        raise CogError(f"{plan} missing: run download.sh first")
    lines = plan.read_text().splitlines()
    head = lines[0].split("\t")
    return {r["filename"]: r for r in (dict(zip(head, l.split("\t"))) for l in lines[1:] if l)}


def load_source(row: dict, download_dir: Path, plan: dict) -> bytes:
    path = download_dir / "tiles" / row["filename"]
    data = path.read_bytes()
    if len(data) != row["size_bytes"]:
        raise CogError(f"{row['filename']}: size {len(data)} != pinned {row['size_bytes']}")
    want = plan.get(row["filename"], {}).get("sha256")
    got = hashlib.sha256(data).hexdigest()
    if want != got:
        raise CogError(f"{row['filename']}: sha256 differs from download_plan.tsv")
    return data


# --------------------------------------------------------------------------
# Workers
# --------------------------------------------------------------------------
def _build_one(args: tuple) -> dict:
    row, download_dir, out_dir = args
    t0 = time.time()
    plan = load_plan(Path(download_dir))
    data = load_source(row, Path(download_dir), plan)
    info = check_layout(data, row["width"], row["height"])
    raster = decode_image(data, info)
    st = raster_stats(raster)
    check_semantics(st, row["filename"])
    name = sample_name(row["filename"])
    dst = Path(out_dir) / f"{name}.bin"
    tmp = dst.with_suffix(".bin.tmp")
    with open(tmp, "wb") as f:
        f.write(raster)
    os.replace(tmp, dst)
    return {"row": row, "name": name, "stats": st, "sha256": hashlib.sha256(raster).hexdigest(),
            "tiles": len(info["offsets"]), "seconds": round(time.time() - t0, 1)}


def _verify_one(args: tuple) -> dict:
    row, download_dir, sample_path = args
    t0 = time.time()
    plan = load_plan(Path(download_dir))
    data = load_source(row, Path(download_dir), plan)
    info = check_layout(data, row["width"], row["height"])
    sample = Path(sample_path).read_bytes()
    w, h = info["width"], info["height"]
    if len(sample) != w * h:
        raise CogError(f"{sample_path}: {len(sample)} bytes, expected {w * h}")
    raster = decode_image(data, info)
    if raster != sample:
        raise CogError(f"{sample_path}: re-derived raster differs from sample")
    # independent cross-check of a fixed pseudo-random set of tiles (always
    # including the four corners, i.e. the cropped edge tiles) with the
    # bit-serial reference LZW decoder and the plain-loop predictor
    n = info["across"] * info["down"]
    rnd = random.Random(row["filename"])
    picks = {0, info["across"] - 1, n - info["across"], n - 1}
    while len(picks) < min(n, XCHECK_TILES_PER_IMAGE):
        picks.add(rnd.randrange(n))
    for idx in sorted(picks):
        ty, tx = divmod(idx, info["across"])
        tile = decode_tile_ref(data, info, idx)
        rows = min(TILE, h - ty * TILE)
        cols = min(TILE, w - tx * TILE)
        for r in range(rows):
            src = (ty * TILE + r) * w + tx * TILE
            if sample[src:src + cols] != tile[r * TILE:r * TILE + cols]:
                raise CogError(f"{sample_path}: reference decoder mismatch in tile {idx} row {r}")
    st = raster_stats(sample)
    check_semantics(st, row["filename"])
    return {"filename": row["filename"], "stats": st, "sha256": hashlib.sha256(sample).hexdigest(),
            "xcheck_tiles": len(picks), "seconds": round(time.time() - t0, 1)}


def _paths(args) -> tuple[Path, Path, Path, Path, Path]:
    data_root = Path(args.data_dir)
    return (data_root / "downloads" / DATASET_ID, data_root / "samples" / DATASET_ID / SERIES_ID,
            data_root / "index" / DATASET_ID, data_root / "filtered" / DATASET_ID, data_root)


def _workers(n: int) -> int:
    return max(1, min(n, os.cpu_count() or 1, int(os.environ.get("CTREES_WORKERS", "7"))))


def cmd_build(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, filtered_dir, data_root = _paths(args)
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    load_plan(download_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    expected = {f"{sample_name(r['filename'])}.bin" for r in rows}
    for p in out_dir.iterdir():
        if p.name not in expected:
            print(f"removing stale output {p.name}")
            p.unlink()
    jobs = [(r, str(download_dir), str(out_dir)) for r in rows]
    with multiprocessing.Pool(_workers(len(jobs))) as pool:
        results = pool.map(_build_one, jobs, chunksize=1)
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise CogError("duplicate rasters")
    index_rows = []
    total = 0
    for res in results:
        row, st = res["row"], res["stats"]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{res['name']}.bin"
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": st["value_count"],
            "value_count": st["value_count"], "shape": [row["height"], row["width"]],
            "source_file": row["filename"], "source_url": row["url"], "region": row["region"],
            "min": st["min"], "max": st["max"], "nodata_value": NODATA,
            "nodata_count": st["nodata_count"], "zero_fraction": round(st["zero_fraction"], 6),
            "valid_mean_height_m": round(st["valid_mean_height_m"], 4),
            "distinct_values": st["distinct"], "sha256": res["sha256"],
        })
        total += st["value_count"]
        print(f"built {res['name']}: {row['width']}x{row['height']} tiles={res['tiles']} "
              f"zero={st['zero_fraction']:.3f} nodata={st['nodata_fraction']:.4f} "
              f"valid_max={st['valid_max']} mean_h={st['valid_mean_height_m']:.2f}m "
              f"distinct={st['distinct']} dominant={st['dominant_value']}@{st['dominant_fraction']:.3f} "
              f"t={res['seconds']}s")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(
        {r["name"]: r["stats"] for r in results}, indent=2, sort_keys=True))
    print(f"samples={len(index_rows)} total_bytes={total} "
          f"manifest sample_count={series['sample_count']} total_size_bytes={series['total_size_bytes']}")
    if len(index_rows) != series["sample_count"] or total != series["total_size_bytes"]:
        raise CogError("realized output does not match manifest sample_count/total_size_bytes")
    if total > 1_000_000_000:
        raise CogError("primary output exceeds 1e9 bytes")
    return 0


def cmd_verify(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, _filtered, data_root = _paths(args)
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    for key, want in (("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                      ("role", "primary"), ("representation_class", "native_numeric")):
        if series.get(key) != want:
            raise CogError(f"manifest series {key} = {series.get(key)!r}, expected {want!r}")
    idx_rows = [json.loads(l) for l in (index_dir / "samples.jsonl").read_text().splitlines() if l]
    if len(idx_rows) != len(rows):
        raise CogError(f"index has {len(idx_rows)} rows, expected {len(rows)}")
    by_src = {r["source_file"]: r for r in idx_rows}
    jobs = []
    for row in rows:
        ir = by_src.get(row["filename"])
        if ir is None:
            raise CogError(f"index lacks {row['filename']}")
        want_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(row['filename'])}.bin"
        checks = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": want_rel,
                  "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                  "element_size_bytes": 1, "value_count": row["width"] * row["height"],
                  "sample_size_bytes": row["width"] * row["height"]}
        for k, v in checks.items():
            if ir.get(k) != v:
                raise CogError(f"index {row['filename']}: {k}={ir.get(k)!r}, expected {v!r}")
        p = data_root / want_rel
        if not p.is_file() or p.stat().st_size != ir["sample_size_bytes"]:
            raise CogError(f"{p}: missing or wrong size")
        jobs.append((row, str(download_dir), str(p)))
    extra = {p.name for p in out_dir.iterdir()} - {Path(j[2]).name for j in jobs}
    if extra:
        raise CogError(f"unexpected files in sample dir: {sorted(extra)}")
    with multiprocessing.Pool(_workers(len(jobs))) as pool:
        results = pool.map(_verify_one, jobs, chunksize=1)
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise CogError("duplicate rasters")
    total = 0
    for res in results:
        ir, st = by_src[res["filename"]], res["stats"]
        if ir["sha256"] != res["sha256"]:
            raise CogError(f"{res['filename']}: index sha256 mismatch")
        if (ir["min"], ir["max"], ir["nodata_count"], ir["distinct_values"]) != \
                (st["min"], st["max"], st["nodata_count"], st["distinct"]):
            raise CogError(f"{res['filename']}: index statistics mismatch")
        total += st["value_count"]
        print(f"verified {res['filename']}: zero={st['zero_fraction']:.3f} "
              f"nodata={st['nodata_fraction']:.4f} distinct={st['distinct']} "
              f"mean_h={st['valid_mean_height_m']:.2f}m xcheck_tiles={res['xcheck_tiles']} "
              f"t={res['seconds']}s")
    if len(results) != series["sample_count"] or total != series["total_size_bytes"]:
        raise CogError(f"realized {len(results)} samples / {total} bytes != manifest "
                       f"{series['sample_count']} / {series['total_size_bytes']}")
    if total > 1_000_000_000:
        raise CogError("primary output exceeds 1e9 bytes")
    print(f"verify ok samples={len(results)} total_bytes={total}")
    return 0


def cmd_check_header(args) -> int:
    data = Path(args.path).read_bytes()
    info = check_layout(data, args.width, args.height)
    # spot-check the first and last tile: leader/trailer and a full decode
    for idx in (0, len(info["offsets"]) - 1):
        lzw_decode(tile_payload(data, info, idx), TILE * TILE)
    print(json.dumps({"width": info["width"], "height": info["height"],
                      "tiles": len(info["offsets"]), "ifds": info["n_ifds"]}))
    return 0


def cmd_etag(args) -> int:
    print(s3_multipart1_etag(Path(args.path)))
    return 0


# --------------------------------------------------------------------------
# Self-test: synthetic LZW streams, predictor round trips, synthetic BigTIFF
# --------------------------------------------------------------------------
def synthetic_cog(width: int, height: int, seed: int) -> tuple[bytes, bytes]:
    """Build a tiny GDAL-like COG (BigTIFF, LZW, predictor 2, 512 tiles,
    leader/trailer, one overview IFD) with an independent writer."""
    rnd = random.Random(seed)
    img = bytearray(width * height)
    for y in range(height):
        for x in range(width):
            v = int(60 + 50 * ((x // 37 + y // 23) % 3) + rnd.randint(-20, 20))
            if rnd.random() < 0.2:
                v = 0
            img[y * width + x] = max(0, min(254, v))
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    blobs = []
    for ty in range(down):
        for tx in range(across):
            tile = bytearray(TILE * TILE)  # padding = 0
            for r in range(TILE):
                y = ty * TILE + r
                if y >= height:
                    break
                cols = min(TILE, width - tx * TILE)
                tile[r * TILE:r * TILE + cols] = img[y * width + tx * TILE: y * width + tx * TILE + cols]
            enc = lzw_encode(apply_predictor2(bytes(tile), TILE, TILE), clear_every=rnd.choice([None, 997]))
            blobs.append(enc)
    meta = ('<GDALMetadata>\n  ' + SCALE_FACTOR_XML + '\n</GDALMetadata>\n').encode() + b"\x00"
    nodata = b"255\x00"

    def ifd_bytes(entries, base):
        # entries: (tag, type, values|bytes); returns (ifd bytes, extra bytes)
        entries = sorted(entries)
        head = struct.pack("<Q", len(entries))
        body = b""
        extra = bytearray()
        extra_base = base + 8 + 20 * len(entries) + 8
        for tag, typ, vals in entries:
            raw = vals if isinstance(vals, bytes) else struct.pack(
                "<%d%s" % (len(vals), _TYPE_FMT[typ]), *vals)
            cnt = len(vals) if not isinstance(vals, bytes) else len(raw)
            if len(raw) <= 8:
                body += struct.pack("<HHQ", tag, typ, cnt) + raw.ljust(8, b"\x00")
            else:
                body += struct.pack("<HHQ", tag, typ, cnt) + struct.pack("<Q", extra_base + len(extra))
                extra += raw
                if len(extra) % 2:
                    extra += b"\x00"
        return head, body, bytes(extra)

    # layout: header(16) | IFD0 + extras | IFD1 + extras | tile data
    def build(offsets, counts, ov_off):
        e0 = [(254, 4, [0]), (256, 3, [width]), (257, 3, [height]), (258, 3, [8]), (259, 3, [5]),
              (262, 3, [1]), (277, 3, [1]), (284, 3, [1]), (317, 3, [2]), (322, 3, [TILE]),
              (323, 3, [TILE]), (324, 16, offsets), (325, 4, counts), (339, 3, [1]),
              (42112, 2, meta), (42113, 2, nodata)]
        h0, b0, x0 = ifd_bytes(e0, 16)
        ifd0_len = len(h0) + len(b0) + 8 + len(x0)
        ifd1_at = 16 + ifd0_len
        e1 = [(254, 4, [1]), (256, 3, [max(1, width // 2)]), (257, 3, [max(1, height // 2)]),
              (258, 3, [8]), (259, 3, [5]), (322, 3, [TILE]), (323, 3, [TILE]),
              (324, 16, [ov_off]), (325, 4, [len(blobs[0])])]
        h1, b1, x1 = ifd_bytes(e1, ifd1_at)
        out = b"II+\x00" + struct.pack("<HHQ", 8, 0, 16)
        out += h0 + b0 + struct.pack("<Q", ifd1_at) + x0
        out += h1 + b1 + struct.pack("<Q", 0) + x1
        return out

    n = len(blobs)
    hdr = build([0] * n, [0] * n, 0)
    pos = len(hdr)
    offsets, counts, data = [], [], bytearray()
    for b in blobs:
        data += struct.pack("<I", len(b))
        offsets.append(pos + len(data))
        counts.append(len(b))
        data += b + b[-4:]
    hdr2 = build(offsets, counts, offsets[0])
    if len(hdr2) != len(hdr):
        raise CogError("selftest: header size changed")
    return hdr2 + bytes(data), bytes(img)


def cmd_selftest(_args) -> int:
    rnd = random.Random(1234)
    cases = [b"", b"A", b"ABABABABABABAB", bytes(range(256)) * 3, b"\x00" * 70000,
             bytes(rnd.randrange(256) for _ in range(20000)),
             bytes(rnd.choice(b"\x00\x01\x02\x7f\x80") for _ in range(50000))]
    for i, c in enumerate(cases):
        for ce in (None, 300):
            enc = lzw_encode(c, clear_every=ce)
            if lzw_decode(enc, len(c)) != c:
                raise SystemExit(f"selftest FAIL lzw_decode case {i} clear={ce}")
            if lzw_decode_ref(enc, len(c)) != c:
                raise SystemExit(f"selftest FAIL lzw_decode_ref case {i} clear={ce}")
    # known TIFF-LZW vector (libtiff early-change): "ABABABA" -> codes
    # 256 65 66 258 260 257 at 9 bits
    bits = "".join(format(c, "09b") for c in (256, 65, 66, 258, 260, 257))
    bits += "0" * (-len(bits) % 8)
    vec = bytes(int(bits[i:i + 8], 2) for i in range(0, len(bits), 8))
    if lzw_decode(vec, 7) != b"ABABABA" or lzw_decode_ref(vec, 7) != b"ABABABA":
        raise SystemExit("selftest FAIL known vector")
    try:
        lzw_decode(lzw_encode(b"xyz")[:-1], 3)
        raise SystemExit("selftest FAIL truncated stream accepted")
    except CogError:
        pass
    for _ in range(5):
        tw, th = 512, 7
        raw = bytes(rnd.randrange(256) for _ in range(tw * th))
        d = apply_predictor2(raw, tw, th)
        if undo_predictor2(d, tw, th) != raw or undo_predictor2_ref(d, tw, th) != raw:
            raise SystemExit("selftest FAIL predictor round trip")
    for (w, h, seed) in ((700, 530, 1), (512, 512, 2), (1100, 600, 3)):
        cog, img = synthetic_cog(w, h, seed)
        info = check_layout(cog, w, h)
        if bytes(decode_image(cog, info)) != img:
            raise SystemExit(f"selftest FAIL synthetic COG {w}x{h}")
        for idx in (0, len(info["offsets"]) - 1):
            ty, tx = divmod(idx, info["across"])
            tile = decode_tile_ref(cog, info, idx)
            rows, cols = min(TILE, h - ty * TILE), min(TILE, w - tx * TILE)
            for r in range(rows):
                src = (ty * TILE + r) * w + tx * TILE
                if img[src:src + cols] != tile[r * TILE:r * TILE + cols]:
                    raise SystemExit("selftest FAIL reference tile decode")
        st = raster_stats(img)
        if st["value_count"] != w * h:
            raise SystemExit("selftest FAIL stats")
    # decoding without undoing the predictor must not reproduce the image
    cog, img = synthetic_cog(600, 520, 5)
    info = check_layout(cog, 600, 520)
    raw0 = lzw_decode(tile_payload(cog, info, 0), TILE * TILE)
    if raw0[:TILE] == img[:TILE]:
        raise SystemExit("selftest FAIL predictor appears to be a no-op")
    # corrupt leader must be rejected
    cog, _ = synthetic_cog(600, 520, 4)
    info = check_layout(cog, 600, 520)
    bad = bytearray(cog)
    bad[info["offsets"][1] - 4] ^= 1
    try:
        decode_image(bytes(bad), info)
        raise SystemExit("selftest FAIL corrupt leader accepted")
    except CogError:
        pass
    print("selftest ok: lzw (fast + reference), predictor 2, synthetic BigTIFF COGs with edge tiles")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-header")
    p.add_argument("path")
    p.add_argument("width", type=int)
    p.add_argument("height", type=int)
    p = sub.add_parser("etag")
    p.add_argument("path")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    try:
        return {"selftest": cmd_selftest, "check-header": cmd_check_header, "etag": cmd_etag,
                "build": cmd_build, "verify": cmd_verify}[args.cmd](args)
    except CogError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
