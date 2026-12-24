#!/usr/bin/env python3
"""COMET LiCSAR Sentinel-1 geocoded interferometric coherence -> raw uint8 rasters.

Pure standard-library Python. Subcommands:

  selftest            round-trip synthetic uint8 GeoTIFFs (classic and
                      BigTIFF, RowsPerStrip 1, 2, 3, full and oversized,
                      partial last strip, Compression 8 + Predictor 2) through
                      the build decoder and the independent verify decoder
  check FILE          parse one downloaded *.geo.cc.tif, require the pinned
                      product layout, decode every strip, apply the
                      non-degeneracy / fill rules (download.sh)
  build               decode the pinned local rasters into samples + index
  verify              independently re-derive every sample and re-check the
                      index, manifest totals and non-degeneracy rules

Decoding (TIFF 6.0 Predictor=2 horizontal differencing, 8-bit, 1 sample/px):
  per strip: zlib inflate -> for each row of `width` bytes, value[i] =
  (value[i-1] + stored[i]) mod 256 with value[-1] = 0. The uint8 values are
  copied unchanged (byte order is irrelevant for 8-bit data).

Only local files are read by build/verify; network I/O lives in download.sh.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import random
import shutil
import struct
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "comet_licsar_s1_interferogram_coherence_u8"
SERIES_ID = "geo_cc_coherence_u8"
AXES = ["latitude_row_north_to_south", "longitude_column_west_to_east"]
MAX_VALUE_SHARE = 0.70      # fill rule: reject a raster where any single value covers > 70 %
MIN_DISTINCT = 100          # of the 256 possible codes
PIXEL_DEG = 0.001
MAX_BASELINE_DAYS = (6, 12)

# TIFF tag ids
T_WIDTH, T_LENGTH, T_BPS, T_COMPRESSION, T_PHOTOMETRIC = 256, 257, 258, 259, 262
T_STRIP_OFFSETS, T_SPP, T_ROWS_PER_STRIP, T_STRIP_BYTE_COUNTS = 273, 277, 278, 279
T_PLANAR, T_PREDICTOR, T_SAMPLE_FORMAT = 284, 317, 339
T_TILE_WIDTH, T_TILE_OFFSETS = 322, 324
T_PIXEL_SCALE, T_TIEPOINT = 33550, 33922

TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8,
              11: 4, 12: 8, 16: 8, 17: 8, 18: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d",
            16: "Q", 17: "q", 18: "Q"}


# --------------------------------------------------------------------------
# TIFF / BigTIFF little-endian parsing
# --------------------------------------------------------------------------
def parse_tiff(buf: bytes, name: str) -> dict:
    """Parse the first IFD of a little-endian classic TIFF or BigTIFF."""
    if len(buf) < 16 or buf[:2] != b"II":
        raise ValueError(f"{name}: not a little-endian TIFF (magic {buf[:4]!r})")
    (version,) = struct.unpack_from("<H", buf, 2)
    if version == 42:
        big = False
        (ifd_off,) = struct.unpack_from("<I", buf, 4)
        cnt_fmt, cnt_size, ent_size, val_size = "<H", 2, 12, 4
    elif version == 43:
        big = True
        bytesize, zero, ifd_off = struct.unpack_from("<HHQ", buf, 4)
        if bytesize != 8 or zero != 0:
            raise ValueError(f"{name}: malformed BigTIFF header")
        cnt_fmt, cnt_size, ent_size, val_size = "<Q", 8, 20, 8
    else:
        raise ValueError(f"{name}: unknown TIFF version {version}")
    if ifd_off < 8 or ifd_off + cnt_size > len(buf):
        raise ValueError(f"{name}: IFD offset {ifd_off} out of range")
    (count,) = struct.unpack_from(cnt_fmt, buf, ifd_off)
    if count == 0 or count > 4096:
        raise ValueError(f"{name}: implausible IFD entry count {count}")
    end = ifd_off + cnt_size + ent_size * count
    if end > len(buf):
        raise ValueError(f"{name}: truncated IFD")
    tags: dict[int, tuple] = {}
    for i in range(count):
        base = ifd_off + cnt_size + ent_size * i
        if big:
            tag, typ, n = struct.unpack_from("<HHQ", buf, base)
            raw_off = base + 12
            (ptr,) = struct.unpack_from("<Q", buf, raw_off)
        else:
            tag, typ, n = struct.unpack_from("<HHI", buf, base)
            raw_off = base + 8
            (ptr,) = struct.unpack_from("<I", buf, raw_off)
        if typ not in TYPE_SIZES:
            raise ValueError(f"{name}: tag {tag} has unknown type {typ}")
        nbytes = TYPE_SIZES[typ] * n
        off = raw_off if nbytes <= val_size else ptr
        if off + nbytes > len(buf):
            raise ValueError(f"{name}: tag {tag} data out of range")
        if typ == 2:
            tags[tag] = (buf[off: off + nbytes].rstrip(b"\x00").decode("ascii", "replace"),)
        elif typ in (5, 10):
            fmt = "<" + ("I" if typ == 5 else "i") * (2 * n)
            v = struct.unpack_from(fmt, buf, off)
            tags[tag] = tuple(v[j] / v[j + 1] if v[j + 1] else float("nan") for j in range(0, 2 * n, 2))
        elif typ in TYPE_FMT:
            tags[tag] = struct.unpack_from("<" + TYPE_FMT[typ] * n, buf, off)
        else:
            tags[tag] = (buf[off: off + nbytes],)
    return {"bigtiff": big, "tags": tags}


def raster_layout(buf: bytes, name: str) -> dict:
    """Validate the pinned uint8 single-band stripped layout; return geometry."""
    info = parse_tiff(buf, name)
    t = info["tags"]

    def one(tag: int, default=None):
        if tag not in t:
            if default is None:
                raise ValueError(f"{name}: missing TIFF tag {tag}")
            return default
        return t[tag][0]

    width, height = one(T_WIDTH), one(T_LENGTH)
    if T_TILE_WIDTH in t or T_TILE_OFFSETS in t:
        raise ValueError(f"{name}: tiled TIFF not supported (expected strips)")
    checks = {
        "BitsPerSample": (one(T_BPS), 8),
        "SamplesPerPixel": (one(T_SPP, 1), 1),
        "SampleFormat": (one(T_SAMPLE_FORMAT, 1), 1),
        "PlanarConfiguration": (one(T_PLANAR, 1), 1),
        "Compression": (one(T_COMPRESSION, 1), 8),
        "Predictor": (one(T_PREDICTOR, 1), 2),
    }
    for label, (got, want) in checks.items():
        if got != want:
            raise ValueError(f"{name}: {label}={got}, expected {want}")
    if T_PIXEL_SCALE not in t:
        raise ValueError(f"{name}: missing ModelPixelScale")
    ps = t[T_PIXEL_SCALE]
    if abs(ps[0] - PIXEL_DEG) > 1e-9 or abs(ps[1] - PIXEL_DEG) > 1e-9:
        raise ValueError(f"{name}: pixel scale {ps[:2]}, expected {PIXEL_DEG} deg")
    rps = min(one(T_ROWS_PER_STRIP, height), height)
    offsets = t[T_STRIP_OFFSETS]
    counts = t[T_STRIP_BYTE_COUNTS]
    nstrips = (height + rps - 1) // rps
    if len(offsets) != nstrips or len(counts) != nstrips:
        raise ValueError(f"{name}: {len(offsets)} strip offsets / {len(counts)} counts, expected {nstrips}")
    for o, c in zip(offsets, counts):
        if o + c > len(buf) or c <= 0:
            raise ValueError(f"{name}: strip [{o}, {o + c}) outside file of {len(buf)} bytes")
    tie = list(t[T_TIEPOINT][3:5]) if T_TIEPOINT in t else None
    return {
        "bigtiff": info["bigtiff"], "width": width, "height": height,
        "rows_per_strip": rps, "offsets": offsets, "counts": counts,
        "pixel_scale": list(ps[:2]), "tiepoint_lonlat": tie,
    }


_MASK = (255).__and__


def decode_raster(buf: bytes, name: str, layout: dict | None = None) -> tuple[dict, bytes]:
    """Build decoder: return (layout, uint8 raster bytes, row-major N->S, W->E)."""
    lay = layout or raster_layout(buf, name)
    width, height, rps = lay["width"], lay["height"], lay["rows_per_strip"]
    out = bytearray()
    for s, (o, c) in enumerate(zip(lay["offsets"], lay["counts"])):
        rows = min(rps, height - s * rps)
        d = zlib.decompressobj()
        data = d.decompress(buf[o: o + c])
        if not d.eof:
            raise ValueError(f"{name}: strip {s} zlib stream truncated")
        if len(data) != rows * width:
            raise ValueError(f"{name}: strip {s} decoded {len(data)} bytes, expected {rows * width}")
        for r in range(rows):
            out += bytes(map(_MASK, itertools.accumulate(data[r * width: (r + 1) * width])))
    if len(out) != width * height:
        raise ValueError(f"{name}: decoded {len(out)} bytes, expected {width * height}")
    return lay, bytes(out)


def decode_raster_reference(buf: bytes, name: str, lay: dict) -> bytes:
    """Independent decoder used by verify: one zlib.decompress per strip and a
    modular running sum carried explicitly per element (no shared helper)."""
    w, h, rps = lay["width"], lay["height"], lay["rows_per_strip"]
    out = bytearray(w * h)
    pos = 0
    for s in range(len(lay["offsets"])):
        o, c = lay["offsets"][s], lay["counts"][s]
        nrows = min(rps, h - s * rps)
        d = zlib.decompress(buf[o:o + c])
        if len(d) != nrows * w:
            raise ValueError(f"{name}: strip {s} has {len(d)} bytes, expected {nrows * w}")
        for r in range(nrows):
            row = d[r * w:(r + 1) * w]
            out[pos:pos + w] = bytes(itertools.accumulate(row, lambda a, b: (a + b) % 256))
            pos += w
    if pos != w * h:
        raise ValueError(f"{name}: reference decoder produced {pos} values, expected {w * h}")
    return bytes(out)


# --------------------------------------------------------------------------
# Reference encoder (selftest only)
# --------------------------------------------------------------------------
def write_tiff(values: bytes, width: int, height: int, rps: int, bigtiff: bool) -> bytes:
    strips = []
    for s in range(0, height, rps):
        rows = min(rps, height - s)
        enc = bytearray()
        for r in range(s, s + rows):
            row = values[r * width:(r + 1) * width]
            prev = 0
            for b in row:
                enc.append((b - prev) & 0xFF)
                prev = b
        strips.append(zlib.compress(bytes(enc), 6))
    header_size = 16 if bigtiff else 8
    data = bytearray()
    offsets = []
    for st in strips:
        offsets.append(header_size + len(data))
        data += st
        if len(data) % 2:
            data += b"\x00"
    counts = [len(s) for s in strips]
    ifd_base = header_size + len(data)
    entries = [
        (T_WIDTH, 3, [width]), (T_LENGTH, 3, [height]), (T_BPS, 3, [8]),
        (T_COMPRESSION, 3, [8]), (T_PHOTOMETRIC, 3, [1]),
        (T_STRIP_OFFSETS, 16 if bigtiff else 4, offsets), (T_SPP, 3, [1]),
        (T_ROWS_PER_STRIP, 3, [rps]), (T_STRIP_BYTE_COUNTS, 16 if bigtiff else 4, counts),
        (T_PLANAR, 3, [1]), (T_PREDICTOR, 3, [2]), (T_SAMPLE_FORMAT, 3, [1]),
        (T_PIXEL_SCALE, 12, [PIXEL_DEG, PIXEL_DEG, 0.0]),
        (T_TIEPOINT, 12, [0.0, 0.0, 0.0, -3.5, 40.2, 0.0]),
    ]
    entries.sort()
    ent_size = 20 if bigtiff else 12
    val_size = 8 if bigtiff else 4
    cnt_size = 8 if bigtiff else 2
    extra = bytearray()
    extra_base = ifd_base + cnt_size + ent_size * len(entries) + val_size
    ifd = bytearray(struct.pack("<Q" if bigtiff else "<H", len(entries)))
    for tag, typ, vals in entries:
        payload = struct.pack("<" + TYPE_FMT[typ] * len(vals), *vals)
        if len(payload) <= val_size:
            field = payload.ljust(val_size, b"\x00")
        else:
            field = struct.pack("<Q" if bigtiff else "<I", extra_base + len(extra))
            extra += payload
            if len(extra) % 2:
                extra += b"\x00"
        if bigtiff:
            ifd += struct.pack("<HHQ", tag, typ, len(vals)) + field
        else:
            ifd += struct.pack("<HHI", tag, typ, len(vals)) + field
    ifd += b"\x00" * val_size
    head = b"II" + (struct.pack("<HHHQ", 43, 8, 0, ifd_base) if bigtiff else struct.pack("<HI", 42, ifd_base))
    return bytes(head + data + ifd + extra)


def cmd_selftest(_args) -> None:
    rng = random.Random(20261224)
    cases = 0
    for width, height in ((37, 11), (130, 7), (1, 5), (256, 4)):
        vals = bytearray()
        for y in range(height):
            for x in range(width):
                r = rng.random()
                if r < 0.3:
                    vals.append(0)
                elif r < 0.35:
                    vals.append(rng.choice([1, 254, 255]))
                else:
                    vals.append(rng.randrange(256))
        vals = bytes(vals)
        for rps in (1, 2, 3, height, height + 4):
            for big in (False, True):
                tif = write_tiff(vals, width, height, rps, big)
                lay, out = decode_raster(tif, "synthetic")
                if out != vals:
                    raise SystemExit(f"selftest mismatch w={width} h={height} rps={rps} big={big}")
                if decode_raster_reference(tif, "synthetic", lay) != vals:
                    raise SystemExit(f"selftest reference mismatch w={width} h={height} rps={rps} big={big}")
                if lay["bigtiff"] != big or lay["tiepoint_lonlat"] != [-3.5, 40.2]:
                    raise SystemExit("selftest: header field mismatch")
                cases += 1
    # known value: stored deltas [10, 250, 7] -> values [10, 4, 11]
    known = zlib.compress(bytes([10, 250, 7]))
    tif = bytearray(write_tiff(bytes([10, 4, 11]), 3, 1, 1, False))
    lay = raster_layout(bytes(tif), "known")
    if tif[lay["offsets"][0]: lay["offsets"][0] + lay["counts"][0]] != known:
        raise SystemExit("selftest: encoder did not produce the expected deltas")
    if decode_raster(bytes(tif), "known")[1] != bytes([10, 4, 11]):
        raise SystemExit("selftest: known-value predictor-2 check failed")
    # corrupted strip must be rejected
    tif = bytearray(write_tiff(bytes(range(64)), 16, 4, 2, False))
    lay = raster_layout(bytes(tif), "trunc")
    o, c = lay["offsets"][0], lay["counts"][0]
    tif[o + c - 3: o + c] = b"\x00\x00\x00"
    try:
        decode_raster(bytes(tif), "trunc")
    except (ValueError, zlib.error):
        pass
    else:
        raise SystemExit("selftest: corrupted strip was not rejected")
    # float coherence encoding must be rejected
    bad = bytearray(write_tiff(bytes(16), 4, 4, 2, False))
    lay_info = parse_tiff(bytes(bad), "bps")
    (ifd_off,) = struct.unpack_from("<I", bad, 4)
    (n,) = struct.unpack_from("<H", bad, ifd_off)
    for i in range(n):
        base = ifd_off + 2 + 12 * i
        if struct.unpack_from("<H", bad, base)[0] == T_BPS:
            struct.pack_into("<H", bad, base + 8, 32)
    try:
        raster_layout(bytes(bad), "bps")
    except ValueError:
        pass
    else:
        raise SystemExit("selftest: BitsPerSample=32 was not rejected")
    del lay_info
    # fill rule
    try:
        check_stats("fill", raster_stats(bytes(800) + bytes(range(200)) * 1))
    except ValueError:
        pass
    else:
        raise SystemExit("selftest: fill rule did not trigger")
    print(f"selftest ok cases={cases + 4}")


# --------------------------------------------------------------------------
# Sources, stats
# --------------------------------------------------------------------------
def read_sources(path: Path) -> list[dict]:
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            vals = line.rstrip("\n").split("\t")
            if len(vals) != len(header):
                raise SystemExit(f"{path}: malformed row {line!r}")
            rows.append(dict(zip(header, vals)))
    return rows


def raster_stats(u8: bytes) -> dict:
    n = len(u8)
    hist = [u8.count(bytes((v,))) for v in range(256)]
    if sum(hist) != n:
        raise ValueError("histogram does not add up")
    present = [v for v in range(256) if hist[v]]
    valid = n - hist[0]
    top = max(range(256), key=lambda v: hist[v])
    return {
        "value_count": n, "zero_count": hist[0], "zero_fraction": hist[0] / n,
        "distinct_values": len(present), "min": present[0], "max": present[-1],
        "mode_value": top, "max_value_share": hist[top] / n,
        "mean_valid": (sum(v * hist[v] for v in range(1, 256)) / valid) if valid else None,
    }


def check_stats(name: str, st: dict) -> None:
    if st["distinct_values"] < 2 or st["min"] == st["max"]:
        raise ValueError(f"{name}: constant raster")
    if st["distinct_values"] < MIN_DISTINCT:
        raise ValueError(f"{name}: only {st['distinct_values']} distinct coherence codes")
    if st["max_value_share"] > MAX_VALUE_SHARE:
        raise ValueError(f"{name}: value {st['mode_value']} covers {st['max_value_share']:.3f} "
                         f"of the raster (> {MAX_VALUE_SHARE}); fill-dominated frame")


def check_source_row(src: dict) -> None:
    pair = src["pair"]
    if src["filename"] != f"{pair}.geo.cc.tif":
        raise SystemExit(f"bad filename {src['filename']}")
    if int(src["baseline_days"]) not in MAX_BASELINE_DAYS:
        raise SystemExit(f"{src['filename']}: baseline {src['baseline_days']} not 6/12 days")


def cmd_check(args) -> None:
    path = Path(args.file)
    buf = path.read_bytes()
    lay, u8 = decode_raster(buf, path.name)
    if args.width and (lay["width"], lay["height"]) != (args.width, args.height):
        raise SystemExit(f"{path.name}: raster {lay['width']}x{lay['height']}, expected {args.width}x{args.height}")
    st = raster_stats(u8)
    check_stats(path.name, st)
    print(f"check ok {path.name} {lay['width']}x{lay['height']} rps={lay['rows_per_strip']} "
          f"zero_fraction={st['zero_fraction']:.4f} max_share={st['max_value_share']:.4f} "
          f"distinct={st['distinct_values']} range=[{st['min']},{st['max']}]")


def data_root(args) -> Path:
    d = Path(args.data_dir)
    return d if d.is_absolute() else Path(args.repo_root) / d


def cmd_build(args) -> None:
    data = data_root(args)
    sources = read_sources(Path(args.sources))
    dl = data / "downloads" / DATASET_ID / "rasters"
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data / "index" / DATASET_ID
    filt = data / "filtered" / DATASET_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt.mkdir(parents=True, exist_ok=True)
    rows = []
    total = 0
    for src in sources:
        check_source_row(src)
        fn = src["filename"]
        local = dl / src["frame"] / fn
        buf = local.read_bytes()
        if len(buf) != int(src["size_bytes"]):
            raise SystemExit(f"{fn}: size {len(buf)} != pinned {src['size_bytes']}")
        src_sha = hashlib.sha256(buf).hexdigest()
        if src["sha256"] != "-" and src_sha != src["sha256"]:
            raise SystemExit(f"{fn}: sha256 {src_sha} != pinned {src['sha256']}")
        lay, u8 = decode_raster(buf, fn)
        if (lay["width"], lay["height"]) != (int(src["width"]), int(src["height"])):
            raise SystemExit(f"{fn}: raster size differs from sources.tsv")
        st = raster_stats(u8)
        check_stats(fn, st)
        stem = f"{src['frame']}__{src['pair']}"
        sp = out_dir / f"{stem}.u8"
        sp.write_bytes(u8)
        total += len(u8)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(sp.relative_to(data)),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(u8),
            "value_count": lay["width"] * lay["height"],
            "shape": [lay["height"], lay["width"]], "axes": AXES,
            "track": int(src["track"]), "frame": src["frame"], "pass_direction": src["frame"][3],
            "pair": src["pair"], "baseline_days": int(src["baseline_days"]),
            "source_file": fn, "source_url": src["url"],
            "source_size_bytes": len(buf), "source_sha256": src_sha,
            "sample_sha256": hashlib.sha256(u8).hexdigest(),
            "rows_per_strip": lay["rows_per_strip"], "bigtiff": lay["bigtiff"],
            "tiepoint_lonlat": lay["tiepoint_lonlat"], "pixel_scale": lay["pixel_scale"],
            "zero_count": st["zero_count"], "zero_fraction": round(st["zero_fraction"], 6),
            "max_value_share": round(st["max_value_share"], 6), "distinct_values": st["distinct_values"],
            "min": st["min"], "max": st["max"], "mean_valid": st["mean_valid"],
        })
        print(f"sample {stem} {lay['width']}x{lay['height']} bytes={len(u8)} zero_fraction={st['zero_fraction']:.4f} "
              f"max_share={st['max_value_share']:.4f} distinct={st['distinct_values']} range=[{st['min']},{st['max']}]",
              flush=True)
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "sample_count": len(rows), "total_size_bytes": total, "total_values": total,
        "zero_fraction_overall": sum(r["zero_count"] for r in rows) / total,
        "zero_fraction_min": min(r["zero_fraction"] for r in rows),
        "zero_fraction_max": max(r["zero_fraction"] for r in rows),
        "max_value_share_max": max(r["max_value_share"] for r in rows),
        "baseline_days": {str(d): sum(1 for r in rows if r["baseline_days"] == d) for d in MAX_BASELINE_DAYS},
        "pass_direction": {p: sum(1 for r in rows if r["pass_direction"] == p) for p in "AD"},
        "source_sha256": {r["source_file"] + "@" + r["frame"]: r["source_sha256"] for r in rows},
    }
    (filt / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(f"build done samples={len(rows)} bytes={total}")


def cmd_verify(args) -> None:
    data = data_root(args)
    sources = read_sources(Path(args.sources))
    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit(f"manifest must declare exactly one series ({SERIES_ID})")
    ser = series[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["role"]) != ("uint", 8, "primary"):
        raise SystemExit("manifest series dtype/role mismatch")
    frames = [s["frame"] for s in sources]
    if len(set(frames)) != len(frames):
        raise SystemExit("sources.tsv repeats a frame (one pair per frame expected)")
    idx_path = data / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx_path.read_text().splitlines() if line.strip()]
    if len(rows) != len(sources):
        raise SystemExit(f"index has {len(rows)} rows, sources lists {len(sources)}")
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if len(on_disk) != len(rows):
        raise SystemExit(f"{len(on_disk)} files in {out_dir}, index has {len(rows)}")
    dl = data / "downloads" / DATASET_ID / "rasters"
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    total = 0
    hashes = set()
    for src, row in zip(sources, rows):
        check_source_row(src)
        for k in required:
            if k not in row:
                raise SystemExit(f"index row missing {k}")
        if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID:
            raise SystemExit("index ids mismatch")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 8, "little", 1):
            raise SystemExit("index dtype mismatch")
        if row["source_file"] != src["filename"] or row["frame"] != src["frame"]:
            raise SystemExit(f"index order mismatch at {src['frame']}/{src['filename']}")
        sp = data / row["sample_path"]
        sample = sp.read_bytes()
        if len(sample) != row["sample_size_bytes"] or row["value_count"] != len(sample):
            raise SystemExit(f"{sp}: size mismatch")
        buf = (dl / src["frame"] / src["filename"]).read_bytes()
        if len(buf) != int(src["size_bytes"]):
            raise SystemExit(f"{src['filename']}: source size changed")
        sha = hashlib.sha256(buf).hexdigest()
        if src["sha256"] != "-" and sha != src["sha256"]:
            raise SystemExit(f"{src['filename']}: source sha256 mismatch")
        if sha != row["source_sha256"]:
            raise SystemExit(f"{src['filename']}: source sha256 differs from index")
        lay = raster_layout(buf, src["filename"])
        if (lay["width"], lay["height"]) != (int(src["width"]), int(src["height"])):
            raise SystemExit(f"{src['filename']}: raster size differs from sources.tsv")
        rederived = decode_raster_reference(buf, src["filename"], lay)
        if rederived != sample:
            raise SystemExit(f"{sp}: sample bytes differ from independent re-derivation")
        if [lay["height"], lay["width"]] != row["shape"]:
            raise SystemExit(f"{sp}: shape mismatch")
        st = raster_stats(sample)
        check_stats(sp.name, st)
        for k in ("zero_count", "distinct_values", "min", "max"):
            if st[k] != row[k]:
                raise SystemExit(f"{sp}: {k} mismatch ({st[k]} vs {row[k]})")
        h = hashlib.sha256(sample).hexdigest()
        if h != row["sample_sha256"] or h in hashes:
            raise SystemExit(f"{sp}: hash mismatch or duplicate sample")
        hashes.add(h)
        total += len(sample)
        print(f"verified {sp.name} zero_fraction={st['zero_fraction']:.4f} max_share={st['max_value_share']:.4f}",
              flush=True)
    if ser["sample_count"] != len(rows):
        raise SystemExit(f"manifest sample_count {ser['sample_count']} != {len(rows)}")
    if ser["total_size_bytes"] != total:
        raise SystemExit(f"manifest total_size_bytes {ser['total_size_bytes']} != {total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    sizes = sorted(r["value_count"] for r in rows)
    if sizes[len(sizes) // 2] < 1000:
        raise SystemExit("median sample below floor")
    print(f"verify ok samples={len(rows)} bytes={total}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check")
    c.add_argument("file")
    c.add_argument("--width", type=int, default=0)
    c.add_argument("--height", type=int, default=0)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "check": cmd_check, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
