"""Minimal pure-stdlib CRAM 3.0 reader (container, block, compression header,
slice header, record walk) with a rANS 4x8 order-0/1 decoder.

Only what this recipe needs: block methods 0 (raw), 1 (gzip) and 4 (rANS 4x8);
encodings NULL, EXTERNAL, HUFFMAN, BETA, BYTE_ARRAY_LEN and BYTE_ARRAY_STOP.
Anything else (CRAM 3.1 codecs rANS-Nx16/arith/fqzcomp/tok3, bzip2, lzma,
GOLOMB/SUBEXP/GAMMA encodings) raises CramError: the recipe fails loudly instead
of shipping container bytes. Reference sequences are never needed: bases are
decoded only as far as the stream positions require and then discarded.
"""

import struct
import zlib


class CramError(Exception):
    pass


# --------------------------------------------------------------------------
# Variable-length integers
# --------------------------------------------------------------------------

def itf8(buf, p):
    b0 = buf[p]
    if b0 < 0x80:
        return b0, p + 1
    if b0 < 0xC0:
        return ((b0 & 0x7F) << 8) | buf[p + 1], p + 2
    if b0 < 0xE0:
        return ((b0 & 0x3F) << 16) | (buf[p + 1] << 8) | buf[p + 2], p + 3
    if b0 < 0xF0:
        return ((b0 & 0x1F) << 24) | (buf[p + 1] << 16) | (buf[p + 2] << 8) | buf[p + 3], p + 4
    v = ((b0 & 0x0F) << 28) | (buf[p + 1] << 20) | (buf[p + 2] << 12) | (buf[p + 3] << 4) | (buf[p + 4] & 0x0F)
    if v >= 1 << 31:
        v -= 1 << 32
    return v, p + 5


def ltf8(buf, p):
    b0 = buf[p]
    n = 0
    while n < 8 and (b0 << n) & 0x80:
        n += 1
    v = b0 & (0xFF >> (n + 1)) if n < 8 else 0
    for k in range(n):
        v = (v << 8) | buf[p + 1 + k]
    if v >= 1 << 63:
        v -= 1 << 64
    return v, p + 1 + n


def itf8_array(buf, p):
    n, p = itf8(buf, p)
    out = []
    for _ in range(n):
        v, p = itf8(buf, p)
        out.append(v)
    return out, p


# --------------------------------------------------------------------------
# rANS 4x8 (CRAM 3.0 block method 4)
# --------------------------------------------------------------------------

TF_SHIFT = 12
TOTFREQ = 1 << TF_SHIFT
RANS_L = 1 << 23


def _read_freq(buf, p):
    f = buf[p]
    p += 1
    if f >= 128:
        f = ((f & 127) << 8) | buf[p]
        p += 1
    return f, p


def _read_table(buf, p):
    """One run-length coded symbol->frequency table (htslib rANS_static.c)."""
    F = {}
    rle = 0
    j = buf[p]
    p += 1
    while True:
        f, p = _read_freq(buf, p)
        F[j] = f
        if not rle and j + 1 == buf[p]:
            j = buf[p]
            rle = buf[p + 1]
            p += 2
        elif rle:
            rle -= 1
            j += 1
        else:
            j = buf[p]
            p += 1
        if j == 0:
            break
    return F, p


def _lookup(F):
    """Per-slot tables: symbol, frequency and (slot - cumulative base)."""
    sym = bytearray(TOTFREQ)
    freq = [0] * TOTFREQ
    delta = [0] * TOTFREQ
    x = 0
    for s in sorted(F):
        f = F[s]
        if f == 0:
            continue
        if x + f > TOTFREQ:
            raise CramError("rANS frequency table exceeds TOTFREQ")
        for m in range(x, x + f):
            sym[m] = s
            freq[m] = f
            delta[m] = m - x
        x += f
    if x == 0:
        raise CramError("empty rANS frequency table")
    return sym, freq, delta


def rans_decode(data):
    data = bytes(data)
    if len(data) < 9:
        raise CramError("rANS stream too short")
    order = data[0]
    comp_sz, out_sz = struct.unpack_from("<II", data, 1)
    if comp_sz != len(data) - 9:
        raise CramError(f"rANS compressed size {comp_sz} != {len(data) - 9}")
    if out_sz == 0:
        return b""
    buf = data + b"\0" * 8  # tail slack for the final renormalisation reads
    p = 9
    if order == 0:
        F, p = _read_table(buf, p)
        sym, freq, delta = _lookup(F)
        R = list(struct.unpack_from("<4I", buf, p))
        p += 16
        out = bytearray(out_sz)
        mask = TOTFREQ - 1
        for i in range(out_sz):
            k = i & 3
            r = R[k]
            m = r & mask
            out[i] = sym[m]
            r = freq[m] * (r >> TF_SHIFT) + delta[m]
            while r < RANS_L:
                r = (r << 8) | buf[p]
                p += 1
            R[k] = r
    elif order == 1:
        tables = {}
        rle_i = 0
        i = buf[p]
        p += 1
        while True:
            F, p = _read_table(buf, p)
            tables[i] = _lookup(F)
            if not rle_i and i + 1 == buf[p]:
                i = buf[p]
                rle_i = buf[p + 1]
                p += 2
            elif rle_i:
                rle_i -= 1
                i += 1
            else:
                i = buf[p]
                p += 1
            if i == 0:
                break
        R = list(struct.unpack_from("<4I", buf, p))
        p += 16
        out = bytearray(out_sz)
        mask = TOTFREQ - 1
        isz4 = out_sz >> 2
        ctx = [0, 0, 0, 0]
        starts = (0, isz4, 2 * isz4, 3 * isz4)
        try:
            for i in range(isz4):
                for k in range(4):
                    sym, freq, delta = tables[ctx[k]]
                    r = R[k]
                    m = r & mask
                    c = sym[m]
                    out[starts[k] + i] = c
                    r = freq[m] * (r >> TF_SHIFT) + delta[m]
                    while r < RANS_L:
                        r = (r << 8) | buf[p]
                        p += 1
                    R[k] = r
                    ctx[k] = c
            for i in range(4 * isz4, out_sz):
                sym, freq, delta = tables[ctx[3]]
                r = R[3]
                m = r & mask
                c = sym[m]
                out[i] = c
                r = freq[m] * (r >> TF_SHIFT) + delta[m]
                while r < RANS_L:
                    r = (r << 8) | buf[p]
                    p += 1
                R[3] = r
                ctx[3] = c
        except KeyError as exc:
            raise CramError(f"rANS order-1 context {exc} has no table") from None
    else:
        raise CramError(f"rANS order byte {order} not 0/1")
    if p > len(data) + 4:
        raise CramError("rANS decoder overran the stream")
    return bytes(out)


# --------------------------------------------------------------------------
# Containers and blocks
# --------------------------------------------------------------------------

METHOD_NAMES = {0: "raw", 1: "gzip", 2: "bzip2", 3: "lzma", 4: "rans4x8",
                5: "rans4x16", 6: "arith", 7: "fqzcomp", 8: "tok3"}
ALLOWED_METHODS = (0, 1, 4)


def parse_file_definition(buf):
    if buf[:4] != b"CRAM":
        raise CramError("missing CRAM magic")
    major, minor = buf[4], buf[5]
    if (major, minor) != (3, 0):
        raise CramError(f"CRAM version {major}.{minor}, only 3.0 is supported")
    return {"major": major, "minor": minor, "file_id": buf[6:26]}


def parse_container_header(buf, p=0):
    start = p
    (length,) = struct.unpack_from("<i", buf, p)
    p += 4
    ref_id, p = itf8(buf, p)
    ref_start, p = itf8(buf, p)
    span, p = itf8(buf, p)
    n_records, p = itf8(buf, p)
    rec_counter, p = ltf8(buf, p)
    n_bases, p = ltf8(buf, p)
    n_blocks, p = itf8(buf, p)
    landmarks, p = itf8_array(buf, p)
    crc_calc = zlib.crc32(bytes(buf[start:p])) & 0xFFFFFFFF
    (crc_stored,) = struct.unpack_from("<I", buf, p)
    p += 4
    if crc_calc != crc_stored:
        raise CramError(f"container header CRC32 mismatch at {start}: {crc_calc:08x} != {crc_stored:08x}")
    return {
        "length": length, "ref_id": ref_id, "start": ref_start, "span": span,
        "n_records": n_records, "record_counter": rec_counter, "n_bases": n_bases,
        "n_blocks": n_blocks, "landmarks": landmarks, "header_size": p - start,
        "crc32": crc_stored,
    }


def parse_block(buf, p):
    start = p
    method = buf[p]
    ctype = buf[p + 1]
    p += 2
    cid, p = itf8(buf, p)
    csize, p = itf8(buf, p)
    rsize, p = itf8(buf, p)
    data = bytes(buf[p:p + csize])
    if len(data) != csize:
        raise CramError("truncated block")
    p += csize
    crc_calc = zlib.crc32(bytes(buf[start:p])) & 0xFFFFFFFF
    (crc_stored,) = struct.unpack_from("<I", buf, p)
    p += 4
    if crc_calc != crc_stored:
        raise CramError(f"block CRC32 mismatch at {start} (cid {cid}): {crc_calc:08x} != {crc_stored:08x}")
    if method not in ALLOWED_METHODS:
        raise CramError(f"block cid {cid} uses method {method} ({METHOD_NAMES.get(method, '?')}); "
                        "only raw/gzip/rANS4x8 (CRAM 3.0) are supported")
    return {"method": method, "content_type": ctype, "content_id": cid,
            "comp_size": csize, "raw_size": rsize, "data": data, "offset": start,
            "end": p}


def block_payload(blk):
    m = blk["method"]
    if m == 0:
        out = blk["data"]
    elif m == 1:
        out = zlib.decompress(blk["data"], 31)
    elif m == 4:
        out = rans_decode(blk["data"])
    else:
        raise CramError(f"method {m} not supported")
    if len(out) != blk["raw_size"]:
        raise CramError(f"block cid {blk['content_id']}: decoded {len(out)} bytes, declared {blk['raw_size']}")
    return out


# --------------------------------------------------------------------------
# Compression header
# --------------------------------------------------------------------------

E_NULL, E_EXTERNAL, E_GOLOMB, E_HUFFMAN, E_BYTE_ARRAY_LEN, E_BYTE_ARRAY_STOP, E_BETA = 0, 1, 2, 3, 4, 5, 6


def parse_encoding(buf, p):
    codec, p = itf8(buf, p)
    plen, p = itf8(buf, p)
    params = buf[p:p + plen]
    p += plen
    q = 0
    if codec == E_NULL:
        enc = (E_NULL,)
    elif codec == E_EXTERNAL:
        cid, q = itf8(params, 0)
        enc = (E_EXTERNAL, cid)
    elif codec == E_HUFFMAN:
        syms, q = itf8_array(params, 0)
        lens, q = itf8_array(params, q)
        if len(syms) != len(lens):
            raise CramError("HUFFMAN alphabet/length mismatch")
        enc = (E_HUFFMAN, tuple(syms), tuple(lens))
    elif codec == E_BETA:
        off, q = itf8(params, 0)
        nbits, q = itf8(params, q)
        enc = (E_BETA, off, nbits)
    elif codec == E_BYTE_ARRAY_LEN:
        len_enc, q = parse_encoding(params, 0)
        val_enc, q = parse_encoding(params, q)
        enc = (E_BYTE_ARRAY_LEN, len_enc, val_enc)
    elif codec == E_BYTE_ARRAY_STOP:
        stop = params[0]
        cid, q = itf8(params, 1)
        enc = (E_BYTE_ARRAY_STOP, stop, cid)
    else:
        raise CramError(f"encoding codec {codec} not supported")
    if q != plen:
        raise CramError(f"encoding codec {codec}: parameter length {plen} != parsed {q}")
    return enc, p


def tag_key_name(key):
    return chr((key >> 16) & 0xFF) + chr((key >> 8) & 0xFF) + ":" + chr(key & 0xFF)


def parse_compression_header(payload):
    p = 0
    # Preservation map.
    _size, p = itf8(payload, p)
    n, p = itf8(payload, p)
    pres = {"RN": True, "AP": True, "RR": True, "SM": None, "TD": []}
    for _ in range(n):
        key = payload[p:p + 2].decode("ascii")
        p += 2
        if key in ("RN", "AP", "RR"):
            pres[key] = bool(payload[p])
            p += 1
        elif key == "SM":
            pres["SM"] = bytes(payload[p:p + 5])
            p += 5
        elif key == "TD":
            tlen, p = itf8(payload, p)
            raw = bytes(payload[p:p + tlen])
            p += tlen
            lines = raw.split(b"\0")
            if lines and lines[-1] == b"":
                lines = lines[:-1]
            td = []
            for line in lines:
                if len(line) % 3:
                    raise CramError("TD line length is not a multiple of 3")
                td.append([(line[k] << 16) | (line[k + 1] << 8) | line[k + 2] for k in range(0, len(line), 3)])
            pres["TD"] = td
        else:
            raise CramError(f"unknown preservation key {key!r}")
    # Data series encodings.
    _size, p = itf8(payload, p)
    n, p = itf8(payload, p)
    ds = {}
    for _ in range(n):
        key = payload[p:p + 2].decode("ascii")
        p += 2
        enc, p = parse_encoding(payload, p)
        ds[key] = enc
    # Tag encodings.
    _size, p = itf8(payload, p)
    n, p = itf8(payload, p)
    tags = {}
    for _ in range(n):
        key, p = itf8(payload, p)
        enc, p = parse_encoding(payload, p)
        tags[key] = enc
    return {"preservation": pres, "data_series": ds, "tags": tags}


def parse_slice_header(payload):
    p = 0
    ref_id, p = itf8(payload, p)
    start, p = itf8(payload, p)
    span, p = itf8(payload, p)
    n_records, p = itf8(payload, p)
    rec_counter, p = ltf8(payload, p)
    n_blocks, p = itf8(payload, p)
    content_ids, p = itf8_array(payload, p)
    embedded_ref, p = itf8(payload, p)
    md5 = bytes(payload[p:p + 16])
    return {"ref_id": ref_id, "start": start, "span": span, "n_records": n_records,
            "record_counter": rec_counter, "n_blocks": n_blocks,
            "content_ids": content_ids, "embedded_ref": embedded_ref, "md5": md5}


# --------------------------------------------------------------------------
# Record decoding
# --------------------------------------------------------------------------

class ByteStream:
    __slots__ = ("buf", "pos")

    def __init__(self, buf):
        self.buf = buf
        self.pos = 0


class BitStream:
    __slots__ = ("buf", "pos", "bit")

    def __init__(self, buf):
        self.buf = buf
        self.pos = 0
        self.bit = 7

    def read_bits(self, n):
        v = 0
        buf = self.buf
        for _ in range(n):
            if self.pos >= len(buf):
                raise CramError("core bit stream exhausted")
            v = (v << 1) | ((buf[self.pos] >> self.bit) & 1)
            self.bit -= 1
            if self.bit < 0:
                self.bit = 7
                self.pos += 1
        return v


BYTE_SERIES = {"BA", "QS", "BS", "FC"}
ARRAY_SERIES = {"RN", "SC", "IN", "BB", "QQ"}


class SliceDecoder:
    """Decodes the records of one slice. `streams` maps content id -> ByteStream."""

    def __init__(self, comp, core, streams):
        self.comp = comp
        self.core = BitStream(core)
        self.streams = streams
        self.int_dec = {}
        self.byte_dec = {}
        self.arr_dec = {}
        for key, enc in comp["data_series"].items():
            if key in ARRAY_SERIES:
                self.arr_dec[key] = self._make_array(enc, key)
            elif key in BYTE_SERIES:
                self.byte_dec[key] = self._make_scalar(enc, key, byte=True)
            else:
                self.int_dec[key] = self._make_scalar(enc, key, byte=False)
        self.tag_dec = {k: self._make_array(e, tag_key_name(k)) for k, e in comp["tags"].items()}

    def _stream(self, cid, what):
        s = self.streams.get(cid)
        if s is None:
            raise CramError(f"{what}: external block cid {cid} missing from slice")
        return s

    def _make_scalar(self, enc, what, byte):
        kind = enc[0]
        if kind == E_EXTERNAL:
            cid = enc[1]
            if byte:
                def dec():
                    s = self._stream(cid, what)
                    if s.pos >= len(s.buf):
                        raise CramError(f"{what}: external stream {cid} exhausted")
                    v = s.buf[s.pos]
                    s.pos += 1
                    return v
            else:
                def dec():
                    s = self._stream(cid, what)
                    if s.pos >= len(s.buf):
                        raise CramError(f"{what}: external stream {cid} exhausted")
                    v, s.pos = itf8(s.buf, s.pos)
                    return v
            return dec
        if kind == E_HUFFMAN:
            syms, lens = enc[1], enc[2]
            if len(syms) == 1 and lens[0] == 0:
                const = syms[0]
                return lambda: const
            order = sorted(range(len(syms)), key=lambda k: (lens[k], syms[k]))
            table = {}
            code = 0
            prev = lens[order[0]]
            for k in order:
                code <<= lens[k] - prev
                prev = lens[k]
                table[(lens[k], code)] = syms[k]
                code += 1
            maxlen = max(lens)

            def dec():
                v = 0
                for n in range(1, maxlen + 1):
                    v = (v << 1) | self.core.read_bits(1)
                    s = table.get((n, v))
                    if s is not None:
                        return s
                raise CramError(f"{what}: invalid HUFFMAN code")
            return dec
        if kind == E_BETA:
            off, nbits = enc[1], enc[2]
            return lambda: self.core.read_bits(nbits) - off
        if kind == E_NULL:
            def dec():
                raise CramError(f"{what}: NULL encoding was read")
            return dec
        raise CramError(f"{what}: encoding {kind} not usable for a scalar series")

    def _make_array(self, enc, what):
        kind = enc[0]
        if kind == E_BYTE_ARRAY_LEN:
            len_dec = self._make_scalar(enc[1], what + "/len", byte=False)
            val = enc[2]
            if val[0] == E_EXTERNAL:
                cid = val[1]

                def dec():
                    n = len_dec()
                    s = self._stream(cid, what)
                    if n < 0 or s.pos + n > len(s.buf):
                        raise CramError(f"{what}: array of {n} bytes overruns stream {cid}")
                    v = s.buf[s.pos:s.pos + n]
                    s.pos += n
                    return v
                return dec
            byte_dec = self._make_scalar(val, what + "/val", byte=True)
            return lambda: bytes(byte_dec() for _ in range(len_dec()))
        if kind == E_BYTE_ARRAY_STOP:
            stop, cid = enc[1], enc[2]

            def dec():
                s = self._stream(cid, what)
                e = s.buf.find(bytes([stop]), s.pos)
                if e < 0:
                    raise CramError(f"{what}: stop byte {stop} not found in stream {cid}")
                v = s.buf[s.pos:e]
                s.pos = e + 1
                return v
            return dec
        if kind == E_NULL:
            def dec():
                raise CramError(f"{what}: NULL encoding was read")
            return dec
        raise CramError(f"{what}: encoding {kind} not usable for a byte array")

    def _int(self, key):
        d = self.int_dec.get(key)
        if d is None:
            raise CramError(f"data series {key} needed but not encoded")
        return d()

    def _byte(self, key):
        d = self.byte_dec.get(key)
        if d is None:
            raise CramError(f"data series {key} needed but not encoded")
        return d()

    def _arr(self, key):
        d = self.arr_dec.get(key)
        if d is None:
            raise CramError(f"data series {key} needed but not encoded")
        return d()

    def records(self, n_records, multi_ref, want_tags):
        """Yield dicts: flag, cram_flags, read_length, qual (bytes or None), tags {key: bytes}."""
        pres = self.comp["preservation"]
        td = pres["TD"]
        rn_kept = pres["RN"]
        for _ in range(n_records):
            bf = self._int("BF")
            cf = self._int("CF")
            if multi_ref:
                self._int("RI")
            rl = self._int("RL")
            self._int("AP")
            self._int("RG")
            if rn_kept:
                self._arr("RN")
            if cf & 0x2:
                self._int("MF")
                if not rn_kept:
                    self._arr("RN")
                self._int("NS")
                self._int("NP")
                self._int("TS")
            elif cf & 0x4:
                self._int("NF")
            tl = self._int("TL")
            if tl < 0 or tl >= len(td):
                raise CramError(f"TL {tl} outside TD ({len(td)} lines)")
            tags = {}
            for key in td[tl]:
                d = self.tag_dec.get(key)
                if d is None:
                    raise CramError(f"tag {tag_key_name(key)} has no encoding")
                v = d()
                if key in want_tags:
                    tags[key] = v
            qual = None
            if not bf & 0x4:
                fn = self._int("FN")
                for _f in range(fn):
                    fc = self._byte("FC")
                    self._int("FP")
                    if fc == 0x58:      # X: substitution
                        self._byte("BS")
                    elif fc == 0x53:    # S: soft clip
                        self._arr("SC")
                    elif fc == 0x49:    # I: insertion
                        self._arr("IN")
                    elif fc == 0x69:    # i: single-base insertion
                        self._byte("BA")
                    elif fc == 0x44:    # D: deletion
                        self._int("DL")
                    elif fc == 0x42:    # B: base + quality
                        self._byte("BA")
                        self._byte("QS")
                    elif fc == 0x51:    # Q: quality score
                        self._byte("QS")
                    elif fc == 0x71:    # q: quality scores
                        self._arr("QQ")
                    elif fc == 0x62:    # b: bases
                        self._arr("BB")
                    elif fc == 0x48:    # H: hard clip
                        self._int("HC")
                    elif fc == 0x50:    # P: padding
                        self._int("PD")
                    elif fc == 0x4E:    # N: reference skip
                        self._int("RS")
                    else:
                        raise CramError(f"unknown read feature code {fc}")
                self._int("MQ")
                if cf & 0x1:
                    qual = self._qual(rl)
            else:
                if not cf & 0x8:
                    for _b in range(rl):
                        self._byte("BA")
                if cf & 0x1:
                    qual = self._qual(rl)
            yield {"flag": bf, "cram_flags": cf, "read_length": rl, "qual": qual, "tags": tags}

    def _qual(self, rl):
        enc = self.comp["data_series"].get("QS")
        if enc and enc[0] == E_EXTERNAL:
            s = self._stream(enc[1], "QS")
            if s.pos + rl > len(s.buf):
                raise CramError("QS stream exhausted")
            v = s.buf[s.pos:s.pos + rl]
            s.pos += rl
            return v
        return bytes(self._byte("QS") for _ in range(rl))


def decode_container(buf, want_tags):
    """Decode one data container held entirely in `buf` (starting at offset 0).

    Returns (container_header, compression_header, slices, block_info) where
    slices is a list of (slice_header, [records]) and block_info lists every
    block's (content_type, content_id, method, comp_size, raw_size)."""
    ch = parse_container_header(buf, 0)
    base = ch["header_size"]
    if base + ch["length"] != len(buf):
        raise CramError(f"container length {ch['length']} + header {base} != buffer {len(buf)}")
    p = base
    blocks = []
    for _ in range(ch["n_blocks"]):
        blk = parse_block(buf, p)
        blocks.append(blk)
        p = blk["end"]
    if p != len(buf):
        raise CramError(f"blocks end at {p}, container ends at {len(buf)}")
    if not blocks or blocks[0]["content_type"] != 1:
        raise CramError("first block is not a compression header")
    comp = parse_compression_header(block_payload(blocks[0]))
    block_info = [(b["content_type"], b["content_id"], b["method"], b["comp_size"], b["raw_size"]) for b in blocks]
    by_offset = {b["offset"] - base: i for i, b in enumerate(blocks)}
    slices = []
    for lm in ch["landmarks"]:
        if lm not in by_offset:
            raise CramError(f"landmark {lm} is not a block boundary")
        i = by_offset[lm]
        sh_blk = blocks[i]
        if sh_blk["content_type"] != 2:
            raise CramError("landmark does not point at a slice header")
        sh = parse_slice_header(block_payload(sh_blk))
        sblocks = blocks[i + 1:i + 1 + sh["n_blocks"]]
        if len(sblocks) != sh["n_blocks"]:
            raise CramError("slice declares more blocks than the container holds")
        core = None
        streams = {}
        for b in sblocks:
            if b["content_type"] == 5:
                core = block_payload(b)
            elif b["content_type"] == 4:
                streams[b["content_id"]] = ByteStream(block_payload(b))
            else:
                raise CramError(f"unexpected block content type {b['content_type']} in slice")
        if sorted(streams) != sorted(c for c in sh["content_ids"] if c != 0) and \
                sorted(streams) != sorted(sh["content_ids"]):
            raise CramError("slice content ids do not match its external blocks")
        dec = SliceDecoder(comp, core if core is not None else b"", streams)
        recs = list(dec.records(sh["n_records"], sh["ref_id"] == -2, want_tags))
        leftovers = {cid: len(s.buf) - s.pos for cid, s in streams.items() if s.pos != len(s.buf)}
        if leftovers:
            raise CramError(f"external streams not fully consumed: {leftovers}")
        slices.append((sh, recs))
    return ch, comp, slices, block_info
