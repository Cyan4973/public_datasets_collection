#!/usr/bin/env python3
"""Shared helpers for bounded CA21_Salt / CA21_Ferrum LAZ prefixes.

A tile's sample source is two byte ranges of the delivered LAZ file:
  * the prefix  bytes [0, prefix_bytes): LAS header, VLRs, the 8-byte chunk
    table pointer at offset_to_point_data and the first min(N_CHUNKS, n_chunks)
    LASzip chunks (the whole point region when the tile has <= 10 chunks);
  * the tail    bytes [table_offset, file_size): the LASzip chunk table.
The chunk table gives each chunk's exact compressed byte length, so the
prefix ends exactly on a chunk boundary.

Used by resolve_sources.py (discovery), check_payload.py (download) and
build_normals.py. verify_normals.py deliberately does NOT use this module: it
re-reads the header, extra-bytes descriptor and chunk table through
tools/laz/laszip.py (read_header / read_chunk_table / iter_chunks) on a sparse
reconstruction of the file, and parses the descriptor itself.
"""
import struct

N_CHUNKS = 10
CHUNK_POINTS = 50000
RLEN = 29                      # 20 POINT10 + 6 RGB12 + 3 extra bytes
NORMAL_OFFSET = 26             # record offset of the char[3] 'normals' triple
MIN_POINTS = 1000
GENERATOR = "Agisoft Metashape"


def parse_header(raw, laszip):
    """Header + VLRs + LASzip VLR + chunk table pointer from a LAZ prefix."""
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


def extra_bytes_descriptors(hdr):
    """All LAS 1.4-style extra-bytes descriptors (LASF_Spec record 4)."""
    out = []
    for vlr in hdr["vlrs"]:
        if vlr["user_id"] == "LASF_Spec" and vlr["record_id"] == 4:
            d = vlr["data"]
            if len(d) % 192:
                raise ValueError(f"extra-bytes VLR length {len(d)} not a multiple of 192")
            for i in range(0, len(d), 192):
                e = d[i:i + 192]
                out.append({
                    "data_type": e[2],
                    "options": e[3],
                    "name": e[4:36].split(b"\0", 1)[0].decode("ascii", "replace"),
                    "scale": struct.unpack_from("<3d", e, 112),
                    "offset": struct.unpack_from("<3d", e, 136),
                    "description": e[160:192].split(b"\0", 1)[0].decode("ascii", "replace"),
                })
    return out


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


def chunk_points(point_count, n_taken):
    """Points per taken chunk: 50,000 each, the tile's last chunk may be short."""
    n_total = -(-point_count // CHUNK_POINTS)
    out = []
    for c in range(n_taken):
        out.append(point_count - CHUNK_POINTS * c if c == n_total - 1 else CHUNK_POINTS)
    return out


def check_layout(hdr):
    """Layout every selected tile must share. Returns a reason or ''."""
    lz = hdr["laszip"]
    items = tuple((it["name"], it["version"], it["size"]) for it in lz["items"])
    if hdr["version"] != "1.2":
        return f"LAS {hdr['version']} (not 1.2)"
    if hdr["generating_software"] != GENERATOR:
        return f"generating software {hdr['generating_software']!r}"
    if hdr["point_format"] != 2 or not hdr["compressed"] or hdr["point_record_length"] != RLEN:
        return f"pf{hdr['point_format']} rl{hdr['point_record_length']}"
    if tuple(hdr["scale"]) != (0.001, 0.001, 0.001):
        return f"scale {hdr['scale']}"
    if lz["compressor"] != 2 or lz["coder"] != 0 or lz["chunk_size"] != CHUNK_POINTS:
        return f"compressor {lz['compressor']} chunk {lz['chunk_size']}"
    if items != (("POINT10", 2, 20), ("RGB12", 2, 6), ("BYTE", 2, 3)):
        return f"items {items}"
    eb = extra_bytes_descriptors(hdr)
    if len(eb) != 1:
        return f"{len(eb)} extra-bytes descriptors"
    if eb[0]["data_type"] != 22 or eb[0]["name"] != "normals":
        return f"extra bytes type {eb[0]['data_type']} name {eb[0]['name']!r}"
    return ""
