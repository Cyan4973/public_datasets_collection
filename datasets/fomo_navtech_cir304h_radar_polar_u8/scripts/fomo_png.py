#!/usr/bin/env python3
"""Strict pure-stdlib decoder for FoMo Navtech CIR-304H polar radar PNGs.

Each scan PNG is 8-bit grayscale, non-interlaced, width 11 + 6848, height 400
(Oxford RobotCar / Navtech polar convention). Per row (one azimuth):
  columns 0..7   little-endian int64 timestamp (microseconds, UNIX epoch)
  columns 8..9   little-endian uint16 azimuth encoder (0..5599)
  column  10     unused (0)
  columns 11..   6848 uint8 received-power range bins

Build path decoder (row-wise unfilter). verify uses an independent decoder in
fomo_verify.py.
"""
import struct
import zlib

PNG_SIG = b"\x89PNG\r\n\x1a\n"
WIDTH = 6859
HEIGHT = 400
META_COLS = 11
BINS = WIDTH - META_COLS  # 6848
ENCODER_SIZE = 5600
EXPECTED_IHDR = (WIDTH, HEIGHT, 8, 0, 0, 0, 0)
KNOWN_ANCILLARY_OK = True  # lower-case first letter => ancillary, ignored


class PngError(ValueError):
    pass


def parse_chunks(data):
    """Return (ihdr_tuple, idat_bytes). Checks CRCs and chunk ordering."""
    if data[:8] != PNG_SIG:
        raise PngError("bad PNG signature")
    pos = 8
    ihdr = None
    idat = []
    idat_state = 0  # 0 before, 1 inside run, 2 after run
    seen_iend = False
    while pos < len(data):
        if pos + 8 > len(data):
            raise PngError("truncated chunk header")
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        end = pos + 12 + length
        if end > len(data):
            raise PngError(f"truncated chunk {ctype!r}")
        body = data[pos + 8:pos + 8 + length]
        crc, = struct.unpack(">I", data[pos + 8 + length:end])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PngError(f"CRC mismatch in chunk {ctype!r}")
        if ihdr is None and ctype != b"IHDR":
            raise PngError("first chunk is not IHDR")
        if ctype == b"IHDR":
            if ihdr is not None or length != 13:
                raise PngError("bad IHDR")
            ihdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            if idat_state == 2:
                raise PngError("non-consecutive IDAT chunks")
            idat_state = 1
            idat.append(body)
        elif ctype == b"IEND":
            seen_iend = True
            pos = end
            break
        else:
            if idat_state == 1:
                idat_state = 2
            if ctype in (b"PLTE", b"tRNS"):
                raise PngError(f"unexpected {ctype!r} chunk for grayscale scan")
            if not (ctype[0] & 0x20):
                raise PngError(f"unknown critical chunk {ctype!r}")
        pos = end
    if not seen_iend:
        raise PngError("missing IEND")
    if pos != len(data):
        raise PngError("trailing bytes after IEND")
    if not idat:
        raise PngError("no IDAT")
    return ihdr, b"".join(idat)


def inflate_exact(idat, expected_len):
    d = zlib.decompressobj()
    raw = d.decompress(idat, expected_len + 1)
    if d.unconsumed_tail or len(raw) != expected_len:
        raise PngError(f"inflated length {len(raw)}+ != {expected_len}")
    raw += d.flush()
    if not d.eof or len(raw) != expected_len or d.unused_data:
        raise PngError("zlib stream not exactly terminated")
    return raw


def unfilter_rows(raw, width, height):
    """Undo PNG filters 0-4 for 1 byte per pixel; return list of row bytes."""
    stride = width + 1
    prev = bytearray(width)
    rows = []
    for r in range(height):
        ftype = raw[r * stride]
        line = bytearray(raw[r * stride + 1:(r + 1) * stride])
        if ftype == 0:
            pass
        elif ftype == 1:
            acc = 0
            for i in range(width):
                acc = (acc + line[i]) & 0xFF
                line[i] = acc
        elif ftype == 2:
            line = bytearray((x + y) & 0xFF for x, y in zip(line, prev))
        elif ftype == 3:
            left = 0
            for i in range(width):
                left = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
                line[i] = left
        elif ftype == 4:
            a = 0
            c = 0
            for i in range(width):
                b = prev[i]
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                if pa <= pb and pa <= pc:
                    pred = a
                elif pb <= pc:
                    pred = b
                else:
                    pred = c
                a = (line[i] + pred) & 0xFF
                line[i] = a
                c = b
        else:
            raise PngError(f"bad filter type {ftype} in row {r}")
        rows.append(bytes(line))
        prev = line
    return rows


def decode_gray8(data, expect=EXPECTED_IHDR):
    ihdr, idat = parse_chunks(data)
    if expect is not None and tuple(ihdr) != tuple(expect):
        raise PngError(f"IHDR {ihdr} != expected {expect}")
    w, h, depth, ctype, comp, filt, inter = ihdr
    if (depth, ctype, comp, filt, inter) != (8, 0, 0, 0, 0):
        raise PngError(f"unsupported PNG format {ihdr}")
    raw = inflate_exact(idat, h * (w + 1))
    return ihdr, unfilter_rows(raw, w, h)


def split_scan(rows, file_ts):
    """Split decoded rows into (power_bytes, meta) and validate metadata.

    meta: dict with timestamps, encoders and checks. Raises PngError if the
    metadata columns do not look like the Oxford layout.
    """
    if len(rows) != HEIGHT or any(len(r) != WIDTH for r in rows):
        raise PngError("bad scan geometry")
    ts = []
    enc = []
    power = bytearray()
    for r in rows:
        t, e, pad = struct.unpack("<qHB", r[:META_COLS])
        if pad != 0:
            raise PngError(f"metadata column 10 is {pad}, expected 0")
        if e >= ENCODER_SIZE:
            raise PngError(f"encoder {e} >= {ENCODER_SIZE}")
        ts.append(t)
        enc.append(e)
        power += r[META_COLS:]
    if abs(ts[0] - file_ts) > 1_000_000:
        raise PngError(f"row-0 timestamp {ts[0]} differs from filename {file_ts} by > 1 s")
    if any(b <= a for a, b in zip(ts, ts[1:])):
        raise PngError("azimuth timestamps not strictly increasing")
    if ts[-1] - ts[0] > 1_000_000:
        raise PngError("scan spans more than 1 s")
    steps = [(b - a) % ENCODER_SIZE for a, b in zip(enc, enc[1:])]
    if any(s == 0 or s > 2 * ENCODER_SIZE // HEIGHT for s in steps):
        raise PngError(f"encoder not monotone mod {ENCODER_SIZE}: steps {sorted(set(steps))[:8]}")
    meta = {
        "row0_timestamp_us": ts[0],
        "row0_minus_filename_us": ts[0] - file_ts,
        "scan_duration_us": ts[-1] - ts[0],
        "encoder_first": enc[0],
        "encoder_last": enc[-1],
        "encoder_steps": sorted(set(steps)),
    }
    return bytes(power), meta
