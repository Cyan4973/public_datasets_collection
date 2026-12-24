#!/usr/bin/env python3
"""Shared helpers for bounded prefixes of NOAA OCM COPC tiles (projects 8788, 6311).

A tile's sample source is two byte ranges of the delivered .copc.laz file:
  * the prefix  bytes [0, prefix_bytes): LAS 1.4 header, VLRs (COPC info,
    LASzip, projection), the 8-byte chunk table pointer at
    offset_to_point_data and the leading whole COPC/LASzip chunks, the
    smallest number of them that holds >= MIN_PREFIX_POINTS points (the whole
    point region when the tile is smaller);
  * the tail    bytes [table_offset, file_size): the LASzip variable-size
    chunk table followed by the EVLRs (COPC hierarchy, PDAL metadata, ...).
The chunk table gives every chunk's exact point count and compressed byte
length, so the prefix ends exactly on a chunk boundary.

Used by resolve_sources.py (discovery), check_payload.py (download) and
build_agc.py. verify_agc.py deliberately does NOT use this module: it
re-reads header and chunk table through tools/laz/laszip.py (read_header /
read_chunk_table / iter_chunks) on a sparse reconstruction of the file.
"""
import struct

MIN_PREFIX_POINTS = 1_250_000
USER_DATA_OFFSET = 17          # PDRF 6/7 record byte 17 = User Data
# Field-identity band. NERC-ARF quotes "typical values 110-180" for the Leica
# AGC code; the probed tiles span 119-196 (8788 STAC whole-tile stats 137-189).
# The band rejects zero-filled User Data (unpopulated flightlines), 0/1 flag
# bytes (LP360 reprocessing) and SPL100-style beamlet IDs 0-99 while
# admitting the bright/dark operating points of one sensor.
AGC_MIN, AGC_MAX = 100, 220
AGC_MAX_DISTINCT = 64          # an AGC staircase uses few codes; a beamlet ID uses ~100

# project -> (point format, record length, LASzip items)
PROJECTS = {
    "8788": (6, 30, (("POINT14", 3, 30),)),
    "6311": (7, 36, (("POINT14", 3, 30), ("RGB14", 3, 6))),
}


def parse_header(raw, laszip):
    """Header + VLRs + LASzip VLR + COPC info + chunk table pointer from a prefix."""
    hdr = laszip._parse_header_bytes(raw[:375], 0)
    if len(raw) < hdr["offset_to_point_data"] + 8:
        raise ValueError("prefix shorter than the header + chunk table pointer")
    hdr["vlrs"] = laszip._parse_vlrs(raw[: hdr["offset_to_point_data"]], hdr)
    hdr["laszip"] = None
    hdr["copc"] = None
    for vlr in hdr["vlrs"]:
        if vlr["user_id"] == laszip.LASZIP_USER_ID and vlr["record_id"] == laszip.LASZIP_RECORD_ID:
            hdr["laszip"] = laszip.parse_laszip_vlr(vlr["data"])
        if vlr["user_id"] == "copc" and vlr["record_id"] == 1:
            hdr["copc"] = struct.unpack_from("<5dQQ2d", vlr["data"], 0)
    if hdr["laszip"] is None:
        raise ValueError("no LASzip VLR")
    (hdr["table_pointer"],) = struct.unpack_from("<q", raw, hdr["offset_to_point_data"])
    return hdr


def check_layout(hdr, project):
    """Layout every selected tile of a project must share. Returns a reason or ''."""
    pf, rlen, items_want = PROJECTS[project]
    lz = hdr["laszip"]
    items = tuple((it["name"], it["version"], it["size"]) for it in lz["items"])
    if hdr["version"] != "1.4":
        return f"LAS {hdr['version']} (not 1.4)"
    if hdr["point_format"] != pf or not hdr["compressed"] or hdr["point_record_length"] != rlen:
        return f"pf{hdr['point_format']} rl{hdr['point_record_length']} (want pf{pf} rl{rlen})"
    if hdr["copc"] is None:
        return "no COPC info VLR"
    if lz["compressor"] != 3 or lz["coder"] != 0 or not lz["variable_chunks"]:
        return f"compressor {lz['compressor']} variable={lz['variable_chunks']}"
    if items != items_want:
        return f"items {items}"
    if tuple(hdr["scale"]) != (0.01, 0.01, 0.01):
        return f"scale {hdr['scale']}"
    return ""


def decode_chunk_table(tail, laszip):
    """Decode a variable-size LASzip chunk table (version 0).

    Returns ([(point_count, byte_count), ...], bytes_consumed). Same
    algorithm as LASzip: integer compressor (32 bits, 2 contexts), point
    counts in context 0, byte sizes in context 1.
    """
    version, n = struct.unpack_from("<II", tail, 0)
    if version != 0:
        raise ValueError(f"chunk table version {version}")
    dec = laszip.ArithmeticDecoder(bytes(tail[8:]) + bytes(64), 0)
    ic = laszip.IntegerDecompressor(32, 2)
    pc = pb = 0
    out = []
    for _ in range(n):
        pc = ic.decompress(dec, pc, 0)
        pb = ic.decompress(dec, pb, 1)
        if pb <= 0 or (pc & 0xFFFFFFFF) <= 0:
            raise ValueError("non-positive chunk entry")
        out.append((pc & 0xFFFFFFFF, pb))
    return out, 8 + dec.pos


def prefix_take(entries):
    """Number of leading chunks: smallest k with sum(points) >= MIN_PREFIX_POINTS."""
    total = 0
    for k, (count, _) in enumerate(entries, 1):
        total += count
        if total >= MIN_PREFIX_POINTS:
            return k
    return len(entries)


def agc_problem(values):
    """Field-identity check on decoded User Data bytes. Returns a reason or ''."""
    if not values:
        return "no values"
    lo, hi = min(values), max(values)
    distinct = len(set(values))
    if lo < AGC_MIN or hi > AGC_MAX:
        return f"User Data range {lo}..{hi} outside AGC band {AGC_MIN}..{AGC_MAX}"
    if distinct > AGC_MAX_DISTINCT:
        return f"{distinct} distinct User Data codes (> {AGC_MAX_DISTINCT})"
    return ""
