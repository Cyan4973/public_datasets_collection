#!/usr/bin/env python3
"""Pure-stdlib MPEG-2 Layer III side-information reader (build path).

Scope is deliberately narrow: the Internet Archive '64Kbps MP3' derivative
profile used by LibriVox items, i.e. MPEG-2 (LSF) Layer III, 64 kbit/s,
22050 Hz, single-channel mode, CBR, written by LAME 3.99r with a leading
LAME 'Info' frame. Every frame header must match that profile exactly; any
deviation, desynchronisation, or trailing garbage raises Mp3FormatError.

No Huffman or audio decoding is performed: for each audio frame the 9-byte
MPEG-2 mono side information is read with a generic MSB-first bit reader and
the single granule's global_gain (8 bits) is returned.

Side information layout (ISO/IEC 13818-3, MPEG-2 LSF, mono):
  main_data_begin 8, private_bits 1, then for the single granule/channel:
  part2_3_length 12, big_values 9, global_gain 8, scalefac_compress 9,
  window_switching_flag 1, (block_type 2, mixed_block_flag 1,
  table_select 2x5, subblock_gain 3x3 | table_select 3x5, region0_count 4,
  region1_count 3), scalefac_scale 1, count1table_select 1  -> 72 bits.
"""
from __future__ import annotations

import json
import struct
import sys

EXPECTED_VERSION_BITS = 2      # MPEG-2 (LSF)
EXPECTED_LAYER_BITS = 1        # Layer III
EXPECTED_BITRATE_INDEX = 8     # 64 kbit/s in the MPEG-2 LSF Layer III table
EXPECTED_SAMPLERATE_INDEX = 0  # 22050 Hz for MPEG-2
EXPECTED_MODE = 3              # single channel
BITRATE = 64000
SAMPLE_RATE = 22050
SIDE_INFO_BYTES = 9
SAMPLES_PER_FRAME = 576
EXPECTED_LAME_VERSION = b"LAME3.99r"
OVERSIZED_ID3V1_MIN = 128      # exclusive: an exact 128-byte ID3v1 is stripped by audio_end()
OVERSIZED_ID3V1_MAX = 512


class Mp3FormatError(ValueError):
    pass


class BitReader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0

    def read(self, n: int) -> int:
        value = 0
        for _ in range(n):
            byte = self.data[self.pos >> 3]
            value = (value << 1) | ((byte >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return value


def _syncsafe(b: bytes) -> int:
    if any(x & 0x80 for x in b):
        raise Mp3FormatError("ID3v2 size is not syncsafe")
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def skip_id3v2(data: bytes, pos: int = 0) -> tuple[int, list[dict]]:
    """Skip one or more leading ID3v2 tags (header + body + optional v2.4 footer)."""
    tags = []
    while data[pos:pos + 3] == b"ID3":
        major, flags = data[pos + 3], data[pos + 5]
        if major not in (2, 3, 4):
            raise Mp3FormatError(f"unsupported ID3v2 major version {major}")
        size = _syncsafe(data[pos + 6:pos + 10])
        footer = 10 if (major == 4 and flags & 0x10) else 0
        tags.append({"offset": pos, "major": major, "flags": flags, "size": size, "footer": bool(footer)})
        pos += 10 + size + footer
        # Some writers pad between the tag and the first frame with zero bytes.
        while pos < len(data) and data[pos] == 0:
            pos += 1
    return pos, tags


def audio_end(data: bytes, start: int) -> tuple[int, list[str]]:
    """Strip trailing ID3v1, Lyrics3v2, APEv1/v2 and appended ID3v2.4 tags."""
    end = len(data)
    stripped = []
    while True:
        if end - 128 >= start and data[end - 128:end - 125] == b"TAG":
            end -= 128
            stripped.append("id3v1")
            continue
        if end - 15 >= start and data[end - 9:end] == b"LYRICS200":
            try:
                size = int(data[end - 15:end - 9])
            except ValueError as exc:
                raise Mp3FormatError("bad Lyrics3v2 size") from exc
            end -= size + 15
            stripped.append("lyrics3v2")
            continue
        if end - 32 >= start and data[end - 32:end - 24] == b"APETAGEX":
            size, _count, flags = struct.unpack("<III", data[end - 20:end - 8])
            end -= size + (32 if flags & 0x80000000 else 0)
            stripped.append("ape")
            continue
        if end - 10 >= start and data[end - 10:end - 7] == b"3DI":
            size = _syncsafe(data[end - 4:end])
            end -= size + 20
            stripped.append("id3v2_footer")
            continue
        break
    if end < start:
        raise Mp3FormatError("trailing tags overlap the audio")
    return end, stripped


def decode_header(h: int) -> dict:
    if (h >> 21) & 0x7FF != 0x7FF:
        raise Mp3FormatError(f"no frame sync (header {h:08x})")
    hdr = {
        "version_bits": (h >> 19) & 3,
        "layer_bits": (h >> 17) & 3,
        "protection_bit": (h >> 16) & 1,
        "bitrate_index": (h >> 12) & 15,
        "samplerate_index": (h >> 10) & 3,
        "padding": (h >> 9) & 1,
        "mode": (h >> 6) & 3,
        "emphasis": h & 3,
    }
    if (hdr["version_bits"], hdr["layer_bits"], hdr["bitrate_index"], hdr["samplerate_index"], hdr["mode"]) != (
        EXPECTED_VERSION_BITS, EXPECTED_LAYER_BITS, EXPECTED_BITRATE_INDEX, EXPECTED_SAMPLERATE_INDEX, EXPECTED_MODE
    ):
        raise Mp3FormatError(f"frame header {h:08x} is not MPEG-2 Layer III 64 kbit/s 22050 Hz mono")
    if hdr["emphasis"] == 2:
        raise Mp3FormatError(f"reserved emphasis in header {h:08x}")
    hdr["frame_length"] = 72 * BITRATE // SAMPLE_RATE + hdr["padding"]
    return hdr


def side_info_offset(hdr: dict) -> int:
    return 4 + (0 if hdr["protection_bit"] else 2)


def parse_lame_info(frame: bytes, hdr: dict) -> dict | None:
    """Return the Xing/Info + LAME tag of a first frame, or None if absent."""
    off = side_info_offset(hdr) + SIDE_INFO_BYTES
    tag = frame[off:off + 4]
    if tag not in (b"Info", b"Xing"):
        return None
    flags = struct.unpack(">I", frame[off + 4:off + 8])[0]
    p = off + 8
    info = {"tag": tag.decode("ascii"), "xing_flags": flags}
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
    if len(lame) < 36:
        raise Mp3FormatError("truncated LAME tag")
    info["encoder"] = lame[:9].decode("latin-1")
    info["tag_revision"] = lame[9] >> 4
    info["vbr_method"] = lame[9] & 15
    info["lowpass_hz"] = lame[10] * 100
    info["enc_flags_ath"] = lame[19]
    info["bitrate_byte"] = lame[20]
    info["encoder_delay"] = (lame[21] << 4) | (lame[22] >> 4)
    info["encoder_padding"] = ((lame[22] & 15) << 8) | lame[23]
    info["misc"] = lame[24]
    info["preset"] = ((lame[26] & 7) << 8) | lame[27]
    info["music_length"] = struct.unpack(">I", lame[28:32])[0]
    return info


def lame_profile_key(info: dict | None) -> tuple:
    """Fields that must be identical for every accepted file (one encoder configuration)."""
    if info is None:
        return ("no_lame_tag",)
    return (info["tag"], info["encoder"], info["tag_revision"], info["vbr_method"], info["lowpass_hz"],
            info["enc_flags_ath"], info["bitrate_byte"], info["misc"], info["preset"])


def parse_file(data: bytes) -> dict:
    """Parse a complete file; return LAME info, global gains, and structure stats."""
    start, tags = skip_id3v2(data)
    end, stripped = audio_end(data, start)
    pos = start
    gains = bytearray()
    lame = None
    frames = 0
    crc_frames = 0
    pad_frames = 0
    max_big_values = 0
    while pos < end:
        if data[pos:pos + 3] == b"TAG" and OVERSIZED_ID3V1_MIN < end - pos <= OVERSIZED_ID3V1_MAX:
            # The archive's tagger writes UTF-8 text into the fixed 30-byte ID3v1
            # fields without truncating to bytes, so a few files end with a
            # 129..512-byte 'TAG' block right where the frame chain stops. The
            # Info-frame byte count check in build_samples.py independently
            # confirms the audio span.
            stripped.append(f"id3v1_oversized_{end - pos}")
            end = pos
            break
        if end - pos < 4:
            raise Mp3FormatError(f"{end - pos} trailing bytes after last frame at {pos}")
        hdr = decode_header(int.from_bytes(data[pos:pos + 4], "big"))
        flen = hdr["frame_length"]
        if pos + flen > end:
            raise Mp3FormatError(f"truncated final frame at {pos} ({end - pos} of {flen} bytes)")
        frame = data[pos:pos + flen]
        if frames == 0:
            lame = parse_lame_info(frame, hdr)
            if lame is not None:
                frames += 1
                pos += flen
                continue
        si = frame[side_info_offset(hdr):side_info_offset(hdr) + SIDE_INFO_BYTES]
        r = BitReader(si)
        r.read(8)   # main_data_begin
        r.read(1)   # private_bits (mono)
        r.read(12)  # part2_3_length
        big_values = r.read(9)
        global_gain = r.read(8)
        if big_values > SAMPLES_PER_FRAME // 2:
            raise Mp3FormatError(f"big_values {big_values} > 288 at {pos}: corrupt side info")
        max_big_values = max(max_big_values, big_values)
        gains.append(global_gain)
        crc_frames += 0 if hdr["protection_bit"] else 1
        pad_frames += hdr["padding"]
        frames += 1
        pos += flen
    return {
        "id3v2_tags": tags,
        "trailing_tags": stripped,
        "audio_start": start,
        "audio_end": end,
        "lame": lame,
        "frames_total": frames,
        "audio_frames": len(gains),
        "crc_frames": crc_frames,
        "padded_frames": pad_frames,
        "max_big_values": max_big_values,
        "gains": bytes(gains),
    }


def head_probe(data: bytes) -> dict:
    """Inspect the first frame of a (possibly truncated) file prefix."""
    start, tags = skip_id3v2(data)
    if start + 512 > len(data):
        return {"need_offset": start}
    hdr = decode_header(int.from_bytes(data[start:start + 4], "big"))
    lame = parse_lame_info(data[start:start + hdr["frame_length"]], hdr)
    second = start + hdr["frame_length"]
    decode_header(int.from_bytes(data[second:second + 4], "big"))
    return {"audio_start": start, "protection_bit": hdr["protection_bit"], "lame": lame,
            "profile": list(lame_profile_key(lame))}


def main(argv: list[str]) -> int:
    cmd, path = argv[1], argv[2]
    data = open(path, "rb").read()
    if cmd == "head":
        if len(argv) > 3:  # second-stage probe: prefix bytes provided starting at the given offset
            offset = int(argv[3])
            hdr = decode_header(int.from_bytes(data[0:4], "big"))
            lame = parse_lame_info(data[:hdr["frame_length"]], hdr)
            decode_header(int.from_bytes(data[hdr["frame_length"]:hdr["frame_length"] + 4], "big"))
            print(json.dumps({"audio_start": offset, "protection_bit": hdr["protection_bit"], "lame": lame,
                              "profile": list(lame_profile_key(lame))}))
        else:
            print(json.dumps(head_probe(data)))
        return 0
    if cmd == "parse":
        res = parse_file(data)
        res["gains_head"] = list(res.pop("gains")[:40])
        print(json.dumps(res))
        return 0
    raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except Mp3FormatError as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(2)
