#!/usr/bin/env python3
"""FAO WaPOR v3 L1-RSM-D COG prefix reader (pure standard library).

Each pinned dekad is stored locally as a byte PREFIX [0, prefix_bytes) of the
upstream BigTIFF COG. GDAL's COG layout (LAYOUT=IFDS_BEFORE_DATA, smallest
overview data first) puts the complete IFD chain, every tile offset/byte-count
array, and the tiles of overview IFDs 9, 8, 7 and 6 inside that prefix, so the
prefix is a self-describing truncated TIFF from which IFD 6 (1920x960 Int16,
the file's own AVERAGE-resampled overview) is decoded.

Subcommands:
  selftest                         synthetic BigTIFF/LZW round trips
  check-prefix PLAN DEKAD PREFIX   validate a downloaded prefix against the plan
  check-rights CKAN_JSON           CC-BY-4.0 grant in the FAO catalog record (package_show)
  check-listing PLAN MAPSET_JSON PAGE_JSON...  pinned dekads still listed
  build PLAN DOWNLOAD_DIR DATA_ROOT
"""
from __future__ import annotations

import array
import hashlib
import json
import os
import struct
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16"
SERIES_ID = "rsm_d_ov6_i16"
MAPSET = "L1-RSM-D"
CKAN_NAME = "d9848b20-c14c-4c7f-8c2e-abdb5a817fcc"
TILE = 256
FULL_W, FULL_H = 122880, 61440
OV_IFD = 6
OV_W, OV_H = 1920, 960
N_IFDS = 10
NODATA = -9999
# semantic bounds shared by build and verify
MAX_ONE_VALUE_FRAC = 0.80
MIN_VALID_FRAC = 0.15
MIN_DISTINCT_VALID = 500     # the permille lattice has at most 1001 values
MAX_VALID_CODE = 1000        # relative soil moisture 1.000 = field capacity


class CogError(Exception):
    pass


# --------------------------------------------------------------------------
# TIFF LZW (compression 5): MSB-first codes, ClearCode 256, EOI 257, first
# free code 258, 9..12-bit codes, "early change" (width grows when the next
# table slot reaches 2**width - 1).
# --------------------------------------------------------------------------
_BASE_TABLE = [bytes([i]) for i in range(256)] + [b"", b""]


def lzw_decode(data: bytes, expected_len: int) -> bytes:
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
    return bytes(out)


def lzw_encode(data: bytes, clear_every: int | None = None) -> bytes:
    """Reference TIFF-LZW encoder (early change); used only by the self-tests."""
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
# BigTIFF parsing (little-endian, everything must lie inside the buffer)
# --------------------------------------------------------------------------
_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8,
              16: 8, 17: 8, 18: 8}
_TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d",
             16: "Q", 17: "q", 18: "Q"}


def parse_bigtiff(data: bytes, max_ifds: int = 16) -> list[dict]:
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
            raise CogError(f"IFD offset {off} beyond prefix ({len(data)} bytes)")
        count = struct.unpack_from("<Q", data, off)[0]
        end = off + 8 + 20 * count + 8
        if count == 0 or count > 100 or end > len(data):
            raise CogError(f"bad IFD entry count {count} at {off}")
        tags: dict = {"_offset": off}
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
                    raise CogError(f"tag {tag}: value beyond prefix")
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


def one(tags: dict, tag: int) -> int:
    v = tags.get(tag)
    if not isinstance(v, list) or len(v) != 1:
        raise CogError(f"tag {tag}: expected one value, got {v!r}")
    return int(v[0])


def arrays_sha256(offsets: list[int], counts: list[int]) -> str:
    return hashlib.sha256(struct.pack("<%dQ" % len(offsets), *offsets)
                          + struct.pack("<%dQ" % len(counts), *counts)).hexdigest()


def check_layout(data: bytes) -> dict:
    """Validate the pinned COG structure; return IFD-6 geometry and tile table."""
    ifds = parse_bigtiff(data)
    if len(ifds) != N_IFDS:
        raise CogError(f"expected {N_IFDS} IFDs, found {len(ifds)}")
    if b"LAYOUT=IFDS_BEFORE_DATA" not in data[16:200] or b"BLOCK_LEADER=SIZE_AS_UINT4" not in data[16:200] \
            or b"BLOCK_TRAILER=LAST_4_BYTES_REPEATED" not in data[16:200]:
        raise CogError("GDAL COG ghost header missing or different")
    t0 = ifds[0]
    if (one(t0, 256), one(t0, 257)) != (FULL_W, FULL_H):
        raise CogError("IFD0 dimensions differ from 122880x61440")
    md = t0.get(42112, "")
    if 'name="SCALE"' not in md or "0.001" not in md or 'name="OFFSET"' not in md:
        raise CogError("GDAL_METADATA scale/offset missing")
    geo = t0.get(33550)
    if not geo or abs(geo[0] - 0.0029296875) > 1e-12 or abs(geo[1] - 0.0029296875) > 1e-12:
        raise CogError(f"ModelPixelScale differs: {geo}")
    w, h = FULL_W, FULL_H
    for i, t in enumerate(ifds):
        want = {258: 16, 259: 5, 262: 1, 277: 1, 317: 1, 322: TILE, 323: TILE, 339: 2}
        for tag, val in want.items():
            if one(t, tag) != val:
                raise CogError(f"IFD{i} tag {tag} = {t.get(tag)} (want {val})")
        if t.get(42113) != "-9999":
            raise CogError(f"IFD{i} GDAL_NODATA = {t.get(42113)!r}")
        if i > 0:
            if one(t, 254) != 1:
                raise CogError(f"IFD{i} is not a reduced-resolution overview")
            w, h = (w + 1) // 2, (h + 1) // 2
        if (one(t, 256), one(t, 257)) != (w, h):
            raise CogError(f"IFD{i} dims {(one(t, 256), one(t, 257))} != {(w, h)}")
    t = ifds[OV_IFD]
    if (one(t, 256), one(t, 257)) != (OV_W, OV_H):
        raise CogError("IFD6 is not 1920x960")
    tx, ty = -(-OV_W // TILE), -(-OV_H // TILE)
    offs, cnts = t[324], t[325]
    if len(offs) != tx * ty or len(cnts) != tx * ty:
        raise CogError("IFD6 tile table length mismatch")
    for k, (o, c) in enumerate(zip(offs, cnts)):
        if o == 0 or c == 0:
            raise CogError(f"IFD6 tile {k} is sparse (offset {o}, count {c})")
        if o + c + 4 > len(data):
            raise CogError(f"IFD6 tile {k} beyond prefix")
        if struct.unpack_from("<I", data, o - 4)[0] != c:
            raise CogError(f"IFD6 tile {k}: GDAL block leader != byte count")
        if data[o + c:o + c + 4] != data[o + c - 4:o + c]:
            raise CogError(f"IFD6 tile {k}: GDAL block trailer mismatch")
    return {"offsets": list(offs), "counts": list(cnts), "tiles_x": tx, "tiles_y": ty,
            "ifd_offset": t["_offset"], "prefix_needed": max(o + c + 4 for o, c in zip(offs, cnts))}


def decode_overview(data: bytes, info: dict) -> array.array:
    """Decode IFD 6 tiles, crop edge padding, return row-major int16 raster."""
    out = array.array("h", bytes(2 * OV_W * OV_H))
    tile_bytes = TILE * TILE * 2
    for k, (o, c) in enumerate(zip(info["offsets"], info["counts"])):
        ty, tx = divmod(k, info["tiles_x"])
        raw = lzw_decode(data[o:o + c], tile_bytes)
        tile = array.array("h")
        tile.frombytes(raw)
        if sys.byteorder != "little":
            tile.byteswap()
        x0, y0 = tx * TILE, ty * TILE
        cw = min(TILE, OV_W - x0)
        ch = min(TILE, OV_H - y0)
        for r in range(ch):
            dst = (y0 + r) * OV_W + x0
            out[dst:dst + cw] = tile[r * TILE:r * TILE + cw]
    return out


def raster_stats(r: array.array) -> dict:
    n = len(r)
    nod = r.count(NODATA)
    valid = [v for v in r if v != NODATA] if nod else list(r)
    distinct = set(valid)
    zeros = valid.count(0)
    fulls = valid.count(MAX_VALID_CODE)
    # most frequent single value over all pixels (nodata included)
    top_val, top_cnt = Counter(r).most_common(1)[0]
    return {
        "values": n, "nodata": nod, "nodata_frac": nod / n, "valid": len(valid),
        "zeros": zeros, "distinct_valid": len(distinct),
        "min_valid": min(valid) if valid else None, "max_valid": max(valid) if valid else None,
        "fulls": fulls, "above_u8": sum(1 for v in valid if v > 255),
        "top_value": top_val, "top_frac": top_cnt / n,
    }


def check_semantics(st: dict, label: str) -> None:
    if st["valid"] < MIN_VALID_FRAC * st["values"]:
        raise CogError(f"{label}: valid fraction {st['valid'] / st['values']:.3f} < {MIN_VALID_FRAC}")
    if st["min_valid"] < 0 or st["max_valid"] > MAX_VALID_CODE:
        raise CogError(f"{label}: valid range {st['min_valid']}..{st['max_valid']} outside [0,{MAX_VALID_CODE}]")
    if st["distinct_valid"] < MIN_DISTINCT_VALID:
        raise CogError(f"{label}: only {st['distinct_valid']} distinct valid codes")
    if st["top_frac"] >= MAX_ONE_VALUE_FRAC:
        raise CogError(f"{label}: one value ({st['top_value']}) covers {st['top_frac']:.3f} >= {MAX_ONE_VALUE_FRAC}")


# --------------------------------------------------------------------------
# plan / rights / listing
# --------------------------------------------------------------------------
PLAN_COLS = ["dekad", "raster_code", "url", "file_size", "md5_b64", "generation", "created",
             "updated", "prefix_bytes", "ov6_ifd_offset", "ov6_arrays_sha256", "ov6_tile_bytes"]


def read_plan(path: str) -> list[dict]:
    lines = Path(path).read_text().splitlines()
    head = lines[0].split("\t")
    if head != PLAN_COLS:
        raise CogError(f"plan header mismatch: {head}")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    for r in rows:
        for k in ("file_size", "prefix_bytes", "ov6_ifd_offset", "ov6_tile_bytes"):
            r[k] = int(r[k])
    return rows


def plan_row(plan: list[dict], dekad: str) -> dict:
    for r in plan:
        if r["dekad"] == dekad:
            return r
    raise CogError(f"dekad {dekad} not in plan")


def check_prefix(row: dict, data: bytes, full_decode: bool = True) -> dict:
    if len(data) != row["prefix_bytes"]:
        raise CogError(f"{row['dekad']}: prefix has {len(data)} bytes, plan {row['prefix_bytes']}")
    info = check_layout(data)
    if info["ifd_offset"] != row["ov6_ifd_offset"]:
        raise CogError(f"{row['dekad']}: IFD6 offset {info['ifd_offset']} != plan {row['ov6_ifd_offset']}")
    sha = arrays_sha256(info["offsets"], info["counts"])
    if sha != row["ov6_arrays_sha256"]:
        raise CogError(f"{row['dekad']}: IFD6 tile table sha256 differs from plan")
    if info["prefix_needed"] != row["prefix_bytes"]:
        raise CogError(f"{row['dekad']}: prefix end {info['prefix_needed']} != plan")
    if sum(info["counts"]) != row["ov6_tile_bytes"]:
        raise CogError(f"{row['dekad']}: IFD6 tile bytes differ from plan")
    if full_decode:
        r = decode_overview(data, info)
        st = raster_stats(r)
        check_semantics(st, row["dekad"])
        info["stats"] = st
    return info


def check_rights(path: str) -> None:
    d = json.loads(Path(path).read_text())
    if d.get("success") is not True:
        raise CogError("CKAN package_show did not succeed")
    p = d.get("result", {})
    if p.get("name") != CKAN_NAME:
        raise CogError(f"FAO catalog record name {p.get('name')!r} != {CKAN_NAME}")
    if p.get("license_id") != "CC-BY-4.0" or p.get("license_url") != "https://creativecommons.org/licenses/by/4.0/":
        raise CogError(f"license_id is {p.get('license_id')!r}, expected CC-BY-4.0")
    t = p.get("title", "")
    if "Relative root zone soil moisture" not in t or "Dekadal" not in t or "300 m" not in t or "WaPOR v3" not in t:
        raise CogError(f"unexpected record title {p.get('title')!r}")
    print(f"rights_ok name={p['name']} id={p['id']} license_id={p['license_id']} title={p.get('title')!r}")


def check_listing(plan_path: str, mapset_path: str, pages: list[str]) -> None:
    m = json.loads(Path(mapset_path).read_text())["response"]
    if (m.get("code"), m.get("scale"), m.get("overviewsResamplingAlgorithm"), m.get("tilesSize")) != \
            (MAPSET, 0.001, "AVERAGE", 256):
        raise CogError(f"mapset {MAPSET} metadata changed (code/scale/resampling/tile size)")
    items = {}
    for p in pages:
        for it in json.loads(Path(p).read_text())["response"]["items"]:
            items[it["code"]] = it
    plan = read_plan(plan_path)
    for r in plan:
        it = items.get(r["raster_code"])
        if it is None:
            raise CogError(f"{r['raster_code']} no longer listed")
        if it["downloadUrl"] != r["url"] or int(it["size"]["bytes"]) != r["file_size"]:
            raise CogError(f"{r['raster_code']}: listing url/size changed "
                           f"({it['downloadUrl']} {it['size']['bytes']}) vs plan ({r['url']} {r['file_size']})")
        if (it["dataType"], it["noDataValue"], it["width"], it["height"], it["scale"]) != \
                ("Int16", -9999.0, FULL_W, FULL_H, 0.001):
            raise CogError(f"{r['raster_code']}: raster metadata changed")
    print(f"listing_ok listed={len(items)} pinned={len(plan)}")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
def _build_one(args: tuple) -> dict:
    row, prefix_path, out_path = args
    data = Path(prefix_path).read_bytes()
    info = check_prefix(row, data, full_decode=False)
    r = decode_overview(data, info)
    st = raster_stats(r)
    check_semantics(st, row["dekad"])
    if sys.byteorder != "little":
        r.byteswap()
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as f:
        r.tofile(f)
    os.replace(tmp, out_path)
    st["dekad"] = row["dekad"]
    st["sha256"] = hashlib.sha256(Path(out_path).read_bytes()).hexdigest()
    return st


def cmd_build(plan_path: str, download_dir: str, data_root: str) -> int:
    plan = read_plan(plan_path)
    root = Path(data_root)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    jobs = []
    for r in plan:
        jobs.append((r, str(Path(download_dir) / "prefixes" / f"{r['raster_code']}.prefix"),
                     str(out_dir / f"wapor3_l1_rsm_d_{r['dekad']}_ov6.bin")))
    with ProcessPoolExecutor(max_workers=min(32, os.cpu_count() or 4)) as ex:
        stats = list(ex.map(_build_one, jobs))
    rows = []
    total = 0
    for (r, _, out), st in zip(jobs, stats):
        size = os.path.getsize(out)
        if size != 2 * OV_W * OV_H:
            raise CogError(f"{out}: size {size}")
        total += size
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, root),
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": size, "value_count": OV_W * OV_H,
            "sample_shape": [OV_H, OV_W], "dekad": r["dekad"], "raster_code": r["raster_code"],
            "source_url": r["url"], "source_ifd": OV_IFD, "nodata_value": NODATA,
            "nodata_count": st["nodata"], "nodata_frac": round(st["nodata_frac"], 6),
            "zero_count": st["zeros"], "full_count": st["fulls"], "distinct_valid": st["distinct_valid"],
            "min_valid": st["min_valid"], "max_valid": st["max_valid"],
            "valid_above_255": st["above_u8"], "top_value": st["top_value"],
            "top_frac": round(st["top_frac"], 6), "sha256": st["sha256"],
        })
        print(f"sample {r['dekad']} nodata={st['nodata_frac']:.4f} zeros={st['zeros']} fulls={st['fulls']} "
              f"distinct={st['distinct_valid']} min={st['min_valid']} max={st['max_valid']} >255={st['above_u8']}")
    with open(idx_dir / "samples.jsonl.tmp", "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    (filt_dir / "build_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True))
    print(f"build_ok samples={len(rows)} total_bytes={total}")
    return 0


# --------------------------------------------------------------------------
# self-test: synthetic BigTIFF with the pinned 10-IFD structure is too big to
# synthesize at full size, so the test checks (1) LZW round trips including
# the KwKwK case, clears and 12-bit saturation, (2) BigTIFF parsing, GDAL
# leader/trailer checks and edge cropping via a scaled-down image.
# --------------------------------------------------------------------------
def _lcg(seed: int):
    x = seed & 0xFFFFFFFF
    while True:
        x = (1103515245 * x + 12345) & 0x7FFFFFFF
        yield x


def synth_bigtiff(width: int, height: int, values: array.array) -> bytes:
    """Minimal tiled BigTIFF (one IFD, LZW Int16) with GDAL leaders/trailers."""
    tx, ty = -(-width // TILE), -(-height // TILE)
    tiles = []
    for k in range(tx * ty):
        y, x = divmod(k, tx)
        t = array.array("h", [NODATA] * (TILE * TILE))
        for r in range(TILE):
            yy = y * TILE + r
            if yy >= height:
                break
            cw = min(TILE, width - x * TILE)
            t[r * TILE:r * TILE + cw] = values[yy * width + x * TILE: yy * width + x * TILE + cw]
        tiles.append(lzw_encode(t.tobytes(), clear_every=700 if k % 2 else None))
    n_entries = 12
    ifd_off = 16
    ifd_len = 8 + 20 * n_entries + 8
    arr_off = ifd_off + ifd_len
    cnt_off = arr_off + 8 * len(tiles)
    nod_off = cnt_off + 8 * len(tiles)
    data_off = nod_off + 8
    offsets, pos = [], data_off
    body = bytearray()
    for t in tiles:
        body += struct.pack("<I", len(t)) + t + t[-4:]
        offsets.append(pos + 4)
        pos += len(t) + 8
    ent = [(256, 4, 1, width), (257, 4, 1, height), (258, 3, 1, 16), (259, 3, 1, 5), (262, 3, 1, 1),
           (277, 3, 1, 1), (317, 3, 1, 1), (322, 3, 1, TILE), (323, 3, 1, TILE),
           (324, 16, len(tiles), arr_off if len(tiles) > 1 else offsets[0]),
           (325, 16, len(tiles), cnt_off if len(tiles) > 1 else len(tiles[0])), (339, 3, 1, 2)]
    out = bytearray(b"II+\x00" + struct.pack("<HHQ", 8, 0, ifd_off))
    out += struct.pack("<Q", n_entries)
    for tag, typ, cnt, val in ent:
        out += struct.pack("<HHQQ", tag, typ, cnt, val)
    out += struct.pack("<Q", 0)
    out += struct.pack("<%dQ" % len(tiles), *offsets)
    out += struct.pack("<%dQ" % len(tiles), *[len(t) for t in tiles])
    out += b"\x00" * 8
    assert len(out) == data_off
    return bytes(out + body)


def selftest() -> int:
    g = _lcg(7)
    cases = [b"", b"A", b"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", b"ABABABABABABABABAB" * 50,
             bytes(next(g) & 0xFF for _ in range(70000)),
             bytes((next(g) >> 8) & 0x07 for _ in range(90000))]
    for c in cases:
        for ce in (None, 500):
            enc = lzw_encode(c, clear_every=ce)
            if lzw_decode(enc, len(c)) != c:
                raise CogError("LZW round trip failed")
    try:
        lzw_decode(lzw_encode(b"xyz"), 4)
        raise SystemExit("length check did not fire")
    except CogError:
        pass
    # scaled synthetic raster: 600x300 -> 3x2 tiles with right/bottom padding
    w, h = 600, 300
    vals = array.array("h")
    for y in range(h):
        for x in range(w):
            v = next(g)
            vals.append(NODATA if (x + y) % 7 == 0 else (v % 1001 if y % 3 else (x * 37 + y) % 1000))
    tif = synth_bigtiff(w, h, vals)
    ifds = parse_bigtiff(tif)
    t = ifds[0]
    info = {"offsets": t[324], "counts": t[325], "tiles_x": 3}
    for o, c in zip(info["offsets"], info["counts"]):
        assert struct.unpack_from("<I", tif, o - 4)[0] == c and tif[o + c:o + c + 4] == tif[o + c - 4:o + c]
    # decode with the generic cropper using a temporary geometry
    global OV_W, OV_H
    saved = OV_W, OV_H
    OV_W, OV_H = w, h
    try:
        r = decode_overview(tif, info)
    finally:
        OV_W, OV_H = saved
    if r.tobytes() != vals.tobytes():
        raise CogError("synthetic BigTIFF decode/crop mismatch")
    st = raster_stats(r)
    if st["nodata"] != sum(1 for v in vals if v == NODATA):
        raise CogError("nodata count mismatch")
    print("selftest_ok lzw_cases=%d synthetic=%dx%d tiles=%d" % (len(cases) * 2, w, h, len(info["offsets"])))
    return 0


def main() -> int:
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        return 2
    try:
        if a[0] == "selftest":
            return selftest()
        if a[0] == "check-prefix":
            row = plan_row(read_plan(a[1]), a[2])
            info = check_prefix(row, Path(a[3]).read_bytes(), full_decode=True)
            st = info["stats"]
            print(f"prefix_ok dekad={row['dekad']} nodata={st['nodata_frac']:.4f} "
                  f"distinct={st['distinct_valid']} max={st['max_valid']} top_frac={st['top_frac']:.4f}")
            return 0
        if a[0] == "check-rights":
            check_rights(a[1])
            return 0
        if a[0] == "check-listing":
            check_listing(a[1], a[2], a[3:])
            return 0
        if a[0] == "build":
            return cmd_build(a[1], a[2], a[3])
    except CogError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
