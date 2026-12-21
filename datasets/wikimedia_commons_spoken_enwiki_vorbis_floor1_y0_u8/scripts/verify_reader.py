"""Independent second reader used by verify.sh.

Written separately from vorbis_floor1.py on purpose: Ogg framing is resolved in
two passes (page table first, then packet extents from the lacing values),
the setup header is walked with a big-integer LSB-first cursor, and the floor
lookup is table-driven per mode. It shares no code with the build reader.
Ogg CRCs are not re-checked here (the build reader checks them and download.sh
checks the pinned SHA-1); structural framing is.
"""

import struct

RANGES = {1: 256, 2: 128, 3: 86, 4: 64}


class ReaderError(Exception):
    pass


def bitlen(x):
    return x.bit_length() if x > 0 else 0


class Cursor:
    def __init__(self, blob):
        self.v = int.from_bytes(blob, "little")
        self.limit = len(blob) * 8
        self.pos = 0

    def take(self, n):
        if self.pos + n > self.limit:
            raise ReaderError("setup header exhausted")
        val = (self.v >> self.pos) & ((1 << n) - 1)
        self.pos += n
        return val


def page_table(data):
    pages = []
    off = 0
    size = len(data)
    while off < size:
        if data[off:off + 4] != b"OggS" or off + 27 > size:
            raise ReaderError(f"no Ogg page at {off}")
        htype = data[off + 5]
        serial, seq = struct.unpack_from("<II", data, off + 14)
        nseg = data[off + 26]
        lacing = list(data[off + 27:off + 27 + nseg])
        if len(lacing) != nseg:
            raise ReaderError("short lacing table")
        body = off + 27 + nseg
        off = body + sum(lacing)
        if off > size:
            raise ReaderError("page body past end of file")
        pages.append((htype, serial, seq, body, lacing))
    if not pages:
        raise ReaderError("empty file")
    if len({p[1] for p in pages}) != 1:
        raise ReaderError("multiple logical streams")
    if [p[2] for p in pages] != list(range(len(pages))):
        raise ReaderError("page sequence not contiguous")
    if not pages[0][0] & 2 or any(p[0] & 2 for p in pages[1:]):
        raise ReaderError("BOS flag placement")
    if not pages[-1][0] & 4 or any(p[0] & 4 for p in pages[:-1]):
        raise ReaderError("EOS flag placement")
    return pages


def packet_extents(pages):
    """List of packets, each a list of (start, length) spans in the file."""
    packets = []
    spans = []
    for htype, _s, _q, body, lacing in pages:
        if bool(htype & 1) != bool(spans):
            raise ReaderError("continuation flag mismatch")
        cur = body
        run_start = body
        for lv in lacing:
            cur += lv
            if lv != 255:
                spans.append((run_start, cur - run_start))
                packets.append(spans)
                spans = []
                run_start = cur
        if run_start != cur:
            spans.append((run_start, cur - run_start))
    if spans:
        raise ReaderError("unterminated final packet")
    return packets


def gather(data, spans, limit=None):
    out = b"".join(data[s:s + n] for s, n in spans)
    return out if limit is None else out[:limit]


def walk_setup(blob, channels):
    c = Cursor(blob)
    books = c.take(8) + 1
    for _ in range(books):
        if c.take(24) != 0x564342:
            raise ReaderError("bad codebook sync")
        dims = c.take(16)
        entries = c.take(24)
        if c.take(1):
            c.take(5)
            done = 0
            while done < entries:
                done += c.take(bitlen(entries - done))
            if done != entries:
                raise ReaderError("ordered lengths overrun")
        elif c.take(1):
            for _ in range(entries):
                if c.take(1):
                    c.take(5)
        else:
            c.take(5 * entries)
        kind = c.take(4)
        if kind == 1 or kind == 2:
            c.take(64)
            width = c.take(4) + 1
            c.take(1)
            if kind == 1:
                if dims == 0:
                    raise ReaderError("zero-dim lookup1 book")
                k = 0
                while (k + 1) ** dims <= entries:
                    k += 1
                count = k
            else:
                count = entries * dims
            c.take(width * count)
        elif kind:
            raise ReaderError("bad lookup type")
    for _ in range(c.take(6) + 1):
        if c.take(16):
            raise ReaderError("time placeholder nonzero")
    floor_mult = []
    for _ in range(c.take(6) + 1):
        kind = c.take(16)
        if kind == 0:
            c.take(8 + 16 + 16 + 6 + 8)
            c.take(8 * (c.take(4) + 1))
            floor_mult.append(None)
        elif kind == 1:
            nparts = c.take(5)
            classes = [c.take(4) for _ in range(nparts)]
            dims_of = []
            for _ in range((max(classes) + 1) if classes else 0):
                dims_of.append(c.take(3) + 1)
                sub = c.take(2)
                if sub:
                    c.take(8)
                c.take(8 * (1 << sub))
            mult = c.take(2) + 1
            rb = c.take(4)
            c.take(rb * sum(dims_of[k] for k in classes))
            floor_mult.append(mult)
        else:
            raise ReaderError("bad floor type")
    for _ in range(c.take(6) + 1):
        if c.take(16) > 2:
            raise ReaderError("bad residue type")
        c.take(72)
        n = c.take(6) + 1
        c.take(8)
        masks = []
        for _ in range(n):
            low = c.take(3)
            masks.append(low | ((c.take(5) << 3) if c.take(1) else 0))
        c.take(8 * sum(bin(m).count("1") for m in masks))
    mappings = []
    cw = bitlen(channels - 1)
    for _ in range(c.take(6) + 1):
        if c.take(16):
            raise ReaderError("bad mapping type")
        nsub = (c.take(4) + 1) if c.take(1) else 1
        if c.take(1):
            c.take(2 * cw * (c.take(8) + 1))
        if c.take(2):
            raise ReaderError("mapping reserved bits")
        mux0 = 0
        if nsub > 1:
            muxes = [c.take(4) for _ in range(channels)]
            mux0 = muxes[0]
        sub_floor = []
        for _ in range(nsub):
            c.take(8)
            sub_floor.append(c.take(8))
            c.take(8)
        mappings.append(sub_floor[mux0])
    table = []
    for _ in range(c.take(6) + 1):
        long_block = c.take(1)
        if c.take(32):
            raise ReaderError("mode window/transform")
        table.append((long_block, floor_mult[mappings[c.take(8)]]))
    if c.take(1) != 1:
        raise ReaderError("setup framing bit")
    if len(blob) - (c.pos + 7) // 8:
        raise ReaderError("setup trailing bytes")
    return table


def read_file(data):
    """Return (channels, rate, vendor, bytes of Y0 codes or 255)."""
    packets = packet_extents(page_table(data))
    if len(packets) < 4:
        raise ReaderError("fewer than four packets")
    ident = gather(data, packets[0])
    if ident[:7] != b"\x01vorbis":
        raise ReaderError("not a Vorbis identification header")
    channels = ident[11]
    rate = struct.unpack("<I", ident[12:16])[0]
    comment = gather(data, packets[1])
    if comment[:7] != b"\x03vorbis":
        raise ReaderError("not a Vorbis comment header")
    vlen = struct.unpack("<I", comment[7:11])[0]
    vendor = comment[11:11 + vlen].decode("utf-8", "replace")
    setup = gather(data, packets[2])
    if setup[:7] != b"\x05vorbis":
        raise ReaderError("not a Vorbis setup header")
    table = walk_setup(setup[7:], channels)
    if any(m is None for _, m in table):
        raise ReaderError("channel 0 floor0 in some mode")
    mode_bits = bitlen(len(table) - 1)
    out = bytearray()
    for spans in packets[3:]:
        length = sum(n for _, n in spans)
        head = gather(data, spans, 4)
        cur = Cursor(head)
        cur.limit = min(cur.limit, length * 8)
        if cur.take(1):
            raise ReaderError("header-type packet in audio section")
        long_block, mult = table[cur.take(mode_bits)]
        if long_block:
            cur.take(2)
        if cur.take(1):
            out.append(cur.take(bitlen(RANGES[mult] - 1)))
        else:
            out.append(255)
    return channels, rate, vendor, bytes(out)
