#!/usr/bin/env python3
"""FAO GLW4 2015 livestock head-count rasters: TIFF/LZW decoder, builder, verifier.

Pure standard library. Subcommands:

  selftest        synthetic LZW + strip-TIFF round trips (no network, no data)
  check-download  validate every pinned GeoTIFF (MD5, size, IFD layout, strip table)
  build           decode each raster with lzw_decode, keep valid cells, write float32 LE
  verify          re-decode with an independent LZW decoder, classify cells by bit
                  pattern, byte-compare samples and re-check index and manifest totals

Each source file is one species/method GeoTIFF of FAO Gridded Livestock of the
World v4 (2015): 4320 x 2160 float32, LZW, no predictor, one image, strips.
Nodata is the stored float32 bit pattern of -3.4e38 (GDAL_NODATA "-3.4e+038");
NaN is also treated as nodata. Valid cells (zeros included) are emitted in
row-major order (north-to-south rows, west-to-east columns).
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
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "dataverse_fao_glw4_2015_livestock_heads_f32"
SERIES = {"aw": "glw4_2015_aw_heads_per_cell_f32", "da": "glw4_2015_da_heads_per_cell_f32"}
WIDTH, HEIGHT = 4320, 2160
NODATA_BITS = struct.unpack("<I", struct.pack("<f", -3.4e38))[0]  # 0xFF7FC99E
NODATA_F32 = struct.unpack("<f", struct.pack("<I", NODATA_BITS))[0]


def gdal_nodata_bits(tag):
    """float32 bit pattern of the GDAL_NODATA ASCII tag, or None.

    GLW4 files spell the same value two ways ("-3.4e+038" and
    "-3.39999999999999996e+38"); both round to float32 0xFF7FC99E, which is
    the pattern actually stored in nodata cells, so compare at that level.
    """
    if tag is None:
        return None
    try:
        v = float(str(tag).strip().rstrip("\x00"))
    except ValueError:
        return None
    try:
        return struct.unpack("<I", struct.pack("<f", v))[0]
    except OverflowError:
        return None


MAX_HEADS = 1.0e9  # sanity bound only (largest seen: ~1.05e7 chickens in one cell); larger is fatal
MIN_VALID = 1_000_000
MIN_NONZERO = 10_000
MIN_DISTINCT = 1_000
EXPECTED_FILES = 16
CLEAR, EOI = 256, 257

# --------------------------------------------------------------------------- LZW


def lzw_decode(data: bytes, expected: int) -> bytes:
    """TIFF LZW (MSB-first, 9..12-bit codes, Clear=256, EOI=257, early change).

    Table-of-bytes implementation used by build. Stops at EOI, at end of
    input (treated as EOI), or once `expected` bytes were produced.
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
                # early change: widen one code before the table fills the width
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
    """Independent TIFF LZW decoder used by verify.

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


def lzw_encode(data: bytes, early_change: bool = True, emit_eoi: bool = True,
               clear_at: int = 4094) -> bytes:
    """Minimal TIFF LZW encoder, only for the synthetic self-test.

    early_change=False produces the (non-TIFF) late-change variant so the test
    can prove the decoders depend on the early-change rule.
    """
    bump = 0 if early_change else 1
    codes: list[tuple[int, int]] = []
    width = 9
    table = {bytes((i,)): i for i in range(256)}
    nxt = 258

    def widen(n: int, w: int) -> int:
        if n == 512 + bump:
            return 10
        if n == 1024 + bump:
            return 11
        if n == 2048 + bump:
            return 12
        return w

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
        width = widen(nxt, width)
        if nxt >= clear_at:
            codes.append((CLEAR, width))
            table = {bytes((i,)): i for i in range(256)}
            nxt = 258
            width = 9
        w = bytes((b,))
    if w:
        codes.append((table[w], width))
        nxt += 1
        width = widen(nxt, width)
    if emit_eoi:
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

TYPE_FMT = {1: "B", 2: "c", 3: "H", 4: "I", 6: "b", 7: "B", 8: "h", 9: "i", 11: "f", 12: "d"}
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}


def parse_tiff(tif: bytes) -> tuple[dict, int]:
    """Classic little-endian TIFF, first IFD only. Returns (tags, next_ifd_offset)."""
    if len(tif) < 8 or tif[:4] != b"II*\0":
        raise ValueError("not a classic little-endian TIFF (II*\\0)")
    ifd = struct.unpack_from("<I", tif, 4)[0]
    if ifd + 2 > len(tif):
        raise ValueError("IFD offset outside file")
    count = struct.unpack_from("<H", tif, ifd)[0]
    tags: dict[int, object] = {}
    for i in range(count):
        off = ifd + 2 + 12 * i
        tag, ftype, n = struct.unpack_from("<HHI", tif, off)
        if ftype not in TYPE_SIZE:
            raise ValueError(f"tag {tag}: unsupported field type {ftype}")
        nbytes = TYPE_SIZE[ftype] * n
        valoff = off + 8
        if nbytes > 4:
            valoff = struct.unpack_from("<I", tif, valoff)[0]
        raw = tif[valoff:valoff + nbytes]
        if len(raw) != nbytes:
            raise ValueError(f"tag {tag} value outside file")
        if ftype == 2:
            tags[tag] = raw.split(b"\0", 1)[0].decode("ascii", "replace")
        elif ftype in (5, 10):
            tags[tag] = list(struct.unpack("<" + ("I" if ftype == 5 else "i") * (2 * n), raw))
        else:
            tags[tag] = list(struct.unpack("<" + TYPE_FMT[ftype] * n, raw))
    nxt = struct.unpack_from("<I", tif, ifd + 2 + 12 * count)[0]
    return tags, nxt


def first(tags: dict, tag: int, default=None):
    v = tags.get(tag)
    if v is None:
        return default
    return v[0] if isinstance(v, list) else v


def tiff_layout(tif: bytes, width: int | None = WIDTH, height: int | None = HEIGHT,
                check_product: bool = True) -> dict:
    t, nxt = parse_tiff(tif)
    w, h = first(t, 256), first(t, 257)
    checks = {
        "ImageWidth": width is None or w == width,
        "ImageLength": height is None or h == height,
        "BitsPerSample=32": t.get(258) == [32],
        "Compression=5(LZW)": first(t, 259) == 5,
        "SamplesPerPixel=1": first(t, 277, 1) == 1,
        "PlanarConfiguration=1": first(t, 284, 1) == 1,
        "Predictor=1": first(t, 317, 1) == 1,
        "SampleFormat=3": t.get(339) == [3],
        "strips(273/279)": 273 in t and 279 in t,
        "not_tiled": 322 not in t and 324 not in t,
        "single_image(next_ifd=0)": nxt == 0,
    }
    if check_product:
        scale = t.get(33550) or [0, 0, 0]
        tie = t.get(33922) or [0] * 6
        checks["GDAL_NODATA->f32 0xFF7FC99E"] = gdal_nodata_bits(t.get(42113)) == NODATA_BITS
        checks["ModelPixelScale=1/12deg"] = abs(scale[0] - 1 / 12) < 1e-12 and abs(scale[1] - 1 / 12) < 1e-12
        checks["ModelTiepoint=(-180,90)"] = list(tie[:6]) == [0.0, 0.0, 0.0, -180.0, 90.0, 0.0]
        checks["Photometric=1"] = first(t, 262) == 1
    bad = [k for k, ok in checks.items() if not ok]
    if bad:
        raise ValueError(f"TIFF layout assertions failed: {bad}")
    rps = first(t, 278, h)
    nstrips = math.ceil(h / rps)
    offsets, counts = t[273], t[279]
    if len(offsets) != nstrips or len(counts) != nstrips:
        raise ValueError(f"strip table size {len(offsets)}/{len(counts)} != {nstrips}")
    for o, c in zip(offsets, counts):
        if c <= 0 or o + c > len(tif):
            raise ValueError("strip byte range outside file")
    stats = {}
    md = str(t.get(42112, ""))
    for key in ("STATISTICS_MINIMUM", "STATISTICS_MAXIMUM", "STATISTICS_MEAN"):
        tag = f'<Item name="{key}" sample="0">'
        if tag in md:
            try:
                stats[key] = float(md.split(tag, 1)[1].split("<", 1)[0])
            except ValueError:
                pass
    return {"width": w, "height": h, "rows_per_strip": rps, "offsets": offsets, "counts": counts,
            "gdal_stats": stats}


def decode_raster(tif: bytes, decoder, width: int | None = WIDTH, height: int | None = HEIGHT,
                  check_product: bool = True) -> tuple[bytes, dict]:
    """Return the full row-major raster as little-endian float32 bytes."""
    if sys.byteorder != "little":
        raise SystemExit("big-endian host not supported")
    lay = tiff_layout(tif, width, height, check_product)
    w, h, rps = lay["width"], lay["height"], lay["rows_per_strip"]
    row_bytes = w * 4
    frame = bytearray()
    for i, (off, cnt) in enumerate(zip(lay["offsets"], lay["counts"])):
        rows = min(rps, h - i * rps)
        need = rows * row_bytes
        strip = decoder(tif[off:off + cnt], need)
        if len(strip) != need:
            raise ValueError(f"strip {i}: decoded {len(strip)} bytes, expected {need}")
        frame += strip
    return bytes(frame), lay


# --------------------------------------------------------------------------- sources


def load_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != EXPECTED_FILES:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_FILES}")
    for r in rows:
        if r["method"] not in SERIES:
            raise SystemExit(f"bad method {r['method']}")
    return rows


def paths(data_dir: str) -> dict:
    root = Path(data_dir)
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID,
        "filtered": root / "filtered" / DATASET_ID,
        "index": root / "index" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID,
    }


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES[row['method']]}/{row['species']}.f32"


# --------------------------------------------------------------------------- build side


def build_filter(frame: bytes) -> tuple[bytes, dict]:
    """Float-comparison classifier (build). Keeps valid cells in row-major order."""
    vals = array("f")
    vals.frombytes(frame)
    keep = array("f")
    nodata = nan = zero = 0
    bad: list[float] = []
    vmin, vmax = math.inf, -math.inf
    total = 0.0
    for v in vals:
        if v != v:
            nan += 1
            continue
        if v == NODATA_F32:
            nodata += 1
            continue
        if v < 0.0 or v > MAX_HEADS:
            bad.append(v)
            continue
        if v == 0.0:
            zero += 1
        keep.append(v)
        total += v
        if v < vmin:
            vmin = v
        if v > vmax:
            vmax = v
    if bad:
        raise ValueError(f"{len(bad)} values outside nodata U NaN U [0, {MAX_HEADS:g}], e.g. {bad[:5]}")
    n = len(keep)
    st = {
        "grid_cells": len(vals), "value_count": n, "nodata_count": nodata, "nan_count": nan,
        "zero_count": zero, "zero_fraction": zero / n if n else None,
        "min": vmin if n else None, "max": vmax if n else None, "sum": total,
        "distinct_values": len(set(keep)),
    }
    return keep.tobytes(), st


def _build_one(args: tuple) -> dict:
    row, tif_path, out_path = args
    tif = Path(tif_path).read_bytes()
    frame, lay = decode_raster(tif, lzw_decode)
    payload, st = build_filter(frame)
    tmp = Path(out_path + ".tmp")
    tmp.write_bytes(payload)
    tmp.replace(out_path)
    st["sha256"] = hashlib.sha256(payload).hexdigest()
    st["gdal_stats"] = lay["gdal_stats"]
    return st


def workers() -> int:
    return max(1, min(int(os.environ.get("GLW4_WORKERS", "16")), os.cpu_count() or 1))


def cmd_check_download(a) -> None:
    p = paths(a.data_dir)
    rows = load_sources(Path(a.sources))
    for row in rows:
        fp = p["downloads"] / row["filename"]
        raw = fp.read_bytes()
        if len(raw) != int(row["filesize"]):
            raise SystemExit(f"{fp.name}: {len(raw)} bytes, expected {row['filesize']}")
        md5 = hashlib.md5(raw).hexdigest()
        if md5 != row["md5"]:
            raise SystemExit(f"{fp.name}: MD5 {md5} != pinned {row['md5']}")
        lay = tiff_layout(raw)
        # decode a few strips through the middle as a semantic payload check
        probe = 0
        for i in range(0, len(lay["offsets"]), max(1, len(lay["offsets"]) // 8)):
            off, cnt = lay["offsets"][i], lay["counts"][i]
            need = min(lay["rows_per_strip"], HEIGHT - i * lay["rows_per_strip"]) * WIDTH * 4
            strip = lzw_decode(raw[off:off + cnt], need)
            if len(strip) != need:
                raise SystemExit(f"{fp.name}: strip {i} decodes to {len(strip)} bytes, expected {need}")
            probe += 1
        print(f"ok {fp.name} md5={md5} strips={len(lay['offsets'])} rps={lay['rows_per_strip']} "
              f"probe_strips={probe} gdal_stats={lay['gdal_stats']}")
    print(f"validated {len(rows)} GeoTIFFs")


def cmd_build(a) -> None:
    p = paths(a.data_dir)
    rows = load_sources(Path(a.sources))
    if p["samples"].exists():
        shutil.rmtree(p["samples"])
    for k in ("filtered", "index"):
        p[k].mkdir(parents=True, exist_ok=True)
    for sid in SERIES.values():
        (p["samples"] / sid).mkdir(parents=True, exist_ok=True)
    jobs = [(row, str(p["downloads"] / row["filename"]), str(p["root"] / sample_rel(row))) for row in rows]
    with ProcessPoolExecutor(max_workers=workers()) as ex:
        results = list(ex.map(_build_one, jobs))
    index_rows = []
    per_series: dict[str, dict] = {}
    for row, st in zip(rows, results):
        sid = SERIES[row["method"]]
        if st["value_count"] < MIN_VALID or st["value_count"] - st["zero_count"] < MIN_NONZERO \
                or st["distinct_values"] < MIN_DISTINCT or st["min"] == st["max"]:
            raise SystemExit(f"{row['filename']}: degenerate raster {st}")
        gmax = st["gdal_stats"].get("STATISTICS_MAXIMUM")
        print(f"{sid}/{row['species']}: valid={st['value_count']} nodata={st['nodata_count']} nan={st['nan_count']} "
              f"zero_frac={st['zero_fraction']:.4f} distinct={st['distinct_values']} min={st['min']} "
              f"max={st['max']!r} gdal_max={gmax} sum={st['sum']:.0f}")
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": sid, "sample_path": sample_rel(row),
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": st["value_count"] * 4,
            "value_count": st["value_count"], "species": row["species"], "method": row["method"],
            "source_file": row["filename"], "source_datafile_id": int(row["datafile_id"]),
            "source_md5": row["md5"], "grid_cells": st["grid_cells"], "nodata_count": st["nodata_count"],
            "nan_count": st["nan_count"], "zero_count": st["zero_count"],
            "zero_fraction": round(st["zero_fraction"], 6), "distinct_values": st["distinct_values"],
            "min": st["min"], "max": st["max"], "sum": round(st["sum"], 3), "sha256": st["sha256"],
            "cell_order": "valid cells of the 2160x4320 grid in row-major order (north-to-south, west-to-east)",
        })
        agg = per_series.setdefault(sid, {"samples": 0, "values": 0, "bytes": 0, "zeros": 0})
        agg["samples"] += 1
        agg["values"] += st["value_count"]
        agg["bytes"] += st["value_count"] * 4
        agg["zeros"] += st["zero_count"]
    with (p["index"] / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    for agg in per_series.values():
        agg["zero_fraction"] = agg["zeros"] / agg["values"]
    (p["filtered"] / "build_stats.json").write_text(json.dumps(
        {"dataset_id": DATASET_ID, "series": per_series,
         "per_sample": [{k: r[k] for k in ("series_id", "species", "value_count", "nodata_count", "zero_fraction",
                                           "distinct_values", "min", "max", "sum")} for r in index_rows]},
        indent=1) + "\n", encoding="utf-8")
    print(json.dumps(per_series, indent=1))


# --------------------------------------------------------------------------- verify side


def verify_classify(frame: bytes) -> tuple[bytes, dict]:
    """Bit-pattern classifier (verify), independent of build_filter's float compares."""
    words = array("I")
    words.frombytes(frame)
    keep = array("I")
    nodata = nan = zero = bad = 0
    max_bits = struct.unpack("<I", struct.pack("<f", MAX_HEADS))[0]
    for u in words:
        if u == NODATA_BITS:
            nodata += 1
        elif (u & 0x7F800000) == 0x7F800000 and (u & 0x007FFFFF):
            nan += 1
        elif u == 0 or u == 0x80000000:
            zero += 1
            keep.append(u)
        elif u & 0x80000000 or u > max_bits:
            bad += 1  # negative, +inf, or above MAX_HEADS (positive floats order like their bits)
        else:
            keep.append(u)
    return keep.tobytes(), {"value_count": len(keep), "nodata_count": nodata, "nan_count": nan,
                            "zero_count": zero, "bad": bad}


def _verify_one(args: tuple) -> dict:
    row, tif_path = args
    raw = Path(tif_path).read_bytes()
    if hashlib.md5(raw).hexdigest() != row["md5"]:
        return {"error": "source MD5 mismatch"}
    frame, _lay = decode_raster(raw, lzw_decode_ref)
    payload, st = verify_classify(frame)
    st["sha256"] = hashlib.sha256(payload).hexdigest()
    f = array("f")
    f.frombytes(payload)
    st["min"] = min(f) if f else None
    st["max"] = max(f) if f else None
    st["distinct_values"] = len(set(f))
    return st


def cmd_verify(a) -> None:
    import tomllib
    p = paths(a.data_dir)
    rows = load_sources(Path(a.sources))
    manifest = tomllib.loads((Path(a.sources).parent / "manifest.toml").read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest["series"]}
    index = [json.loads(l) for l in (p["index"] / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    failures: list[str] = []
    if len(by_path) != len(index) or len(index) != len(rows):
        failures.append(f"index has {len(index)} rows ({len(by_path)} unique), expected {len(rows)}")
    jobs = [(row, str(p["downloads"] / row["filename"])) for row in rows]
    with ProcessPoolExecutor(max_workers=workers()) as ex:
        results = list(ex.map(_verify_one, jobs))
    totals: dict[str, list[int]] = {sid: [0, 0] for sid in SERIES.values()}
    hashes: set[str] = set()
    for row, st in zip(rows, results):
        name = f"{row['method']}/{row['species']}"
        if "error" in st:
            failures.append(f"{name}: {st['error']}")
            continue
        rel = sample_rel(row)
        r = by_path.get(rel)
        if r is None:
            failures.append(f"{name}: missing index row {rel}")
            continue
        data = (p["root"] / rel).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if st["bad"]:
            failures.append(f"{name}: {st['bad']} values outside nodata U NaN U [0, {MAX_HEADS:g}]")
        if sha != st["sha256"] or sha != r["sha256"]:
            failures.append(f"{name}: sample bytes differ from independent re-decode")
        if len(data) != st["value_count"] * 4 or r["value_count"] != st["value_count"] \
                or r["sample_size_bytes"] != len(data):
            failures.append(f"{name}: size/value_count mismatch")
        for k in ("nodata_count", "nan_count", "zero_count", "distinct_values", "min", "max"):
            if r[k] != st[k]:
                failures.append(f"{name}: index {k}={r[k]} != recomputed {st[k]}")
        if st["nodata_count"] + st["nan_count"] + st["value_count"] != WIDTH * HEIGHT:
            failures.append(f"{name}: cell classes do not sum to the grid")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"], r.get("float_format")) \
                != ("float", 32, "little", 4, "ieee754") or r["series_id"] != SERIES[row["method"]] \
                or r["dataset_id"] != DATASET_ID:
            failures.append(f"{name}: index typing wrong")
        nonzero = st["value_count"] - st["zero_count"]
        if st["value_count"] < MIN_VALID or nonzero < MIN_NONZERO or st["distinct_values"] < MIN_DISTINCT \
                or st["min"] == st["max"]:
            failures.append(f"{name}: degenerate (valid={st['value_count']} nonzero={nonzero} "
                            f"distinct={st['distinct_values']})")
        if sha in hashes:
            failures.append(f"{name}: duplicate sample")
        hashes.add(sha)
        t = totals[SERIES[row["method"]]]
        t[0] += 1
        t[1] += len(data)
        print(f"{name}: ok valid={st['value_count']} nodata={st['nodata_count']} nan={st['nan_count']} "
              f"zero_frac={st['zero_count'] / st['value_count']:.4f} distinct={st['distinct_values']} sha256={sha[:16]}")
    for sid, (cnt, nbytes) in totals.items():
        ms = mseries.get(sid)
        if ms is None:
            failures.append(f"manifest lacks series {sid}")
            continue
        if ms["sample_count"] != cnt or ms["total_size_bytes"] != nbytes:
            failures.append(f"{sid}: manifest sample_count/total_size_bytes {ms['sample_count']}/"
                            f"{ms['total_size_bytes']} != realized {cnt}/{nbytes}")
        on_disk = sorted(x.name for x in (p["samples"] / sid).iterdir())
        expect = sorted(f"{row['species']}.f32" for row in rows if SERIES[row["method"]] == sid)
        if on_disk != expect:
            failures.append(f"{sid}: stray or missing sample files {on_disk}")
    extra = set(mseries) - set(SERIES.values())
    if extra:
        failures.append(f"manifest has unexpected series {sorted(extra)}")
    if failures:
        for f in failures:
            print("FAIL", f)
        raise SystemExit(1)
    print(f"verify ok: {sum(t[0] for t in totals.values())} samples, "
          f"{sum(t[1] for t in totals.values())} bytes, independent LZW decoder + bit-pattern classifier agree")


# --------------------------------------------------------------------------- self-test


def _make_strip_tiff(vals: array, w: int, h: int, rps: int, encoder=lzw_encode, predictor: int | None = 1) -> bytes:
    strips = []
    for y0 in range(0, h, rps):
        y1 = min(h, y0 + rps)
        strips.append(encoder(vals[y0 * w:y1 * w].tobytes()))
    tags = [(256, 3, [w]), (257, 3, [h]), (258, 3, [32]), (259, 3, [5]), (262, 3, [1]), (277, 3, [1]),
            (278, 3, [rps]), (284, 3, [1]), (339, 3, [3])]
    if predictor is not None:
        tags.append((317, 3, [predictor]))
    data = bytearray()
    offsets = []
    pos = 8
    for s in strips:
        offsets.append(pos)
        data += s
        pos += len(s)
    tags += [(273, 4, offsets), (279, 4, [len(s) for s in strips])]
    tags.sort()
    ifd_off = pos
    ext_off = ifd_off + 2 + 12 * len(tags) + 4
    ifd = bytearray(struct.pack("<H", len(tags)))
    ext = bytearray()
    for tag, ft, v in tags:
        payload = struct.pack("<" + TYPE_FMT[ft] * len(v), *v)
        ifd += struct.pack("<HHI", tag, ft, len(v))
        if len(payload) <= 4:
            ifd += payload.ljust(4, b"\0")
        else:
            ifd += struct.pack("<I", ext_off + len(ext))
            ext += payload
    ifd += b"\0" * 4
    return bytes(b"II" + struct.pack("<HI", 42, ifd_off) + data + ifd + ext)


def cmd_selftest(_a) -> None:
    import random
    rng = random.Random(20261216)
    decs = (lzw_decode, lzw_decode_ref)
    # 1. round trips: empty-ish, KwKwK case, all byte values, low/high entropy, long runs
    #    (long runs and high-entropy inputs walk the table through 511/1023/2047 and
    #    past 4094, exercising every early-change width step and mid-stream Clear codes).
    cases = [b"A", b"ABABABABABABAB", b"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", bytes(range(256)) * 3,
             bytes(rng.randrange(4) for _ in range(30000)), bytes(rng.randrange(256) for _ in range(20000)),
             b"\0" * 100000, struct.pack("<f", -3.4e38) * 4320]
    for c in cases:
        for kw in ({}, {"emit_eoi": False}, {"clear_at": 700}):
            enc = lzw_encode(c, **kw)
            for dec in decs:
                got = dec(enc, len(c))
                assert got == c, (dec.__name__, kw, len(c), len(got))
    print(f"lzw round trips ok ({len(cases)} cases x (EOI, no-EOI, early Clear at 700))")
    # 2. width transitions exactly at the early-change boundaries: count codes until each step
    data = bytes(rng.randrange(256) for _ in range(6000))
    enc = lzw_encode(data)
    for dec in decs:
        assert dec(enc, len(data)) == data
    late = lzw_encode(data, early_change=False)
    for dec in decs:
        try:
            got = dec(late, len(data))
        except ValueError:
            got = None
        assert got != data, f"{dec.__name__} accepted a late-change stream"
    print("early-change width rule required: late-change stream rejected/mis-decoded by both decoders")
    # 3. EOI must stop decoding even if bytes follow; Clear restarts the table
    enc = lzw_encode(b"HELLOHELLOHELLO") + lzw_encode(b"garbage-after-eoi")
    for dec in decs:
        assert dec(enc, 10**6) == b"HELLOHELLOHELLO", dec.__name__
    print("EOI terminates; trailing bytes ignored")
    # 4. invalid first code after Clear is rejected
    bad = bytes([0x80, 0x40, 0x80])  # 9-bit codes 256 (Clear) then 258 as first code
    for dec in decs:
        try:
            dec(bad, 100)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{dec.__name__} accepted code 258 right after Clear")
    print("invalid first code after Clear rejected")
    # 5. strip TIFF round trip with nodata, NaN, zeros, runs and heavy-tailed values
    w, h = 300, 37
    vals = array("f", [0.0]) * (w * h)
    for i in range(w * h):
        r = rng.random()
        if r < 0.3:
            vals[i] = NODATA_F32
        elif r < 0.32:
            vals[i] = float("nan")
        elif r < 0.5:
            vals[i] = 0.0
        elif r < 0.7:
            vals[i] = 1430.157  # areal-weighted style run value
        else:
            vals[i] = rng.lognormvariate(3.0, 2.0)
    expect_keep = array("f", [v for v in vals if v == v and v != NODATA_F32])
    for rps in (1, 5, 37):
        tif = _make_strip_tiff(vals, w, h, rps)
        for dec in decs:
            frame, lay = decode_raster(tif, dec, width=None, height=None, check_product=False)
            assert frame == vals.tobytes(), ("frame mismatch", rps, dec.__name__)
        kb, bst = build_filter(frame)
        vb, vst = verify_classify(frame)
        assert kb == vb == expect_keep.tobytes(), "build/verify classifiers disagree"
        assert bst["nodata_count"] == vst["nodata_count"] and bst["nan_count"] == vst["nan_count"]
        assert bst["zero_count"] == vst["zero_count"] and bst["value_count"] == vst["value_count"]
    print(f"strip TIFF {w}x{h} (rps 1/5/37, ragged last strip) decodes byte-exact; build and verify classifiers agree")
    # 6. predictor != 1 and missing product tags are rejected
    try:
        tiff_layout(_make_strip_tiff(vals, w, h, 1, predictor=3), width=None, height=None, check_product=False)
    except ValueError as exc:
        assert "Predictor=1" in str(exc)
    else:
        raise AssertionError("Predictor=3 not rejected")
    try:
        tiff_layout(_make_strip_tiff(vals, w, h, 1), width=w, height=h, check_product=True)
    except ValueError as exc:
        assert "GDAL_NODATA" in str(exc)
    else:
        raise AssertionError("product assertions did not fire")
    # 7. negative non-nodata value is fatal in both classifiers
    neg = array("f", [1.0, -2.0, NODATA_F32]).tobytes()
    try:
        build_filter(neg)
    except ValueError:
        pass
    else:
        raise AssertionError("negative value accepted by build")
    assert verify_classify(neg)[1]["bad"] == 1
    assert NODATA_BITS == 0xFF7FC99E, hex(NODATA_BITS)
    # 8. both GDAL_NODATA spellings seen in GLW4 map to the stored pattern
    for s in ("-3.4e+038", "-3.39999999999999996e+38\x00", " -3.4e+38 "):
        assert gdal_nodata_bits(s) == NODATA_BITS, s
    for s in (None, "", "nan", "-9999", "0", "-3.5e+38", "-1e39"):
        assert gdal_nodata_bits(s) != NODATA_BITS, s
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["selftest", "check-download", "build", "verify"])
    ap.add_argument("--data-dir", default=os.environ.get("DATA_DIR", ".data"))
    ap.add_argument("--sources", default=str(Path(__file__).resolve().parent.parent / "sources.tsv"))
    a = ap.parse_args()
    {"selftest": cmd_selftest, "check-download": cmd_check_download, "build": cmd_build,
     "verify": cmd_verify}[a.command](a)


if __name__ == "__main__":
    main()
