#!/usr/bin/env python3
"""Self-test of ztrdec.py against an independent, from-scratch encoder.

The encoder below is written from the format descriptions (RFC 1951 dynamic
Huffman header, io_lib ZTR_format STHUFF/TSHIFT/SMP4/HUFF and SRF block
layout), not ported from the decoder:
  * Huffman code lengths from a heap-built tree, length-limited to 15 bits by
    frequency flattening; canonical codes by the RFC 1951 bl_count/next_code
    method; code-length alphabet run-length coded with a randomly chosen mix
    of symbols 16/17/18 or plain lengths;
  * interleaved multi-tree code sets (btype 3) and single trees (btype 2);
  * STHUFF streams that start at the bit where the HUFF code set ended;
  * TSHIFT (called channel first) over channel-major SMP4 traces;
  * SRF containers whose data block header ends inside the SMP4 chunk header
    at a random split point, completed by each read block.
It then decodes the synthetic SRF with ztrdec and requires exact equality.
Exit status 0 on success.
"""
import heapq
import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ztrdec  # noqa: E402

EOF_SYM = 256


class BitWriter:
    def __init__(self):
        self.bits = []

    def put(self, val, n):  # LSB first
        for i in range(n):
            self.bits.append((val >> i) & 1)

    def put_code(self, code, n):  # canonical code, MSB first
        for i in range(n - 1, -1, -1):
            self.bits.append((code >> i) & 1)

    def tobytes(self, start_bit=0):
        bits = [0] * start_bit + self.bits
        out = bytearray((len(bits) + 7) // 8)
        for i, b in enumerate(bits):
            if b:
                out[i >> 3] |= 1 << (i & 7)
        return bytes(out)


def huffman_lengths(freqs, limit):
    """freqs: dict symbol->count (>0). Returns dict symbol->length <= limit."""
    f = dict(freqs)
    while True:
        if len(f) == 1:
            return {next(iter(f)): 1}
        heap = [(c, i, (s,)) for i, (s, c) in enumerate(sorted(f.items()))]
        heapq.heapify(heap)
        depth = {s: 0 for s in f}
        uid = len(heap)
        while len(heap) > 1:
            c1, _, s1 = heapq.heappop(heap)
            c2, _, s2 = heapq.heappop(heap)
            for s in s1 + s2:
                depth[s] += 1
            heapq.heappush(heap, (c1 + c2, uid, s1 + s2))
            uid += 1
        if max(depth.values()) <= limit:
            return depth
        f = {s: (c >> 1) + 1 for s, c in f.items()}  # flatten and retry


def canonical(lengths):
    """RFC 1951 section 3.2.2 canonical code assignment."""
    maxb = max(lengths.values())
    bl_count = [0] * (maxb + 1)
    for n in lengths.values():
        bl_count[n] += 1
    code = 0
    next_code = [0] * (maxb + 2)
    for b in range(1, maxb + 1):
        code = (code + bl_count[b - 1]) << 1
        next_code[b] = code
    codes = {}
    for s in sorted(lengths):
        n = lengths[s]
        codes[s] = (next_code[n], n)
        next_code[n] += 1
    return codes


CL_ORDER = [16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15]


def write_tree(bw, lengths, rng):
    lit = [lengths.get(s, 0) for s in range(257)]
    seq = list(lit) + [0]  # one zero-length distance code (HDIST = 1)
    use_rle = rng.random() < 0.8
    toks = []  # (symbol, extra, extra_bits)
    # literal part and distance part are coded separately so runs do not
    # straddle (io_lib decodes them in two loops)
    for part in (seq[:257], seq[257:]):
        i = 0
        prev = None
        while i < len(part):
            v = part[i]
            run = 1
            while i + run < len(part) and part[i + run] == v:
                run += 1
            if use_rle and v == 0 and run >= 11:
                k = min(run, 138)
                toks.append((18, k - 11, 7))
                i += k
                prev = 0
                continue
            if use_rle and v == 0 and run >= 3:
                k = min(run, 10)
                toks.append((17, k - 3, 3))
                i += k
                prev = 0
                continue
            if use_rle and v != 0 and prev == v and run >= 3:
                k = min(run, 6)
                toks.append((16, k - 3, 2))
                i += k
                continue
            toks.append((v, 0, 0))
            prev = v
            i += 1
    freq = {}
    for s, _, _ in toks:
        freq[s] = freq.get(s, 0) + 1
    cl_len = huffman_lengths(freq, 7)
    cl_codes = canonical(cl_len)
    hclen = 19
    while hclen > 4 and cl_len.get(CL_ORDER[hclen - 1], 0) == 0:
        hclen -= 1
    bw.put(0, 5)        # HLIT - 257
    bw.put(0, 5)        # HDIST - 1
    bw.put(hclen - 4, 4)
    for k in range(hclen):
        bw.put(cl_len.get(CL_ORDER[k], 0), 3)
    for s, extra, eb in toks:
        c, n = cl_codes[s]
        bw.put_code(c, n)
        if eb:
            bw.put(extra, eb)


def make_codeset(streams, nc, rng):
    """Build nc interleaved trees (tree k sees byte i of every stream with
    i % nc == k).
    Every tree includes EOF and a few random extra symbols."""
    trees = []
    for k in range(nc):
        freq = {}
        for data in streams:
            for b in data[k::nc]:
                freq[b] = freq.get(b, 0) + 1
        freq[EOF_SYM] = 1
        for _ in range(rng.randint(0, 5)):
            freq.setdefault(rng.randint(0, 255), rng.randint(1, 3))
        if rng.random() < 0.3:  # force long codes up to the 15-bit limit
            for s in range(256):
                freq.setdefault(s, 1)
            for j, s in enumerate(sorted(freq)[:20]):
                freq[s] = 2 ** min(j, 20)
        trees.append(huffman_lengths(freq, 15))
    return trees


def encode_huff_chunk(trees, cset, rng):
    bw = BitWriter()
    bw.put(1, 1)  # BFINAL
    if len(trees) == 1 and rng.random() < 0.7:
        bw.put(2, 2)
    else:
        bw.put(3, 2)
        nbits = max(1, (len(trees) - 1).bit_length())
        bw.put(nbits - 1, 4)
        bw.put(len(trees) - 1, nbits)
    for t in trees:
        write_tree(bw, t, rng)
    bit_num = len(bw.bits) % 8
    return bytes([0, cset]) + bw.tobytes(), bit_num


def encode_sthuff(data, trees, cset, bit_num):
    codes = [canonical(t) for t in trees]
    bw = BitWriter()
    nc = len(trees)
    for i, b in enumerate(data):
        c, n = codes[i % nc][b]
        bw.put_code(c, n)
    c, n = codes[len(data) % nc][EOF_SYM]
    bw.put_code(c, n)
    return bytes([77, cset]) + bw.tobytes(bit_num)


def tshift_encode(chan_major, bases):
    nb = len(bases)
    order = {'A': (0, 1, 2, 3), 'C': (1, 0, 2, 3), 'G': (2, 0, 1, 3), 'T': (3, 0, 1, 2)}
    out = []
    for i, b in enumerate(bases):
        for ch in order.get(b, (0, 1, 2, 3)):
            out.append(chan_major[ch * nb + i])
    return bytes([80, 0, 0, 0, 0, 0, 0, 0]) + struct.pack('>%dH' % len(out), *out)


def chunk(typ, md, data):
    return typ + struct.pack('>I', len(md)) + md + struct.pack('>I', len(data)) + data


def pstr(s):
    return bytes([len(s)]) + s


def synth_srf(rng, n_blocks, reads_per_block, cycles):
    """Return (srf_bytes, truth) where truth is a list of (offs, codes, bases)."""
    out = bytearray()
    cont = b'SSRF'
    body = pstr(b'1.3') + b'Z' + pstr(b'Bustard') + pstr(b'1.8.1')
    out += cont + struct.pack('>I', 8 + len(body)) + body
    truth = []
    for blk in range(n_blocks):
        offs = rng.randint(0, 3000)
        reads = []
        for r in range(reads_per_block):
            bases = ''.join(rng.choice('ACGTN' if rng.random() < 0.05 else 'ACGT')
                            for _ in range(cycles))
            vals = []
            for ch in range(4):
                for i in range(cycles):
                    sig = 0
                    if 'ACGT'[ch] == bases[i]:
                        sig = int(3000 * 0.99 ** i)
                    v = offs + sig + int(rng.gauss(0, 60))
                    if rng.random() < 0.001:
                        v = rng.choice([0, 65535])
                    vals.append(max(0, min(65535, v)))
            reads.append((bases, vals))
        # code sets learnt from this block's data (TSHIFTed SMP4, BASE bytes)
        smp_streams = [tshift_encode(v, b) for b, v in reads]
        base_streams = [bytes([0]) + b.encode() for b, v in reads]
        nc_smp = rng.choice([1, 2, 3, 4])
        nc_base = rng.choice([1, 2])
        t_smp = make_codeset(smp_streams, nc_smp, rng)
        t_base = make_codeset(base_streams, nc_base, rng)
        cs_smp, cs_base = 130 + rng.randint(0, 5), 128
        h_smp, bit_smp = encode_huff_chunk(t_smp, cs_smp, rng)
        h_base, bit_base = encode_huff_chunk(t_base, cs_base, rng)
        regn = bytes([0]) + struct.pack('>II', cycles // 2 - 4, cycles // 2 + 4)
        meta = b'TYPE\x00SLXI\x00OFFS\x00' + str(offs).encode() + b'\x00'
        ztr_head = (ztrdec.ZTR_MAGIC + bytes([1, 2]) + chunk(b'HUFF', b'', h_base)
                    + chunk(b'HUFF', b'', h_smp)
                    + chunk(b'REGN', b'NAME\x00forward:P;index:T;reverse:P\x00', regn))
        frags = []
        for (bases, vals), smp, bs in zip(reads, smp_streams, base_streams):
            smp_c = encode_sthuff(smp, t_smp, cs_smp, bit_smp)
            base_c = encode_sthuff(bs, t_base, cs_base, bit_base)
            slxi = chunk(b'SMP4', meta, smp_c)
            extra = chunk(b'SMP4', b'TYPE\x00SLXN\x00OFFS\x000\x00',
                          bytes([0, 0]) + bytes(rng.randrange(256) for _ in range(8 * cycles)))
            frags.append(slxi + chunk(b'BASE', b'', base_c) + extra)
        # split point: the common header-resident prefix of the SLXI chunk,
        # i.e. type + mdlength + metadata + part of the data-length field
        common = 4 + 4 + len(meta)
        split = common + rng.randint(0, 2)
        hpart = frags[0][:split]
        assert all(f[:split] == hpart for f in frags)
        ztr_head += hpart
        prefix = b'IL30_9999:1:7:'
        hb = b'E' + pstr(prefix) + ztr_head
        out += b'H' + struct.pack('>I', 5 + len(hb)) + hb
        for k, f in enumerate(frags):
            rb = bytes([rng.choice([0, 0, 0, 1])]) + pstr(b'%d:%d' % (blk, k)) + f[split:]
            out += b'R' + struct.pack('>I', 5 + len(rb)) + rb
            truth.append((offs, reads[k][1], reads[k][0]))
    return bytes(out), truth


def main():
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else 20261216
    rounds = int(sys.argv[2]) if len(sys.argv) > 2 else 12
    rng = random.Random(seed)
    total_reads = 0
    for rnd in range(rounds):
        cycles = rng.choice([8, 37, 116, 224])
        srf, truth = synth_srf(rng, rng.randint(1, 3), rng.randint(1, 12), cycles)
        info = ztrdec.read_container(srf)
        assert info['base_caller_version'] == '1.8.1'
        got = []
        hdr = None
        end = info['size']
        for kind, off, size in ztrdec.iter_blocks(srf, info['size']):
            end = off + size
            if kind == 'H':
                pre, q = ztrdec.pstring(srf, off + 6)
                hdr = ztrdec.DataBlockHeader(pre, srf[off + 5], srf[q:off + size])
            elif kind == 'R':
                r = ztrdec.decode_read(hdr, srf, off, size)
                assert r['chain'] == (77, 80), r['chain']
                got.append((r['offs'], list(r['codes']), r['bases'].decode()))
        assert end == len(srf), (end, len(srf))
        assert len(got) == len(truth), (len(got), len(truth))
        for g, t in zip(got, truth):
            assert g[0] == t[0] and g[2] == t[2], 'offs/bases mismatch'
            assert g[1] == t[1], 'SLXI mismatch'
        total_reads += len(got)
    # canonical-code cross-check: decoder's io_lib-style canonical_codes must
    # equal the RFC 1951 construction (bit-reversed) on random length sets
    for _ in range(200):
        freq = {s: rng.randint(1, 1000) for s in rng.sample(range(257), rng.randint(2, 257))}
        lens = huffman_lengths(freq, 15)
        rfc = canonical(lens)
        mine = {s: (ztrdec.bit_reverse(c, n), n) for s, n, c in ztrdec.canonical_codes(list(lens.items()))}
        assert mine == rfc
    # negative test: a corrupted stream must raise, not silently decode
    srf, truth = synth_srf(rng, 1, 3, 37)
    bad = bytearray(srf)
    info0 = ztrdec.read_container(srf)
    for kind, off, size in ztrdec.iter_blocks(srf, info0['size']):
        if kind == 'R':
            bad[off + 24] ^= 0xA5  # inside the SLXI STHUFF payload
    try:
        info = ztrdec.read_container(bytes(bad))
        hdr = None
        outs = []
        for kind, off, size in ztrdec.iter_blocks(bytes(bad), info['size']):
            if kind == 'H':
                pre, q = ztrdec.pstring(bad, off + 6)
                hdr = ztrdec.DataBlockHeader(pre, bad[off + 5], bytes(bad[q:off + size]))
            else:
                outs.append(list(ztrdec.decode_read(hdr, bytes(bad), off, size)['codes']))
        corrupted_detected = outs != [t[1] for t in truth]
    except ztrdec.ZTRError:
        corrupted_detected = True
    assert corrupted_detected
    print('selftest_ztr OK: %d rounds, %d synthetic reads decoded exactly' % (rounds, total_reads))


if __name__ == '__main__':
    main()
