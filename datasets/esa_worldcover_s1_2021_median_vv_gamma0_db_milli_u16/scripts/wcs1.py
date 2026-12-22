#!/usr/bin/env python3
"""ESA WorldCover S1 2021 v200 GAMMA0 median composite: VV band of overview IFD 2.

Subcommands
  check-header     validate one downloaded 128 KiB header against scripts/tiles.tsv
  check-downloads  validate every header + IFD-2 span (structure, leaders/trailers,
                   zlib lengths, a decoded centre tile) and write download_check.json
  build            decoder A: emit one raw little-endian uint16 3000x3000 VV raster
                   per tile, plus the sample index
  verify           decoder B (independent TIFF reader + predictor undo): re-derive
                   every sample, byte-compare, re-check policy, index and manifest

Pure standard library.  Network I/O is done by download.sh with curl.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import itertools
import json
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "esa_worldcover_s1_2021_median_vv_gamma0_db_milli_u16"
SERIES_ID = "esa_worldcover_s1_2021_vv_gamma0_db_milli_ifd2_u16"
BASE_URL = "https://esa-worldcover-s1.s3.eu-central-1.amazonaws.com/vvvhratio/2021"
RECIPE_DIR = Path(__file__).resolve().parent.parent
TILES_TSV = RECIPE_DIR / "scripts" / "tiles.tsv"

HEADER_BYTES = 131072
LEVEL_SIZES = [12000, 6000, 3000, 1500, 750]  # full resolution + 4 internal overviews
OVR = 2                                        # the emitted overview level
SIZE = LEVEL_SIZES[OVR]                        # 3000
TILE = 1024
SPP = 3                                        # VV, VH, VH/VV (chunky)
NT = (SIZE + TILE - 1) // TILE                 # 3 tiles per axis
TILE_RAW_BYTES = TILE * TILE * SPP * 2
VALUES = SIZE * SIZE
SAMPLE_BYTES = VALUES * 2

MAX_ZERO_SHARE = 0.20   # 0 = nodata; land tiles are chosen, so this is a guard
MAX_TOP_SHARE = 0.80    # any single value (including 0) covering >= 80% is fatal
MIN_DISTINCT = 200


def log(msg: str) -> None:
    print(msg, flush=True)


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def tile_url(tile: str) -> str:
    return f"{BASE_URL}/{tile[:3]}/ESA_WorldCover_10m_2021_v200_{tile}_S1VVVHratio.tif"


def tile_ul(tile: str) -> tuple[float, float]:
    """Upper-left (lon, lat) of a 1x1-degree tile named by its lower-left corner."""
    m = re.fullmatch(r"([NS])(\d\d)([EW])(\d\d\d)", tile)
    if not m:
        fail(f"bad tile name {tile}")
    lat = int(m.group(2)) * (1 if m.group(1) == "N" else -1)
    lon = int(m.group(4)) * (1 if m.group(3) == "E" else -1)
    return float(lon), float(lat + 1)


def load_tiles() -> list[dict]:
    lines = TILES_TSV.read_text().splitlines()
    head = lines[0].split("\t")
    out = []
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(head, line.split("\t")))
        for k in ("object_size", "ifd2_span_start", "ifd2_span_end", "ifd2_span_bytes"):
            row[k] = int(row[k])
        if row["ifd2_span_end"] - row["ifd2_span_start"] != row["ifd2_span_bytes"]:
            fail(f"tiles.tsv span mismatch for {row['tile']}")
        out.append(row)
    if len({r["tile"] for r in out}) != len(out):
        fail("duplicate tile in tiles.tsv")
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def paths(root: Path, tile: str) -> tuple[Path, Path]:
    dl = root / "downloads" / DATASET_ID
    return dl / "hdr" / f"{tile}.hdr", dl / "span" / f"{tile}.ifd2"


def sample_rel(tile: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{tile}_vv_ifd2_{SIZE}x{SIZE}.u16le.bin"


# --------------------------------------------------------------------------
# TIFF reader A (full tag table, all types)
# --------------------------------------------------------------------------
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {3: "H", 4: "I", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}


def read_ifds_a(buf: bytes) -> list[dict[int, object]]:
    if buf[:4] != b"II*\x00":
        fail("not a classic little-endian TIFF")
    off = struct.unpack_from("<I", buf, 4)[0]
    ifds = []
    seen = set()
    while off:
        if off in seen or len(ifds) > 16:
            fail("IFD loop")
        seen.add(off)
        if off + 2 > len(buf):
            fail(f"IFD at {off} beyond header buffer")
        n = struct.unpack_from("<H", buf, off)[0]
        if off + 2 + 12 * n + 4 > len(buf):
            fail(f"IFD at {off} beyond header buffer")
        tags: dict[int, object] = {}
        for i in range(n):
            tag, typ, cnt, val = struct.unpack_from("<HHII", buf, off + 2 + 12 * i)
            size = TYPE_SIZE[typ] * cnt
            pos = off + 2 + 12 * i + 8 if size <= 4 else val
            if pos + size > len(buf):
                fail(f"tag {tag} data beyond header buffer")
            raw = buf[pos:pos + size]
            if typ == 2:
                tags[tag] = raw.rstrip(b"\0").decode("latin-1")
            elif typ in TYPE_FMT:
                tags[tag] = list(struct.unpack("<%d%s" % (cnt, TYPE_FMT[typ]), raw))
            else:
                tags[tag] = raw
        ifds.append(tags)
        off = struct.unpack_from("<I", buf, off + 2 + 12 * n)[0]
    return ifds


def check_header(buf: bytes, trow: dict) -> dict:
    """Structural + semantic check of one header; returns the IFD-2 tile table."""
    tile = trow["tile"]
    if len(buf) != HEADER_BYTES:
        fail(f"{tile}: header is {len(buf)} bytes, want {HEADER_BYTES}")
    if hashlib.sha256(buf).hexdigest() != trow["header_sha256"]:
        fail(f"{tile}: header sha256 differs from pinned value")
    ghost = buf[8:400].decode("latin-1")
    for want in ("LAYOUT=IFDS_BEFORE_DATA", "BLOCK_ORDER=ROW_MAJOR",
                 "BLOCK_LEADER=SIZE_AS_UINT4", "BLOCK_TRAILER=LAST_4_BYTES_REPEATED"):
        if want not in ghost:
            fail(f"{tile}: COG structural metadata lacks {want}")
    ifds = read_ifds_a(buf)
    if len(ifds) != len(LEVEL_SIZES):
        fail(f"{tile}: {len(ifds)} IFDs, want {len(LEVEL_SIZES)}")
    for k, (t, s) in enumerate(zip(ifds, LEVEL_SIZES)):
        got = {
            "w": t[256][0], "h": t[257][0], "spp": t[277][0], "bps": t[258], "comp": t[259][0],
            "pred": t[317][0], "planar": t[284][0], "tw": t[322][0], "th": t[323][0],
            "sfmt": t.get(339, [1, 1, 1]),
        }
        want = {"w": s, "h": s, "spp": 3, "bps": [16, 16, 16], "comp": 8, "pred": 2,
                "planar": 1, "tw": TILE, "th": TILE, "sfmt": [1, 1, 1]}
        if got != want:
            fail(f"{tile}: IFD {k} layout {got} != {want}")
        if k > 0 and t.get(254, [0])[0] != 1:
            fail(f"{tile}: IFD {k} is not a reduced-resolution subfile")
        ntiles = ((s + TILE - 1) // TILE) ** 2
        if len(t[324]) != ntiles or len(t[325]) != ntiles:
            fail(f"{tile}: IFD {k} tile count")
    t0 = ifds[0]
    scale = t0[33550]
    if abs(scale[0] - 1 / 12000) > 1e-12 or abs(scale[1] - 1 / 12000) > 1e-12:
        fail(f"{tile}: pixel scale {scale}")
    lon, lat = tile_ul(tile)
    tp = t0[33922]
    if tp[:3] != [0.0, 0.0, 0.0] or abs(tp[3] - lon) > 1e-9 or abs(tp[4] - lat) > 1e-9:
        fail(f"{tile}: tiepoint {tp} != UL ({lon}, {lat})")
    if str(t0.get(42113, "")).strip() != "0":
        fail(f"{tile}: GDAL_NODATA is {t0.get(42113)!r}, want '0'")
    md = str(t0.get(42112, ""))
    for want in (
        "Band 1: VV, Band 2: VH, Band 3: VH/VV ratio",
        "Data is dB scaled",
        "CC-BY 4.0 - https://creativecommons.org/licenses/by/4.0/",
        f'<Item name="product_tile">{tile}</Item>',
        '<Item name="product_version">V2.0.0</Item>',
        '<Item name="time_start">2021-01-01T00:00:00Z</Item>',
        '<Item name="time_end">2021-12-31T23:59:59Z</Item>',
        '<Item name="OFFSET" sample="0" role="offset">-45</Item>',
        '<Item name="SCALE" sample="0" role="scale">0.00100000000000000002</Item>',
    ):
        if want not in md:
            fail(f"{tile}: GDAL metadata lacks {want!r}")
    t2 = ifds[OVR]
    offs, cnts = t2[324], t2[325]
    for k in range(len(offs) - 1):
        if offs[k + 1] - (offs[k] + cnts[k]) != 8:
            fail(f"{tile}: IFD-2 tiles {k},{k + 1} not separated by exactly trailer+leader (8 bytes)")
    start, end = offs[0] - 4, offs[-1] + cnts[-1] + 4
    if (start, end) != (trow["ifd2_span_start"], trow["ifd2_span_end"]):
        fail(f"{tile}: IFD-2 span {start}-{end} != pinned {trow['ifd2_span_start']}-{trow['ifd2_span_end']}")
    if end > trow["object_size"]:
        fail(f"{tile}: span beyond object end")
    return {"offs": offs, "cnts": cnts, "start": start, "end": end}


def split_span_a(span: bytes, lay: dict, tile: str) -> list[bytes]:
    """Cut the span into the 9 deflate payloads; check every GDAL leader/trailer."""
    if len(span) != lay["end"] - lay["start"]:
        fail(f"{tile}: span length {len(span)} != {lay['end'] - lay['start']}")
    out = []
    for off, cnt in zip(lay["offs"], lay["cnts"]):
        rel = off - lay["start"]
        if struct.unpack_from("<I", span, rel - 4)[0] != cnt:
            fail(f"{tile}: block leader at {off - 4} != byte count {cnt}")
        payload = span[rel:rel + cnt]
        if span[rel + cnt:rel + cnt + 4] != payload[-4:]:
            fail(f"{tile}: block trailer after {off} does not repeat the last 4 bytes")
        out.append(payload)
    return out


def inflate_a(payload: bytes, tile: str) -> array.array:
    raw = zlib.decompress(payload)
    if len(raw) != TILE_RAW_BYTES:
        fail(f"{tile}: tile inflates to {len(raw)} bytes, want {TILE_RAW_BYTES}")
    a = array.array("H")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def vv_rows_a(a: array.array, rows: int, cols: int, tile_w: int = TILE) -> list[array.array]:
    """Undo TIFF predictor 2 (stride SPP) for sample 0 only; crop to rows x cols."""
    out = []
    step = tile_w * SPP
    for r in range(rows):
        diffs = a[r * step:(r + 1) * step:SPP]          # sample-0 differences of row r
        acc = itertools.accumulate(diffs)                # per-sample cumulative sum
        out.append(array.array("H", (v & 0xFFFF for v in itertools.islice(acc, cols))))
    return out


def assemble_a(payloads: list[bytes], tile: str, size: int = SIZE, tile_w: int = TILE,
               inflate=None) -> array.array:
    nt = (size + tile_w - 1) // tile_w
    if len(payloads) != nt * nt:
        fail(f"{tile}: {len(payloads)} payloads, want {nt * nt}")
    inflate = inflate or (lambda p: inflate_a(p, tile))
    out = array.array("H")
    for ty in range(nt):
        rows = min(tile_w, size - ty * tile_w)
        dec = [vv_rows_a(inflate(payloads[ty * nt + tx]), rows, min(tile_w, size - tx * tile_w), tile_w)
               for tx in range(nt)]
        for r in range(rows):
            for tx in range(nt):
                out.extend(dec[tx][r])
    if len(out) != size * size:
        fail(f"{tile}: assembled {len(out)} values")
    return out


# --------------------------------------------------------------------------
# TIFF reader B / decoder B (independent: minimal tag lookup + explicit loop)
# --------------------------------------------------------------------------
def ifd_offsets_b(buf: bytes) -> list[int]:
    mv = memoryview(buf)
    if bytes(mv[0:4]) != b"II\x2a\x00":
        fail("B: bad TIFF magic")
    offs = []
    nxt = int.from_bytes(mv[4:8], "little")
    while nxt:
        offs.append(nxt)
        n = int.from_bytes(mv[nxt:nxt + 2], "little")
        nxt = int.from_bytes(mv[nxt + 2 + 12 * n:nxt + 6 + 12 * n], "little")
        if len(offs) > 16:
            fail("B: IFD chain too long")
    return offs


def tag_ints_b(buf: bytes, ifd: int, want: int) -> list[int]:
    n = int.from_bytes(buf[ifd:ifd + 2], "little")
    for entry in struct.iter_unpack("<HHI4s", buf[ifd + 2:ifd + 2 + 12 * n]):
        tag, typ, cnt, inline = entry
        if tag != want:
            continue
        width = {3: 2, 4: 4}[typ]
        if width * cnt <= 4:
            data = inline[:width * cnt]
        else:
            p = int.from_bytes(inline, "little")
            data = buf[p:p + width * cnt]
        return [int.from_bytes(data[i:i + width], "little") for i in range(0, width * cnt, width)]
    fail(f"B: tag {want} missing")
    return []


def decode_b(header: bytes, span: bytes, span_start: int, size: int = SIZE, tile_w: int = TILE,
             ovr: int = OVR) -> array.array:
    ifd = ifd_offsets_b(header)[ovr]
    if tag_ints_b(header, ifd, 256)[0] != size or tag_ints_b(header, ifd, 257)[0] != size:
        fail("B: overview size")
    if tag_ints_b(header, ifd, 277)[0] != SPP or tag_ints_b(header, ifd, 317)[0] != 2 \
            or tag_ints_b(header, ifd, 259)[0] != 8 or tag_ints_b(header, ifd, 284)[0] != 1 \
            or tag_ints_b(header, ifd, 322)[0] != tile_w:
        fail("B: layout")
    offs = tag_ints_b(header, ifd, 324)
    cnts = tag_ints_b(header, ifd, 325)
    nt = (size + tile_w - 1) // tile_w
    out = array.array("H", bytes(2 * size * size))
    row_len = tile_w * SPP
    for k, (off, cnt) in enumerate(zip(offs, cnts)):
        ty, tx = divmod(k, nt)
        rel = off - span_start
        d = zlib.decompressobj()
        raw = d.decompress(span[rel:rel + cnt]) + d.flush()
        if not d.eof or d.unused_data or len(raw) != tile_w * tile_w * SPP * 2:
            fail(f"B: tile {k} inflate")
        a = array.array("H", raw)
        if sys.byteorder != "little":
            a.byteswap()
        rows = min(tile_w, size - ty * tile_w)
        cols = min(tile_w, size - tx * tile_w)
        for r in range(rows):
            src = r * row_len
            dst = (ty * tile_w + r) * size + tx * tile_w
            acc = 0
            for c in range(cols):
                acc = (acc + a[src + SPP * c]) & 0xFFFF
                out[dst + c] = acc
    return out


# --------------------------------------------------------------------------
# value policy
# --------------------------------------------------------------------------
def stats_of(vals: array.array) -> dict:
    cnt = collections.Counter(vals)
    n = len(vals)
    zero = cnt.get(0, 0)
    top_val, top_n = cnt.most_common(1)[0]
    nz = [v for v in cnt if v]
    return {
        "value_count": n,
        "distinct_values": len(cnt),
        "zero_count": zero,
        "zero_share": round(zero / n, 6),
        "top_value": top_val,
        "top_value_share": round(top_n / n, 6),
        "min": min(cnt),
        "max": max(cnt),
        "min_nonzero": min(nz) if nz else None,
    }


def enforce_policy(tile: str, st: dict) -> None:
    if st["distinct_values"] < 2:
        fail(f"{tile}: constant raster")
    if st["zero_share"] > MAX_ZERO_SHARE:
        fail(f"{tile}: nodata (0) share {st['zero_share']} > {MAX_ZERO_SHARE}")
    if st["top_value_share"] >= MAX_TOP_SHARE:
        fail(f"{tile}: value {st['top_value']} covers {st['top_value_share']} >= {MAX_TOP_SHARE}")
    if st["distinct_values"] < MIN_DISTINCT:
        fail(f"{tile}: only {st['distinct_values']} distinct values")


def vv_bytes(vals: array.array) -> bytes:
    if sys.byteorder != "little":
        vals = array.array("H", vals)
        vals.byteswap()
    return vals.tobytes()


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------
def tile_row(tiles: list[dict], tile: str) -> dict:
    for t in tiles:
        if t["tile"] == tile:
            return t
    fail(f"tile {tile} not in tiles.tsv")
    return {}


def cmd_check_header(args) -> None:
    trow = tile_row(load_tiles(), args.tile)
    lay = check_header(Path(args.header).read_bytes(), trow)
    log(f"header ok tile={args.tile} span={lay['start']}-{lay['end']}")


def check_registry_yaml(path: Path) -> None:
    text = path.read_text(errors="replace")
    for want in ('License: "CC-BY 4.0"', "arn:aws:s3:::esa-worldcover-s1",
                 "GAMMA0 yearly median composite"):
        if want not in text:
            fail(f"AWS registry entry lacks {want!r}")


def cmd_check_downloads(args) -> None:
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    check_registry_yaml(dl / "esa-worldcover-vito-composites.yaml")
    tiles = load_tiles()
    report = {"dataset_id": DATASET_ID, "tiles": {}}
    for trow in tiles:
        tile = trow["tile"]
        hdr_p, span_p = paths(root, tile)
        lay = check_header(hdr_p.read_bytes(), trow)
        span = span_p.read_bytes()
        digest = hashlib.sha256(span).hexdigest()
        if trow["span_sha256"] not in ("", "-") and digest != trow["span_sha256"]:
            fail(f"{tile}: span sha256 {digest} != pinned {trow['span_sha256']}")
        payloads = split_span_a(span, lay, tile)
        for p in payloads:
            inflate_a(p, tile)
        centre = vv_rows_a(inflate_a(payloads[4], tile), TILE, TILE)
        flat = array.array("H")
        for row in centre:
            flat.extend(row)
        st = stats_of(flat)
        if st["distinct_values"] < MIN_DISTINCT or st["zero_share"] > 0.5:
            fail(f"{tile}: centre IFD-2 tile looks degenerate: {st}")
        report["tiles"][tile] = {
            "url": tile_url(tile), "etag": trow["etag"], "object_size": trow["object_size"],
            "header_sha256": trow["header_sha256"], "span_start": lay["start"], "span_end": lay["end"],
            "span_sha256": digest, "centre_tile_vv": st,
        }
        log(f"download ok tile={tile} span_bytes={len(span)} sha256={digest} centre_distinct={st['distinct_values']} centre_zero={st['zero_share']}")
    (dl / "download_check.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    log(f"checked {len(tiles)} tiles")


def load_download_check(root: Path) -> dict:
    p = root / "downloads" / DATASET_ID / "download_check.json"
    if not p.exists():
        fail("download_check.json missing; run download.sh")
    return json.loads(p.read_text())["tiles"]


def load_manifest_series(path: Path) -> dict:
    man = tomllib.loads(path.read_text())
    for s in man["series"]:
        if s["id"] == SERIES_ID:
            return s
    fail("series missing from manifest")
    return {}


def index_row(trow: dict, st: dict, sha: str, span_sha: str) -> dict:
    lon, lat = tile_ul(trow["tile"])
    row = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(trow["tile"]),
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": SAMPLE_BYTES,
        "value_count": VALUES,
        "shape": [SIZE, SIZE],
        "axes": ["lat_row_north_to_south", "lon_col_west_to_east"],
        "tile": trow["tile"],
        "region": trow["region"],
        "ul_lon": lon,
        "ul_lat": lat,
        "pixel_size_deg": 4 / 12000,
        "source_url": tile_url(trow["tile"]),
        "source_etag": trow["etag"],
        "source_overview_ifd": OVR,
        "source_span_sha256": span_sha,
        "db_scale": 0.001,
        "db_offset": -45.0,
        "nodata_value": 0,
        "sha256": sha,
    }
    row.update({k: st[k] for k in ("distinct_values", "zero_count", "zero_share", "top_value",
                                    "top_value_share", "min", "max", "min_nonzero")})
    return row


def cmd_build(args) -> None:
    root = Path(args.data_root)
    tiles = load_tiles()
    checked = load_download_check(root)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    rows, ingest = [], {}
    for trow in tiles:
        tile = trow["tile"]
        hdr_p, span_p = paths(root, tile)
        lay = check_header(hdr_p.read_bytes(), trow)
        span = span_p.read_bytes()
        span_sha = hashlib.sha256(span).hexdigest()
        if span_sha != checked[tile]["span_sha256"]:
            fail(f"{tile}: span changed since download check")
        if trow["span_sha256"] not in ("", "-") and span_sha != trow["span_sha256"]:
            fail(f"{tile}: span sha256 != pinned")
        vals = assemble_a(split_span_a(span, lay, tile), tile)
        st = stats_of(vals)
        enforce_policy(tile, st)
        data = vv_bytes(vals)
        sha = hashlib.sha256(data).hexdigest()
        tmp = root / (sample_rel(tile) + ".part")
        tmp.write_bytes(data)
        tmp.rename(root / sample_rel(tile))
        rows.append(index_row(trow, st, sha, span_sha))
        ingest[tile] = st
        log(f"built tile={tile} region={trow['region']} distinct={st['distinct_values']} zero={st['zero_share']} "
            f"top={st['top_value_share']} min_nz={st['min_nonzero']} max={st['max']}")
    idx_dir = root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    with (idx_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    filt = root / "filtered" / DATASET_ID
    filt.mkdir(parents=True, exist_ok=True)
    (filt / "ingest_stats.json").write_text(json.dumps(ingest, indent=2, sort_keys=True) + "\n")
    s = load_manifest_series(Path(args.manifest))
    total = SAMPLE_BYTES * len(rows)
    log(f"samples={len(rows)} total_bytes={total}")
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest declares {s['sample_count']} samples / {s['total_size_bytes']} bytes; realized {len(rows)} / {total}")


def cmd_verify(args) -> None:
    root = Path(args.data_root)
    tiles = load_tiles()
    checked = load_download_check(root)
    idx = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if [r["tile"] for r in idx] != [t["tile"] for t in tiles]:
        fail("index rows do not match tiles.tsv order")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    expected = {Path(sample_rel(t["tile"])).name for t in tiles}
    present = {p.name for p in out_dir.iterdir()}
    if present != expected:
        fail(f"sample dir mismatch: extra={sorted(present - expected)} missing={sorted(expected - present)}")
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    digests = set()
    for trow, row in zip(tiles, idx):
        tile = trow["tile"]
        for k in required:
            if k not in row:
                fail(f"{tile}: index lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row["sample_size_bytes"], row["value_count"]) != \
                (DATASET_ID, SERIES_ID, "uint", 16, "little", 2, SAMPLE_BYTES, VALUES):
            fail(f"{tile}: index row fields")
        hdr_p, span_p = paths(root, tile)
        header = hdr_p.read_bytes()
        if hashlib.sha256(header).hexdigest() != trow["header_sha256"]:
            fail(f"{tile}: header sha256")
        span = span_p.read_bytes()
        span_sha = hashlib.sha256(span).hexdigest()
        if span_sha != checked[tile]["span_sha256"] or span_sha != row["source_span_sha256"]:
            fail(f"{tile}: span sha256 mismatch")
        if trow["span_sha256"] not in ("", "-") and span_sha != trow["span_sha256"]:
            fail(f"{tile}: span sha256 != pinned")
        vals = decode_b(header, span, trow["ifd2_span_start"])
        ref = vv_bytes(vals)
        sample = (root / row["sample_path"]).read_bytes()
        if len(sample) != SAMPLE_BYTES or sample != ref:
            fail(f"{tile}: sample bytes differ from independent decode B")
        sha = hashlib.sha256(sample).hexdigest()
        if sha != row["sha256"]:
            fail(f"{tile}: sample sha256 != index")
        if sha in digests:
            fail(f"{tile}: duplicate sample content")
        digests.add(sha)
        st = stats_of(vals)
        enforce_policy(tile, st)
        for k in ("distinct_values", "zero_count", "top_value", "min", "max", "min_nonzero"):
            if st[k] != row[k]:
                fail(f"{tile}: index {k}={row[k]} but recomputed {st[k]}")
        log(f"verified tile={tile} sha256={sha[:16]} distinct={st['distinct_values']} zero={st['zero_share']}")
    s = load_manifest_series(Path(args.manifest))
    total = SAMPLE_BYTES * len(idx)
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != total:
        fail("manifest totals differ from realized output")
    log(f"verify ok samples={len(idx)} total_bytes={total}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-header")
    p.add_argument("--tile", required=True)
    p.add_argument("--header", required=True)
    for name in ("check-downloads", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", default=str(RECIPE_DIR / "manifest.toml"))
    args = ap.parse_args()
    {"check-header": cmd_check_header, "check-downloads": cmd_check_downloads,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
