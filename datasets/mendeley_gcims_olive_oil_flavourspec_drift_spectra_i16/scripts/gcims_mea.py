"""Reader A / decoder A: extract one deflate member from a downloaded zip span
(local header .. data descriptor) and decode the G.A.S. Dortmund .mea run
inside it into its int16 drift-spectrum matrix. Pure standard library."""
from __future__ import annotations

import collections
import struct
import sys
import zlib
from array import array

LOCAL_SIG = 0x04034B50
DD_SIG = 0x08074B50


class MeaError(ValueError):
    pass


def read_member_span(span: bytes, name: str, csize: int, usize: int, crc: int,
                     flags: int = 0x0808, method: int = 8) -> bytes:
    """Validate the local header, inflate exactly csize bytes, check the data
    descriptor, sizes and CRC-32; return the inflated member."""
    if len(span) < 30:
        raise MeaError("span shorter than a local header")
    sig, _ver, fl, meth, _t, _d, lcrc, lcs, lus, nl, xl = struct.unpack_from("<IHHHHHIIIHH", span, 0)
    if sig != LOCAL_SIG:
        raise MeaError(f"bad local header signature {sig:#x}")
    if fl != flags or meth != method:
        raise MeaError(f"unexpected flags/method {fl:#x}/{meth}")
    if span[30:30 + nl] != name.encode("utf-8"):
        raise MeaError(f"local name {span[30:30 + nl]!r} != {name!r}")
    if (lcrc, lcs, lus) not in ((0, 0, 0), (crc, csize, usize)):
        raise MeaError("local header crc/size fields disagree with the central directory")
    start = 30 + nl + xl
    if len(span) != start + csize + 16:
        raise MeaError(f"span length {len(span)} != header {start} + csize {csize} + 16-byte descriptor")
    dobj = zlib.decompressobj(-15)
    try:
        raw = dobj.decompress(span[start:start + csize])
        raw += dobj.flush()
    except zlib.error as exc:
        raise MeaError(f"inflate failed: {exc}") from None
    if not dobj.eof or dobj.unused_data:
        raise MeaError("deflate stream does not end exactly at csize")
    if len(raw) != usize:
        raise MeaError(f"inflated {len(raw)} bytes, expected {usize}")
    if zlib.crc32(raw) & 0xFFFFFFFF != crc:
        raise MeaError("CRC-32 mismatch")
    dsig, dcrc, dcs, dus = struct.unpack_from("<IIII", span, start + csize)
    if (dsig, dcrc, dcs, dus) != (DD_SIG, crc, csize, usize):
        raise MeaError("data descriptor mismatch")
    return raw


def parse_header(text: str) -> list[tuple[str, str]]:
    if not text.endswith("\n"):
        raise MeaError("header text does not end with a newline")
    items = []
    for line in text[:-1].split("\n"):
        key, sep, value = line.partition("=")
        if not sep:
            raise MeaError(f"header line without '=': {line!r}")
        items.append((key.strip(), value.strip()))
    return items


def _timestamp_close(header_value: str, expected: str, tol_s: int) -> bool:
    """Header Timestamp is '"YYYY-MM-DDTHH:MM:SS"'; the file name is set at run
    start and the header can lag it by a second or so."""
    import calendar
    import time
    if len(header_value) < 2 or header_value[0] != '"' or header_value[-1] != '"':
        return False
    try:
        h = calendar.timegm(time.strptime(header_value[1:-1], "%Y-%m-%dT%H:%M:%S"))
        e = calendar.timegm(time.strptime(expected, "%Y-%m-%dT%H:%M:%S"))
    except ValueError:
        return False
    return abs(h - e) <= tol_s


def decode_mea(raw: bytes, header_keys: list[str], expected: dict[str, str],
               chunks: int, samples_per_chunk: int,
               expected_timestamp: str | None = None,
               timestamp_tolerance_s: int = 10) -> tuple[dict[str, str], bytes]:
    """Split the cp1252 text header at the first NUL, check keys/geometry and
    return (header, payload) where payload is the little-endian int16 matrix
    (chunks x samples_per_chunk, chunk-major) starting right after the NUL."""
    nul = raw.find(b"\x00")
    if nul <= 0:
        raise MeaError("no NUL-terminated text header")
    items = parse_header(raw[:nul].decode("cp1252"))
    keys = [k for k, _ in items]
    if keys != list(header_keys):
        raise MeaError(f"header keys {keys} != {list(header_keys)}")
    header = dict(items)
    for key, value in expected.items():
        if header.get(key) != value:
            raise MeaError(f"header {key!r} = {header.get(key)!r}, expected {value!r}")
    if int(header["Chunks count"]) != chunks or int(header["Chunk sample count"]) != samples_per_chunk:
        raise MeaError("geometry mismatch")
    if expected_timestamp is not None and not _timestamp_close(header["Timestamp"], expected_timestamp,
                                                               timestamp_tolerance_s):
        raise MeaError(f"timestamp {header['Timestamp']} not within {timestamp_tolerance_s} s "
                       f"of file name {expected_timestamp}")
    payload = raw[nul + 1:]
    if len(payload) != chunks * samples_per_chunk * 2:
        raise MeaError(f"payload {len(payload)} bytes != {chunks}x{samples_per_chunk}x2")
    return header, payload


def matrix_stats(payload: bytes, samples_per_chunk: int, rip_window: tuple[int, int]) -> dict:
    vals = array("h")
    vals.frombytes(payload)
    if sys.byteorder == "big":
        vals.byteswap()
    n = len(vals)
    counts = collections.Counter(vals)
    mode_val, mode_n = counts.most_common(1)[0]
    n_big = sum(c for v, c in counts.items() if v > 255 or v < -255)
    n_neg = sum(c for v, c in counts.items() if v < 0)
    lo, hi = rip_window
    in_win = 0
    row_max = []
    for r in range(0, n, samples_per_chunk):
        row = vals[r:r + samples_per_chunk]
        m = max(row)
        row_max.append(m)
        if lo <= row.index(m) <= hi:
            in_win += 1
    row_max.sort()
    rows = len(row_max)
    return {
        "value_count": n,
        "min": min(counts), "max": max(counts), "distinct": len(counts),
        "mode_value": mode_val, "mode_share": round(mode_n / n, 6),
        "n_abs_gt_255": n_big, "frac_abs_gt_255": round(n_big / n, 6),
        "n_negative": n_neg, "frac_negative": round(n_neg / n, 6),
        "sum": sum(v * c for v, c in counts.items()),
        "rip_row_share": round(in_win / rows, 6),
        "median_row_max": row_max[rows // 2],
        "min_row_max": row_max[0],
    }
