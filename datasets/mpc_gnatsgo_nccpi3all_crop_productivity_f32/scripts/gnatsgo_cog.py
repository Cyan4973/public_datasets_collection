#!/usr/bin/env python3
"""Classic-TIFF / COG helpers for the gNATSGO nccpi3all recipe (pure stdlib).

The recipe never holds a whole COG locally. For each pinned tile it keeps
  <item>.hdr   the first HEADER_BYTES bytes of the COG (IFD chain + tag data)
  <item>.ifd3  the contiguous byte span [span_start, span_end) that holds the
               16 Deflate tiles of the file's own overview IFD 3
and decodes IFD 3 from those two pieces.

Subcommands
  selftest                       synthetic TIFF round trip (multi-IFD chain,
                                 IFD beyond the first 64 KB, edge-tile crop)
  check-plan PLAN SEARCH_JSON    pinned plan vs the live STAC listing
  check-header PLAN_ROW_ID PLAN HDR
                                 header structure/sha256/offsets vs the pin
  check-span PLAN_ROW_ID PLAN HDR SPAN
                                 every IFD-3 tile inflates to 512*512*4 bytes
  check-rights COLLECTION_JSON   STAC collection license/provider/asset check
  sas SAS_JSON                   print the SAS query string (never logged)
"""
from __future__ import annotations

import array
import collections
import hashlib
import json
import math
import struct
import sys
import zlib

LEVEL = 3
TILE = 512
NODATA = -9999.0
HEADER_BYTES = 65536
PLAN_HEADER = [
    "order_index", "item_id", "href", "file_size", "proj_bbox", "header_bytes", "header_sha256",
    "level0_width", "level0_height", "ifd3_width", "ifd3_height", "ifd3_span_start", "ifd3_span_end",
    "ifd3_tile_offsets", "ifd3_tile_bytecounts", "ifd5_fill_estimate",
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
    """Validate the target IFD and return its geometry and tile pointers."""
    if len(ifds) <= level:
        raise ValueError(f"TIFF has {len(ifds)} IFDs, need IFD {level}")
    t = ifds[level]
    want = {258: 32, 259: 8, 277: 1, 339: 3, 322: tile, 323: tile}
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


def inflate_tiles(info: dict, span: bytes, span_start: int) -> list[bytes]:
    tile = info["tile"]
    want = tile * tile * 4
    out = []
    for k, (o, c) in enumerate(zip(info["offsets"], info["bytecounts"])):
        lo = o - span_start
        if lo < 0 or lo + c > len(span):
            raise ValueError(f"tile {k} [{o},{o + c}) outside local span")
        raw = zlib.decompress(span[lo: lo + c])
        if len(raw) != want:
            raise ValueError(f"tile {k} inflated to {len(raw)} bytes, expected {want}")
        out.append(raw)
    return out


def stitch(info: dict, tiles: list[bytes]) -> bytes:
    """Row-major (north row first) height x width float32 LE raster, edge tiles cropped."""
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
                parts.append(src[y * tile * 4: (y * tile + ncols) * 4])
            rows.append(b"".join(parts))
    out = b"".join(rows)
    assert len(out) == w * h * 4
    return out


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def raster_stats(raster: bytes, width: int, height: int) -> dict:
    """Stats on stored float32 values; nodata (-9999) excluded from min/max."""
    vals = array.array("f")
    vals.frombytes(raster)
    if sys.byteorder != "little":
        vals.byteswap()
    cnt = collections.Counter(vals)
    n = len(vals)
    nod = cnt.pop(NODATA, 0)
    valid = n - nod
    distinct = sorted(cnt)
    bad = [v for v in distinct if not math.isfinite(v)]
    off_lattice = [v for v in distinct if math.isfinite(v) and f32(round(v * 1000) / 1000) != v]
    off_lattice_px = sum(cnt[v] for v in off_lattice)
    top_value, top_count = (cnt.most_common(1)[0] if cnt else (None, 0))
    # neighbour equality on every 16th row (piecewise-constant plausibility guard)
    eq_h = eq_v = tot = 0
    for r in range(0, height - 1, 16):
        a = vals[r * width: (r + 1) * width]
        b = vals[(r + 1) * width: (r + 2) * width]
        eq_v += sum(1 for x, y in zip(a, b) if x == y)
        eq_h += sum(1 for x, y in zip(a, a[1:]) if x == y)
        tot += width
    return {
        "value_count": n,
        "nodata_count": nod,
        "fill_fraction": nod / n,
        "valid_count": valid,
        "distinct_valid": len(distinct),
        "nonfinite_values": len(bad),
        "off_lattice_values": len(off_lattice),
        "off_lattice_pixels": off_lattice_px,
        "min": distinct[0] if distinct else None,
        "max": distinct[-1] if distinct else None,
        "top_value": top_value,
        "top_value_fraction": top_count / n,
        "vertical_equal_fraction": eq_v / tot if tot else 0.0,
        "horizontal_equal_fraction": eq_h / tot if tot else 0.0,
    }


# Shared quality bounds (verify.sh re-applies them independently).
BOUNDS = {
    "max_fill_fraction": 0.50,
    "min_distinct_valid": 16,
    "min_valid_range": 0.05,
    "value_lo": 0.0,
    "value_hi": 1.0,
    "max_top_value_fraction": 0.80,
    "min_vertical_equal_fraction": 0.25,
}


def stats_problems(st: dict) -> list[str]:
    p = []
    b = BOUNDS
    if st["nonfinite_values"]:
        p.append("non-finite values present")
    if st["off_lattice_pixels"]:
        p.append(f"{st['off_lattice_pixels']} pixels off the 0.001 lattice (averaged overview?)")
    if st["fill_fraction"] > b["max_fill_fraction"]:
        p.append(f"fill fraction {st['fill_fraction']:.4f} > {b['max_fill_fraction']}")
    if st["distinct_valid"] < b["min_distinct_valid"]:
        p.append(f"only {st['distinct_valid']} distinct valid values")
    if st["min"] is None or st["max"] - st["min"] < b["min_valid_range"]:
        p.append("degenerate valid range")
    elif st["min"] < b["value_lo"] or st["max"] > b["value_hi"]:
        p.append(f"valid values outside [0,1]: {st['min']}..{st['max']}")
    if st["top_value_fraction"] >= b["max_top_value_fraction"]:
        p.append(f"one value covers {st['top_value_fraction']:.3f} of the raster")
    if st["vertical_equal_fraction"] < b["min_vertical_equal_fraction"]:
        p.append(f"vertical neighbour equality {st['vertical_equal_fraction']:.3f} too low (decode/stitch error?)")
    return p


# ---------------------------------------------------------------- plan I/O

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
        for k in ("order_index", "file_size", "header_bytes", "level0_width", "level0_height", "ifd3_width",
                  "ifd3_height", "ifd3_span_start", "ifd3_span_end"):
            r[k] = int(r[k])
        r["ifd3_tile_offsets"] = [int(x) for x in r["ifd3_tile_offsets"].split(",")]
        r["ifd3_tile_bytecounts"] = [int(x) for x in r["ifd3_tile_bytecounts"].split(",")]
        r["proj_bbox"] = [float(x) for x in r["proj_bbox"].split(",")]
        r["ifd5_fill_estimate"] = float(r["ifd5_fill_estimate"])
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
    info = level_info(parse_ifds(hdr))
    checks = {
        "level0_width": info["level0_width"], "level0_height": info["level0_height"],
        "ifd3_width": info["width"], "ifd3_height": info["height"],
        "ifd3_span_start": info["span_start"], "ifd3_span_end": info["span_end"],
        "ifd3_tile_offsets": info["offsets"], "ifd3_tile_bytecounts": info["bytecounts"],
    }
    for k, v in checks.items():
        if row[k] != v:
            raise ValueError(f"{k} parsed {v!r} != pinned {row[k]!r}")
    return info


def decode_item(row: dict, hdr: bytes, span: bytes) -> tuple[dict, bytes]:
    info = header_info(row, hdr)
    if len(span) != info["span_end"] - info["span_start"]:
        raise ValueError(f"span is {len(span)} bytes, expected {info['span_end'] - info['span_start']}")
    return info, stitch(info, inflate_tiles(info, span, info["span_start"]))


# ---------------------------------------------------------------- selftest

def build_synthetic_tiff(levels: list[tuple[int, int]], target: int, tile: int, pad_to: int):
    """Return (tiff_bytes, expected_target_raster). Only the target level holds real data."""
    def value(i, j, lw):
        if (i * 31 + j * 17) % 23 == 0:
            return NODATA
        return f32(((i // 3) * 7 + (j // 5) * 3) % 1000 / 1000)

    tw, th = levels[target]
    expected = array.array("f", [value(i, j, tw) for i in range(th) for j in range(tw)])
    chunks = []  # tile payloads for the target level
    across, down = -(-tw // tile), -(-th // tile)
    for ty in range(down):
        for tx in range(across):
            t = array.array("f", [NODATA] * (tile * tile))
            for y in range(tile):
                for x in range(tile):
                    i, j = ty * tile + y, tx * tile + x
                    if i < th and j < tw:
                        t[y * tile + x] = expected[i * tw + j]
            chunks.append(zlib.compress(t.tobytes(), 6))
    out = bytearray(b"II*\x00\x00\x00\x00\x00")
    out += b"\x00" * max(0, pad_to - len(out))  # push IFDs beyond the first 64 KB
    data_ptrs = []
    for c in chunks:
        out += struct.pack("<I", len(c))  # GDAL-style 4-byte leader
        data_ptrs.append((len(out), len(c)))
        out += c
        out += c[-4:]  # trailer
    ifd_offsets = []
    nod = b"-9999\x00"
    for li, (w, h) in enumerate(levels):
        n_t = -(-w // tile) * -(-h // tile)
        if li == target:
            offs = [p for p, _ in data_ptrs]
            cnts = [c for _, c in data_ptrs]
        else:
            offs = [data_ptrs[0][0]] * n_t
            cnts = [data_ptrs[0][1]] * n_t
        offs_pos = len(out)
        out += struct.pack("<%dI" % n_t, *offs)
        cnts_pos = len(out)
        out += struct.pack("<%dI" % n_t, *cnts)
        nod_pos = len(out)
        out += nod
        if len(out) % 2:
            out += b"\x00"
        entries = [(254, 4, 1, 1 if li else 0), (256, 4, 1, w), (257, 4, 1, h), (258, 3, 1, 32),
                   (259, 3, 1, 8), (262, 3, 1, 1), (277, 3, 1, 1), (284, 3, 1, 1), (317, 3, 1, 1),
                   (322, 3, 1, tile), (323, 3, 1, tile),
                   (324, 4, n_t, offs[0] if n_t == 1 else offs_pos),
                   (325, 4, n_t, cnts[0] if n_t == 1 else cnts_pos),
                   (339, 3, 1, 3), (42113, 2, len(nod), nod_pos)]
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
    return bytes(out), expected.tobytes()


def selftest() -> None:
    tile = 64
    levels = [(600, 500), (300, 250), (150, 125), (75, 63)]
    tiff, expected = build_synthetic_tiff(levels, 2, tile, pad_to=70000)
    # header fetched in 64 KB steps must report NeedMore when IFDs lie beyond it
    try:
        parse_ifds(tiff[:65536])
        raise SystemExit("selftest FAIL: NeedMore not raised for IFDs beyond 64 KB")
    except NeedMore as e:
        assert e.needed > 65536
    ifds = parse_ifds(tiff)
    assert len(ifds) == 4
    info = level_info(ifds, level=2, tile=tile)
    assert (info["width"], info["height"]) == (150, 125)
    span = tiff[info["span_start"]: info["span_end"]]
    got = stitch(info, inflate_tiles(info, span, info["span_start"]))
    if got != expected:
        raise SystemExit("selftest FAIL: stitched raster differs from synthetic truth")
    st = raster_stats(got, 150, 125)
    assert st["off_lattice_pixels"] == 0 and st["nodata_count"] > 0, st
    # wrong compression / predictor / sample format must be rejected
    for tag, bad in ((259, 5), (317, 3), (339, 1), (258, 16)):
        mutated = [dict(t) for t in ifds]
        mutated[2][tag] = (bad,)
        try:
            level_info(mutated, level=2, tile=tile)
            raise SystemExit(f"selftest FAIL: tag {tag}={bad} accepted")
        except ValueError:
            pass
    # an averaged (off-lattice) value is detected
    bad = bytearray(got)
    struct.pack_into("<f", bad, 4 * 7, 0.12345)
    if raster_stats(bytes(bad), 150, 125)["off_lattice_pixels"] == 0:
        raise SystemExit("selftest FAIL: off-lattice value not detected")
    print("selftest ok: synthetic 4-IFD COG (IFDs beyond 64 KB, 64-px tiles, edge crop 150x125) decoded byte-exact")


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
        asset = d.get("item_assets", {}).get("nccpi3all", {})
        if "National Commodity Crop Productivity Index" not in asset.get("description", ""):
            raise SystemExit("FATAL: nccpi3all item asset missing or undocumented")
        print(f"rights_ok license={d['license']} licensor={nrcs[0]!r} asset=nccpi3all")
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
            a = f.get("assets", {}).get("nccpi3all", {})
            if a.get("href") != r["href"] or int(a.get("file:size", -1)) != r["file_size"]:
                raise SystemExit(f"FATAL: {r['item_id']} href/file:size changed: {a.get('href')} {a.get('file:size')}")
            if not r["href"].startswith(HREF_PREFIX) or r["item_id"] in ids:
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
        with open(argv[3], "rb") as fh:
            hdr = fh.read()
        with open(argv[4], "rb") as fh:
            span = fh.read()
        info, raster = decode_item(row, hdr, span)
        st = raster_stats(raster, info["width"], info["height"])
        probs = stats_problems(st)
        if probs:
            raise SystemExit(f"FATAL: {argv[1]} IFD 3 content invalid: {'; '.join(probs)}")
        print(f"span_ok {argv[1]} fill={st['fill_fraction']:.4f} distinct={st['distinct_valid']} "
              f"range={st['min']:.3f}..{st['max']:.3f} off_lattice=0")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
