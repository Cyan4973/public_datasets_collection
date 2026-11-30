"""Pure standard-library decoder for Unix `compress` (.Z, LZW) streams.

Independent of gzip: used by verify.py to re-derive every sample without the
gzip CLI that build.py uses. Follows the classic compress 4.x / gzip unlzw.c
semantics: 3-byte header (1f 9d, flags = block_mode<<7 | maxbits), LSB-first
variable-width codes starting at 9 bits, CLEAR = 256 in block mode, and codes
emitted in groups of eight (one group = n_bits bytes) so that every width
change or CLEAR skips to the next group boundary of the current segment.
"""

MAGIC = b"\x1f\x9d"


class LZWError(ValueError):
    pass


def unlzw(data, allow_truncated=False):
    """Decode a complete .Z stream. With allow_truncated=True, a stream cut
    short (e.g. an HTTP range prefix) yields the bytes decodable so far."""
    if len(data) < 3 or data[:2] != MAGIC:
        raise LZWError("missing 1f9d compress magic")
    flags = data[2]
    maxbits = flags & 0x1F
    block_mode = bool(flags & 0x80)
    if flags & 0x60:
        raise LZWError("reserved flag bits set: 0x%02x" % flags)
    if not 9 <= maxbits <= 16:
        raise LZWError("unsupported maxbits %d" % maxbits)
    maxmaxcode = 1 << maxbits
    total_bits = len(data) * 8
    seg_start = 24  # bit offset where the current fixed-width segment began
    pos = 24
    n_bits = 9
    maxcode = (1 << 9) - 1
    mask = maxcode
    free_ent = 257 if block_mode else 256
    table = [bytes((i,)) for i in range(256)] + [b""]  # index 256 = CLEAR placeholder
    out = []
    append = out.append
    old = None
    finchar = b""
    frm = int.from_bytes

    def align(p, start, nb):
        group = nb * 8
        used = p - start
        return start + -(-used // group) * group

    while True:
        if free_ent > maxcode:
            pos = align(pos, seg_start, n_bits)
            seg_start = pos
            n_bits += 1
            maxcode = maxmaxcode if n_bits == maxbits else (1 << n_bits) - 1
            mask = (1 << n_bits) - 1
            continue
        if pos + n_bits > total_bits:
            break
        byte = pos >> 3
        code = (frm(data[byte:byte + 3], "little") >> (pos & 7)) & mask
        pos += n_bits
        if old is None:
            if code >= 256:
                raise LZWError("first code %d is not a literal" % code)
            finchar = table[code]
            append(finchar)
            old = code
            continue
        if code == 256 and block_mode:
            del table[257:]
            free_ent = 256
            pos = align(pos, seg_start, n_bits)
            seg_start = pos
            n_bits = 9
            maxcode = (1 << 9) - 1
            mask = maxcode
            continue
        if code < free_ent and code < len(table):
            entry = table[code]
        elif code == free_ent:
            prev = table[old]
            entry = prev + prev[:1]
        else:
            if allow_truncated:
                break
            raise LZWError("corrupt code %d (free_ent %d) at bit %d" % (code, free_ent, pos - n_bits))
        append(entry)
        if free_ent == 256:
            # First code after CLEAR: gzip fills slot 256 (the CLEAR code
            # itself) with a never-referenced entry; nothing to store.
            free_ent = 257
        elif free_ent < maxmaxcode:
            new = table[old] + entry[:1]
            if free_ent == len(table):
                table.append(new)
            else:
                table[free_ent] = new
            free_ent += 1
        old = code
    leftover = total_bits - pos
    if not allow_truncated and leftover >= n_bits + 8 * n_bits:
        raise LZWError("trailing undecoded bits: %d" % leftover)
    return b"".join(out)
