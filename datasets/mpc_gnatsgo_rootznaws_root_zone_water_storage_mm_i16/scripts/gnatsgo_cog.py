#!/usr/bin/env python3
"""Classic-TIFF / COG helpers for the gNATSGO rootznaws int16 recipe (pure stdlib).

The recipe never holds a whole COG locally. For each pinned tile it keeps
  <item>.hdr    the first header_bytes bytes of the COG (IFD chain + tag data)
  <item>.ifd3   the contiguous byte span [span_start, span_end) that holds the
                16 Deflate tiles of the file's own overview IFD 3 (2048x2048)
  <item>.ifd0t  one full-resolution IFD 0 tile (512x512 at 10 m), used only to
                prove that IFD 3 is a stride-8 decimation of the native values
                (IFD3[i][j] == IFD0[8i][8j] over the 64x64 window it covers)
and decodes IFD 3 from the first two pieces.

Subcommands
  selftest                       synthetic int16 TIFF round trip (multi-IFD
                                 chain, IFDs beyond the first header buffer,
                                 edge-tile crop, tag rejection, decimation
                                 check positive and negative)
  check-plan PLAN SEARCH_JSON    pinned plan vs the live STAC listing
  check-header ITEM PLAN HDR     header structure/sha256/offsets vs the pin
  check-span ITEM PLAN HDR SPAN IFD0T
                                 IFD 3 decodes, passes content bounds, and
                                 matches the native IFD 0 tile at stride 8
  check-rights COLLECTION_JSON   STAC collection license/provider/asset check
  sas SAS_JSON                   print the SAS query string (never logged)
"""
from __future__ import annotations

import array
import collections
import hashlib
import json
import struct
import sys
import zlib

ASSET = "rootznaws"
LEVEL = 3
TILE = 512
NODATA = -9999
HEADER_BYTES = 16384
ESIZE = 2
PLAN_HEADER = [
    "order_index", "item_id", "href", "file_size", "proj_bbox", "header_bytes", "header_sha256",
    "level0_width", "level0_height", "ifd3_width", "ifd3_height", "ifd3_span_start", "ifd3_span_end",
    "ifd3_tile_offsets", "ifd3_tile_bytecounts", "ifd0_check_tile_index", "ifd0_check_tile_offset",
    "ifd0_check_tile_bytecount", "ifd5_fill_estimate", "ifd5_gt255_share",
]
HREF_PREFIX = "https://soils.blob.core.windows.net/gnatsgo/july2020/tiles/"

TYPE_FMT = {1: ("B", 1), 2: ("s", 1), 3: ("H", 2), 4: ("I", 4), 6: ("b", 1), 7: ("B", 1),
            8: ("h", 2), 9: ("i", 4), 11: ("f", 4), 12: ("d", 8), 16: ("Q", 8), 17: ("q", 8)}
TYPE_FMT[5] = ("I", 8)   # RATIONAL: two uint32 per value
TYPE_FMT[10] = ("i", 8)  # SRATIONAL


class NeedMore(Exception):
    """The header buffer is too short; .needed holds the byte count required."""

    def __init__(self, needed: int):
        super().__init__(f"header needs at least {needed} bytes")
        self.needed = needed


def parse_ifds(buf: bytes) -> list[dict[int, object]]:
    """Walk the classic little-endian TIFF IFD chain held in buf."""
    if len(buf) < 8:
        raise NeedMore(8)
    if buf[:4] != b"II*\x00":
        raise ValueError(f"not a classic little-endian TIFF (magic {buf[:4]!r})")
    off = struct.unpack_from("<I", buf, 4)[0]
    ifds: list[dict[int, object]] = []
    seen = set()
    while off:
        if off in seen or len(ifds) > 64:
            raise ValueError("IFD chain loops")
        seen.add(off)
        if off + 2 > len(buf):
            raise NeedMore(off + 2)
        n = struct.unpack_from("<H", buf, off)[0]
        end = off + 2 + 12 * n + 4
        if end > len(buf):
            raise NeedMore(end)
        tags: dict[int, object] = {}
        for i in range(n):
            pos = off + 2 + 12 * i
            tag, typ, cnt = struct.unpack_from("<HHI", buf, pos)
            if typ not in TYPE_FMT:
                raise ValueError(f"unsupported TIFF type {typ} for tag {tag}")
            fmt, size = TYPE_FMT[typ]
            nbytes = size * cnt
            if nbytes <= 4:
                raw = buf[pos + 8: pos + 8 + nbytes]
            else:
                vptr = struct.unpack_from("<I", buf, pos + 8)[0]
                if vptr + nbytes > len(buf):
                    raise NeedMore(vptr + nbytes)
                raw = buf[vptr: vptr + nbytes]
            if typ == 2:
                tags[tag] = raw.rstrip(b"\x00").decode("latin-1")
            else:
                k = cnt * (2 if typ in (5, 10) else 1)
                tags[tag] = struct.unpack("<%d%s" % (k, fmt), raw)
        ifds.append(tags)
        off = struct.unpack_from("<I", buf, off + 2 + 12 * n)[0]
    return ifds


def scalar(tags: dict, tag: int, default=None):
    v = tags.get(tag, default)
    if isinstance(v, tuple):
        if len(v) != 1:
            raise ValueError(f"tag {tag} expected one value, got {len(v)}")
        return v[0]
    return v


def level_info(ifds: list[dict], level: int = LEVEL, tile: int = TILE) -> dict:
    """Validate one IFD (int16, Deflate, no predictor, tiled) and return geometry and tile pointers."""
    if len(ifds) <= level:
        raise ValueError(f"TIFF has {len(ifds)} IFDs, need IFD {level}")
    t = ifds[level]
    want = {258: 16, 259: 8, 277: 1, 339: 2, 322: tile, 323: tile}
    for tag, val in want.items():
        got = scalar(t, tag)
        if got != val:
            raise ValueError(f"IFD {level} tag {tag} = {got!r}, expected {val}")
    if scalar(t, 317, 1) != 1:
        raise ValueError(f"IFD {level} Predictor {scalar(t, 317)!r}, expected 1")
    if scalar(t, 284, 1) != 1:
        raise ValueError(f"IFD {level} PlanarConfiguration {scalar(t, 284)!r}, expected 1")
    if level and scalar(t, 254, 0) != 1:
        raise ValueError(f"IFD {level} NewSubfileType {scalar(t, 254)!r}, expected 1 (reduced-resolution overview)")
    nod = t.get(42113, ifds[0].get(42113))
    if nod is None or float(str(nod).strip()) != NODATA:
        raise ValueError(f"IFD {level} GDAL_NODATA {nod!r}, expected -9999")
    w, h = scalar(t, 256), scalar(t, 257)
    w0, h0 = scalar(ifds[0], 256), scalar(ifds[0], 257)
    f = 1 << level
    if (w, h) != (-(-w0 // f), -(-h0 // f)):
        raise ValueError(f"IFD {level} size {w}x{h} is not ceil(level0 {w0}x{h0} / {f})")
    offs, cnts = t.get(324), t.get(325)
    ntiles = -(-w // tile) * -(-h // tile)
    if offs is None or cnts is None or len(offs) != ntiles or len(cnts) != ntiles:
        raise ValueError(f"IFD {level} tile pointer count mismatch (need {ntiles})")
    if min(cnts) <= 0 or min(offs) <= 0:
        raise ValueError(f"IFD {level} has sparse/empty tiles")
    return {"width": w, "height": h, "level0_width": w0, "level0_height": h0, "tile": tile,
            "offsets": list(offs), "bytecounts": list(cnts),
            "span_start": min(offs), "span_end": max(o + c for o, c in zip(offs, cnts))}


def inflate_tile(blob: bytes, tile: int = TILE) -> bytes:
    raw = zlib.decompress(blob)
    if len(raw) != tile * tile * ESIZE:
        raise ValueError(f"tile inflated to {len(raw)} bytes, expected {tile * tile * ESIZE}")
    return raw


def inflate_tiles(info: dict, span: bytes, span_start: int) -> list[bytes]:
    out = []
    for k, (o, c) in enumerate(zip(info["offsets"], info["bytecounts"])):
        lo = o - span_start
        if lo < 0 or lo + c > len(span):
            raise ValueError(f"tile {k} [{o},{o + c}) outside local span")
        try:
            out.append(inflate_tile(span[lo: lo + c], info["tile"]))
        except ValueError as e:
            raise ValueError(f"tile {k}: {e}")
    return out


def stitch(info: dict, tiles: list[bytes]) -> bytes:
    """Row-major (north row first) height x width int16 LE raster, edge tiles cropped."""
    w, h, tile = info["width"], info["height"], info["tile"]
    across = -(-w // tile)
    rows = []
    for ty in range(-(-h // tile)):
        nrows = min(tile, h - ty * tile)
        for y in range(nrows):
            parts = []
            for tx in range(across):
                ncols = min(tile, w - tx * tile)
                src = tiles[ty * across + tx]
                parts.append(src[y * tile * ESIZE: (y * tile + ncols) * ESIZE])
            rows.append(b"".join(parts))
    out = b"".join(rows)
    assert len(out) == w * h * ESIZE
    return out


def as_i16(raw: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def decimation_check(raster: bytes, width: int, ifd0_tile: bytes, ifd0_index: int, level0_width: int,
                     level: int = LEVEL, tile: int = TILE) -> dict:
    """Compare the IFD-`level` raster with one native IFD 0 tile: out[i][j] must equal IFD0[f*i][f*j]."""
    f = 1 << level
    across0 = -(-level0_width // tile)
    ty0, tx0 = divmod(ifd0_index, across0)
    r = as_i16(raster)
    t0 = as_i16(ifd0_tile)
    side = tile // f
    match = total = valid_compared = 0
    for i in range(side):
        orow = (ty0 * tile) // f + i
        for j in range(side):
            ocol = (tx0 * tile) // f + j
            a = r[orow * width + ocol]
            b = t0[(f * i) * tile + f * j]
            total += 1
            if a == b:
                match += 1
                if a != NODATA:
                    valid_compared += 1
    return {"compared": total, "matched": match, "valid_matched": valid_compared}


def raster_stats(raster: bytes, width: int, height: int) -> dict:
    """Stats on stored int16 values; nodata (-9999) excluded from min/max/distinct/shares."""
    vals = as_i16(raster)
    cnt = collections.Counter(vals)
    n = len(vals)
    nod = cnt.pop(NODATA, 0)
    valid = n - nod
    distinct = sorted(cnt)
    gt255 = sum(c for v, c in cnt.items() if v > 255)
    top_value, top_count = (cnt.most_common(1)[0] if cnt else (None, 0))
    # run lengths along rows (row-major order, runs broken at row ends), all pixels incl. nodata
    runs = 0
    for r in range(height):
        row = vals[r * width: (r + 1) * width]
        runs += 1 + sum(1 for x, y in zip(row, row[1:]) if x != y)
    eq_v = tot = 0
    for r in range(0, height - 1, 16):
        a = vals[r * width: (r + 1) * width]
        b = vals[(r + 1) * width: (r + 2) * width]
        eq_v += sum(1 for x, y in zip(a, b) if x == y)
        tot += width
    return {
        "value_count": n,
        "nodata_count": nod,
        "fill_fraction": nod / n,
        "valid_count": valid,
        "distinct_valid": len(distinct),
        "min": distinct[0] if distinct else None,
        "max": distinct[-1] if distinct else None,
        "gt255_share_of_valid": gt255 / valid if valid else 0.0,
        "top_value": top_value,
        "top_value_fraction": top_count / n,
        "mean_row_run_length": n / runs,
        "vertical_equal_fraction": eq_v / tot if tot else 0.0,
    }


# Shared quality bounds (verify.sh re-applies them independently).
BOUNDS = {
    "max_fill_fraction": 0.50,
    "min_distinct_valid": 16,
    "min_valid_range": 50,
    "value_lo": 0,
    "value_hi": 1500,
    "max_top_value_fraction": 0.80,
    "min_vertical_equal_fraction": 0.25,
    "min_gt255_share_of_valid": 0.25,
}


def stats_problems(st: dict) -> list[str]:
    p = []
    b = BOUNDS
    if st["fill_fraction"] > b["max_fill_fraction"]:
        p.append(f"fill fraction {st['fill_fraction']:.4f} > {b['max_fill_fraction']}")
    if st["distinct_valid"] < b["min_distinct_valid"]:
        p.append(f"only {st['distinct_valid']} distinct valid values")
    if st["min"] is None or st["max"] - st["min"] < b["min_valid_range"]:
        p.append("degenerate valid range")
    elif st["min"] < b["value_lo"] or st["max"] > b["value_hi"]:
        p.append(f"valid values outside [{b['value_lo']},{b['value_hi']}] mm: {st['min']}..{st['max']}")
    if st["top_value_fraction"] >= b["max_top_value_fraction"]:
        p.append(f"one value covers {st['top_value_fraction']:.3f} of the raster")
    if st["vertical_equal_fraction"] < b["min_vertical_equal_fraction"]:
        p.append(f"vertical neighbour equality {st['vertical_equal_fraction']:.3f} too low (decode/stitch error?)")
    if st["gt255_share_of_valid"] < b["min_gt255_share_of_valid"]:
        p.append(f"only {st['gt255_share_of_valid']:.3f} of valid values exceed 255 (width honesty)")
    return p


# ---------------------------------------------------------------- plan I/O

INT_FIELDS = ("order_index", "file_size", "header_bytes", "level0_width", "level0_height", "ifd3_width",
              "ifd3_height", "ifd3_span_start", "ifd3_span_end", "ifd0_check_tile_index",
              "ifd0_check_tile_offset", "ifd0_check_tile_bytecount")


def read_plan(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as fh:
        lines = [ln.rstrip("\n") for ln in fh if ln.strip()]
    head = lines[0].split("\t")
    if head != PLAN_HEADER:
        raise SystemExit(f"FATAL: plan header {head} != {PLAN_HEADER}")
    rows = []
    for ln in lines[1:]:
        f = ln.split("\t")
        if len(f) != len(PLAN_HEADER):
            raise SystemExit(f"FATAL: malformed plan row {ln[:80]}")
        r = dict(zip(PLAN_HEADER, f))
        for k in INT_FIELDS:
            r[k] = int(r[k])
        r["ifd3_tile_offsets"] = [int(x) for x in r["ifd3_tile_offsets"].split(",")]
        r["ifd3_tile_bytecounts"] = [int(x) for x in r["ifd3_tile_bytecounts"].split(",")]
        r["proj_bbox"] = [float(x) for x in r["proj_bbox"].split(",")]
        r["ifd5_fill_estimate"] = float(r["ifd5_fill_estimate"])
        r["ifd5_gt255_share"] = float(r["ifd5_gt255_share"])
        rows.append(r)
    return rows


def plan_row(plan: list[dict], item_id: str) -> dict:
    for r in plan:
        if r["item_id"] == item_id:
            return r
    raise SystemExit(f"FATAL: {item_id} not in plan")


def header_info(row: dict, hdr: bytes) -> dict:
    if len(hdr) != row["header_bytes"]:
        raise ValueError(f"header is {len(hdr)} bytes, pinned {row['header_bytes']}")
    sha = hashlib.sha256(hdr).hexdigest()
    if sha != row["header_sha256"]:
        raise ValueError(f"header sha256 {sha} != pinned {row['header_sha256']}")
    ifds = parse_ifds(hdr)
    info = level_info(ifds)
    i0 = level_info(ifds, 0)
    k = row["ifd0_check_tile_index"]
    checks = {
        "level0_width": info["level0_width"], "level0_height": info["level0_height"],
        "ifd3_width": info["width"], "ifd3_height": info["height"],
        "ifd3_span_start": info["span_start"], "ifd3_span_end": info["span_end"],
        "ifd3_tile_offsets": info["offsets"], "ifd3_tile_bytecounts": info["bytecounts"],
        "ifd0_check_tile_offset": i0["offsets"][k], "ifd0_check_tile_bytecount": i0["bytecounts"][k],
    }
    for key, v in checks.items():
        if row[key] != v:
            raise ValueError(f"{key} parsed {v!r} != pinned {row[key]!r}")
    return info


def decode_item(row: dict, hdr: bytes, span: bytes) -> tuple[dict, bytes]:
    info = header_info(row, hdr)
    if len(span) != info["span_end"] - info["span_start"]:
        raise ValueError(f"span is {len(span)} bytes, expected {info['span_end'] - info['span_start']}")
    return info, stitch(info, inflate_tiles(info, span, info["span_start"]))


def check_item(row: dict, hdr: bytes, span: bytes, ifd0t: bytes) -> tuple[dict, bytes, dict, dict]:
    """Decode IFD 3, apply content bounds and the stride-8 native-value check; raise ValueError on failure."""
    info, raster = decode_item(row, hdr, span)
    if len(ifd0t) != row["ifd0_check_tile_bytecount"]:
        raise ValueError(f"IFD 0 check tile is {len(ifd0t)} bytes, pinned {row['ifd0_check_tile_bytecount']}")
    dec = decimation_check(raster, info["width"], inflate_tile(ifd0t), row["ifd0_check_tile_index"],
                           info["level0_width"])
    if dec["matched"] != dec["compared"]:
        raise ValueError(f"IFD 3 is not a stride-8 decimation of IFD 0: {dec['matched']}/{dec['compared']} match")
    if dec["valid_matched"] < dec["compared"] // 4:
        raise ValueError(f"decimation window has only {dec['valid_matched']} valid pixels")
    st = raster_stats(raster, info["width"], info["height"])
    probs = stats_problems(st)
    if probs:
        raise ValueError("; ".join(probs))
    return info, raster, st, dec


# ---------------------------------------------------------------- selftest

def build_synthetic_tiff(level0: tuple[int, int], nlevels: int, tile: int, pad_to: int, averaged: bool = False):
    """Return (tiff_bytes, levels_rasters). Each overview is the stride-2^k decimation of level 0
    (or a 2x2-ish average when averaged=True, to exercise the decimation check)."""
    w0, h0 = level0

    def value(i, j):
        if (i // 7 * 5 + j // 11 * 3) % 29 == 0:
            return NODATA
        return (((i // 6) * 37 + (j // 9) * 13) % 640)

    base = [[value(i, j) for j in range(w0)] for i in range(h0)]
    levels = []
    for lv in range(nlevels):
        f = 1 << lv
        w, h = -(-w0 // f), -(-h0 // f)
        if averaged and lv:
            grid = [[(base[min(f * i, h0 - 1)][min(f * j, w0 - 1)] + base[min(f * i + 1, h0 - 1)][min(f * j + 1, w0 - 1)]) // 2
                     for j in range(w)] for i in range(h)]
        else:
            grid = [[base[f * i][f * j] for j in range(w)] for i in range(h)]
        levels.append((w, h, grid))
    out = bytearray(b"II*\x00\x00\x00\x00\x00")
    out += b"\x00" * max(0, pad_to - len(out))  # push IFDs beyond the first header buffer
    ptrs_by_level = []
    for (w, h, grid) in levels:
        ptrs = []
        for ty in range(-(-h // tile)):
            for tx in range(-(-w // tile)):
                t = array.array("h", [NODATA] * (tile * tile))
                for y in range(tile):
                    for x in range(tile):
                        i, j = ty * tile + y, tx * tile + x
                        if i < h and j < w:
                            t[y * tile + x] = grid[i][j]
                if sys.byteorder != "little":
                    t.byteswap()
                c = zlib.compress(t.tobytes(), 6)
                out += struct.pack("<I", len(c))  # GDAL-style 4-byte leader
                ptrs.append((len(out), len(c)))
                out += c
                out += c[-4:]  # trailer
        ptrs_by_level.append(ptrs)
    ifd_offsets = []
    nod = b"-9999\x00"
    for li, (w, h, _) in enumerate(levels):
        ptrs = ptrs_by_level[li]
        n_t = len(ptrs)
        offs = [p for p, _ in ptrs]
        cnts = [c for _, c in ptrs]
        offs_pos = len(out)
        out += struct.pack("<%dI" % n_t, *offs)
        cnts_pos = len(out)
        out += struct.pack("<%dI" % n_t, *cnts)
        nod_pos = len(out)
        out += nod
        if len(out) % 2:
            out += b"\x00"
        entries = [(254, 4, 1, 1 if li else 0), (256, 4, 1, w), (257, 4, 1, h), (258, 3, 1, 16),
                   (259, 3, 1, 8), (262, 3, 1, 1), (277, 3, 1, 1), (284, 3, 1, 1), (317, 3, 1, 1),
                   (322, 3, 1, tile), (323, 3, 1, tile),
                   (324, 4, n_t, offs[0] if n_t == 1 else offs_pos),
                   (325, 4, n_t, cnts[0] if n_t == 1 else cnts_pos),
                   (339, 3, 1, 2), (42113, 2, len(nod), nod_pos)]
        ifd_offsets.append(len(out))
        out += struct.pack("<H", len(entries))
        for tag, typ, cnt, val in entries:
            if typ == 3 and cnt == 1:
                out += struct.pack("<HHIHH", tag, typ, cnt, val, 0)
            else:
                out += struct.pack("<HHII", tag, typ, cnt, val)
        out += b"\x00\x00\x00\x00"  # next-IFD pointer, patched below
    for a, b in zip(ifd_offsets, ifd_offsets[1:] + [0]):
        n = struct.unpack_from("<H", out, a)[0]
        struct.pack_into("<I", out, a + 2 + 12 * n, b)
    struct.pack_into("<I", out, 4, ifd_offsets[0])
    return bytes(out), levels


def selftest() -> None:
    tile = 32
    lvl = 2  # factor 4 in the synthetic file
    tiff, levels = build_synthetic_tiff((300, 260), 4, tile, pad_to=HEADER_BYTES + 5000)
    try:
        parse_ifds(tiff[:HEADER_BYTES])
        raise SystemExit("selftest FAIL: NeedMore not raised for IFDs beyond the header buffer")
    except NeedMore as e:
        assert e.needed > HEADER_BYTES
    ifds = parse_ifds(tiff)
    assert len(ifds) == 4
    info = level_info(ifds, level=lvl, tile=tile)
    w, h, grid = levels[lvl]
    assert (info["width"], info["height"]) == (w, h) == (75, 65)
    span = tiff[info["span_start"]: info["span_end"]]
    tiles = []
    for k, (o, c) in enumerate(zip(info["offsets"], info["bytecounts"])):
        tiles.append(inflate_tile(span[o - info["span_start"]: o - info["span_start"] + c], tile))
    got = stitch(info, tiles)
    expected = array.array("h", [v for row in grid for v in row])
    if sys.byteorder != "little":
        expected.byteswap()
    if got != expected.tobytes():
        raise SystemExit("selftest FAIL: stitched raster differs from synthetic truth")
    i0 = level_info(ifds, 0, tile=tile)
    k0 = 1 * (-(-300 // tile)) + 2  # an interior level-0 tile
    t0 = inflate_tile(tiff[i0["offsets"][k0]: i0["offsets"][k0] + i0["bytecounts"][k0]], tile)
    dec = decimation_check(got, w, t0, k0, 300, level=lvl, tile=tile)
    assert dec["matched"] == dec["compared"] == (tile // 4) ** 2, dec
    # an averaged overview must fail the decimation check
    tiff_avg, _ = build_synthetic_tiff((300, 260), 4, tile, pad_to=64, averaged=True)
    ifa = parse_ifds(tiff_avg)
    ia = level_info(ifa, level=lvl, tile=tile)
    ta = [inflate_tile(tiff_avg[o: o + c], tile) for o, c in zip(ia["offsets"], ia["bytecounts"])]
    ga = stitch(ia, ta)
    i0a = level_info(ifa, 0, tile=tile)
    t0a = inflate_tile(tiff_avg[i0a["offsets"][k0]: i0a["offsets"][k0] + i0a["bytecounts"][k0]], tile)
    da = decimation_check(ga, w, t0a, k0, 300, level=lvl, tile=tile)
    if da["matched"] == da["compared"]:
        raise SystemExit("selftest FAIL: averaged overview passed the decimation check")
    st = raster_stats(got, w, h)
    assert st["nodata_count"] > 0 and st["min"] >= 0 and st["max"] < 640, st
    # wrong compression / predictor / sample format / width must be rejected
    for tag, bad in ((259, 5), (317, 2), (339, 1), (258, 32)):
        mutated = [dict(t) for t in ifds]
        mutated[lvl][tag] = (bad,)
        try:
            level_info(mutated, level=lvl, tile=tile)
            raise SystemExit(f"selftest FAIL: tag {tag}={bad} accepted")
        except ValueError:
            pass
    print("selftest ok: synthetic int16 4-IFD COG (IFDs beyond header buffer, 32-px tiles, edge crop 75x65) "
          "decoded byte-exact; decimation check passes on stride overview and fails on averaged one")


# ---------------------------------------------------------------- CLI

def main(argv: list[str]) -> None:
    cmd = argv[0] if argv else ""
    if cmd == "selftest":
        selftest()
    elif cmd == "sas":
        with open(argv[1], encoding="utf-8") as fh:
            d = json.load(fh)
        q = d.get("token", "")
        if "sig=" not in q or "se=" not in q:
            raise SystemExit("FATAL: SAS response lacks a signed query")
        print(q)
    elif cmd == "check-rights":
        with open(argv[1], encoding="utf-8") as fh:
            d = json.load(fh)
        if d.get("id") != "gnatsgo-rasters" or d.get("license") != "CC0-1.0":
            raise SystemExit(f"FATAL: collection id/license {d.get('id')!r}/{d.get('license')!r}, expected gnatsgo-rasters/CC0-1.0")
        provs = {p.get("name"): p.get("roles", []) for p in d.get("providers", [])}
        nrcs = [n for n in provs if "Natural Resources Conservation Service" in (n or "")]
        if not nrcs or "licensor" not in provs[nrcs[0]]:
            raise SystemExit("FATAL: USDA-NRCS licensor not listed among providers")
        desc = d.get("item_assets", {}).get(ASSET, {}).get("description", "")
        if "available water storage" not in desc or "mm" not in desc:
            raise SystemExit(f"FATAL: {ASSET} item asset missing or undocumented")
        print(f"rights_ok license={d['license']} licensor={nrcs[0]!r} asset={ASSET}")
    elif cmd == "check-plan":
        plan = read_plan(argv[1])
        with open(argv[2], encoding="utf-8") as fh:
            feats = json.load(fh)["features"]
        conus = {f["id"]: f for f in feats if f["id"].startswith("conus_")}
        if len(conus) != 357:
            raise SystemExit(f"FATAL: STAC listing has {len(conus)} conus items, expected 357")
        ids = set()
        for r in plan:
            f = conus.get(r["item_id"])
            if f is None:
                raise SystemExit(f"FATAL: pinned item {r['item_id']} not in the STAC listing")
            a = f.get("assets", {}).get(ASSET, {})
            if a.get("href") != r["href"] or int(a.get("file:size", -1)) != r["file_size"]:
                raise SystemExit(f"FATAL: {r['item_id']} href/file:size changed: {a.get('href')} {a.get('file:size')}")
            if not r["href"].startswith(HREF_PREFIX) or f"/{ASSET}_" not in r["href"] or r["item_id"] in ids:
                raise SystemExit(f"FATAL: bad or duplicate plan row {r['item_id']}")
            if f["properties"].get("proj:shape") != [16384, 16384]:
                raise SystemExit(f"FATAL: {r['item_id']} is not a full 16384x16384 tile")
            ids.add(r["item_id"])
        print(f"plan_ok items={len(plan)} conus_listed={len(conus)} "
              f"ifd3_span_bytes={sum(r['ifd3_span_end'] - r['ifd3_span_start'] for r in plan)}")
    elif cmd == "check-header":
        row = plan_row(read_plan(argv[2]), argv[1])
        with open(argv[3], "rb") as fh:
            info = header_info(row, fh.read())
        print(f"header_ok {argv[1]} ifd3={info['width']}x{info['height']} span={info['span_start']}-{info['span_end']}")
    elif cmd == "check-span":
        row = plan_row(read_plan(argv[2]), argv[1])
        blobs = []
        for p in argv[3:6]:
            with open(p, "rb") as fh:
                blobs.append(fh.read())
        try:
            info, raster, st, dec = check_item(row, *blobs)
        except ValueError as e:
            raise SystemExit(f"FATAL: {argv[1]} IFD 3 invalid: {e}")
        print(f"span_ok {argv[1]} fill={st['fill_fraction']:.4f} distinct={st['distinct_valid']} "
              f"range={st['min']}..{st['max']} gt255={st['gt255_share_of_valid']:.3f} "
              f"decimation={dec['matched']}/{dec['compared']} (valid {dec['valid_matched']})")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
