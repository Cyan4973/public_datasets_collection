#!/usr/bin/env python3
"""NOAA OCS BlueTopo 4 m (BH*) GeoTIFF tiles -> raw float32 Elevation rasters.

Pure standard library. Each pinned source is a BlueTopo tile GeoTIFF written by
GDAL for the NOAA Office of Coast Survey National Bathymetric Source:
classic little-endian TIFF ("II*\\0"), IFD 0 = full-resolution raster,
3 samples per pixel (Elevation, Uncertainty, Contributor) stored pixel-interleaved
(PlanarConfiguration 1), BitsPerSample 32,32,32, SampleFormat 3,3,3 (IEEE float),
Compression 8 (Deflate / zlib), Predictor 1 (none), 512 x 512 tiles,
ModelPixelScale (33550) 4.0 x 4.0 m, GDAL_NODATA (42113) "nan".  IFD 1.. are
reduced-resolution overviews and are never decoded.

Only sample 0 (band 1, "Elevation", metres, positive up relative to the tile's
vertical datum) is emitted.  The 512 x 512 tile padding is cropped to the true
ImageWidth x ImageLength and the full raster is written row-major as raw
little-endian float32, NaN no-data cells kept in place with their stored bit
pattern.

Subcommands:
  selftest                    synthetic TIFF/Deflate round trips + rejection cases
  candidates KEYS.tsv         stride candidates over the sorted BH* keys (discover.sh)
  select KEYS.tsv PROBEDIR    apply the pinned selection rule -> sources.tsv (discover.sh)
  check-file PATH --etag E    S3 ETag (md5 / 8 MiB multipart md5) + layout + full
                              Deflate decode of one downloaded file (download.sh)
  build                       decode every pinned tile into samples + index
  verify                      independently re-derive every sample, check index/manifest
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import multiprocessing
import os
import random
import re
import struct
import sys
import time
import zlib
from pathlib import Path

DATASET_ID = "noaa_ocs_bluetopo_4m_bathymetry_elevation_f32"
SERIES_ID = "bluetopo_4m_elevation_f32"
BUCKET_URL = "https://noaa-ocs-nationalbathymetry-pds.s3.amazonaws.com"
TILE = 512
NSAMP = 3
PIXEL_SIZE = 4.0
TILE_BYTES = TILE * TILE * NSAMP * 4
MULTIPART_CHUNK = 8 * 1024 * 1024
HEADER_PROBE_BYTES = 32768

# selection rule (documented in manifest/README; applied by `candidates`/`select`)
KEY_RE = re.compile(r"^BlueTopo/(BH[0-9A-Z]{6})/BlueTopo_\1_(\d{8})\.tiff$")
STRIDE = 100
STRIDE_OFFSET = 0
MIN_VALID_PERCENT = 90.0
ALLOWED_LICENSES = {"cc0-1.0"}

# semantic checks on the decoded raster (build and verify)
MIN_VALID_FRACTION = 0.90
VALID_PERCENT_TOLERANCE = 0.02      # GDAL STATISTICS_VALID_PERCENT is rounded to 0.01 %
MAX_DOMINANT_FRACTION = 0.80
MIN_DISTINCT = 100
MIN_RANGE_M = 0.5
ELEV_BOUNDS = (-12000.0, 500.0)

if sys.byteorder != "little" or array.array("I").itemsize != 4 or array.array("f").itemsize != 4:
    raise SystemExit("this script needs a little-endian host with 4-byte array('I'/'f')")


class TiffError(Exception):
    pass


# --------------------------------------------------------------------------
# Classic TIFF parsing
# --------------------------------------------------------------------------
_TYPES = {1: ("B", 1), 2: ("s", 1), 3: ("H", 2), 4: ("I", 4), 5: ("II", 8),
          7: ("B", 1), 11: ("f", 4), 12: ("d", 8), 16: ("Q", 8)}


def parse_ifds(data: bytes, max_ifds: int = 32, header_only: bool = False) -> list[dict]:
    """Return the IFD chain as a list of {tag: value-tuple-or-str}.

    With header_only=True, tag values (and IFDs) lying beyond len(data) are
    reported as None instead of raising (used on the 32 KB header probes).
    """
    if len(data) < 8:
        raise TiffError("file too short")
    if data[:4] == b"II+\x00":
        raise TiffError("BigTIFF not expected for BlueTopo tiles")
    if data[:4] != b"II*\x00":
        raise TiffError(f"not a classic little-endian TIFF (magic {data[:4]!r})")
    off = struct.unpack_from("<I", data, 4)[0]
    ifds = []
    seen = set()
    while off:
        if off in seen or len(ifds) >= max_ifds:
            raise TiffError("IFD loop or too many IFDs")
        seen.add(off)
        if off + 2 > len(data):
            if header_only:
                break
            raise TiffError("IFD offset beyond file")
        n = struct.unpack_from("<H", data, off)[0]
        if off + 2 + 12 * n + 4 > len(data):
            if header_only:
                break
            raise TiffError("IFD truncated")
        tags: dict[int, object] = {}
        for i in range(n):
            tag, typ, cnt = struct.unpack_from("<HHI", data, off + 2 + 12 * i)
            if typ not in _TYPES:
                tags[tag] = None
                continue
            fmt, size = _TYPES[typ]
            nbytes = size * cnt
            if nbytes <= 4:
                pos = off + 2 + 12 * i + 8
            else:
                pos = struct.unpack_from("<I", data, off + 2 + 12 * i + 8)[0]
            if pos + nbytes > len(data):
                if header_only:
                    tags[tag] = None
                    continue
                raise TiffError(f"tag {tag} value beyond file")
            raw = data[pos:pos + nbytes]
            if typ == 2:
                tags[tag] = raw.rstrip(b"\x00").decode("utf-8", "replace")
            elif typ == 5:
                tags[tag] = struct.unpack("<%dI" % (2 * cnt), raw)
            else:
                tags[tag] = struct.unpack("<%d%s" % (cnt, fmt), raw)
        ifds.append(tags)
        off = struct.unpack_from("<I", data, off + 2 + 12 * n)[0]
    if not ifds:
        raise TiffError("no IFD")
    return ifds


def _one(tags: dict, tag: int, default=None):
    v = tags.get(tag, default)
    if v is None:
        if default is None:
            raise TiffError(f"tag {tag} missing")
        return default
    if isinstance(v, tuple):
        if len(v) != 1:
            raise TiffError(f"tag {tag} has {len(v)} values, expected 1")
        return v[0]
    return v


def gdal_stats(tags: dict) -> dict:
    """Band-1 (sample 0) GDAL statistics from the GDAL_METADATA tag (42112)."""
    md = tags.get(42112)
    out = {}
    if not isinstance(md, str):
        return out
    for name, sample, val in re.findall(
            r'<Item name="(STATISTICS_[A-Z_]+)" sample="(\d+)"[^>]*>([^<]*)</Item>', md):
        if sample == "0":
            out[name] = float(val)
    m = re.search(r'<Item name="DESCRIPTION" sample="0"[^>]*>([^<]*)</Item>', md)
    if m:
        out["DESCRIPTION"] = m.group(1)
    m = re.search(r'<Item name="UNITTYPE" sample="0"[^>]*>([^<]*)</Item>', md)
    if m:
        out["UNITTYPE"] = m.group(1)
    return out


def check_layout(ifd0: dict, need_offsets: bool = True) -> dict:
    """Fail loudly unless IFD 0 has the pinned BlueTopo 4 m layout."""
    def req(tag, want):
        got = ifd0.get(tag)
        if got != want:
            raise TiffError(f"tag {tag} = {got!r}, expected {want!r}")
    w = _one(ifd0, 256)
    h = _one(ifd0, 257)
    req(258, (32, 32, 32))
    req(259, (8,))
    req(277, (3,))
    req(284, (1,))
    if ifd0.get(317, (1,)) != (1,):
        raise TiffError(f"Predictor {ifd0.get(317)!r}, expected 1")
    req(339, (3, 3, 3))
    req(322, (TILE,))
    req(323, (TILE,))
    if ifd0.get(254, (0,)) != (0,):
        raise TiffError("IFD 0 is not the full-resolution image")
    scale = ifd0.get(33550)
    if not scale or len(scale) < 2 or scale[0] != PIXEL_SIZE or scale[1] != PIXEL_SIZE:
        raise TiffError(f"ModelPixelScale {scale!r}, expected {PIXEL_SIZE} x {PIXEL_SIZE}")
    nod = ifd0.get(42113)
    if not isinstance(nod, str) or nod.strip().lower() != "nan":
        raise TiffError(f"GDAL_NODATA {nod!r}, expected 'nan'")
    if not (1 <= w <= 20000 and 1 <= h <= 20000):
        raise TiffError(f"implausible size {w} x {h}")
    across = (w + TILE - 1) // TILE
    down = (h + TILE - 1) // TILE
    info = {"width": w, "height": h, "across": across, "down": down}
    offs = ifd0.get(324)
    cnts = ifd0.get(325)
    if need_offsets or offs is not None:
        if offs is None or cnts is None:
            raise TiffError("TileOffsets/TileByteCounts missing")
        if len(offs) != across * down or len(cnts) != across * down:
            raise TiffError(f"{len(offs)} tiles, expected {across * down}")
        if min(cnts) <= 0:
            raise TiffError("sparse (empty) tile present")
        info["offsets"] = offs
        info["counts"] = cnts
    return info


def vertical_crs(ifd0: dict) -> str:
    cit = ifd0.get(34737)
    if isinstance(cit, str):
        return cit.rstrip("|").strip()
    return ""


# --------------------------------------------------------------------------
# Decoding (build path): array('I') keeps the exact float32 bit patterns
# --------------------------------------------------------------------------
def tile_raw(data: bytes, info: dict, idx: int) -> bytes:
    off, cnt = info["offsets"][idx], info["counts"][idx]
    if off + cnt > len(data):
        raise TiffError(f"tile {idx} beyond end of file")
    raw = zlib.decompress(data[off:off + cnt])
    if len(raw) != TILE_BYTES:
        raise TiffError(f"tile {idx}: inflated {len(raw)} bytes, expected {TILE_BYTES}")
    return raw


def decode_elevation(data: bytes, info: dict) -> bytes:
    w, h, across, down = info["width"], info["height"], info["across"], info["down"]
    out = array.array("I")
    for ty in range(down):
        rows = min(TILE, h - ty * TILE)
        band0 = []
        for tx in range(across):
            px = array.array("I")
            px.frombytes(tile_raw(data, info, ty * across + tx))
            band0.append(px[0::NSAMP])
        for r in range(rows):
            for tx in range(across):
                cols = min(TILE, w - tx * TILE)
                out.extend(band0[tx][r * TILE:r * TILE + cols])
    if len(out) != w * h:
        raise TiffError("decoded size mismatch")
    return out.tobytes()


# --------------------------------------------------------------------------
# Independent decoding (verify path): streaming inflate + memoryview striding,
# row-by-row assembly from absolute pixel coordinates
# --------------------------------------------------------------------------
def decode_elevation_ref(data: bytes, info: dict) -> bytearray:
    w, h = info["width"], info["height"]
    out = bytearray(w * h * 4)
    for idx, (off, cnt) in enumerate(zip(info["offsets"], info["counts"])):
        d = zlib.decompressobj()
        raw = d.decompress(memoryview(data)[off:off + cnt]) + d.flush()
        if not d.eof or len(raw) != TILE_BYTES:
            raise TiffError(f"ref: tile {idx} inflate error")
        band0 = memoryview(raw).cast("I")[0::NSAMP].tobytes()
        ty, tx = divmod(idx, info["across"])
        x0, y0 = tx * TILE, ty * TILE
        cols = min(TILE, w - x0)
        for r in range(min(TILE, h - y0)):
            dst = ((y0 + r) * w + x0) * 4
            out[dst:dst + cols * 4] = band0[r * TILE * 4:(r * TILE + cols) * 4]
    return out


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------
def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def raster_stats(raster: bytes, w: int) -> dict:
    vals = array.array("f")
    vals.frombytes(raster)
    n = len(vals)
    valid = [v for v in vals if v == v]
    nv = len(valid)
    if nv == 0:
        return {"value_count": n, "valid_count": 0, "nan_count": n}
    distinct: dict[float, int] = {}
    for v in valid:
        distinct[v] = distinct.get(v, 0) + 1
    dom_v, dom_c = max(distinct.items(), key=lambda kv: kv[1])
    cm = sum(c for v, c in distinct.items() if f32(round(v * 100.0) / 100.0) == v)
    eq = 0
    pairs = 0
    for r in range(len(vals) // w):
        row = vals[r * w:(r + 1) * w]
        for a, b in zip(row, row[1:]):
            if a == a and b == b:
                pairs += 1
                if a == b:
                    eq += 1
    nan_bits = set()
    bits = array.array("I")
    bits.frombytes(raster)
    for v, b in zip(vals, bits):
        if v != v:
            nan_bits.add(b)
            if len(nan_bits) > 4:
                break
    return {
        "value_count": n, "valid_count": nv, "nan_count": n - nv,
        "valid_fraction": nv / n,
        "min": min(distinct), "max": max(distinct),
        "mean": math.fsum(valid) / nv,
        "distinct": len(distinct),
        "dominant_value": dom_v, "dominant_fraction": dom_c / n,
        "cm_rounded_fraction": cm / nv,
        "row_equal_neighbour_fraction": (eq / pairs) if pairs else 0.0,
        "nan_bit_patterns": sorted("0x%08x" % b for b in nan_bits),
    }


def check_semantics(st: dict, name: str, row: dict | None = None) -> None:
    if st["valid_count"] == 0:
        raise TiffError(f"{name}: no valid cells")
    if st["valid_fraction"] < MIN_VALID_FRACTION:
        raise TiffError(f"{name}: valid fraction {st['valid_fraction']:.4f} < {MIN_VALID_FRACTION}")
    if st["dominant_fraction"] >= MAX_DOMINANT_FRACTION:
        raise TiffError(f"{name}: value {st['dominant_value']} fills {st['dominant_fraction']:.3f}")
    if st["distinct"] < MIN_DISTINCT:
        raise TiffError(f"{name}: only {st['distinct']} distinct values")
    if st["max"] - st["min"] < MIN_RANGE_M:
        raise TiffError(f"{name}: range {st['min']}..{st['max']} too small")
    if st["min"] < ELEV_BOUNDS[0] or st["max"] > ELEV_BOUNDS[1]:
        raise TiffError(f"{name}: elevation {st['min']}..{st['max']} outside plausible bounds")
    if row is not None:
        vp = float(row["valid_percent"]) / 100.0
        if abs(st["valid_fraction"] - vp) > VALID_PERCENT_TOLERANCE:
            raise TiffError(f"{name}: valid fraction {st['valid_fraction']:.4f} vs GDAL "
                            f"STATISTICS_VALID_PERCENT {row['valid_percent']}")
        # GDAL band statistics were computed by the producer on the same float32
        # band; they must agree with our decoded extrema (float32 round trip).
        for key, stat in (("min", "stat_min"), ("max", "stat_max")):
            if row.get(stat) not in (None, "") and f32(float(row[stat])) != st[key]:
                raise TiffError(f"{name}: decoded {key} {st[key]!r} != GDAL STATISTICS "
                                f"{row[stat]}")


# --------------------------------------------------------------------------
# Sources / S3 ETag
# --------------------------------------------------------------------------
SOURCE_COLS = ["tile_id", "sorted_index", "key", "size_bytes", "etag", "last_modified",
               "width", "height", "valid_percent", "stat_min", "stat_max", "vertical_crs",
               "contributors", "url"]


def read_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    if head != SOURCE_COLS:
        raise TiffError(f"sources.tsv header {head}")
    rows = []
    for l in lines[1:]:
        if not l:
            continue
        r = dict(zip(head, l.split("\t")))
        r["size_bytes"] = int(r["size_bytes"])
        r["width"] = int(r["width"])
        r["height"] = int(r["height"])
        r["filename"] = r["key"].rsplit("/", 1)[1]
        rows.append(r)
    return rows


def s3_etag(path: Path) -> str:
    """Plain md5 for single-part objects, md5-of-part-md5s-N for 8 MiB multipart."""
    size = path.stat().st_size
    parts = []
    whole = hashlib.md5()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(MULTIPART_CHUNK)
            if not chunk:
                break
            whole.update(chunk)
            parts.append(hashlib.md5(chunk).digest())
    return whole.hexdigest(), hashlib.md5(b"".join(parts)).hexdigest() + f"-{len(parts)}", size


def etag_matches(path: Path, etag: str) -> bool:
    plain, multi, _ = s3_etag(path)
    return etag == (multi if "-" in etag else plain)


def manifest_series(recipe_dir: Path) -> dict:
    import tomllib
    man = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    for s in man["series"]:
        if s["id"] == SERIES_ID:
            return s
    raise TiffError("series missing from manifest")


def load_plan(download_dir: Path) -> dict:
    plan = download_dir / "download_plan.tsv"
    if not plan.is_file():
        raise TiffError(f"{plan} missing: run download.sh first")
    lines = plan.read_text().splitlines()
    head = lines[0].split("\t")
    return {r["tile_id"]: r for r in (dict(zip(head, l.split("\t"))) for l in lines[1:] if l)}


def load_source(row: dict, download_dir: Path, plan: dict) -> bytes:
    path = download_dir / "tiles" / row["filename"]
    data = path.read_bytes()
    if len(data) != row["size_bytes"]:
        raise TiffError(f"{row['filename']}: size {len(data)} != pinned {row['size_bytes']}")
    want = plan.get(row["tile_id"], {}).get("sha256")
    if hashlib.sha256(data).hexdigest() != want:
        raise TiffError(f"{row['filename']}: sha256 differs from download_plan.tsv")
    return data


def open_tile(data: bytes, row: dict | None = None) -> tuple[dict, dict]:
    ifds = parse_ifds(data)
    info = check_layout(ifds[0])
    if row is not None and (info["width"], info["height"]) != (row["width"], row["height"]):
        raise TiffError(f"{row['tile_id']}: size {info['width']}x{info['height']} != pinned")
    return ifds[0], info


# --------------------------------------------------------------------------
# Workers
# --------------------------------------------------------------------------
def _sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['tile_id']}.bin"


def _build_one(args: tuple) -> dict:
    row, download_dir, out_dir = args
    t0 = time.time()
    data = load_source(row, Path(download_dir), load_plan(Path(download_dir)))
    _ifd0, info = open_tile(data, row)
    raster = decode_elevation(data, info)
    st = raster_stats(raster, info["width"])
    check_semantics(st, row["filename"], row)
    dst = Path(out_dir) / f"{row['tile_id']}.bin"
    tmp = dst.with_suffix(".bin.tmp")
    with open(tmp, "wb") as f:
        f.write(raster)
    os.replace(tmp, dst)
    return {"row": row, "stats": st, "sha256": hashlib.sha256(raster).hexdigest(),
            "seconds": round(time.time() - t0, 1)}


def _verify_one(args: tuple) -> dict:
    row, download_dir, sample_path = args
    t0 = time.time()
    data = load_source(row, Path(download_dir), load_plan(Path(download_dir)))
    _ifd0, info = open_tile(data, row)
    sample = Path(sample_path).read_bytes()
    w, h = info["width"], info["height"]
    if len(sample) != w * h * 4:
        raise TiffError(f"{sample_path}: {len(sample)} bytes, expected {w * h * 4}")
    ref = decode_elevation_ref(data, info)
    if ref != sample:
        raise TiffError(f"{sample_path}: independently re-derived raster differs from sample")
    # spot-check a few pixels straight from struct-unpacked interleaved triples
    rnd = random.Random(row["tile_id"])
    for _ in range(64):
        x, y = rnd.randrange(w), rnd.randrange(h)
        idx = (y // TILE) * info["across"] + x // TILE
        raw = zlib.decompress(data[info["offsets"][idx]:info["offsets"][idx] + info["counts"][idx]])
        p = ((y % TILE) * TILE + x % TILE) * 12
        e, _u, _c = struct.unpack_from("<III", raw, p)
        if struct.unpack_from("<I", sample, (y * w + x) * 4)[0] != e:
            raise TiffError(f"{sample_path}: pixel ({x},{y}) mismatch")
    st = raster_stats(sample, w)
    check_semantics(st, row["filename"], row)
    return {"tile_id": row["tile_id"], "stats": st, "sha256": hashlib.sha256(sample).hexdigest(),
            "seconds": round(time.time() - t0, 1)}


def _paths(args):
    root = Path(args.data_dir)
    return (root / "downloads" / DATASET_ID, root / "samples" / DATASET_ID / SERIES_ID,
            root / "index" / DATASET_ID, root / "filtered" / DATASET_ID, root)


def _workers(n: int) -> int:
    return max(1, min(n, os.cpu_count() or 1, int(os.environ.get("BLUETOPO_WORKERS", "8"))))


def _summary(results: list[dict]) -> dict:
    tot_v = sum(r["stats"]["valid_count"] for r in results)
    agg = {}
    for k in ("cm_rounded_fraction", "row_equal_neighbour_fraction"):
        agg[k + "_weighted"] = sum(r["stats"][k] * r["stats"]["valid_count"] for r in results) / tot_v
        vals = sorted(r["stats"][k] for r in results)
        agg[k + "_per_tile_min_median_max"] = [vals[0], vals[len(vals) // 2], vals[-1]]
    dvf = sorted(r["stats"]["distinct"] / r["stats"]["valid_count"] for r in results)
    agg["distinct_per_valid_per_tile_min_median_max"] = [dvf[0], dvf[len(dvf) // 2], dvf[-1]]
    agg["valid_cells_total"] = tot_v
    agg["nan_cells_total"] = sum(r["stats"]["nan_count"] for r in results)
    return agg


def cmd_build(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, filtered_dir, _root = _paths(args)
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    load_plan(download_dir)
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    expected = {f"{r['tile_id']}.bin" for r in rows}
    for p in out_dir.iterdir():
        if p.name not in expected:
            print(f"removing stale output {p.name}")
            p.unlink()
    jobs = [(r, str(download_dir), str(out_dir)) for r in rows]
    with multiprocessing.Pool(_workers(len(jobs))) as pool:
        results = pool.map(_build_one, jobs, chunksize=1)
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise TiffError("duplicate rasters")
    index_rows = []
    total = 0
    for res in results:
        row, st = res["row"], res["stats"]
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": _sample_rel(row),
            "numeric_kind": "float", "bit_width": 32, "endianness": "little",
            "float_format": "ieee754", "element_size_bytes": 4,
            "sample_size_bytes": st["value_count"] * 4, "value_count": st["value_count"],
            "shape": [row["height"], row["width"]],
            "tile_id": row["tile_id"], "source_key": row["key"], "source_url": row["url"],
            "source_etag": row["etag"], "vertical_crs": row["vertical_crs"],
            "min": st["min"], "max": st["max"], "missing_value": "NaN",
            "nan_count": st["nan_count"], "valid_count": st["valid_count"],
            "distinct_values": st["distinct"],
            "cm_rounded_fraction": round(st["cm_rounded_fraction"], 6),
            "row_equal_neighbour_fraction": round(st["row_equal_neighbour_fraction"], 6),
            "sha256": res["sha256"],
        })
        total += st["value_count"] * 4
        print(f"built {row['tile_id']}: {row['width']}x{row['height']} valid={st['valid_fraction']:.4f} "
              f"range={st['min']:.2f}..{st['max']:.2f} distinct={st['distinct']} "
              f"cm={st['cm_rounded_fraction']:.4f} eqnb={st['row_equal_neighbour_fraction']:.3f} "
              f"dom={st['dominant_fraction']:.3f} nan_bits={st['nan_bit_patterns']} t={res['seconds']}s")
    with open(index_dir / "samples.jsonl", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = _summary(results)
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(
        {"summary": summary, "tiles": {r["row"]["tile_id"]: r["stats"] for r in results}},
        indent=2, sort_keys=True))
    print("summary " + json.dumps(summary, sort_keys=True))
    print(f"samples={len(index_rows)} total_bytes={total} manifest sample_count="
          f"{series['sample_count']} total_size_bytes={series['total_size_bytes']}")
    if len(index_rows) != series["sample_count"] or total != series["total_size_bytes"]:
        raise TiffError("realized output does not match manifest sample_count/total_size_bytes")
    if total > 1_000_000_000:
        raise TiffError("primary output exceeds 1e9 bytes")
    return 0


def cmd_verify(args) -> int:
    recipe_dir = Path(args.recipe_dir)
    download_dir, out_dir, index_dir, _f, root = _paths(args)
    rows = read_sources(recipe_dir)
    series = manifest_series(recipe_dir)
    for key, want in (("numeric_kind", "float"), ("bit_width", 32), ("endianness", "little"),
                      ("role", "primary"), ("representation_class", "native_numeric")):
        if series.get(key) != want:
            raise TiffError(f"manifest series {key} = {series.get(key)!r}, expected {want!r}")
    idx_rows = [json.loads(l) for l in (index_dir / "samples.jsonl").read_text().splitlines() if l]
    if len(idx_rows) != len(rows):
        raise TiffError(f"index has {len(idx_rows)} rows, expected {len(rows)}")
    by_tile = {r["tile_id"]: r for r in idx_rows}
    jobs = []
    for row in rows:
        ir = by_tile.get(row["tile_id"])
        if ir is None:
            raise TiffError(f"index lacks {row['tile_id']}")
        n = row["width"] * row["height"]
        checks = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": _sample_rel(row),
                  "numeric_kind": "float", "bit_width": 32, "endianness": "little",
                  "element_size_bytes": 4, "value_count": n, "sample_size_bytes": 4 * n}
        for k, v in checks.items():
            if ir.get(k) != v:
                raise TiffError(f"index {row['tile_id']}: {k}={ir.get(k)!r}, expected {v!r}")
        p = root / _sample_rel(row)
        if not p.is_file() or p.stat().st_size != 4 * n:
            raise TiffError(f"{p}: missing or wrong size")
        jobs.append((row, str(download_dir), str(p)))
    extra = {p.name for p in out_dir.iterdir()} - {Path(j[2]).name for j in jobs}
    if extra:
        raise TiffError(f"unexpected files in sample dir: {sorted(extra)}")
    with multiprocessing.Pool(_workers(len(jobs))) as pool:
        results = pool.map(_verify_one, jobs, chunksize=1)
    shas = [r["sha256"] for r in results]
    if len(set(shas)) != len(shas):
        raise TiffError("duplicate rasters")
    total = 0
    for res in results:
        ir, st = by_tile[res["tile_id"]], res["stats"]
        if ir["sha256"] != res["sha256"]:
            raise TiffError(f"{res['tile_id']}: index sha256 mismatch")
        if (ir["min"], ir["max"], ir["nan_count"], ir["distinct_values"]) != \
                (st["min"], st["max"], st["nan_count"], st["distinct"]):
            raise TiffError(f"{res['tile_id']}: index statistics mismatch")
        total += st["value_count"] * 4
        print(f"verified {res['tile_id']}: valid={st['valid_fraction']:.4f} distinct={st['distinct']} "
              f"range={st['min']:.2f}..{st['max']:.2f} t={res['seconds']}s")
    if len(results) != series["sample_count"] or total != series["total_size_bytes"]:
        raise TiffError(f"realized {len(results)} samples / {total} bytes != manifest "
                        f"{series['sample_count']} / {series['total_size_bytes']}")
    if total > 1_000_000_000:
        raise TiffError("primary output exceeds 1e9 bytes")
    print("summary " + json.dumps(_summary(results), sort_keys=True))
    print(f"verify ok samples={len(results)} total_bytes={total}")
    return 0


def cmd_check_file(args) -> int:
    path = Path(args.path)
    if args.etag and not etag_matches(path, args.etag):
        raise TiffError(f"{path.name}: content differs from pinned S3 ETag {args.etag}")
    data = path.read_bytes()
    ifd0, info = open_tile(data)
    if args.width and (info["width"], info["height"]) != (args.width, args.height):
        raise TiffError(f"{path.name}: size {info['width']}x{info['height']} != pinned")
    for idx in range(len(info["offsets"])):   # full inflate: zlib adler32 per tile
        tile_raw(data, info, idx)
    print(json.dumps({"width": info["width"], "height": info["height"],
                      "tiles": len(info["offsets"]), "vertical_crs": vertical_crs(ifd0)}))
    return 0


# --------------------------------------------------------------------------
# Discovery helpers
# --------------------------------------------------------------------------
def _bh_keys(listing: Path) -> list[list[str]]:
    """BH* tile keys, one per tile id (the latest _YYYYMMDD issue when a stale
    older issue is still listed; one such tile, BH4ZZ5G4, on 2026-12-16)."""
    latest: dict[str, list[str]] = {}
    for l in listing.read_text().splitlines():
        f = l.split("\t")
        m = KEY_RE.match(f[0]) if len(f) == 4 else None
        if m:
            tid, date = m.group(1), m.group(2)
            if tid not in latest or KEY_RE.match(latest[tid][0]).group(2) < date:
                if tid in latest:
                    print(f"note: {tid}: dropping superseded issue {latest[tid][0]}", file=sys.stderr)
                latest[tid] = f
            else:
                print(f"note: {tid}: dropping superseded issue {f[0]}", file=sys.stderr)
    rows = sorted(latest.values(), key=lambda r: r[0].encode())
    return rows


def cmd_candidates(args) -> int:
    rows = _bh_keys(Path(args.listing))
    for i in range(STRIDE_OFFSET, len(rows), STRIDE):
        print(f"{i}\t{rows[i][0]}")
    print(f"{len(rows)} BH* keys", file=sys.stderr)
    return 0


def cmd_select(args) -> int:
    rows = _bh_keys(Path(args.listing))
    probe = Path(args.probe_dir)
    print("\t".join(SOURCE_COLS))
    kept = 0
    for i in range(STRIDE_OFFSET, len(rows), STRIDE):
        key, size, etag, lm = rows[i]
        tile_id = KEY_RE.match(key).group(1)
        why = None
        hdr = probe / f"{tile_id}.hdr"
        aux = probe / f"{tile_id}.aux.xml"
        try:
            ifd0 = parse_ifds(hdr.read_bytes(), header_only=True)[0]
            info = check_layout(ifd0)
            st = gdal_stats(ifd0)
            if st.get("DESCRIPTION") != "Elevation" or st.get("UNITTYPE") != "m":
                why = f"band 1 description/unit {st.get('DESCRIPTION')}/{st.get('UNITTYPE')}"
            elif "STATISTICS_VALID_PERCENT" not in st:
                why = "no STATISTICS_VALID_PERCENT"
            elif st["STATISTICS_VALID_PERCENT"] < MIN_VALID_PERCENT:
                why = f"valid {st['STATISTICS_VALID_PERCENT']}% < {MIN_VALID_PERCENT}%"
        except (TiffError, OSError, struct.error) as e:
            why = f"header: {e}"
        lic = set()
        ncontrib = 0
        if why is None:
            try:
                x = aux.read_text()
                names = re.findall(r"<FieldDefn index=\"(\d+)\">\s*<Name>([^<]*)</Name>", x)
                col = {n: int(i2) for i2, n in names}
                for r in re.findall(r"<Row index=\"\d+\">(.*?)</Row>", x, re.S):
                    fields = re.findall(r"<F>(.*?)</F>", r, re.S)
                    lic.add(fields[col["license_name"]].strip().lower())
                    ncontrib += 1
                if not lic or not lic <= ALLOWED_LICENSES:
                    why = f"contributor licenses {sorted(lic)}"
            except (OSError, KeyError, IndexError) as e:
                why = f"aux.xml: {e}"
        if why is not None:
            print(f"skip {i} {tile_id}: {why}", file=sys.stderr)
            continue
        kept += 1
        print("\t".join(str(v) for v in (
            tile_id, i, key, size, etag, lm, info["width"], info["height"],
            st["STATISTICS_VALID_PERCENT"], st.get("STATISTICS_MINIMUM", ""),
            st.get("STATISTICS_MAXIMUM", ""), vertical_crs(ifd0), ncontrib,
            f"{BUCKET_URL}/{key}")))
    print(f"kept {kept} of {len(range(STRIDE_OFFSET, len(rows), STRIDE))} stride candidates "
          f"({len(rows)} BH* keys)", file=sys.stderr)
    return 0


# --------------------------------------------------------------------------
# Self-test: synthetic BlueTopo-style TIFFs
# --------------------------------------------------------------------------
def synthetic_tiff(width: int, height: int, seed: int, *, predictor=1, compression=8,
                   planar=1, pixel=PIXEL_SIZE, sampleformat=3, nodata="nan",
                   bigtiff=False) -> tuple[bytes, bytes]:
    """Return (tiff_bytes, expected_elevation_raster_bytes)."""
    rnd = random.Random(seed)
    across, down = (width + TILE - 1) // TILE, (height + TILE - 1) // TILE
    nan_bits = 0x7FC00000
    elev = array.array("I", [0]) * (width * height)
    for i in range(width * height):
        if rnd.random() < 0.05:
            elev[i] = nan_bits
        else:
            elev[i] = struct.unpack("<I", struct.pack("<f", round(rnd.uniform(-80, 2), 2)))[0]
    tiles = []
    for ty in range(down):
        for tx in range(across):
            buf = array.array("I", [nan_bits]) * (TILE * TILE * NSAMP)
            for r in range(TILE):
                y = ty * TILE + r
                for c in range(TILE):
                    x = tx * TILE + c
                    p = (r * TILE + c) * NSAMP
                    if y < height and x < width:
                        buf[p] = elev[y * width + x]
                        buf[p + 1] = struct.unpack("<I", struct.pack("<f", 0.5))[0]
                        buf[p + 2] = struct.unpack("<I", struct.pack("<f", 1234.0))[0]
                    else:   # padding with recognisable junk that must be cropped
                        buf[p] = 0x3F800000
            tiles.append(zlib.compress(buf.tobytes(), 6))
    nt = len(tiles)
    md = ('<GDALMetadata>\n  <Item name="STATISTICS_VALID_PERCENT" sample="0">95</Item>\n'
          '  <Item name="UNITTYPE" sample="0" role="unittype">m</Item>\n'
          '  <Item name="DESCRIPTION" sample="0" role="description">Elevation</Item>\n'
          '</GDALMetadata>').encode() + b"\0"
    entries_spec = [
        (256, 3, [width]), (257, 3, [height]), (258, 3, [32, 32, 32]), (259, 3, [compression]),
        (262, 3, [1]), (277, 3, [3]), (284, 3, [planar]), (317, 3, [predictor]),
        (322, 3, [TILE]), (323, 3, [TILE]), (324, 4, None), (325, 4, [len(t) for t in tiles]),
        (338, 3, [0, 0]), (339, 3, [sampleformat] * 3), (33550, 12, [pixel, pixel, 0.0]),
        (34737, 2, b"NAD83 / UTM zone 18N + MLLW depth|\0"), (42112, 2, md),
        (42113, 2, nodata.encode() + b"\0"),
    ]
    n_entries = len(entries_spec)
    ifd0_off = 8
    ifd0_size = 2 + 12 * n_entries + 4
    # overview IFD (never decoded) right after IFD 0
    ov_off = ifd0_off + ifd0_size
    ov_entries = [(254, 4, [1]), (256, 3, [8]), (257, 3, [8])]
    ov_size = 2 + 12 * len(ov_entries) + 4
    extra_off = ov_off + ov_size
    extra = bytearray()
    fmt = {3: "H", 4: "I", 12: "d"}

    def pack_vals(typ, vals):
        if typ == 2:
            return bytes(vals)
        return struct.pack("<%d%s" % (len(vals), fmt[typ]), *vals)
    # place tile data after all tag values; compute tile offsets in two passes
    for pass_ in (0, 1):
        extra = bytearray()
        values = {}
        for tag, typ, vals in entries_spec:
            if vals is None:
                vals = tile_offsets if pass_ else [0] * nt
            raw = pack_vals(typ, vals)
            values[tag] = (typ, len(vals), raw)
            if len(raw) > 4:
                extra += raw
                if len(extra) % 2:
                    extra += b"\0"
        data_start = extra_off + len(extra)
        tile_offsets = []
        pos = data_start
        for t in tiles:
            tile_offsets.append(pos)
            pos += len(t)
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd0_off))
    ifd = bytearray(struct.pack("<H", n_entries))
    cursor = extra_off
    for tag, typ, _ in entries_spec:
        t, cnt, raw = values[tag]
        if len(raw) <= 4:
            ifd += struct.pack("<HHI", tag, typ, cnt) + raw.ljust(4, b"\0")
        else:
            ifd += struct.pack("<HHII", tag, typ, cnt, cursor)
            cursor += len(raw) + (len(raw) % 2)
    ifd += struct.pack("<I", ov_off)
    out += ifd
    ov = bytearray(struct.pack("<H", len(ov_entries)))
    for tag, typ, vals in ov_entries:
        ov += struct.pack("<HHI", tag, typ, 1) + pack_vals(typ, vals).ljust(4, b"\0")
    ov += struct.pack("<I", 0)
    out += ov
    assert len(out) == extra_off
    out += extra
    for t in tiles:
        out += t
    if bigtiff:
        out[2:4] = b"+\x00"
    return bytes(out), elev.tobytes()


def cmd_selftest(_args) -> int:
    t0 = time.time()
    for (w, h, seed) in ((700, 530, 1), (512, 512, 2), (37, 1030, 3)):
        tif, want = synthetic_tiff(w, h, seed)
        ifds = parse_ifds(tif)
        if len(ifds) != 2:
            raise TiffError("selftest: overview IFD not chained")
        info = check_layout(ifds[0])
        got = decode_elevation(tif, info)
        ref = decode_elevation_ref(tif, info)
        if got != want or bytes(ref) != want:
            raise TiffError(f"selftest: decode mismatch {w}x{h}")
        st = raster_stats(got, w)
        if not (0.9 < st["valid_fraction"] < 0.99) or st["cm_rounded_fraction"] != 1.0:
            raise TiffError(f"selftest: stats wrong {st}")
        if "0x7fc00000" not in st["nan_bit_patterns"]:
            raise TiffError("selftest: NaN bit pattern lost")
        if vertical_crs(ifds[0]) != "NAD83 / UTM zone 18N + MLLW depth":
            raise TiffError("selftest: citation parse")
        g = gdal_stats(ifds[0])
        if g.get("STATISTICS_VALID_PERCENT") != 95.0 or g.get("DESCRIPTION") != "Elevation":
            raise TiffError("selftest: GDAL metadata parse")
        # header-only parsing of a truncated prefix keeps IFD 0 intact
        hdr = parse_ifds(tif[:4096], header_only=True)[0]
        if check_layout(hdr)["width"] != w:
            raise TiffError("selftest: header-only parse")
    bad_cases = {
        "predictor2": dict(predictor=2), "lzw": dict(compression=5), "planar2": dict(planar=2),
        "8m": dict(pixel=8.0), "int": dict(sampleformat=1), "nodata": dict(nodata="1000000"),
        "bigtiff": dict(bigtiff=True),
    }
    for name, kw in bad_cases.items():
        tif, _ = synthetic_tiff(40, 30, 9, **kw)
        try:
            check_layout(parse_ifds(tif)[0])
        except TiffError:
            continue
        raise TiffError(f"selftest: {name} variant not rejected")
    # corrupt deflate stream must fail
    tif, _ = synthetic_tiff(40, 30, 10)
    info = check_layout(parse_ifds(tif)[0])
    bad = bytearray(tif)
    p = info["offsets"][0] + info["counts"][0] // 2
    bad[p] ^= 0xFF
    for fn in (decode_elevation, decode_elevation_ref):
        try:
            fn(bytes(bad), info)
        except (TiffError, zlib.error):
            continue
        raise TiffError("selftest: corrupt deflate not detected")
    # multipart ETag arithmetic
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        fp = Path(td) / "x.bin"
        blob = random.Random(5).randbytes(MULTIPART_CHUNK + 1000)
        fp.write_bytes(blob)
        want = hashlib.md5(hashlib.md5(blob[:MULTIPART_CHUNK]).digest()
                           + hashlib.md5(blob[MULTIPART_CHUNK:]).digest()).hexdigest() + "-2"
        if not etag_matches(fp, want) or not etag_matches(fp, hashlib.md5(blob).hexdigest()):
            raise TiffError("selftest: ETag arithmetic")
    print(f"selftest ok ({time.time() - t0:.1f}s)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("candidates")
    p.add_argument("listing")
    p = sub.add_parser("select")
    p.add_argument("listing")
    p.add_argument("probe_dir")
    p = sub.add_parser("check-file")
    p.add_argument("path")
    p.add_argument("--etag", default="")
    p.add_argument("--width", type=int, default=0)
    p.add_argument("--height", type=int, default=0)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    fn = {"selftest": cmd_selftest, "candidates": cmd_candidates, "select": cmd_select,
          "check-file": cmd_check_file, "build": cmd_build, "verify": cmd_verify}[args.cmd]
    try:
        return fn(args)
    except (TiffError, zlib.error) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
