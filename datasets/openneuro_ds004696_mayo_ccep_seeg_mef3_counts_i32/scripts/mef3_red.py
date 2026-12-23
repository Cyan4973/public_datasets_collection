#!/usr/bin/env python3
"""Pure-stdlib MEF 3.0 time-series reader (tmet / tidx / tdat) with a port of
meflib's lossless RED range decoder and CRC-32 (Koopman polynomial).

Reference: msel-source/meflib, meflib/meflib.c (RED_decode, RED_encode_exec,
CRC_update) and meflib/meflib.h (field offsets, RED constants).

Only what this recipe needs is supported: unencrypted, lossless
(scale_factor == 1.0, no detrend) RED blocks of si4 samples, little-endian
files. Anything else raises Mef3Error. The encoder port exists only to
self-test the decoder on synthetic blocks.
"""
import bisect
import math
import struct
from array import array
from itertools import accumulate

UNIVERSAL_HEADER_BYTES = 1024
METADATA_FILE_BYTES = 16384
TIME_SERIES_INDEX_BYTES = 56
RED_BLOCK_HEADER_BYTES = 304
RED_DISCONTINUITY_MASK = 1
RED_ENCRYPTION_MASKS = 2 | 4
PAD_BYTE_VALUE = 0x7E

TOP_VALUE = 0x80000000
TOP_VALUE_MINUS_1 = 0x7FFFFFFF
CARRY_CHECK = 0x7F800000
SHIFT_BITS = 23
EXTRA_BITS = 7
BOTTOM_VALUE = 0x800000

KOOPMAN32 = 0xEB31D82E
CRC_START_VALUE = 0xFFFFFFFF


class Mef3Error(ValueError):
    pass


def _crc_table():
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = (c >> 1) ^ KOOPMAN32 if c & 1 else c >> 1
        table.append(c)
    return table


CRC_TABLE = _crc_table()
# Spot values copied from CRC_KOOPMAN32_KEY in meflib.h.
assert CRC_TABLE[1] == 0x9695C4CA and CRC_TABLE[2] == 0xFB4839C9
assert CRC_TABLE[128] == 0xEB31D82E and CRC_TABLE[255] == 0xC0522C72


def crc_update(data, crc=CRC_START_VALUE):
    t = CRC_TABLE
    for b in data:
        crc = (crc >> 8) ^ t[(crc ^ b) & 0xFF]
    return crc


def crc_calculate(data):
    return crc_update(data, CRC_START_VALUE)


# --------------------------------------------------------------------------
# Universal header / metadata / index


def parse_universal_header(buf, expected_type):
    if len(buf) < UNIVERSAL_HEADER_BYTES:
        raise Mef3Error("short universal header")
    h = buf[:UNIVERSAL_HEADER_BYTES]
    ftype = h[8:12].decode("ascii", "replace")
    if ftype != expected_type:
        raise Mef3Error(f"file type {ftype!r} != {expected_type!r}")
    if h[13] != 3 or h[14] != 0:
        raise Mef3Error(f"MEF version {h[13]}.{h[14]} != 3.0")
    if h[15] != 1:
        raise Mef3Error("not little-endian MEF")
    header_crc, body_crc = struct.unpack_from("<II", h, 0)
    if crc_calculate(h[4:]) != header_crc:
        raise Mef3Error("universal header CRC mismatch")
    start_time, end_time, n_entries, max_entry = struct.unpack_from("<qqqq", h, 16)
    segment_number, = struct.unpack_from("<i", h, 48)
    if any(h[868:900]):
        raise Mef3Error("password validation fields set (encrypted MEF)")
    name = h[52:52 + 256].split(b"\0")[0].decode("utf-8", "replace")
    return {
        "file_type": ftype,
        "header_crc": header_crc,
        "body_crc": body_crc,
        "number_of_entries": n_entries,
        "maximum_entry_size": max_entry,
        "segment_number": segment_number,
        "channel_name": name,
    }


def parse_tmet(buf):
    if len(buf) != METADATA_FILE_BYTES:
        raise Mef3Error(f"tmet size {len(buf)} != {METADATA_FILE_BYTES}")
    uh = parse_universal_header(buf, "tmet")
    if crc_calculate(buf[UNIVERSAL_HEADER_BYTES:]) != uh["body_crc"]:
        raise Mef3Error("tmet body CRC mismatch")
    # section 1 encryption levels (si1 at 1024+... : section_2/3_encryption)
    sec2_enc, sec3_enc = struct.unpack_from("<bb", buf, UNIVERSAL_HEADER_BYTES)
    if sec2_enc > 0 or sec3_enc > 0:
        raise Mef3Error("tmet sections encrypted")
    m = {
        "sampling_frequency": struct.unpack_from("<d", buf, 8720)[0],
        "units_conversion_factor": struct.unpack_from("<d", buf, 8760)[0],
        "units_description": buf[8768:8768 + 128].split(b"\0")[0].decode("utf-8", "replace"),
        "maximum_native_sample_value": struct.unpack_from("<d", buf, 8896)[0],
        "minimum_native_sample_value": struct.unpack_from("<d", buf, 8904)[0],
        "start_sample": struct.unpack_from("<q", buf, 8912)[0],
        "number_of_samples": struct.unpack_from("<q", buf, 8920)[0],
        "number_of_blocks": struct.unpack_from("<q", buf, 8928)[0],
        "maximum_block_bytes": struct.unpack_from("<q", buf, 8936)[0],
        "maximum_block_samples": struct.unpack_from("<I", buf, 8944)[0],
        "maximum_difference_bytes": struct.unpack_from("<I", buf, 8948)[0],
        "number_of_discontinuities": struct.unpack_from("<I", buf, 8960)[0],
        "channel_name": uh["channel_name"],
    }
    return m


def parse_tidx(buf):
    uh = parse_universal_header(buf, "tidx")
    n = uh["number_of_entries"]
    if len(buf) != UNIVERSAL_HEADER_BYTES + n * TIME_SERIES_INDEX_BYTES:
        raise Mef3Error("tidx size does not match number_of_entries")
    if crc_calculate(buf[UNIVERSAL_HEADER_BYTES:]) != uh["body_crc"]:
        raise Mef3Error("tidx body CRC mismatch")
    entries = []
    for i in range(n):
        off = UNIVERSAL_HEADER_BYTES + i * TIME_SERIES_INDEX_BYTES
        file_offset, start_time, start_sample = struct.unpack_from("<qqq", buf, off)
        nsamp, block_bytes = struct.unpack_from("<II", buf, off + 24)
        vmax, vmin = struct.unpack_from("<ii", buf, off + 32)
        flags = buf[off + 44]
        entries.append((file_offset, start_sample, nsamp, block_bytes, vmax, vmin, flags))
    return uh, entries


# --------------------------------------------------------------------------
# RED block decode (port of meflib RED_decode, lossless path)


def parse_block_header(buf, off=0):
    if len(buf) - off < RED_BLOCK_HEADER_BYTES:
        raise Mef3Error("short RED block header")
    block_crc, = struct.unpack_from("<I", buf, off)
    flags = buf[off + 4]
    slope, intercept, scale = struct.unpack_from("<fff", buf, off + 16)
    diff_bytes, nsamp, block_bytes = struct.unpack_from("<III", buf, off + 28)
    start_time, = struct.unpack_from("<q", buf, off + 40)
    return {
        "block_crc": block_crc,
        "flags": flags,
        "detrend_slope": slope,
        "detrend_intercept": intercept,
        "scale_factor": scale,
        "difference_bytes": diff_bytes,
        "number_of_samples": nsamp,
        "block_bytes": block_bytes,
        "start_time": start_time,
    }


def _range_decode(src, out, ndiff, stats, cum, total, br):
    pos = 0
    in_byte = src[pos]
    pos += 1
    low = in_byte >> (8 - EXTRA_BITS)
    rng = 1 << EXTRA_BITS
    for k in range(1, ndiff + 1):
        while rng <= BOTTOM_VALUE:
            low = ((low << 8) & 0xFFFFFFFF) | ((in_byte << EXTRA_BITS) & 0xFF)
            in_byte = src[pos]
            pos += 1
            low |= in_byte >> (8 - EXTRA_BITS)
            rng = (rng << 8) & 0xFFFFFFFF
        rpc = rng // total
        t = low // rpc
        cc = total - 1 if t >= total else t
        sym = br(cum, cc) - 1
        tmp = rpc * cum[sym]
        low -= tmp
        if sym < 255:
            rng = rpc * stats[sym]
        else:
            rng -= tmp
        out[k] = sym


def decode_red_block(block, check_crc=True):
    """Decode one complete RED block (header + payload, exactly block_bytes
    long). Returns (array('i') samples, header dict)."""
    hdr = parse_block_header(block)
    if hdr["block_bytes"] != len(block):
        raise Mef3Error("block_bytes does not match supplied block length")
    if check_crc and crc_calculate(memoryview(block)[4:]) != hdr["block_crc"]:
        raise Mef3Error("RED block CRC mismatch")
    if hdr["flags"] & RED_ENCRYPTION_MASKS:
        raise Mef3Error("encrypted RED block")
    if hdr["flags"] & ~(RED_DISCONTINUITY_MASK | RED_ENCRYPTION_MASKS):
        raise Mef3Error(f"unknown RED flags {hdr['flags']:#x}")
    if hdr["scale_factor"] != 1.0:
        raise Mef3Error(f"lossy RED block (scale_factor {hdr['scale_factor']})")
    if hdr["detrend_slope"] != 0.0 or hdr["detrend_intercept"] != 0.0:
        raise Mef3Error("detrended RED block")
    n = hdr["number_of_samples"]
    if n == 0:
        return array("i"), hdr
    ndiff = hdr["difference_bytes"]
    if ndiff < 5 or ndiff > 5 * n:
        raise Mef3Error("implausible difference_bytes")

    stats = block[48:RED_BLOCK_HEADER_BYTES]
    cum = [0] * 257
    acc = 0
    for i in range(256):
        acc += stats[i]
        cum[i + 1] = acc
    total = acc
    if total == 0:
        raise Mef3Error("empty RED statistics")

    # Payload, padded with zeros: like meflib, the decoder reads a few bytes
    # ahead and decodes one junk symbol past the meaningful stream. A corrupt
    # stream that runs further raises IndexError (mapped to Mef3Error).
    src = bytes(block[RED_BLOCK_HEADER_BYTES:]) + b"\0" * 16
    out = bytearray(ndiff + 1)
    out[0] = 0x80  # implicit initial keysample flag (-128)
    try:
        _range_decode(src, out, ndiff, stats, cum, total, bisect.bisect_right)
    except IndexError:
        raise Mef3Error("RED payload overrun") from None

    # Difference stream -> si4 samples. -128 (0x80) flags a 4-byte LE
    # keysample; any other byte is an int8 delta. Deltas never equal -128,
    # so scanning for 0x80 inside delta runs is safe.
    samples = array("i")
    p = 0
    remaining = n
    used = ndiff  # meaningful bytes: flag + encoded bytes (decoder adds 1 junk symbol)
    cur = 0
    while remaining:
        if out[p] != 0x80:
            raise Mef3Error("RED stream desynchronised (expected keysample)")
        if p + 5 > used:
            raise Mef3Error("keysample runs past difference stream")
        cur = struct.unpack_from("<i", out, p + 1)[0]
        samples.append(cur)
        remaining -= 1
        p += 5
        if not remaining:
            break
        q = out.find(b"\x80", p, min(used, p + remaining))
        if q < 0:
            q = min(used, p + remaining)
        run = q - p
        if run:
            deltas = array("b", bytes(out[p:q]))
            seg = list(accumulate(deltas, initial=cur))[1:]
            samples.extend(seg)
            cur = seg[-1]
            remaining -= run
            p = q
        if remaining and p >= used:
            raise Mef3Error("difference stream exhausted before number_of_samples")
    if p != used:
        raise Mef3Error(f"difference stream length mismatch: consumed {p}, header {used}")
    for v in (min(samples), max(samples)):
        if not -2147483648 <= v <= 2147483647:
            raise Mef3Error("si4 overflow")
    return samples, hdr


# --------------------------------------------------------------------------
# RED block encode (port of meflib RED_encode_exec, lossless, no
# encryption) - used only for decoder self-tests.


def encode_red_block(values, start_time=0, discontinuity=False):
    n = len(values)
    if n == 0:
        raise ValueError("empty block")
    diff = bytearray(struct.pack("<i", values[0]))
    for i in range(1, n):
        d = values[i] - values[i - 1]
        if d > 127 or d < -127:
            diff.append(0x80)
            diff += struct.pack("<i", values[i])
        else:
            diff.append(d & 0xFF)
    ndiff = len(diff)
    counts = [0] * 256
    for b in diff:
        counts[b] += 1
    max_count = max(counts)
    if max_count > 255:
        scale = 254.999999999 / max_count
        stats = bytes(int(math.ceil(c * scale)) if c else 0 for c in counts)
    else:
        stats = bytes(counts)
    cum = [0] * 257
    for i in range(256):
        cum[i + 1] = cum[i] + stats[i]
    total = cum[256]

    out = bytearray()  # out[0] is the junk byte meflib writes over stats[255]
    low = 0
    out_byte = 0
    underflow = 0
    rng = TOP_VALUE

    def normalise():
        nonlocal low, out_byte, underflow, rng
        while rng <= BOTTOM_VALUE:
            if low < CARRY_CHECK:
                out.append(out_byte)
                out.extend(b"\xff" * underflow)
                underflow = 0
                out_byte = (low >> SHIFT_BITS) & 0xFF
            elif low & TOP_VALUE:
                out.append((out_byte + 1) & 0xFF)
                out.extend(b"\x00" * underflow)
                underflow = 0
                out_byte = (low >> SHIFT_BITS) & 0xFF
            else:
                underflow += 1
            rng = (rng << 8) & 0xFFFFFFFF
            low = (low << 8) & TOP_VALUE_MINUS_1

    for s in diff:
        normalise()
        r = rng // total
        tmp = r * cum[s]
        low = (low + tmp) & 0xFFFFFFFF
        if s < 0xFF:
            rng = r * stats[s]
        else:
            rng -= tmp
    normalise()
    t = (low >> SHIFT_BITS) + 1
    if t > 0xFF:
        out.append((out_byte + 1) & 0xFF)
        out.extend(b"\x00" * underflow)
    else:
        out.append(out_byte)
        out.extend(b"\xff" * underflow)
    out.append(t & 0xFF)
    out.append(0)
    payload = bytes(out[1:])  # drop junk byte (it overwrote stats[255], restored)
    block_bytes = RED_BLOCK_HEADER_BYTES + len(payload)
    pad = (8 - block_bytes % 8) % 8
    payload += bytes([PAD_BYTE_VALUE]) * pad
    block_bytes += pad
    hdr = bytearray(RED_BLOCK_HEADER_BYTES)
    hdr[4] = RED_DISCONTINUITY_MASK if discontinuity else 0
    struct.pack_into("<fff", hdr, 16, 0.0, 0.0, 1.0)
    struct.pack_into("<III", hdr, 28, ndiff + 1, n, block_bytes)
    struct.pack_into("<q", hdr, 40, start_time)
    hdr[48:304] = stats
    block = hdr + payload
    struct.pack_into("<I", block, 0, crc_calculate(block[4:]))
    return bytes(block)


# --------------------------------------------------------------------------
# Whole channel


def decode_channel(tdat, tidx_buf, tmet_buf, log=None):
    """Decode one MEF3 segment (single .segd) of si4 samples, cross-checking
    every block against the .tidx entry and the totals against .tmet.
    Returns (array('i') samples, stats dict)."""
    meta = parse_tmet(tmet_buf)
    tidx_uh, entries = parse_tidx(tidx_buf)
    uh = parse_universal_header(tdat, "tdat")
    if uh["number_of_entries"] != len(entries) or meta["number_of_blocks"] != len(entries):
        raise Mef3Error("block count mismatch between tdat, tidx and tmet")
    if uh["channel_name"] != meta["channel_name"] or tidx_uh["channel_name"] != meta["channel_name"]:
        raise Mef3Error("channel name mismatch across tmet/tidx/tdat")
    body_crc = CRC_START_VALUE
    samples = array("i")
    expected_offset = UNIVERSAL_HEADER_BYTES
    max_block_samples = 0
    max_block_bytes = 0
    max_diff = 0
    discontinuities = 0
    for i, (foff, start_sample, nsamp, bbytes, vmax, vmin, flags) in enumerate(entries):
        if foff != expected_offset:
            raise Mef3Error(f"block {i}: tidx file_offset {foff} != {expected_offset}")
        if start_sample != len(samples):
            raise Mef3Error(f"block {i}: tidx start_sample {start_sample} != {len(samples)}")
        block = tdat[foff:foff + bbytes]
        if len(block) != bbytes:
            raise Mef3Error(f"block {i}: truncated tdat")
        body_crc = crc_update(block, body_crc)
        vals, hdr = decode_red_block(block)
        if hdr["number_of_samples"] != nsamp or len(vals) != nsamp:
            raise Mef3Error(f"block {i}: sample count mismatch")
        if hdr["flags"] != flags:
            raise Mef3Error(f"block {i}: flags differ between tdat and tidx")
        if nsamp and (max(vals) != vmax or min(vals) != vmin):
            raise Mef3Error(f"block {i}: min/max differ from tidx")
        if flags & RED_DISCONTINUITY_MASK:
            discontinuities += 1
        max_block_samples = max(max_block_samples, nsamp)
        max_block_bytes = max(max_block_bytes, bbytes)
        max_diff = max(max_diff, hdr["difference_bytes"])
        samples.extend(vals)
        expected_offset += bbytes
    if expected_offset != len(tdat):
        raise Mef3Error("tdat has trailing bytes after last block")
    # The tdat universal-header body_CRC written by this dataset's MEF writer
    # does not equal the CRC of the block stream (probed on several channels,
    # while tmet/tidx body CRCs and every RED block CRC do match), so it is
    # reported, not enforced. Integrity rests on the per-block CRCs, the tidx
    # cross-checks and the pinned file MD5s.
    body_crc_ok = body_crc == uh["body_crc"]
    if len(samples) != meta["number_of_samples"]:
        raise Mef3Error("total samples != tmet number_of_samples")
    if max_block_samples != meta["maximum_block_samples"] or max_block_samples != uh["maximum_entry_size"]:
        raise Mef3Error("maximum block samples mismatch")
    if max_block_bytes != meta["maximum_block_bytes"]:
        raise Mef3Error("maximum block bytes mismatch")
    if max_diff != meta["maximum_difference_bytes"]:
        raise Mef3Error("maximum difference bytes mismatch")
    if discontinuities != meta["number_of_discontinuities"]:
        raise Mef3Error("discontinuity count mismatch")
    ucf = meta["units_conversion_factor"]
    smax, smin = max(samples), min(samples)
    nmax = round(meta["maximum_native_sample_value"] / ucf)
    nmin = round(meta["minimum_native_sample_value"] / ucf)
    # This dataset's writer stores the tmet native extrema with inverted
    # polarity (maximum_native = -min(code) * ucf, minimum_native =
    # -max(code) * ucf). Accept that or the direct relation, and report it.
    if (nmax, nmin) == (-smin, -smax):
        polarity = "inverted"
    elif (nmax, nmin) == (smax, smin):
        polarity = "direct"
    else:
        raise Mef3Error(f"channel min/max {smin}..{smax} inconsistent with tmet native range {nmin}..{nmax}")
    return samples, {
        "number_of_blocks": len(entries),
        "number_of_samples": len(samples),
        "min": smin,
        "max": smax,
        "discontinuities": discontinuities,
        "tdat_body_crc_matches": body_crc_ok,
        "tmet_native_polarity": polarity,
        "meta": meta,
    }
