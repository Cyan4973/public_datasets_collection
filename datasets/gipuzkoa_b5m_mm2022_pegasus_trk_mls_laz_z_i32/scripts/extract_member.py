#!/usr/bin/env python3
"""Inflate one range-fetched zip member span into its LAZ file and validate it.

The span file holds the exact bytes [span_start, span_end] of the distribution
zip: the 30-byte local file header, the member name, the local extra field and
the raw deflate stream (no data descriptor; general-purpose bit 3 is clear).
Checks:
  * span length equals the pinned span; local header signature, method 8,
    flag bit 3 clear, member name equals the pinned name, and
    30 + name + extra + compressed size == span length;
  * the deflate stream inflates completely (zlib raw, wbits -15) with no
    unused trailing input, to exactly the pinned uncompressed size, with the
    pinned CRC32 (from the zip central directory);
  * the result is a LAS 1.2 file with compressed point data record format 3
    (byte 104 = 0x83), 34-byte records, scale 0.001 on X/Y/Z, Z offset 0,
    system identifier 'Leica Pegasus TRK', the pinned legacy point count and
    the pinned header min/max Z.
Writes OUT_LAZ atomically and prints its SHA-256; exits non-zero otherwise.
Usage: extract_member.py SPAN MEMBER CRC32_HEX CSIZE USIZE POINTS MIN_Z MAX_Z OUT_LAZ
"""
import hashlib
import os
import struct
import sys
import zlib


def main():
    span, member, crc_hex, csize, usize, points, min_z, max_z, out = sys.argv[1:10]
    csize, usize, points = int(csize), int(usize), int(points)
    min_z, max_z = float(min_z), float(max_z)
    with open(span, "rb") as fh:
        head = fh.read(30)
        (sig, _v, flags, method, _t, _d, _crc, _cs, _us, nlen, xlen) = struct.unpack("<IHHHHHIIIHH", head)
        if sig != 0x04034B50 or method != 8 or flags & 0x8:
            raise SystemExit(f"bad local header sig={sig:x} method={method} flags={flags}")
        name = fh.read(nlen).decode("cp437")
        if name != member:
            raise SystemExit(f"member name {name!r} != pinned {member!r}")
        fh.read(xlen)
        if 30 + nlen + xlen + csize != os.path.getsize(span):
            raise SystemExit(f"span size {os.path.getsize(span)} != 30+{nlen}+{xlen}+{csize}")
        d = zlib.decompressobj(-15)
        crc = 0
        total = 0
        sha = hashlib.sha256()
        head_bytes = b""
        tmp = out + ".tmp"
        with open(tmp, "wb") as oh:
            while True:
                block = fh.read(1 << 20)
                if not block:
                    break
                data = d.decompress(block)
                if len(head_bytes) < 227:
                    head_bytes += data[:227]
                crc = zlib.crc32(data, crc)
                total += len(data)
                sha.update(data)
                oh.write(data)
            data = d.flush()
            crc = zlib.crc32(data, crc)
            total += len(data)
            sha.update(data)
            oh.write(data)
    if not d.eof or d.unused_data:
        os.remove(tmp)
        raise SystemExit("deflate stream incomplete or followed by trailing bytes")
    if total != usize or f"{crc:08x}" != crc_hex:
        os.remove(tmp)
        raise SystemExit(f"inflated size/CRC {total}/{crc:08x} != pinned {usize}/{crc_hex}")
    raw = head_bytes
    ok = raw[:4] == b"LASF" and raw[24:26] == b"\x01\x02"
    system = raw[26:58].split(b"\0")[0].decode("ascii", "replace").strip()
    pf = raw[104]
    (rlen, npts) = struct.unpack_from("<HI", raw, 105)
    scale = struct.unpack_from("<3d", raw, 131)
    offset = struct.unpack_from("<3d", raw, 155)
    _mx, _nx, _my, _ny, hmaxz, hminz = struct.unpack_from("<6d", raw, 179)
    problems = []
    if not ok:
        problems.append("not LAS 1.2")
    if pf != 0x83 or rlen != 34:
        problems.append(f"point format byte {pf} / record length {rlen}")
    if scale != (0.001, 0.001, 0.001) or offset[2] != 0.0:
        problems.append(f"scale {scale} / Z offset {offset[2]}")
    if system != "Leica Pegasus TRK":
        problems.append(f"system {system!r}")
    if npts != points or hminz != min_z or hmaxz != max_z:
        problems.append(f"points/minZ/maxZ {npts}/{hminz}/{hmaxz} != pinned {points}/{min_z}/{max_z}")
    if problems:
        os.remove(tmp)
        raise SystemExit("; ".join(problems))
    os.replace(tmp, out)
    print(sha.hexdigest())


if __name__ == "__main__":
    main()
