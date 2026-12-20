#!/usr/bin/env python3
"""Synthetic self-test of both side-info readers (run by build.sh and verify.sh).

Builds MPEG-2 Layer III 64 kbit/s 22050 Hz mono files from scratch with known
global_gain values and checks that both independent readers recover them
exactly, across: ID3v2.3, ID3v2.4 with footer flag, zero padding after the tag,
LAME Info frame, CRC-protected frames, padded/unpadded frames, trailing
APEv2 + ID3v1 tags, an oversized (UTF-8-inflated, 129-byte) ID3v1 tail as
written by the archive's tagger, and rejection of stereo / wrong-bitrate / truncated files.
"""
from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mp3_side_info as m  # noqa: E402
import verify_side_info as v  # noqa: E402


class BitWriter:
    def __init__(self) -> None:
        self.bits: list[int] = []

    def write(self, value: int, n: int) -> None:
        for i in range(n - 1, -1, -1):
            self.bits.append((value >> i) & 1)

    def tobytes(self) -> bytes:
        bits = self.bits + [0] * (-len(self.bits) % 8)
        return bytes(int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8))


def header(protected: bool, pad: int, mode: int = 3, bitrate_index: int = 8) -> bytes:
    h = 0xFFE00000 | (2 << 19) | (1 << 17) | ((0 if protected else 1) << 16)
    h |= (bitrate_index << 12) | (0 << 10) | (pad << 9) | (mode << 6) | (1 << 2)
    return h.to_bytes(4, "big")


def side_info(rng: random.Random, gain: int) -> bytes:
    w = BitWriter()
    w.write(rng.randrange(256), 8)      # main_data_begin
    w.write(rng.randrange(2), 1)        # private
    w.write(rng.randrange(4096), 12)    # part2_3_length
    w.write(rng.randrange(289), 9)      # big_values
    w.write(gain, 8)                    # global_gain
    w.write(rng.randrange(512), 9)      # scalefac_compress
    ws = rng.randrange(2)
    w.write(ws, 1)
    if ws:
        w.write(rng.randrange(1, 4), 2)
        w.write(rng.randrange(2), 1)
        w.write(rng.randrange(1024), 10)
        w.write(rng.randrange(512), 9)
    else:
        w.write(rng.randrange(1 << 15), 15)
        w.write(rng.randrange(16), 4)
        w.write(rng.randrange(8), 3)
    w.write(rng.randrange(4), 2)
    out = w.tobytes()
    assert len(out) == 9
    return out


def frame(rng: random.Random, gain: int, protected: bool, pad: int, mode: int = 3, bri: int = 8) -> bytes:
    body = header(protected, pad, mode, bri) + (b"\x12\x34" if protected else b"") + side_info(rng, gain)
    return body + bytes(rng.randrange(256) for _ in range(208 + pad - len(body)))


def info_frame(protected: bool, n_frames: int, n_bytes: int) -> bytes:
    body = header(protected, 0) + (b"\0\0" if protected else b"") + b"\0" * 9
    body += b"Info" + struct.pack(">III", 15, n_frames, n_bytes) + bytes(range(100)) + struct.pack(">I", 0)
    lame = b"LAME3.99r" + bytes([0x01, 110]) + b"\0" * 8 + bytes([20, 64, 0x24, 0x03, 0x00, 66, 0, 0, 64])
    lame += struct.pack(">I", n_bytes) + b"\0\0\0\0"
    body += lame
    return body + b"\0" * (208 - len(body))


def syncsafe(n: int) -> bytes:
    return bytes([(n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127])


def make_file(seed: int, n: int, protected: bool, id3: str, trailing: bool) -> tuple[bytes, bytes]:
    rng = random.Random(seed)
    gains = bytes(rng.choice([0, 1, 210, 255] + list(range(90, 190))) for _ in range(n))
    frames = b"".join(frame(rng, g, protected, rng.randrange(2)) for g in gains)
    audio = info_frame(protected, n, 0) + frames
    audio = info_frame(protected, n, len(audio)) + frames
    if id3 == "v23":
        body = b"TIT2" + struct.pack(">I", 5) + b"\0\0\0abcd" + b"\0" * 20
        tag = b"ID3\x03\x00\x00" + syncsafe(len(body)) + body
    else:
        body = b"TIT2" + syncsafe(5) + b"\0\0\0abcd"
        tag = b"ID3\x04\x00\x10" + syncsafe(len(body)) + body + b"3DI\x04\x00\x10" + syncsafe(len(body)) + b"\0\0\0"
    data = tag + audio
    if trailing:
        items = b"\x05\0\0\0\0\0\0\0Title\0hello"
        # APEv2: bit 31 = tag contains a header, bit 29 = this block is the header.
        ape = b"APETAGEX" + struct.pack("<IIII", 2000, len(items) + 32, 1, 0xA0000000) + b"\0" * 8
        apef = b"APETAGEX" + struct.pack("<IIII", 2000, len(items) + 32, 1, 0x80000000) + b"\0" * 8
        data += ape + items + apef + b"TAG" + b"\0" * 125
    elif trailing is None:
        # Oversized ID3v1 as written by the archive's tagger (UTF-8 in 30-byte fields).
        # 3 + title 30 + artist 31 (30 chars, 'ō' is 2 bytes) + album 30 + year 4 + comment 28 + 0,track,genre = 129
        tag = b"TAG" + b"01 - Intro".ljust(30, b"\0") + "Matsuo Bashō".encode().ljust(31, b"\0")
        tag += b"Basho".ljust(30, b"\0") + b"\0" * 4 + b"https://archive.org/details/" + b"\x00\x01e"
        assert len(tag) == 129
        data += tag
    return data, gains


def expect_fail(data: bytes, what: str) -> None:
    for fn in (lambda d: m.parse_file(d), lambda d: v.extract(d)):
        try:
            fn(data)
        except (m.Mp3FormatError, v.VerifyError):
            continue
        raise SystemExit(f"selftest: {what} was not rejected")


def main() -> int:
    cases = 0
    for seed, (protected, id3, trailing) in enumerate(
        [(False, "v23", False), (False, "v24", True), (True, "v23", True), (True, "v24", False), (False, "v23", None)]
    ):
        data, gains = make_file(seed, 500 + seed * 37, protected, id3, trailing)
        res = m.parse_file(data)
        got, info = v.extract(data)
        assert res["gains"] == gains, f"build reader mismatch case {seed}"
        assert got == gains, f"verify reader mismatch case {seed}"
        assert res["lame"]["encoder"] == "LAME3.99r" and info["encoder"] == "LAME3.99r"
        assert res["lame"]["xing_frames"] == len(gains) == info["frames"]
        assert res["lame"]["xing_bytes"] == res["audio_end"] - res["audio_start"] == info["bytes"] == info["audio_bytes"]
        assert res["lame"]["encoder_delay"] == 576
        assert res["crc_frames"] == (len(gains) if protected else 0)
        if trailing is None:
            assert len(data) - res["audio_end"] == 129 == info["oversized_id3v1"], "oversized ID3v1 not stripped"
        cases += 1
    rng = random.Random(99)
    base, _ = make_file(7, 50, False, "v23", False)
    start, _ = m.skip_id3v2(base)
    expect_fail(base[:start + 208 * 3] + frame(rng, 100, False, 0, mode=1) + base[start + 208 * 3:], "stereo frame")
    expect_fail(base[:start + 208 * 3] + frame(rng, 100, False, 0, bri=9) + base[start + 208 * 3:], "80 kbit/s frame")
    expect_fail(base[:-50], "truncated final frame")
    expect_fail(base[:start + 300] + b"\x00" + base[start + 300:], "desynchronised stream")
    print(f"selftest ok: {cases} round-trip cases, 4 rejection cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
