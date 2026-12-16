"""Pure-stdlib decoder for Bruker TDF frame blobs (TimsCompressionType 2).

A frame blob at byte offset Frames.TimsId of analysis.tdf_bin is laid out as

    <u32 blob_size> <u32 num_scans> <zstd frame>

where blob_size counts the 8 header bytes.  The zstd payload decompresses to
4*N bytes stored as four byte planes (all byte-0 values, then all byte-1, ...).
Un-shuffling gives N little-endian u32 words w:

    w[0]                 = num_scans (not used for decoding, but checked)
    w[i+1] // 2, i < S-1 = number of peaks in scan i
    last scan            = total peaks - sum(previous scans)
    w[S:]                = interleaved (tof_delta, intensity) pairs

Within each scan the absolute TOF index is the running sum of tof_delta minus
one (the first TOF is delta-1, later TOFs are prev+delta).  This module checks
every decoded frame for internal consistency; callers additionally compare the
peak total with Frames.NumPeaks and the range with DigitizerNumSamples.
"""

from __future__ import annotations

from array import array
from itertools import accumulate
import struct
import sys

from compression import zstd

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


class FrameError(ValueError):
    pass


def unshuffle_planes(dec: bytes) -> bytes:
    """Undo the 4-plane byte shuffle: out[4j+k] = dec[k*N + j]."""
    if len(dec) % 4:
        raise FrameError(f"decompressed length {len(dec)} is not a multiple of 4")
    n = len(dec) // 4
    out = bytearray(len(dec))
    for k in range(4):
        out[k::4] = dec[k * n : (k + 1) * n]
    return bytes(out)


def shuffle_planes(raw: bytes) -> bytes:
    """Inverse of unshuffle_planes (used only by the self-test)."""
    n = len(raw) // 4
    return b"".join(raw[k::4] for k in range(4))


def words_le(raw: bytes) -> array:
    w = array("I")
    if w.itemsize != 4:
        raise FrameError("platform array('I') is not 32-bit")
    w.frombytes(raw)
    if sys.byteorder != "little":
        w.byteswap()
    return w


def blob_header(blob: bytes) -> tuple[int, int]:
    if len(blob) < 12:
        raise FrameError("frame blob shorter than header")
    size, nscans = struct.unpack_from("<II", blob, 0)
    return size, nscans


def decode_frame(blob: bytes, expected_scans: int, digitizer_samples: int):
    """Return (tof array('I'), scan_counts list, intensity_max).

    Raises FrameError on any structural inconsistency.
    """
    size, nscans = blob_header(blob)
    if size != len(blob):
        raise FrameError(f"blob size field {size} != stored blob length {len(blob)}")
    if nscans != expected_scans:
        raise FrameError(f"blob num_scans {nscans} != Frames.NumScans {expected_scans}")
    if blob[8:12] != ZSTD_MAGIC:
        raise FrameError("frame payload does not start with the zstd magic")
    dec = zstd.decompress(blob[8:size])
    w = words_le(unshuffle_planes(dec))
    n = len(w)
    if n < nscans or (n - nscans) % 2:
        raise FrameError(f"word count {n} inconsistent with {nscans} scans")
    total = (n - nscans) // 2
    if w[0] != nscans:
        raise FrameError(f"first word {w[0]} != num_scans {nscans}")
    counts = []
    acc = 0
    for i in range(nscans - 1):
        v = w[i + 1]
        if v & 1:
            raise FrameError(f"odd scan-size word {v} at scan {i}")
        counts.append(v // 2)
        acc += v // 2
    last = total - acc
    if last < 0:
        raise FrameError(f"scan counts exceed total peaks ({acc} > {total})")
    counts.append(last)
    deltas = w[nscans::2]
    intens = w[nscans + 1 :: 2]
    tofs = array("I")
    pos = 0
    for c in counts:
        if c:
            seg = deltas[pos : pos + c]
            if min(seg) < 1:
                raise FrameError("non-positive tof delta (TOF not strictly ascending within scan)")
            run = list(accumulate(seg))
            last_tof = run[-1] - 1
            if last_tof >= digitizer_samples:
                raise FrameError(f"tof {last_tof} >= DigitizerNumSamples {digitizer_samples}")
            tofs.extend(t - 1 for t in run)
            pos += c
    if len(tofs) != total:
        raise FrameError("decoded peak count mismatch")
    imax = max(intens) if total else 0
    return tofs, counts, imax


def tof_bytes_le(tofs: array) -> bytes:
    if sys.byteorder != "little":
        t = array("I", tofs)
        t.byteswap()
        return t.tobytes()
    return tofs.tobytes()


def encode_frame(scans: list[list[tuple[int, int]]]) -> bytes:
    """Build a synthetic TimsCompressionType-2 blob from per-scan (tof, intensity)
    lists (self-test only)."""
    nscans = len(scans)
    total = sum(len(s) for s in scans)
    w = array("I", [nscans])
    for s in scans[:-1]:
        w.append(2 * len(s))
    for s in scans:
        prev = -1
        for tof, inten in s:
            w.append(tof - prev)
            w.append(inten)
            prev = tof
    assert len(w) == nscans + 2 * total
    raw = w.tobytes() if sys.byteorder == "little" else (lambda a: (a.byteswap(), a.tobytes())[1])(array("I", w))
    payload = zstd.compress(shuffle_planes(raw))
    return struct.pack("<II", 8 + len(payload), nscans) + payload


def self_test() -> None:
    import random

    rng = random.Random(20261216)
    # byte-plane unshuffle on a known pattern
    raw = bytes(range(256)) * 3
    assert unshuffle_planes(shuffle_planes(raw)) == raw
    planes = shuffle_planes(bytes([1, 2, 3, 4, 5, 6, 7, 8]))
    assert planes == bytes([1, 5, 2, 6, 3, 7, 4, 8]), planes
    assert unshuffle_planes(bytes([1, 5, 2, 6, 3, 7, 4, 8])) == bytes([1, 2, 3, 4, 5, 6, 7, 8])
    for trial in range(20):
        nscans = rng.randint(1, 50)
        scans = []
        for _ in range(nscans):
            c = rng.choice([0, 0, 1, rng.randint(2, 300)])
            tofs = sorted(rng.sample(range(0, 270360), c))
            scans.append([(t, rng.randint(1, 5000)) for t in tofs])
        if trial == 0:
            scans[0] = [(0, 9), (1, 10), (270359, 11)]  # boundary tofs
        blob = encode_frame(scans)
        tofs, counts, imax = decode_frame(blob, nscans, 270360)
        expect = [t for s in scans for t, _ in s]
        assert list(tofs) == expect, trial
        assert counts == [len(s) for s in scans]
        assert imax == max([i for s in scans for _, i in s] or [0])
    # corruption is rejected
    bad = [[(5, 1), (5, 2)]]
    try:
        decode_frame(encode_frame(bad), 1, 270360)
        raise AssertionError("duplicate tof accepted")
    except FrameError:
        pass
    try:
        decode_frame(encode_frame([[(270360, 1)]]), 1, 270360)
        raise AssertionError("out-of-range tof accepted")
    except FrameError:
        pass
    blob = encode_frame([[(3, 1)], [(4, 1)]])
    try:
        decode_frame(blob, 3, 270360)
        raise AssertionError("scan-count mismatch accepted")
    except FrameError:
        pass
    print("tdf_tof self-test ok")


if __name__ == "__main__":
    self_test()
