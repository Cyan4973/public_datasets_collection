"""Primary Ogg Vorbis reader: channel-0 floor1 Y[0] per audio packet.

Pure standard library. Implements exactly the parts of the Vorbis I
specification (https://xiph.org/vorbis/doc/Vorbis_I_spec.html) needed to reach
the first floor1 amplitude post of every audio packet:

* Ogg page framing (RFC 3533): capture pattern, version, CRC-32 (poly
  0x04C11DB7, init 0, no reflection), one logical stream, contiguous page
  sequence numbers, BOS/EOS/continuation flags, packets spanning pages.
* Identification / comment / setup headers (spec 4.2). The setup header is
  walked structurally, codebooks (5.2.1/3.2.1), time-domain placeholders,
  floors 0/1 (6.2.1/7.2.2), residues 0/1/2 (8.6.1), mappings (4.2.4.5) and
  modes (4.2.4.6), and must end on the framing bit with no extra bytes.
* Audio packet header (4.3.1): packet type bit, mode number
  (ilog(modes-1) bits), long-block previous/next window flags, then the
  channel-0 floor (mapping mux[0] -> submap floor). Floor1 packet decode
  (7.2.3): nonzero bit, then Y[0] as ilog(range-1) raw bits.

Any deviation raises VorbisError; nothing is skipped silently.
"""

import struct
import zlib

SENTINEL_UNUSED = 255
FLOOR1_RANGE = (256, 128, 86, 64)


class VorbisError(Exception):
    pass


def ilog(x):
    n = 0
    while x > 0:
        n += 1
        x >>= 1
    return n


def lookup1_values(entries, dims):
    if dims <= 0:
        raise VorbisError("codebook with zero dimensions uses a lookup table")
    r = int(round(entries ** (1.0 / dims)))
    while r > 0 and r ** dims > entries:
        r -= 1
    while (r + 1) ** dims <= entries:
        r += 1
    return r


# ---------------------------------------------------------------- Ogg CRC
_REV = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def _reflect32(x):
    return int(f"{x:032b}"[::-1], 2)


def ogg_crc(page_with_zero_crc):
    """Ogg CRC-32 (MSB-first, poly 0x04C11DB7, init 0, no final xor).

    Computed via zlib's reflected CRC on bit-reversed bytes: with init 0 and no
    xorout the non-reflected CRC equals the 32-bit reflection of the reflected
    CRC of the bit-reversed message.
    """
    raw = zlib.crc32(page_with_zero_crc.translate(_REV), 0xFFFFFFFF) ^ 0xFFFFFFFF
    return _reflect32(raw)


# ---------------------------------------------------------------- Ogg pages
def iter_packets(data, allow_truncated=False):
    """Yield (packet_bytes_or_head, packet_length, page_index).

    For the first three packets the whole packet is yielded; afterwards only the
    first 8 bytes ("head") are kept, which is all the floor read needs.
    With allow_truncated=True a cut-off final page ends iteration quietly
    (used only for range-prefix probes, never for builds).
    """
    n = len(data)
    pos = 0
    serial = None
    expect_seq = 0
    parts = []
    plen = 0
    pending = False
    npk = 0
    page_idx = 0
    saw_eos = False
    while pos < n:
        if saw_eos:
            raise VorbisError(f"data after EOS page at byte {pos}")
        if pos + 27 > n:
            if allow_truncated:
                return
            raise VorbisError(f"truncated page header at byte {pos}")
        if data[pos:pos + 4] != b"OggS":
            raise VorbisError(f"lost Ogg capture pattern at byte {pos}")
        version = data[pos + 4]
        flags = data[pos + 5]
        if version != 0 or flags & ~0x07:
            raise VorbisError(f"bad Ogg page version/flags at byte {pos}")
        sn, seq, crc = struct.unpack_from("<III", data, pos + 14)
        nseg = data[pos + 26]
        hdr_end = pos + 27 + nseg
        if hdr_end > n:
            if allow_truncated:
                return
            raise VorbisError(f"truncated lacing table at byte {pos}")
        lacing = data[pos + 27:hdr_end]
        body_len = sum(lacing)
        end = hdr_end + body_len
        if end > n:
            if allow_truncated:
                return
            raise VorbisError(f"truncated page body at byte {pos}")
        page = bytearray(data[pos:end])
        page[22:26] = b"\x00\x00\x00\x00"
        if ogg_crc(bytes(page)) != crc:
            raise VorbisError(f"Ogg CRC mismatch on page {page_idx} at byte {pos}")
        if serial is None:
            if not flags & 0x02:
                raise VorbisError("first page lacks BOS flag")
            serial = sn
        else:
            if sn != serial:
                raise VorbisError(f"second logical stream (serial {sn:#x}) at byte {pos}")
            if flags & 0x02:
                raise VorbisError(f"unexpected BOS flag at byte {pos}")
        if seq != expect_seq:
            raise VorbisError(f"page sequence gap: got {seq}, expected {expect_seq}")
        expect_seq += 1
        cont = bool(flags & 0x01)
        if cont != pending:
            raise VorbisError(f"continuation flag {cont} disagrees with packet state {pending} at page {page_idx}")
        q = hdr_end
        seg_start = q
        for lv in lacing:
            q += lv
            if lv < 255:
                if npk < 3:
                    parts.append(data[seg_start:q])
                    yield b"".join(parts), plen + (q - seg_start), page_idx
                else:
                    if plen < 8:
                        parts.append(data[seg_start:min(q, seg_start + 8)])
                    yield b"".join(parts)[:8], plen + (q - seg_start), page_idx
                npk += 1
                parts = []
                plen = 0
                seg_start = q
                pending = False
            else:
                pending = True
        if pending:
            if npk < 3:
                parts.append(data[seg_start:q])
            elif plen < 8:
                parts.append(data[seg_start:min(q, seg_start + 8)])
            plen += q - seg_start
        if flags & 0x04:
            saw_eos = True
        pos = end
        page_idx += 1
    if pending:
        raise VorbisError("stream ends inside a packet")
    if not allow_truncated and not saw_eos:
        raise VorbisError("stream has no EOS page")


# ---------------------------------------------------------------- bit reader
class BitReader:
    __slots__ = ("b", "p", "nbits")

    def __init__(self, b):
        self.b = b
        self.p = 0
        self.nbits = len(b) * 8

    def read(self, n):
        if n == 0:
            return 0
        if self.p + n > self.nbits:
            raise VorbisError("end of packet inside header field")
        v = 0
        got = 0
        p = self.p
        b = self.b
        while got < n:
            byte = b[p >> 3]
            off = p & 7
            take = min(8 - off, n - got)
            v |= ((byte >> off) & ((1 << take) - 1)) << got
            got += take
            p += take
        self.p = p
        return v


# ---------------------------------------------------------------- headers
def parse_ident(pk):
    if len(pk) < 30 or pk[0] != 1 or pk[1:7] != b"vorbis":
        raise VorbisError("first packet is not a Vorbis identification header")
    version, channels, rate, bmax, bnom, bmin, bs = struct.unpack_from("<IBIiiiB", pk, 7)
    if version != 0:
        raise VorbisError(f"vorbis_version {version}")
    if channels == 0 or rate == 0:
        raise VorbisError("zero channels or rate")
    if not pk[29] & 1:
        raise VorbisError("identification framing bit unset")
    return {
        "channels": channels, "rate": rate, "bitrate_max": bmax, "bitrate_nominal": bnom,
        "bitrate_min": bmin, "blocksize_0": 1 << (bs & 15), "blocksize_1": 1 << (bs >> 4),
    }


def parse_comment(pk):
    if len(pk) < 11 or pk[0] != 3 or pk[1:7] != b"vorbis":
        raise VorbisError("second packet is not a Vorbis comment header")
    (vlen,) = struct.unpack_from("<I", pk, 7)
    if 11 + vlen > len(pk):
        raise VorbisError("comment vendor string overruns packet")
    return pk[11:11 + vlen].decode("utf-8", "replace")


def _skip_codebook(r):
    if r.read(24) != 0x564342:
        raise VorbisError("codebook sync pattern mismatch")
    dims = r.read(16)
    entries = r.read(24)
    if r.read(1):  # ordered
        r.read(5)
        cur = 0
        while cur < entries:
            num = r.read(ilog(entries - cur))
            cur += num
            if cur > entries:
                raise VorbisError("ordered codebook length list overruns entries")
    else:
        sparse = r.read(1)
        for _ in range(entries):
            if sparse:
                if r.read(1):
                    r.read(5)
            else:
                r.read(5)
    lt = r.read(4)
    if lt in (1, 2):
        r.read(32)
        r.read(32)
        vbits = r.read(4) + 1
        r.read(1)
        nvals = lookup1_values(entries, dims) if lt == 1 else entries * dims
        for _ in range(nvals):
            r.read(vbits)
    elif lt != 0:
        raise VorbisError(f"codebook lookup type {lt}")
    return dims, entries


def parse_setup(pk, channels):
    if len(pk) < 8 or pk[0] != 5 or pk[1:7] != b"vorbis":
        raise VorbisError("third packet is not a Vorbis setup header")
    r = BitReader(pk[7:])
    nbooks = r.read(8) + 1
    for _ in range(nbooks):
        _skip_codebook(r)
    for _ in range(r.read(6) + 1):
        if r.read(16) != 0:
            raise VorbisError("nonzero time-domain transform placeholder")
    floors = []
    for _ in range(r.read(6) + 1):
        ftype = r.read(16)
        if ftype == 0:
            r.read(8); r.read(16); r.read(16); r.read(6); r.read(8)
            nb = r.read(4) + 1
            for _ in range(nb):
                if r.read(8) >= nbooks:
                    raise VorbisError("floor0 book out of range")
            floors.append((0, 0))
        elif ftype == 1:
            parts = r.read(5)
            pcl = [r.read(4) for _ in range(parts)]
            maxc = max(pcl) if pcl else -1
            cdims = []
            for _ in range(maxc + 1):
                cdims.append(r.read(3) + 1)
                sub = r.read(2)
                if sub:
                    if r.read(8) >= nbooks:
                        raise VorbisError("floor1 masterbook out of range")
                for _ in range(1 << sub):
                    if r.read(8) - 1 >= nbooks:
                        raise VorbisError("floor1 subclass book out of range")
            mult = r.read(2) + 1
            rbits = r.read(4)
            nx = 2
            for c in pcl:
                for _ in range(cdims[c]):
                    r.read(rbits)
                    nx += 1
            if nx > 65:
                raise VorbisError("floor1 has more than 65 posts")
            floors.append((1, mult))
        else:
            raise VorbisError(f"floor type {ftype}")
    nres = r.read(6) + 1
    for _ in range(nres):
        rtype = r.read(16)
        if rtype > 2:
            raise VorbisError(f"residue type {rtype}")
        r.read(24); r.read(24); r.read(24)
        ncls = r.read(6) + 1
        if r.read(8) >= nbooks:
            raise VorbisError("residue classbook out of range")
        casc = []
        for _ in range(ncls):
            lo = r.read(3)
            hi = r.read(5) if r.read(1) else 0
            casc.append(hi * 8 + lo)
        for c in casc:
            for j in range(8):
                if c & (1 << j):
                    if r.read(8) >= nbooks:
                        raise VorbisError("residue book out of range")
    maps = []
    cbits = ilog(channels - 1)
    for _ in range(r.read(6) + 1):
        if r.read(16) != 0:
            raise VorbisError("mapping type is not 0")
        submaps = r.read(4) + 1 if r.read(1) else 1
        if r.read(1):
            for _ in range(r.read(8) + 1):
                mag = r.read(cbits)
                ang = r.read(cbits)
                if mag == ang or mag >= channels or ang >= channels:
                    raise VorbisError("invalid channel coupling step")
        if r.read(2) != 0:
            raise VorbisError("mapping reserved bits nonzero")
        if submaps > 1:
            mux = [r.read(4) for _ in range(channels)]
            if max(mux) >= submaps:
                raise VorbisError("mapping mux out of range")
        else:
            mux = [0] * channels
        sfloor = []
        for _ in range(submaps):
            r.read(8)
            f = r.read(8)
            if f >= len(floors):
                raise VorbisError("submap floor out of range")
            if r.read(8) >= nres:
                raise VorbisError("submap residue out of range")
            sfloor.append(f)
        maps.append((mux, sfloor))
    modes = []
    for _ in range(r.read(6) + 1):
        bflag = r.read(1)
        if r.read(16) != 0 or r.read(16) != 0:
            raise VorbisError("mode window/transform type nonzero")
        m = r.read(8)
        if m >= len(maps):
            raise VorbisError("mode mapping out of range")
        modes.append((bflag, m))
    if r.read(1) != 1:
        raise VorbisError("setup framing bit unset")
    if (r.p + 7) // 8 != len(pk) - 7:
        raise VorbisError(f"setup header has {len(pk) - 7 - (r.p + 7) // 8} trailing bytes")
    return {"floors": floors, "maps": maps, "modes": modes, "codebooks": nbooks, "residues": nres}


def parse_headers(data, allow_truncated=False):
    it = iter_packets(data, allow_truncated)
    pks = []
    for pk, ln, _ in it:
        pks.append(pk)
        if len(pks) == 3:
            break
    if len(pks) < 3:
        raise VorbisError("stream ends before the three Vorbis headers")
    info = parse_ident(pks[0])
    info["vendor"] = parse_comment(pks[1])
    info.update(parse_setup(pks[2], info["channels"]))
    return info, it


def channel0_floor_plan(info):
    """Per mode: (blockflag, floor type, multiplier) of channel 0."""
    plan = []
    for bflag, m in info["modes"]:
        mux, sfloor = info["maps"][m]
        ftype, mult = info["floors"][sfloor[mux[0]]]
        plan.append((bflag, ftype, mult))
    return plan


def extract_y0(data):
    """Return (info, bytes of Y0 codes, stats) for a complete Ogg Vorbis file."""
    info, it = parse_headers(data)
    plan = channel0_floor_plan(info)
    if any(ft != 1 for _, ft, _ in plan):
        raise VorbisError("channel 0 uses a floor0 configuration in some mode")
    mbits = ilog(len(plan) - 1)
    out = bytearray()
    nshort = nlong = 0
    for head, ln, _ in it:
        if ln == 0:
            raise VorbisError(f"zero-length audio packet #{len(out)}")
        need = 1 + mbits
        v = int.from_bytes(head[:4], "little")
        if v & 1:
            raise VorbisError(f"non-audio packet after headers (#{len(out)})")
        mode = (v >> 1) & ((1 << mbits) - 1)
        if mode >= len(plan):
            raise VorbisError(f"mode number {mode} out of range")
        bflag, _, mult = plan[mode]
        p = need
        if bflag:
            p += 2
            nlong += 1
        else:
            nshort += 1
        if p + 1 > ln * 8:
            raise VorbisError(f"audio packet #{len(out)} ends before floor nonzero bit")
        if (v >> p) & 1:
            bits = ilog(FLOOR1_RANGE[mult - 1] - 1)
            if p + 1 + bits > ln * 8:
                raise VorbisError(f"audio packet #{len(out)} ends inside Y[0]")
            y0 = (v >> (p + 1)) & ((1 << bits) - 1)
            if y0 >= FLOOR1_RANGE[mult - 1]:
                raise VorbisError(f"Y[0]={y0} outside floor1 range")
            out.append(y0)
        else:
            out.append(SENTINEL_UNUSED)
    return info, bytes(out), {"short_blocks": nshort, "long_blocks": nlong}


if __name__ == "__main__":
    import json
    import sys

    if sys.argv[1] == "probe":
        # probe <prefix-file>: header facts from a range prefix (truncation tolerated).
        data = open(sys.argv[2], "rb").read()
        try:
            info, _ = parse_headers(data, allow_truncated=True)
            info["plan"] = channel0_floor_plan(info)
            info["floor_types"] = sorted({f for f in info.pop("floors")})
            info.pop("maps")
            info.pop("modes")
        except VorbisError as exc:
            info = {"error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - report any decode crash as a probe error
            info = {"error": f"{type(exc).__name__}: {exc}"}
        print(json.dumps(info))
    else:
        data = open(sys.argv[1], "rb").read()
        info, out, st = extract_y0(data)
        print(len(out), st, info["vendor"], info["channels"], info["rate"])
