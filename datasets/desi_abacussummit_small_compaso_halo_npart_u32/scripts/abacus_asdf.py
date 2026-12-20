#!/usr/bin/env python3
"""Pure-stdlib reader for the CompaSO halo_info N column of AbacusSummit ASDF files.

AbacusSummit halo_info_NNN.asdf files are ASDF 1.0.0 files whose ndarray
blocks use the abacusutils 'blsc' compression: the block payload is a
sequence of frames [u32 big-endian frame length][blosc1 chunk]. Each blosc1
chunk has a 16-byte header (version, versionlz, flags, typesize, nbytes,
blocksize, cbytes; little-endian u32s). Unless the memcpy flag (0x02) is set
it is followed by a u32 LE block-start table and per-block streams
[i32 LE csize][codec frame]. Flags: 0x01 byte shuffle, 0x02 memcpy,
0x04 bit shuffle (unsupported here), 0x10 don't split, bits 5-7 codec
(4 = zstd). The ASDF block header checksum is the MD5 of the decoded
(uncompressed) array bytes; this module validates exactly that.

Subcommands:
  selftest                      synthetic blosc/ASDF round-trip tests
  header PATH                   print the parsed tree facts of a header range
  index PATH                    print the '#ASDF BLOCK INDEX' offsets of a tail range
  blockhdr PATH                 print the ASDF block header fields of a block range
  validate-block --path P --n N --md5 HEX
                                decode a block range and check shape and MD5
"""
import argparse
import hashlib
import json
import struct
import sys
from compression import zstd

BLOCK_MAGIC = b"\xd3BLK"
ASDF_BLOCK_HEADER = 54  # 4 magic + 2 header_size + 48 header


# --------------------------------------------------------------------------- ASDF

def parse_block_header(buf):
    """Return dict of the 54-byte ASDF block header at the start of buf."""
    if len(buf) < ASDF_BLOCK_HEADER or buf[:4] != BLOCK_MAGIC:
        raise ValueError("missing ASDF block magic")
    (hsize,) = struct.unpack(">H", buf[4:6])
    if hsize != 48:
        raise ValueError(f"unexpected ASDF block header_size {hsize}")
    flags, comp, alloc, used, dsize = struct.unpack(">I4sQQQ", buf[6:38])
    return {
        "flags": flags,
        "compression": comp.decode("latin1"),
        "allocated_size": alloc,
        "used_size": used,
        "data_size": dsize,
        "checksum": bytes(buf[38:54]).hex(),
    }


def parse_header_tree(buf):
    """Parse the facts needed from the YAML tree (line-based, no YAML lib)."""
    end = buf.find(BLOCK_MAGIC)
    if end < 0:
        raise ValueError("header range does not reach the first block")
    text = bytes(buf[:end]).decode("utf-8")
    if not text.startswith("#ASDF 1.0.0"):
        raise ValueError("not an ASDF 1.0.0 file")
    lines = text.split("\n")
    out = {"tree_bytes": end, "arrays": {}, "header": {}}
    section = None
    cur = None
    for line in lines:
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
                name = line.strip().split(":", 1)[0]
                cur = out["arrays"].setdefault(name, {})
            elif cur is not None and line.startswith("    "):
                k, _, v = line.strip().partition(":")
                v = v.strip()
                if k == "source":
                    cur["source"] = int(v)
                elif k == "datatype":
                    cur["datatype"] = v
                elif k == "byteorder":
                    cur["byteorder"] = v
                elif k == "shape":
                    cur["shape"] = [int(x) for x in v.strip("[]").split(",")]
        elif section == "header":
            if line.startswith("  ") and not line.startswith("   "):
                k, _, v = line.strip().partition(":")
                out["header"][k] = v.strip()
    return out


def parse_block_index(buf):
    data = bytes(buf)
    i = data.rfind(b"#ASDF BLOCK INDEX")
    if i < 0:
        raise ValueError("no #ASDF BLOCK INDEX in tail range")
    text = data[i:].decode("ascii")
    offs = []
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith("- "):
            offs.append(int(line[2:]))
    if not text.rstrip().endswith("..."):
        raise ValueError("block index not terminated")
    return offs


# --------------------------------------------------------------------------- blosc1

def unshuffle(src, typesize):
    """Inverse blosc byte shuffle of one block."""
    n = len(src)
    ne = n // typesize
    body = ne * typesize
    out = bytearray(n)
    for j in range(typesize):
        out[j:body:typesize] = src[j * ne:(j + 1) * ne]
    out[body:] = src[body:]
    return out


def _decode_stream(src, pos, want, codec):
    (csize,) = struct.unpack_from("<i", src, pos)
    pos += 4
    if csize < 0:
        # run-length special (byte value -csize repeated); never produced by
        # zstd-backed abacusutils output but handled for completeness
        return bytes([(-csize) & 0xFF]) * want, pos
    payload = src[pos:pos + csize]
    if len(payload) != csize:
        raise ValueError("truncated blosc stream")
    pos += csize
    if csize == want:
        return bytes(payload), pos  # stored uncompressed
    if codec != 4:
        raise ValueError(f"unsupported blosc codec {codec}")
    raw = zstd.decompress(payload)
    if len(raw) != want:
        raise ValueError(f"blosc stream decoded to {len(raw)} bytes, want {want}")
    return raw, pos


def decode_blosc_chunk(chunk):
    if len(chunk) < 16:
        raise ValueError("short blosc chunk")
    version, versionlz, flags, typesize = chunk[0], chunk[1], chunk[2], chunk[3]
    nbytes, blocksize, cbytes = struct.unpack_from("<III", chunk, 4)
    if version not in (1, 2, 3):
        raise ValueError(f"unexpected blosc version {version}")
    if cbytes != len(chunk):
        raise ValueError(f"blosc cbytes {cbytes} != frame length {len(chunk)}")
    if flags & 0x04:
        raise ValueError("bit-shuffle blosc chunks are not supported")
    if flags & 0x02:  # memcpyed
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
        bsize = blocksize if (b < nblocks - 1 or leftover == 0) else leftover
        pos = bstarts[b]
        leftover_block = (b == nblocks - 1 and leftover != 0)
        nsplits = 1
        if not (flags & 0x10) and not leftover_block and typesize <= 16 and bsize % typesize == 0:
            nsplits = typesize
        neblock = bsize // nsplits
        parts = []
        for _ in range(nsplits):
            raw, pos = _decode_stream(chunk, pos, neblock, codec)
            parts.append(raw)
        blk = b"".join(parts)
        if (flags & 0x01) and typesize > 1 and bsize >= typesize:
            blk = unshuffle(blk, typesize)
        out += blk
    if len(out) != nbytes:
        raise ValueError("blosc chunk size mismatch")
    return bytes(out), typesize


def decode_blsc_payload(payload, expect_bytes):
    """Decode an abacusutils 'blsc' ASDF block payload to raw bytes."""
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


def decode_block_range(buf, n_values):
    """Decode a full ASDF block range (header + payload) holding uint32[n]."""
    hdr = parse_block_header(buf)
    if hdr["compression"] != "blsc":
        raise ValueError(f"compression {hdr['compression']!r} != 'blsc'")
    if hdr["data_size"] != 4 * n_values:
        raise ValueError(f"data_size {hdr['data_size']} != 4*{n_values}")
    if len(buf) != ASDF_BLOCK_HEADER + hdr["allocated_size"]:
        raise ValueError("block range length != 54 + allocated_size")
    payload = memoryview(buf)[ASDF_BLOCK_HEADER:ASDF_BLOCK_HEADER + hdr["used_size"]]
    raw, nchunks = decode_blsc_payload(payload, hdr["data_size"])
    md5 = hashlib.md5(raw).hexdigest()
    if md5 != hdr["checksum"]:
        raise ValueError(f"decoded MD5 {md5} != ASDF block checksum {hdr['checksum']}")
    return raw, hdr, nchunks


# --------------------------------------------------------------------------- self-test

def _enc_stream(data, store_raw=False):
    if store_raw:
        return struct.pack("<i", len(data)) + data
    c = zstd.compress(data, 3)
    return struct.pack("<i", len(c)) + c


def _enc_chunk(data, typesize, blocksize, shuffle=True, split=False, memcpy=False, raw_block=None):
    nbytes = len(data)
    if memcpy:
        flags = 0x02 | (0x01 if shuffle else 0) | (4 << 5)
        hdr = struct.pack("<BBBBIII", 2, 1, flags, typesize, nbytes, blocksize, 16 + nbytes)
        return hdr + data
    flags = (0x01 if shuffle else 0) | (0 if split else 0x10) | (4 << 5)
    nblocks = (nbytes + blocksize - 1) // blocksize
    leftover = nbytes % blocksize
    bodies = []
    for b in range(nblocks):
        blk = data[b * blocksize:(b + 1) * blocksize]
        bsize = len(blk)
        if shuffle and typesize > 1 and bsize >= typesize:
            ne = bsize // typesize
            sh = bytearray(bsize)
            for j in range(typesize):
                sh[j * ne:(j + 1) * ne] = blk[j:ne * typesize:typesize]
            sh[ne * typesize:] = blk[ne * typesize:]
            blk = bytes(sh)
        nsplits = 1
        if split and (b < nblocks - 1 or leftover == 0) and typesize <= 16 and bsize % typesize == 0:
            nsplits = typesize
        ne = bsize // nsplits
        body = b"".join(_enc_stream(blk[k * ne:(k + 1) * ne], store_raw=(raw_block == b))
                        for k in range(nsplits))
        bodies.append(body)
    start = 16 + 4 * nblocks
    bstarts = []
    for body in bodies:
        bstarts.append(start)
        start += len(body)
    total = start
    hdr = struct.pack("<BBBBIII", 2, 1, flags, typesize, nbytes, blocksize, total)
    return hdr + struct.pack(f"<{nblocks}I", *bstarts) + b"".join(bodies)


def selftest():
    import random
    rng = random.Random(20261220)
    vals = [35 + int(rng.paretovariate(1.0)) * rng.randint(1, 3) for _ in range(50_003)]
    vals[17] = 400_000  # above 2^16
    data = struct.pack(f"<{len(vals)}I", *vals)
    # unshuffle inverse check
    sh = bytearray(len(data[:4096]))
    ne = 1024
    for j in range(4):
        sh[j * ne:(j + 1) * ne] = data[j:4096:4]
    assert unshuffle(bytes(sh), 4) == data[:4096]
    # payload of several frames: plain, split, memcpy, raw-stored block, short tail
    frames = []
    pieces = [data[:65536], data[65536:131072], data[131072:150000], data[150000:]]
    frames.append(_enc_chunk(pieces[0], 4, 24576))                    # 3 blocks, short last
    frames.append(_enc_chunk(pieces[1], 4, 16384, split=True))        # split streams
    frames.append(_enc_chunk(pieces[2], 4, 8192, memcpy=True))        # memcpy flag
    frames.append(_enc_chunk(pieces[3], 4, 12288, raw_block=1))       # stored block + short tail
    payload = b"".join(struct.pack(">I", len(f)) + f for f in frames)
    raw, nch = decode_blsc_payload(payload, len(data))
    assert raw == data and nch == 4, "blsc payload round trip failed"
    # full ASDF block range
    md5 = hashlib.md5(data).digest()
    blk = BLOCK_MAGIC + struct.pack(">H", 48) + struct.pack(">I4sQQQ", 0, b"blsc", len(payload),
                                                            len(payload), len(data)) + md5 + payload
    raw2, hdr, _ = decode_block_range(blk, len(vals))
    assert raw2 == data and hdr["used_size"] == len(payload)
    # corruption must be rejected
    bad = bytearray(blk)
    bad[-1] ^= 0xFF
    try:
        decode_block_range(bytes(bad), len(vals))
        raise AssertionError("corrupted block accepted")
    except AssertionError:
        raise
    except Exception:
        pass
    bad = bytearray(blk)
    bad[38] ^= 0x01  # checksum byte
    try:
        decode_block_range(bytes(bad), len(vals))
        raise AssertionError("bad checksum accepted")
    except ValueError:
        pass
    # header / index parsing
    head = (b"#ASDF 1.0.0\n%YAML 1.1\n--- !core/asdf-1.1.0\ndata:\n  N: !core/ndarray-1.0.0\n"
            b"    source: 7\n    datatype: uint32\n    byteorder: little\n    shape: [50003]\n"
            b"header:\n  MinL1HaloNP: 35\n  Redshift: 0.5\n...\n") + BLOCK_MAGIC
    t = parse_header_tree(head)
    assert t["arrays"]["N"] == {"source": 7, "datatype": "uint32", "byteorder": "little", "shape": [50003]}
    assert t["header"]["MinL1HaloNP"] == "35"
    idx = parse_block_index(b"xx#ASDF BLOCK INDEX\n%YAML 1.1\n---\n- 10\n- 20\n...\n")
    assert idx == [10, 20]
    print("selftest_ok")


# --------------------------------------------------------------------------- CLI

def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("header"); p.add_argument("path")
    p = sub.add_parser("index"); p.add_argument("path")
    p = sub.add_parser("blockhdr"); p.add_argument("path")
    p = sub.add_parser("validate-block")
    p.add_argument("--path", required=True)
    p.add_argument("--n", type=int, required=True)
    p.add_argument("--md5", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "header":
        t = parse_header_tree(open(a.path, "rb").read())
        keep = {k: t["header"].get(k) for k in ("SimName", "Redshift", "MinL1HaloNP",
                                                "ParticleMassHMsun", "BoxSizeHMpc", "ppd")}
        print(json.dumps({"tree_bytes": t["tree_bytes"], "N": t["arrays"].get("N"),
                          "n_arrays": len(t["arrays"]), "header": keep}))
    elif a.cmd == "index":
        print(json.dumps(parse_block_index(open(a.path, "rb").read())))
    elif a.cmd == "blockhdr":
        print(json.dumps(parse_block_header(open(a.path, "rb").read(ASDF_BLOCK_HEADER))))
    elif a.cmd == "validate-block":
        buf = open(a.path, "rb").read()
        raw, hdr, nchunks = decode_block_range(buf, a.n)
        if hdr["checksum"] != a.md5.lower():
            raise SystemExit(f"FATAL: block checksum {hdr['checksum']} != pinned {a.md5}")
        mv = memoryview(raw).cast("I")
        if sys.byteorder != "little":
            raise SystemExit("FATAL: big-endian host not supported")
        mn, mx = min(mv), max(mv)
        if mn < 35:
            raise SystemExit(f"FATAL: N minimum {mn} < MinL1HaloNP 35")
        print(json.dumps({"ok": True, "n": len(mv), "chunks": nchunks, "min": mn, "max": mx,
                          "md5": hdr["checksum"]}))


if __name__ == "__main__":
    main()
