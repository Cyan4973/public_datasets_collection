#!/usr/bin/env python3
"""GAP/LANDFIRE NTE 2011 state-subset GeoTIFF decoder (pure standard library).

The ScienceBase state zips store (method 0) a classic little-endian TIFF:
SampleFormat 2 (signed int), BitsPerSample 16, one sample per pixel,
Compression 5 (LZW), Predictor 1, 128x128 tiles, GDAL_NODATA "-32768".

Subcommands:
  selftest                       synthetic LZW / tiled-TIFF round trips
  header  --zip Z --state ST     print parsed TIFF header JSON (download check)
  build   ...                    decode states -> raw little-endian int16 rasters
  verify  ...                    independent re-check of samples and index
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import struct
import sys
import zipfile
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "usgs_gap_landfire_nte2011_state_ecosystem_class_i16"
SERIES_ID = "gaplf_nte2011_ecosystem_class_i16"
NODATA = -32768
TILE = 128
MAX_FILL = 0.80
MIN_SAMPLES = 5
# Legend codes of the NTE 2011 v3.0 product (Attributes.txt lists 0..584;
# 0 is the national background, state subsets use -32768 nodata instead).
MIN_CLASS = 0
MAX_CLASS = 584

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 8: "h", 9: "i", 12: "d", 16: "Q"}


# ---------------------------------------------------------------- LZW (TIFF)
def lzw_decode(data: bytes, expected: int | None = None) -> bytes:
    """Decode one TIFF LZW strip/tile: MSB-first codes, 9..12 bits,
    Clear=256, EOI=257, libtiff "early change" (width grows when the table
    reaches 511 / 1023 / 2047 entries).

    With ``expected`` set (the uncompressed tile size), decoding stops as soon
    as that many bytes are produced, like libtiff's LZWDecode; the trailing
    code must then be EOI at the current width or at the previous width (some
    encoders, e.g. older libtiff LZWPostEncode, write EOI before applying the
    final width bump). Without ``expected`` an EOI code is required."""
    tab = [bytes((i,)) for i in range(256)] + [b"", b""]
    append = tab.append
    out = bytearray()
    nbits = 9
    limit = 511
    mask = 0x1FF
    bitbuf = 0
    bitcnt = 0
    pos = 0
    n = len(data)
    prev = None
    saw_eoi = False
    while True:
        while bitcnt < nbits:
            if pos >= n:
                break
            bitbuf = ((bitbuf << 8) | data[pos]) & 0xFFFFFFFF
            pos += 1
            bitcnt += 8
        if bitcnt < nbits:
            break  # ran out of input without EOI
        bitcnt -= nbits
        code = (bitbuf >> bitcnt) & mask
        if code == 257:
            saw_eoi = True
            break
        if code == 256:
            del tab[258:]
            nbits = 9
            limit = 511
            mask = 0x1FF
            prev = None
            continue
        if prev is None:
            if code > 255:
                raise ValueError(f"LZW: first code after Clear is {code}")
            entry = tab[code]
        else:
            ntab = len(tab)
            if code < ntab:
                entry = tab[code]
                if ntab < 4096:
                    append(prev + entry[:1])
            elif code == ntab:
                entry = prev + prev[:1]
                append(entry)
            else:
                raise ValueError(f"LZW: code {code} beyond table size {ntab}")
            if len(tab) >= limit and nbits < 12:
                nbits += 1
                limit = (1 << nbits) - 1
                mask = limit
        out += entry
        prev = entry
        if expected is not None and len(out) >= expected:
            if len(out) != expected:
                raise ValueError(f"LZW: output overran expected size {expected}")
            # Peek at the trailing code: EOI at width nbits or nbits-1.
            while bitcnt < nbits and pos < n:
                bitbuf = ((bitbuf << 8) | data[pos]) & 0xFFFFFFFF
                pos += 1
                bitcnt += 8
            ok = False
            for nb in (nbits, nbits - 1):
                if bitcnt >= nb and (bitbuf >> (bitcnt - nb)) & ((1 << nb) - 1) == 257:
                    ok = True
            if not ok:
                raise ValueError("LZW: no EOI after expected output")
            return bytes(out)
    if expected is not None:
        raise ValueError(f"LZW: produced {len(out)} bytes, expected {expected}")
    if not saw_eoi:
        raise ValueError("LZW: stream ended without EOI")
    return bytes(out)


def lzw_encode_reference(data: bytes, eoi_bump: bool = True) -> bytes:
    """Reference TIFF LZW encoder mirroring libtiff LZWEncode/LZWPostEncode
    (used only by the self-test)."""
    out = bytearray()
    acc = 0
    accbits = 0

    def put(code: int, nb: int) -> None:
        nonlocal acc, accbits
        acc = (acc << nb) | code
        accbits += nb
        while accbits >= 8:
            accbits -= 8
            out.append((acc >> accbits) & 0xFF)
        acc &= (1 << accbits) - 1

    nbits = 9
    maxcode = 511
    free = 258
    table: dict[tuple[int, int], int] = {}
    put(256, nbits)
    w = None
    for b in data:
        if w is None:
            w = b
            continue
        key = (w, b)
        hit = table.get(key)
        if hit is not None:
            w = hit
            continue
        put(w, nbits)
        table[key] = free
        free += 1
        if free == 4094:
            put(256, nbits)
            table.clear()
            free = 258
            nbits = 9
            maxcode = 511
        elif free > maxcode:
            nbits += 1
            maxcode = (1 << nbits) - 1
        w = b
    if w is not None:
        put(w, nbits)
        if eoi_bump:  # current libtiff; older encoders skip this bump
            free += 1
            if free == 4094:
                put(256, nbits)
                nbits = 9
            elif free > maxcode:
                nbits += 1
    put(257, nbits)
    if accbits:
        out.append((acc << (8 - accbits)) & 0xFF)
    return bytes(out)


# ---------------------------------------------------------------- TIFF
def parse_tiff(buf: bytes) -> dict:
    if buf[:4] != b"II*\x00":
        raise ValueError(f"not a classic little-endian TIFF: {buf[:4]!r}")
    ifd = struct.unpack_from("<I", buf, 4)[0]
    count = struct.unpack_from("<H", buf, ifd)[0]
    tags: dict[int, list] = {}
    for i in range(count):
        off = ifd + 2 + 12 * i
        tag, typ, cnt = struct.unpack_from("<HHI", buf, off)
        size = TYPE_SIZES.get(typ)
        if size is None:
            continue
        nbytes = size * cnt
        if nbytes <= 4:
            raw = buf[off + 8: off + 8 + nbytes]
        else:
            voff = struct.unpack_from("<I", buf, off + 8)[0]
            if voff + nbytes > len(buf):
                raise ValueError(f"tag {tag} value outside buffer")
            raw = buf[voff: voff + nbytes]
        if typ == 2:
            tags[tag] = [raw.rstrip(b"\x00").decode("latin-1")]
        elif typ in TYPE_FMT:
            tags[tag] = list(struct.unpack("<" + TYPE_FMT[typ] * cnt, raw))
    next_ifd = struct.unpack_from("<I", buf, ifd + 2 + 12 * count)[0]

    def one(tag: int, default=None):
        v = tags.get(tag)
        return v[0] if v else default

    h = {
        "width": one(256),
        "height": one(257),
        "bits_per_sample": one(258),
        "compression": one(259, 1),
        "photometric": one(262),
        "samples_per_pixel": one(277, 1),
        "planar_config": one(284, 1),
        "predictor": one(317, 1),
        "tile_width": one(322),
        "tile_length": one(323),
        "sample_format": one(339, 1),
        "gdal_nodata": one(42113),
        "pixel_scale": tags.get(33550),
        "tiepoint": tags.get(33922),
        "geo_ascii": one(34737),
        "tile_offsets": tags.get(324, []),
        "tile_byte_counts": tags.get(325, []),
        "next_ifd": next_ifd,
    }
    return h


def check_header(h: dict) -> None:
    problems = []
    expect = {
        "bits_per_sample": 16,
        "compression": 5,
        "samples_per_pixel": 1,
        "planar_config": 1,
        "predictor": 1,
        "tile_width": TILE,
        "tile_length": TILE,
        "sample_format": 2,
    }
    for k, v in expect.items():
        if h.get(k) != v:
            problems.append(f"{k}={h.get(k)!r} (expected {v})")
    if str(h.get("gdal_nodata") or "").strip() != str(NODATA):
        problems.append(f"gdal_nodata={h.get('gdal_nodata')!r}")
    ps = h.get("pixel_scale") or []
    if len(ps) < 2 or abs(ps[0] - 30.0) > 1e-9 or abs(ps[1] - 30.0) > 1e-9:
        problems.append(f"pixel_scale={ps!r}")
    w, ht = h.get("width") or 0, h.get("height") or 0
    if w <= 0 or ht <= 0:
        problems.append("bad dimensions")
    else:
        ntiles = math.ceil(w / TILE) * math.ceil(ht / TILE)
        if len(h["tile_offsets"]) != ntiles or len(h["tile_byte_counts"]) != ntiles:
            problems.append(
                f"tile table size {len(h['tile_offsets'])}/{len(h['tile_byte_counts'])} != {ntiles}"
            )
    if problems:
        raise ValueError("unexpected TIFF header: " + "; ".join(problems))


def decode_raster(buf: bytes, h: dict | None = None) -> bytearray:
    """Return the full ImageWidth x ImageLength raster as row-major
    little-endian int16 bytes (edge tiles cropped)."""
    if h is None:
        h = parse_tiff(buf)
    check_header(h)
    w, ht = h["width"], h["height"]
    across = math.ceil(w / TILE)
    down = math.ceil(ht / TILE)
    row_bytes = w * 2
    out = bytearray(row_bytes * ht)
    tile_bytes = TILE * TILE * 2
    tile_row = TILE * 2
    offsets = h["tile_offsets"]
    counts = h["tile_byte_counts"]
    for ty in range(down):
        y0 = ty * TILE
        rows = min(TILE, ht - y0)
        for tx in range(across):
            idx = ty * across + tx
            off, cnt = offsets[idx], counts[idx]
            if cnt <= 0 or off + cnt > len(buf):
                raise ValueError(f"tile {idx} outside file (off={off} cnt={cnt})")
            tile = lzw_decode(buf[off: off + cnt], tile_bytes)
            if len(tile) != tile_bytes:
                raise ValueError(f"tile {idx} decoded to {len(tile)} bytes, expected {tile_bytes}")
            x0 = tx * TILE
            cols_b = min(TILE, w - x0) * 2
            base = y0 * row_bytes + x0 * 2
            for r in range(rows):
                s = r * tile_row
                d = base + r * row_bytes
                out[d: d + cols_b] = tile[s: s + cols_b]
    return out


def histogram_i16(raster: bytes) -> dict[int, int]:
    """Counts of each int16 value (little-endian) in a raster buffer."""
    if len(raster) % 2:
        raise ValueError("odd byte length for int16 raster")
    vals = array("h")
    vals.frombytes(bytes(raster))
    if sys.byteorder != "little":
        vals.byteswap()
    return dict(Counter(vals))


# ---------------------------------------------------------------- DBF (VAT)
def read_vat_dbf(buf: bytes) -> dict[int, int]:
    """Parse an ArcGIS raster attribute table (.vat.dbf) with VALUE/COUNT."""
    if len(buf) < 32:
        raise ValueError("dbf too short")
    nrec = struct.unpack_from("<I", buf, 4)[0]
    hlen, rlen = struct.unpack_from("<HH", buf, 8)
    fields = []
    off = 32
    while buf[off] != 0x0D:
        name = buf[off: off + 11].split(b"\x00")[0].decode("ascii").upper()
        ftype = chr(buf[off + 11])
        flen = buf[off + 16]
        fields.append((name, ftype, flen))
        off += 32
    names = [f[0] for f in fields]
    if "VALUE" not in names or "COUNT" not in names:
        raise ValueError(f"dbf fields {names} lack VALUE/COUNT")
    result: dict[int, int] = {}
    for i in range(nrec):
        rec = buf[hlen + i * rlen: hlen + (i + 1) * rlen]
        if len(rec) < rlen:
            raise ValueError("dbf truncated")
        if rec[:1] == b"*":
            continue
        p = 1
        row = {}
        for name, ftype, flen in fields:
            row[name] = rec[p: p + flen].decode("latin-1").strip()
            p += flen
        v = int(float(row["VALUE"]))
        c = int(float(row["COUNT"]))
        if v in result:
            raise ValueError(f"duplicate VAT value {v}")
        result[v] = c
    return result


# ---------------------------------------------------------------- zip access
def tif_member_name(state: str) -> str:
    return f"gaplf2011lc_v30_{state.lower()}.tif"


def read_member(zpath: Path, name: str) -> bytes:
    with zipfile.ZipFile(zpath) as z:
        info = z.getinfo(name)
        if info.compress_type != zipfile.ZIP_STORED:
            raise ValueError(f"{zpath.name}:{name} not stored (method {info.compress_type})")
        return z.read(name)


def zip_names(zpath: Path) -> list[str]:
    with zipfile.ZipFile(zpath) as z:
        return z.namelist()


# ---------------------------------------------------------------- self-test
def build_synthetic_tiff(width: int, height: int, raster: bytes, compress) -> bytes:
    across = math.ceil(width / TILE)
    down = math.ceil(height / TILE)
    tiles = []
    for ty in range(down):
        for tx in range(across):
            t = bytearray(TILE * TILE * 2)
            for r in range(TILE):
                y = ty * TILE + r
                if y >= height:
                    break
                x0 = tx * TILE
                cols = min(TILE, width - x0)
                src = (y * width + x0) * 2
                t[r * TILE * 2: r * TILE * 2 + cols * 2] = raster[src: src + cols * 2]
            tiles.append(compress(bytes(t)))
    nodata = b"-32768\x00"
    scale = struct.pack("<3d", 30.0, 30.0, 0.0)
    entries_spec = [
        (256, 3, 1, width), (257, 3, 1, height), (258, 3, 1, 16), (259, 3, 1, 5),
        (262, 3, 1, 1), (277, 3, 1, 1), (284, 3, 1, 1), (317, 3, 1, 1),
        (322, 3, 1, TILE), (323, 3, 1, TILE),
        (324, 4, len(tiles), None), (325, 4, len(tiles), None),
        (339, 3, 1, 2), (33550, 12, 3, None), (42113, 2, len(nodata), None),
    ]
    n = len(entries_spec)
    ifd_off = 8
    data_off = ifd_off + 2 + 12 * n + 4
    extra = bytearray()
    tile_data_start = data_off + len(tiles) * 8 + len(scale) + len(nodata) + 8
    offs = []
    p = tile_data_start
    for t in tiles:
        offs.append(p)
        p += len(t)
    blobs = {
        324: struct.pack("<%dI" % len(tiles), *offs),
        325: struct.pack("<%dI" % len(tiles), *[len(t) for t in tiles]),
        33550: scale,
        42113: nodata,
    }
    ifd = bytearray(struct.pack("<H", n))
    for tag, typ, cnt, val in entries_spec:
        if val is not None:
            ifd += struct.pack("<HHIHH", tag, typ, cnt, val, 0)
        else:
            blob = blobs[tag]
            if len(blob) <= 4:
                ifd += struct.pack("<HHI", tag, typ, cnt) + blob.ljust(4, b"\x00")
            else:
                ifd += struct.pack("<HHII", tag, typ, cnt, data_off + len(extra))
                extra += blob
    ifd += struct.pack("<I", 0)
    head = b"II*\x00" + struct.pack("<I", ifd_off) + bytes(ifd) + bytes(extra)
    head = head.ljust(tile_data_start, b"\x00")
    return head + b"".join(tiles)


def selftest() -> None:
    rng = random.Random(20261220)
    # 1. LZW round trips: empty-ish, runs, random (forces 12-bit + Clear).
    cases = [
        b"\x00" * 32768,
        bytes(range(256)) * 128,
        bytes(rng.getrandbits(8) for _ in range(32768)),
        b"".join(struct.pack("<h", rng.choice([NODATA, 556, 578, 103, 246, 38, 584]))
                 * rng.randint(1, 40) for _ in range(3000))[:32768].ljust(32768, b"\x00"),
        b"ab",
        b"a",
    ]
    for i, c in enumerate(cases):
        for bump in (True, False):
            enc = lzw_encode_reference(c, eoi_bump=bump)
            if lzw_decode(enc, len(c)) != c:
                raise SystemExit(f"selftest: LZW round trip failed on case {i} bump={bump}")
            if bump and lzw_decode(enc) != c:
                raise SystemExit(f"selftest: LZW EOI-terminated decode failed on case {i}")
    # 1b. Exercise the width-boundary EOI case: grow inputs until the final
    #     data code lands exactly where the table reaches 511 entries.
    boundary_hits = 0
    base = bytes(rng.getrandbits(3) for _ in range(4000))
    for length in range(300, 4000):
        if boundary_hits >= 3:
            break
        c = base[:length]
        for bump in (True, False):
            enc = lzw_encode_reference(c, eoi_bump=bump)
            if lzw_decode(enc, len(c)) != c:
                raise SystemExit(f"selftest: boundary round trip failed len={length} bump={bump}")
        try:
            lzw_decode(lzw_encode_reference(c, eoi_bump=False))
        except ValueError:
            boundary_hits += 1
    if boundary_hits == 0:
        raise SystemExit("selftest: no width-boundary EOI case exercised")
    # 1c. Wrong expected size must fail.
    try:
        lzw_decode(lzw_encode_reference(cases[1]), len(cases[1]) + 2)
    except ValueError:
        pass
    else:
        raise SystemExit("selftest: short LZW output accepted")
    # 2. Hand-computed stream: Clear, 'A','B', 258('AB'), EOI with 9-bit codes.
    bits = "".join(format(c, "09b") for c in (256, 65, 66, 258, 257))
    bits += "0" * (-len(bits) % 8)
    stream = int(bits, 2).to_bytes(len(bits) // 8, "big")
    if lzw_decode(stream) != b"ABAB":
        raise SystemExit("selftest: hand-built LZW stream failed")
    # 3. Missing EOI must fail.
    try:
        lzw_decode(lzw_encode_reference(b"xyz")[:-1][:2])
    except ValueError:
        pass
    else:
        raise SystemExit("selftest: truncated LZW stream accepted")
    # 4. Tiled TIFF with cropped edge tiles.
    width, height = 301, 197
    vals = []
    for y in range(height):
        for x in range(width):
            if (x - 150) ** 2 + (y - 98) ** 2 > 95 ** 2:
                vals.append(NODATA)
            else:
                vals.append(rng.choice([556, 578, 103, 246]) if rng.random() < 0.2 else 300 + (x // 17 + y // 13) % 7)
    raster = struct.pack("<%dh" % len(vals), *vals)
    tif = build_synthetic_tiff(width, height, raster, lambda t: lzw_encode_reference(t, eoi_bump=False))
    h = parse_tiff(tif)
    got = decode_raster(tif, h)
    if bytes(got) != raster:
        raise SystemExit("selftest: tiled TIFF decode mismatch")
    hist = histogram_i16(got)
    ref: dict[int, int] = {}
    for v in vals:
        ref[v] = ref.get(v, 0) + 1
    if hist != ref:
        raise SystemExit("selftest: histogram mismatch")
    # 5. Predictor 2 must be rejected.
    bad = dict(h)
    bad["predictor"] = 2
    try:
        check_header(bad)
    except ValueError:
        pass
    else:
        raise SystemExit("selftest: predictor 2 accepted")
    # 6. DBF VAT parse.
    recs = [(38, 74), (556, 58), (584, 22857)]
    hdr_len = 32 + 2 * 32 + 1
    rec_len = 1 + 10 + 10
    dbf = bytearray(struct.pack("<B3BIHH20x", 3, 126, 12, 20, len(recs), hdr_len, rec_len))
    for name in (b"VALUE", b"COUNT"):
        dbf += name.ljust(11, b"\x00") + b"N" + b"\x00" * 4 + bytes([10, 0]) + b"\x00" * 14
    dbf += b"\x0d"
    for v, c in recs:
        dbf += b" " + str(v).rjust(10).encode() + str(c).rjust(10).encode()
    dbf += b"\x1a"
    if read_vat_dbf(bytes(dbf)) != dict(recs):
        raise SystemExit("selftest: dbf parse failed")
    print(f"selftest ok: lzw round trips (both EOI conventions, {boundary_hits} width-boundary cases), hand stream, truncation, tiled crop, predictor guard, dbf")


# ---------------------------------------------------------------- build
def load_states(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = None
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if header is None:
                header = parts
                continue
            rows.append(dict(zip(header, parts)))
    return rows


def stored_stats(raster: bytes) -> dict:
    hist = histogram_i16(raster)
    total = len(raster) // 2
    nodata = hist.get(NODATA, 0)
    classes = {k: v for k, v in hist.items() if k != NODATA}
    return {
        "value_count": total,
        "nodata_count": nodata,
        "nodata_fraction": nodata / total if total else 1.0,
        "distinct_classes": len(classes),
        "min": min(hist),
        "max": max(hist),
        "class_min": min(classes) if classes else None,
        "class_max": max(classes) if classes else None,
        "largest_class_fraction_of_valid": (max(classes.values()) / (total - nodata)) if classes else None,
        "histogram": hist,
    }


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    states = load_states(Path(args.states))
    dl = Path(args.downloads)
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows = []
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "states": [], "dropped": []}
    total_bytes = 0
    for st in states:
        code = st["state"]
        zpath = dl / st["file"]
        buf = read_member(zpath, tif_member_name(code))
        h = parse_tiff(buf)
        check_header(h)
        raster = decode_raster(buf, h)
        s = stored_stats(raster)
        if s["nodata_fraction"] > MAX_FILL:
            stats["dropped"].append({"state": code, "reason": f"nodata_fraction {s['nodata_fraction']:.4f} > {MAX_FILL}"})
            print(f"drop state={code} nodata_fraction={s['nodata_fraction']:.4f}", flush=True)
            continue
        if s["distinct_classes"] < 2:
            raise SystemExit(f"{code}: degenerate raster ({s['distinct_classes']} classes)")
        if s["class_min"] < MIN_CLASS or s["class_max"] > MAX_CLASS:
            raise SystemExit(f"{code}: class codes outside 0..584: {s['class_min']}..{s['class_max']}")
        name = f"gaplf2011lc_v30_{code}.i16le.bin"
        path = out_dir / name
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(raster)
        os.replace(tmp, path)
        sha = hashlib.sha256(raster).hexdigest()
        total_bytes += len(raster)
        if total_bytes > 1_000_000_000:
            raise SystemExit("primary output exceeds 1,000,000,000 bytes")
        rel = path.relative_to(data_root).as_posix()
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raster),
            "value_count": s["value_count"],
            "shape": [h["height"], h["width"]],
            "axes": ["row", "column"],
            "state": code,
            "source_member": tif_member_name(code),
            "source_zip": st["file"],
            "nodata_value": NODATA,
            "nodata_count": s["nodata_count"],
            "nodata_fraction": round(s["nodata_fraction"], 6),
            "distinct_classes": s["distinct_classes"],
            "min": s["min"],
            "max": s["max"],
            "class_min": s["class_min"],
            "class_max": s["class_max"],
            "sha256": sha,
        })
        stats["states"].append({
            "state": code,
            "width": h["width"],
            "height": h["height"],
            "tiles": len(h["tile_offsets"]),
            "compressed_tif_bytes": len(buf),
            "geo_ascii": h.get("geo_ascii"),
            "tiepoint": h.get("tiepoint"),
            "nodata_fraction": s["nodata_fraction"],
            "distinct_classes": s["distinct_classes"],
            "largest_class_fraction_of_valid": s["largest_class_fraction_of_valid"],
            "histogram": {str(k): v for k, v in sorted(s["histogram"].items())},
            "sha256": sha,
        })
        print(
            f"state={code} {h['width']}x{h['height']} tiles={len(h['tile_offsets'])} bytes={len(raster)} "
            f"nodata={s['nodata_fraction']:.4f} classes={s['distinct_classes']} "
            f"codes={s['class_min']}..{s['class_max']}",
            flush=True,
        )
    if len(rows) < MIN_SAMPLES:
        raise SystemExit(f"too few samples: {len(rows)}")
    idx = Path(args.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with idx.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats["sample_count"] = len(rows)
    stats["total_size_bytes"] = total_bytes
    stats["value_count"] = total_bytes // 2
    sp = Path(args.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build ok samples={len(rows)} total_bytes={total_bytes}")


# ---------------------------------------------------------------- verify
def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    states = {s["state"]: s for s in load_states(Path(args.states))}
    dl = Path(args.downloads)
    rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) < MIN_SAMPLES:
        raise SystemExit(f"too few index rows: {len(rows)}")
    on_disk = sorted(p.name for p in (Path(args.samples_dir) / SERIES_ID).glob("*.bin"))
    listed = sorted(Path(r["sample_path"]).name for r in rows)
    if on_disk != listed:
        raise SystemExit(f"sample files on disk {on_disk} != index {listed}")
    total = 0
    digests = set()
    for r in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if r.get(k) != v:
                raise SystemExit(f"index field {k}={r.get(k)!r} for {r['sample_path']}")
        code = r["state"]
        if code not in states:
            raise SystemExit(f"state {code} not in states.tsv")
        path = data_root / r["sample_path"]
        raw = path.read_bytes()
        h_rows, w_cols = r["shape"]
        if len(raw) != r["sample_size_bytes"] or len(raw) != 2 * r["value_count"] or r["value_count"] != h_rows * w_cols:
            raise SystemExit(f"{code}: size/shape mismatch")
        # (a) zip-level: the TIFF header must give the same geometry.
        zpath = dl / states[code]["file"]
        names = zip_names(zpath)
        buf = read_member(zpath, tif_member_name(code))
        h = parse_tiff(buf)
        check_header(h)
        if (h["height"], h["width"]) != (h_rows, w_cols):
            raise SystemExit(f"{code}: shape differs from TIFF header")
        # (b) recompute statistics from the stored int16 values.
        s = stored_stats(raw)
        for k in ("nodata_count", "distinct_classes", "min", "max", "class_min", "class_max"):
            if s[k] != r[k]:
                raise SystemExit(f"{code}: {k} index={r[k]} recomputed={s[k]}")
        if s["nodata_fraction"] > MAX_FILL:
            raise SystemExit(f"{code}: nodata fraction {s['nodata_fraction']:.4f} > {MAX_FILL}")
        if s["distinct_classes"] < 2 or s["largest_class_fraction_of_valid"] >= 0.999:
            raise SystemExit(f"{code}: degenerate class raster")
        if s["class_min"] < MIN_CLASS or s["class_max"] > MAX_CLASS:
            raise SystemExit(f"{code}: class code outside legend")
        bad = [k for k in s["histogram"] if k != NODATA and not (MIN_CLASS <= k <= MAX_CLASS)]
        if bad:
            raise SystemExit(f"{code}: values outside legend/nodata: {bad[:5]}")
        # (c) producer-side check: the ArcGIS raster attribute table shipped in
        #     the zip lists VALUE/COUNT per class; it must equal our histogram.
        vat_name = tif_member_name(code) + ".vat.dbf"
        vat_status = "absent"
        if vat_name in names:
            vat = read_vat_dbf(read_member(zpath, vat_name))
            vat = {k: v for k, v in vat.items() if v > 0}
            mine = {k: v for k, v in s["histogram"].items() if k != NODATA}
            if vat != mine:
                diff = sorted(set(vat.items()) ^ set(mine.items()))[:10]
                raise SystemExit(f"{code}: histogram differs from producer VAT: {diff}")
            if s["value_count"] - sum(vat.values()) != s["nodata_count"]:
                raise SystemExit(f"{code}: nodata count inconsistent with VAT")
            vat_status = "match"
        elif args.require_vat:
            raise SystemExit(f"{code}: {vat_name} missing from zip")
        # (d) positional check: re-decode the TIFF and compare digests.
        sha = hashlib.sha256(raw).hexdigest()
        if sha != r["sha256"]:
            raise SystemExit(f"{code}: sha256 differs from index")
        if args.redecode:
            if hashlib.sha256(decode_raster(buf, h)).hexdigest() != sha:
                raise SystemExit(f"{code}: re-decoded raster differs from sample")
        if sha in digests:
            raise SystemExit(f"{code}: duplicate sample content")
        digests.add(sha)
        total += len(raw)
        print(f"verify state={code} {w_cols}x{h_rows} nodata={s['nodata_fraction']:.4f} "
              f"classes={s['distinct_classes']} vat={vat_status} redecode={'ok' if args.redecode else 'skipped'}",
              flush=True)
    if total > 1_000_000_000:
        raise SystemExit("primary bytes exceed cap")
    if args.expect_samples and len(rows) != args.expect_samples:
        raise SystemExit(f"sample count {len(rows)} != manifest {args.expect_samples}")
    if args.expect_bytes and total != args.expect_bytes:
        raise SystemExit(f"total bytes {total} != manifest {args.expect_bytes}")
    print(f"verify ok samples={len(rows)} total_bytes={total}")


def cmd_header(args) -> None:
    zpath = Path(args.zip)
    name = tif_member_name(args.state)
    names = zip_names(zpath)
    if name not in names:
        raise SystemExit(f"{zpath.name}: missing member {name}; members={names}")
    buf = read_member(zpath, name)
    h = parse_tiff(buf)
    check_header(h)
    last = max(o + c for o, c in zip(h["tile_offsets"], h["tile_byte_counts"]))
    if last > len(buf):
        raise SystemExit(f"{name}: tile data extends past member end")
    if args.width and (h["width"], h["height"]) != (args.width, args.height):
        raise SystemExit(f"{name}: dimensions {h['width']}x{h['height']} != pinned {args.width}x{args.height}")
    print(json.dumps({
        "state": args.state, "member": name, "width": h["width"], "height": h["height"],
        "tiles": len(h["tile_offsets"]), "decoded_bytes": h["width"] * h["height"] * 2,
        "vat_dbf": (name + ".vat.dbf") in names,
    }))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("header")
    p.add_argument("--zip", required=True)
    p.add_argument("--state", required=True)
    p.add_argument("--width", type=int, default=0)
    p.add_argument("--height", type=int, default=0)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--states", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--redecode", type=int, default=1)
            p.add_argument("--require-vat", type=int, default=1)
            p.add_argument("--expect-samples", type=int, default=0)
            p.add_argument("--expect-bytes", type=int, default=0)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "header":
        cmd_header(args)
    elif args.cmd == "build":
        cmd_build(args)
    else:
        cmd_verify(args)


if __name__ == "__main__":
    main()
