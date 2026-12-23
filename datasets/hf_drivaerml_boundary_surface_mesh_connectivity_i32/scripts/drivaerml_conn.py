#!/usr/bin/env python3
"""DrivAerML boundary-VTP Polys/connectivity recipe helper (pure standard library).

Network I/O is always done by curl in the shell scripts; this helper only
plans, parses and validates local files.

Subcommands:

  plan            print the deterministic run selection (run, repo path)
  check-meta      validate the HF revision API record, README front matter and LICENSE.txt
  pin-paths       turn the paths-info JSON response into the discovery draft TSV
  check-paths     validate a paths-info response against selection.tsv
  check-http      validate one curl --dump-header file for an exact range
  parse-head      parse the VTK XML header prefix; print NumberOfPoints NumberOfPolys points_b64_start
  conn-start      confirm the connectivity opening tag after the Points block; print b64 start and UInt64 header
  tail-end        locate the end of the last CellData base64 block from the file tail
  walk-step       confirm one DataArray tag + UInt64 prefix; print the end of the preceding block
  last-int        decode the final int32 of a base64 block from its last 16 characters
  pin-run         consistency-check one run's discovered offsets and print the selection row
  check-download  validate every fetched head prefix and connectivity+offsets window
  build           emit one little-endian int32 connectivity sample per run and the sample index
  verify          independently re-derive and check the emitted output
  selftest        exercise the parser on synthetic VTP files (positive and negative cases)

VTK XML layout handled (verified on the pinned revision, run_1 fully walked):
byte_order LittleEndian, header_type UInt64, format='binary' (inline base64),
no compressor. Each binary DataArray body is ONE single-line base64 stream
encoding an 8-byte little-endian UInt64 header followed by the raw array bytes,
so an array of B payload bytes takes ceil((8 + B) / 3) * 4 characters. The
Piece holds, in order: Points (Float32 x3), Polys/connectivity (Int32),
Polys/offsets (Int32, one per polygon, cumulative end index), then CellData
CpMeanTrim, pMeanTrim, pPrime2MeanTrim (1 component) and
wallShearStressMeanTrim (3 components), one tuple per polygon.

Writer quirk: the UInt64 header of the connectivity array is 16 x the id count
(4 x the payload byte count) in every probed run, while the Points, offsets
and CellData headers are exact. The connectivity length is therefore taken
from the layout (its block ends where the offsets tag begins) and from
offsets[-1], never from its header; the header value is pinned per run.
"""
from __future__ import annotations

import argparse
import array
import base64
import binascii
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_drivaerml_boundary_surface_mesh_connectivity_i32"
SERIES_ID = "drivaerml_boundary_polys_connectivity_i32"
REPO = "neashton/drivaerml"
REVISION = "5d448b209bf654503c64ce7261c34fa125f46392"
LICENSE_SHA256 = "28a9529c7d0bb4dc51f4bf5c116a3d16ef247a052f7591466768ddf563fd1cf5"

RUNS = [1, 100, 200, 300, 400, 500]
HEAD_BYTES = 2048
TAIL_BYTES = 1024
STEP_PRE = 256  # bytes before a base64 start fetched to read its opening tag
STEP_POST = 16  # first 16 base64 chars decode to the UInt64 header + 4 bytes
WINDOW_PRE = 256  # window bytes kept before the connectivity base64 start
WINDOW_POST = 128  # window bytes kept after the offsets base64 end
CELLDATA_ORDER = [("CpMeanTrim", 1), ("pMeanTrim", 1), ("pPrime2MeanTrim", 1), ("wallShearStressMeanTrim", 3)]
MIN_POLYS, MAX_POLYS = 1_000_000, 20_000_000
MIN_IDS_PER_POLY, MAX_IDS_PER_POLY = 3.0, 6.0
MIN_REFERENCED_FRACTION = 0.99
MAX_DEGENERATE_FRACTION = 1e-4
MAX_PRIMARY_BYTES = 1_000_000_000
MIN_MAX_ID = 65536  # verify: indices must genuinely need more than 16 bits

SELECTION_COLUMNS = [
    "run",
    "path",
    "size_bytes",
    "lfs_sha256",
    "xet_hash",
    "number_of_points",
    "number_of_polys",
    "connectivity_count",
    "conn_header_u64",
    "conn_b64_start",
    "conn_b64_end",
    "offsets_b64_start",
    "offsets_b64_end",
]
DRAFT_COLUMNS = SELECTION_COLUMNS[:5]
TEXT_COLUMNS = ("path", "lfs_sha256", "xet_hash")
CONN_TAG = "<DataArray type='Int32' Name='connectivity' format='binary'>"
OFFS_TAG = "<DataArray type='Int32' Name='offsets' format='binary'>"


class RecipeError(Exception):
    pass


def fail(message: str) -> None:
    raise RecipeError(message)


# ---------------------------------------------------------------------------
# Selection


def repo_path(run: int) -> str:
    return f"run_{run}/boundary_{run}.vtp"


def b64_len(payload_bytes: int) -> int:
    return (8 + payload_bytes + 2) // 3 * 4


def read_tsv(path: Path, columns: list[str]) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != columns:
        fail(f"{path}: bad header (want {columns})")
    rows = []
    for line in lines[1:]:
        parts = line.split("\t")
        if len(parts) != len(columns):
            fail(f"{path}: malformed row {line!r}")
        row = dict(zip(columns, parts))
        for key in columns:
            if key not in TEXT_COLUMNS:
                row[key] = int(row[key])
        rows.append(row)
    if [r["run"] for r in rows] != RUNS or any(r["path"] != repo_path(r["run"]) for r in rows):
        fail(f"{path} does not match the fixed run selection {RUNS}")
    for row in rows:
        if not re.fullmatch(r"[0-9a-f]{64}", row["lfs_sha256"]) or not re.fullmatch(r"[0-9a-f]{64}", row["xet_hash"]):
            fail(f"{row['path']}: malformed pinned hashes")
    return rows


def check_row_geometry(row: dict) -> None:
    """Pure arithmetic consistency of one pinned selection row."""
    p, n, c = row["number_of_polys"], row["number_of_points"], row["connectivity_count"]
    label = row["path"]
    if not MIN_POLYS <= p <= MAX_POLYS:
        fail(f"{label}: implausible NumberOfPolys {p}")
    if not 0 < n <= 4 * p:
        fail(f"{label}: implausible NumberOfPoints {n}")
    if not MIN_IDS_PER_POLY * p <= c <= MAX_IDS_PER_POLY * p:
        fail(f"{label}: connectivity count {c} is not {MIN_IDS_PER_POLY}-{MAX_IDS_PER_POLY} x NumberOfPolys {p}")
    if row["conn_b64_end"] - row["conn_b64_start"] != b64_len(4 * c):
        fail(f"{label}: pinned connectivity span disagrees with connectivity_count")
    if row["offsets_b64_end"] - row["offsets_b64_start"] != b64_len(4 * p):
        fail(f"{label}: pinned offsets span disagrees with NumberOfPolys")
    gap = row["offsets_b64_start"] - row["conn_b64_end"]
    if not len(OFFS_TAG) < gap < len(OFFS_TAG) + 64:
        fail(f"{label}: unexpected gap {gap} between connectivity end and offsets start")
    if row["conn_header_u64"] not in (4 * c, 16 * c):
        fail(f"{label}: pinned connectivity header {row['conn_header_u64']} is neither 4 nor 16 x count")
    if row["conn_b64_start"] < HEAD_BYTES or row["offsets_b64_end"] + WINDOW_POST > row["size_bytes"]:
        fail(f"{label}: pinned spans outside the file")


def read_selection(path: Path) -> list[dict]:
    rows = read_tsv(path, SELECTION_COLUMNS)
    for row in rows:
        check_row_geometry(row)
    return rows


def window_bounds(row: dict) -> tuple[int, int]:
    """Inclusive byte range of the stored connectivity+offsets window."""
    return row["conn_b64_start"] - WINDOW_PRE, row["offsets_b64_end"] + WINDOW_POST - 1


def load_paths_info(file: Path) -> dict[str, dict]:
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        fail(f"{file}: paths-info response is not a list")
    return {str(item.get("path")): item for item in data if isinstance(item, dict) and item.get("type") == "file"}


# ---------------------------------------------------------------------------
# VTK XML pieces


def text(data: bytes) -> str:
    return data.decode("latin-1")


POINTS_TAG_RE = re.compile(r"<DataArray type='Float32' Name='Points' NumberOfComponents='3' format='binary'>[ \t]*\r?\n[ \t]*")


def parse_head(data: bytes) -> dict:
    t = text(data)
    if not t.startswith("<?xml"):
        fail("head prefix is not an XML document")
    vtk = re.search(r"<VTKFile\b([^>]*)>", t)
    if not vtk:
        fail("no <VTKFile> tag in head prefix")
    attrs = dict(re.findall(r"(\w+)='([^']*)'", vtk.group(1)))
    want = {"type": "PolyData", "byte_order": "LittleEndian", "header_type": "UInt64"}
    for key, value in want.items():
        if attrs.get(key) != value:
            fail(f"VTKFile {key}={attrs.get(key)!r}, expected {value!r}")
    if "compressor" in attrs:
        fail(f"VTKFile declares compressor {attrs['compressor']!r}; only uncompressed inline base64 is handled")
    if "<AppendedData" in t or "format='appended'" in t or "format='raw'" in t:
        fail("head prefix declares appended/raw data; only inline base64 is handled")
    piece = re.search(r"<Piece NumberOfPoints='(\d+)' NumberOfPolys='(\d+)'>", t)
    if not piece:
        fail("no <Piece NumberOfPoints=.. NumberOfPolys=..> tag in head prefix")
    if re.search(r"NumberOf(Verts|Lines|Strips)='[1-9]", t):
        fail("Piece declares verts/lines/strips; only polygon surfaces are handled")
    pts = POINTS_TAG_RE.search(t, piece.end())
    if not pts or "<Points>" not in t[piece.end() : pts.start()]:
        fail("Points array is not inline-base64 Float32 x3 right after <Piece>")
    n_points = int(piece.group(1))
    header, _ = decode_prefix(data[pts.end() : pts.end() + STEP_POST])
    if header != 12 * n_points:
        fail(f"Points UInt64 header {header} != 12*NumberOfPoints {12 * n_points}")
    time_m = re.search(r"<!--\s*time='([^']*)'\s*-->", t)
    return {
        "number_of_points": n_points,
        "number_of_polys": int(piece.group(2)),
        "points_b64_start": pts.end(),
        "time": time_m.group(1) if time_m else None,
    }


def decode_prefix(chars: bytes) -> tuple[int, int]:
    """Decode the first 16 base64 characters: UInt64 header and first int32."""
    try:
        raw = base64.b64decode(bytes(chars[:16]), validate=True)
    except (binascii.Error, ValueError) as exc:
        fail(f"base64 prefix does not decode: {exc}")
    if len(raw) < 12:
        fail("base64 prefix too short")
    return struct.unpack_from("<Q", raw, 0)[0], struct.unpack_from("<i", raw, 8)[0]


CONN_OPEN_RE = re.compile(
    r"\A[ \t]*\r?\n[ \t]*</DataArray>\s*</Points>\s*<Polys>\s*" + re.escape(CONN_TAG) + r"[ \t]*\r?\n[ \t]*"
)


def conn_start(window: bytes, window_start: int, points_end: int) -> tuple[int, int]:
    """Window starts 16 bytes before the computed Points base64 end. Return the
    absolute connectivity base64 start and its decoded UInt64 header."""
    rel = points_end - window_start
    if rel < 16 or rel >= len(window):
        fail("conn-start window does not straddle the Points end")
    if not re.fullmatch(r"[A-Za-z0-9+/=]{16}", text(window[rel - 16 : rel])):
        fail("Points block does not end in base64 at the computed offset")
    m = CONN_OPEN_RE.match(text(window[rel:]))
    if not m:
        fail(f"connectivity tag not found right after the Points block: {text(window[rel:rel + 200])!r}")
    start = rel + m.end()
    if start + STEP_POST > len(window):
        fail("conn-start window too short to decode the connectivity header")
    header, first = decode_prefix(window[start : start + STEP_POST])
    if first != 0:
        fail(f"first connectivity id {first} != 0")
    return window_start + start, header


TAIL_SUFFIX_RE = re.compile(r"[ \t]*\r?\n[ \t]*</DataArray>\s*</CellData>\s*</Piece>\s*</PolyData>\s*</VTKFile>\s*\Z")


def tail_end(tail: bytes, tail_start: int, size: int) -> int:
    if tail_start + len(tail) != size:
        fail(f"tail does not reach end of file: start={tail_start} len={len(tail)} size={size}")
    t = text(tail)
    match = TAIL_SUFFIX_RE.search(t)
    if not match:
        fail("file tail is not '</DataArray></CellData></Piece></PolyData></VTKFile>'")
    if not re.fullmatch(r"[A-Za-z0-9+/=]{16}", t[match.start() - 16 : match.start()]):
        fail("last CellData block does not end in base64 on a single line")
    return tail_start + match.start()


def open_tag_re(kind: str, name: str, ncomp: int) -> re.Pattern:
    comps = f" NumberOfComponents='{ncomp}'" if ncomp > 1 else "(?: NumberOfComponents='1')?"
    return re.compile(
        r"<DataArray type='" + kind + r"' Name='" + re.escape(name) + "'" + comps + r" format='binary'>[ \t]*\r?\n[ \t]*\Z"
    )


def walk_step(window: bytes, window_start: int, b64_start: int, name: str, ncomp: int, n_polys: int) -> int:
    """Confirm that the base64 block of `name` starts at absolute b64_start;
    return the absolute end offset of the preceding base64 block."""
    rel = b64_start - window_start
    if rel <= 0 or rel + STEP_POST > len(window):
        fail(f"{name}: window [{window_start}, +{len(window)}) does not straddle {b64_start}")
    before = text(window[:rel])
    kind = "Int32" if name == "offsets" else "Float32"
    tag = open_tag_re(kind, name, ncomp).search(before)
    if not tag:
        fail(f"{name}: opening tag not found right before offset {b64_start}: {before[-160:]!r}")
    header, first = decode_prefix(window[rel : rel + STEP_POST])
    if header != 4 * ncomp * n_polys:
        fail(f"{name}: UInt64 header {header} != 4*{ncomp}*{n_polys}")
    head = before[: tag.start()]
    if name == "offsets":
        if first < 3:
            fail(f"offsets: first polygon end {first} < 3")
        if not re.search(r"</DataArray>\s*\Z", head):
            fail("offsets: connectivity array does not close right before the offsets tag")
    elif name == CELLDATA_ORDER[0][0]:
        if not re.search(r"</DataArray>\s*</Polys>\s*<CellData>\s*\Z", head):
            fail(f"{name}: not the first CellData array after </Polys>: {head[-120:]!r}")
    elif not re.search(r"</DataArray>\s*\Z", head):
        fail(f"{name}: previous CellData array does not close right before the tag")
    k = head.rfind("</DataArray>")
    while k > 0 and head[k - 1] in " \t\r\n":
        k -= 1
    if k < 16 or not re.fullmatch(r"[A-Za-z0-9+/=]{16}", head[k - 16 : k]):
        fail(f"{name}: preceding block does not end in base64 within the window")
    return window_start + k


def last_int(chars: bytes) -> int:
    """Final int32 of a base64 block (whose length is a multiple of 4) from
    its last 16 characters."""
    if len(chars) != 16:
        fail("last-int needs exactly 16 characters")
    try:
        raw = base64.b64decode(bytes(chars), validate=True)
    except (binascii.Error, ValueError) as exc:
        fail(f"last-int: base64 decode failed: {exc}")
    return struct.unpack_from("<i", raw, len(raw) - 4)[0]


def int32_array(raw) -> array.array:
    values = array.array("i")
    if values.itemsize != 4:
        fail("platform int is not 32-bit")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def decode_block(chars, expected_payload: int, header_ok: tuple[int, ...], label: str) -> bytes:
    if len(chars) != b64_len(expected_payload):
        fail(f"{label}: base64 block is {len(chars)} chars, expected {b64_len(expected_payload)}")
    try:
        raw = base64.b64decode(chars, validate=True)
    except (binascii.Error, ValueError) as exc:
        fail(f"{label}: base64 decode failed: {exc}")
    if len(raw) != 8 + expected_payload:
        fail(f"{label}: decoded {len(raw)} bytes, expected {8 + expected_payload}")
    header = struct.unpack_from("<Q", raw, 0)[0]
    if header not in header_ok:
        fail(f"{label}: UInt64 header {header} not in {header_ok}")
    return raw[8:]


def check_window(window: bytes, row: dict, label: str) -> tuple[bytes, bytes]:
    """Offset-based decoder (build/download path): return the raw
    little-endian connectivity and offsets payloads."""
    c, p = row["connectivity_count"], row["number_of_polys"]
    base = row["conn_b64_start"] - WINDOW_PRE
    want = row["offsets_b64_end"] + WINDOW_POST - base
    if len(window) != want:
        fail(f"{label}: window is {len(window)} bytes, expected {want}")
    cs, ce = row["conn_b64_start"] - base, row["conn_b64_end"] - base
    os_, oe = row["offsets_b64_start"] - base, row["offsets_b64_end"] - base
    pre = text(window[:cs])
    if not re.search(r"</Points>\s*<Polys>\s*" + re.escape(CONN_TAG) + r"[ \t]*\r?\n[ \t]*\Z", pre):
        fail(f"{label}: connectivity opening tag not found right before the pinned start")
    mid = text(window[ce:os_])
    if not re.fullmatch(r"[ \t]*\r?\n[ \t]*</DataArray>\s*" + re.escape(OFFS_TAG) + r"[ \t]*\r?\n[ \t]*", mid):
        fail(f"{label}: connectivity block does not close into the offsets tag at the pinned end: {mid!r}")
    post = text(window[oe:])
    if not re.match(r"[ \t]*\r?\n[ \t]*</DataArray>\s*</Polys>\s*<CellData>\s*<DataArray type='Float32' Name='CpMeanTrim'", post):
        fail(f"{label}: offsets block is not closed and followed by </Polys><CellData> at the pinned end")
    mv = memoryview(window)
    conn = decode_block(mv[cs:ce], 4 * c, (row["conn_header_u64"],), f"{label} connectivity")
    offs = decode_block(mv[os_:oe], 4 * p, (4 * p,), f"{label} offsets")
    return conn, offs


def locate_by_tag(window: bytes, label: str) -> tuple[bytes, bytes, int]:
    """Second, offset-free decoder used by verify: find both Polys tags by text
    search, take everything up to the next '<', strip whitespace, decode. The
    connectivity length comes from the base64 run itself (its header is not
    trusted); returns (connectivity, offsets, connectivity header)."""
    out = {}
    for name in ("connectivity", "offsets"):
        tag = f"<DataArray type='Int32' Name='{name}' format='binary'>".encode()
        first = window.find(tag)
        if first < 0 or window.find(tag, first + 1) >= 0:
            fail(f"{label}: expected exactly one {name} tag in window")
        body_start = first + len(tag)
        body_end = window.index(b"<", body_start)
        body = b"".join(window[body_start:body_end].split())
        raw = base64.b64decode(body, validate=True)
        out[name] = (struct.unpack_from("<Q", raw, 0)[0], raw[8:])
    (conn_header, conn), (offs_header, offs) = out["connectivity"], out["offsets"]
    if offs_header != len(offs) or len(offs) % 4 or len(conn) % 4:
        fail(f"{label}: tag-located blocks have inconsistent lengths (offsets header {offs_header}, {len(offs)} bytes; connectivity {len(conn)} bytes)")
    return conn, offs, conn_header


def mesh_stats(conn_raw: bytes, offs_raw: bytes, n_points: int, n_polys: int, label: str) -> dict:
    """Structural validation of one polygon surface (connectivity + offsets)."""
    if len(conn_raw) % 4 or len(offs_raw) % 4:
        fail(f"{label}: payload length not a multiple of 4")
    conn = int32_array(conn_raw)
    offs = int32_array(offs_raw)
    count = len(conn)
    if len(offs) != n_polys:
        fail(f"{label}: {len(offs)} offsets != NumberOfPolys {n_polys}")
    if offs[-1] != count:
        fail(f"{label}: offsets[-1]={offs[-1]} != connectivity count {count}")
    lo, hi = min(conn), max(conn)
    if lo != 0:
        fail(f"{label}: minimum vertex index {lo} != 0")
    if hi >= n_points:
        fail(f"{label}: maximum vertex index {hi} >= NumberOfPoints {n_points}")
    if not MIN_IDS_PER_POLY * n_polys <= count <= MAX_IDS_PER_POLY * n_polys:
        fail(f"{label}: {count} ids for {n_polys} polygons")
    sizes: dict[int, int] = {}
    degenerate = 0
    prev = 0
    for end in offs:
        k = end - prev
        if k < 3:
            fail(f"{label}: polygon ending at {end} has {k} vertices (offsets not strictly increasing by >= 3)")
        sizes[k] = sizes.get(k, 0) + 1
        if k == 4:
            a, b, c, d = conn[prev], conn[prev + 1], conn[prev + 2], conn[prev + 3]
            if a == b or a == c or a == d or b == c or b == d or c == d:
                degenerate += 1
        elif len(set(conn[prev:end])) != k:
            degenerate += 1
        prev = end
    if degenerate > MAX_DEGENERATE_FRACTION * n_polys:
        fail(f"{label}: {degenerate} polygons with repeated vertices")
    seen = bytearray(n_points)
    for v in conn:
        seen[v] = 1
    referenced = n_points - seen.count(0)
    if referenced < MIN_REFERENCED_FRACTION * n_points:
        fail(f"{label}: only {referenced} of {n_points} points referenced")
    return {
        "count": count,
        "min": lo,
        "max": hi,
        "polygon_size_histogram": {str(k): sizes[k] for k in sorted(sizes)},
        "degenerate_polygons": degenerate,
        "referenced_points": referenced,
    }


# ---------------------------------------------------------------------------
# HTTP


def parse_http(path: Path) -> tuple[dict, list[dict]]:
    raw = path.read_text(encoding="iso-8859-1")
    blocks = []
    for chunk in re.split(r"(?=^HTTP/)", raw, flags=re.M):
        if not chunk.strip():
            continue
        first, *rest = chunk.strip().splitlines()
        match = re.match(r"HTTP/\S+\s+(\d+)", first)
        if not match:
            continue
        headers = {}
        for line in rest:
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        blocks.append({"status": int(match.group(1)), "reason": first, "headers": headers})
    blocks = [b for b in blocks if "connection established" not in b["reason"].lower()]
    if not blocks or blocks[-1]["status"] != 206:
        fail(f"{path.name}: final response is not 206 Partial Content")
    return blocks[-1], blocks


def strip_etag(value: str) -> str:
    value = value.strip()
    if value.startswith("W/"):
        value = value[2:]
    return value.strip('"')


def check_http(http_path: Path, start: int, end: int, size: int, lfs: str, xet: str) -> None:
    final, blocks = parse_http(http_path)
    expected = f"bytes {start}-{end}/{size}"
    if final["headers"].get("content-range", "") != expected:
        fail(f"{http_path.name}: Content-Range {final['headers'].get('content-range')!r} != {expected!r}")
    length = final["headers"].get("content-length")
    if length is not None and int(length) != end - start + 1:
        fail(f"{http_path.name}: Content-Length {length} != {end - start + 1}")
    etag = strip_etag(final["headers"].get("etag", ""))
    if etag not in (xet, lfs):
        fail(f"{http_path.name}: CDN ETag {etag!r} matches neither the pinned xet hash nor the LFS sha256")
    linked = [strip_etag(b["headers"]["x-linked-etag"]) for b in blocks if "x-linked-etag" in b["headers"]]
    if lfs not in linked and etag != lfs:
        fail(f"{http_path.name}: no X-Linked-Etag equal to the pinned LFS sha256 {lfs}")
    for block in blocks:
        h = block["headers"]
        if "x-linked-size" in h and int(h["x-linked-size"]) != size:
            fail(f"{http_path.name}: X-Linked-Size {h['x-linked-size']} != {size}")
        if "x-repo-commit" in h and h["x-repo-commit"] != REVISION:
            fail(f"{http_path.name}: X-Repo-Commit {h['x-repo-commit']} != pinned revision")


def check_segments(seg_dir: Path, start: int, end: int, row: dict) -> int:
    """A resumable window is fetched as one or more contiguous segments; each
    segment's response headers are kept as seg_<absolute start>.http."""
    if not seg_dir.is_dir():
        fail(f"{seg_dir}: missing segment header directory")
    starts = []
    for f in seg_dir.iterdir():
        m = re.fullmatch(r"seg_(\d+)\.http", f.name)
        if not m:
            fail(f"{seg_dir}: unexpected file {f.name}")
        starts.append(int(m.group(1)))
        check_http(f, int(m.group(1)), end, row["size_bytes"], row["lfs_sha256"], row["xet_hash"])
    starts.sort()
    if not starts or starts[0] != start or starts[-1] > end:
        fail(f"{seg_dir}: segment starts {starts[:4]} do not begin at {start} within the window")
    return len(starts)


# ---------------------------------------------------------------------------
# Commands: discovery and download validation


def cmd_plan(args) -> int:
    for run in RUNS:
        print(f"{run}\t{repo_path(run)}")
    return 0


def cmd_check_meta(args) -> int:
    info = json.loads(Path(args.api_info).read_text(encoding="utf-8"))
    if info.get("id") != REPO or info.get("sha") != REVISION:
        fail(f"API record identity changed: id={info.get('id')!r} sha={info.get('sha')!r}")
    if info.get("gated") not in (False, None) or info.get("private") or info.get("disabled"):
        fail(f"repository access changed: gated={info.get('gated')!r} private={info.get('private')!r} disabled={info.get('disabled')!r}")
    license_id = str((info.get("cardData") or {}).get("license") or "")
    if license_id.lower() != "cc-by-sa-4.0":
        fail(f"cardData.license changed: {license_id!r}")
    readme = Path(args.readme).read_text(encoding="utf-8")
    front = re.match(r"^---\s*\n(.*?)\n---", readme, flags=re.S)
    if not front or not re.search(r"^license:\s*cc-by-sa-4\.0\s*$", front.group(1), flags=re.M):
        fail("README.md front matter no longer declares license: cc-by-sa-4.0")
    for needle in ("DrivAerML", "OpenFOAM", "CC BY SA 4.0"):
        if needle not in readme:
            fail(f"README.md no longer contains {needle!r}")
    lic = Path(args.license).read_bytes()
    if hashlib.sha256(lic).hexdigest() != LICENSE_SHA256 or not lic.startswith(b"Attribution-ShareAlike 4.0 International"):
        fail("LICENSE.txt changed or is not the CC BY-SA 4.0 legal code")
    print(f"meta_validation=ok repo={REPO} sha={REVISION} license=cc-by-sa-4.0 gated=false")
    return 0


def cmd_pin_paths(args) -> int:
    entries = load_paths_info(Path(args.paths_info))
    lines = ["\t".join(DRAFT_COLUMNS)]
    for run in RUNS:
        item = entries.get(repo_path(run))
        if item is None:
            fail(f"{repo_path(run)} absent at revision {REVISION}")
        lfs = item.get("lfs") or {}
        if not lfs.get("oid") or not item.get("xetHash") or int(lfs.get("size") or -1) != int(item.get("size") or -2):
            fail(f"{repo_path(run)}: paths-info lacks LFS/xet identity")
        lines.append(f"{run}\t{repo_path(run)}\t{item['size']}\t{lfs['oid']}\t{item['xetHash']}")
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"pinned {len(lines) - 1} paths")
    return 0


def cmd_check_paths(args) -> int:
    rows = read_selection(Path(args.selection))
    entries = load_paths_info(Path(args.paths_info))
    for row in rows:
        item = entries.get(row["path"])
        if item is None:
            fail(f"{row['path']}: absent from paths-info at revision {REVISION}")
        lfs = item.get("lfs") or {}
        if int(item.get("size") or 0) != row["size_bytes"] or lfs.get("oid") != row["lfs_sha256"] or item.get("xetHash") != row["xet_hash"]:
            fail(f"{row['path']}: upstream metadata differs from pinned selection")
    print(f"paths_validation=ok files={len(rows)}")
    return 0


def cmd_check_http(args) -> int:
    check_http(Path(args.http), args.start, args.end, args.size, args.lfs, args.xet)
    return 0


def cmd_parse_head(args) -> int:
    info = parse_head(Path(args.head).read_bytes())
    print(f"{info['number_of_points']} {info['number_of_polys']} {info['points_b64_start']}")
    return 0


def cmd_conn_start(args) -> int:
    start, header = conn_start(Path(args.window).read_bytes(), args.window_start, args.points_end)
    print(f"{start} {header}")
    return 0


def cmd_tail_end(args) -> int:
    print(tail_end(Path(args.tail).read_bytes(), args.tail_start, args.size))
    return 0


def cmd_walk_step(args) -> int:
    print(walk_step(Path(args.window).read_bytes(), args.window_start, args.b64_start, args.name, args.ncomp, args.polys))
    return 0


def cmd_last_int(args) -> int:
    print(last_int(Path(args.chars).read_bytes()))
    return 0


def cmd_pin_run(args) -> int:
    row = {
        "run": args.run, "path": args.path, "size_bytes": args.size, "lfs_sha256": args.lfs, "xet_hash": args.xet,
        "number_of_points": args.points, "number_of_polys": args.polys, "connectivity_count": args.count,
        "conn_header_u64": args.conn_header, "conn_b64_start": args.conn_start, "conn_b64_end": args.conn_end,
        "offsets_b64_start": args.offsets_start, "offsets_b64_end": args.offsets_end,
    }
    check_row_geometry(row)
    print("\t".join(str(row[k]) for k in SELECTION_COLUMNS))
    return 0


def run_paths(download_dir: Path, run: int) -> dict[str, Path]:
    stem = f"run_{run:03d}"
    return {
        "head": download_dir / "heads" / f"{stem}.head.bin",
        "head_http": download_dir / "heads" / f"{stem}.head.bin.http",
        "window": download_dir / "polys" / f"{stem}.polys_window.bin",
        "segments": download_dir / "polys" / f"{stem}.polys_window.bin.http.d",
    }


def check_local_head(paths: dict, row: dict) -> dict:
    head = paths["head"].read_bytes()
    if len(head) != HEAD_BYTES:
        fail(f"{paths['head'].name}: {len(head)} bytes, expected {HEAD_BYTES}")
    info = parse_head(head)
    if info["number_of_polys"] != row["number_of_polys"] or info["number_of_points"] != row["number_of_points"]:
        fail(f"{row['path']}: header counts {info['number_of_points']}/{info['number_of_polys']} != pinned {row['number_of_points']}/{row['number_of_polys']}")
    if info["points_b64_start"] + b64_len(12 * row["number_of_points"]) >= row["conn_b64_start"]:
        fail(f"{row['path']}: Points block would overlap the pinned connectivity start")
    return info


def cmd_check_download(args) -> int:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    digests = {}
    for row in rows:
        paths = run_paths(download_dir, row["run"])
        start, end = window_bounds(row)
        check_http(paths["head_http"], 0, HEAD_BYTES - 1, row["size_bytes"], row["lfs_sha256"], row["xet_hash"])
        nseg = check_segments(paths["segments"], start, end, row)
        check_local_head(paths, row)
        conn, offs = check_window(paths["window"].read_bytes(), row, row["path"])
        stats = mesh_stats(conn, offs, row["number_of_points"], row["number_of_polys"], row["path"])
        digest = hashlib.sha256(conn).hexdigest()
        if digest in digests:
            fail(f"{row['path']}: connectivity identical to {digests[digest]}")
        digests[digest] = row["path"]
        print(f"ok {row['path']} segments={nseg} ids={stats['count']} max={stats['max']} polys={stats['polygon_size_histogram']} "
              f"degenerate={stats['degenerate_polygons']} referenced={stats['referenced_points']}/{row['number_of_points']}")
    print(f"download_validation=ok runs={len(rows)}")
    return 0


# ---------------------------------------------------------------------------
# Commands: build and verify


def sample_relpath(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/run_{row['run']:03d}.connectivity.i32le.bin"


def index_row(row: dict, payload: bytes, stats: dict, info: dict) -> dict:
    start, end = window_bounds(row)
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_relpath(row),
        "numeric_kind": "int",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": len(payload),
        "value_count": len(payload) // 4,
        "shape": [len(payload) // 4],
        "axes": ["polygon_corner"],
        "run": row["run"],
        "number_of_points": row["number_of_points"],
        "number_of_polys": row["number_of_polys"],
        "polygon_size_histogram": stats["polygon_size_histogram"],
        "degenerate_polygons": stats["degenerate_polygons"],
        "referenced_points": stats["referenced_points"],
        "source_time_comment": info["time"],
        "source_connectivity_uint64_header": row["conn_header_u64"],
        "source_repo": f"https://huggingface.co/datasets/{REPO}",
        "source_revision": REVISION,
        "source_path": row["path"],
        "source_size_bytes": row["size_bytes"],
        "source_lfs_sha256": row["lfs_sha256"],
        "source_xet_hash": row["xet_hash"],
        "source_field": "Piece/Polys/DataArray[Name='connectivity']",
        "source_b64_byte_range": [row["conn_b64_start"], row["conn_b64_end"] - 1],
        "source_window_byte_range": [start, end],
        "min": stats["min"],
        "max": stats["max"],
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def cmd_build(args) -> int:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    series_dir.mkdir(parents=True, exist_ok=True)
    for stale in series_dir.glob("*"):
        stale.unlink()
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    out_rows = []
    digests = set()
    for row in rows:
        paths = run_paths(download_dir, row["run"])
        info = check_local_head(paths, row)
        conn, offs = check_window(paths["window"].read_bytes(), row, row["path"])
        stats = mesh_stats(conn, offs, row["number_of_points"], row["number_of_polys"], row["path"])
        entry = index_row(row, conn, stats, info)
        if entry["sha256"] in digests:
            fail(f"{row['path']}: duplicate connectivity payload")
        digests.add(entry["sha256"])
        target = data_root / sample_relpath(row)
        tmp = target.with_suffix(target.suffix + ".part")
        tmp.write_bytes(conn)
        tmp.replace(target)
        out_rows.append(entry)
        print(f"sample {target.name} ids={stats['count']} max={stats['max']} polys={stats['polygon_size_histogram']} "
              f"degenerate={stats['degenerate_polygons']} referenced={stats['referenced_points']}/{row['number_of_points']}")
    total = sum(r["sample_size_bytes"] for r in out_rows)
    if total > MAX_PRIMARY_BYTES:
        fail(f"primary bytes {total} exceed the 1 GB cap")
    index_tmp = index_path.with_suffix(".jsonl.part")
    index_tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in out_rows), encoding="utf-8")
    index_tmp.replace(index_path)
    hist: dict[str, int] = {}
    for r in out_rows:
        for k, v in r["polygon_size_histogram"].items():
            hist[k] = hist.get(k, 0) + v
    stats_all = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(out_rows),
        "values": sum(r["value_count"] for r in out_rows),
        "bytes": total,
        "min_value_count": min(r["value_count"] for r in out_rows),
        "max_value_count": max(r["value_count"] for r in out_rows),
        "max_index": max(r["max"] for r in out_rows),
        "polygon_size_histogram_all_runs": {k: hist[k] for k in sorted(hist, key=int)},
        "runs": [r["run"] for r in out_rows],
    }
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats_all, indent=1) + "\n", encoding="utf-8")
    print(f"build ok samples={stats_all['samples']} values={stats_all['values']} bytes={total} "
          f"polygon_sizes={stats_all['polygon_size_histogram_all_runs']}")
    return 0


def cmd_verify(args) -> int:
    rows = read_selection(Path(args.selection))
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != DATASET_ID:
        fail("manifest dataset_id mismatch")
    all_series = manifest.get("series", [])
    if len(all_series) != 1 or all_series[0].get("id") != SERIES_ID or all_series[0].get("role") != "primary":
        fail("manifest must declare exactly one series, the primary " + SERIES_ID)
    series = all_series[0]
    if (series.get("numeric_kind"), series.get("bit_width"), series.get("endianness")) != ("int", 32, "little"):
        fail("manifest series type is not little-endian int32")
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index_rows) != len(rows):
        fail(f"index has {len(index_rows)} rows, selection has {len(rows)}")
    digests: set[str] = set()
    expected_files: set[str] = set()
    total_bytes = 0
    values = []
    for row, entry in zip(rows, index_rows):
        paths = run_paths(download_dir, row["run"])
        info = check_local_head(paths, row)
        window = paths["window"].read_bytes()
        # Independent decoder: tag search + whitespace strip, no pinned offsets.
        conn, offs, conn_header = locate_by_tag(window, row["path"])
        if conn_header != row["conn_header_u64"]:
            fail(f"{row['path']}: connectivity header {conn_header} != pinned {row['conn_header_u64']}")
        if len(conn) // 4 != row["connectivity_count"] or len(offs) // 4 != row["number_of_polys"]:
            fail(f"{row['path']}: tag-located array lengths differ from the pinned counts")
        if (conn, offs) != check_window(window, row, row["path"]):
            fail(f"{row['path']}: offset-based and tag-based decoders disagree")
        del window
        sample = data_root / entry.get("sample_path", "")
        if entry.get("sample_path") != sample_relpath(row) or not sample.is_file():
            fail(f"{row['path']}: index sample_path {entry.get('sample_path')!r} missing or unexpected")
        on_disk = sample.read_bytes()
        if on_disk != conn:
            fail(f"{entry['sample_path']}: bytes differ from independent re-derivation")
        if len(on_disk) % 4:
            fail(f"{entry['sample_path']}: size not a multiple of 4")
        # Second conversion path for basic checks: memoryview cast over the
        # stored bytes and struct for the final offset.
        mv = memoryview(on_disk).cast("i") if sys.byteorder == "little" else int32_array(on_disk)
        lo, hi = min(mv), max(mv)
        if lo != 0 or hi >= row["number_of_points"] or lo == hi:
            fail(f"{entry['sample_path']}: index range {lo}..{hi} invalid for {row['number_of_points']} points")
        (last_offset,) = struct.unpack_from("<i", offs, len(offs) - 4)
        if last_offset != len(mv):
            fail(f"{entry['sample_path']}: offsets[-1]={last_offset} != {len(mv)} stored ids")
        if hi < MIN_MAX_ID:
            fail(f"{entry['sample_path']}: indices never leave the 16-bit range")
        stats = mesh_stats(on_disk, offs, row["number_of_points"], row["number_of_polys"], entry["sample_path"])
        if (stats["min"], stats["max"]) != (lo, hi):
            fail(f"{entry['sample_path']}: min/max disagree between conversion paths")
        expected = index_row(row, on_disk, stats, info)
        if entry != expected:
            diff = sorted(k for k in set(entry) | set(expected) if entry.get(k) != expected.get(k))
            fail(f"index row for {row['path']} differs from re-derivation in {diff}")
        if entry["sha256"] in digests:
            fail(f"{entry['sample_path']}: duplicate sample payload")
        digests.add(entry["sha256"])
        expected_files.add(sample.name)
        total_bytes += len(on_disk)
        values.append(len(mv))
        print(f"verified {entry['sample_path']} ids={len(mv)} range={lo}..{hi}")
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    present = {p.name for p in series_dir.iterdir()}
    if present != expected_files:
        fail(f"sample directory mismatch: extra {sorted(present - expected_files)[:5]} missing {sorted(expected_files - present)[:5]}")
    other = [p.name for p in (data_root / "samples" / DATASET_ID).iterdir() if p.name != SERIES_ID]
    if other:
        fail(f"unexpected entries under samples/{DATASET_ID}: {other}")
    if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series.get('sample_count')}/{series.get('total_size_bytes')} != realized {len(rows)}/{total_bytes}")
    if total_bytes > MAX_PRIMARY_BYTES:
        fail(f"primary bytes {total_bytes} exceed the 1 GB cap")
    values.sort()
    if sum(values) < 10_000 or values[len(values) // 2] < 1_000:
        fail("primary floors not met")
    print(f"verify ok samples={len(rows)} values={sum(values)} bytes={total_bytes} distinct_payloads={len(digests)}")
    return 0


# ---------------------------------------------------------------------------
# Self-test on synthetic VTP files


def _b64_block(payload: bytes, header: int | None = None) -> bytes:
    return base64.b64encode(struct.pack("<Q", len(payload) if header is None else header) + payload)


def _synthetic_mesh(n_polys: int, seed: int) -> tuple[int, list[int], list[int]]:
    """Mixed quad/triangle/pentagon polygons over a growing vertex pool with
    reuse, every vertex referenced, no repeated vertex within a polygon."""
    conn: list[int] = []
    offs: list[int] = []
    nxt = 0
    for i in range(n_polys):
        k = 3 if (i * 7 + seed) % 11 == 0 else 5 if (i * 5 + seed) % 23 == 0 else 4
        if nxt < k + 2:
            ids = list(range(nxt, nxt + k))
            nxt += k
        else:
            ids = [nxt - 1 - ((i * 3 + j * 2) % min(nxt - 1, 40)) for j in range(k - 1)]
            ids = list(dict.fromkeys(ids))
            while len(ids) < k:
                ids.append(nxt)
                nxt += 1
        conn += ids
        offs.append(len(conn))
    return nxt, conn, offs


def _synthetic_vtp(n_polys: int, seed: int, *, quirk: bool = True, wrap: bool = False, compressor: bool = False,
                   conn_override: list[int] | None = None, offs_override: list[int] | None = None,
                   extra_points: int = 0) -> tuple[bytes, dict]:
    n_points, conn, offs = _synthetic_mesh(n_polys, seed)
    n_points += extra_points
    if conn_override is not None:
        conn = conn_override
    if offs_override is not None:
        offs = offs_override

    def block(payload: bytes, header: int | None = None) -> bytes:
        enc = _b64_block(payload, header)
        if wrap:
            enc = b"\n".join(enc[i : i + 76] for i in range(0, len(enc), 76))
        return enc

    comp = " compressor='vtkZLibDataCompressor'" if compressor else ""
    pts = struct.pack(f"<{3 * n_points}f", *[0.001 * i for i in range(3 * n_points)])
    conn_b = struct.pack(f"<{len(conn)}i", *conn)
    offs_b = struct.pack(f"<{len(offs)}i", *offs)
    out = [
        b"<?xml version='1.0'?>\n<!-- time='3.6' -->\n",
        f"<VTKFile type='PolyData' version='0.1' byte_order='LittleEndian' header_type='UInt64'{comp}>\n".encode(),
        b"  <PolyData>\n    <FieldData>\n      <DataArray type='Float32' Name='TimeValue' NumberOfTuples='1' format='binary'>\n",
        block(struct.pack("<f", 3.6)), b"\n      </DataArray>\n    </FieldData>\n",
        f"    <Piece NumberOfPoints='{n_points}' NumberOfPolys='{n_polys}'>\n".encode(),
        b"      <Points>\n        <DataArray type='Float32' Name='Points' NumberOfComponents='3' format='binary'>\n",
        block(pts), b"\n        </DataArray>\n      </Points>\n      <Polys>\n",
        b"        " + CONN_TAG.encode() + b"\n", block(conn_b, 4 * len(conn_b) if quirk else None), b"\n        </DataArray>\n",
        b"        " + OFFS_TAG.encode() + b"\n", block(offs_b), b"\n        </DataArray>\n",
        b"      </Polys>\n      <CellData>\n",
    ]
    for name, ncomp in CELLDATA_ORDER:
        comps = f" NumberOfComponents='{ncomp}'" if ncomp > 1 else ""
        payload = struct.pack(f"<{ncomp * n_polys}f", *[0.01 * ((i * 13) % 97) - 0.3 for i in range(ncomp * n_polys)])
        out += [f"        <DataArray type='Float32' Name='{name}'{comps} format='binary'>\n".encode(), block(payload), b"\n        </DataArray>\n"]
    out.append(b"      </CellData>\n    </Piece>\n  </PolyData>\n</VTKFile>\n")
    return b"".join(out), {"n_points": n_points, "conn": conn_b, "offs": offs_b}


def _discover(vtp: bytes, run: int = 1) -> dict:
    """Replay discover.sh's request sequence against an in-memory file."""
    size = len(vtp)
    info = parse_head(vtp[:HEAD_BYTES])
    n, p = info["number_of_points"], info["number_of_polys"]
    points_end = info["points_b64_start"] + b64_len(12 * n)
    cs, header = conn_start(vtp[points_end - 16 : points_end + 256], points_end - 16, points_end)
    tail_start = max(0, size - TAIL_BYTES)
    end = tail_end(vtp[tail_start:], tail_start, size)
    for name, ncomp in reversed(CELLDATA_ORDER):
        start = end - b64_len(4 * ncomp * p)
        end = walk_step(vtp[start - STEP_PRE : start + STEP_POST], start - STEP_PRE, start, name, ncomp, p)
    offsets_end = end
    offsets_start = offsets_end - b64_len(4 * p)
    conn_end = walk_step(vtp[offsets_start - STEP_PRE : offsets_start + STEP_POST], offsets_start - STEP_PRE, offsets_start, "offsets", 1, p)
    count = last_int(vtp[offsets_end - 16 : offsets_end])
    row = {
        "run": run, "path": repo_path(run), "size_bytes": size, "lfs_sha256": "0" * 64, "xet_hash": "1" * 64,
        "number_of_points": n, "number_of_polys": p, "connectivity_count": count, "conn_header_u64": header,
        "conn_b64_start": cs, "conn_b64_end": conn_end, "offsets_b64_start": offsets_start, "offsets_b64_end": offsets_end,
    }
    check_row_geometry(row)
    return row


def _expect_failure(label: str, func) -> None:
    try:
        func()
    except RecipeError:
        return
    raise AssertionError(f"selftest: {label} was accepted but must fail")


def cmd_selftest(args) -> int:
    global MIN_POLYS
    saved = MIN_POLYS
    MIN_POLYS = 100  # synthetic meshes are small
    try:
        checked = 0
        for n_polys, quirk in ((3001, True), (3002, True), (3003, False), (4000, True), (5555, False)):
            vtp, truth = _synthetic_vtp(n_polys, n_polys, quirk=quirk)
            row = _discover(vtp)
            assert row["connectivity_count"] == len(truth["conn"]) // 4
            assert row["conn_header_u64"] == (4 if quirk else 1) * len(truth["conn"])
            s, e = window_bounds(row)
            window = vtp[s : e + 1]
            conn, offs = check_window(window, row, "synthetic")
            assert conn == truth["conn"] and offs == truth["offs"], "offset decoder returned wrong bytes"
            tconn, toffs, theader = locate_by_tag(window, "synthetic")
            assert (tconn, toffs, theader) == (conn, offs, row["conn_header_u64"]), "tag decoder disagrees"
            stats = mesh_stats(conn, offs, truth["n_points"], n_polys, "synthetic")
            assert stats["count"] == len(conn) // 4 and stats["min"] == 0 and stats["max"] == truth["n_points"] - 1
            assert set(stats["polygon_size_histogram"]) == {"3", "4", "5"} and stats["degenerate_polygons"] == 0
            checked += 1
            # Negative cases.
            _expect_failure("off-by-4 window", lambda: check_window(vtp[s + 4 : e + 5], row, "bad"))
            _expect_failure("truncated window", lambda: check_window(window[:-1], row, "bad"))
            _expect_failure("wrong pinned count", lambda: check_window(window, dict(row, connectivity_count=row["connectivity_count"] + 1), "bad"))
            _expect_failure("wrong pinned header", lambda: check_window(window, dict(row, conn_header_u64=row["conn_header_u64"] + 4), "bad"))
            _expect_failure("inconsistent row", lambda: check_row_geometry(dict(row, conn_b64_end=row["conn_b64_end"] + 4)))
            _expect_failure("too few points", lambda: mesh_stats(conn, offs, truth["n_points"] - 1, n_polys, "bad"))
            _expect_failure("polygon count", lambda: mesh_stats(conn, offs, truth["n_points"], n_polys + 1, "bad"))
            _expect_failure("odd payload length", lambda: mesh_stats(conn + b"\0", offs, truth["n_points"], n_polys, "bad"))
            wrapped, _ = _synthetic_vtp(n_polys, n_polys, wrap=True)
            _expect_failure("line-wrapped base64", lambda: _discover(wrapped))
            _expect_failure("compressed VTK", lambda: parse_head(_synthetic_vtp(n_polys, n_polys, compressor=True)[0][:HEAD_BYTES]))
            ids = list(struct.unpack(f"<{len(conn) // 4}i", conn))
            offl = list(struct.unpack(f"<{n_polys}i", offs))
            bad_ids = list(ids)
            bad_ids[10] = bad_ids[11]  # repeated vertex inside a polygon, many times
            for j in range(20, len(bad_ids) - 2, 50):
                bad_ids[j] = bad_ids[j + 1]
            bvtp, _ = _synthetic_vtp(n_polys, n_polys, conn_override=bad_ids)
            brow = _discover(bvtp)
            bs, be = window_bounds(brow)
            _expect_failure("degenerate polygons", lambda: mesh_stats(*check_window(bvtp[bs : be + 1], brow, "deg"), truth["n_points"], n_polys, "deg"))
            neg = list(ids)
            neg[5] = -1
            nvtp, _ = _synthetic_vtp(n_polys, n_polys, conn_override=neg)
            nrow = _discover(nvtp)
            ns, ne = window_bounds(nrow)
            _expect_failure("negative index", lambda: mesh_stats(*check_window(nvtp[ns : ne + 1], nrow, "neg"), truth["n_points"], n_polys, "neg"))
            short = offl[:-1] + [offl[-1] - 1]
            _expect_failure("offsets[-1] mismatch", lambda: mesh_stats(conn, struct.pack(f"<{n_polys}i", *short), truth["n_points"], n_polys, "short"))
            uvtp, utruth = _synthetic_vtp(n_polys, n_polys, extra_points=n_polys)
            urow = _discover(uvtp)
            us, ue = window_bounds(urow)
            _expect_failure("unreferenced points", lambda: mesh_stats(*check_window(uvtp[us : ue + 1], urow, "unref"), utruth["n_points"], n_polys, "unref"))
        # Segment/HTTP header checks on synthetic curl --dump-header files.
        import tempfile

        lfs, xet, size = "a" * 64, "b" * 64, 1000
        hdr = ("HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 302\r\nx-repo-commit: {rev}\r\nx-linked-size: {size}\r\n"
               "x-linked-etag: \"{lfs}\"\r\nlocation: https://cdn.example/x\r\n\r\nHTTP/1.1 200 Connection established\r\n\r\n"
               "HTTP/2 {status}\r\netag: \"{etag}\"\r\ncontent-range: bytes {s}-{e}/{size}\r\ncontent-length: {n}\r\n\r\n")
        good_row = {"size_bytes": size, "lfs_sha256": lfs, "xet_hash": xet}
        with tempfile.TemporaryDirectory(prefix="drivaerml_selftest_") as tmp:
            seg = Path(tmp) / "w.http.d"
            seg.mkdir()
            for s0 in (100, 400):
                (seg / f"seg_{s0}.http").write_text(hdr.format(rev=REVISION, size=size, lfs=lfs, status=206, etag=xet, s=s0, e=899, n=900 - s0))
            assert check_segments(seg, 100, 899, good_row) == 2
            _expect_failure("segments not starting at window start", lambda: check_segments(seg, 50, 899, good_row))
            bad = Path(tmp) / "bad.http"
            for status, etag, rev, s0 in ((200, xet, REVISION, 100), (206, "c" * 64, REVISION, 100), (206, xet, "0" * 40, 100), (206, xet, REVISION, 101)):
                bad.write_text(hdr.format(rev=rev, size=size, lfs=lfs, status=status, etag=etag, s=s0, e=899, n=900 - s0))
                _expect_failure(f"bad http {status} {etag[:4]} {rev[:4]} {s0}", lambda: check_http(bad, 100, 899, size, lfs, xet))
        print(f"selftest ok synthetic_files={checked} (discover walk, offset decoder, tag decoder, mesh checks, "
              f"14 negative cases each; HTTP/segment header checks with 5 negative cases)")
    finally:
        MIN_POLYS = saved
    return 0


# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan").set_defaults(func=cmd_plan)
    p = sub.add_parser("check-meta")
    p.add_argument("--api-info", required=True)
    p.add_argument("--readme", required=True)
    p.add_argument("--license", required=True)
    p.set_defaults(func=cmd_check_meta)
    p = sub.add_parser("pin-paths")
    p.add_argument("--out", required=True)
    p.add_argument("paths_info")
    p.set_defaults(func=cmd_pin_paths)
    p = sub.add_parser("check-paths")
    p.add_argument("--selection", required=True)
    p.add_argument("paths_info")
    p.set_defaults(func=cmd_check_paths)
    p = sub.add_parser("check-http")
    p.add_argument("--http", required=True)
    for key in ("start", "end", "size"):
        p.add_argument(f"--{key}", type=int, required=True)
    p.add_argument("--lfs", required=True)
    p.add_argument("--xet", required=True)
    p.set_defaults(func=cmd_check_http)
    p = sub.add_parser("parse-head")
    p.add_argument("--head", required=True)
    p.set_defaults(func=cmd_parse_head)
    p = sub.add_parser("conn-start")
    p.add_argument("--window", required=True)
    p.add_argument("--window-start", type=int, required=True)
    p.add_argument("--points-end", type=int, required=True)
    p.set_defaults(func=cmd_conn_start)
    p = sub.add_parser("tail-end")
    p.add_argument("--tail", required=True)
    p.add_argument("--tail-start", type=int, required=True)
    p.add_argument("--size", type=int, required=True)
    p.set_defaults(func=cmd_tail_end)
    p = sub.add_parser("walk-step")
    p.add_argument("--window", required=True)
    p.add_argument("--window-start", type=int, required=True)
    p.add_argument("--b64-start", type=int, required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--ncomp", type=int, required=True)
    p.add_argument("--polys", type=int, required=True)
    p.set_defaults(func=cmd_walk_step)
    p = sub.add_parser("last-int")
    p.add_argument("--chars", required=True)
    p.set_defaults(func=cmd_last_int)
    p = sub.add_parser("pin-run")
    for key in ("run", "size", "points", "polys", "count", "conn-header", "conn-start", "conn-end", "offsets-start", "offsets-end"):
        p.add_argument(f"--{key}", type=int, required=True)
    for key in ("path", "lfs", "xet"):
        p.add_argument(f"--{key}", required=True)
    p.set_defaults(func=cmd_pin_run)
    for name, func in (("check-download", cmd_check_download), ("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--selection", required=True)
        p.add_argument("--download-dir", required=True)
        if name != "check-download":
            p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
        p.set_defaults(func=func)
    sub.add_parser("selftest").set_defaults(func=cmd_selftest)
    args = parser.parse_args()
    try:
        return args.func(args)
    except RecipeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
