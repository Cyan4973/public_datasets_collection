#!/usr/bin/env python3
"""Shared helpers for bounded LAS/LAZ prefixes (discovery, download check, build).

A file's sample source is one or two byte ranges of the delivered file:
  * LAZ prefix  bytes [0, prefix_bytes): LAS header, VLRs, the 8-byte chunk
    table pointer at offset_to_point_data and the first N_CHUNKS LASzip chunks;
  * LAZ tail    bytes [table_offset, file_size): the LASzip chunk table, which
    gives each chunk's exact compressed byte length, so the prefix ends
    exactly on a chunk boundary;
  * LAS prefix  bytes [0, offset_to_point_data + NPTS * record_length) of an
    uncompressed LAS file (no tail).

verify_x.py deliberately does NOT use this module: it re-reads headers and
chunk tables through tools/laz/laszip.py (read_header / read_chunk_table /
iter_chunks) on a sparse reconstruction of each file.
"""
import struct

N_CHUNKS = 40
CHUNK_POINTS = 50000
NPTS = N_CHUNKS * CHUNK_POINTS
XY_SCALE = 0.001
SOFTWARE_PREFIX = "ERDAS IMAGINE"
# point data record format -> (record length, LASzip items when compressed)
LAYOUTS = {
    0: (20, (("POINT10", 2),)),
    2: (26, (("POINT10", 2), ("RGB12", 2))),
}


def parse_header(raw, laszip):
    """Header + VLRs (+ LASzip VLR and chunk table pointer) from a file's first bytes."""
    hdr = laszip._parse_header_bytes(raw[:375], 0)
    otp = hdr["offset_to_point_data"]
    need = otp + 8 if hdr["compressed"] else otp
    if len(raw) < need:
        raise ValueError("prefix shorter than the header block")
    hdr["vlrs"] = laszip._parse_vlrs(raw[:otp], hdr)
    hdr["laszip"] = None
    for vlr in hdr["vlrs"]:
        if vlr["user_id"] == laszip.LASZIP_USER_ID and vlr["record_id"] == laszip.LASZIP_RECORD_ID:
            hdr["laszip"] = laszip.parse_laszip_vlr(vlr["data"])
    hdr["table_pointer"] = None
    if hdr["compressed"]:
        if hdr["laszip"] is None:
            raise ValueError("compressed file without a LASzip VLR")
        (hdr["table_pointer"],) = struct.unpack_from("<q", raw, otp)
    hdr["generating_software_raw"] = raw[58:90]
    return hdr


def software(hdr):
    return hdr["generating_software"].strip()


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


def is_lasindex_evlr(raw):
    """True if raw starts with a LAStools LASindex (.lax) EVLR header."""
    return len(raw) >= 60 and raw[2:10] == b"LAStools" and \
        struct.unpack_from("<H", raw, 18)[0] == 30 and raw[60:64] == b"LASX"


def check_layout(hdr):
    """Constants every selected file must share. Returns a reason or ''."""
    sw = software(hdr)
    if not sw.startswith(SOFTWARE_PREFIX):
        return f"generating_software {sw!r} (not ERDAS IMAGINE)"
    if hdr["scale"][0] != XY_SCALE or hdr["scale"][1] != XY_SCALE:
        return f"XY scale {hdr['scale'][0]!r}/{hdr['scale'][1]!r} (not 0.001)"
    if hdr["version"] not in ("1.2", "1.3"):
        return f"LAS {hdr['version']}"
    pf = hdr["point_format"]
    if pf not in LAYOUTS or hdr["point_record_length"] != LAYOUTS[pf][0]:
        return f"pf{pf} rl{hdr['point_record_length']}"
    if hdr["point_count"] < NPTS:
        return f"only {hdr['point_count']} points"
    if hdr["compressed"]:
        lz = hdr["laszip"]
        items = tuple((it["name"], it["version"]) for it in lz["items"])
        if lz["compressor"] != 2 or lz["coder"] != 0 or lz["chunk_size"] != CHUNK_POINTS \
                or lz["variable_chunks"]:
            return f"compressor {lz['compressor']} chunk {lz['chunk_size']} var {lz['variable_chunks']}"
        if items != LAYOUTS[pf][1]:
            return f"items {items}"
    return ""
