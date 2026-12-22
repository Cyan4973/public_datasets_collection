#!/usr/bin/env python3
"""Pure-stdlib MPEG-1 Layer III scalefactor extractor (build path).

Scope: the Internet Archive 'VBR MP3' derivatives of the Open Well-Tempered
Clavier, i.e. MPEG-1 Layer III, 48 kHz, two channels (stereo / joint stereo),
variable bitrate, LAME 3.99.5 ('LAME3.99r' tag) with a leading Xing frame.
Anything else raises Mp3FormatError.

Per audio frame:
  1. parse the header and the 32-byte two-channel side information,
  2. locate the frame's main data in the bit reservoir (main data of every
     audio frame concatenated, the Xing frame excluded): it starts
     main_data_begin bytes before this frame's own main-data bytes. A frame
     whose main_data_begin reaches before the start of the reservoir has an
     incomplete reservoir and is skipped (counted),
  3. per granule and channel read the part2 scalefactors (slen1/slen2 from
     scalefac_compress) and jump to start + part2_3_length (no Huffman
     decoding is needed).

Emission policy (EFFECTIVE scalefactors, long-type granules only):
  * granules with block_type 0 (normal), 1 (start) or 3 (stop) use the 21
    long-block scalefactor bands; their 21 values are emitted. In granule 1
    the bands of an SCFSI group with scfsi=1 are not transmitted and are
    filled with the granule-0 values of the same channel (the value the
    decoder uses), so every emitted granule is a fixed 21-value vector.
  * granules with block_type 2 (short or mixed) are parsed (for bit
    accounting) but not emitted; they are counted in the statistics.
  * long-type granules with scalefac_scale = 1 (one unit = 6.02 dB instead
    of 3.01 dB) are parsed but not emitted (counted), so every emitted value
    sits on the same 3.01 dB lattice. Their granule-0 values still serve as
    the SCFSI source for granule 1 (the decoder copies the integers).
Values are written frame > granule > channel order as uint8.
"""
from __future__ import annotations

import struct

SAMPLE_RATE = 48000
BITRATES = [0, 32000, 40000, 48000, 56000, 64000, 80000, 96000, 112000, 128000,
            160000, 192000, 224000, 256000, 320000, 0]
SLEN = [(0, 0), (0, 1), (0, 2), (0, 3), (3, 0), (1, 1), (1, 2), (1, 3),
        (2, 1), (2, 2), (2, 3), (3, 1), (3, 2), (3, 3), (4, 2), (4, 3)]
SCFSI_GROUPS = [(0, 6), (6, 11), (11, 16), (16, 21)]
N_LONG = 21
SIDE_INFO_BYTES = 32
EXPECTED_ENCODER = "LAME3.99r"


class Mp3FormatError(ValueError):
    pass


# --------------------------------------------------------------------------
# Container: ID3v2 / trailing tags
# --------------------------------------------------------------------------

def _syncsafe(b: bytes) -> int:
    if any(x & 0x80 for x in b):
        raise Mp3FormatError("ID3v2 size is not syncsafe")
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def audio_start(data: bytes) -> int:
    """Offset of the first byte after an optional ID3v2 tag (and zero padding)."""
    pos = 0
    if data[:3] == b"ID3":
        major, flags = data[3], data[5]
        if major not in (2, 3, 4):
            raise Mp3FormatError(f"unsupported ID3v2.{major}")
        pos = 10 + _syncsafe(data[6:10]) + (10 if (major == 4 and flags & 0x10) else 0)
    while pos < len(data) and data[pos] == 0:
        pos += 1
    return pos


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


# --------------------------------------------------------------------------
# Frame header, Xing/LAME tag, side information
# --------------------------------------------------------------------------

def decode_header(h: int) -> dict:
    if (h >> 21) & 0x7FF != 0x7FF:
        raise Mp3FormatError(f"no frame sync (header {h:08x})")
    version, layer = (h >> 19) & 3, (h >> 17) & 3
    br, sr, mode = (h >> 12) & 15, (h >> 10) & 3, (h >> 6) & 3
    if version != 3 or layer != 1:
        raise Mp3FormatError(f"header {h:08x} is not MPEG-1 Layer III")
    if sr != 1:
        raise Mp3FormatError(f"header {h:08x} is not 48 kHz")
    if mode == 3:
        raise Mp3FormatError(f"header {h:08x} is mono (two channels required)")
    if BITRATES[br] == 0:
        raise Mp3FormatError(f"header {h:08x} has free-format or invalid bitrate")
    if h & 3 == 2:
        raise Mp3FormatError(f"reserved emphasis in {h:08x}")
    padding = (h >> 9) & 1
    return {
        "crc": ((h >> 16) & 1) == 0,
        "bitrate": BITRATES[br],
        "mode": mode,
        "mode_extension": (h >> 4) & 3,
        "frame_length": 144 * BITRATES[br] // SAMPLE_RATE + padding,
    }


def parse_xing(frame: bytes, crc: bool) -> dict | None:
    off = 4 + (2 if crc else 0) + SIDE_INFO_BYTES
    tag = frame[off:off + 4]
    if tag not in (b"Xing", b"Info"):
        return None
    flags = struct.unpack(">I", frame[off + 4:off + 8])[0]
    p = off + 8
    info = {"tag": tag.decode("ascii"), "frames": None, "bytes": None}
    if flags & 1:
        info["frames"] = struct.unpack(">I", frame[p:p + 4])[0]
        p += 4
    if flags & 2:
        info["bytes"] = struct.unpack(">I", frame[p:p + 4])[0]
        p += 4
    if flags & 4:
        p += 100
    if flags & 8:
        p += 4
    lame = frame[p:p + 36]
    info["encoder"] = lame[:9].decode("latin-1")
    info["vbr_method"] = lame[9] & 15
    info["tag_revision"] = lame[9] >> 4
    info["lowpass_hz"] = lame[10] * 100
    return info


class BitReader:
    __slots__ = ("buf", "pos")

    def __init__(self, buf: bytes, pos: int = 0):
        self.buf = buf
        self.pos = pos

    def read(self, n: int) -> int:
        if n == 0:
            return 0
        p = self.pos
        b0 = p >> 3
        b1 = (p + n + 7) >> 3
        if b1 > len(self.buf):
            raise Mp3FormatError("bit read past end of buffer")
        v = int.from_bytes(self.buf[b0:b1], "big")
        v >>= (b1 << 3) - (p + n)
        self.pos = p + n
        return v & ((1 << n) - 1)


def parse_side_info(si: bytes) -> dict:
    r = BitReader(si)
    out = {"main_data_begin": r.read(9), "private_bits": r.read(3)}
    out["scfsi"] = [[r.read(1) for _ in range(4)] for _ in range(2)]
    gr = []
    for _g in range(2):
        chs = []
        for _c in range(2):
            d = {"part2_3_length": r.read(12), "big_values": r.read(9),
                 "global_gain": r.read(8), "scalefac_compress": r.read(4)}
            wsf = r.read(1)
            d["window_switching"] = wsf
            if wsf:
                d["block_type"] = r.read(2)
                d["mixed"] = r.read(1)
                r.read(10)  # table_select[2]
                r.read(9)   # subblock_gain[3]
                if d["block_type"] == 0:
                    raise Mp3FormatError("window_switching set with block_type 0")
            else:
                d["block_type"] = 0
                d["mixed"] = 0
                r.read(15)  # table_select[3]
                r.read(7)   # region0_count, region1_count
            d["preflag"] = r.read(1)
            d["scalefac_scale"] = r.read(1)
            d["count1table_select"] = r.read(1)
            chs.append(d)
        gr.append(chs)
    out["granules"] = gr
    if r.pos != 256:
        raise Mp3FormatError("side information length mismatch")
    return out


def read_scalefactors(r: BitReader, gc: dict, gr: int, scfsi: list[int], prev: list[int] | None) -> tuple[str, list[int]]:
    """Read part2 for one granule/channel; return (kind, values).

    kind 'long' -> 21 effective values; 'short' -> 36; 'mixed' -> 35.
    """
    slen1, slen2 = SLEN[gc["scalefac_compress"]]
    if gc["block_type"] == 2:
        if gc["mixed"]:
            vals = [r.read(slen1) for _ in range(8)]
            vals += [r.read(slen1) for _ in range(9)]
            vals += [r.read(slen2) for _ in range(18)]
            return "mixed", vals
        vals = [r.read(slen1) for _ in range(18)]
        vals += [r.read(slen2) for _ in range(18)]
        return "short", vals
    vals = [0] * N_LONG
    for gi, (a, b) in enumerate(SCFSI_GROUPS):
        n = slen1 if a < 11 else slen2
        if gr == 1 and scfsi[gi]:
            if prev is None:
                raise Mp3FormatError("scfsi reuse without a long-block granule 0")
            vals[a:b] = prev[a:b]
        else:
            for k in range(a, b):
                vals[k] = r.read(n)
    return "long", vals


# --------------------------------------------------------------------------
# Whole stream
# --------------------------------------------------------------------------

def extract(data: bytes) -> tuple[bytes, dict]:
    """Return (uint8 scalefactor bytes, statistics) for one MP3 file."""
    start = audio_start(data)
    end, stripped = audio_end(data, start)
    if end - start < 4:
        raise Mp3FormatError("no audio")
    h0 = struct.unpack(">I", data[start:start + 4])[0]
    hd0 = decode_header(h0)
    xing = parse_xing(data[start:start + hd0["frame_length"]], hd0["crc"])
    if xing is None:
        raise Mp3FormatError("first frame carries no Xing/Info tag")
    if xing["tag"] != "Xing" or xing["encoder"] != EXPECTED_ENCODER:
        raise Mp3FormatError(f"unexpected encoder tag {xing}")
    pos = start + hd0["frame_length"]

    reservoir = bytearray()
    out = bytearray()
    st = {
        "frames": 0, "frames_skipped_incomplete_reservoir": 0,
        "granule_channels": 0, "emitted_granule_channels": 0,
        "block_type_counts": {"0": 0, "1": 0, "2": 0, "3": 0},
        "dropped_short": 0, "dropped_mixed": 0, "dropped_scalefac_scale": 0,
        "scfsi_groups_reused": 0, "scalefac_scale_set": 0, "preflag_set": 0,
        "crc_frames": 0, "mode_counts": {}, "bitrate_counts": {},
        "slen_overflow": 0,
    }
    prev_end_bit = 0
    while pos < end:
        if pos + 4 > end:
            raise Mp3FormatError(f"truncated header at {pos}")
        h = struct.unpack(">I", data[pos:pos + 4])[0]
        hd = decode_header(h)
        fl = hd["frame_length"]
        if pos + fl > end:
            raise Mp3FormatError(f"truncated frame at {pos}")
        st["frames"] += 1
        st["bitrate_counts"][str(hd["bitrate"])] = st["bitrate_counts"].get(str(hd["bitrate"]), 0) + 1
        mk = f"{hd['mode']}:{hd['mode_extension']}"
        st["mode_counts"][mk] = st["mode_counts"].get(mk, 0) + 1
        si_off = pos + 4
        if hd["crc"]:
            si_off += 2
            st["crc_frames"] += 1
        si = parse_side_info(data[si_off:si_off + SIDE_INFO_BYTES])
        md_off = si_off + SIDE_INFO_BYTES
        frame_md_start = len(reservoir)
        reservoir += data[md_off:pos + fl]
        pos += fl
        mdb = si["main_data_begin"]
        if mdb > frame_md_start:
            st["frames_skipped_incomplete_reservoir"] += 1
            continue
        bit = (frame_md_start - mdb) * 8
        if bit < prev_end_bit:
            raise Mp3FormatError(f"frame {st['frames']}: main data overlaps the previous frame")
        r = BitReader(reservoir)
        long_g0: list[list[int] | None] = [None, None]
        for g in range(2):
            for c in range(2):
                gc = si["granules"][g][c]
                st["granule_channels"] += 1
                st["block_type_counts"][str(gc["block_type"])] += 1
                st["scalefac_scale_set"] += gc["scalefac_scale"]
                st["preflag_set"] += gc["preflag"]
                r.pos = bit
                scfsi = si["scfsi"][c]
                if g == 1 and gc["block_type"] != 2:
                    st["scfsi_groups_reused"] += sum(scfsi)
                kind, vals = read_scalefactors(r, gc, g, scfsi, long_g0[c])
                if r.pos - bit > gc["part2_3_length"]:
                    raise Mp3FormatError(f"frame {st['frames']}: part2 exceeds part2_3_length")
                bit += gc["part2_3_length"]
                if kind == "long":
                    if g == 0:
                        long_g0[c] = vals
                    if gc["scalefac_scale"]:
                        st["dropped_scalefac_scale"] += 1
                    else:
                        out += bytes(vals)
                        st["emitted_granule_channels"] += 1
                else:
                    if g == 0:
                        long_g0[c] = None
                    st["dropped_" + kind] += 1
        if bit > len(reservoir) * 8:
            raise Mp3FormatError(f"frame {st['frames']}: granule data runs past available main data")
        prev_end_bit = bit
        # keep the reservoir bounded: main_data_begin < 512 bytes
        if len(reservoir) > 1 << 14:
            drop = len(reservoir) - 2048
            del reservoir[:drop]
            prev_end_bit -= drop * 8
    if pos != end:
        raise Mp3FormatError("frame chain does not end at the audio end")
    st["xing_frames"] = xing["frames"]
    st["xing_bytes"] = xing["bytes"]
    st["stream_bytes"] = end - start
    st["stripped_tags"] = stripped
    st["xing_vbr_method"] = xing["vbr_method"]
    st["xing_lowpass_hz"] = xing["lowpass_hz"]
    st["values"] = len(out)
    return bytes(out), st
