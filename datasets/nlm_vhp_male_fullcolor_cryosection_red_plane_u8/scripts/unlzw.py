#!/usr/bin/env python3
"""Pure-stdlib decoder for Unix `compress` (.Z, LZW) streams.

Mirrors the reference ncompress / gzip `unlzw` semantics:
- 3-byte header 1f 9d <flags>; maxbits = flags & 0x1f (9..16), block mode = flags & 0x80
- codes are packed LSB-first, starting at 9 bits
- codes are consumed in groups of 8 (one group = n_bits bytes); whenever the code
  width changes (table growth or a CLEAR code in block mode), the unread rest of
  the current group is discarded (the well-known bit-group padding quirk)
- in block mode code 256 is CLEAR and the first free entry is 257
- at end of input a short final group yields floor(bytes*8 / n_bits) codes
"""

from __future__ import annotations

import sys

MAGIC = b"\x1f\x9d"


class LZWError(ValueError):
    pass


def decompress(data: bytes) -> bytes:
    if len(data) < 3 or data[:2] != MAGIC:
        raise LZWError("missing 1f 9d compress magic")
    flags = data[2]
    maxbits = flags & 0x1F
    block_mode = bool(flags & 0x80)
    if flags & 0x60:
        raise LZWError(f"reserved header flag bits set: {flags:#04x}")
    if not 9 <= maxbits <= 16:
        raise LZWError(f"unsupported maxbits {maxbits}")
    maxmaxcode = 1 << maxbits

    table: list[bytes] = [bytes([i]) for i in range(256)]
    if block_mode:
        table.append(b"")  # 256 = CLEAR placeholder
    first_free = 257 if block_mode else 256
    n_bits = 9
    maxcode = (1 << n_bits) - 1
    free_ent = first_free
    prev: bytes | None = None
    out: list[bytes] = []
    append_out = out.append
    pos = 3
    end = len(data)

    while pos < end:
        if free_ent > maxcode:
            n_bits += 1
            maxcode = maxmaxcode if n_bits == maxbits else (1 << n_bits) - 1
        chunk = data[pos:pos + n_bits]
        pos += n_bits
        ncodes = min(8, (len(chunk) * 8) // n_bits)
        value = int.from_bytes(chunk, "little")
        mask = (1 << n_bits) - 1
        shift = 0
        for i in range(ncodes):
            if i and free_ent > maxcode:
                break  # width grows: discard the rest of this group
            code = (value >> shift) & mask
            shift += n_bits
            if prev is None:
                if code >= 256:
                    raise LZWError(f"first code after reset is not a literal: {code}")
                prev = table[code]
                append_out(prev)
                continue
            if code == 256 and block_mode:
                del table[257:]
                free_ent = 257
                n_bits = 9
                maxcode = (1 << n_bits) - 1
                prev = None
                break  # CLEAR: discard the rest of this group
            if code < free_ent:
                entry = table[code]
            elif code == free_ent:
                entry = prev + prev[:1]
            else:
                raise LZWError(f"invalid code {code} (free_ent {free_ent}) at byte {pos}")
            append_out(entry)
            if free_ent < maxmaxcode:
                table.append(prev + entry[:1])
                free_ent += 1
            prev = entry
        else:
            continue
        # broke out of the group: if CLEAR, n_bits was already reset; if growth,
        # the width increment happens at the top of the next iteration
    return b"".join(out)


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: unlzw.py <input.Z> <output>", file=sys.stderr)
        return 2
    with open(argv[1], "rb") as fh:
        data = fh.read()
    with open(argv[2], "wb") as fh:
        fh.write(decompress(data))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
