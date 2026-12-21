#!/usr/bin/env python3
"""Pure-stdlib decoder for Copernicus DEM GLO-30 Public editing-mask COGs.

Objects: s3://copernicus-dem-30m/<tile>_DEM/AUXFILES/<tile>_EDM.tif (AWS Open
Data, Sinergise COG conversion of COP-DEM_GLO-30-DGED 2021 release).

Only the exact layout of these objects is accepted; anything else is fatal:
  * classic little-endian TIFF ("II*\\0"), GDAL COG ghost header with
    LAYOUT=IFDS_BEFORE_DATA, BLOCK_LEADER=SIZE_AS_UINT4,
    BLOCK_TRAILER=LAST_4_BYTES_REPEATED
  * IFD 0 = full resolution: ImageWidth in {3600, 2400, 1800, 1200, 720, 360}
    (pinned per tile), ImageLength 3600, BitsPerSample 8, SamplesPerPixel 1,
    SampleFormat 1 (uint), Compression 8 (Deflate/zlib), Predictor 2
    (horizontal byte differencing), PlanarConfiguration 1, 1024x1024 tiles
  * IFDs 1.. are reduced-resolution overviews; build/verify never use them
    (the authoring-time probe `probe` subcommand does, for selection only).

Edge tiles are stored padded to 1024x1024. The predictor is undone across the
full padded tile row (1024 bytes, running sum mod 256), then the tile is
cropped to ImageWidth x ImageLength.

Subcommands:
  selftest                       synthetic COG round trips + rejection cases
  check  <width> <height> <tif>  full layout check + full decode (download.sh)
  build  --data-dir D --recipe-dir R
  verify --data-dir D --recipe-dir R
  probe  <header_prefix_file>    authoring-time: decode smallest overview
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import zlib
from itertools import accumulate

DATASET_ID = "aws_copernicus_dem_glo30_editing_mask_codes_u8"
SERIES_ID = "edm_code_u8"
TILE = 1024
VALID_WIDTHS = (3600, 2400, 1800, 1200, 720, 360)
HEIGHT = 3600
# Copernicus DEM Product Handbook v5.0 (GEO.2018-1988-2, 2022-11-29), Table 6
# "Edit Data Mask Pixel Values".
EDM_CODES = {
    0: "void (no data)",
    1: "not edited",
    2: "infill of external elevation data",
    3: "interpolated pixels",
    4: "smoothed pixels",
    5: "airport editing",
    6: "raised negative elevation pixels",
    7: "flattened pixels",
    8: "ocean pixels",
    9: "lake pixels",
    10: "river pixels",
    11: "shoreline pixels",
    12: "morphed pixels (series of pixels manually set)",
    13: "shifted pixels",
}
INVALID_BYTES = bytes(v for v in range(256) if v not in EDM_CODES)
MAX_DOMINANT_SHARE = 0.80   # a tile with one code >= 80% fails build/verify
MIN_DISTINCT_CODES = 4
TYPE_FMT = {1: "B", 2: "s", 3: "H", 4: "I", 12: "d", 16: "Q"}
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 12: 8, 16: 8}
GHOST_REQUIRED = (b"LAYOUT=IFDS_BEFORE_DATA", b"BLOCK_LEADER=SIZE_AS_UINT4",
                  b"BLOCK_TRAILER=LAST_4_BYTES_REPEATED")
_AND255 = (255).__and__


class EdmFormatError(ValueError):
    pass


# --------------------------------------------------------------------------
# TIFF parsing
# --------------------------------------------------------------------------

def read_ifds(data: bytes, max_ifds: int = 16, partial: bool = False) -> list[dict[int, object]]:
    """Parse the classic-TIFF IFD chain. With partial=True, tag values or IFDs
    that lie beyond `data` are skipped (header-prefix probing)."""
    if data[:4] != b"II*\x00":
        raise EdmFormatError("not a classic little-endian TIFF")
    off = struct.unpack_from("<I", data, 4)[0]
    ifds: list[dict[int, object]] = []
    while off and len(ifds) < max_ifds:
        if off + 2 > len(data):
            if partial:
                break
            raise EdmFormatError("IFD offset outside file")
        n = struct.unpack_from("<H", data, off)[0]
        if off + 2 + 12 * n + 4 > len(data):
            if partial:
                break
            raise EdmFormatError("IFD truncated")
        tags: dict[int, object] = {}
        for i in range(n):
            pos = off + 2 + 12 * i
            tag, ftype, count = struct.unpack_from("<HHI", data, pos)
            if ftype not in TYPE_FMT:
                continue
            size = TYPE_SIZE[ftype] * count
            if size <= 4:
                raw = data[pos + 8:pos + 8 + size]
            else:
                voff = struct.unpack_from("<I", data, pos + 8)[0]
                raw = data[voff:voff + size]
                if len(raw) != size:
                    if partial:
                        continue
                    raise EdmFormatError(f"tag {tag} value outside file")
            if ftype == 2:
                tags[tag] = raw.rstrip(b"\x00").decode("latin1")
            else:
                tags[tag] = struct.unpack("<" + TYPE_FMT[ftype] * count, raw)
        ifds.append(tags)
        off = struct.unpack_from("<I", data, off + 2 + 12 * n)[0]
    return ifds


def _one(t: dict[int, object], tag: int, default: int | None = None) -> int:
    v = t.get(tag)
    if v is None:
        if default is None:
            raise EdmFormatError(f"missing TIFF tag {tag}")
        return default
    if isinstance(v, str) or len(v) != 1:  # type: ignore[arg-type]
        raise EdmFormatError(f"TIFF tag {tag} is not a scalar")
    return int(v[0])  # type: ignore[index]


def check_ghost(data: bytes) -> None:
    head = data[8:512]
    if not head.startswith(b"GDAL_STRUCTURAL_METADATA_SIZE="):
        raise EdmFormatError("missing GDAL COG structural metadata")
    for item in GHOST_REQUIRED:
        if item not in head:
            raise EdmFormatError(f"GDAL structural metadata lacks {item.decode()}")


def layout(data: bytes, ifd_index: int = 0, partial: bool = False) -> dict[str, object]:
    ifds = read_ifds(data, partial=partial)
    if ifd_index >= len(ifds):
        raise EdmFormatError(f"IFD {ifd_index} missing")
    t = ifds[ifd_index]
    want = {258: 8, 259: 8, 277: 1, 317: 2, 322: TILE, 323: TILE, 339: 1}
    for tag, value in want.items():
        got = _one(t, tag)
        if got != value:
            raise EdmFormatError(f"IFD{ifd_index} tag {tag}={got}, expected {value}")
    if _one(t, 284, 1) != 1:
        raise EdmFormatError("PlanarConfiguration != 1")
    if ifd_index == 0 and _one(t, 254, 0) != 0:
        raise EdmFormatError("IFD0 is flagged as a reduced-resolution image")
    width, height = _one(t, 256), _one(t, 257)
    offsets = list(t.get(324, ()))  # type: ignore[arg-type]
    counts = list(t.get(325, ()))  # type: ignore[arg-type]
    across = (width + TILE - 1) // TILE
    down = (height + TILE - 1) // TILE
    if len(offsets) != across * down or len(counts) != across * down:
        raise EdmFormatError(f"tile table {len(offsets)}/{len(counts)} entries, expected {across * down}")
    return {"width": width, "height": height, "offsets": offsets, "counts": counts,
            "across": across, "down": down, "n_ifds": len(ifds)}


def tile_payload(data: bytes, off: int, cnt: int, idx: int) -> bytes:
    """Return the Deflate payload of one tile after checking the GDAL block
    leader (uint32 byte count just before the tile) and trailer (the last 4
    payload bytes repeated just after it)."""
    if cnt <= 4 or off < 4 or off + cnt + 4 > len(data):
        raise EdmFormatError(f"tile {idx}: byte range outside file (truncated?)")
    if struct.unpack_from("<I", data, off - 4)[0] != cnt:
        raise EdmFormatError(f"tile {idx}: GDAL block leader mismatch")
    if data[off + cnt:off + cnt + 4] != data[off + cnt - 4:off + cnt]:
        raise EdmFormatError(f"tile {idx}: GDAL block trailer mismatch")
    return data[off:off + cnt]


def decode(data: bytes, ifd_index: int = 0, partial: bool = False) -> tuple[int, int, bytes]:
    """Primary decoder: (width, height, row-major uint8 raster)."""
    if ifd_index == 0:
        check_ghost(data)
    lay = layout(data, ifd_index, partial=partial)
    width, height, across = int(lay["width"]), int(lay["height"]), int(lay["across"])  # type: ignore[arg-type]
    out = bytearray(width * height)
    for idx, (o, c) in enumerate(zip(lay["offsets"], lay["counts"])):  # type: ignore[arg-type]
        if c == 0:
            raise EdmFormatError(f"tile {idx}: sparse (empty) tile not allowed")
        payload = tile_payload(data, o, c, idx)
        try:
            raw = zlib.decompress(payload)
        except zlib.error as exc:
            raise EdmFormatError(f"tile {idx}: corrupt Deflate stream: {exc}") from exc
        if len(raw) != TILE * TILE:
            raise EdmFormatError(f"tile {idx}: inflated to {len(raw)} bytes, expected {TILE * TILE}")
        ty, tx = divmod(idx, across)
        x0, y0 = tx * TILE, ty * TILE
        cw = min(TILE, width - x0)
        ch = min(TILE, height - y0)
        for r in range(ch):
            # predictor 2 undone across the full padded 1024-byte tile row
            row = bytes(map(_AND255, accumulate(raw[r * TILE:(r + 1) * TILE])))
            dst = (y0 + r) * width + x0
            out[dst:dst + cw] = row[:cw]
    return width, height, bytes(out)


def decode_tile_independent(data: bytes, ifd_index: int, idx: int) -> tuple[int, int, int, int, bytes]:
    """Independent cross-check decoder for one tile: re-parses the IFD table by
    hand, inflates with a streaming decompressobj in small chunks, and undoes
    the predictor with a plain integer loop. Returns (x0, y0, cw, ch, crop)."""
    off = struct.unpack_from("<I", data, 4)[0]
    for _ in range(ifd_index):
        n = struct.unpack_from("<H", data, off)[0]
        off = struct.unpack_from("<I", data, off + 2 + 12 * n)[0]
    n = struct.unpack_from("<H", data, off)[0]
    entries = {}
    for i in range(n):
        tag, ftype, count, val = struct.unpack_from("<HHII", data, off + 2 + 12 * i)
        entries[tag] = (ftype, count, val)

    def scalar(tag: int) -> int:
        ftype, count, val = entries[tag]
        if count != 1:
            raise EdmFormatError(f"tag {tag} not scalar")
        return val & 0xFFFF if ftype == 3 else val

    width, height = scalar(256), scalar(257)
    ftype, count, voff = entries[324]
    across = (width + TILE - 1) // TILE
    if ftype != 4:
        raise EdmFormatError("TileOffsets not LONG")
    if count == 1:
        toff = voff
        tcnt = entries[325][2]
    else:
        toff = struct.unpack_from("<I", data, voff + 4 * idx)[0]
        tcnt = struct.unpack_from("<I", data, entries[325][2] + 4 * idx)[0]
    dec = zlib.decompressobj()
    parts = []
    pos = toff
    end = toff + tcnt
    while pos < end:
        parts.append(dec.decompress(data[pos:min(end, pos + 4096)]))
        pos += 4096
    parts.append(dec.flush())
    if not dec.eof:
        raise EdmFormatError(f"tile {idx}: Deflate stream not terminated")
    raw = b"".join(parts)
    if len(raw) != TILE * TILE:
        raise EdmFormatError(f"tile {idx}: independent inflate gave {len(raw)} bytes")
    ty, tx = divmod(idx, across)
    x0, y0 = tx * TILE, ty * TILE
    cw = min(TILE, width - x0)
    ch = min(TILE, height - y0)
    crop = bytearray(cw * ch)
    for r in range(ch):
        acc = 0
        base = r * TILE
        for c in range(TILE):
            acc = (acc + raw[base + c]) % 256
            if c < cw:
                crop[r * cw + c] = acc
    return x0, y0, cw, ch, bytes(crop)


# --------------------------------------------------------------------------
# statistics / policy
# --------------------------------------------------------------------------

def code_histogram(raster: bytes) -> dict[int, int]:
    hist = {code: raster.count(bytes((code,))) for code in EDM_CODES}
    return {k: v for k, v in hist.items() if v}


def policy_check(name: str, raster: bytes) -> dict[str, object]:
    bad = len(raster.translate(None, bytes(EDM_CODES)))  # bytes not in the code table
    if bad:
        bad_vals = sorted(set(raster.translate(None, bytes(EDM_CODES))))[:10]
        raise EdmFormatError(f"{name}: {bad} pixels outside the documented EDM code set, e.g. {bad_vals}")
    hist = code_histogram(raster)
    if sum(hist.values()) != len(raster):
        raise EdmFormatError(f"{name}: histogram does not cover raster")
    dom_code, dom_n = max(hist.items(), key=lambda kv: kv[1])
    share = dom_n / len(raster)
    if share >= MAX_DOMINANT_SHARE:
        raise EdmFormatError(f"{name}: dominant code {dom_code} covers {share:.4f} >= {MAX_DOMINANT_SHARE}")
    if len(hist) < MIN_DISTINCT_CODES:
        raise EdmFormatError(f"{name}: only {len(hist)} distinct codes (< {MIN_DISTINCT_CODES})")
    return {"histogram": {str(k): v for k, v in sorted(hist.items())}, "dominant_code": dom_code,
            "dominant_share": round(share, 6), "distinct_codes": len(hist),
            "void_share": round(hist.get(0, 0) / len(raster), 6)}


# --------------------------------------------------------------------------
# recipe plumbing
# --------------------------------------------------------------------------

def read_sources(recipe_dir: str) -> list[dict[str, str]]:
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def read_manifest_totals(recipe_dir: str) -> tuple[int, int]:
    import tomllib
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        m = tomllib.load(fh)
    s = [x for x in m["series"] if x["id"] == SERIES_ID][0]
    return int(s["sample_count"]), int(s["total_size_bytes"])


def tif_path(data_root: str, row: dict[str, str]) -> str:
    return os.path.join(data_root, "downloads", DATASET_ID, "tiles", row["filename"])


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def sample_rel(row: dict[str, str]) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['tile']}.bin"


def load_checked(data_root: str, row: dict[str, str]) -> bytes:
    path = tif_path(data_root, row)
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) != int(row["size_bytes"]):
        raise EdmFormatError(f"{row['filename']}: size {len(data)} != pinned {row['size_bytes']}")
    if md5_bytes(data) != row["md5"]:
        raise EdmFormatError(f"{row['filename']}: MD5 differs from pinned S3 ETag")
    return data


def cmd_check(path: str, width: int, height: int) -> None:
    with open(path, "rb") as fh:
        data = fh.read()
    w, h, raster = decode(data)
    if (w, h) != (width, height):
        raise EdmFormatError(f"{path}: IFD0 {w}x{h}, pinned {width}x{height}")
    bad = len(raster.translate(None, bytes(EDM_CODES)))
    if bad:
        raise EdmFormatError(f"{path}: {bad} pixels outside EDM code set")
    print(f"ok {os.path.basename(path)} {w}x{h}")


def cmd_build(data_root: str, recipe_dir: str) -> None:
    rows = read_sources(recipe_dir)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):  # rebuild from scratch, no stale samples
        os.remove(os.path.join(out_dir, name))
    index_rows = []
    stats = []
    seen: dict[str, str] = {}
    total = 0
    for row in rows:
        data = load_checked(data_root, row)
        w, h, raster = decode(data)
        if (w, h) != (int(row["width"]), int(row["height"])) or h != HEIGHT or w not in VALID_WIDTHS:
            raise EdmFormatError(f"{row['tile']}: IFD0 {w}x{h} differs from pin {row['width']}x{row['height']}")
        st = policy_check(row["tile"], raster)
        digest = hashlib.sha256(raster).hexdigest()
        if digest in seen:
            raise EdmFormatError(f"{row['tile']}: raster identical to {seen[digest]}")
        seen[digest] = row["tile"]
        rel = sample_rel(row)
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(raster)
        os.replace(tmp, os.path.join(data_root, rel))
        total += len(raster)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(raster), "value_count": len(raster),
            "shape": [h, w], "height": h, "width": w, "tile": row["tile"], "stratum": row["stratum"],
            "source_object": row["key"], "source_md5": row["md5"], "sample_sha256": digest,
            "min": int(min(st["histogram"], key=int)),
            "max": int(max(st["histogram"], key=int)),
            "dominant_code": st["dominant_code"], "dominant_share": st["dominant_share"],
            "distinct_codes": st["distinct_codes"],
        })
        stats.append({"tile": row["tile"], "stratum": row["stratum"], "width": w, "height": h, **st})
        print(f"built {row['tile']} {w}x{h} stratum={row['stratum']} dominant={st['dominant_code']}"
              f"@{st['dominant_share']:.3f} codes={st['distinct_codes']}", flush=True)
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    agg: dict[str, int] = {}
    for s in stats:
        for k, v in s["histogram"].items():  # type: ignore[union-attr]
            agg[k] = agg.get(k, 0) + v
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"samples": len(stats), "total_bytes": total,
                   "aggregate_histogram": dict(sorted(agg.items(), key=lambda kv: int(kv[0]))),
                   "per_tile": stats}, fh, indent=1)
    want_n, want_bytes = read_manifest_totals(recipe_dir)
    print(f"build totals samples={len(stats)} bytes={total} (manifest {want_n} / {want_bytes})")
    if (len(stats), total) != (want_n, want_bytes):
        raise EdmFormatError("realized totals differ from manifest sample_count/total_size_bytes")


def cmd_verify(data_root: str, recipe_dir: str) -> None:
    rows = read_sources(recipe_dir)
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    if len(index) != len(rows):
        raise EdmFormatError(f"index has {len(index)} rows, sources.tsv has {len(rows)}")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(out_dir))
    if on_disk != sorted(os.path.basename(sample_rel(r)) for r in rows):
        raise EdmFormatError("sample directory contents differ from sources.tsv")
    total = 0
    digests = set()
    for row, rec in zip(rows, index):
        rel = sample_rel(row)
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("sample_path", rel),
                         ("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                         ("element_size_bytes", 1)):
            if rec.get(key) != val:
                raise EdmFormatError(f"{row['tile']}: index field {key}={rec.get(key)!r}, expected {val!r}")
        with open(os.path.join(data_root, rel), "rb") as fh:
            sample = fh.read()
        w, h = int(row["width"]), int(row["height"])
        if len(sample) != w * h or rec["sample_size_bytes"] != len(sample) or rec["value_count"] != len(sample):
            raise EdmFormatError(f"{row['tile']}: sample size / index size mismatch")
        if rec.get("shape") != [h, w] or rec.get("width") != w or rec.get("height") != h:
            raise EdmFormatError(f"{row['tile']}: index shape mismatch")
        data = load_checked(data_root, row)
        # 1) full re-decode with the primary decoder, byte equality
        dw, dh, raster = decode(data)
        if (dw, dh) != (w, h) or raster != sample:
            raise EdmFormatError(f"{row['tile']}: re-decoded raster differs from sample")
        # 2) independent decoder on every tile of IFD0 (all edge/corner tiles)
        lay = layout(data, 0)
        ntiles = int(lay["across"]) * int(lay["down"])  # type: ignore[arg-type]
        for t in range(ntiles):
            x0, y0, cw, ch, crop = decode_tile_independent(data, 0, t)
            for r in range(ch):
                a = (y0 + r) * w + x0
                if sample[a:a + cw] != crop[r * cw:(r + 1) * cw]:
                    raise EdmFormatError(f"{row['tile']}: independent decode differs at tile {t} row {r}")
        # 3) policy (same rules as build)
        st = policy_check(row["tile"], sample)
        if rec.get("dominant_share") != st["dominant_share"] or rec.get("dominant_code") != st["dominant_code"]:
            raise EdmFormatError(f"{row['tile']}: index dominant-code fields stale")
        mn, mx = min(int(k) for k in st["histogram"]), max(int(k) for k in st["histogram"])  # type: ignore[union-attr]
        if rec.get("min") != mn or rec.get("max") != mx:
            raise EdmFormatError(f"{row['tile']}: index min/max stale")
        dg = hashlib.sha256(sample).hexdigest()
        if dg in digests or rec.get("sample_sha256") != dg:
            raise EdmFormatError(f"{row['tile']}: duplicate raster or stale sha256")
        digests.add(dg)
        total += len(sample)
        print(f"verified {row['tile']} {w}x{h} tiles={ntiles} dominant={st['dominant_code']}"
              f"@{st['dominant_share']:.3f} codes={st['distinct_codes']}", flush=True)
    want_n, want_bytes = read_manifest_totals(recipe_dir)
    if (len(index), total) != (want_n, want_bytes):
        raise EdmFormatError(f"totals {len(index)}/{total} differ from manifest {want_n}/{want_bytes}")
    print(f"verify ok samples={len(index)} bytes={total}")


# --------------------------------------------------------------------------
# authoring-time probe (selection only; never used by build/verify)
# --------------------------------------------------------------------------

def cmd_probe(path: str) -> None:
    """Decode the smallest overview IFD from a header-prefix file and print a
    JSON line with its code shares (selection heuristic only)."""
    with open(path, "rb") as fh:
        data = fh.read()
    ifds = read_ifds(data, partial=True)
    t0 = ifds[0]
    w0, h0 = _one(t0, 256), _one(t0, 257)
    last = len(ifds) - 1
    lay = layout(data, last, partial=True)
    w, h, raster = decode(data, last, partial=True)
    hist = {}
    for v in set(raster):
        hist[v] = raster.count(bytes((v,)))
    dom = max(hist.items(), key=lambda kv: kv[1])
    print(json.dumps({"file": os.path.basename(path), "ifd0": [w0, h0], "overview": [w, h],
                      "ifd0_tile_bytes": list(t0.get(325, ())),
                      "hist": {str(k): v for k, v in sorted(hist.items())},
                      "dominant_code": dom[0], "dominant_share": round(dom[1] / len(raster), 4),
                      "distinct": len(hist), "off_table": sorted(v for v in hist if v not in EDM_CODES)}))


# --------------------------------------------------------------------------
# self-test: synthetic GDAL-style COGs
# --------------------------------------------------------------------------

def _encode_tile(tile_rows: list[bytes]) -> bytes:
    enc = bytearray()
    for row in tile_rows:
        prev = 0
        for b in row:
            enc.append((b - prev) & 255)
            prev = b
    return zlib.compress(bytes(enc), 6)


def make_synthetic_cog(width: int, height: int, raster: bytes, pad_fill: int = 7,
                       overview: bool = True, break_leader: bool = False,
                       compression: int = 8, predictor: int = 2) -> bytes:
    """Build a little-endian GDAL-COG-like TIFF: ghost header, IFD0 (+ a 1/2
    overview IFD), IFDs before data, uint32 block leaders and 4-byte trailers.
    Padding pixels of edge tiles get `pad_fill` noise so a decoder that does not
    crop correctly fails."""
    ghost = (b"GDAL_STRUCTURAL_METADATA_SIZE=000140 bytes\nLAYOUT=IFDS_BEFORE_DATA\n"
             b"BLOCK_ORDER=ROW_MAJOR\nBLOCK_LEADER=SIZE_AS_UINT4\n"
             b"BLOCK_TRAILER=LAST_4_BYTES_REPEATED\nKNOWN_INCOMPATIBLE_EDITION=NO\n \x00")
    levels = [(width, height, raster)]
    if overview:
        ow, oh = (width + 1) // 2, (height + 1) // 2
        ov = bytes(raster[(2 * y) * width + 2 * x] for y in range(oh) for x in range(ow))
        levels.append((ow, oh, ov))
    tiles_per_level = []
    seed = 12345
    for (w, h, r) in levels:
        across, down = (w + TILE - 1) // TILE, (h + TILE - 1) // TILE
        tl = []
        for ty in range(down):
            for tx in range(across):
                rows = []
                for yy in range(TILE):
                    y = ty * TILE + yy
                    row = bytearray(TILE)
                    for xx in range(TILE):
                        x = tx * TILE + xx
                        if x < w and y < h:
                            row[xx] = r[y * w + x]
                        else:
                            seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
                            row[xx] = (seed >> 16) % (pad_fill + 1)
                    rows.append(bytes(row))
                tl.append(_encode_tile(rows))
        tiles_per_level.append(tl)

    def ifd_bytes(level: int, w: int, h: int, ntiles: int, ifd_off: int, next_off: int,
                  offs: list[int], cnts: list[int]) -> bytes:
        entries = []
        if level > 0:
            entries.append((254, 4, 1, 1))
        entries += [(256, 3, 1, w), (257, 3, 1, h), (258, 3, 1, 8), (259, 3, 1, compression),
                    (262, 3, 1, 1), (277, 3, 1, 1), (284, 3, 1, 1), (317, 3, 1, predictor),
                    (322, 3, 1, TILE), (323, 3, 1, TILE)]
        n_entries = len(entries) + 3
        extra_off = ifd_off + 2 + 12 * n_entries + 4
        extra = b""
        if ntiles == 1:
            e324 = (324, 4, 1, offs[0])
            e325 = (325, 4, 1, cnts[0])
        else:
            e324 = (324, 4, ntiles, extra_off)
            extra += struct.pack("<" + "I" * ntiles, *offs)
            e325 = (325, 4, ntiles, extra_off + len(extra))
            extra += struct.pack("<" + "I" * ntiles, *cnts)
        entries += [e324, e325, (339, 3, 1, 1)]
        out = struct.pack("<H", len(entries))
        for tag, ft, cnt, val in entries:
            if ft == 3 and cnt == 1:
                out += struct.pack("<HHIHH", tag, ft, cnt, val, 0)
            else:
                out += struct.pack("<HHII", tag, ft, cnt, val)
        out += struct.pack("<I", next_off) + extra
        return out

    # two passes: sizes first, then real offsets
    header_len = 8 + len(ghost)
    sizes = []
    for lv, (w, h, _r) in enumerate(levels):
        nt = len(tiles_per_level[lv])
        sizes.append(len(ifd_bytes(lv, w, h, nt, 0, 0, [0] * nt, [0] * nt)))
    ifd_offs = []
    pos = header_len
    for s in sizes:
        ifd_offs.append(pos)
        pos += s
    data_start = pos
    # data: overviews first (smallest last level first), like GDAL COG
    offs_per_level: list[list[int]] = [[] for _ in levels]
    blob = bytearray()
    for lv in reversed(range(len(levels))):
        for t in tiles_per_level[lv]:
            blob += struct.pack("<I", len(t))
            offs_per_level[lv].append(data_start + len(blob))
            blob += t + t[-4:]
    out = bytearray(b"II*\x00" + struct.pack("<I", ifd_offs[0]) + ghost)
    for lv, (w, h, _r) in enumerate(levels):
        nxt = ifd_offs[lv + 1] if lv + 1 < len(levels) else 0
        nt = len(tiles_per_level[lv])
        out += ifd_bytes(lv, w, h, nt, ifd_offs[lv], nxt, offs_per_level[lv],
                         [len(t) for t in tiles_per_level[lv]])
    assert len(out) == data_start
    out += blob
    if break_leader:
        o = offs_per_level[0][0]
        out[o - 4:o] = struct.pack("<I", 1)
    return bytes(out)


def _dominated(share: float) -> bytes:
    """1000-pixel synthetic tile whose code 1 covers exactly ceil(share*1000) pixels."""
    k = -(-int(round(share * 1000000)) // 1000)
    rest = 1000 - k
    return bytes([1] * k + [2] * (rest - 2 * (rest // 3)) + [3] * (rest // 3) + [4] * (rest // 3))


def cmd_selftest() -> None:
    def synth_raster(w: int, h: int, salt: int) -> bytes:
        r = bytearray(w * h)
        for y in range(h):
            for x in range(w):
                v = ((x // 37) * 3 + (y // 53) * 5 + salt + ((x * y) >> 9)) % 14
                r[y * w + x] = v
        return bytes(r)

    cases = [(1100, 2100), (1024, 1024), (2048, 1030), (1500, 1023)]
    for i, (w, h) in enumerate(cases):
        r = synth_raster(w, h, i)
        blob = make_synthetic_cog(w, h, r, pad_fill=255)
        dw, dh, out = decode(blob)
        assert (dw, dh) == (w, h) and out == r, f"round trip failed for {w}x{h}"
        lay = layout(blob, 0)
        for t in range(int(lay["across"]) * int(lay["down"])):
            x0, y0, cw, ch, crop = decode_tile_independent(blob, 0, t)
            for rr in range(ch):
                a = (y0 + rr) * w + x0
                assert out[a:a + cw] == crop[rr * cw:(rr + 1) * cw], "independent decoder mismatch"
        assert len(read_ifds(blob)) == 2, "overview IFD not chained"
    # rejection cases
    w, h = 1100, 1030
    r = synth_raster(w, h, 9)
    for kwargs, label in (({"break_leader": True}, "block leader"),
                          ({"compression": 5}, "compression"),
                          ({"predictor": 1}, "predictor")):
        try:
            decode(make_synthetic_cog(w, h, r, overview=False, **kwargs))
        except EdmFormatError:
            pass
        else:
            raise AssertionError(f"corrupt {label} was not rejected")
    blob = make_synthetic_cog(w, h, r, overview=False)
    try:
        decode(blob[: len(blob) - 100])
    except EdmFormatError:
        pass
    else:
        raise AssertionError("truncated file was not rejected")
    try:
        decode(blob[:8] + b"X" * 30 + blob[38:])
    except EdmFormatError:
        pass
    else:
        raise AssertionError("missing ghost header was not rejected")
    # policy: out-of-table value, dominance, few codes
    for bad, label in ((bytes([1] * 500 + [2] * 300 + [3] * 100 + [4] * 99 + [14]), "code 14"),
                       (_dominated(MAX_DOMINANT_SHARE), "dominance at the limit"),
                       (bytes([1] * 400 + [2] * 300 + [3] * 300), "3 codes")):
        try:
            policy_check("synthetic", bad)
        except EdmFormatError:
            pass
        else:
            raise AssertionError(f"policy did not reject {label}")
    try:
        policy_check("synthetic", _dominated(MAX_DOMINANT_SHARE) + bytes([2]))
    except EdmFormatError:
        raise AssertionError("policy rejected a share just below the limit")
    ok = policy_check("synthetic", bytes([1] * 700 + [4] * 150 + [9] * 100 + [11] * 50))
    assert ok["dominant_code"] == 1 and abs(ok["dominant_share"] - 0.7) < 1e-9
    print("selftest ok: synthetic COG round trips (4 shapes incl. edge tiles), independent decoder, "
          "6 rejection cases, policy checks")


def main(argv: list[str]) -> None:
    if not argv:
        raise SystemExit(__doc__)
    cmd = argv[0]
    if cmd == "selftest":
        cmd_selftest()
    elif cmd == "check":
        cmd_check(argv[3], int(argv[1]), int(argv[2]))
    elif cmd == "probe":
        cmd_probe(argv[1])
    elif cmd in ("build", "verify"):
        args = dict(zip(argv[1::2], argv[2::2]))
        fn = cmd_build if cmd == "build" else cmd_verify
        fn(args["--data-dir"], args["--recipe-dir"])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except EdmFormatError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
