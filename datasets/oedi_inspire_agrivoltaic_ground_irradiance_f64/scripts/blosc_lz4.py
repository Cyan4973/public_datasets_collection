"""Pure-stdlib decoder for Blosc1 frames using the LZ4 codec (zarr v2 chunks).

Supports exactly what numcodecs.Blosc(cname="lz4", shuffle=SHUFFLE) writes
with c-blosc 1.x:

* 16-byte header: version, versionlz, flags, typesize, nbytes, blocksize,
  cbytes (little-endian u32 for the last three);
* flags bit 0x01 byte-shuffle, 0x02 memcpyed (raw payload after the header),
  0x04 bit-shuffle (rejected), 0x10 "do not split", bits 5-7 codec format
  (1 = LZ4); anything else is rejected;
* a table of nblocks u32 block start offsets, then per block either
  `typesize` split streams (when splitting applies) or one stream, each a
  u32 compressed size followed by an LZ4 block, or the raw stream bytes when
  the compressed size equals the stream length;
* the final block may be shorter than blocksize.

Every block must consume exactly the bytes up to the next block start (or
cbytes), every stream must decode to exactly its expected length, and the
total must equal nbytes; any violation raises ValueError.
"""

import struct

MAX_SPLITS = 16
MIN_BUFFERSIZE = 128


def lz4_block_decompress(src, dst_len):
    """Decode one raw LZ4 block (no frame) into exactly dst_len bytes."""
    out = bytearray()
    i = 0
    n = len(src)
    while True:
        if i >= n:
            raise ValueError("lz4: truncated token")
        token = src[i]
        i += 1
        lit = token >> 4
        if lit == 15:
            while True:
                if i >= n:
                    raise ValueError("lz4: truncated literal length")
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        if i + lit > n:
            raise ValueError("lz4: literal overrun")
        out += src[i:i + lit]
        i += lit
        if i == n:
            break  # last sequence carries literals only
        if i + 2 > n:
            raise ValueError("lz4: truncated offset")
        off = src[i] | (src[i + 1] << 8)
        i += 2
        if off == 0 or off > len(out):
            raise ValueError("lz4: bad match offset")
        mlen = token & 15
        if mlen == 15:
            while True:
                if i >= n:
                    raise ValueError("lz4: truncated match length")
                b = src[i]
                i += 1
                mlen += b
                if b != 255:
                    break
        mlen += 4
        start = len(out) - off
        if mlen <= off:
            out += out[start:start + mlen]
        else:
            # overlapping copy: repeat the period
            pat = bytes(out[start:])
            reps, rem = divmod(mlen, off)
            out += pat * reps + pat[:rem]
        if len(out) > dst_len:
            raise ValueError("lz4: output overrun")
    if len(out) != dst_len:
        raise ValueError("lz4: decoded %d bytes, expected %d" % (len(out), dst_len))
    return out


def byte_unshuffle(buf, typesize):
    """Inverse of blosc byte-shuffle for one block (tail bytes untouched)."""
    n = len(buf)
    nelem = n // typesize
    body = nelem * typesize
    if typesize <= 1 or nelem == 0:
        return bytes(buf)
    out = bytearray(n)
    for j in range(typesize):
        out[j:body:typesize] = buf[j * nelem:(j + 1) * nelem]
    out[body:] = buf[body:]
    return bytes(out)


def _stream_layout(frame, start, end, nsplits, neblock):
    """Return [(neblock, payload)] if nsplits streams exactly fill start..end."""
    pos = start
    streams = []
    for _ in range(nsplits):
        if pos + 4 > end:
            return None
        (csize,) = struct.unpack_from("<i", frame, pos)
        pos += 4
        if csize <= 0 or csize > neblock or pos + csize > end:
            return None
        streams.append((neblock, frame[pos:pos + csize]))
        pos += csize
    if pos != end:
        return None
    return streams


def parse_header(frame):
    if len(frame) < 16:
        raise ValueError("blosc: frame shorter than header")
    version, versionlz, flags, typesize, nbytes, blocksize, cbytes = struct.unpack_from(
        "<BBBBIII", frame, 0)
    return {
        "version": version, "versionlz": versionlz, "flags": flags,
        "typesize": typesize, "nbytes": nbytes, "blocksize": blocksize,
        "cbytes": cbytes,
    }


def decompress(frame, expected_nbytes=None, expected_typesize=None):
    frame = bytes(frame)
    h = parse_header(frame)
    flags = h["flags"]
    typesize = h["typesize"]
    nbytes = h["nbytes"]
    blocksize = h["blocksize"]
    cbytes = h["cbytes"]
    if h["version"] != 2:
        raise ValueError("blosc: unsupported format version %d" % h["version"])
    if cbytes != len(frame):
        raise ValueError("blosc: header cbytes %d != frame length %d" % (cbytes, len(frame)))
    if expected_nbytes is not None and nbytes != expected_nbytes:
        raise ValueError("blosc: nbytes %d != expected %d" % (nbytes, expected_nbytes))
    if expected_typesize is not None and typesize != expected_typesize:
        raise ValueError("blosc: typesize %d != expected %d" % (typesize, expected_typesize))
    if flags & 0x04:
        raise ValueError("blosc: bit-shuffle not supported")
    if flags & 0x08:
        raise ValueError("blosc: unknown flag 0x08 set")
    if flags & 0x02:
        if cbytes != 16 + nbytes:
            raise ValueError("blosc: memcpyed frame with inconsistent cbytes")
        return frame[16:]
    codec = flags >> 5
    if codec != 1:
        raise ValueError("blosc: codec format %d is not LZ4" % codec)
    if blocksize <= 0 or typesize <= 0:
        raise ValueError("blosc: bad blocksize/typesize")
    shuffle = bool(flags & 0x01)
    dont_split = bool(flags & 0x10)
    nblocks, leftover = divmod(nbytes, blocksize)
    if leftover:
        nblocks += 1
    table_end = 16 + 4 * nblocks
    if table_end > cbytes:
        raise ValueError("blosc: block table overruns frame")
    bstarts = list(struct.unpack_from("<%dI" % nblocks, frame, 16))
    bounds = bstarts + [cbytes]
    if bstarts and bstarts[0] != table_end:
        raise ValueError("blosc: first block does not follow the table")
    out = bytearray()
    for b in range(nblocks):
        bsize = blocksize if (b < nblocks - 1 or not leftover) else leftover
        start, end = bounds[b], bounds[b + 1]
        if not (table_end <= start < end <= cbytes):
            raise ValueError("blosc: bad block bounds %d..%d" % (start, end))
        split = (not dont_split) and typesize <= MAX_SPLITS and (blocksize // typesize) >= MIN_BUFFERSIZE
        # c-blosc versions differ on whether a short final block is split;
        # accept only a stream layout that consumes the block bytes exactly.
        layouts = [typesize, 1] if split else [1]
        streams = None
        for nsplits in layouts:
            if bsize % nsplits:
                continue
            streams = _stream_layout(frame, start, end, nsplits, bsize // nsplits)
            if streams is not None:
                break
        if streams is None:
            raise ValueError("blosc: block %d (%d..%d) matches no stream layout" % (b, start, end))
        parts = []
        for neblock, payload in streams:
            if len(payload) == neblock:
                parts.append(payload)
            else:
                parts.append(bytes(lz4_block_decompress(payload, neblock)))
        block = b"".join(parts)
        if shuffle:
            block = byte_unshuffle(block, typesize)
        out += block
    if len(out) != nbytes:
        raise ValueError("blosc: decoded %d bytes, expected %d" % (len(out), nbytes))
    return bytes(out)
