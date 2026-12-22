#!/usr/bin/env python3
"""Pure-stdlib reader for AbacusSummit light-cone PID files (LightCone*_pid_Step*.asdf).

Each file is ASDF 1.0.0 with one ndarray, data.packedpid (uint64,
little-endian, shape [N]), stored in a single ASDF block (54-byte header,
magic \\xd3BLK) with abacusutils 'blsc' compression, followed by a
'#ASDF BLOCK INDEX' tail. The block payload is a sequence of frames
[u32 big-endian length][blosc1 chunk]. A blosc1 chunk has a 16-byte header
(version, versionlz, flags, typesize, nbytes, blocksize, cbytes as LE u32)
and, unless the memcpy flag (0x02) is set, a u32 LE block-start table
followed by per-block streams [i32 LE csize][zstd frame] (raw copy when
csize equals the stream size). Flags: 0x01 byte shuffle, 0x02 memcpy, 0x04
bit shuffle, 0x10 don't split, bits 5-7 codec (4 = zstd). The pid files use
flags 0x94 (zstd, don't split, bit shuffle), typesize 8 (one uint64 word),
chunks of 12 MiB and blocksize 3 MiB.

Bit shuffle (bitshuffle library layout as used by c-blosc, generic in the
element size T): a block of n elements of T bytes, n = floor(bytes/T)
floored to a multiple of 8, is stored as 8*T bit-rows of n/8 bytes; row
index = byte*8 + bit, and bit j of a row (byte j//8, bit j%8, LSB first) is
that bit of element j. Bytes beyond the floored T*n are stored as-is.
c-blosc 1.x bitshuffle() applies this only when floor(bytes/T) is a multiple
of 8, otherwise it memcpys the whole block; blosc blocks are always whole
multiples of T, so a block (full or the final partial block of a chunk) is
bit-shuffled exactly when it holds a multiple of 8 words, i.e. its byte size
is a multiple of 64 for T = 8. This is the same rule the accepted heal (T=4)
and rvint (T=12) recipes established on real files.

packedpid word (abacusutils abacusnbody/data/bitpacked.py, 'the 64-bit aux
field'): bits 0-14 Lagrangian lattice index i (AUXXPID 0x7FFF), bits 16-30
index j (AUXYPID 0x7FFF0000), bits 32-46 index k (AUXZPID 0x7FFF00000000),
bit 48 CompaSO L2 'tagged' flag (AUXTAGGED), bits 49-58 local density code
(AUXDENS 0x07FE000000000000; density in units of the cosmic mean =
code**2). Indices are < ppd = 6912; bits 15, 31, 47 are unused. The ASDF
block-header checksum is the MD5 of the decoded uint64[N] array, so every
decode is checked exactly.

Subcommands:
  selftest                         synthetic bit-shuffle / blosc / ASDF tests
  inspect PATH                     tree facts + block header of a (partial) file
  validate --path P --n N --md5 H  decode a whole file, check shape/MD5/bit fields
"""
import argparse
import hashlib
import json
import struct
import sys
from compression import zstd

BLOCK_MAGIC = b"\xd3BLK"
ASDF_BLOCK_HEADER = 54  # 4 magic + 2 header_size + 48 header
TYPESIZE = 8            # one uint64 packedpid word
PPD = 6912
M_X = 0x7FFF
M_Y = 0x7FFF << 16
M_Z = 0x7FFF << 32
TAG_BIT = 48
M_DENS = 0x07FE000000000000
DENS_SHIFT = 49
# bits that must be zero: 15, 31, 47 (gaps between the index fields) and 59-63
M_RESERVED = (1 << 15) | (1 << 31) | (1 << 47) | (0x1F << 59)


# --------------------------------------------------------------------------- ASDF

def parse_block_header(buf):
    if len(buf) < ASDF_BLOCK_HEADER or bytes(buf[:4]) != BLOCK_MAGIC:
        raise ValueError("missing ASDF block magic")
    (hsize,) = struct.unpack(">H", buf[4:6])
    if hsize != 48:
        raise ValueError(f"unexpected ASDF block header_size {hsize}")
    flags, comp, alloc, used, dsize = struct.unpack(">I4sQQQ", buf[6:38])
    return {"flags": flags, "compression": comp.decode("latin1"), "allocated_size": alloc,
            "used_size": used, "data_size": dsize, "checksum": bytes(buf[38:54]).hex()}


def parse_header_tree(buf):
    """Line-based parse of the YAML tree (no YAML library)."""
    data = bytes(buf)
    end = data.find(BLOCK_MAGIC)
    if end < 0:
        raise ValueError("buffer does not reach the first ASDF block")
    text = data[:end].decode("utf-8")
    if not text.startswith("#ASDF 1.0.0"):
        raise ValueError("not an ASDF 1.0.0 file")
    out = {"tree_bytes": end, "arrays": {}, "header": {}, "ndarray_tags": text.count("!core/ndarray")}
    section = None
    cur = None
    for line in text.split("\n"):
        if line == "data:":
            section = "data"
            continue
        if line == "header:":
            section = "header"
            continue
        if line and not line.startswith(" "):
            section = None
            continue
        if section == "data":
            if line.startswith("  ") and not line.startswith("   "):
                cur = out["arrays"].setdefault(line.strip().split(":", 1)[0], {})
            elif cur is not None and line.startswith("    "):
                k, _, v = line.strip().partition(":")
                v = v.strip()
                if k == "source":
                    cur["source"] = int(v)
                elif k in ("datatype", "byteorder"):
                    cur[k] = v
                elif k == "shape":
                    cur["shape"] = [int(x) for x in v.strip("[]").split(",")]
        elif section == "header":
            if line.startswith("  ") and not line.startswith("   "):
                k, _, v = line.strip().partition(":")
                out["header"][k] = v.strip()
    return out


def parse_block_index(tail):
    text = bytes(tail).decode("ascii")
    if not text.startswith("#ASDF BLOCK INDEX") or not text.rstrip().endswith("..."):
        raise ValueError("malformed '#ASDF BLOCK INDEX' tail")
    return [int(l.strip()[2:]) for l in text.split("\n") if l.strip().startswith("- ")]


# --------------------------------------------------------------------------- bit shuffle

_MASKS = {}


def _masks(m):
    """Repeated 64-bit masks for m words (cached per row length)."""
    got = _MASKS.get(m)
    if got is None:
        if len(_MASKS) > 8:
            _MASKS.clear()
        got = tuple(int.from_bytes(struct.pack("<Q", p) * m, "little") for p in
                    (0x0000000F0000000F, 0x0003000300030003, 0x0101010101010101))
        _MASKS[m] = got
    return got


def bitunshuffle(src, typesize):
    """Inverse bit shuffle of one block (see module docstring)."""
    nbytes = len(src)
    n = (nbytes // typesize) & ~7
    out = bytearray(nbytes)
    if n:
        m = n // 8  # bytes per bit-row
        m28, m14, m7 = _masks(m)
        spread = bytearray(n)
        for b in range(typesize):
            acc = 0
            for k in range(8):
                r = (b * 8 + k) * m
                spread[0::8] = src[r:r + m]  # row byte a -> low byte of 64-bit word a
                x = int.from_bytes(spread, "little")
                x = (x | (x << 28)) & m28    # within each word: bit i -> bit 8*i
                x = (x | (x << 14)) & m14
                x = (x | (x << 7)) & m7
                acc |= x << k
            out[b:n * typesize:typesize] = acc.to_bytes(n, "little")
    out[n * typesize:] = src[n * typesize:]
    return bytes(out)


def byteunshuffle(src, typesize):
    n = len(src)
    ne = n // typesize
    body = ne * typesize
    out = bytearray(n)
    for j in range(typesize):
        out[j:body:typesize] = src[j * ne:(j + 1) * ne]
    out[body:] = src[body:]
    return bytes(out)


# --------------------------------------------------------------------------- blosc1

def _decode_stream(src, pos, want, codec):
    (csize,) = struct.unpack_from("<i", src, pos)
    pos += 4
    if csize < 0:
        return bytes([(-csize) & 0xFF]) * want, pos
    payload = src[pos:pos + csize]
    if len(payload) != csize:
        raise ValueError("truncated blosc stream")
    pos += csize
    if csize == want:
        return bytes(payload), pos
    if codec != 4:
        raise ValueError(f"unsupported blosc codec {codec}")
    raw = zstd.decompress(payload)
    if len(raw) != want:
        raise ValueError(f"blosc stream decoded to {len(raw)} bytes, want {want}")
    return raw, pos


def bit_shuffled(bsize, typesize):
    """c-blosc 1.x bitshuffle(): size = bsize // typesize elements; shuffled
    iff size is a (non-zero) multiple of 8, else the whole block is memcpy'd.
    Applies to full blocks and to the final partial block of a chunk alike."""
    size = bsize // typesize
    return size > 0 and size % 8 == 0


def decode_blosc_chunk(chunk):
    if len(chunk) < 16:
        raise ValueError("short blosc chunk")
    version, flags, typesize = chunk[0], chunk[2], chunk[3]
    nbytes, blocksize, cbytes = struct.unpack_from("<III", chunk, 4)
    if version not in (1, 2, 3):
        raise ValueError(f"unexpected blosc version {version}")
    if cbytes != len(chunk):
        raise ValueError(f"blosc cbytes {cbytes} != frame length {len(chunk)}")
    if (flags & 0x01) and (flags & 0x04):
        raise ValueError("blosc chunk sets both byte and bit shuffle")
    if flags & 0x02:
        raw = bytes(chunk[16:16 + nbytes])
        if len(raw) != nbytes:
            raise ValueError("truncated memcpy blosc chunk")
        return raw, typesize, 0
    codec = flags >> 5
    if blocksize == 0:
        raise ValueError("zero blosc blocksize")
    nblocks = (nbytes + blocksize - 1) // blocksize
    leftover = nbytes % blocksize
    bstarts = struct.unpack_from(f"<{nblocks}I", chunk, 16)
    out = bytearray()
    unshuffled = 0
    for b in range(nblocks):
        last_partial = (b == nblocks - 1 and leftover != 0)
        bsize = leftover if last_partial else blocksize
        nsplits = 1
        if not (flags & 0x10) and not last_partial and typesize <= 16 and bsize % typesize == 0:
            nsplits = typesize
        ne = bsize // nsplits
        pos = bstarts[b]
        parts = []
        for _ in range(nsplits):
            raw, pos = _decode_stream(chunk, pos, ne, codec)
            parts.append(raw)
        blk = b"".join(parts)
        if (flags & 0x01) and typesize > 1 and bsize >= typesize:
            blk = byteunshuffle(blk, typesize)
        elif flags & 0x04:
            if bit_shuffled(bsize, typesize):
                blk = bitunshuffle(blk, typesize)
            else:
                unshuffled += 1
        out += blk
    if len(out) != nbytes:
        raise ValueError("blosc chunk size mismatch")
    return bytes(out), typesize, unshuffled


def decode_blsc_payload(payload, expect_bytes, typesize=TYPESIZE):
    pos = 0
    out = bytearray()
    nchunks = unshuffled = 0
    n = len(payload)
    while pos < n:
        if pos + 4 > n:
            raise ValueError("truncated blsc frame length")
        (flen,) = struct.unpack_from(">I", payload, pos)
        pos += 4
        chunk = payload[pos:pos + flen]
        if len(chunk) != flen:
            raise ValueError("truncated blsc frame")
        pos += flen
        raw, ts, u = decode_blosc_chunk(chunk)
        if ts != typesize:
            raise ValueError(f"unexpected blosc typesize {ts}, want {typesize}")
        out += raw
        nchunks += 1
        unshuffled += u
    if len(out) != expect_bytes:
        raise ValueError(f"decoded {len(out)} bytes, expected {expect_bytes}")
    return bytes(out), nchunks, unshuffled


def decode_file(buf):
    """Decode a whole LightCone pid ASDF file. Returns (raw uint64[N] bytes, facts)."""
    tree = parse_header_tree(buf)
    arrays = tree["arrays"]
    if set(arrays) != {"packedpid"} or tree["ndarray_tags"] != 1:
        raise ValueError(f"expected exactly one array 'packedpid', got {sorted(arrays)}")
    a = arrays["packedpid"]
    shape = a.get("shape", [])
    if a.get("datatype") != "uint64" or a.get("byteorder") != "little" or a.get("source") != 0 \
            or len(shape) != 1 or shape[0] <= 0:
        raise ValueError(f"unexpected packedpid ndarray declaration {a}")
    n = shape[0]
    t = tree["tree_bytes"]
    hdr = parse_block_header(buf[t:t + ASDF_BLOCK_HEADER])
    if hdr["compression"] != "blsc" or hdr["data_size"] != 8 * n:
        raise ValueError(f"block header {hdr} inconsistent with uint64[{n}]")
    end = t + ASDF_BLOCK_HEADER + hdr["allocated_size"]
    tail = buf[end:]
    if bytes(tail[:4]) == BLOCK_MAGIC:
        raise ValueError("file holds more than one ASDF block")
    if parse_block_index(tail) != [t]:
        raise ValueError("block index does not list exactly the one packedpid block")
    payload = memoryview(buf)[t + ASDF_BLOCK_HEADER:t + ASDF_BLOCK_HEADER + hdr["used_size"]]
    raw, nchunks, unshuffled = decode_blsc_payload(payload, hdr["data_size"])
    md5 = hashlib.md5(raw).hexdigest()
    if md5 != hdr["checksum"]:
        raise ValueError(f"decoded MD5 {md5} != ASDF block checksum {hdr['checksum']}")
    return raw, {"n": n, "tree_bytes": t, "block": hdr, "chunks": nchunks,
                 "unshuffled_blocks": unshuffled, "header": tree["header"]}


# --------------------------------------------------------------------------- bit fields

def field_stats(raw):
    """Stats of the stored uint64 words and their documented bit fields."""
    v = memoryview(raw).cast("Q")
    n = len(v)
    xs = [w & M_X for w in v]
    ys = [(w & M_Y) >> 16 for w in v]
    zs = [(w & M_Z) >> 32 for w in v]
    dens = [(w & M_DENS) >> DENS_SHIFT for w in v]
    reserved = 0
    for w in v:
        reserved |= w & M_RESERVED
    tagged = sum((w >> TAG_BIT) & 1 for w in v)
    dcount = {}
    for d in dens:
        dcount[d] = dcount.get(d, 0) + 1
    words = sorted(v)
    distinct = 1
    top_n = run = 1
    top_val = words[0]
    for i in range(1, n):
        if words[i] == words[i - 1]:
            run += 1
        else:
            distinct += 1
            run = 1
        if run > top_n:
            top_n, top_val = run, words[i]
    ds = sorted(dens)
    return {"min": words[0], "max": words[-1], "distinct_values": distinct,
            "most_common_value": top_val, "most_common_share": round(top_n / n, 6),
            "x_index_min": min(xs), "x_index_max": max(xs),
            "y_index_min": min(ys), "y_index_max": max(ys),
            "z_index_min": min(zs), "z_index_max": max(zs),
            "reserved_bits_or": reserved, "tagged_count": tagged,
            "density_code_min": ds[0], "density_code_max": ds[-1], "density_code_median": ds[n // 2],
            "density_code_distinct": len(dcount),
            "density_code_top_share": round(max(dcount.values()) / n, 6)}


def check_fields(s, n):
    """Raise ValueError on any violation of the documented layout or degeneracy rules."""
    for ax in "xyz":
        if not (0 <= s[f"{ax}_index_min"] <= s[f"{ax}_index_max"] < PPD):
            raise ValueError(f"{ax} lattice index outside 0..{PPD - 1}: {s}")
        if s[f"{ax}_index_max"] - s[f"{ax}_index_min"] < 100:
            raise ValueError(f"{ax} lattice index span < 100: {s}")
    if s["reserved_bits_or"] != 0:
        raise ValueError(f"reserved bits 15/31/47/59-63 set: mask {s['reserved_bits_or']:#018x}")
    if not (0 < s["tagged_count"] < n):
        raise ValueError(f"tagged bit absent or universal: {s['tagged_count']} of {n}")
    if s["density_code_distinct"] < 50 or s["density_code_top_share"] >= 0.6 or s["density_code_max"] == 0:
        raise ValueError(f"degenerate density codes: {s}")
    if s["distinct_values"] < 1000 or s["most_common_share"] >= 0.01 or s["min"] == s["max"]:
        raise ValueError(f"degenerate word stream: {s}")


# --------------------------------------------------------------------------- self-test

def _ref_bitshuffle(blk, ts):
    """Naive per-bit reference of the forward bit shuffle (full block)."""
    n = (len(blk) // ts) & ~7
    m = n // 8
    out = bytearray(len(blk))
    for b in range(ts):
        for k in range(8):
            row = (b * 8 + k) * m
            for j in range(n):
                if (blk[j * ts + b] >> k) & 1:
                    out[row + j // 8] |= 1 << (j % 8)
    out[n * ts:] = blk[n * ts:]
    return bytes(out)


def _ref_bitunshuffle(src, ts):
    n = (len(src) // ts) & ~7
    m = n // 8
    out = bytearray(len(src))
    for b in range(ts):
        for k in range(8):
            row = (b * 8 + k) * m
            for j in range(n):
                if (src[row + j // 8] >> (j % 8)) & 1:
                    out[j * ts + b] |= 1 << k
    out[n * ts:] = src[n * ts:]
    return bytes(out)


def _enc_chunk(data, blocksize, ts=TYPESIZE, split=False, raw_block=None):
    """Encode like c-blosc 1.x with flags zstd|bitshuffle: any block holding a
    multiple of 8 elements (full or final partial) is shuffled, others stored as-is."""
    nbytes = len(data)
    flags = 0x04 | (0 if split else 0x10) | (4 << 5)
    nblocks = (nbytes + blocksize - 1) // blocksize
    leftover = nbytes % blocksize
    bodies = []
    for b in range(nblocks):
        blk = data[b * blocksize:(b + 1) * blocksize]
        last_partial = (b == nblocks - 1 and leftover != 0)
        if bit_shuffled(len(blk), ts):
            blk = _ref_bitshuffle(blk, ts)
        ns = ts if (split and not last_partial and len(blk) % ts == 0) else 1
        ne = len(blk) // ns
        body = b""
        for k in range(ns):
            part = blk[k * ne:(k + 1) * ne]
            c = zstd.compress(part, 3)
            if raw_block == b or len(c) >= len(part):  # c-blosc stores incompressible streams raw
                body += struct.pack("<i", len(part)) + part
            else:
                body += struct.pack("<i", len(c)) + c
        bodies.append(body)
    start = 16 + 4 * nblocks
    bstarts = []
    for body in bodies:
        bstarts.append(start)
        start += len(body)
    hdr = struct.pack("<BBBBIII", 2, 1, flags, ts, nbytes, blocksize, start)
    return hdr + struct.pack(f"<{nblocks}I", *bstarts) + b"".join(bodies)


def _synthetic_pid(rng, n):
    """Plausible packedpid words: lattice indices drifting within a cell, tagged bit, density code."""
    vals = []
    i, j, k = (rng.randrange(PPD) for _ in range(3))
    for c in range(n):
        if c % 211 == 0:
            i, j, k = (rng.randrange(PPD) for _ in range(3))
        x = (i + rng.randint(-20, 20)) % PPD
        y = (j + rng.randint(-20, 20)) % PPD
        z = (k + rng.randint(-20, 20)) % PPD
        d = min(1023, max(0, int(rng.lognormvariate(2.5, 0.9))))
        t = 1 if rng.random() < 0.3 else 0
        vals.append(x | (y << 16) | (z << 32) | (t << TAG_BIT) | (d << DENS_SHIFT))
    return vals


def _make_file(vals, frames):
    n = len(vals)
    data = struct.pack(f"<{n}Q", *vals)
    payload = b"".join(struct.pack(">I", len(f)) + f for f in frames)
    head = (b"#ASDF 1.0.0\n%%YAML 1.1\n--- !core/asdf-1.1.0\ndata:\n  packedpid: !core/ndarray-1.0.0\n"
            b"    source: 0\n    datatype: uint64\n    byteorder: little\n"
            b"    shape: [%d]\nheader:\n  FullStepNumber: 460\n  SimName: X\n...\n" % n)
    blk = BLOCK_MAGIC + struct.pack(">H", 48) + struct.pack(
        ">I4sQQQ", 0, b"blsc", len(payload), len(payload), len(data)) + hashlib.md5(data).digest()
    tail = b"#ASDF BLOCK INDEX\n%%YAML 1.1\n---\n- %d\n...\n" % len(head)
    return head + blk + payload + tail, data


def selftest():
    import random
    rng = random.Random(20261222)
    # 1. fast bit-unshuffle == naive reference, and inverse of naive forward, for
    #    typesize 8 (and 4, 12) at odd lengths (incl. non-multiples of 8 elements and of ts)
    for ts in (4, 8, 12):
        for nbytes in (0, 3, 8, 63, 64, 72, 100, 128, 192, 200, 1000, 1024, 4099, 8192, 12345):
            blk = bytes(rng.getrandbits(8) for _ in range(nbytes))
            assert bitunshuffle(blk, ts) == _ref_bitunshuffle(blk, ts), f"unshuffle != ref ts={ts} {nbytes}"
            assert bitunshuffle(_ref_bitshuffle(blk, ts), ts) == blk, f"round trip ts={ts} {nbytes}"
    # a single set bit lands where the layout says: row byte*8+bit, element j (typesize 8)
    n = 64
    src = bytearray(8 * n)
    src[(6 * 8 + 3) * (n // 8) + 5] = 1 << 2       # byte 6, bit 3, element 42
    got = struct.unpack(f"<{n}Q", bitunshuffle(bytes(src), 8))
    assert got[42] == 1 << (6 * 8 + 3) and sum(got) == got[42], "bit layout wrong"
    # 2. blsc payload: several chunks with every partial-block case for typesize 8
    vals = _synthetic_pid(rng, 5_003)                 # 40,024 bytes
    data = struct.pack(f"<{len(vals)}Q", *vals)
    sizes = [6144, 5120, 1024, 1016, 9880, 5056, 4200]
    cuts = [0]
    for s in sizes:
        cuts.append(cuts[-1] + s)
    cuts.append(len(data))
    p = [data[cuts[i]:cuts[i + 1]] for i in range(len(cuts) - 1)]
    assert all(len(x) % 8 == 0 for x in p) and len(p) == 8
    frames = [_enc_chunk(p[0], 2048),               # 3 full blocks of 256 words: shuffled
              _enc_chunk(p[1], 2048, split=True),   # 2 full (split into 8 streams) + partial 1024 B (128 words, shuffled)
              _enc_chunk(p[2], 1024),               # single block of 128 words: shuffled
              _enc_chunk(p[3], 1016),               # single block of 127 words: NOT shuffled
              _enc_chunk(p[4], 824),                # 11 full blocks of 103 words + partial of 102 words: none shuffled
              _enc_chunk(p[5], 2048, raw_block=0),  # stored full block + partial 960 B (120 words, shuffled)
              _enc_chunk(p[6], 2048),               # 2 full blocks (shuffled) + partial of 13 words (NOT)
              _enc_chunk(p[7], 4096)]               # remainder of the stream
    f, d = _make_file(vals, frames)
    raw, facts = decode_file(f)
    assert raw == d and facts["n"] == len(vals) and facts["chunks"] == 8, "file round trip failed"
    assert facts["unshuffled_blocks"] > 0
    assert _ref_bitshuffle(p[5][2048:], 8) != p[5][2048:]
    assert bitunshuffle(p[3], 8) != p[3]
    # field extraction matches the generator
    s = field_stats(raw)
    v = struct.unpack(f"<{len(vals)}Q", raw)
    assert s["x_index_max"] == max(w & 0x7FFF for w in v) < PPD
    assert s["density_code_max"] == max(w >> 49 & 0x3FF for w in v)
    assert s["tagged_count"] == sum(w >> 48 & 1 for w in v) > 0 and s["reserved_bits_or"] == 0
    check_fields(s, len(vals))
    # the field checks reject a reserved bit, an index >= ppd and a missing tag bit
    for bad_word in (vals[0] | (1 << 47), vals[0] | (1 << 60), (vals[0] & ~M_X) | PPD):
        bv = list(vals)
        bv[7] = bad_word
        try:
            check_fields(field_stats(struct.pack(f"<{len(bv)}Q", *bv)), len(bv))
        except ValueError:
            continue
        raise AssertionError(f"bad word {bad_word:#x} accepted")
    try:
        check_fields(field_stats(struct.pack(f"<{len(vals)}Q", *[w & ~(1 << 48) for w in vals])), len(vals))
        raise AssertionError("untagged stream accepted")
    except ValueError:
        pass
    # 3. corruption, wrong checksum, extra block, wrong dtype and wrong shape are rejected
    for mutate in ("payload", "checksum", "extrablock", "dtype", "shape"):
        bad = bytearray(f)
        if mutate == "payload":
            bad[len(f) - 60] ^= 0xFF
        elif mutate == "checksum":
            bad[facts["tree_bytes"] + 40] ^= 1
        elif mutate == "extrablock":
            i = bytes(bad).rfind(b"#ASDF BLOCK INDEX")
            bad[i:i] = BLOCK_MAGIC + b"\x00" * 50
        elif mutate == "dtype":
            i = bytes(bad).find(b"uint64")
            bad[i:i + 6] = b"uint32"
        else:
            i = bytes(bad).find(b"shape: [")
            bad[i + 8:i + 8] = b"2, "
        try:
            decode_file(bytes(bad))
        except Exception:
            continue
        raise AssertionError(f"{mutate} corruption accepted")
    print("selftest_ok")


# --------------------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("inspect"); p.add_argument("path")
    p = sub.add_parser("validate")
    p.add_argument("--path", required=True)
    p.add_argument("--n", type=int, required=True)
    p.add_argument("--md5", required=True)
    a = ap.parse_args()
    if sys.byteorder != "little":
        raise SystemExit("FATAL: big-endian host not supported")
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "inspect":
        buf = open(a.path, "rb").read()
        t = parse_header_tree(buf)
        keep = {k: t["header"].get(k) for k in ("SimName", "FullStepNumber", "Redshift", "ScaleFactor",
                                                "BoxSizeHMpc", "ppd", "NLightCones", "CoordinateDistanceHMpc",
                                                "ParticleSubsampleA", "ParticleSubsampleB", "OutputType")}
        hdr = parse_block_header(buf[t["tree_bytes"]:t["tree_bytes"] + ASDF_BLOCK_HEADER])
        print(json.dumps({"tree_bytes": t["tree_bytes"], "arrays": t["arrays"],
                          "ndarray_tags": t["ndarray_tags"], "block": hdr, "header": keep}))
    elif a.cmd == "validate":
        raw, facts = decode_file(open(a.path, "rb").read())
        if facts["n"] != a.n or facts["block"]["checksum"] != a.md5.lower():
            raise SystemExit(f"FATAL: n={facts['n']} md5={facts['block']['checksum']} differ from pins")
        s = field_stats(raw)
        try:
            check_fields(s, facts["n"])
        except ValueError as e:
            raise SystemExit(f"FATAL: {e}")
        print(json.dumps({"ok": True, "n": facts["n"], "chunks": facts["chunks"],
                          "unshuffled_blocks": facts["unshuffled_blocks"], "md5": facts["block"]["checksum"],
                          **{k: s[k] for k in ("x_index_min", "x_index_max", "density_code_distinct",
                                               "tagged_count", "distinct_values")}}))


if __name__ == "__main__":
    main()
