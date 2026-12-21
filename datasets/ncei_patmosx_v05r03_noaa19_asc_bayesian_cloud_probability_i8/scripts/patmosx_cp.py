#!/usr/bin/env python3
"""PATMOS-x v05r03 NOAA-19 ascending `cloud_probability` range planner and decoder.

Pure standard library. No network I/O: download.sh fetches byte ranges with curl
and this module only reads what curl stored.

Local layout per granule (``<download_dir>/<file name>.ranges/``)::

    <start>-<end>.bin     bytes [start, end] (inclusive, HTTP Range semantics)

The ranges are pasted into a zero-filled image of the full pinned file size.
Every read made while parsing is checked against the set of covered byte
ranges (``CoveredH5``), so a zero-padded gap can never be mistaken for data:

* every signature, checksummed block, fractal-heap direct block and global
  heap collection read by h5lite must be covered;
* the version-1 B-tree chunk index nodes (not checksummed in HDF5) must be
  covered over their full extent;
* every chunk's stored bytes must be covered.

Subcommands
  selftest                      synthetic tests (no files needed)
  plan --sources S --dir D --name N
                                print the next byte ranges to fetch as
                                ``need <start> <end>`` lines, or ``complete``
  check --sources S --dir D --name N
                                full decode + attribute/structure/profile check
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import os
import re
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402

DATASET_ID = "ncei_patmosx_v05r03_noaa19_asc_bayesian_cloud_probability_i8"
VARIABLE = "cloud_probability"
NY, NX = 1800, 3600
CHUNK = 361
CHUNK_BYTES = CHUNK * CHUNK
ROW_OFFSETS = tuple(range(0, NY, CHUNK))  # 0, 361, ..., 1444 (5 tile rows)
COL_OFFSETS = tuple(range(0, NX, CHUNK))  # 0, 361, ..., 3249 (10 tile cols)
N_CHUNKS = len(ROW_OFFSETS) * len(COL_OFFSETS)  # 50
FILL = -128
GRID_BYTES = NY * NX
# HDF5 datatype message: fixed-point v1, little-endian, signed, 1 byte, offset 0, precision 8.
INT8_DATATYPE = bytes.fromhex("100800000100000000000800")
FILTER_SHUFFLE = 2
FILTER_DEFLATE = 1
LICENSE_TEXT = "No constraints on data access or use."
INITIAL_PREFIX = 1 << 20  # first range always fetched: bytes [0, 1 MiB)
METADATA_STEP = 1 << 20  # extra metadata ranges are fetched 1 MiB at a time
BTREE_FETCH = 8192
MERGE_GAP = 256 * 1024  # chunk ranges closer than this are fetched in one request
MAX_TOP_SHARE = 0.80  # fatal if one stored code covers >= 80 % of a grid
MAX_FILL_FRACTION = 0.50
MIN_DISTINCT = 200
RANGE_RE = re.compile(r"^(\d+)-(\d+)\.bin$")


class Uncovered(Exception):
    """A read touched bytes that were not fetched."""

    def __init__(self, start: int, end: int, what: str):
        super().__init__(f"{what}: bytes [{start}, {end}) not fetched")
        self.start, self.end, self.what = start, end, what


class CheckError(ValueError):
    pass


# --------------------------------------------------------------- sparse image
class SparseImage:
    """Zero-filled full-size buffer plus a sorted list of covered [start, end) intervals."""

    def __init__(self, size: int):
        self.size = size
        self.buf = bytearray(size)
        self.cov: list[tuple[int, int]] = []

    def add(self, start: int, data: bytes) -> None:
        end = start + len(data)
        if start < 0 or end > self.size or not data:
            raise CheckError(f"range [{start}, {end}) outside file of {self.size} bytes")
        # Overlapping bytes must agree.
        for a, b in self.cov:
            lo, hi = max(a, start), min(b, end)
            if lo < hi and self.buf[lo:hi] != data[lo - start:hi - start]:
                raise CheckError(f"overlapping ranges disagree in [{lo}, {hi})")
        self.buf[start:end] = data
        merged = []
        for a, b in sorted(self.cov + [(start, end)]):
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
        self.cov = merged

    def covered(self, start: int, end: int) -> bool:
        if start < 0 or end > self.size or end < start:
            return False
        for a, b in self.cov:
            if a <= start and end <= b:
                return True
        return False

    def require(self, start: int, end: int, what: str) -> None:
        if start < 0 or end > self.size or end < start:
            raise CheckError(f"{what}: extent [{start}, {end}) outside file")
        if not self.covered(start, end):
            raise Uncovered(start, end, what)

    def covered_bytes(self) -> int:
        return sum(b - a for a, b in self.cov)


class CoveredH5(h5lite.H5File):
    """h5lite reader that refuses to read bytes that were not fetched."""

    def __init__(self, img: SparseImage):
        self.img = img
        img.require(0, 96, "superblock")
        super().__init__(img.buf)

    def _checksum(self, start: int, end: int, what: str) -> None:
        self.img.require(start, end + 4, what)
        super()._checksum(start, end, what)

    def _signature(self, addr: int, signature: bytes) -> None:
        if addr == h5lite.UNDEF:
            raise h5lite.H5Error(f"undefined address for {signature!r}")
        self.img.require(addr, addr + 32, f"{signature.decode()} block header")
        super()._signature(addr, signature)

    def _direct_block(self, heap: dict, addr: int, expected_offset: int, size: int):
        self.img.require(addr, addr + size, "fractal heap direct block")
        return super()._direct_block(heap, addr, expected_offset, size)

    def global_heap_object(self, addr: int, index: int) -> bytes:
        self.img.require(addr, addr + 16, "global heap header")
        size = struct.unpack_from("<Q", self.raw, addr + 8)[0]
        self.img.require(addr, addr + size, "global heap collection")
        return super().global_heap_object(addr, index)


# -------------------------------------------------------------- local ranges
def load_sources(path: Path) -> dict[str, dict]:
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    out = {}
    for row in rows:
        row["size"] = int(row["size"])
        out[row["name"]] = row
    if not out:
        raise CheckError("sources.tsv is empty")
    return out


def range_files(rdir: Path) -> list[tuple[int, int, Path]]:
    out = []
    if rdir.is_dir():
        for p in sorted(rdir.iterdir()):
            m = RANGE_RE.match(p.name)
            if not m:
                continue
            start, end = int(m.group(1)), int(m.group(2))
            if p.stat().st_size != end - start + 1:
                raise CheckError(f"{p} has {p.stat().st_size} bytes, name says {end - start + 1}")
            out.append((start, end, p))
    return out


def load_image(rdir: Path, size: int) -> SparseImage:
    img = SparseImage(size)
    for start, end, path in range_files(rdir):
        if end >= size:
            raise CheckError(f"{path.name} ends past the pinned file size {size}")
        img.add(start, path.read_bytes())
    return img


def merge_ranges(ranges: list[tuple[int, int]], gap: int) -> list[tuple[int, int]]:
    """Merge half-open [start, end) ranges whose distance is <= gap."""
    out: list[tuple[int, int]] = []
    for a, b in sorted(ranges):
        if out and a - out[-1][1] <= gap:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


# ---------------------------------------------------------------- HDF5 parts
def chunk_btree(img: SparseImage, addr: int, rank: int) -> list[tuple[int, int, tuple[int, ...], int]]:
    """Leaf entries (stored size, filter mask, offsets, address) of a v1 chunk B-tree.

    Every node must be fully covered; raises Uncovered otherwise.
    """
    raw = img.buf
    key_size = 8 + 8 * rank
    out: list[tuple[int, int, tuple[int, ...], int]] = []
    seen: set[int] = set()

    def visit(node: int, expected_level: int | None) -> None:
        if node in seen:
            raise CheckError("chunk B-tree loop")
        seen.add(node)
        img.require(node, node + 24, "chunk B-tree node header")
        if raw[node:node + 4] != b"TREE" or raw[node + 4] != 1:
            raise CheckError(f"no raw-data chunk B-tree node at {node}")
        level = raw[node + 5]
        if expected_level is not None and level != expected_level:
            raise CheckError("chunk B-tree level mismatch")
        used = struct.unpack_from("<H", raw, node + 6)[0]
        if used == 0 or used > 4096:
            raise CheckError(f"chunk B-tree node at {node} has {used} entries")
        img.require(node, node + 24 + used * (key_size + 8) + key_size, "chunk B-tree node body")
        pos = node + 24
        children = []
        for _ in range(used):
            size, mask = struct.unpack_from("<II", raw, pos)
            offsets = struct.unpack_from(f"<{rank}Q", raw, pos + 8)
            child = struct.unpack_from("<Q", raw, pos + key_size)[0]
            pos += key_size + 8
            if level == 0:
                out.append((size, mask, offsets, child))
            else:
                children.append(child)
        for child in children:
            visit(child, level - 1)

    visit(addr, None)
    return out


def _attr_float(attrs: dict, key: str) -> float:
    value = attrs.get(key)
    if not isinstance(value, list) or len(value) != 1:
        raise CheckError(f"attribute {key} missing or not scalar: {value!r}")
    return float(value[0])


def check_metadata(h5: CoveredH5, row: dict, index: str = "name") -> dict:
    """Validate global attributes and the cloud_probability dataset; return its description."""
    name = row["name"]
    ymd = row["date"]
    links = h5.links(h5.root_addr, index=index)
    if VARIABLE not in links:
        raise CheckError(f"{name}: no root link {VARIABLE}")
    ga = h5.attributes(h5.root_addr)
    expected = {
        "platform": "NOAA-19",
        "sensor": "AVHRR/3",
        "DATA_NODE": "asc",
        "product_version": "v05r03",
        "license": LICENSE_TEXT,
        "id": name.lower(),
        "time_coverage_start": f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}T00:00:00Z",
        "time_coverage_end": f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}T23:59:59Z",
        "naming_authority": "gov.noaa.ncdc",
        "spatial_resolution": "0.1 x 0.1 degree equal-angle grid",
    }
    for key, want in expected.items():
        got = ga.get(key)
        if isinstance(got, str):
            got = got.strip()
        if got != want:
            raise CheckError(f"{name}: global attribute {key}={got!r}, expected {want!r}")
    if not str(ga.get("date_created", "")).startswith("2017-06-03"):
        raise CheckError(f"{name}: date_created {ga.get('date_created')!r} is not 2017-06-03")
    if ga.get("geospatial_lat_number") != [1800] or ga.get("geospatial_lon_number") != [3600]:
        raise CheckError(f"{name}: unexpected grid size attributes")
    if "Bayesian" not in str(ga.get("CLOUD_MASK_VERSION", "")) and "bayes" not in str(
        ga.get("NAIVE_BAYESIAN_CLOUD_MASK_NAME", "")
    ):
        raise CheckError(f"{name}: no naive Bayesian cloud mask provenance attribute")
    addr = links[VARIABLE]
    ds = h5.dataset(addr)
    if ds["shape"] != (1, NY, NX):
        raise CheckError(f"{name}: shape {ds['shape']}")
    if ds["datatype"] != INT8_DATATYPE:
        raise CheckError(f"{name}: datatype {ds['datatype'].hex()} is not little-endian signed int8")
    if ds["layout_class"] != 2 or tuple(ds["chunk_dims"]) != (1, CHUNK, CHUNK, 1):
        raise CheckError(f"{name}: layout {ds['layout_class']} chunks {ds.get('chunk_dims')}")
    filters = [f[0] for f in ds["filters"]]
    if filters != [FILTER_SHUFFLE, FILTER_DEFLATE]:
        raise CheckError(f"{name}: filter pipeline {ds['filters']}")
    if ds["filters"][0][2] not in ((1,), ()):
        raise CheckError(f"{name}: shuffle element size {ds['filters'][0][2]} != 1")
    va = h5.attributes(addr)
    if abs(_attr_float(va, "scale_factor") - 1.0 / 254.0) > 1e-8:
        raise CheckError(f"{name}: scale_factor {va.get('scale_factor')}")
    if _attr_float(va, "add_offset") != 0.5:
        raise CheckError(f"{name}: add_offset {va.get('add_offset')}")
    if va.get("_FillValue") != [FILL] or va.get("valid_range") != [-127, 127]:
        raise CheckError(f"{name}: fill/valid range {va.get('_FillValue')} {va.get('valid_range')}")
    if "Bayesian cloud mask" not in str(va.get("long_name", "")):
        raise CheckError(f"{name}: long_name {va.get('long_name')!r}")
    ds["attrs"] = va
    ds["n_global_attrs"] = len(ga)
    return ds


def expected_offsets() -> set[tuple[int, int, int, int]]:
    return {(0, r, c, 0) for r in ROW_OFFSETS for c in COL_OFFSETS}


def check_chunk_entries(name: str, entries, size: int) -> None:
    offs = [e[2] for e in entries]
    if len(entries) != N_CHUNKS or set(offs) != expected_offsets():
        raise CheckError(f"{name}: chunk index has {len(entries)} entries / unexpected offsets")
    spans = sorted((e[3], e[3] + e[0]) for e in entries)
    for (a, b), (c, _d) in zip(spans, spans[1:]):
        if c < b:
            raise CheckError(f"{name}: chunks overlap at {c}")
    for stored, _mask, _o, addr in entries:
        if stored <= 0 or stored > 4 * CHUNK_BYTES or addr + stored > size:
            raise CheckError(f"{name}: implausible chunk extent {addr}+{stored}")


def decode_chunk(stored: bytes, mask: int) -> bytes:
    """Reverse shuffle(index 0) + deflate(index 1), honouring the chunk filter mask."""
    data = stored
    if not mask & 0x2:  # deflate applied
        data = zlib.decompress(data)
    # Filter index 0 (shuffle) on 1-byte elements is the identity, whatever the mask says.
    if mask & ~0x3:
        raise CheckError(f"filter mask {mask:#x} flags filters beyond the 2-entry pipeline")
    if len(data) != CHUNK_BYTES:
        raise CheckError(f"chunk inflates to {len(data)} bytes, expected {CHUNK_BYTES}")
    return data


def stitch(tiles: dict[tuple[int, int], bytes]) -> bytes:
    """Paste 361x361 tiles (keyed by row/col offset) into the 1800x3600 grid, clipping edges."""
    grid = bytearray(GRID_BYTES)
    for (r0, c0), tile in tiles.items():
        h = min(CHUNK, NY - r0)
        w = min(CHUNK, NX - c0)
        for i in range(h):
            dst = (r0 + i) * NX + c0
            src = i * CHUNK
            grid[dst:dst + w] = tile[src:src + w]
    return bytes(grid)


def profile(grid: bytes) -> dict:
    counts = {}
    # bytes.count per code is fast in C.
    for code in range(256):
        n = grid.count(bytes((code,)))
        if n:
            counts[code] = n
    total = len(grid)
    fill = counts.get(FILL & 0xFF, 0)
    top_code, top_n = max(counts.items(), key=lambda kv: kv[1])
    signed = sorted(c - 256 if c >= 128 else c for c in counts)
    valid = [c for c in signed if c != FILL]
    return {
        "value_count": total,
        "fill_count": fill,
        "fill_fraction": fill / total,
        "distinct": len(counts),
        "top_code": top_code - 256 if top_code >= 128 else top_code,
        "top_share": top_n / total,
        "min": signed[0],
        "max": signed[-1],
        "valid_min": valid[0] if valid else None,
        "valid_max": valid[-1] if valid else None,
        "share_126": counts.get(126, 0) / total,
        "sha256": hashlib.sha256(grid).hexdigest(),
    }


def check_profile(name: str, prof: dict) -> None:
    if prof["fill_fraction"] > MAX_FILL_FRACTION:
        raise CheckError(f"{name}: fill fraction {prof['fill_fraction']:.3f} > {MAX_FILL_FRACTION}")
    if prof["top_share"] >= MAX_TOP_SHARE:
        raise CheckError(f"{name}: code {prof['top_code']} covers {prof['top_share']:.3f} >= {MAX_TOP_SHARE}")
    if prof["distinct"] < MIN_DISTINCT:
        raise CheckError(f"{name}: only {prof['distinct']} distinct codes")
    if prof["valid_min"] is None or prof["valid_min"] > -120 or prof["valid_max"] < 120:
        raise CheckError(f"{name}: valid range {prof['valid_min']}..{prof['valid_max']} too narrow")


# ------------------------------------------------------------------ planning
def plan(img: SparseImage, row: dict) -> list[tuple[int, int]]:
    """Half-open ranges still needed, or [] when the granule is complete."""
    size = img.size
    if not img.covered(0, INITIAL_PREFIX):
        return [(0, min(INITIAL_PREFIX, size))]
    try:
        h5 = CoveredH5(img)
        ds = check_metadata(h5, row)
    except Uncovered as exc:
        start = exc.start - exc.start % 65536
        return [(start, min(size, max(exc.end, start + METADATA_STEP)))]
    try:
        entries = chunk_btree(img, ds["chunk_btree"], 4)
    except Uncovered as exc:
        return [(exc.start, min(size, max(exc.end, exc.start + BTREE_FETCH)))]
    check_chunk_entries(row["name"], entries, size)
    missing = [(addr, addr + stored) for stored, _m, _o, addr in entries if not img.covered(addr, addr + stored)]
    return merge_ranges(missing, MERGE_GAP)


def decode_granule(rdir: Path, row: dict, index: str = "name") -> tuple[bytes, dict, dict]:
    img = load_image(rdir, row["size"])
    h5 = CoveredH5(img)
    ds = check_metadata(h5, row, index=index)
    entries = chunk_btree(img, ds["chunk_btree"], 4)
    check_chunk_entries(row["name"], entries, row["size"])
    tiles = {}
    masks = set()
    for stored, mask, offs, addr in entries:
        img.require(addr, addr + stored, f"chunk {offs}")
        tiles[(offs[1], offs[2])] = decode_chunk(bytes(img.buf[addr:addr + stored]), mask)
        masks.add(mask)
    grid = stitch(tiles)
    prof = profile(grid)
    check_profile(row["name"], prof)
    info = {
        "chunk_btree": ds["chunk_btree"],
        "chunk_stored_bytes": sum(e[0] for e in entries),
        "filter_masks": sorted(masks),
        "fetched_bytes": img.covered_bytes(),
        "checked_blocks": h5.checked_blocks,
    }
    return grid, prof, info


# ------------------------------------------------------------------ selftest
def selftest() -> None:
    # Sparse image coverage and overlap agreement.
    img = SparseImage(1000)
    img.add(0, b"a" * 100)
    img.add(100, b"b" * 50)
    assert img.cov == [(0, 150)]
    assert img.covered(10, 150) and not img.covered(10, 151)
    img.add(140, b"b" * 10)
    try:
        img.add(90, b"x" * 20)
        raise AssertionError("disagreeing overlap accepted")
    except CheckError:
        pass
    try:
        img.require(500, 510, "probe")
        raise AssertionError("uncovered read accepted")
    except Uncovered as exc:
        assert (exc.start, exc.end) == (500, 510)
    # Range merging.
    assert merge_ranges([(10, 20), (0, 5), (25, 30), (100, 110)], 5) == [(0, 30), (100, 110)]
    # Stitch: clip edge tiles; each tile filled with a position code.
    tiles = {}
    for ri, r0 in enumerate(ROW_OFFSETS):
        for ci, c0 in enumerate(COL_OFFSETS):
            t = bytearray(CHUNK_BYTES)
            for i in range(CHUNK):
                for j in (0, 350, CHUNK - 1):
                    t[i * CHUNK + j] = (ri * 10 + ci + i + j) & 0xFF
                t[i * CHUNK + 5] = (r0 + i) % 251
            tiles[(r0, c0)] = bytes(t)
    grid = stitch(tiles)
    assert len(grid) == GRID_BYTES
    assert grid[0] == 0 and grid[3599] == (9 + 350) & 0xFF  # tile (0,9) column j=350 is x=3599
    for y in (0, 360, 361, 1443, 1444, 1799):
        r0 = y - y % CHUNK
        assert grid[y * NX + 5] == y % 251, y
        assert grid[y * NX + 3249] == ((r0 // CHUNK) * 10 + 9 + (y - r0)) & 0xFF
        assert grid[y * NX + 3599] == ((r0 // CHUNK) * 10 + 9 + (y - r0) + 350) & 0xFF
        assert grid[y * NX + 3248] == ((r0 // CHUNK) * 10 + 8 + (y - r0) + 360) & 0xFF
    # The last stored column (j=360) of the right edge tile is clipped away: x=3609 does not exist.
    # Chunk decode with masks.
    raw = bytes(range(256)) * (CHUNK_BYTES // 256) + bytes(CHUNK_BYTES % 256)
    assert decode_chunk(zlib.compress(raw, 3), 0) == raw
    assert decode_chunk(zlib.compress(raw, 3), 1) == raw  # shuffle skipped: identity anyway
    assert decode_chunk(raw, 2) == raw  # deflate skipped
    for bad, mask in ((zlib.compress(raw[:-1]), 0), (raw, 0), (zlib.compress(raw), 4)):
        try:
            decode_chunk(bad, mask)
            raise AssertionError("bad chunk accepted")
        except (CheckError, zlib.error):
            pass
    # v1 B-tree parsing on a synthetic two-level tree with coverage enforcement.
    rank = 4
    entries = [(100 + i, 0, (0, r, c, 0), 8000 + 200 * i) for i, (r, c) in
               enumerate((r, c) for r in ROW_OFFSETS for c in COL_OFFSETS)]

    def node(level, items, final):
        out = bytearray(b"TREE" + bytes([1, level]) + struct.pack("<H", len(items)) + struct.pack("<QQ", h5lite.UNDEF, h5lite.UNDEF))
        for size, mask, offs, child in items:
            out += struct.pack("<II", size, mask) + struct.pack("<4Q", *offs) + struct.pack("<Q", child)
        out += struct.pack("<II", 0, 0) + struct.pack("<4Q", *final)
        return bytes(out)

    leaf_a = node(0, entries[:30], (0, 0, 0, 0))
    leaf_b = node(0, entries[30:], (0, 0, 0, 0))
    root = node(1, [(0, 0, entries[0][2], 2000), (0, 0, entries[30][2], 4000)], (0, 0, 0, 0))
    img = SparseImage(20000)
    img.add(1000, root)
    img.add(2000, leaf_a)
    try:
        chunk_btree(img, 1000, rank)
        raise AssertionError("uncovered leaf accepted")
    except Uncovered as exc:
        assert exc.start == 4000
    img.add(4000, leaf_b[:100])
    try:
        chunk_btree(img, 1000, rank)
        raise AssertionError("partially covered leaf accepted")
    except Uncovered:
        pass
    img.add(4100, leaf_b[100:])
    got = chunk_btree(img, 1000, rank)
    assert got == entries, "B-tree entries differ"
    check_chunk_entries("synthetic", got, 20000)
    try:
        check_chunk_entries("synthetic", got[:-1], 20000)
        raise AssertionError("short chunk index accepted")
    except CheckError:
        pass
    # Profile thresholds.
    flat = bytes([126]) * GRID_BYTES
    try:
        check_profile("flat", profile(flat))
        raise AssertionError("constant grid accepted")
    except CheckError:
        pass
    mixed = bytes((i * 7919) % 255 for i in range(GRID_BYTES // 1000)) * 1000
    prof = profile(mixed)
    check_profile("mixed", prof)
    assert prof["value_count"] == GRID_BYTES
    print("selftest ok")


# ----------------------------------------------------------------------- cli
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("selftest", "plan", "check"))
    ap.add_argument("--sources")
    ap.add_argument("--dir")
    ap.add_argument("--name")
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
        return 0
    row = load_sources(Path(args.sources))[args.name]
    rdir = Path(args.dir)
    try:
        if args.cmd == "plan":
            img = load_image(rdir, row["size"])
            need = plan(img, row)
            if not need:
                print("complete")
            for a, b in need:
                print(f"need {a} {b - 1}")
            return 0
        grid, prof, info = decode_granule(rdir, row)
    except (CheckError, h5lite.H5Error, Uncovered, zlib.error) as exc:
        print(f"FAIL {args.name}: {exc}", file=sys.stderr)
        return 2
    print(
        f"ok {args.name} fetched={info['fetched_bytes']} chunks={info['chunk_stored_bytes']} "
        f"fill={prof['fill_fraction']:.4f} top={prof['top_code']}:{prof['top_share']:.4f} "
        f"distinct={prof['distinct']} sha256={prof['sha256']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
