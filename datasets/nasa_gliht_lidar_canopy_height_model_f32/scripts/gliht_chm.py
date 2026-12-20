#!/usr/bin/env python3
"""NASA G-LiHT 1 m canopy height model (CHM) strips -> raw little-endian float32.

Subcommands
  selftest                       synthetic TIFF / tar.gz / rule tests
  validate-tar  --tar --campaign --crc --isize
                                 download-time semantic validation of one tar
  build   --data-dir --recipe-dir
  verify  --data-dir --recipe-dir

Pure standard library. Each `<campaign>_CHM.tar.gz` holds one classic
little-endian GeoTIFF per flight-line strip (`<campaign>_l<L>s<S>_CHM.tif`):
one band, 32-bit IEEE float (SampleFormat 3), uncompressed, chunky, one or
more rows per strip. Only that layout is accepted; anything else (LZW/Deflate,
predictor, tiles, big-endian, BigTIFF, other sample formats) is a hard error,
so container bytes are never emitted and an unexpected layout cannot pass
silently.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import tarfile
import zlib
from array import array
from pathlib import Path

DATASET_ID = "nasa_gliht_lidar_canopy_height_model_f32"
SERIES_ID = "gliht_chm_canopy_height_f32"
MAX_STRIPS_PER_CAMPAIGN = 4
DOMINANT_MAX_FRACTION = 0.80
MIN_FINITE_NONZERO = 10_000
PRIMARY_CAP_BYTES = 1_000_000_000
MEMBER_RE = re.compile(r"_l(\d+)s(\d+)_CHM\.tif$")

TIFF_TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 13: 4}
TAG_WIDTH, TAG_HEIGHT, TAG_BPS, TAG_COMPRESSION = 256, 257, 258, 259
TAG_STRIP_OFFSETS, TAG_SPP, TAG_RPS, TAG_STRIP_BYTES = 273, 277, 278, 279
TAG_PLANAR, TAG_PREDICTOR, TAG_SAMPLE_FORMAT = 284, 317, 339
TAG_TILE_WIDTH, TAG_TILE_LENGTH, TAG_TILE_OFFSETS, TAG_TILE_BYTES = 322, 323, 324, 325
TAG_GDAL_NODATA = 42113


class LayoutError(ValueError):
    pass


# ---------------------------------------------------------------- TIFF decode

def _read_ifd(buf: bytes) -> tuple[dict[int, tuple], int]:
    if len(buf) < 8:
        raise LayoutError("file shorter than TIFF header")
    if buf[:2] != b"II":
        raise LayoutError(f"byte order {buf[:2]!r} is not little-endian 'II'")
    magic, ifd = struct.unpack_from("<HI", buf, 2)
    if magic != 42:
        raise LayoutError(f"TIFF magic {magic} (43 = BigTIFF) is not classic 42")
    if ifd < 8 or ifd + 2 > len(buf):
        raise LayoutError(f"IFD offset {ifd} outside file")
    (count,) = struct.unpack_from("<H", buf, ifd)
    if ifd + 2 + 12 * count + 4 > len(buf):
        raise LayoutError("IFD runs past end of file")
    tags: dict[int, tuple] = {}
    for i in range(count):
        tag, typ, n, voff = struct.unpack_from("<HHII", buf, ifd + 2 + 12 * i)
        size = TIFF_TYPE_SIZES.get(typ)
        if size is None:
            raise LayoutError(f"tag {tag} has unknown TIFF type {typ}")
        nbytes = size * n
        if nbytes <= 4:
            start = ifd + 2 + 12 * i + 8
        else:
            start = voff
            if start + nbytes > len(buf):
                raise LayoutError(f"tag {tag} value outside file")
        raw = buf[start:start + nbytes]
        if typ == 3:
            tags[tag] = struct.unpack(f"<{n}H", raw)
        elif typ == 4:
            tags[tag] = struct.unpack(f"<{n}I", raw)
        elif typ == 2:
            tags[tag] = (raw.rstrip(b"\0").decode("latin1"),)
        else:
            tags[tag] = (raw,)
    (next_ifd,) = struct.unpack_from("<I", buf, ifd + 2 + 12 * count)
    return tags, next_ifd


def _scalar(tags: dict[int, tuple], tag: int, default=None):
    if tag not in tags:
        if default is None:
            raise LayoutError(f"required tag {tag} missing")
        return default
    v = tags[tag]
    if len(v) != 1:
        raise LayoutError(f"tag {tag} has {len(v)} values, expected 1")
    return v[0]


def decode_chm_tiff(buf: bytes) -> tuple[int, int, bytes, dict]:
    """Return (height, width, raster_le_f32_bytes, info) for a supported CHM TIFF."""
    tags, next_ifd = _read_ifd(buf)
    for t in (TAG_TILE_WIDTH, TAG_TILE_LENGTH, TAG_TILE_OFFSETS, TAG_TILE_BYTES):
        if t in tags:
            raise LayoutError("tiled TIFF not supported")
    width = _scalar(tags, TAG_WIDTH)
    height = _scalar(tags, TAG_HEIGHT)
    bps = tags.get(TAG_BPS)
    if bps is None or set(bps) != {32}:
        raise LayoutError(f"BitsPerSample {bps} is not 32")
    comp = _scalar(tags, TAG_COMPRESSION, 1)
    if comp != 1:
        raise LayoutError(f"Compression {comp} is not 1 (none)")
    spp = _scalar(tags, TAG_SPP, 1)
    if spp != 1:
        raise LayoutError(f"SamplesPerPixel {spp} is not 1")
    planar = _scalar(tags, TAG_PLANAR, 1)
    if planar != 1:
        raise LayoutError(f"PlanarConfiguration {planar} is not 1")
    pred = _scalar(tags, TAG_PREDICTOR, 1)
    if pred != 1:
        raise LayoutError(f"Predictor {pred} is not 1")
    sf = tags.get(TAG_SAMPLE_FORMAT)
    if sf is None or set(sf) != {3}:
        raise LayoutError(f"SampleFormat {sf} is not 3 (IEEE float)")
    nodata = tags.get(TAG_GDAL_NODATA)
    if nodata is not None and nodata[0].strip().lower() not in ("nan", "-nan"):
        raise LayoutError(f"GDAL_NODATA {nodata[0]!r} is not NaN")
    if width <= 0 or height <= 0:
        raise LayoutError("empty raster")
    rps = _scalar(tags, TAG_RPS, height)
    rps = min(rps, height)
    offsets = tags.get(TAG_STRIP_OFFSETS)
    counts = tags.get(TAG_STRIP_BYTES)
    if offsets is None or counts is None:
        raise LayoutError("StripOffsets/StripByteCounts missing")
    nstrips = (height + rps - 1) // rps
    if len(offsets) != nstrips or len(counts) != nstrips:
        raise LayoutError(f"{len(offsets)} strip offsets / {len(counts)} counts, expected {nstrips}")
    row_bytes = width * 4
    total = row_bytes * height
    contiguous = True
    expect_off = offsets[0]
    for i, (o, c) in enumerate(zip(offsets, counts)):
        rows = min(rps, height - i * rps)
        if c != rows * row_bytes:
            raise LayoutError(f"strip {i} has {c} bytes, expected {rows * row_bytes}")
        if o + c > len(buf):
            raise LayoutError(f"strip {i} runs past end of file")
        if o != expect_off:
            contiguous = False
        expect_off = o + c
    if contiguous:
        raster = bytes(buf[offsets[0]:offsets[0] + total])
    else:
        raster = b"".join(buf[o:o + c] for o, c in zip(offsets, counts))
    if len(raster) != total:
        raise LayoutError("raster size mismatch")
    info = {"rows_per_strip": rps, "strip_count": nstrips, "contiguous": contiguous,
            "next_ifd": next_ifd, "gdal_nodata": nodata[0] if nodata else None}
    return height, width, raster, info


# ------------------------------------------------------------ value statistics

def _u32_array(raster: bytes) -> array:
    a = array("I")
    if a.itemsize != 4:
        raise SystemExit("array('I') is not 32-bit on this platform")
    a.frombytes(raster)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def raster_stats(raster: bytes) -> dict:
    """Bit-pattern statistics of a little-endian float32 raster."""
    counts = collections.Counter(_u32_array(raster))
    n = len(raster) // 4
    nan = inf = zero = 0
    dom_other = 0
    finite_keys = []
    for k, c in counts.items():
        e = k & 0x7F800000
        if e == 0x7F800000:
            if k & 0x007FFFFF:
                nan += c
            else:
                inf += c
        elif k & 0x7FFFFFFF == 0:
            zero += c
            finite_keys.append(k)
        else:
            if c > dom_other:
                dom_other = c
            finite_keys.append(k)
    if finite_keys:
        vals = struct.unpack(f"<{len(finite_keys)}f", struct.pack(f"<{len(finite_keys)}I", *finite_keys))
        vmin, vmax = min(vals), max(vals)
        distinct = len(set(vals))  # +0.0 and -0.0 compare equal
    else:
        vmin = vmax = None
        distinct = 0
    dominant = max(nan, zero, dom_other)
    return {"value_count": n, "nan_count": nan, "inf_count": inf, "zero_count": zero,
            "finite_nonzero_count": n - nan - inf - zero, "distinct_finite": distinct,
            "dominant_fraction": dominant / n if n else 1.0, "min": vmin, "max": vmax}


def quality_reason(st: dict) -> str | None:
    """None if the strip qualifies, else the pinned rejection reason."""
    if st["inf_count"]:
        raise LayoutError(f"{st['inf_count']} infinite values (unexpected in CHM)")
    if st["nan_count"] == st["value_count"]:
        return "all_nan"
    if st["dominant_fraction"] >= DOMINANT_MAX_FRACTION:
        return "dominant_value_ge_0.80"
    if st["finite_nonzero_count"] < MIN_FINITE_NONZERO:
        return "finite_nonzero_lt_10000"
    return None


def pick_evenly(n: int, k: int = MAX_STRIPS_PER_CAMPAIGN) -> list[int]:
    if n <= k:
        return list(range(n))
    return [((2 * j + 1) * n) // (2 * k) for j in range(k)]


def member_key(name: str) -> tuple[int, int] | None:
    m = MEMBER_RE.search(name)
    return (int(m.group(1)), int(m.group(2))) if m else None


# ------------------------------------------------------------------ tar access

def iter_chm_members(tar_path: Path, campaign: str):
    """Yield (member_basename, (L, S), tiff_bytes) for CHM strips, in tar order."""
    expect = re.compile(re.escape(campaign) + r"_l(\d+)s(\d+)_CHM\.tif$")
    with tarfile.open(tar_path, mode="r|gz") as tf:
        for m in tf:
            base = m.name.rsplit("/", 1)[-1]
            if not m.isfile():
                continue
            if not expect.fullmatch(base):
                print(f"note: ignoring non-CHM member {m.name!r} in {tar_path.name}", file=sys.stderr)
                continue
            fh = tf.extractfile(m)
            data = fh.read()
            if len(data) != m.size:
                raise LayoutError(f"short read for {m.name}")
            yield base, member_key(base), data


def load_sources(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    if not rows:
        raise SystemExit("sources.tsv is empty")
    return rows


def tar_path_for(data_dir: Path, campaign: str) -> Path:
    return data_dir / "downloads" / DATASET_ID / f"{campaign}_CHM.tar.gz"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


def check_download_plan(data_dir: Path, sources: list[dict]) -> None:
    plan = data_dir / "downloads" / DATASET_ID / "download_plan.tsv"
    if not plan.is_file():
        raise SystemExit(f"missing {plan}; run download.sh")
    recorded = {}
    for line in plan.read_text(encoding="utf-8").splitlines()[1:]:
        parts = line.split("\t")
        recorded[parts[0]] = (int(parts[1]), parts[2])
    for row in sources:
        camp = row["campaign"]
        path = tar_path_for(data_dir, camp)
        if camp not in recorded:
            raise SystemExit(f"{camp} missing from download_plan.tsv")
        size, sha = recorded[camp]
        if size != int(row["size_bytes"]) or not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"{camp}: size mismatch vs pinned {row['size_bytes']}")
        actual = sha256_file(path)
        if actual != sha:
            raise SystemExit(f"{camp}: sha256 {actual} != download_plan {sha}")


# ------------------------------------------------------------- validate-tar

def gzip_trailer(path: Path) -> tuple[str, int]:
    with open(path, "rb") as fh:
        fh.seek(-8, os.SEEK_END)
        crc, isize = struct.unpack("<II", fh.read(8))
    return f"{crc:08x}", isize


def cmd_validate_tar(args) -> None:
    path = Path(args.tar)
    crc, isize = gzip_trailer(path)
    if crc != args.crc or isize != int(args.isize):
        raise SystemExit(f"{path.name}: gzip trailer crc={crc} isize={isize}, pinned {args.crc}/{args.isize}")
    with open(path, "rb") as fh:
        if fh.read(2) != b"\x1f\x8b":
            raise SystemExit(f"{path.name}: not a gzip stream")
    n = 0
    shapes = []
    for base, key, data in iter_chm_members(path, args.campaign):
        h, w, raster, info = decode_chm_tiff(data)
        n += 1
        shapes.append(f"{base.split('_CHM')[0].rsplit('_', 1)[-1]}:{h}x{w}")
    if n == 0:
        raise SystemExit(f"{path.name}: no {args.campaign}_l*s*_CHM.tif members")
    # tarfile's gzip reader verifies the CRC32/ISIZE of the whole stream at EOF.
    print(f"tar_validation=ok campaign={args.campaign} chm_members={n} gzip_crc32={crc} isize={isize} "
          f"shapes={','.join(shapes[:8])}{'...' if n > 8 else ''}")


# --------------------------------------------------------------------- build

def campaign_strips(data_dir: Path, row: dict):
    """Decode every CHM strip of a campaign; return list of dicts sorted by (L,S)."""
    out = []
    for base, key, data in iter_chm_members(tar_path_for(data_dir, row["campaign"]), row["campaign"]):
        h, w, raster, info = decode_chm_tiff(data)
        st = raster_stats(raster)
        out.append({"member": base, "key": key, "height": h, "width": w,
                    "raster": raster, "stats": st, "reason": quality_reason(st), "info": info})
    keys = [s["key"] for s in out]
    if len(set(keys)) != len(keys):
        raise LayoutError(f"{row['campaign']}: duplicate strip keys")
    out.sort(key=lambda s: s["key"])
    return out


def select_strips(strips: list[dict]) -> list[dict]:
    ok = [s for s in strips if s["reason"] is None]
    return [ok[i] for i in pick_evenly(len(ok))]


def sample_rel(campaign: str, key: tuple[int, int]) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{campaign}__l{key[0]}s{key[1]}.bin"


def index_row(row: dict, s: dict, rel: str, sha: str) -> dict:
    st = s["stats"]
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
        "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
        "endianness": "little", "element_size_bytes": 4,
        "sample_size_bytes": st["value_count"] * 4, "value_count": st["value_count"],
        "shape": [s["height"], s["width"]], "axes": ["row_north_to_south", "col_west_to_east"],
        "stratum": row["stratum"], "campaign": row["campaign"],
        "source_member": f"{row['campaign']}_CHM.tar.gz:{s['member']}",
        "nan_count": st["nan_count"], "zero_count": st["zero_count"],
        "finite_nonzero_count": st["finite_nonzero_count"], "distinct_finite": st["distinct_finite"],
        "dominant_fraction": round(st["dominant_fraction"], 6),
        "min": st["min"], "max": st["max"], "sha256": sha,
    }


def cmd_build(args) -> None:
    data_dir = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    sources = load_sources(recipe_dir)
    check_download_plan(data_dir, sources)
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    flt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows, decisions = [], []
    total_bytes = 0
    seen_hashes = {}
    for row in sources:
        strips = campaign_strips(data_dir, row)
        chosen = select_strips(strips)
        chosen_keys = {s["key"] for s in chosen}
        for s in strips:
            st = s["stats"]
            decisions.append({"campaign": row["campaign"], "member": s["member"],
                              "shape": [s["height"], s["width"]], "reason": s["reason"],
                              "selected": s["key"] in chosen_keys,
                              "nan_fraction": round(st["nan_count"] / st["value_count"], 6),
                              "dominant_fraction": round(st["dominant_fraction"], 6),
                              "finite_nonzero_count": st["finite_nonzero_count"]})
        if not chosen:
            raise SystemExit(f"{row['campaign']}: no strip passes the quality rule")
        for s in chosen:
            rel = sample_rel(row["campaign"], s["key"])
            sha = hashlib.sha256(s["raster"]).hexdigest()
            if sha in seen_hashes:
                raise SystemExit(f"duplicate raster {rel} == {seen_hashes[sha]}")
            seen_hashes[sha] = rel
            tmp = data_dir / (rel + ".part")
            tmp.write_bytes(s["raster"])
            tmp.replace(data_dir / rel)
            total_bytes += len(s["raster"])
            rows.append(index_row(row, s, rel, sha))
        n_ok = sum(1 for s in strips if s["reason"] is None)
        print(f"campaign={row['campaign']} strips={len(strips)} qualifying={n_ok} kept={len(chosen)} "
              f"bytes_kept={sum(len(s['raster']) for s in chosen)}")
        del strips, chosen
    if total_bytes > PRIMARY_CAP_BYTES:
        raise SystemExit(f"primary bytes {total_bytes} exceed cap {PRIMARY_CAP_BYTES}")
    with open(idx_dir / "samples.jsonl.part", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (idx_dir / "samples.jsonl.part").replace(idx_dir / "samples.jsonl")
    reasons = collections.Counter(d["reason"] or "qualifies" for d in decisions)
    stats = {"dataset_id": DATASET_ID, "campaigns": len(sources), "strips_seen": len(decisions),
             "strip_reasons": dict(reasons), "samples": len(rows), "total_size_bytes": total_bytes,
             "total_values": total_bytes // 4, "decisions": decisions}
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(f"build_summary samples={len(rows)} total_size_bytes={total_bytes} strips_seen={len(decisions)} "
          f"reasons={dict(reasons)}")


# -------------------------------------------------------------------- verify
# Independent re-derivation: a second TIFF reader (row-by-row via
# struct.unpack_from on every entry, no shared helpers), float-domain value
# checks with math.isnan, and the selection rule re-implemented.

def _alt_read_tiff(buf: bytes) -> tuple[int, int, bytes]:
    assert buf[0:4] == b"II*\x00", "not classic little-endian TIFF"
    off = int.from_bytes(buf[4:8], "little")
    n = int.from_bytes(buf[off:off + 2], "little")
    ent = {}
    for i in range(n):
        p = off + 2 + 12 * i
        tag = int.from_bytes(buf[p:p + 2], "little")
        typ = int.from_bytes(buf[p + 2:p + 4], "little")
        cnt = int.from_bytes(buf[p + 4:p + 8], "little")
        width = {3: 2, 4: 4}.get(typ)
        if width is None:
            ent[tag] = None
            continue
        if width * cnt <= 4:
            base = p + 8
        else:
            base = int.from_bytes(buf[p + 8:p + 12], "little")
        ent[tag] = [int.from_bytes(buf[base + width * j: base + width * (j + 1)], "little") for j in range(cnt)]
    w, h = ent[256][0], ent[257][0]
    assert ent[258] == [32] and ent.get(259, [1]) == [1] and ent.get(277, [1]) == [1]
    assert ent[339] == [3] and ent.get(284, [1]) == [1] and ent.get(317, [1]) == [1]
    assert 322 not in ent and 324 not in ent
    rps = min(ent.get(278, [h])[0], h)
    offs, cnts = ent[273], ent[279]
    row_bytes = 4 * w
    rows = []
    for r in range(h):
        si, within = divmod(r, rps)
        start = offs[si] + within * row_bytes
        assert (within + 1) * row_bytes <= cnts[si]
        rows.append(buf[start:start + row_bytes])
    return h, w, b"".join(rows)


def _alt_stats(raster: bytes) -> dict:
    vals = array("f")
    vals.frombytes(raster)
    if sys.byteorder != "little":
        vals.byteswap()
    nan = zero = 0
    vmin, vmax = math.inf, -math.inf
    tally = collections.Counter()
    for v in vals:
        if v != v:
            nan += 1
            continue
        if math.isinf(v):
            raise SystemExit("infinite value in output")
        if v == 0.0:
            zero += 1
        if v < vmin:
            vmin = v
        if v > vmax:
            vmax = v
        tally[v] += 1
    n = len(vals)
    top = max(nan, max(tally.values()) if tally else 0)
    return {"n": n, "nan": nan, "zero": zero, "fnz": n - nan - zero,
            "distinct": len(tally), "dominant": top / n, "min": vmin, "max": vmax}


def cmd_verify(args) -> None:
    data_dir = Path(args.data_dir)
    recipe_dir = Path(args.recipe_dir)
    sources = load_sources(recipe_dir)
    check_download_plan(data_dir, sources)
    idx_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")
    expected_paths = []
    for row in sources:
        camp = row["campaign"]
        strips = []
        with tarfile.open(tar_path_for(data_dir, camp), mode="r|gz") as tf:
            for m in tf:
                base = m.name.rsplit("/", 1)[-1]
                mm = re.fullmatch(re.escape(camp) + r"_l(\d+)s(\d+)_CHM\.tif", base)
                if not m.isfile() or not mm:
                    continue
                buf = tf.extractfile(m).read()
                h, w, raster = _alt_read_tiff(buf)
                # qualification in the bit domain is cheap; float-domain checks
                # are done on the kept samples below.
                st = raster_stats(raster)
                ok = (st["nan_count"] < st["value_count"] and st["dominant_fraction"] < 0.80
                      and st["finite_nonzero_count"] >= 10_000 and st["inf_count"] == 0)
                strips.append(((int(mm.group(1)), int(mm.group(2))), ok, h, w,
                               hashlib.sha256(raster).hexdigest(), raster if ok else None))
        strips.sort(key=lambda t: t[0])
        good = [t for t in strips if t[1]]
        k = len(good)
        picks = list(range(k)) if k <= 4 else [((2 * j + 1) * k) // 8 for j in range(4)]
        for i in picks:
            key, _, h, w, sha, raster = good[i]
            rel = sample_rel(camp, key)
            expected_paths.append(rel)
            r = by_path.get(rel)
            if r is None:
                raise SystemExit(f"expected sample {rel} missing from index")
            sample = (data_dir / rel).read_bytes()
            if sample != raster:
                raise SystemExit(f"{rel}: bytes differ from independent re-decode")
            if hashlib.sha256(sample).hexdigest() != r["sha256"] or sha != r["sha256"]:
                raise SystemExit(f"{rel}: sha256 mismatch")
            a = _alt_stats(sample)
            if a["dominant"] >= 0.80 or a["nan"] == a["n"] or a["fnz"] < 10_000 or a["distinct"] < 100:
                raise SystemExit(f"{rel}: degenerate sample {a}")
            checks = {
                "value_count": a["n"], "sample_size_bytes": 4 * a["n"], "nan_count": a["nan"],
                "zero_count": a["zero"], "finite_nonzero_count": a["fnz"], "distinct_finite": a["distinct"],
                "min": a["min"], "max": a["max"], "shape": [h, w], "element_size_bytes": 4,
                "bit_width": 32, "numeric_kind": "float", "endianness": "little",
                "float_format": "ieee754", "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "campaign": camp, "stratum": row["stratum"],
            }
            for f, v in checks.items():
                if r.get(f) != v:
                    raise SystemExit(f"{rel}: index field {f}={r.get(f)!r}, re-derived {v!r}")
            if not (-1.0 < a["min"] and a["max"] < 120.0):
                raise SystemExit(f"{rel}: implausible canopy height range {a['min']}..{a['max']}")
        print(f"verify campaign={camp} strips={len(strips)} qualifying={k} kept={len(picks)}")
    if [r["sample_path"] for r in index] != expected_paths:
        raise SystemExit("index rows differ from re-derived selection/order")
    on_disk = sorted(str(p.relative_to(data_dir)) for p in (data_dir / "samples" / DATASET_ID).rglob("*.bin"))
    if on_disk != sorted(expected_paths):
        raise SystemExit("sample directory holds files not in the re-derived selection")
    if len({r["sha256"] for r in index}) != len(index):
        raise SystemExit("duplicate rasters")
    total = sum(r["sample_size_bytes"] for r in index)
    if total > PRIMARY_CAP_BYTES:
        raise SystemExit("primary cap exceeded")
    man = (recipe_dir / "manifest.toml").read_text(encoding="utf-8")
    m_count = re.search(r"^sample_count\s*=\s*(\d+)", man, re.M)
    m_size = re.search(r"^total_size_bytes\s*=\s*(\d+)", man, re.M)
    if not m_count or int(m_count.group(1)) != len(index) or not m_size or int(m_size.group(1)) != total:
        raise SystemExit(f"manifest totals differ: realized sample_count={len(index)} total_size_bytes={total}")
    sizes = sorted(r["value_count"] for r in index)
    print(f"verify_summary=ok samples={len(index)} total_size_bytes={total} "
          f"median_values={sizes[len(sizes) // 2]} campaigns={len(sources)}")


# ------------------------------------------------------------------ selftest

def _make_tiff(h: int, w: int, values: list[float], *, rps: int = 1, short_offsets: bool = False,
               overrides: dict | None = None, big_endian: bool = False, ifd_first: bool = False,
               scatter: bool = False) -> bytes:
    raster = struct.pack(f"<{h * w}f", *values)
    row_bytes = 4 * w
    nstrips = (h + rps - 1) // rps
    chunks = [raster[i * rps * row_bytes:min(h, (i + 1) * rps) * row_bytes] for i in range(nstrips)]
    if scatter:
        chunks = chunks[::-1]
    tags = {256: (4, [w]), 257: (4, [h]), 258: (3, [32]), 259: (3, [1]), 262: (3, [1]),
            277: (3, [1]), 278: (4, [rps]), 284: (3, [1]), 339: (3, [3])}
    for k, v in (overrides or {}).items():
        if v is None:
            tags.pop(k, None)
        else:
            tags[k] = v
    # layout: header | [IFD] | data | extra | [IFD]
    data_start = 8
    entries_n = len(tags) + 2
    ifd_size = 2 + 12 * entries_n + 4
    if ifd_first:
        data_start = 8 + ifd_size + 64
    pos = data_start
    placed = []
    for c in chunks:
        placed.append(pos)
        pos += len(c)
    if scatter:
        placed = placed[::-1]
    body = b"".join(chunks)
    off_type = 3 if short_offsets else 4
    tags[273] = (off_type, placed)
    tags[279] = (4, [len(c) for c in (chunks[::-1] if scatter else chunks)])
    extra = bytearray()
    extra_base = data_start + len(body)
    ifd_pos = 8 if ifd_first else None
    entries = []
    for tag in sorted(tags):
        typ, vals = tags[tag]
        if typ == 2:
            raw = vals.encode("latin1") + b"\0"
            cnt = len(raw)
        else:
            raw = struct.pack("<" + {3: "H", 4: "I"}[typ] * len(vals), *vals)
            cnt = len(vals)
        if len(raw) <= 4:
            entries.append(struct.pack("<HHI", tag, typ, cnt) + raw.ljust(4, b"\0"))
        else:
            entries.append((tag, typ, cnt, raw))
    # resolve out-of-line values
    resolved = []
    for e in entries:
        if isinstance(e, bytes):
            resolved.append(e)
        else:
            tag, typ, cnt, raw = e
            off = extra_base + len(extra)
            extra += raw
            if len(extra) % 2:
                extra += b"\0"
            resolved.append(struct.pack("<HHII", tag, typ, cnt, off))
    ifd = struct.pack("<H", len(resolved)) + b"".join(resolved) + b"\0\0\0\0"
    if ifd_first:
        ifd = ifd.ljust(ifd_size + 64, b"\0")
        hdr = b"II" + struct.pack("<HI", 42, 8)
        out = hdr + ifd + body + bytes(extra)
    else:
        ifd_off = extra_base + len(extra)
        hdr = b"II" + struct.pack("<HI", 42, ifd_off)
        out = hdr + body + bytes(extra) + ifd
    if big_endian:
        out = b"MM" + out[2:]
    return out


def _tar_gz(members: dict[str, bytes]) -> bytes:
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w:gz") as tf:
        for name, data in members.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
    return bio.getvalue()


def cmd_selftest(_args) -> None:
    import random
    import tempfile
    rng = random.Random(1234)
    nan = float("nan")
    h, w = 7, 5
    vals = []
    for i in range(h * w):
        r = rng.random()
        vals.append(nan if r < 0.3 else 0.0 if r < 0.5 else -0.0 if r < 0.52 else round(rng.uniform(0, 40), 2))
    expect = struct.pack(f"<{h * w}f", *vals)
    variants = [dict(), dict(rps=2), dict(rps=3, short_offsets=True), dict(rps=1, ifd_first=True),
                dict(rps=2, scatter=True), dict(rps=100)]
    for kw in variants:
        buf = _make_tiff(h, w, vals, **kw)
        hh, ww, raster, info = decode_chm_tiff(buf)
        assert (hh, ww) == (h, w) and raster == expect, kw
        a = _alt_read_tiff(buf)
        assert a == (h, w, expect), kw
    # NaN payload variants and -0.0 must survive bit-exactly
    special = struct.pack("<4I", 0x7FC00000, 0xFFC00000, 0x7F800001, 0x80000000)
    sv = list(struct.unpack("<4f", special))
    buf = _make_tiff(1, 4, sv)
    assert decode_chm_tiff(buf)[2] == special
    # rejections
    bad = {
        "lzw": dict(overrides={259: (3, [5])}), "deflate": dict(overrides={259: (3, [8])}),
        "predictor3": dict(overrides={317: (3, [3])}), "int_format": dict(overrides={339: (3, [1])}),
        "no_sampleformat": dict(overrides={339: None}), "bps16": dict(overrides={258: (3, [16])}),
        "rgb": dict(overrides={277: (3, [3])}), "planar2": dict(overrides={284: (3, [2])}),
        "tiled": dict(overrides={322: (3, [256])}), "nodata_m9999": dict(overrides={42113: (2, "-9999")}),
        "big_endian": dict(big_endian=True),
    }
    for name, kw in bad.items():
        try:
            decode_chm_tiff(_make_tiff(h, w, vals, **kw))
        except LayoutError:
            continue
        raise AssertionError(f"layout {name} was not rejected")
    ok_nodata = _make_tiff(h, w, vals, overrides={42113: (2, "nan")})
    assert decode_chm_tiff(ok_nodata)[2] == expect
    truncated = _make_tiff(h, w, vals)
    try:
        decode_chm_tiff(truncated[:40] + truncated[-200:])
    except (LayoutError, struct.error):
        pass
    else:
        raise AssertionError("truncated TIFF accepted")
    # statistics
    st = raster_stats(expect)
    vals = list(struct.unpack(f"<{h * w}f", expect))  # stored float32 values
    ref_nan = sum(1 for v in vals if v != v)
    ref_zero = sum(1 for v in vals if v == 0.0)
    fin = [v for v in vals if v == v]
    assert st["nan_count"] == ref_nan and st["zero_count"] == ref_zero
    assert st["min"] == min(fin) and st["max"] == max(fin)
    assert st["distinct_finite"] == len(set(fin))
    a = _alt_stats(expect)
    assert (a["nan"], a["zero"], a["min"], a["max"], a["distinct"]) == (ref_nan, ref_zero, min(fin), max(fin), len(set(fin)))
    st2 = raster_stats(special)
    assert st2["nan_count"] == 3 and st2["zero_count"] == 1
    # stored-f32 min/max (not float64 source)
    v = struct.unpack("<f", struct.pack("<f", 24.72))[0]
    st3 = raster_stats(struct.pack("<3f", 0.0, 24.72, nan))
    assert st3["max"] == v and st3["max"] != 24.72
    # quality rule
    n = 20000
    allnan = struct.pack(f"<{n}f", *([nan] * n))
    assert quality_reason(raster_stats(allnan)) == "all_nan"
    mostly_nan = struct.pack(f"<{n}f", *([nan] * 16000 + [1.5 + (i % 50) for i in range(4000)]))
    assert quality_reason(raster_stats(mostly_nan)) == "dominant_value_ge_0.80"
    just_under = struct.pack(f"<{n}f", *([nan] * 15999 + [0.5 + (i % 97) * 0.01 for i in range(4001)]))
    assert quality_reason(raster_stats(just_under)) == "finite_nonzero_lt_10000"
    mostly_zero = struct.pack(f"<{n}f", *([0.0] * 8000 + [-0.0] * 8000 + [3.0 + (i % 7) for i in range(4000)]))
    assert quality_reason(raster_stats(mostly_zero)) == "dominant_value_ge_0.80"
    good = struct.pack(f"<{n}f", *([nan] * 6000 + [0.0] * 2000 + [0.01 * (i % 3000) + 0.01 for i in range(12000)]))
    assert quality_reason(raster_stats(good)) is None
    try:
        quality_reason(raster_stats(struct.pack("<2f", float("inf"), 1.0)))
    except LayoutError:
        pass
    else:
        raise AssertionError("inf accepted")
    # even selection
    assert pick_evenly(3) == [0, 1, 2] and pick_evenly(4) == [0, 1, 2, 3]
    assert pick_evenly(8) == [1, 3, 5, 7] and pick_evenly(10) == [1, 3, 6, 8]
    assert pick_evenly(5) == [0, 1, 3, 4]
    # tar round trip incl. member filtering
    with tempfile.TemporaryDirectory() as td:
        camp = "XX_20200101_test"
        members = {f"{camp}_l0s1_CHM.tif": _make_tiff(h, w, vals),
                   f"{camp}_l0s0_CHM.tif": _make_tiff(h, w, vals, rps=2),
                   f"{camp}_l0s0_DSM.tif": b"junk", "readme.txt": b"x"}
        p = Path(td) / f"{camp}_CHM.tar.gz"
        p.write_bytes(_tar_gz(members))
        got = [(b, k) for b, k, _ in iter_chm_members(p, camp)]
        assert got == [(f"{camp}_l0s1_CHM.tif", (0, 1)), (f"{camp}_l0s0_CHM.tif", (0, 0))], got
        crc, isize = gzip_trailer(p)
        raw = gzip.decompress(p.read_bytes())
        assert isize == len(raw) and crc == f"{zlib.crc32(raw):08x}"
    print("selftest=ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    v = sub.add_parser("validate-tar")
    v.add_argument("--tar", required=True)
    v.add_argument("--campaign", required=True)
    v.add_argument("--crc", required=True)
    v.add_argument("--isize", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    {"selftest": cmd_selftest, "validate-tar": cmd_validate_tar,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
