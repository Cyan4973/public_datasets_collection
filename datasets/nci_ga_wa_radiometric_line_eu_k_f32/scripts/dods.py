"""Minimal DAP2 .dods decoder for a single Float32 array projection.

Response layout for `<file>.nc.dods?<var>`:
  DDS text  ...  "\nData:\n"
  uint32 BE  n   (array length)
  uint32 BE  n   (repeated length; DAP2 XDR arrays carry the count twice)
  n * float32 BE
Nothing may follow the array.
"""
import re
import struct
import sys

MARKER = b"\nData:\n"
FILL_F32 = struct.unpack(">f", struct.pack(">f", 9.96921e36))[0]
FILL_BITS = struct.pack(">f", 9.96921e36)  # b'\x7c\xf0\x00\x00'


class DodsError(ValueError):
    pass


def split(blob, var, expected_n=None):
    """Return (dds_text, n, big-endian float32 payload bytes)."""
    k = blob.find(MARKER)
    if k < 0:
        raise DodsError("no DDS/Data marker")
    dds = blob[:k].decode("ascii", "strict")
    m = re.search(r"^\s+Float32 %s\[point = (\d+)\];\s*$" % re.escape(var), dds, re.M)
    if not m:
        raise DodsError("DDS does not declare Float32 %s[point = N]" % var)
    n_dds = int(m.group(1))
    if len(re.findall(r"\[\w+ = \d+\];", dds)) != 1:
        raise DodsError("DDS declares more than one array")
    off = k + len(MARKER)
    if len(blob) < off + 8:
        raise DodsError("truncated XDR header")
    n1, n2 = struct.unpack(">II", blob[off:off + 8])
    if n1 != n2 or n1 != n_dds:
        raise DodsError("count mismatch dds=%d xdr=%d,%d" % (n_dds, n1, n2))
    if expected_n is not None and n1 != expected_n:
        raise DodsError("count %d != pinned %d" % (n1, expected_n))
    payload = blob[off + 8:]
    if len(payload) != 4 * n1:
        raise DodsError("payload %d bytes, expected %d" % (len(payload), 4 * n1))
    return dds, n1, payload


def be_to_le(payload):
    """Byte-swap big-endian float32 words to little-endian (bit exact)."""
    out = bytearray(len(payload))
    out[0::4] = payload[3::4]
    out[1::4] = payload[2::4]
    out[2::4] = payload[1::4]
    out[3::4] = payload[0::4]
    return bytes(out)


def drop_fill_le(le):
    """Remove 4-byte fill words (9.96921e36, LE bytes 00 00 f0 7c) at word boundaries.
    Returns (kept_bytes, n_fill)."""
    fill = FILL_BITS[::-1]
    if le.find(fill) < 0:
        return le, 0
    parts = []
    nfill = 0
    for i in range(0, len(le), 4):
        w = le[i:i + 4]
        if w == fill:
            nfill += 1
        else:
            parts.append(w)
    return b"".join(parts), nfill


def _selftest():
    vals = [0.0, -1.2599999904632568, 38.13, FILL_F32, 1e-3, -0.0, 5.62]
    n = len(vals)
    dds = ("Dataset {\n    Float32 uranium[point = %d];\n} x/P0000-line-radiometric.nc;\n" % n).encode()
    be = struct.pack(">%df" % n, *vals)
    blob = dds + MARKER + struct.pack(">II", n, n) + be
    d, nn, p = split(blob, "uranium", n)
    assert nn == n and p == be
    le = be_to_le(p)
    assert le == struct.pack("<%df" % n, *vals)
    kept, nf = drop_fill_le(le)
    assert nf == 1 and kept == struct.pack("<6f", *[v for v in vals if v != FILL_F32])
    for bad in (dds + MARKER + struct.pack(">II", n, n + 1) + be,
                dds + MARKER + struct.pack(">II", n, n) + be[:-1],
                dds + MARKER + struct.pack(">II", n, n) + be + b"\0\0\0\0",
                dds.replace(b"Float32", b"Float64") + MARKER + struct.pack(">II", n, n) + be):
        try:
            split(bad, "uranium", n)
        except DodsError:
            continue
        raise AssertionError("bad blob accepted")
    try:
        split(blob, "uranium", n + 1)
        raise AssertionError("pinned count ignored")
    except DodsError:
        pass
    return True


if __name__ == "__main__":
    _selftest()
    print("dods.py selftest ok")
