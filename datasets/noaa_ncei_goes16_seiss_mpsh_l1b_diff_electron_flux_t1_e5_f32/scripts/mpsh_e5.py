#!/usr/bin/env python3
"""GOES-16 SEISS MPS-HI L1b daily files: differential electron flux, telescope 1, band E5.

Subcommands:
  months           print the YYYYMM keys of the months that hold rule dates
  select           parse the monthly Apache listings and apply the selection
                   rule (every 10th UTC day from 2018-01-01 through
                   2025-04-07); write the selected date/filename/mtime table
  write-inventory  combine the selection with HTTP HEAD sizes into files.tsv
  check-listings   confirm every pinned filename is still listed upstream with
                   the pinned listing timestamp
  plan             promote finished .part pieces and write a curl config for
                   the byte ranges each day still needs (head/tail metadata
                   ranges first, then the DiffElectronFluxes chunk ranges and
                   the small label/product_time chunks)
  check-downloads  fully decode every day from its fetched ranges
  build            emit one raw little-endian float32 sample per kept UTC day
                   (DiffElectronFluxes[:, 0, 4]) plus the index

Only byte ranges of each daily NetCDF4/HDF5 file are fetched: a head and a tail
range that hold all HDF5 metadata used here, plus the exact stored byte range
of every chunk that is read.  The pieces are pasted into a zero-filled image of
the pinned file size and parsed with the pure-stdlib reader h5lite.py (copied
unchanged from datasets/noaa_ncei_goes16_seiss_sgps_l1b_solar_array_current_dn_u16).
Every chunk that is inflated must lie entirely inside fetched bytes, and every
version-2 metadata block is lookup3-checksummed, so a read of unfetched bytes
fails instead of returning zeros.  Variables are selected by link name.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from h5lite import H5Error, H5File  # noqa: E402

DATASET_ID = "noaa_ncei_goes16_seiss_mpsh_l1b_diff_electron_flux_t1_e5_f32"
SERIES_ID = "goes16_mpsh_t1_e5_diff_electron_flux_f32"
BASE_URL = (
    "https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/"
    "goes/goes16/l1b/seis-l1b-mpsh"
)
FIRST_DAY = dt.date(2018, 1, 1)   # first full year of the operational archive (starts 2017-12-16)
LAST_DAY = dt.date(2025, 4, 7)    # last GOES-16 (GOES-East) day in the archive
STEP_DAYS = 10
NAME_RE = re.compile(r"^ops_seis-l1b-mpsh_g16_d(\d{8})_v(\d+)-(\d+)-(\d+)\.nc$")
LISTING_RE = re.compile(
    r'href="(ops_seis-l1b-mpsh_g16_d\d{8}_v[0-9-]+\.nc)">[^<]*</a></td>'
    r'<td align="right">(\d{4}-\d\d-\d\d \d\d:\d\d)\s*</td>')

N_ROWS = 86400
N_TEL = 5
N_BAND = 10
ROW_ELEMS = N_TEL * N_BAND                                   # 50 float32 per row
TEL_INDEX = 0                                                # direction_label[0] = Telescope-1
BAND_INDEX = 4                                               # energy_electron_label[4] = ElectronEnergyBand-5
COLUMN = TEL_INDEX * N_BAND + BAND_INDEX                     # 4
CHUNK_ROWS = 2048
N_CHUNKS = (N_ROWS + CHUNK_ROWS - 1) // CHUNK_ROWS           # 43
CHUNK_BYTES = CHUNK_ROWS * ROW_ELEMS * 4                     # 409600
# HDF5 datatype messages: class 1 float32 v1 little-endian IEEE / float64 /
# class 3 fixed string of size 1.
F32_TYPE = bytes.fromhex("11201f000400000000002000170800177f000000")
F64_TYPE = bytes.fromhex("11203f000800000000004000340b0034ff030000")
STR1_TYPE = bytes.fromhex("1300000001000000")
FILL_WORD = 0xF2FC6F7C                                       # float32(-9.999999848243207e+30)
FILL_VALUE = struct.unpack("<f", struct.pack("<I", FILL_WORD))[0]
UNITS = "cm-2 sr-1 s-1 keV-1"
LONG_NAME = "differential electron flux at specific energy bands for each telescope's ten primary data channels"
VALID_RANGE = [-9999999.0, 9999999.0]
# netCDF dimension ids: 0 = telescope (5), 1 = electron energy band (10), 3 = time.
COORDS = {"DiffElectronFluxes": [3, 0, 1], "direction_label": [0, 6], "energy_electron_label": [1, 7]}
TITLE = "GOES-R Series Level 1b SEISS Magnetospheric Particle Sensor High Energy (MPS-HI) Product in Daily Aggregations"
LICENSE_ATTR = "Unclassified data."
TEL_LABEL = "Telescope-1"
BAND_LABEL = "ElectronEnergyBand-5"
TIME_FILL = -999.0
EPOCH = dt.datetime(2000, 1, 1, 12, 0, 0)
MAX_PRODUCT_ROWS = 5760                                      # 2880 30-s granules per day; repeated
                                                             # granule starts occur (2018-11-27 has 2881)
# (head bytes, tail bytes) tiers; the second tier is used only if the first
# does not contain every metadata block (probes: everything sits in the first
# ~160 KB and the last ~20 KB).
TIERS = ((262144, 65536), (4194304, 1048576))
PIECE_RE = re.compile(r"^(?:(head|tail)_(\d+)|r_(\d+)_(\d+))\.bin$")

# Day policy (identical in verify_mpsh_e5.py).
MAX_FILL_FRACTION = 0.10
MIN_DISTINCT_VALID = 1000


class RecipeError(ValueError):
    """Semantic validation failure."""


DECODE_ERRORS = (H5Error, RecipeError, struct.error, KeyError, IndexError, UnicodeDecodeError, zlib.error)


# ------------------------------------------------------------- selection
def selected_dates() -> list[dt.date]:
    out = []
    day = FIRST_DAY
    while day <= LAST_DAY:
        out.append(day)
        day += dt.timedelta(days=STEP_DAYS)
    return out


def month_keys() -> list[str]:
    return sorted({d.strftime("%Y%m") for d in selected_dates()})


def listed_names(listing_dir: Path) -> dict[str, list[tuple[str, str]]]:
    """date (YYYY-MM-DD) -> [(filename, listing mtime)] from the monthly listings."""
    by_date: dict[str, list[tuple[str, str]]] = {}
    for key in month_keys():
        path = listing_dir / f"{key}.html"
        if not path.is_file():
            raise RecipeError(f"missing listing {path}")
        text = path.read_text(encoding="utf-8", errors="replace")
        if "Index of" not in text:
            raise RecipeError(f"{path} is not an Apache directory listing")
        for name, mtime in sorted(set(LISTING_RE.findall(text))):
            m = NAME_RE.match(name)
            if not m:
                continue
            stamp = m.group(1)
            if stamp[:6] != key:
                raise RecipeError(f"{name} listed under month {key}")
            by_date.setdefault(f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:]}", []).append((name, mtime))
    return by_date


def version_key(name: str) -> tuple[int, int, int]:
    m = NAME_RE.match(name)
    assert m
    return int(m.group(2)), int(m.group(3)), int(m.group(4))


def cmd_select(args: argparse.Namespace) -> None:
    by_date = listed_names(Path(args.listings))
    lines = ["date\tfilename\tlisting_mtime"]
    missing = []
    for day in selected_dates():
        iso = day.isoformat()
        entries = by_date.get(iso, [])
        if not entries:
            missing.append(iso)      # no substitution: the day is simply not collected
            continue
        name, mtime = max(entries, key=lambda e: version_key(e[0]))
        lines.append(f"{iso}\t{name}\t{mtime}")
    Path(args.output).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"select: {len(selected_dates())} rule dates, {len(lines) - 1} listed, missing={missing}")


def cmd_write_inventory(args: argparse.Namespace) -> None:
    sel = [line.split("\t") for line in Path(args.selected).read_text(encoding="utf-8").splitlines()[1:]]
    sizes = {}
    for line in Path(args.heads).read_text(encoding="utf-8").splitlines():
        name, size = line.split("\t")[:2]
        sizes[name] = int(size)
    lines = ["date\tfilename\tsize_bytes\tlisting_mtime"]
    for date, name, mtime in sel:
        lines.append(f"{date}\t{name}\t{sizes[name]}\t{mtime}")
    Path(args.inventory).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"write-inventory: {len(lines) - 1} rows, full-file total {sum(sizes[n] for _d, n, _m in sel)} bytes")


def cmd_check_listings(args: argparse.Namespace) -> None:
    by_date = listed_names(Path(args.listings))
    rows = read_inventory(Path(args.inventory))
    for row in rows:
        entries = dict(by_date.get(row["date"], []))
        if row["filename"] not in entries:
            raise RecipeError(f"{row['filename']} is no longer listed upstream (listed: {sorted(entries)}); "
                              "re-run discover.sh and re-pin files.tsv")
        if entries[row["filename"]] != row["mtime"]:
            raise RecipeError(f"{row['filename']}: listing timestamp {entries[row['filename']]!r} != pinned "
                              f"{row['mtime']!r} (file was regenerated); re-run discover.sh")
        newer = [n for n in entries if version_key(n) > version_key(row["filename"])]
        if newer:
            print(f"warning: {row['date']} also lists newer versions {newer}; keeping pinned {row['filename']}")
    print(f"check-listings: all {len(rows)} pinned files are listed upstream with the pinned timestamps")


# ------------------------------------------------------------- inventory
def read_inventory(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != ["date", "filename", "size_bytes", "listing_mtime"]:
        raise RecipeError(f"unexpected inventory header in {path}")
    rule = {d.isoformat() for d in selected_dates()}
    rows = []
    for line in lines[1:]:
        date, name, size, mtime = line.split("\t")
        m = NAME_RE.match(name)
        if not m or m.group(1) != date.replace("-", ""):
            raise RecipeError(f"inventory filename {name} does not match date {date}")
        if date not in rule:
            raise RecipeError(f"inventory date {date} is not on the selection rule")
        if int(size) < 1_000_000:
            raise RecipeError(f"implausible pinned size for {name}")
        rows.append({"date": date, "filename": name, "size": int(size), "mtime": mtime})
    dates = [row["date"] for row in rows]
    if dates != sorted(set(dates)):
        raise RecipeError("inventory dates are not unique and sorted")
    return rows


def file_url(name: str) -> str:
    stamp = NAME_RE.match(name).group(1)
    return f"{BASE_URL}/{stamp[0:4]}/{stamp[4:6]}/{name}"


def day_dir(downloads: Path, row: dict) -> Path:
    return downloads / "days" / row["date"].replace("-", "")


# ---------------------------------------------------------------- pieces
def piece_span(name: str, size: int) -> tuple[int, int]:
    """(start, length) of a piece file name for a file of `size` bytes."""
    m = PIECE_RE.match(name)
    if not m:
        raise RecipeError(f"unexpected piece name {name}")
    if m.group(1) == "head":
        length = int(m.group(2))
        start = 0
    elif m.group(1) == "tail":
        length = int(m.group(2))
        start = size - length
    else:
        start, length = int(m.group(3)), int(m.group(4))
    if length <= 0 or start < 0 or start + length > size:
        raise RecipeError(f"piece {name} does not fit a {size}-byte file")
    return start, length


def head_name(head: int, size: int) -> str:
    return f"head_{min(head, size)}.bin"


def tail_name(tail: int, size: int) -> str:
    return f"tail_{min(tail, size)}.bin"


def load_image(directory: Path, size: int) -> tuple[bytes, list[tuple[int, int]]]:
    """Paste every complete piece into a zero image; return it with merged covered intervals."""
    image = bytearray(size)
    cover: list[tuple[int, int]] = []
    if directory.is_dir():
        pieces = sorted(p for p in directory.iterdir() if PIECE_RE.match(p.name))
    else:
        pieces = []
    for path in pieces:
        start, length = piece_span(path.name, size)
        data = path.read_bytes()
        if len(data) != length:
            raise RecipeError(f"{path}: {len(data)} bytes, want {length}")
        end = start + length
        for a, b in cover:
            lo, hi = max(a, start), min(b, end)
            if lo < hi and image[lo:hi] != data[lo - start:hi - start]:
                raise RecipeError(f"{path}: overlapping pieces disagree at bytes {lo}..{hi}")
        image[start:end] = data
        cover.append((start, end))
        cover.sort()
        merged: list[tuple[int, int]] = []
        for a, b in cover:
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], b))
            else:
                merged.append((a, b))
        cover = merged
    return bytes(image), cover


def covered(cover: list[tuple[int, int]], start: int, end: int) -> bool:
    return any(a <= start and end <= b for a, b in cover)


def require_covered(cover: list[tuple[int, int]], start: int, end: int, what: str) -> None:
    if not covered(cover, start, end):
        raise RecipeError(f"{what}: bytes {start}..{end} were not fetched")


# ---------------------------------------------------------------- decode
def unshuffle(data: bytes, element: int) -> bytes:
    """Inverse of the HDF5 byte-shuffle filter (all bytes 0, then all bytes 1, ...)."""
    if len(data) % element:
        raise RecipeError("shuffled buffer is not a whole number of elements")
    count = len(data) // element
    out = bytearray(len(data))
    for lane in range(element):
        out[lane::element] = data[lane * count:(lane + 1) * count]
    return bytes(out)


def inflate_exact(stored: bytes, want: int, what: str) -> bytes:
    inflater = zlib.decompressobj()
    plain = inflater.decompress(stored)
    if not inflater.eof or inflater.unused_data or len(plain) != want:
        raise RecipeError(f"{what}: inflated to {len(plain)} bytes (want {want}) or did not end cleanly")
    return plain


def check_pipeline(info: dict, element: int, what: str) -> None:
    filters = [(fid, values) for fid, _flags, values in info["filters"]]
    if len(filters) != 2 or filters[0] != (2, (element,)) or filters[1][0] != 1 or len(filters[1][1]) != 1:
        raise RecipeError(f"{what}: unexpected filter pipeline {info['filters']}")
    if info["layout_class"] != 2:
        raise RecipeError(f"{what}: layout class {info['layout_class']} is not chunked")


def leaf_entries(f: H5File, btree: int, rank: int, cover: list[tuple[int, int]], what: str) -> list:
    """Entries of a single-leaf version-1 chunk B-tree whose bytes were all fetched."""
    require_covered(cover, btree, btree + 24, f"{what} chunk B-tree header")
    if f.raw[btree:btree + 4] != b"TREE" or f.raw[btree + 5] != 0:
        raise RecipeError(f"{what}: chunk index is not a single version-1 B-tree leaf")
    used = struct.unpack_from("<H", f.raw, btree + 6)[0]
    key_size = 8 + 8 * rank
    require_covered(cover, btree, btree + 24 + used * (key_size + 8) + key_size, f"{what} chunk B-tree node")
    entries, _final = f.chunk_index(btree, rank)
    if len(entries) != used:
        raise RecipeError(f"{what}: chunk index entry count mismatch")
    return entries


def small_variable(f: H5File, addr: int, cover: list[tuple[int, int]], shape: tuple[int, int],
                   datatype: bytes, element: int, chunk_rows: int, what: str,
                   need_data: bool = True) -> tuple[list[tuple[int, int]], bytes]:
    """(chunk ranges, decoded bytes) of a rank-2 (rows, cols) variable chunked along rows."""
    info = f.dataset(addr)
    if info["shape"] != shape:
        raise RecipeError(f"{what}: shape {info['shape']} != {shape}")
    rows, cols = shape
    if info["datatype"] != datatype:
        raise RecipeError(f"{what}: datatype {info['datatype'].hex()}")
    check_pipeline(info, element, what)
    if tuple(info["chunk_dims"]) != (chunk_rows, cols, element):
        raise RecipeError(f"{what}: chunk dims {info['chunk_dims']}")
    n_chunks = (rows + chunk_rows - 1) // chunk_rows
    entries = leaf_entries(f, info["chunk_btree"], 3, cover, what)
    entries = sorted(entries, key=lambda e: tuple(e[2]))
    if [tuple(e[2]) for e in entries] != [(k * chunk_rows, 0, 0) for k in range(n_chunks)]:
        raise RecipeError(f"{what}: chunk offsets do not tile the variable")
    ranges = [(e[3], e[0]) for e in entries]
    if not need_data:
        return ranges, b""
    out = bytearray()
    for stored, mask, offs, caddr in entries:
        if mask != 0:
            raise RecipeError(f"{what}: chunk filter mask {mask}")
        require_covered(cover, caddr, caddr + stored, f"{what} chunk at row {offs[0]}")
        plain = inflate_exact(f.raw[caddr:caddr + stored], chunk_rows * cols * element, f"{what} chunk {offs[0]}")
        out += unshuffle(plain, element)
    return ranges, bytes(out[:rows * cols * element])


def check_globals(attrs: dict, filename: str, date: str) -> None:
    expected = {
        "dataset_name": filename,
        "platform_ID": "G16",
        "orbital_slot": "GOES-East",
        "license": LICENSE_ATTR,
        "title": TITLE,
        "time_coverage_start": f"{date}T00:00:00.000Z",
    }
    for key, value in expected.items():
        if attrs.get(key) != value:
            raise RecipeError(f"global attribute {key}={attrs.get(key)!r} != {value!r}")
    if not str(attrs.get("institution", "")).startswith("DOC/NOAA/NESDIS"):
        raise RecipeError(f"global institution {attrs.get('institution')!r}")


def open_day(image: bytes, filename: str, date: str, index: str) -> tuple[H5File, dict]:
    f = H5File(image)
    if f.superblock_version not in (0, 2):
        raise RecipeError(f"superblock version {f.superblock_version}")
    links = f.links(f.root_addr, index)
    check_globals(f.attributes(f.root_addr), filename, date)
    for name in ("DiffElectronFluxes", "direction_label", "energy_electron_label", "product_time"):
        if name not in links:
            raise RecipeError(f"missing variable {name}")
    return f, links


def coords_or_absent(attrs: dict, name: str) -> list[int]:
    """The netCDF-4 dimension-id hint `_Netcdf4Coordinates`, or the expected ids when it is absent.

    Some GOES-16 MPS-HI files (e.g. 2020-12-26, 2021-01-05; reprocessed early 2021) omit
    this optional netCDF-C hint entirely.  It is checked exactly whenever present; when
    absent, the axis order is still pinned by the dataset shape (86400, 5, 10), whose
    telescope (5) and band (10) extents are distinct, and by the decoded labels.
    """
    return attrs.get("_Netcdf4Coordinates", COORDS[name])


def flux_chunks(f: H5File, links: dict, cover: list[tuple[int, int]]) -> list[tuple[int, int, int]]:
    """[(row0, address, stored size)] of DiffElectronFluxes after all layout/attribute checks."""
    addr = links["DiffElectronFluxes"]
    attrs = f.attributes(addr)
    if (attrs.get("units"), attrs.get("long_name"), attrs.get("_FillValue"), attrs.get("valid_range"),
            coords_or_absent(attrs, "DiffElectronFluxes")) != (UNITS, LONG_NAME, [FILL_VALUE], VALID_RANGE,
                                                                COORDS["DiffElectronFluxes"]):
        raise RecipeError(f"DiffElectronFluxes attributes {attrs}")
    info = f.dataset(addr)
    if info["shape"] != (N_ROWS, N_TEL, N_BAND) or info["datatype"] != F32_TYPE:
        raise RecipeError(f"DiffElectronFluxes shape/datatype {info['shape']} {info['datatype'].hex()}")
    check_pipeline(info, 4, "DiffElectronFluxes")
    if tuple(info["chunk_dims"]) != (CHUNK_ROWS, N_TEL, N_BAND, 4):
        raise RecipeError(f"DiffElectronFluxes chunk dims {info['chunk_dims']}")
    entries = leaf_entries(f, info["chunk_btree"], 4, cover, "DiffElectronFluxes")
    entries = sorted(entries, key=lambda e: tuple(e[2]))
    if [tuple(e[2]) for e in entries] != [(k * CHUNK_ROWS, 0, 0, 0) for k in range(N_CHUNKS)]:
        raise RecipeError(f"DiffElectronFluxes chunk offsets do not tile the variable ({len(entries)} chunks)")
    out = []
    for stored, mask, offs, caddr in entries:
        if mask != 0:
            raise RecipeError(f"DiffElectronFluxes chunk filter mask {mask}")
        if caddr + stored > len(f.raw):
            raise RecipeError("DiffElectronFluxes chunk exceeds file")
        out.append((offs[0], caddr, stored))
    return out


def label_at(f: H5File, links: dict, name: str, cover: list[tuple[int, int]], shape: tuple[int, int],
             index: int) -> str:
    attrs = f.attributes(links[name])
    if coords_or_absent(attrs, name) != COORDS[name]:
        raise RecipeError(f"{name} dimension ids {attrs.get('_Netcdf4Coordinates')}")
    _ranges, raw = small_variable(f, links[name], cover, shape, STR1_TYPE, 1, shape[0], name)
    width = shape[1]
    return raw[index * width:(index + 1) * width].split(b"\x00", 1)[0].decode("ascii")


def check_product_time(f: H5File, links: dict, cover: list[tuple[int, int]], date: str) -> int:
    rows = f.dataset(links["product_time"])["shape"][0]
    if not 1 <= rows <= MAX_PRODUCT_ROWS:
        raise RecipeError(f"product_time rows {rows}")
    _ranges, raw = small_variable(f, links["product_time"], cover, (rows, 2), F64_TYPE, 8, 256, "product_time")
    values = struct.unpack(f"<{2 * rows}d", raw)
    starts = [values[2 * i] for i in range(rows) if values[2 * i] != TIME_FILL]
    if not starts:
        raise RecipeError("product_time is all fill")
    day0 = (dt.datetime.fromisoformat(date) - EPOCH).total_seconds()
    # Granule starts must be non-decreasing; a repeated start (a short granule
    # followed by the full granule for the same 30-s slot, as on 2018-11-27)
    # is upstream product metadata and does not affect the 86,400-row flux grid.
    if any(b < a for a, b in zip(starts, starts[1:])):
        raise RecipeError("product_time start times decrease")
    if len(set(starts)) > N_ROWS // 30:
        raise RecipeError(f"product_time has {len(set(starts))} distinct granule starts")
    if starts[0] < day0 or starts[-1] >= day0 + N_ROWS:
        raise RecipeError(f"product_time {starts[0] - day0:.0f}..{starts[-1] - day0:.0f} s is outside the UTC day")
    return len(set(starts))


def required_ranges(image: bytes, cover: list[tuple[int, int]], filename: str, date: str) -> list[tuple[int, int]]:
    """Byte ranges (start, length) of every chunk that decode_day reads."""
    f, links = open_day(image, filename, date, "name")
    ranges = [(addr, stored) for _row, addr, stored in flux_chunks(f, links, cover)]
    for name, shape in (("direction_label", (N_TEL, 11)), ("energy_electron_label", (N_BAND, 24))):
        ranges += small_variable(f, links[name], cover, shape, STR1_TYPE, 1, shape[0], name, need_data=False)[0]
    rows = f.dataset(links["product_time"])["shape"][0]
    if not 1 <= rows <= MAX_PRODUCT_ROWS:
        raise RecipeError(f"product_time rows {rows}")
    ranges += small_variable(f, links["product_time"], cover, (rows, 2), F64_TYPE, 8, 256, "product_time",
                             need_data=False)[0]
    return ranges


def decode_image(image: bytes, cover: list[tuple[int, int]], filename: str, date: str,
                 index: str = "name") -> tuple[bytes, dict]:
    """Return the 86,400 little-endian float32 words of DiffElectronFluxes[:, 0, 4] and metadata."""
    f, links = open_day(image, filename, date, index)
    tel = label_at(f, links, "direction_label", cover, (N_TEL, 11), TEL_INDEX)
    band = label_at(f, links, "energy_electron_label", cover, (N_BAND, 24), BAND_INDEX)
    if (tel, band) != (TEL_LABEL, BAND_LABEL):
        raise RecipeError(f"selected channel is ({tel!r}, {band!r}), want ({TEL_LABEL!r}, {BAND_LABEL!r})")
    column = bytearray()
    stored_bytes = 0
    for row0, caddr, stored in flux_chunks(f, links, cover):
        require_covered(cover, caddr, caddr + stored, f"DiffElectronFluxes chunk at row {row0}")
        plain = inflate_exact(f.raw[caddr:caddr + stored], CHUNK_BYTES, f"DiffElectronFluxes chunk {row0}")
        table = memoryview(unshuffle(plain, 4)).cast("I")
        take = min(CHUNK_ROWS, N_ROWS - row0)
        column += table[COLUMN::ROW_ELEMS][:take].tobytes()
        stored_bytes += stored
    if len(column) != 4 * N_ROWS:
        raise RecipeError("decoded column is not 86400 float32 values")
    meta = {
        "product_granules": check_product_time(f, links, cover, date),
        "telescope_label": tel,
        "band_label": band,
        "superblock_version": f.superblock_version,
        "flux_stored_bytes": stored_bytes,
        "checked_metadata_blocks": f.checked_blocks,
    }
    return bytes(column), meta


def decode_day(directory: Path, row: dict, index: str = "name") -> tuple[bytes, dict]:
    image, cover = load_image(directory, row["size"])
    return decode_image(image, cover, row["filename"], row["date"], index)


def profile(payload: bytes) -> dict:
    if len(payload) != 4 * N_ROWS:
        raise RecipeError("payload length is not 86400 float32 values")
    words = struct.unpack(f"<{N_ROWS}I", payload)
    values = struct.unpack(f"<{N_ROWS}f", payload)
    fill = nan = zero = negative = 0
    distinct = set()
    lo = hi = None
    for word, value in zip(words, values):
        if word == FILL_WORD:
            fill += 1
            continue
        if (word & 0x7F800000) == 0x7F800000:
            if word & 0x007FFFFF:
                nan += 1
                continue
            raise RecipeError("infinite flux value")
        distinct.add(word)
        if value == 0.0:
            zero += 1
        elif value < 0.0:
            negative += 1
        if lo is None or value < lo:
            lo = value
        if hi is None or value > hi:
            hi = value
    return {
        "fill_count": fill,
        "nan_count": nan,
        "missing_fraction": round((fill + nan) / N_ROWS, 6),
        "zero_count": zero,
        "negative_count": negative,
        "distinct_valid": len(distinct),
        "min": lo,
        "max": hi,
    }


def day_is_kept(prof: dict) -> tuple[bool, str]:
    if prof["missing_fraction"] > MAX_FILL_FRACTION:
        return False, f"fill/NaN fraction {prof['missing_fraction']} > {MAX_FILL_FRACTION}"
    if prof["distinct_valid"] < MIN_DISTINCT_VALID:
        return False, f"only {prof['distinct_valid']} distinct valid values"
    return True, ""


# -------------------------------------------------------------- planning
def promote_parts(directory: Path, row: dict) -> None:
    """Rename complete .part pieces (head/tail also need a matching Content-Range)."""
    for part in sorted(directory.glob("*.bin.part")):
        name = part.name[:-5]
        start, length = piece_span(name, row["size"])
        if part.stat().st_size != length:
            print(f"discarding incomplete {row['date']}/{part.name} ({part.stat().st_size}/{length} B)")
            part.unlink()
            continue
        if name.startswith(("head_", "tail_")):
            header = directory / (name[:-4] + ".hdr")
            text = header.read_text(encoding="latin-1") if header.is_file() else ""
            ranges = re.findall(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)", text)
            if not ranges or tuple(map(int, ranges[-1])) != (start, start + length - 1, row["size"]):
                print(f"discarding {row['date']}/{part.name}: Content-Range {ranges[-1:] or 'missing'} "
                      f"!= {start}-{start + length - 1}/{row['size']}")
                part.unlink()
                continue
        part.rename(directory / name)


def day_requests(directory: Path, row: dict, tiers=TIERS) -> tuple[list[tuple[str, int, int]], str]:
    """Pieces (name, start, length) a day still needs, and the planning stage reached."""
    size = row["size"]
    have = {p.name for p in directory.iterdir()} if directory.is_dir() else set()
    last: Exception | None = None
    for number, (head, tail) in enumerate(tiers):
        need = [n for n in (head_name(head, size), tail_name(tail, size)) if n not in have]
        if need:
            return [(n, *piece_span(n, size)) for n in need], f"metadata_tier{number}"
        image, cover = load_image(directory, size)
        try:
            ranges = required_ranges(image, cover, row["filename"], row["date"])
        except DECODE_ERRORS as exc:
            last = exc
            continue
        missing = sorted({(f"r_{s}_{n}.bin", s, n) for s, n in ranges if not covered(cover, s, s + n)})
        return missing, "chunks" if missing else "complete"
    raise RecipeError(f"{row['filename']}: metadata not resolvable from the largest head/tail tier: {last}")


def curl_entry(url: str, path: Path, start: int, length: int, header: Path | None, user_agent: str) -> str:
    lines = [
        "next", "fail", "silent", "show-error", "location",
        "retry = 5", "retry-delay = 5", "retry-all-errors", "connect-timeout = 30",
        "speed-limit = 1024", "speed-time = 120",
        f"max-filesize = {length}",
        f'user-agent = "{user_agent}"',
        f'url = "{url}"',
        f'range = "{start}-{start + length - 1}"',
        f'output = "{path}"',
    ]
    if header is not None:
        lines.append(f'dump-header = "{header}"')
    return "\n".join(lines) + "\n"


def cmd_plan(args: argparse.Namespace) -> None:
    rows = read_inventory(Path(args.inventory))
    downloads = Path(args.downloads)
    stages: dict[str, int] = {}
    pending_bytes = 0
    n_pending = 0
    with open(args.config, "w", encoding="utf-8") as fh:
        for row in rows:
            directory = day_dir(downloads, row)
            directory.mkdir(parents=True, exist_ok=True)
            promote_parts(directory, row)
            requests, stage = day_requests(directory, row)
            stages[stage] = stages.get(stage, 0) + 1
            for name, start, length in requests:
                header = directory / (name[:-4] + ".hdr") if name.startswith(("head_", "tail_")) else None
                fh.write(curl_entry(file_url(row["filename"]), directory / (name + ".part"), start, length,
                                    header, args.user_agent))
                pending_bytes += length
                n_pending += 1
    print(f"plan: days by stage {dict(sorted(stages.items()))}; pending pieces={n_pending} bytes={pending_bytes}")


def pieces_digest(directory: Path, size: int) -> tuple[int, int, str]:
    digest = hashlib.sha256()
    count = total = 0
    for path in sorted(directory.iterdir(), key=lambda p: p.name):
        if not PIECE_RE.match(path.name):
            continue
        start, length = piece_span(path.name, size)
        data = path.read_bytes()
        digest.update(f"{start}:{length}\n".encode())
        digest.update(data)
        count += 1
        total += len(data)
    return count, total, digest.hexdigest()


def cmd_check_downloads(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    rows = read_inventory(Path(args.inventory))
    lines = ["date\tfilename\tpieces\tpiece_bytes\tpieces_sha256\tpayload_sha256"]
    total = 0
    for number, row in enumerate(rows, 1):
        directory = day_dir(downloads, row)
        try:
            payload, _meta = decode_day(directory, row)
            profile(payload)
        except DECODE_ERRORS as exc:
            raise RecipeError(f"{row['filename']}: {exc}") from exc
        count, size, digest = pieces_digest(directory, row["size"])
        total += size
        lines.append(f"{row['date']}\t{row['filename']}\t{count}\t{size}\t{digest}\t{hashlib.sha256(payload).hexdigest()}")
        if number % 25 == 0:
            print(f"checked {number}/{len(rows)}")
    (downloads / "observed_sha256.tsv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"check-downloads: {len(rows)} days decode to valid DiffElectronFluxes[:,0,4] series; "
          f"fetched piece bytes={total}")


# -------------------------------------------------------------- build
def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    downloads = data_root / "downloads" / DATASET_ID
    rows = read_inventory(Path(args.inventory))
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID
    for directory in (sample_dir, index_dir, filtered):
        directory.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.f32"):
        stale.unlink()
    index_rows = []
    excluded = []
    days = []
    for number, row in enumerate(rows, 1):
        payload, meta = decode_day(day_dir(downloads, row), row)
        prof = profile(payload)
        keep, reason = day_is_kept(prof)
        days.append({"date": row["date"], "kept": keep, "reason": reason, "meta": meta, "profile": prof})
        if not keep:
            excluded.append({"date": row["date"], "reason": reason})
            print(f"exclude {row['date']}: {reason}")
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['date'].replace('-', '')}.f32"
        (data_root / rel).write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "float_format": "ieee754",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": N_ROWS,
            "date": row["date"],
            "source_file": row["filename"],
            "source_variable": "DiffElectronFluxes[:,0,4]",
            "superblock_version": meta["superblock_version"],
            "fill_count": prof["fill_count"],
            "nan_count": prof["nan_count"],
            "zero_count": prof["zero_count"],
            "negative_count": prof["negative_count"],
            "distinct_valid": prof["distinct_valid"],
            "min": prof["min"],
            "max": prof["max"],
        })
        if number % 25 == 0:
            print(f"built {number}/{len(rows)}")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for item in index_rows:
            fh.write(json.dumps(item, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "rule_dates": len(selected_dates()),
        "inventory_days": len(rows),
        "kept_days": len(index_rows),
        "excluded_days": excluded,
        "max_fill_fraction": MAX_FILL_FRACTION,
        "min_distinct_valid": MIN_DISTINCT_VALID,
        "series": {
            SERIES_ID: {
                "sample_count": len(index_rows),
                "total_size_bytes": sum(item["sample_size_bytes"] for item in index_rows),
                "fill_values": sum(item["fill_count"] for item in index_rows),
                "nan_values": sum(item["nan_count"] for item in index_rows),
                "zero_values": sum(item["zero_count"] for item in index_rows),
                "negative_values": sum(item["negative_count"] for item in index_rows),
                "days_with_fill": sum(1 for item in index_rows if item["fill_count"]),
                "max_day_fill_fraction": max((item["fill_count"] / N_ROWS for item in index_rows), default=0),
                "min_day_distinct_valid": min((item["distinct_valid"] for item in index_rows), default=0),
                "min": min((item["min"] for item in index_rows), default=None),
                "max": max((item["max"] for item in index_rows), default=None),
            }
        },
        "days": days,
    }
    (filtered / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    info = stats["series"][SERIES_ID]
    print(f"series {SERIES_ID}: samples={info['sample_count']} bytes={info['total_size_bytes']} "
          f"fill={info['fill_values']} (days with fill {info['days_with_fill']}) nan={info['nan_values']} "
          f"zero={info['zero_values']} negative={info['negative_values']} "
          f"max_day_fill={info['max_day_fill_fraction']:.4f} min_distinct={info['min_day_distinct_valid']} "
          f"range={info['min']}..{info['max']}")
    print(f"build: kept {len(index_rows)}/{len(rows)} days, excluded {len(excluded)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("months")
    p = sub.add_parser("select")
    p.add_argument("--listings", required=True)
    p.add_argument("--output", required=True)
    p = sub.add_parser("write-inventory")
    p.add_argument("--selected", required=True)
    p.add_argument("--heads", required=True)
    p.add_argument("--inventory", required=True)
    p = sub.add_parser("check-listings")
    p.add_argument("--listings", required=True)
    p.add_argument("--inventory", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--user-agent", default="openzl-public-datasets-goes16-mpsh/1.0")
    p = sub.add_parser("check-downloads")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p = sub.add_parser("build")
    p.add_argument("--inventory", required=True)
    p.add_argument("--data-root", required=True)
    args = parser.parse_args()
    if args.command == "months":
        print("\n".join(month_keys()))
        return
    commands = {"select": cmd_select, "write-inventory": cmd_write_inventory, "check-listings": cmd_check_listings,
                "plan": cmd_plan, "check-downloads": cmd_check_downloads, "build": cmd_build}
    try:
        commands[args.command](args)
    except (RecipeError, H5Error) as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
