"""Second, independent SRF/ZTR SLXI decoder used only by verify.sh.

Shares no code with ztrdec.py / srf_tiles.py. Written from the format
descriptions (RFC 1951 section 3.2.7 dynamic-Huffman header, io_lib
docs/ZTR_format for HUFF/STHUFF/TSHIFT/SMP4/REGN, SRF v1.3 block layout) as
a deliberately simple bit-serial implementation:
  * code lengths -> canonical codes via the RFC 1951 bl_count/next_code rule;
  * decoding reads one bit at a time (LSB-first per byte) and looks the
    accumulated MSB-first code up in a {(length, code): symbol} dict;
  * interleaved code sets are cycled per emitted symbol; symbol 256 ends.
yields, per tile, the signed intensities (code - OFFS) of every read in the
same channel-major order as the builder.
"""
import struct

ORDER = (16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15)


class Bits:
    def __init__(self, data, bitpos=0):
        self.d = data
        self.p = bitpos

    def bit(self):
        p = self.p
        b = (self.d[p >> 3] >> (p & 7)) & 1
        self.p = p + 1
        return b

    def num(self, n):
        v = 0
        for i in range(n):
            v |= self.bit() << i
        return v


def make_table(lengths):
    """lengths: {symbol: nbits}. RFC 1951 canonical codes ->
    {(nbits, code): symbol}."""
    if not lengths:
        raise ValueError('empty code')
    maxb = max(lengths.values())
    count = [0] * (maxb + 1)
    for n in lengths.values():
        count[n] += 1
    nxt = [0] * (maxb + 2)
    code = 0
    for b in range(1, maxb + 1):
        code = (code + count[b - 1]) << 1
        nxt[b] = code
    table = {}
    for s in sorted(lengths):
        n = lengths[s]
        table[(n, nxt[n])] = s
        nxt[n] += 1
    return table


def read_sym(bits, table, maxlen=16):
    code = 0
    for n in range(1, maxlen + 1):
        code = (code << 1) | bits.bit()
        s = table.get((n, code))
        if s is not None:
            return s
    raise ValueError('bad huffman code')


def read_tree(bits):
    hlit = bits.num(5) + 257
    hdist = bits.num(5) + 1
    hclen = bits.num(4) + 4
    cl = {}
    for i in range(hclen):
        n = bits.num(3)
        if n:
            cl[ORDER[i]] = n
    cltab = make_table(cl)
    lens = []
    while len(lens) < hlit + hdist:
        s = read_sym(bits, cltab, 7)
        if s < 16:
            lens.append(s)
        elif s == 16:
            prev = lens[-1]
            lens.extend([prev] * (3 + bits.num(2)))
        elif s == 17:
            lens.extend([0] * (3 + bits.num(3)))
        else:
            lens.extend([0] * (11 + bits.num(7)))
    lit = {s: n for s, n in enumerate(lens[:hlit]) if n}
    return make_table(lit)


def read_codeset(huff_payload):
    """HUFF chunk payload [0x00, code_set, deflate-style header...]."""
    if huff_payload[0] != 0:
        raise ValueError('HUFF not raw')
    bits = Bits(huff_payload, 16)
    bits.num(1)  # BFINAL
    btype = bits.num(2)
    if btype == 2:
        trees = [read_tree(bits)]
    elif btype == 3:
        nb = bits.num(4) + 1
        trees = [read_tree(bits) for _ in range(bits.num(nb) + 1)]
    else:
        raise ValueError('HUFF btype %d' % btype)
    return huff_payload[1], trees, (bits.p - 16) & 7


def sthuff(payload, codesets):
    if payload[0] != 77:
        raise ValueError('not STHUFF')
    trees, start_bit = codesets[payload[1]]
    bits = Bits(payload, 16 + start_bit)
    out = bytearray()
    k = 0
    nt = len(trees)
    while True:
        s = read_sym(bits, trees[k % nt])
        if s == 256:
            return bytes(out)
        out.append(s)
        k += 1


def raw_or_sthuff(payload, codesets):
    if payload[0] == 0:
        return payload
    return sthuff(payload, codesets)


def chunks_of(buf, pos):
    res = []
    while pos + 8 <= len(buf):
        mdl = int.from_bytes(buf[pos + 4:pos + 8], 'big')
        if pos + 12 + mdl > len(buf):
            break
        dl = int.from_bytes(buf[pos + 8 + mdl:pos + 12 + mdl], 'big')
        if pos + 12 + mdl + dl > len(buf):
            break
        res.append((buf[pos:pos + 4], buf[pos + 8:pos + 8 + mdl], buf[pos + 12 + mdl:pos + 12 + mdl + dl]))
        pos += 12 + mdl + dl
    return res, pos


def meta(md):
    f = md.split(b'\x00')
    return {f[i]: f[i + 1] for i in range(0, len(f) - 1, 2)}


CHANNEL_ORDER = {65: (0, 1, 2, 3), 67: (1, 0, 2, 3), 71: (2, 0, 1, 3), 84: (3, 0, 1, 2)}


def tiles(buf):
    """Yield (prefix_string, [per-read signed int lists]) for each tile in an
    SRF prefix (container header + whole tiles)."""
    if buf[:4] != b'SSRF':
        raise ValueError('not SRF')
    pos = int.from_bytes(buf[4:8], 'big')
    cur_prefix = None
    reads = []
    tail = b''
    codesets = {}
    while pos < len(buf):
        kind = buf[pos:pos + 1]
        size = int.from_bytes(buf[pos + 1:pos + 5], 'big')
        blk = buf[pos:pos + size]
        if len(blk) != size:
            raise ValueError('truncated block')
        pos += size
        n = blk[6]
        ident = blk[7:7 + n]
        body = blk[7 + n:]
        if kind == b'H':
            if body[:8] != b'\xaeZTR\r\n\x1a\n':
                raise ValueError('no ZTR magic')
            ch, end = chunks_of(body, 10)
            tail = body[end:]
            codesets = {}
            for t, md, d in ch:
                if t == b'HUFF':
                    cs, trees, sb = read_codeset(d)
                    codesets[cs] = (trees, sb)
            name = ident.decode()
            if name != cur_prefix:
                if cur_prefix is not None:
                    yield cur_prefix, reads
                cur_prefix, reads = name, []
        elif kind == b'R':
            ch, end = chunks_of(tail + body, 0)
            if end != len(tail) + len(body):
                raise ValueError('read fragment not chunk aligned')
            seq = None
            for t, md, d in ch:
                if t == b'BASE':
                    seq = raw_or_sthuff(d, codesets)[1:]
            got = None
            for t, md, d in ch:
                if t == b'SMP4' and meta(md).get(b'TYPE') == b'SLXI':
                    offs = int(meta(md)[b'OFFS'])
                    x = raw_or_sthuff(d, codesets)
                    if x[0] != 80:
                        raise ValueError('SLXI inner format %d' % x[0])
                    nb = len(seq)
                    vals = struct.unpack('>%dH' % (4 * nb), x[8:])
                    if len(x) != 8 + 8 * nb:
                        raise ValueError('TSHIFT size')
                    planar = [0] * (4 * nb)
                    for i in range(nb):
                        o = CHANNEL_ORDER.get(seq[i], (0, 1, 2, 3))
                        for j in range(4):
                            planar[o[j] * nb + i] = vals[4 * i + j] - offs
                    got = planar
            if got is None:
                raise ValueError('no SLXI')
            reads.append(got)
        else:
            raise ValueError('block %r' % kind)
    if cur_prefix is not None:
        yield cur_prefix, reads
