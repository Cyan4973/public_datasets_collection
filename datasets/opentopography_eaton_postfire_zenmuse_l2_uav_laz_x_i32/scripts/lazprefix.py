#!/usr/bin/env python3
"""Small shared helpers for bounded LAZ prefixes (discovery, download check, build).

A survey's sample source is two byte ranges of the delivered LAZ file:
  * the prefix  bytes [0, prefix_bytes): LAS header, VLRs, the 8-byte chunk
    table pointer at offset_to_point_data and the first N_CHUNKS LASzip chunks;
  * the tail    bytes [table_offset, file_size): the LASzip chunk table.
The chunk table gives each chunk's exact compressed byte length, so the
prefix ends exactly on a chunk boundary.

verify_x.py deliberately does NOT use this module: it re-reads the chunk table
through tools/laz/laszip.py (read_chunk_table / iter_chunks) on a sparse
reconstruction of the file.
"""
import struct

N_CHUNKS = 10
CHUNK_POINTS = 50000
RLEN = 34


def parse_header(raw, laszip):
    """Header + VLRs + LASzip VLR from the first bytes of a LAZ file."""
    hdr = laszip._parse_header_bytes(raw[:375], 0)
    if len(raw) < hdr["offset_to_point_data"] + 8:
        raise ValueError("prefix shorter than the header + chunk table pointer")
    hdr["vlrs"] = laszip._parse_vlrs(raw[: hdr["offset_to_point_data"]], hdr)
    hdr["laszip"] = None
    for vlr in hdr["vlrs"]:
        if vlr["user_id"] == laszip.LASZIP_USER_ID and vlr["record_id"] == laszip.LASZIP_RECORD_ID:
            hdr["laszip"] = laszip.parse_laszip_vlr(vlr["data"])
    if hdr["laszip"] is None:
        raise ValueError("no LASzip VLR")
    (hdr["table_pointer"],) = struct.unpack_from("<q", raw, hdr["offset_to_point_data"])
    return hdr


def decode_chunk_table(tail, laszip):
    """Decode a fixed-chunk-size LASzip chunk table (version 0).

    Returns (chunk_byte_sizes, bytes_consumed). Same algorithm as LASzip:
    integer compressor (32 bits, 2 contexts), byte sizes in context 1.
    """
    version, n = struct.unpack_from("<II", tail, 0)
    if version != 0:
        raise ValueError(f"chunk table version {version}")
    dec = laszip.ArithmeticDecoder(bytes(tail[8:]) + bytes(16), 0)
    ic = laszip.IntegerDecompressor(32, 2)
    prev = 0
    sizes = []
    for _ in range(n):
        prev = ic.decompress(dec, prev, 1)
        if prev <= 0:
            raise ValueError("non-positive chunk size")
        sizes.append(prev)
    return sizes, 8 + dec.pos


def check_layout(hdr):
    """Survey-wide constants every selected file must share. Returns a reason or ''."""
    lz = hdr["laszip"]
    items = tuple((it["name"], it["version"]) for it in lz["items"])
    if hdr["version"] != "1.3":
        return f"LAS {hdr['version']} (not 1.3)"
    if hdr["point_format"] != 3 or not hdr["compressed"] or hdr["point_record_length"] != RLEN:
        return f"pf{hdr['point_format']} rl{hdr['point_record_length']}"
    if tuple(hdr["scale"]) != (0.0001, 0.0001, 0.0001):
        return f"scale {hdr['scale']}"
    if lz["compressor"] != 2 or lz["coder"] != 0 or lz["chunk_size"] != CHUNK_POINTS:
        return f"compressor {lz['compressor']} chunk {lz['chunk_size']}"
    if items != (("POINT10", 2), ("GPSTIME11", 2), ("RGB12", 2)):
        return f"items {items}"
    return ""
