#!/usr/bin/env python3
"""Pure-stdlib decoder (and test encoder) for Unix compress(1) '.Z' streams.

Format (as written by compress / ncompress 4.x, and read by gzip -d):
  bytes 0-1  magic 1F 9D
  byte  2    flags: bits 0-4 = maxbits (9..16), bit 7 = block mode (CLEAR code 256)
  then LZW codes, least-significant-bit first, starting at 9 bits.
Codes are emitted in groups of 8 codes (= n_bits bytes). When the code width grows,
or after a CLEAR code, the rest of the current group is padding: the next code starts
at the next group boundary of the old width. The decoder's dictionary counter
(free_ent) starts at 257 in block mode (256 otherwise); the width grows before reading
a code when free_ent > 2**n_bits - 1 (and n_bits < maxbits). After CLEAR, free_ent is
256 and the next code re-creates the junk entry 256, exactly like ncompress.

This module is used by verify.py as a decode path independent of gzip, and its
encoder exists only to build synthetic test streams (cross-checked against gzip -dc
in selftest.py).
"""
from __future__ import annotations

import sys

MAGIC = b"\x1f\x9d"


class LZWError(ValueError):
    pass


def decompress(data: bytes) -> bytes:
    if len(data) < 3 or data[:2] != MAGIC:
        raise LZWError("not a compress(1) .Z stream (bad magic)")
    flags = data[2]
    maxbits = flags & 0x1F
    block_mode = bool(flags & 0x80)
    if flags & 0x60:
        raise LZWError(f"unsupported flag bits 0x{flags:02x}")
    if not 9 <= maxbits <= 16:
        raise LZWError(f"unsupported maxbits {maxbits}")
    maxmaxcode = 1 << maxbits
    total_bits = (len(data) - 3) * 8
    base = 3  # byte offset of the current group
    n_bits = 9
    maxcode = (1 << n_bits) - 1
    free_ent = 257 if block_mode else 256
    table: list[bytes] = [bytes([i]) for i in range(256)] + [b""]
    out: list[bytes] = []
    prev: bytes | None = None
    from_bytes = int.from_bytes
    while True:
        group_bytes = data[base : base + n_bits]
        if not group_bytes:
            break
        avail = (len(group_bytes) * 8) // n_bits  # codes fully inside the data
        word = from_bytes(group_bytes, "little")
        mask = (1 << n_bits) - 1
        restart = False
        for k in range(min(8, avail)):
            if free_ent > maxcode and n_bits < maxbits:
                # Width grows: skip the rest of this group (if any code of it was used).
                if k:
                    base += n_bits
                n_bits += 1
                maxcode = maxmaxcode if n_bits == maxbits else (1 << n_bits) - 1
                restart = True
                break
            code = (word >> (k * n_bits)) & mask
            if prev is None:
                if code >= 256:
                    raise LZWError(f"first code {code} is not a literal")
                prev = table[code]
                out.append(prev)
                continue
            if code == 256 and block_mode:
                del table[256:]
                table.append(b"")
                free_ent = 256
                base += n_bits
                n_bits = 9
                maxcode = (1 << n_bits) - 1
                restart = True
                break
            if code < free_ent:
                entry = table[code]
            elif code == free_ent:
                entry = prev + prev[:1]
            else:
                raise LZWError(f"corrupt stream: code {code} > free_ent {free_ent}")
            out.append(entry)
            if free_ent < maxmaxcode:
                new = prev + entry[:1]
                if free_ent < len(table):
                    table[free_ent] = new
                else:
                    table.append(new)
                free_ent += 1
            prev = entry
        if restart:
            continue
        if avail < 8:
            break
        base += n_bits
    return b"".join(out)


def compress(data: bytes, maxbits: int = 16, clear_after: int | None = None) -> bytes:
    """Test encoder producing a compress(1)-compatible block-mode stream.

    clear_after: emit a CLEAR code once the encoder table holds this many entries
    (forces the CLEAR path in tests); None = only clear never (table just fills up).
    """
    maxmaxcode = 1 << maxbits
    out = bytearray(MAGIC + bytes([0x80 | maxbits]))
    bits_acc = 0
    bits_n = 0
    group = bytearray()  # bytes of the current group

    state = {"n_bits": 9, "codes_in_group": 0, "d_free": 257, "first": True}

    def flush_group_padded() -> None:
        nonlocal bits_acc, bits_n
        # pad to the full group of n_bits bytes
        if state["codes_in_group"] == 0 and bits_n == 0:
            return
        while bits_n > 0:
            group.append(bits_acc & 0xFF)
            bits_acc >>= 8
            bits_n -= 8
        bits_acc = 0
        bits_n = 0
        need = state["n_bits"] - len(group)
        group.extend(b"\x00" * need)
        out.extend(group)
        group.clear()
        state["codes_in_group"] = 0

    def emit(code: int, is_clear: bool = False) -> None:
        nonlocal bits_acc, bits_n
        n = state["n_bits"]
        if not state["first"]:
            maxcode = maxmaxcode if n == maxbits else (1 << n) - 1
            if state["d_free"] > maxcode and n < maxbits:
                flush_group_padded()
                state["n_bits"] = n = n + 1
        bits_acc |= code << bits_n
        bits_n += n
        while bits_n >= 8:
            group.append(bits_acc & 0xFF)
            bits_acc >>= 8
            bits_n -= 8
        state["codes_in_group"] += 1
        if state["codes_in_group"] == 8:
            out.extend(group)
            group.clear()
            state["codes_in_group"] = 0
        if is_clear:
            flush_group_padded()
            state["n_bits"] = 9
            state["d_free"] = 256
        elif state["first"]:
            state["first"] = False
        elif state["d_free"] < maxmaxcode:
            state["d_free"] += 1

    if not data:
        return bytes(out)
    dictionary: dict[bytes, int] = {}
    enc_free = 257
    cur = data[:1]
    for i in range(1, len(data)):
        c = data[i : i + 1]
        nxt = cur + c
        if len(nxt) == 1 or nxt in dictionary:
            cur = nxt
            continue
        emit(dictionary[cur] if len(cur) > 1 else cur[0])
        if enc_free < maxmaxcode:
            dictionary[nxt] = enc_free
            enc_free += 1
        if clear_after is not None and enc_free - 257 >= clear_after:
            emit(256, is_clear=True)
            dictionary.clear()
            enc_free = 257
        cur = c
    emit(dictionary[cur] if len(cur) > 1 else cur[0])
    # final partial group: write remaining bits, no group padding
    while bits_n > 0:
        group.append(bits_acc & 0xFF)
        bits_acc >>= 8
        bits_n -= 8
    out.extend(group)
    return bytes(out)


if __name__ == "__main__":
    src = sys.argv[1]
    with open(src, "rb") as handle:
        sys.stdout.buffer.write(decompress(handle.read()))
