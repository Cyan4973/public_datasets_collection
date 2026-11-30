#!/usr/bin/env python3
"""Pure-stdlib chunk walker for Sony Wave64 (.w64) and RIFF/WAVE files.

Only what this recipe needs: locate the single 'fmt ' and 'data' chunks,
validate the format block, and report the byte range of the data payload.

Wave64 layout (Sony Pictures Digital, 2003):
  file header: 16-byte 'riff' GUID, uint64 LE size of the whole file
  (including this 24-byte header), 16-byte 'wave' GUID.
  each chunk: 16-byte GUID, uint64 LE size *including* the 24-byte chunk
  header, payload; the next chunk starts at the next 8-byte boundary.
RIFF/WAVE layout:
  'RIFF', uint32 LE size of the rest of the file, 'WAVE'; each chunk is a
  FourCC, uint32 LE payload size (header excluded), payload, pad byte when
  the payload size is odd. JUNK/bext/acid/LIST chunks are skipped.

Run `python3 wavecodec.py selftest` to exercise both layouts on synthetic
files.
"""
from __future__ import annotations

import struct
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

W64_GUID_TAIL = bytes.fromhex("f3acd3118cd100c04f8edb8a")
W64_RIFF_GUID = bytes.fromhex("726966662e91cf11a5d628db04c10000")
W64_WAVE_GUID = b"wave" + W64_GUID_TAIL
W64_FMT_GUID = b"fmt " + W64_GUID_TAIL
W64_DATA_GUID = b"data" + W64_GUID_TAIL

WAVE_FORMAT_IEEE_FLOAT = 3


class WaveError(ValueError):
    pass


@dataclass
class WaveInfo:
    container: str  # "w64" or "riff"
    file_size: int
    format_tag: int
    channels: int
    sample_rate: int
    byte_rate: int
    block_align: int
    bits_per_sample: int
    data_offset: int
    data_size: int
    chunk_ids: list


def _walk_w64(fh, file_size: int) -> WaveInfo:
    fh.seek(0)
    header = fh.read(40)
    if len(header) < 40:
        raise WaveError("w64: truncated file header")
    if header[:16] != W64_RIFF_GUID:
        raise WaveError("w64: bad riff GUID")
    riff_size = struct.unpack_from("<Q", header, 16)[0]
    if riff_size != file_size:
        raise WaveError(f"w64: riff size {riff_size} != file size {file_size}")
    if header[24:40] != W64_WAVE_GUID:
        raise WaveError("w64: bad wave GUID")
    offset = 40
    fmt = None
    data = None
    chunk_ids = []
    while offset < file_size:
        if file_size - offset < 24:
            raise WaveError(f"w64: {file_size - offset} trailing bytes at {offset} cannot hold a chunk header")
        fh.seek(offset)
        chunk_header = fh.read(24)
        guid = chunk_header[:16]
        size = struct.unpack_from("<Q", chunk_header, 16)[0]
        if size < 24:
            raise WaveError(f"w64: chunk size {size} < 24 at {offset}")
        if offset + size > file_size:
            raise WaveError(f"w64: chunk at {offset} (size {size}) overruns file size {file_size}")
        name = guid[:4].decode("latin-1") if guid[4:] == W64_GUID_TAIL else guid.hex()
        chunk_ids.append(name)
        if guid == W64_FMT_GUID:
            if fmt is not None:
                raise WaveError("w64: duplicate fmt chunk")
            fmt = fh.read(size - 24)
        elif guid == W64_DATA_GUID:
            if data is not None:
                raise WaveError("w64: duplicate data chunk")
            data = (offset + 24, size - 24)
        offset += (size + 7) // 8 * 8
    if offset != file_size:
        # The final chunk may legally end unpadded at EOF.
        if offset - file_size >= 8:
            raise WaveError(f"w64: walk ended at {offset} beyond file size {file_size}")
    return _finish("w64", file_size, fmt, data, chunk_ids)


def _walk_riff(fh, file_size: int) -> WaveInfo:
    fh.seek(0)
    header = fh.read(12)
    if len(header) < 12 or header[:4] != b"RIFF" or header[8:12] != b"WAVE":
        raise WaveError("riff: bad RIFF/WAVE header")
    riff_size = struct.unpack_from("<I", header, 4)[0]
    if riff_size + 8 != file_size:
        raise WaveError(f"riff: RIFF size {riff_size}+8 != file size {file_size}")
    offset = 12
    fmt = None
    data = None
    chunk_ids = []
    while offset < file_size:
        if file_size - offset < 8:
            raise WaveError(f"riff: {file_size - offset} trailing bytes at {offset}")
        fh.seek(offset)
        chunk_header = fh.read(8)
        cid = chunk_header[:4]
        size = struct.unpack_from("<I", chunk_header, 4)[0]
        if offset + 8 + size > file_size:
            raise WaveError(f"riff: chunk {cid!r} at {offset} (size {size}) overruns file")
        chunk_ids.append(cid.decode("latin-1"))
        if cid == b"ds64":
            raise WaveError("riff: RF64 ds64 chunk not supported")
        if cid == b"fmt ":
            if fmt is not None:
                raise WaveError("riff: duplicate fmt chunk")
            fmt = fh.read(size)
        elif cid == b"data":
            if data is not None:
                raise WaveError("riff: duplicate data chunk")
            data = (offset + 8, size)
        offset += 8 + size + (size & 1)
    if offset not in (file_size, file_size + 1):
        raise WaveError(f"riff: walk ended at {offset}, file size {file_size}")
    return _finish("riff", file_size, fmt, data, chunk_ids)


def _finish(container, file_size, fmt, data, chunk_ids) -> WaveInfo:
    if fmt is None:
        raise WaveError(f"{container}: no fmt chunk")
    if data is None:
        raise WaveError(f"{container}: no data chunk")
    if len(fmt) < 16:
        raise WaveError(f"{container}: fmt chunk too short ({len(fmt)} bytes)")
    tag, channels, rate, byte_rate, block_align, bits = struct.unpack_from("<HHIIHH", fmt, 0)
    return WaveInfo(
        container=container,
        file_size=file_size,
        format_tag=tag,
        channels=channels,
        sample_rate=rate,
        byte_rate=byte_rate,
        block_align=block_align,
        bits_per_sample=bits,
        data_offset=data[0],
        data_size=data[1],
        chunk_ids=chunk_ids,
    )


def parse(path: Path) -> WaveInfo:
    path = Path(path)
    file_size = path.stat().st_size
    with path.open("rb") as fh:
        magic = fh.read(16)
        if magic == W64_RIFF_GUID:
            return _walk_w64(fh, file_size)
        if magic[:4] == b"RIFF":
            return _walk_riff(fh, file_size)
    raise WaveError(f"{path.name}: neither Wave64 nor RIFF/WAVE")


def require_float32_mono_192k(info: WaveInfo, name: str) -> None:
    """The recipe's single admissible regime; anything else is fatal."""
    problems = []
    if info.format_tag != WAVE_FORMAT_IEEE_FLOAT:
        problems.append(f"format tag {info.format_tag} != 3 (IEEE float)")
    if info.channels != 1:
        problems.append(f"channels {info.channels} != 1")
    if info.sample_rate != 192000:
        problems.append(f"sample rate {info.sample_rate} != 192000")
    if info.bits_per_sample != 32:
        problems.append(f"bits per sample {info.bits_per_sample} != 32")
    if info.block_align != 4 or info.byte_rate != 768000:
        problems.append(f"block_align/byte_rate {info.block_align}/{info.byte_rate} != 4/768000")
    if info.data_size <= 0 or info.data_size % 4:
        problems.append(f"data size {info.data_size} is not a positive multiple of 4")
    if problems:
        raise WaveError(f"{name}: " + "; ".join(problems))


# ----------------------------------------------------------------- self-test

def _fmt_block(tag=3, channels=1, rate=192000, bits=32, extra=b"\x00\x00"):
    align = channels * bits // 8
    return struct.pack("<HHIIHH", tag, channels, rate, rate * align, align, bits) + extra


def _w64_chunk(fourcc: bytes, payload: bytes) -> bytes:
    size = 24 + len(payload)
    raw = fourcc + W64_GUID_TAIL + struct.pack("<Q", size) + payload
    return raw + b"\x00" * ((-size) % 8)


def _make_w64(chunks: list) -> bytes:
    body = b"".join(chunks)
    total = 40 + len(body)
    return W64_RIFF_GUID + struct.pack("<Q", total) + W64_WAVE_GUID + body


def _riff_chunk(fourcc: bytes, payload: bytes) -> bytes:
    return fourcc + struct.pack("<I", len(payload)) + payload + (b"\x00" if len(payload) & 1 else b"")


def _make_riff(chunks: list) -> bytes:
    body = b"WAVE" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def selftest() -> None:
    samples = struct.pack("<7f", 0.25, -0.5, 1e-7, -3.0e-5, 0.0, 0.999, -1.25)
    with tempfile.TemporaryDirectory(prefix="wavecodec_selftest_") as tmp:
        tmp = Path(tmp)

        def check(raw: bytes, name: str, container: str, fmt_ok: bool = True):
            path = tmp / name
            path.write_bytes(raw)
            info = parse(path)
            assert info.container == container, (name, info.container)
            with path.open("rb") as fh:
                fh.seek(info.data_offset)
                payload = fh.read(info.data_size)
            assert payload == samples, (name, payload)
            if fmt_ok:
                require_float32_mono_192k(info, name)
            return info

        def must_fail(raw: bytes, name: str, regime: bool = False):
            path = tmp / name
            path.write_bytes(raw)
            try:
                info = parse(path)
                if regime:
                    require_float32_mono_192k(info, name)
            except WaveError:
                return
            raise AssertionError(f"{name}: expected WaveError")

        # Wave64: fmt (48-byte chunk: 18-byte WAVEFORMATEX, padded), bext with
        # unaligned size, data whose 28-byte payload leaves a 4-byte pad, and a
        # trailing LIST-like chunk, as in the Edwards uploads.
        bext = b"description".ljust(602, b"\x00")
        list_payload = b"INFOIART\x08\x00\x00\x00Shinran\x00"
        w64 = _make_w64([
            _w64_chunk(b"fmt ", _fmt_block()),
            _w64_chunk(b"bext", bext),
            _w64_chunk(b"data", samples),
            _w64_chunk(b"list", list_payload),
        ])
        info = check(w64, "a.w64", "w64")
        assert info.chunk_ids == ["fmt ", "bext", "data", "list"], info.chunk_ids
        # Wave64 without bext, data as last chunk ending unpadded at EOF.
        raw = _make_w64([_w64_chunk(b"fmt ", _fmt_block())])
        size = 24 + len(samples)
        tail = b"data" + W64_GUID_TAIL + struct.pack("<Q", size) + samples
        body = raw[40:] + tail
        raw = W64_RIFF_GUID + struct.pack("<Q", 40 + len(body)) + W64_WAVE_GUID + body
        check(raw, "b.w64", "w64")
        # RIFF/WAVE with JUNK, 18-byte fmt, odd-sized bext (pad byte), data,
        # and a trailing acid chunk, as in buddhistpsalms_05_shinran.WAV.
        riff = _make_riff([
            _riff_chunk(b"JUNK", b"\x00" * 28),
            _riff_chunk(b"fmt ", _fmt_block()),
            _riff_chunk(b"bext", b"x" * 611),
            _riff_chunk(b"data", samples),
            _riff_chunk(b"acid", b"\x00" * 24),
        ])
        info = check(riff, "c.wav", "riff")
        assert info.chunk_ids == ["JUNK", "fmt ", "bext", "data", "acid"], info.chunk_ids

        # Regime rejections: PCM tag, stereo, 24-bit, 96 kHz.
        for label, block in [
            ("pcm", _fmt_block(tag=1)),
            ("stereo", _fmt_block(channels=2)),
            ("bits24", _fmt_block(bits=24)),
            ("rate96k", _fmt_block(rate=96000)),
        ]:
            must_fail(_make_w64([_w64_chunk(b"fmt ", block), _w64_chunk(b"data", samples)]), f"{label}.w64", regime=True)
            must_fail(_make_riff([_riff_chunk(b"fmt ", block), _riff_chunk(b"data", samples)]), f"{label}.wav", regime=True)
        # Structural rejections.
        must_fail(w64[:-3], "truncated.w64")
        must_fail(riff[:-3], "truncated.wav")
        must_fail(_make_w64([_w64_chunk(b"fmt ", _fmt_block())]), "nodata.w64")
        must_fail(_make_riff([_riff_chunk(b"data", samples)]), "nofmt.wav")
        bad = bytearray(w64)
        struct.pack_into("<Q", bad, 16, len(w64) + 8)
        must_fail(bytes(bad), "badsize.w64")
        must_fail(b"\x00" * 64, "garbage.bin")
    print("wavecodec selftest ok: w64 (fmt/bext/data/list, unpadded tail), riff (JUNK/odd bext/data/acid), 8 regime and 6 structural rejections")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "selftest":
        selftest()
    elif len(sys.argv) >= 3 and sys.argv[1] == "info":
        for arg in sys.argv[2:]:
            print(arg, parse(Path(arg)))
    else:
        raise SystemExit("usage: wavecodec.py selftest | info FILE...")
