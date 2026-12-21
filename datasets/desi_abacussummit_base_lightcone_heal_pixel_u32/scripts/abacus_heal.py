#!/usr/bin/env python3
"""Pure-stdlib reader for AbacusSummit light-cone HEALPix files (LightCone*_heal_Step*.asdf).

Each file is ASDF 1.0.0 with one ndarray, data.heal (uint32, little-endian,
shape [n]), stored in a single ASDF block (54-byte header, magic \\xd3BLK)
with abacusutils 'blsc' compression, followed by a '#ASDF BLOCK INDEX' tail.
The block payload is a sequence of frames [u32 big-endian length][blosc1
chunk]. A blosc1 chunk has a 16-byte header (version, versionlz, flags,
typesize, nbytes, blocksize, cbytes as LE u32) and, unless the memcpy flag
(0x02) is set, a u32 LE block-start table followed by per-block streams
[i32 LE csize][zstd frame] (raw copy when csize equals the stream size).
Flags: 0x01 byte shuffle, 0x02 memcpy, 0x04 bit shuffle, 0x10 don't split,
bits 5-7 codec (4 = zstd). The heal files use flags 0x94 (zstd, don't split,
bit shuffle), typesize 4, blocksize 3 MiB.

Bit shuffle (bitshuffle library layout as used by c-blosc): a block of
n elements of 4 bytes, n floored to a multiple of 8, is stored as 32 bit-rows
of n/8 bytes; row index = byte*8 + bit, and bit j of a row (byte j//8, bit
j%8, LSB first) is that bit of element j. Bytes beyond the floored 4*n are
stored as-is. As produced by c-blosc 1.x for these files, a block (full or
the final partial block of a chunk) is bit-shuffled exactly when its byte
size is a multiple of 8*typesize, i.e. it holds a multiple of 8 elements;
otherwise bitshuffle() memcpys the whole block. Seen in the data: ph004
Step0440 has a 701,081-element single-block chunk stored unshuffled, and
ph011 Step0440 has a 41,624-element final partial block that IS shuffled.
The ASDF block-header checksum is the MD5
of the decoded uint32 bytes, so every decode is checked exactly.

Subcommands:
  selftest                         synthetic bit-shuffle / blosc / ASDF tests
  inspect PATH                     tree facts + block header of a (partial) file
  validate --path P --n N --md5 H  decode a whole file, check shape/MD5/range
"""
import argparse
import hashlib
import json
import struct
import sys
from compression import zstd

BLOCK_MAGIC = b"\xd3BLK"
ASDF_BLOCK_HEADER = 54  # 4 magic + 2 header_size + 48 header
NSIDE = 16384
NPIX = 12 * NSIDE * NSIDE  # 3,221,225,472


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
    out = {"tree_bytes": end, "arrays": {}, "header": {}}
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


def _bit_shuffled(bsize, typesize):
    """c-blosc 1.x rule (bitshuffle(): 'if blocksize % (8*typesize) > 0 then
    memcpy'): any block, full or the final partial one, is bit-shuffled iff
    it holds a whole multiple of 8 elements. ph004 Step0440 (701,081-element
    block, unshuffled) and ph011 Step0440 (41,624-element partial block,
    shuffled) both depend on this."""
    return bsize >= typesize and bsize % (8 * typesize) == 0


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
        return raw, typesize
    codec = flags >> 5
    if blocksize == 0:
        raise ValueError("zero blosc blocksize")
    nblocks = (nbytes + blocksize - 1) // blocksize
    leftover = nbytes % blocksize
    bstarts = struct.unpack_from(f"<{nblocks}I", chunk, 16)
    out = bytearray()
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
        elif (flags & 0x04) and _bit_shuffled(bsize, typesize):
            blk = bitunshuffle(blk, typesize)
        out += blk
    if len(out) != nbytes:
        raise ValueError("blosc chunk size mismatch")
    return bytes(out), typesize


def decode_blsc_payload(payload, expect_bytes):
    pos = 0
    out = bytearray()
    nchunks = 0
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
        raw, typesize = decode_blosc_chunk(chunk)
        if typesize != 4:
            raise ValueError(f"unexpected blosc typesize {typesize}")
        out += raw
        nchunks += 1
    if len(out) != expect_bytes:
        raise ValueError(f"decoded {len(out)} bytes, expected {expect_bytes}")
    return bytes(out), nchunks


def decode_file(buf):
    """Decode a whole LightCone heal ASDF file. Returns (raw_bytes, facts)."""
    tree = parse_header_tree(buf)
    arrays = tree["arrays"]
    if set(arrays) != {"heal"}:
        raise ValueError(f"expected exactly one array 'heal', got {sorted(arrays)}")
    a = arrays["heal"]
    if a.get("datatype") != "uint32" or a.get("byteorder") != "little" or a.get("source") != 0 \
            or len(a.get("shape", [])) != 1:
        raise ValueError(f"unexpected heal ndarray declaration {a}")
    n = a["shape"][0]
    t = tree["tree_bytes"]
    hdr = parse_block_header(buf[t:t + ASDF_BLOCK_HEADER])
    if hdr["compression"] != "blsc" or hdr["data_size"] != 4 * n:
        raise ValueError(f"block header {hdr} inconsistent with uint32[{n}]")
    end = t + ASDF_BLOCK_HEADER + hdr["allocated_size"]
    tail = buf[end:]
    if bytes(tail[:4]) == BLOCK_MAGIC:
        raise ValueError("file holds more than one ASDF block")
    if parse_block_index(tail) != [t]:
        raise ValueError("block index does not list exactly the one heal block")
    payload = memoryview(buf)[t + ASDF_BLOCK_HEADER:t + ASDF_BLOCK_HEADER + hdr["used_size"]]
    raw, nchunks = decode_blsc_payload(payload, hdr["data_size"])
    md5 = hashlib.md5(raw).hexdigest()
    if md5 != hdr["checksum"]:
        raise ValueError(f"decoded MD5 {md5} != ASDF block checksum {hdr['checksum']}")
    return raw, {"n": n, "tree_bytes": t, "block": hdr, "chunks": nchunks, "header": tree["header"]}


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


def _enc_chunk(data, blocksize, split=False, raw_block=None):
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
        if len(blk) % 32 == 0:
            blk = _ref_bitshuffle(blk, 4)
        ns = 4 if (split and not last_partial and len(blk) % 4 == 0) else 1
        ne = len(blk) // ns
        body = b""
        for k in range(ns):
            part = blk[k * ne:(k + 1) * ne]
            if raw_block == b:
                body += struct.pack("<i", len(part)) + part
            else:
                c = zstd.compress(part, 3)
                body += struct.pack("<i", len(c)) + c
        bodies.append(body)
    start = 16 + 4 * nblocks
    bstarts = []
    for body in bodies:
        bstarts.append(start)
        start += len(body)
    hdr = struct.pack("<BBBBIII", 2, 1, flags, 4, nbytes, blocksize, start)
    return hdr + struct.pack(f"<{nblocks}I", *bstarts) + b"".join(bodies)


def _synthetic_heal(rng, n):
    vals = []
    v = rng.randint(0, 1000)
    for i in range(n):
        if i % 997 == 0:
            v = rng.randint(0, 60_000_000)  # slab boundary: descent / jump
        r = rng.random()
        v += 0 if r < 0.75 else (1 if r < 0.9 else rng.randint(2, 4000))
        vals.append(min(v, NPIX - 1))
    return vals


def _make_file(vals, frames):
    data = struct.pack(f"<{len(vals)}I", *vals)
    payload = b"".join(struct.pack(">I", len(f)) + f for f in frames)
    head = (b"#ASDF 1.0.0\n%%YAML 1.1\n--- !core/asdf-1.1.0\ndata:\n  heal: !core/ndarray-1.0.0\n"
            b"    source: 0\n    datatype: uint32\n    byteorder: little\n"
            b"    shape: [%d]\nheader:\n  FullStepNumber: 440\n  SimName: X\n...\n" % len(vals))
    blk = BLOCK_MAGIC + struct.pack(">H", 48) + struct.pack(
        ">I4sQQQ", 0, b"blsc", len(payload), len(payload), len(data)) + hashlib.md5(data).digest()
    tail = b"#ASDF BLOCK INDEX\n%%YAML 1.1\n---\n- %d\n...\n" % len(head)
    return head + blk + payload + tail, data


def selftest():
    import random
    rng = random.Random(20261221)
    # 1. fast bit-unshuffle == naive reference, and inverse of naive forward, at odd lengths
    for nbytes in (0, 3, 4, 31, 32, 36, 64, 100, 127, 128, 1000, 4099, 8192, 12345):
        blk = bytes(rng.getrandbits(8) for _ in range(nbytes))
        assert bitunshuffle(blk, 4) == _ref_bitunshuffle(blk, 4), f"unshuffle != ref at {nbytes}"
        assert bitunshuffle(_ref_bitshuffle(blk, 4), 4) == blk, f"round trip failed at {nbytes}"
    # a single set bit lands where the layout says: row byte*8+bit, element j
    n = 64
    src = bytearray(4 * n)
    src[(2 * 8 + 5) * (n // 8) + 3] = 1 << 6       # byte 2, bit 5, element 3*8+6
    got = struct.unpack(f"<{n}I", bitunshuffle(bytes(src), 4))
    assert got[30] == 1 << (2 * 8 + 5) and sum(got) == got[30], "bit layout wrong"
    # 2. blsc payload: several chunks, partial last block unshuffled, split + raw blocks,
    #    single-block chunk smaller than the nominal blocksize (shuffled, no leftover)
    vals = _synthetic_heal(rng, 20_011)
    data = struct.pack(f"<{len(vals)}I", *vals)
    p = [data[:32768], data[32768:50000], data[50000:50384], data[50384:50788],
         data[50788:59000], data[59000:68216], data[68216:]]
    frames = [_enc_chunk(p[0], 8192),                 # 4 full blocks
              _enc_chunk(p[1], 8192, split=True),     # 2 full (split) + partial
              _enc_chunk(p[2], 384),                  # single full block, 96 elems: shuffled
              _enc_chunk(p[3], 404),                  # single full block, 101 elems: NOT shuffled
              _enc_chunk(p[4], 4100),                 # full blocks of 1025 elems: NOT shuffled
              _enc_chunk(p[5], 8192),                 # full + partial of 256 elems: BOTH shuffled
              _enc_chunk(p[6], 4096, raw_block=2)]    # stored block + partial of 141 elems
    f, d = _make_file(vals, frames)
    raw, facts = decode_file(f)
    assert raw == d and facts["n"] == len(vals) and facts["chunks"] == 7, "file round trip failed"
    # the partial 256-element block really is shuffled in the synthetic chunk
    assert _ref_bitshuffle(p[5][8192:], 4) != p[5][8192:]
    # a shuffled non-multiple-of-8 block (wrong rule) must NOT decode to the data
    assert bitunshuffle(_ref_bitshuffle(p[3], 4), 4) == p[3] and _ref_bitshuffle(p[3], 4) != p[3]
    # 3. corruption, wrong checksum, extra block and wrong dtype are rejected
    for mutate in ("payload", "checksum", "extrablock", "dtype"):
        bad = bytearray(f)
        if mutate == "payload":
            bad[len(f) - 60] ^= 0xFF
        elif mutate == "checksum":
            bad[facts["tree_bytes"] + 40] ^= 1
        elif mutate == "extrablock":
            i = bytes(bad).rfind(b"#ASDF BLOCK INDEX")
            bad[i:i] = BLOCK_MAGIC + b"\x00" * 50
        else:
            i = bytes(bad).find(b"uint32")
            bad[i:i + 6] = b"uint16"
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
                                                "BoxSizeHMpc", "ppd", "NLightCones", "ZD_Seed")}
        hdr = parse_block_header(buf[t["tree_bytes"]:t["tree_bytes"] + ASDF_BLOCK_HEADER])
        print(json.dumps({"tree_bytes": t["tree_bytes"], "arrays": t["arrays"], "block": hdr,
                          "header": keep}))
    elif a.cmd == "validate":
        raw, facts = decode_file(open(a.path, "rb").read())
        if facts["n"] != a.n or facts["block"]["checksum"] != a.md5.lower():
            raise SystemExit(f"FATAL: n={facts['n']} md5={facts['block']['checksum']} differ from pins")
        v = memoryview(raw).cast("I")
        mn, mx = min(v), max(v)
        if mx >= NPIX:
            raise SystemExit(f"FATAL: pixel {mx} >= 12*16384^2")
        print(json.dumps({"ok": True, "n": len(v), "chunks": facts["chunks"], "min": mn, "max": mx,
                          "md5": facts["block"]["checksum"]}))


if __name__ == "__main__":
    main()
