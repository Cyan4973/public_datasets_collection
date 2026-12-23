"""Self-test of cram30.py and ultima_streams.py on synthetic inputs.

Builds an independent rANS 4x8 encoder (order 0 and 1, htslib table layout) and
a synthetic CRAM 3.0 data container (EXTERNAL / HUFFMAN / BETA /
BYTE_ARRAY_LEN / BYTE_ARRAY_STOP encodings, raw/gzip/rANS blocks, mapped
records with X/S/I/D/i features, unmapped and supplementary records, tp:B:c and
t0:Z tags), then checks that both extractors return exactly the planted values
and that CRC damage, CRAM 3.1 methods and version 3.1 files are rejected.
"""

import os
import random
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cram30 as c  # noqa: E402
import ultima_streams as u  # noqa: E402

rng = random.Random(20261222)


# ---------------------------------------------------------------- encoders
def w_itf8(v):
    v &= 0xFFFFFFFF
    if v < 0x80:
        return bytes([v])
    if v < 0x4000:
        return bytes([0x80 | (v >> 8), v & 0xFF])
    if v < 0x200000:
        return bytes([0xC0 | (v >> 16), (v >> 8) & 0xFF, v & 0xFF])
    if v < 0x10000000:
        return bytes([0xE0 | (v >> 24), (v >> 16) & 0xFF, (v >> 8) & 0xFF, v & 0xFF])
    return bytes([0xF0 | ((v >> 28) & 0x0F), (v >> 20) & 0xFF, (v >> 12) & 0xFF, (v >> 4) & 0xFF, v & 0x0F])


def w_ltf8(v):
    v &= (1 << 64) - 1
    n = 0
    while n < 8 and v >= 1 << (8 * n + 7 - n):
        n += 1
    if n == 8:
        return b"\xff" + v.to_bytes(8, "big")
    first = ((0xFF << (8 - n)) & 0xFF) | (v >> (8 * n))
    return bytes([first]) + (v & ((1 << (8 * n)) - 1)).to_bytes(n, "big")


def normalise(counts):
    tot = sum(counts.values())
    F = {s: max(1, n * c.TOTFREQ // tot) for s, n in counts.items()}
    top = max(F, key=F.get)
    F[top] += c.TOTFREQ - sum(F.values())
    assert F[top] > 0 and sum(F.values()) == c.TOTFREQ
    return F


def w_table(F):
    out = bytearray()
    rle = 0
    for j in range(256):
        if not F.get(j):
            continue
        if rle:
            rle -= 1
        else:
            out.append(j)
            if j and F.get(j - 1):
                r = j + 1
                while r < 256 and F.get(r):
                    r += 1
                rle = r - (j + 1)
                out.append(rle)
        f = F[j]
        out += bytes([f]) if f < 128 else bytes([0x80 | (f >> 8), f & 0xFF])
    out.append(0)
    return bytes(out)


def cum_of(F):
    C, x = {}, 0
    for s in sorted(F):
        C[s] = x
        x += F[s]
    return C


def rans_emit(ops):
    R = [c.RANS_L] * 4
    out = bytearray()
    for k, f, cum in reversed(ops):
        x = R[k]
        x_max = ((c.RANS_L >> c.TF_SHIFT) << 8) * f
        while x >= x_max:
            out.append(x & 0xFF)
            x >>= 8
        R[k] = ((x // f) << c.TF_SHIFT) + (x % f) + cum
    for k in (3, 2, 1, 0):
        x = R[k]
        out += bytes([(x >> 24) & 0xFF, (x >> 16) & 0xFF, (x >> 8) & 0xFF, x & 0xFF])
    return bytes(reversed(out))


def rans_encode(data, order):
    n = len(data)
    if order == 0:
        from collections import Counter
        F = normalise(Counter(data))
        C = cum_of(F)
        body = w_table(F) + rans_emit([(i & 3, F[s], C[s]) for i, s in enumerate(data)])
    else:
        isz4 = n >> 2
        seq = []
        for i in range(isz4):
            for k in range(4):
                pos = k * isz4 + i
                seq.append((k, data[pos - 1] if i else 0, data[pos]))
        for pos in range(4 * isz4, n):
            seq.append((3, data[pos - 1] if pos else 0, data[pos]))
        ctx_counts = {}
        for _k, ctx, s in seq:
            ctx_counts.setdefault(ctx, {}).setdefault(s, 0)
            ctx_counts[ctx][s] += 1
        tabs = {ctx: normalise(cnt) for ctx, cnt in ctx_counts.items()}
        cums = {ctx: cum_of(F) for ctx, F in tabs.items()}
        outer = bytearray()
        rle = 0
        for i in range(256):
            if i not in tabs:
                continue
            if rle:
                rle -= 1
            else:
                outer.append(i)
                if i and (i - 1) in tabs:
                    r = i + 1
                    while r < 256 and r in tabs:
                        r += 1
                    rle = r - (i + 1)
                    outer.append(rle)
            outer += w_table(tabs[i])
        outer.append(0)
        body = bytes(outer) + rans_emit([(k, tabs[ctx][s], cums[ctx][s]) for k, ctx, s in seq])
    return bytes([order]) + struct.pack("<II", len(body), n) + body


def w_block(method, ctype, cid, raw, rans_order=0):
    if method == 0:
        data = raw
    elif method == 1:
        co = zlib.compressobj(6, zlib.DEFLATED, 31)
        data = co.compress(raw) + co.flush()
    elif method == 4:
        data = rans_encode(raw, rans_order)
    else:
        data = raw
    head = bytes([method, ctype]) + w_itf8(cid) + w_itf8(len(data)) + w_itf8(len(raw))
    blk = head + data
    return blk + struct.pack("<I", zlib.crc32(blk) & 0xFFFFFFFF)


def w_enc(codec, params):
    return w_itf8(codec) + w_itf8(len(params)) + params


def ext(cid):
    return w_enc(1, w_itf8(cid))


def huff(syms, lens):
    return w_enc(3, w_itf8(len(syms)) + b"".join(w_itf8(s) for s in syms)
                 + w_itf8(len(lens)) + b"".join(w_itf8(n) for n in lens))


def tagkey(name, typ):
    return (ord(name[0]) << 16) | (ord(name[1]) << 8) | ord(typ)


class BitWriter:
    def __init__(self):
        self.out = bytearray()
        self.cur = 0
        self.n = 0

    def put(self, v, nbits):
        for b in range(nbits - 1, -1, -1):
            self.cur = (self.cur << 1) | ((v >> b) & 1)
            self.n += 1
            if self.n == 8:
                self.out.append(self.cur)
                self.cur = self.n = 0

    def done(self):
        if self.n:
            self.out.append(self.cur << (8 - self.n))
        return bytes(self.out)


# --------------------------------------------------------- synthetic CRAM
def build_container(n_rec=60):
    XX = tagkey("XX", "i")
    TP, T0 = u.TAG_TP, u.TAG_T0
    td = [[TP, T0], [TP, T0, XX]]
    streams = {cid: bytearray() for cid in (1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 100, 101, 102)}
    core = BitWriter()
    # MF: canonical HUFFMAN {0:1 bit, 1:2 bits, 2:2 bits} -> codes 0, 10, 11
    mf_codes = {0: (0b0, 1), 1: (0b10, 2), 2: (0b11, 2)}
    expected = []
    for i in range(n_rec):
        kind = rng.random()
        flag = 0x800 if kind < 0.2 else (0x4 if kind < 0.3 else (0x10 if rng.random() < 0.5 else 0))
        rl = rng.randint(1, 400)
        qual = bytes(rng.choice((0, 1, 3, 6, 9, 12, 15, 17, 19, 25, 35)) for _ in range(rl))
        if i == 7 and not flag & 0x900:
            qual = b"\xff" * rl  # missing quality -> dropped
        tpv = bytes((rng.choice((0, 0, 1, -1, 2, -3)) & 0xFF) for _ in range(rl))
        t0v = bytes(rng.choice((35, 35, 25, 3, 0)) for _ in range(rl))
        tl = 1 if rng.random() < 0.5 else 0
        streams[1] += w_itf8(flag)                       # BF
        core.put(rl, 10)                                 # RL: BETA(0, 10)
        streams[2] += w_itf8(rng.randint(0, 500))        # AP
        streams[3] += f"read{i}".encode() + b"\t"        # RN: STOP 9
        mf = rng.choice((0, 1, 2))
        core.put(*mf_codes[mf])                          # MF (detached, CF=3)
        streams[4] += w_itf8(tl)                         # TL
        raw_tp = b"c" + struct.pack("<i", rl) + tpv
        streams[100] += w_itf8(len(raw_tp)) + raw_tp
        streams[101] += bytes(v + 33 for v in t0v) + b"\0" + b"\t"
        if tl == 1:
            streams[102] += struct.pack("<i", rng.randint(-5, 5))
        if not flag & 0x4:
            feats = []
            for _ in range(rng.randint(0, 4)):
                fc = rng.choice(b"XSIDi")
                feats.append(fc)
            streams[5] += w_itf8(len(feats))             # FN
            for fc in feats:
                streams[6].append(fc)                    # FC
                streams[7] += w_itf8(rng.randint(1, 50))  # FP
                if fc == ord("X"):
                    streams[8].append(rng.randint(0, 3))
                elif fc == ord("S"):
                    streams[9] += b"ACGT"[: rng.randint(1, 4)] + b"\0"
                elif fc == ord("I"):
                    ins = b"GATTACA"[: rng.randint(1, 7)]
                    streams[10] += w_itf8(len(ins)) + ins
                elif fc == ord("D"):
                    streams[11] += w_itf8(rng.randint(1, 9))
                else:
                    streams[13] += b"A"
            streams[14] += w_itf8(rng.randint(0, 60))    # MQ
        else:
            streams[13] += bytes(rng.choice(b"ACGT") for _ in range(rl))  # BA
        streams[12] += qual                              # QS
        expected.append((flag, rl, qual, tpv, t0v))
    # Compression header.
    td_raw = b"".join(b"".join(bytes([(k >> 16) & 255, (k >> 8) & 255, k & 255]) for k in line) + b"\0" for line in td)
    pres_entries = [b"RN\x01", b"AP\x01", b"RR\x01", b"SM" + bytes(5), b"TD" + w_itf8(len(td_raw)) + td_raw]
    pres = w_itf8(len(pres_entries)) + b"".join(pres_entries)
    ds = {
        "BF": ext(1), "CF": huff([3], [0]), "RL": w_enc(6, w_itf8(0) + w_itf8(10)), "AP": ext(2),
        "RG": huff([0], [0]), "RN": w_enc(5, b"\t" + w_itf8(3)), "MF": huff([0, 1, 2], [1, 2, 2]),
        "NS": huff([-1], [0]), "NP": huff([0], [0]), "TS": huff([0], [0]), "TL": ext(4),
        "FN": ext(5), "FC": ext(6), "FP": ext(7), "BS": ext(8), "SC": w_enc(5, b"\0" + w_itf8(9)),
        "IN": w_enc(4, ext(10) + ext(10)), "DL": ext(11), "QS": ext(12), "BA": ext(13), "MQ": ext(14),
    }
    ds_raw = w_itf8(len(ds)) + b"".join(k.encode() + v for k, v in ds.items())
    tags = {TP: w_enc(4, ext(100) + ext(100)), T0: w_enc(5, b"\t" + w_itf8(101)),
            XX: w_enc(4, huff([4], [0]) + ext(102))}
    tg_raw = w_itf8(len(tags)) + b"".join(w_itf8(k) + v for k, v in tags.items())
    comp = b"".join(w_itf8(len(part)) + part for part in (pres, ds_raw, tg_raw))
    ext_ids = sorted(streams)
    methods = {1: (4, 0), 12: (4, 1), 100: (1, 0), 101: (4, 1), 13: (4, 0), 3: (0, 0)}
    ext_blocks = b"".join(w_block(methods.get(cid, (1, 0))[0], 4, cid, bytes(streams[cid]), methods.get(cid, (1, 0))[1])
                          for cid in ext_ids)
    core_blk = w_block(0, 5, 0, core.done())
    slice_hdr = (w_itf8(0) + w_itf8(1000) + w_itf8(500) + w_itf8(n_rec) + w_ltf8(0)
                 + w_itf8(1 + len(ext_ids)) + w_itf8(1 + len(ext_ids)) + w_itf8(0)
                 + b"".join(w_itf8(x) for x in ext_ids) + w_itf8(-1) + bytes(16))
    comp_blk = w_block(1, 1, 0, comp)
    sh_blk = w_block(0, 2, 0, slice_hdr)
    body = comp_blk + sh_blk + core_blk + ext_blocks
    n_blocks = 3 + len(ext_ids)
    head = (struct.pack("<i", len(body)) + w_itf8(0) + w_itf8(1000) + w_itf8(500) + w_itf8(n_rec)
            + w_ltf8(0) + w_ltf8(sum(e[1] for e in expected)) + w_itf8(n_blocks) + w_itf8(1) + w_itf8(len(comp_blk)))
    head += struct.pack("<I", zlib.crc32(head) & 0xFFFFFFFF)
    return head + body, expected


def main():
    # 1. Varints.
    for v in (0, 1, 127, 128, 16383, 16384, 2097151, 2097152, 268435455, 268435456, 2**31 - 1, -1, -2):
        assert c.itf8(w_itf8(v), 0) == (v, len(w_itf8(v))), v
    for v in (0, 1, 127, 128, 2**14, 2**21, 2**28, 2**35, 2**42, 2**49, 2**56, 2**62):
        assert c.ltf8(w_ltf8(v), 0) == (v, len(w_ltf8(v))), v
    # 2. rANS round trips (order 0/1, all remainder lengths, skewed and wide alphabets).
    cases = [bytes([5]), bytes([0, 1]), bytes(range(256)) * 3, bytes([35] * 999 + [25]),
             bytes(rng.choice((0, 1, 3, 6, 9, 12, 15, 17, 19, 25, 35)) for _ in range(20003)),
             bytes(rng.randrange(256) for _ in range(5001)), bytes(rng.choice(b"DDDD:4$!") for _ in range(4098))]
    for data in cases:
        for order in (0, 1):
            enc = rans_encode(data, order)
            dec = c.rans_decode(enc)
            assert dec == data, (order, len(data))
    print(f"selftest rans ok ({len(cases)} inputs x orders 0/1)")
    # 3. Synthetic container: both extractors.
    buf, expected = build_container()
    keep = [e for e in expected if not e[0] & 0x900 and e[2].count(0xFF) != len(e[2])]
    want_qs = b"".join(e[2] for e in keep)
    want_tp = b"".join(e[3] for e in keep)
    want_t0 = b"".join(e[4] for e in keep)
    ch, binfo, qs, t0, tp, st = u.extract_walk(buf)
    assert (qs, t0, tp) == (want_qs, want_t0, want_tp), "walk extractor mismatch"
    assert st["supplementary"] == sum(1 for e in expected if e[0] & 0x800)
    assert st["unmapped_primary"] == sum(1 for e in expected if e[0] & 0x4 and not e[0] & 0x900)
    ch2, qs2, t02, tp2, st2 = u.extract_blocks(buf)
    assert (qs2, t02, tp2) == (want_qs, want_t0, want_tp) and st2 == st, "block extractor mismatch"
    print(f"selftest container ok records={len(expected)} kept={st['kept_reads']} values={len(qs)} "
          f"dropped_missing={st['dropped_missing_qual']}")
    # 4. Damage and unsupported codecs must fail loudly.
    bad = bytearray(buf)
    bad[len(bad) // 2] ^= 0x40
    for fn in (u.extract_walk, u.extract_blocks):
        try:
            fn(bytes(bad))
        except c.CramError as exc:
            assert "CRC32" in str(exc), exc
        else:
            raise AssertionError("corrupted block accepted")
    blk = bytearray(w_block(0, 4, 9, b"abc"))
    blk[0] = 5
    blk[-4:] = struct.pack("<I", zlib.crc32(bytes(blk[:-4])) & 0xFFFFFFFF)
    try:
        c.parse_block(bytes(blk), 0)
    except c.CramError as exc:
        assert "rans4x16" in str(exc)
    else:
        raise AssertionError("CRAM 3.1 method accepted")
    try:
        c.parse_file_definition(b"CRAM\x03\x01" + bytes(20))
    except c.CramError:
        pass
    else:
        raise AssertionError("CRAM 3.1 file accepted")
    print("selftest=ok")


if __name__ == "__main__":
    main()
