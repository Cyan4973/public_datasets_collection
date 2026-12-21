#!/usr/bin/env python3
"""Pure-stdlib MPEG-1 Layer III quantized-spectrum (is[576]) decoder (build path).

Scope is deliberately narrow: the Musopen Kickstarter release encodes, i.e.
MPEG-1 Layer III, 48 kHz, 320 kbit/s CBR, joint stereo (M/S allowed,
intensity stereo forbidden), written by LAME 3.99.5 with a leading LAME
'Info' frame. Any deviation raises Mp3FormatError.

For every audio frame the decoder:
  1. reads the 32-byte MPEG-1 stereo side information,
  2. locates the frame's main data in the bit reservoir via main_data_begin
     (main data of all audio frames concatenated, the Info frame excluded),
  3. per granule and channel skips the part2 scalefactor bits (count derived
     from scalefac_compress -> slen1/slen2, block type and scfsi), then
     Huffman-decodes the big_values pairs (tables 0-31 with linbits escapes
     and sign bits) and the count1 quadruples (table A or B),
  4. enforces exact bit accounting: part2 + Huffman bits == part2_3_length.

No requantization, scalefactor application, stereo processing, reordering,
alias reduction or IMDCT is performed: the output is the integer ix[] vector
exactly as coded, lines in bitstream order (short-block granules keep the
coded sfb/window interleave), zero for the rzero tail.
"""
from __future__ import annotations

import struct
from array import array

from huffman_tables import BIG, QUAD_CODES, QUAD_LENGTHS, TABLE_SELECT

SAMPLE_RATE = 48000
BITRATE = 320000
LINES = 576
MAX_ABS = 15 + (1 << 13) - 1   # 8206: largest value representable (table 23/31, linbits 13)
SFB_LONG_48K = [0, 4, 8, 12, 16, 20, 24, 30, 36, 42, 50, 60, 72, 88, 106, 128, 156, 190, 230, 276, 330, 384, 576]
SLEN = [(0, 0), (0, 1), (0, 2), (0, 3), (3, 0), (1, 1), (1, 2), (1, 3),
        (2, 1), (2, 2), (2, 3), (3, 1), (3, 2), (3, 3), (4, 2), (4, 3)]
SIDE_INFO_BYTES = 32
EXPECTED_LAME_TAG = "LAME3.99r"
EXPECTED_TSSE_SUBSTR = "3.99.5"
FIRST_LEVEL_BITS = 9


class Mp3FormatError(ValueError):
    pass


# --------------------------------------------------------------------------
# Huffman lookup tables (two-level, built once from huffman_tables.BIG)
# --------------------------------------------------------------------------

def _build_lut(entries: list[tuple[int, int, tuple]], first_level: int = FIRST_LEVEL_BITS):
    """entries: (code, length, symbol). Returns (P, lut) with lut[peek(P)] ->
    (length, symbol) or (0, (subP, sublut)) for codes longer than P. The
    second level is always a single full-width table (no third level)."""
    maxlen = max(l for _, l, _ in entries)
    p = min(maxlen, first_level)
    lut: list = [None] * (1 << p)
    long_groups: dict[int, list] = {}
    for code, length, sym in entries:
        if length <= p:
            base = code << (p - length)
            for k in range(1 << (p - length)):
                if lut[base + k] is not None:
                    raise ValueError("Huffman table is not prefix-free")
                lut[base + k] = (length, sym)
        else:
            long_groups.setdefault(code >> (length - p), []).append((code & ((1 << (length - p)) - 1), length - p, sym))
    for prefix, sub in long_groups.items():
        if lut[prefix] is not None:
            raise ValueError("Huffman table is not prefix-free")
        sp, slut = _build_lut(sub, first_level=64)
        lut[prefix] = (0, (sp, slut))
    return p, lut


def _complete(p: int, lut: list) -> bool:
    for e in lut:
        if e is None:
            return False
        if e[0] == 0 and not _complete(*e[1]):
            return False
    return True


PAIR_LUT: dict[int, tuple[int, list]] = {}
for _t, (_dim, _codes, _lens) in BIG.items():
    PAIR_LUT[_t] = _build_lut([(c, l, divmod(k, _dim)) for k, (c, l) in enumerate(zip(_codes, _lens))])
    if not _complete(*PAIR_LUT[_t]):
        raise ValueError(f"Huffman table {_t} is not complete")
QUAD_LUT = [_build_lut([(c, l, ((k >> 3) & 1, (k >> 2) & 1, (k >> 1) & 1, k & 1))
                        for k, (c, l) in enumerate(zip(QUAD_CODES[s], QUAD_LENGTHS[s]))]) for s in (0, 1)]


# --------------------------------------------------------------------------
# Container: ID3v2 / trailing tags / LAME Info frame
# --------------------------------------------------------------------------

def _syncsafe(b: bytes) -> int:
    if any(x & 0x80 for x in b):
        raise Mp3FormatError("ID3v2 size is not syncsafe")
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def parse_id3v2(data: bytes) -> tuple[int, dict]:
    """Return (audio start offset, {frame_id: decoded text} for text frames)."""
    if data[:3] != b"ID3":
        raise Mp3FormatError("missing ID3v2 tag (TSSE encoder tag required)")
    major, flags = data[3], data[5]
    if major not in (3, 4):
        raise Mp3FormatError(f"unsupported ID3v2.{major}")
    if flags & 0x80:
        raise Mp3FormatError("ID3v2 unsynchronisation not supported")
    size = _syncsafe(data[6:10])
    end = 10 + size
    pos = 10
    if flags & 0x40:  # extended header
        ext = struct.unpack(">I", data[10:14])[0] if major == 3 else _syncsafe(data[10:14])
        pos += ext + (4 if major == 3 else 0)
    texts = {}
    while pos + 10 <= end and data[pos:pos + 4] != b"\0\0\0\0":
        fid = data[pos:pos + 4].decode("latin-1")
        fsize = struct.unpack(">I", data[pos + 4:pos + 8])[0] if major == 3 else _syncsafe(data[pos + 4:pos + 8])
        body = data[pos + 10:pos + 10 + fsize]
        if fid.startswith("T") and body:
            enc = body[0]
            raw = body[1:]
            codec = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}.get(enc, "latin-1")
            texts[fid] = raw.decode(codec, errors="replace").rstrip("\0")
        pos += 10 + fsize
    pos = end + (10 if (major == 4 and flags & 0x10) else 0)
    while pos < len(data) and data[pos] == 0:
        pos += 1
    return pos, texts


def audio_end(data: bytes, start: int) -> tuple[int, list[str]]:
    """Strip trailing ID3v1, Lyrics3v2 and APE tags."""
    end = len(data)
    stripped = []
    while True:
        if end - 128 >= start and data[end - 128:end - 125] == b"TAG":
            end -= 128
            stripped.append("id3v1")
            continue
        if end - 15 >= start and data[end - 9:end] == b"LYRICS200":
            end -= int(data[end - 15:end - 9]) + 15
            stripped.append("lyrics3v2")
            continue
        if end - 32 >= start and data[end - 32:end - 24] == b"APETAGEX":
            size, _count, flags = struct.unpack("<III", data[end - 20:end - 8])
            end -= size + (32 if flags & 0x80000000 else 0)
            stripped.append("ape")
            continue
        break
    if end < start:
        raise Mp3FormatError("trailing tags overlap the audio")
    return end, stripped


def decode_header(h: int) -> dict:
    if (h >> 21) & 0x7FF != 0x7FF:
        raise Mp3FormatError(f"no frame sync (header {h:08x})")
    version, layer = (h >> 19) & 3, (h >> 17) & 3
    br, sr, mode = (h >> 12) & 15, (h >> 10) & 3, (h >> 6) & 3
    if (version, layer, br, sr, mode) != (3, 1, 14, 1, 1):
        raise Mp3FormatError(f"frame header {h:08x} is not MPEG-1 Layer III 320 kbit/s 48 kHz joint stereo")
    if (h >> 9) & 1:
        raise Mp3FormatError(f"padding bit set in a 48 kHz frame {h:08x}")
    if h & 3 == 2:
        raise Mp3FormatError(f"reserved emphasis in {h:08x}")
    return {
        "crc": ((h >> 16) & 1) == 0,
        "padding": (h >> 9) & 1,
        "mode_extension": (h >> 4) & 3,
        "frame_length": 144 * BITRATE // SAMPLE_RATE + ((h >> 9) & 1),
    }


def parse_lame_info(frame: bytes, crc: bool) -> dict | None:
    off = 4 + (2 if crc else 0) + SIDE_INFO_BYTES
    tag = frame[off:off + 4]
    if tag not in (b"Info", b"Xing"):
        return None
    flags = struct.unpack(">I", frame[off + 4:off + 8])[0]
    p = off + 8
    info = {"tag": tag.decode("ascii")}
    if flags & 1:
        info["xing_frames"] = struct.unpack(">I", frame[p:p + 4])[0]
        p += 4
    if flags & 2:
        info["xing_bytes"] = struct.unpack(">I", frame[p:p + 4])[0]
        p += 4
    if flags & 4:
        p += 100
    if flags & 8:
        p += 4
    lame = frame[p:p + 36]
    info["encoder"] = lame[:9].decode("latin-1")
    info["vbr_method"] = lame[9] & 15
    info["lowpass_hz"] = lame[10] * 100
    info["bitrate_byte"] = lame[20]
    info["encoder_delay"] = (lame[21] << 4) | (lame[22] >> 4)
    info["encoder_padding"] = ((lame[22] & 15) << 8) | lame[23]
    info["stereo_mode_bits"] = (lame[24] >> 2) & 7
    return info


# --------------------------------------------------------------------------
# Side information
# --------------------------------------------------------------------------

def parse_side_info(si: bytes) -> tuple[int, list, list]:
    v = int.from_bytes(si, "big")
    pos = [256]

    def rd(n: int) -> int:
        pos[0] -= n
        return (v >> pos[0]) & ((1 << n) - 1)

    main_data_begin = rd(9)
    rd(3)  # private bits
    scfsi = [[rd(1) for _ in range(4)] for _ in range(2)]
    granules = []
    for _gr in range(2):
        chans = []
        for _ch in range(2):
            g = {"part2_3_length": rd(12), "big_values": rd(9), "global_gain": rd(8),
                 "scalefac_compress": rd(4), "window_switching": rd(1)}
            if g["window_switching"]:
                g["block_type"] = rd(2)
                g["mixed_block"] = rd(1)
                g["table_select"] = (rd(5), rd(5), 0)
                rd(9)  # subblock_gain[3]
                if g["block_type"] == 0:
                    raise Mp3FormatError("window_switching_flag with block_type 0 is forbidden")
            else:
                g["block_type"] = 0
                g["mixed_block"] = 0
                g["table_select"] = (rd(5), rd(5), rd(5))
                g["region0_count"] = rd(4)
                g["region1_count"] = rd(3)
            g["preflag"] = rd(1)
            g["scalefac_scale"] = rd(1)
            g["count1table_select"] = rd(1)
            chans.append(g)
        granules.append(chans)
    return main_data_begin, scfsi, granules


def part2_bits(g: dict, gr: int, scfsi: list) -> int:
    slen1, slen2 = SLEN[g["scalefac_compress"]]
    if g["block_type"] == 2:
        if g["mixed_block"]:
            return 17 * slen1 + 18 * slen2
        return 18 * slen1 + 18 * slen2
    n = 0
    for band, (count, slen) in enumerate(((6, slen1), (5, slen1), (5, slen2), (5, slen2))):
        if gr == 0 or not scfsi[band]:
            n += count * slen
    return n


def region_bounds(g: dict) -> tuple[int, int, int]:
    bv2 = g["big_values"] * 2
    if bv2 > LINES:
        raise Mp3FormatError(f"big_values {g['big_values']} > 288")
    if g["window_switching"]:
        r1, r2 = 36, LINES
    else:
        r1 = SFB_LONG_48K[min(g["region0_count"] + 1, 22)]
        r2 = SFB_LONG_48K[min(g["region0_count"] + g["region1_count"] + 2, 22)]
    return min(r1, bv2), min(r2, bv2), bv2


# --------------------------------------------------------------------------
# Huffman payload of one granule/channel
# --------------------------------------------------------------------------

def decode_huffman(val: int, nbits: int, pos: int, end: int, g: dict, out: list) -> int:
    """Decode the big_values and count1 regions of one granule/channel.

    val holds nbits bits (MSB first, zero padded past `end`); pos is the bit
    position after part2. Writes 576 ints into out; returns the number of
    values zeroed because the final count1 quadruple overran `end` (always 0
    for a conforming stream; the caller treats >0 as fatal)."""
    r1, r2, bv2 = region_bounds(g)
    i = 0
    for region_end, tsel in ((r1, g["table_select"][0]), (r2, g["table_select"][1]), (bv2, g["table_select"][2])):
        if i >= region_end:
            continue
        spec = TABLE_SELECT[tsel]
        if spec is None:
            raise Mp3FormatError(f"forbidden table_select {tsel}")
        base, linbits = spec
        if base == 0:
            while i < region_end:
                out[i] = 0
                out[i + 1] = 0
                i += 2
            continue
        p, lut = PAIR_LUT[base]
        pmask = (1 << p) - 1
        lmask = (1 << linbits) - 1
        while i < region_end:
            length, sym = lut[(val >> (nbits - pos - p)) & pmask]
            if length == 0:
                pos += p
                sp, slut = sym
                length, sym = slut[(val >> (nbits - pos - sp)) & ((1 << sp) - 1)]
            pos += length
            x, y = sym
            if x:
                if x == 15 and linbits:
                    pos += linbits
                    x += (val >> (nbits - pos)) & lmask
                pos += 1
                if (val >> (nbits - pos)) & 1:
                    x = -x
            if y:
                if y == 15 and linbits:
                    pos += linbits
                    y += (val >> (nbits - pos)) & lmask
                pos += 1
                if (val >> (nbits - pos)) & 1:
                    y = -y
            out[i] = x
            out[i + 1] = y
            i += 2
    if pos > end:
        raise Mp3FormatError(f"big_values region overran part2_3_length by {pos - end} bits")
    qp, qlut = QUAD_LUT[g["count1table_select"]]
    qmask = (1 << qp) - 1
    discarded = 0
    while i + 4 <= LINES and pos < end:
        length, q = qlut[(val >> (nbits - pos - qp)) & qmask]
        pos += length
        vals = []
        for b in q:
            if b:
                pos += 1
                vals.append(-1 if (val >> (nbits - pos)) & 1 else 1)
            else:
                vals.append(0)
        if pos > end:
            discarded = 4
            break
        out[i], out[i + 1], out[i + 2], out[i + 3] = vals
        i += 4
    if pos < end:
        raise Mp3FormatError(f"{end - pos} unconsumed bits after 576 lines")
    while i < LINES:
        out[i] = 0
        i += 1
    return discarded


# --------------------------------------------------------------------------
# Whole file
# --------------------------------------------------------------------------

def decode_file(data: bytes, keep_channel: int = 0) -> dict:
    """Decode every audio frame. Returns {'values': array('h') of channel
    keep_channel (576 per granule, 2 granules per frame), 'stats': {...}}."""
    start, texts = parse_id3v2(data)
    tsse = texts.get("TSSE", "")
    if EXPECTED_TSSE_SUBSTR not in tsse or "LAME" not in tsse:
        raise Mp3FormatError(f"TSSE encoder tag {tsse!r} is not LAME {EXPECTED_TSSE_SUBSTR}")
    end, stripped = audio_end(data, start)
    pos = start
    first_frame_pos = start
    lame = None
    reservoir = bytearray()
    res_base = 0              # absolute byte offset of reservoir[0] in the main-data stream
    prev_end_bit = 0          # absolute bit position where the previous frame's granule data ended
    values = array("h")
    out = [0] * LINES
    st = {"audio_frames": 0, "ms_frames": 0, "crc_frames": 0, "block_type": [0, 0, 0, 0], "mixed_blocks": 0,
          "part2_bits": 0, "huffman_bits": 0, "ancillary_bits": 0, "granule_channels_checked": 0,
          "discarded_quads": 0, "max_abs": 0, "zeros": 0, "over127": 0, "count": 0, "max_big_values": 0,
          "global_gain_min": 255, "global_gain_max": 0}
    while pos < end:
        if end - pos < 4:
            raise Mp3FormatError(f"{end - pos} trailing bytes after last frame")
        hdr = decode_header(int.from_bytes(data[pos:pos + 4], "big"))
        flen = hdr["frame_length"]
        if pos + flen > end:
            raise Mp3FormatError(f"truncated final frame at {pos}")
        frame = data[pos:pos + flen]
        pos += flen
        if lame is None and st["audio_frames"] == 0:
            lame = parse_lame_info(frame, hdr["crc"])
            if lame is None:
                raise Mp3FormatError("first frame is not a LAME Info/Xing frame")
            if lame["encoder"] != EXPECTED_LAME_TAG or lame["tag"] != "Info" or lame["vbr_method"] != 1:
                raise Mp3FormatError(f"unexpected LAME tag {lame}")
            continue
        if hdr["mode_extension"] & 1:
            raise Mp3FormatError("intensity stereo is used")
        si_off = 4 + (2 if hdr["crc"] else 0)
        mdb, scfsi, granules = parse_side_info(frame[si_off:si_off + SIDE_INFO_BYTES])
        main = frame[si_off + SIDE_INFO_BYTES:]
        frame_md_start = res_base + len(reservoir)       # absolute byte where this frame's own main data starts
        gstart = frame_md_start - mdb                      # absolute byte where this frame's granule data starts
        if gstart < 0:
            raise Mp3FormatError(f"main_data_begin {mdb} points before the stream start (frame {st['audio_frames']})")
        if gstart * 8 < prev_end_bit:
            raise Mp3FormatError("main_data_begin overlaps the previous frame's granule data")
        st["ancillary_bits"] += gstart * 8 - prev_end_bit
        reservoir.extend(main)
        total = sum(g["part2_3_length"] for chans in granules for g in chans)
        if (gstart * 8 + total) > (res_base + len(reservoir)) * 8:
            raise Mp3FormatError("granule data extends past the end of the frame")
        lo = gstart - res_base
        hi = (gstart * 8 + total + 7) // 8 - res_base
        chunk = bytes(reservoir[lo:hi]) + b"\0\0\0\0\0\0\0\0"
        val = int.from_bytes(chunk, "big")
        nbits = len(chunk) * 8
        bit = 0
        for gr in range(2):
            for ch in range(2):
                g = granules[gr][ch]
                gend = bit + g["part2_3_length"]
                p2 = part2_bits(g, gr, scfsi[ch])
                if p2 > g["part2_3_length"]:
                    raise Mp3FormatError("part2 longer than part2_3_length")
                # Both channels are Huffman-decoded so that every granule/channel passes
                # the exact bit-accounting check; only keep_channel is emitted.
                try:
                    d = decode_huffman(val, nbits, bit + p2, gend, g, out)
                except Mp3FormatError:
                    raise
                except ValueError as exc:  # negative shift: read past the padded chunk
                    raise Mp3FormatError(f"Huffman decode ran past the granule data: {exc}") from exc
                if d:
                    # ISO 11172-3 decoders discard a count1 quadruple that straddles
                    # part2_3_length; a conforming LAME stream never produces one, so
                    # it is treated as a bit-accounting failure here.
                    st["discarded_quads"] += 1
                    raise Mp3FormatError("final count1 quadruple overran part2_3_length")
                st["part2_bits"] += p2
                st["huffman_bits"] += g["part2_3_length"] - p2
                st["granule_channels_checked"] += 1
                st["max_big_values"] = max(st["max_big_values"], g["big_values"])
                if ch == keep_channel:
                    st["block_type"][g["block_type"]] += 1
                    st["mixed_blocks"] += g["mixed_block"]
                    gg = g["global_gain"]
                    st["global_gain_min"] = min(st["global_gain_min"], gg)
                    st["global_gain_max"] = max(st["global_gain_max"], gg)
                    mx = max(max(out), -min(out))
                    if mx > MAX_ABS:
                        raise Mp3FormatError(f"|ix| {mx} > {MAX_ABS}")
                    st["max_abs"] = max(st["max_abs"], mx)
                    values.extend(out)
                bit = gend
        prev_end_bit = gstart * 8 + total
        # keep the reservoir bounded: main_data_begin is at most 511 bytes back
        if len(reservoir) > 8192:
            drop = len(reservoir) - 2048
            del reservoir[:drop]
            res_base += drop
        st["audio_frames"] += 1
        st["ms_frames"] += 1 if hdr["mode_extension"] & 2 else 0
        st["crc_frames"] += 1 if hdr["crc"] else 0
    if lame is None:
        raise Mp3FormatError("no frames")
    if lame.get("xing_frames") != st["audio_frames"]:
        raise Mp3FormatError(f"Info frame count {lame.get('xing_frames')} != {st['audio_frames']} audio frames")
    if lame.get("xing_bytes") != end - first_frame_pos:
        raise Mp3FormatError(f"Info byte count {lame.get('xing_bytes')} != {end - first_frame_pos} stream bytes")
    st["count"] = len(values)
    st["zeros"] = values.count(0)
    st["over127"] = sum(1 for v in values if v > 127 or v < -127)
    st["lame"] = lame
    st["tsse"] = tsse
    st["trailing_tags"] = stripped
    st["audio_start"] = start
    st["audio_end"] = end
    return {"values": values, "stats": st}
