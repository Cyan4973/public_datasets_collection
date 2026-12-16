"""Pure-stdlib decoder for io_lib SRF (v1.3) containers holding ZTR (v1.2/1.3)
fragments, as written by io_lib's illumina2srf.

Ported from io_lib (BSD licence, Genome Research Ltd / MRC):
  io_lib/srf.c                 SRF block layout, header/body fragment split
  io_lib/ztr.c                 ZTR chunk layout, HUFF code-set caching
  io_lib/deflate_interlaced.c  canonical codes, restore_codes, multi-decode
  io_lib/compression.c         unsthuff (ZTR_FORM_STHUFF=77), untshift
                               (ZTR_FORM_TSHIFT=80)
Only the formats met in the PRJEB2221 SRF files (STHUFF, TSHIFT, RAW) are
implemented; any other ZTR format byte raises ZTRError so that an unexpected
encoding chain stops the build instead of being guessed.
"""
import struct

ZTR_MAGIC = b'\xaeZTR\r\n\x1a\n'
SYM_EOF = 256
HCLEN_ORDER = (16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15)


class ZTRError(Exception):
    pass


# ---------------------------------------------------------------------------
# Bit reader (LSB-first within bytes, as io_lib get_bits)

class BitReader:
    __slots__ = ('data', 'byte', 'bit', 'nbits')

    def __init__(self, data, byte=0, bit=0):
        self.data = data
        self.byte = byte
        self.bit = bit
        self.nbits = len(data) * 8

    def get(self, n):
        pos = self.byte * 8 + self.bit
        if pos + n > self.nbits:
            raise ZTRError('bit stream exhausted')
        val = 0
        for k in range(n):
            p = pos + k
            val |= ((self.data[p >> 3] >> (p & 7)) & 1) << k
        pos += n
        self.byte, self.bit = pos >> 3, pos & 7
        return val


def bit_reverse(val, n):
    r = 0
    for _ in range(n):
        r = (r << 1) | (val & 1)
        val >>= 1
    return r


def canonical_codes(lengths):
    """lengths: list of (symbol, nbits). Returns list of (symbol, nbits, code)
    with code bit-reversed (LSB-first emission), io_lib canonical_codes()."""
    lst = sorted(lengths, key=lambda t: (t[1], t[0]))
    for s, n in lst:
        if n > 15 or n < 1:
            raise ZTRError('bad code length %d' % n)
    out = []
    code = 0
    last_len = 0
    for i, (s, n) in enumerate(lst):
        if i == 0:
            code = 0
            last_len = n
        else:
            code += 1
        if n > last_len:
            code <<= (n - last_len)
            last_len = n
        if code >= (1 << n):
            raise ZTRError('over-subscribed code')
        out.append((s, n, bit_reverse(code, n)))
    return out


def _next_symbol(br, htab):
    v = 0
    c = 1
    for _ in range(16):
        b = br.get(1)
        c <<= 1
        v = (v << 1) | b | c
        s = htab.get(v)
        if s is not None:
            return s
    raise ZTRError('invalid code-length code')


def restore_codes_single(br):
    hlit = br.get(5) + 257
    hdist = br.get(5) + 1
    hclen = br.get(4) + 4
    hc = [0] * 19
    for i in range(hclen):
        hc[HCLEN_ORDER[i]] = br.get(3)
    bl = canonical_codes([(i, hc[i]) for i in range(19) if hc[i]])
    htab = {}
    for s, n, code in bl:
        htab[bit_reverse(code, n) | (1 << n)] = s
    codes = []
    sym_val = 0
    last_len = 0
    while True:
        sym = _next_symbol(br, htab)
        if sym == 16:
            cnt = br.get(2) + 3
            if last_len == 0:
                raise ZTRError('repeat of zero length')
            for _ in range(cnt):
                codes.append((sym_val, last_len))
                sym_val += 1
        elif sym == 17:
            sym_val += br.get(3) + 3
            last_len = 0
        elif sym == 18:
            sym_val += br.get(7) + 11
            last_len = 0
        elif sym == 0:
            sym_val += 1
            last_len = 0
        else:
            codes.append((sym_val, sym))
            last_len = sym
            sym_val += 1
        if sym_val >= hlit:
            break
    sym_val = 0
    while True:
        sym = _next_symbol(br, htab)
        if sym == 16:
            sym_val += br.get(2) + 3
        elif sym == 17:
            sym_val += br.get(3) + 3
        elif sym == 18:
            sym_val += br.get(7) + 11
        else:
            sym_val += 1
        if sym_val >= hdist:
            break
    if any(s > 256 for s, _ in codes):
        raise ZTRError('symbol out of range')
    return canonical_codes(codes)


def restore_codes(br):
    """Returns (bfinal, [codes...]) and leaves br positioned after the codes."""
    bfinal = br.get(1)
    btype = br.get(2)
    if btype == 2:
        sets = [restore_codes_single(br)]
    elif btype == 3:
        nbits = br.get(4) + 1
        nc = br.get(nbits) + 1
        sets = [restore_codes_single(br) for _ in range(nc)]
    else:
        raise ZTRError('restore_codes: btype %d unsupported' % btype)
    return bfinal, sets


class CodeSet:
    """A multi-tree huffman code set with byte-wise decode tables."""

    def __init__(self, sets, bit_num):
        self.sets = sets
        self.bit_num = bit_num
        self._build()

    def _build(self):
        # Chained trees: node = (set index, internal node).  After emitting a
        # symbol from set k we continue at the root of set (k+1) % nc.
        nc = len(self.sets)
        roots = []
        child = []   # child[node] = [c0, c1]  (int node id) or None
        leaf = []    # leaf[node] = [l0, l1]  symbol or -1
        nxt_root = []
        for k, codes in enumerate(self.sets):
            root = len(child)
            roots.append(root)
            child.append([None, None])
            leaf.append([-1, -1])
            nxt_root.append(None)
            for s, n, code in codes:
                node = root
                v = code
                for j in range(n - 1):
                    b = v & 1
                    if child[node][b] is None:
                        child[node][b] = len(child)
                        child.append([None, None])
                        leaf.append([-1, -1])
                    node = child[node][b]
                    v >>= 1
                if leaf[node][v & 1] != -1 or child[node][v & 1] is not None:
                    raise ZTRError('prefix conflict')
                leaf[node][v & 1] = s
        # resolve: a set-k node's leaf transition goes to root of set k+1
        setof = []
        for k in range(nc):
            end = roots[k + 1] if k + 1 < nc else len(child)
            setof.extend([k] * (end - roots[k]))
        self.child = child
        self.leaf = leaf
        self.roots = roots
        self.setof = setof
        nn = len(child)
        # byte table: for each node and byte value -> (symbols tuple, eof_index, next)
        tab = [None] * (nn * 256)
        for node in range(nn):
            for byte in range(256):
                syms = []
                n2 = node
                eof_at = -1
                bad = False
                for i in range(8):
                    b = (byte >> i) & 1
                    s = leaf[n2][b]
                    if s >= 0:
                        if s == SYM_EOF:
                            eof_at = i
                            break
                        syms.append(s)
                        n2 = roots[(setof[n2] + 1) % nc]
                    else:
                        c = child[n2][b]
                        if c is None:
                            bad = True
                            break
                        n2 = c
                tab[node * 256 + byte] = (bytes(syms), eof_at, n2, bad)
        self.tab = tab

    def decode(self, data, byte, bit):
        """Decode from data[byte] at bit offset until EOF. Returns bytes."""
        out = bytearray()
        node = self.roots[0]
        leaf = self.leaf
        child = self.child
        roots = self.roots
        setof = self.setof
        nc = len(roots)
        n = len(data)
        # partial first byte, bit by bit
        if bit:
            if byte >= n:
                raise ZTRError('huffman stream exhausted')
            v = data[byte]
            for i in range(bit, 8):
                b = (v >> i) & 1
                s = leaf[node][b]
                if s >= 0:
                    if s == SYM_EOF:
                        return bytes(out)
                    out.append(s)
                    node = roots[(setof[node] + 1) % nc]
                else:
                    node = child[node][b]
                    if node is None:
                        raise ZTRError('invalid huffman code')
            byte += 1
        tab = self.tab
        for i in range(byte, n):
            syms, eof_at, nxt, bad = tab[node * 256 + data[i]]
            out += syms
            if eof_at >= 0:
                return bytes(out)
            if bad:
                raise ZTRError('invalid huffman code')
            node = nxt
        raise ZTRError('huffman stream ended without EOF')


_CODESET_CACHE = {}


def huff_chunk_codeset(data):
    """HUFF chunk data (already raw): [0, code_set, codes...].
    Identical HUFF payloads recur in every data block header, so decoded code
    sets are cached by payload bytes."""
    if len(data) < 3 or data[0] != 0:
        raise ZTRError('bad HUFF chunk')
    key = bytes(data)
    hit = _CODESET_CACHE.get(key)
    if hit is not None:
        return hit
    cset = data[1]
    br = BitReader(data[2:])
    _, sets = restore_codes(br)
    res = (cset, CodeSet(sets, br.bit))
    if len(_CODESET_CACHE) > 256:
        _CODESET_CACHE.clear()
    _CODESET_CACHE[key] = res
    return res


# ---------------------------------------------------------------------------
# Inner formats

def unsthuff(data, hcodes):
    cset = data[1]
    if cset < 128:
        raise ZTRError('STHUFF with non-user code set %d unsupported' % cset)
    cs = hcodes.get(cset)
    if cs is None:
        raise ZTRError('missing HUFF code set %d' % cset)
    return cs.decode(data, 2, cs.bit_num)


TSHIFT_ORDER = {
    # called base -> channel order of the 4 stored values (io_lib "shift")
    ord('A'): (0, 1, 2, 3), ord('C'): (1, 0, 2, 3),
    ord('G'): (2, 0, 1, 3), ord('T'): (3, 0, 1, 2),
}


def untshift(d, bases):
    """Undo TSHIFT: 8-byte header then, per base, 4 BE uint16 with the called
    channel first.  Output: RAW 2-byte header + channel-major A..,C..,G..,T..
    (io_lib untshift; non-ACGT calls use ACGT order)."""
    if bases is None:
        raise ZTRError('TSHIFT without BASE chunk')
    nb = len(bases)
    if len(d) != 8 + 8 * nb:
        raise ZTRError('TSHIFT length %d does not match %d bases' % (len(d), nb))
    told = struct.unpack('>%dH' % (4 * nb), d[8:])
    out = [0] * (4 * nb)
    dflt = (0, 1, 2, 3)
    k = 0
    for i in range(nb):
        order = TSHIFT_ORDER.get(bases[i], dflt)
        out[order[0] * nb + i] = told[k]
        out[order[1] * nb + i] = told[k + 1]
        out[order[2] * nb + i] = told[k + 2]
        out[order[3] * nb + i] = told[k + 3]
        k += 4
    return b'\x00\x00' + struct.pack('>%dH' % (4 * nb), *out)


FORMAT_NAMES = {0: 'RAW', 77: 'STHUFF', 80: 'TSHIFT'}


def uncompress(data, hcodes, chain=None, bases=None):
    """Iteratively undo ZTR formats until RAW (format 0)."""
    guard = 0
    while len(data) > 0 and data[0] != 0:
        f = data[0]
        if chain is not None:
            chain.append(f)
        if f == 77:
            data = unsthuff(data, hcodes)
        elif f == 80:
            data = untshift(data, bases)
        else:
            raise ZTRError('unsupported ZTR format %d' % f)
        guard += 1
        if guard > 32:
            raise ZTRError('format chain too long')
    return data


# ---------------------------------------------------------------------------
# ZTR chunk parsing

def parse_chunks(buf, q):
    """Parse complete ZTR chunks from buf[q:]; returns (chunks, end)."""
    out = []
    n = len(buf)
    while q + 8 <= n:
        typ = bytes(buf[q:q + 4])
        mdl = struct.unpack_from('>I', buf, q + 4)[0]
        if q + 12 + mdl > n:
            break
        md = bytes(buf[q + 8:q + 8 + mdl])
        dl = struct.unpack_from('>I', buf, q + 8 + mdl)[0]
        if q + 12 + mdl + dl > n:
            break
        out.append((typ, md, bytes(buf[q + 12 + mdl:q + 12 + mdl + dl])))
        q += 12 + mdl + dl
    return out, q


def parse_mdata(md):
    parts = md.split(b'\x00')
    if parts and parts[-1] == b'':
        parts = parts[:-1]
    if len(parts) % 2:
        raise ZTRError('odd metadata')
    return {parts[i].decode('latin-1'): parts[i + 1].decode('latin-1')
            for i in range(0, len(parts), 2)}


# ---------------------------------------------------------------------------
# SRF walking

def pstring(buf, p):
    n = buf[p]
    return bytes(buf[p + 1:p + 1 + n]), p + 1 + n


def read_container(buf):
    if buf[:4] != b'SSRF':
        raise ZTRError('not an SRF container')
    size = struct.unpack_from('>I', buf, 4)[0]
    ver, p = pstring(buf, 8)
    ctype = buf[p]
    bc, p = pstring(buf, p + 1)
    bcv, p = pstring(buf, p)
    return {'size': size, 'version': ver.decode(), 'container_type': chr(ctype),
            'base_caller': bc.decode(), 'base_caller_version': bcv.decode()}


class DataBlockHeader:
    def __init__(self, prefix, prefix_type, ztr_hdr):
        if ztr_hdr[:8] != ZTR_MAGIC:
            raise ZTRError('H block lacks ZTR magic')
        self.prefix = prefix
        self.prefix_type = prefix_type
        self.ztr_version = (ztr_hdr[8], ztr_hdr[9])
        chunks, end = parse_chunks(ztr_hdr, 10)
        self.chunks = chunks
        self.remainder = bytes(ztr_hdr[end:])
        self.hcodes = {}
        self.region = None
        for typ, md, d in chunks:
            if typ == b'HUFF':
                d = uncompress(d, {})
                cset, cs = huff_chunk_codeset(d)
                self.hcodes[cset] = cs
        for typ, md, d in chunks:
            if typ == b'REGN':
                self.region = (parse_mdata(md), uncompress(d, self.hcodes))


def iter_blocks(buf, start):
    """Yield (kind, offset, size) for complete SRF blocks; stops at
    the first block that does not fit entirely in buf."""
    p = start
    n = len(buf)
    while p + 5 <= n:
        bt = buf[p]
        size = struct.unpack_from('>I', buf, p + 1)[0]
        if size < 6 or p + size > n:
            return
        yield chr(bt), p, size
        p += size


def decode_read(hdr, buf, off, size):
    """Decode one SRF 'R' block against its data block header.
    Returns dict(flags, read_id, bases, slxi_codes(list of uint16, channel-major
    A,C,G,T x cycles), offs, chains)."""
    flags = buf[off + 5]
    rid, q = pstring(buf, off + 6)
    full = hdr.remainder + bytes(buf[q:off + size])
    chunks, end = parse_chunks(full, 0)
    if end != len(full):
        raise ZTRError('read fragment does not end on a chunk boundary')
    bases = None
    for typ, md, d in chunks:
        if typ == b'BASE':
            raw = uncompress(d, hdr.hcodes)
            bases = raw[1:]
    slxi = None
    for typ, md, d in chunks:
        if typ != b'SMP4':
            continue
        meta = parse_mdata(md)
        if meta.get('TYPE') != 'SLXI':
            continue
        if slxi is not None:
            raise ZTRError('more than one SLXI chunk in read')
        chain = []
        raw = uncompress(d, hdr.hcodes, chain, bases)
        if (len(raw) - 2) % 8:
            raise ZTRError('SLXI length %d not 2 + 8*k' % len(raw))
        n = (len(raw) - 2) // 2
        slxi = {'codes': struct.unpack('>%dH' % n, raw[2:]),
                'offs': int(meta['OFFS']), 'chain': tuple(chain)}
    if slxi is None:
        raise ZTRError('read without SMP4 TYPE=SLXI chunk')
    return {'flags': flags, 'read_id': rid, 'bases': bases,
            'codes': slxi['codes'], 'offs': slxi['offs'], 'chain': slxi['chain'],
            'chunk_types': tuple((t, parse_mdata(m).get('TYPE') if t == b'SMP4' else None)
                                 for t, m, _ in chunks)}
