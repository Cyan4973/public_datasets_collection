"""Pure-stdlib decoder for Bruker TDF frame blobs (TimsCompressionType 2),
returning the per-peak detector intensities.

A frame blob at byte offset Frames.TimsId of analysis.tdf_bin is laid out as

    <u32 blob_size> <u32 num_scans> <zstd frame>

where blob_size counts the 8 header bytes.  The zstd payload decompresses to
4*N bytes stored as four byte planes (all byte-0 values, then all byte-1, ...).
Un-shuffling gives N little-endian u32 words w:

    w[0]                 = num_scans
    w[i+1] // 2, i < S-1 = number of peaks in scan i
    last scan            = total peaks - sum(previous scans)
    w[S:]                = interleaved (tof_delta, intensity) pairs

The intensity words are returned in their native (scan-major) order.  The
TOF deltas are decoded too, but only to check the pair alignment (strictly
positive deltas, absolute TOF below DigitizerNumSamples).

Bruker stores Frames.SummedIntensities and Frames.MaxIntensity scaled by a
per-run constant k relative to the raw words (k ~ 2/3 on this timsTOF SCP,
~0.60 on another SCP).  `derive_scale` estimates k from decoded frames and
`check_overflow` turns every MS1 frame's MaxIntensity into a raw upper bound
so that a uint16 representation is proven lossless for the whole run.
"""

from __future__ import annotations

from array import array
from itertools import accumulate
import struct
import sys

from compression import zstd

ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
U16_LIMIT = 65536
K_RANGE = (0.5, 0.8)
SUM_REL_TOL = 1e-4
MAX_REL_TOL = 1e-3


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
    """Inverse of unshuffle_planes (self-test only)."""
    return b"".join(raw[k::4] for k in range(4))


def words_le(raw: bytes) -> array:
    w = array("I")
    if w.itemsize != 4:
        raise FrameError("platform array('I') is not 32-bit")
    w.frombytes(raw)
    if sys.byteorder != "little":
        w.byteswap()
    return w


def decode_frame(blob: bytes, expected_scans: int, digitizer_samples: int):
    """Return (intensities array('I'), scan_counts list).  Raises FrameError."""
    if len(blob) < 12:
        raise FrameError("frame blob shorter than header")
    size, nscans = struct.unpack_from("<II", blob, 0)
    if size != len(blob):
        raise FrameError(f"blob size field {size} != stored blob length {len(blob)}")
    if nscans != expected_scans:
        raise FrameError(f"blob num_scans {nscans} != Frames.NumScans {expected_scans}")
    if blob[8:12] != ZSTD_MAGIC:
        raise FrameError("frame payload does not start with the zstd magic")
    w = words_le(unshuffle_planes(zstd.decompress(blob[8:size])))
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
    pos = 0
    for c in counts:
        if c:
            seg = deltas[pos : pos + c]
            if min(seg) < 1:
                raise FrameError("non-positive tof delta (pair alignment broken)")
            if sum(seg) - 1 >= digitizer_samples:
                raise FrameError("tof beyond DigitizerNumSamples (pair alignment broken)")
            pos += c
    if total and min(intens) < 1:
        raise FrameError("zero intensity word")
    return intens, counts


def to_u16_le(intens: array) -> bytes:
    """Narrow raw u32 intensities to little-endian uint16; never clips."""
    if len(intens) and max(intens) >= U16_LIMIT:
        raise FrameError(f"intensity {max(intens)} does not fit uint16 (never clipped)")
    out = array("H", intens)
    if out.itemsize != 2:
        raise FrameError("platform array('H') is not 16-bit")
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def derive_scale(decoded: list[tuple[int, int, int, int]]) -> float:
    """decoded: (frame_id, SummedIntensities, MaxIntensity, raw_sum, raw_max).
    Return k = sum(SummedIntensities) / sum(raw); check every frame."""
    tot_s = sum(d[1] for d in decoded)
    tot_r = sum(d[3] for d in decoded)
    if tot_r <= 0:
        raise FrameError("no intensities to derive the scale from")
    k = tot_s / tot_r
    if not (K_RANGE[0] < k < K_RANGE[1]):
        raise FrameError(f"intensity scale k={k:.6f} outside {K_RANGE}")
    for fid, summ, maxi, rsum, rmax in decoded:
        if abs(summ - k * rsum) > 1 + SUM_REL_TOL * summ:
            raise FrameError(f"frame {fid}: SummedIntensities {summ} != k*sum {k * rsum:.1f}")
        if abs(maxi - k * rmax) > 1 + MAX_REL_TOL * maxi:
            raise FrameError(f"frame {fid}: MaxIntensity {maxi} != k*max {k * rmax:.1f}")
    return k


def raw_upper_bound(max_intensity: int, k: float) -> float:
    return (max_intensity + 1 + MAX_REL_TOL * max_intensity) / k


def check_overflow(ms1_max_intensities: list[tuple[int, int]], k: float) -> tuple[int, float]:
    """ms1_max_intensities: (frame_id, MaxIntensity) for EVERY MS1 frame of the
    run.  Fails (never skips) if any frame could hold a raw value >= 65536."""
    worst = max(ms1_max_intensities, key=lambda t: t[1])
    bound = raw_upper_bound(worst[1], k)
    if bound >= U16_LIMIT:
        raise FrameError(
            f"MS1 frame {worst[0]} MaxIntensity {worst[1]} -> raw bound {bound:.0f} >= 65536: "
            "uint16 would overflow; stopping instead of skipping frames"
        )
    return worst[1], bound


def encode_frame(scans: list[list[tuple[int, int]]]) -> bytes:
    """Synthetic TimsCompressionType-2 blob from per-scan (tof, intensity) lists."""
    nscans = len(scans)
    w = array("I", [nscans])
    for s in scans[:-1]:
        w.append(2 * len(s))
    for s in scans:
        prev = -1
        for tof, inten in s:
            w.append(tof - prev)
            w.append(inten)
            prev = tof
    if sys.byteorder != "little":
        w.byteswap()
    payload = zstd.compress(shuffle_planes(w.tobytes()))
    return struct.pack("<II", 8 + len(payload), nscans) + payload


def _expect_fail(fn, what: str) -> None:
    try:
        fn()
    except FrameError:
        return
    raise AssertionError(f"{what} accepted")


def self_test() -> None:
    import random

    rng = random.Random(20261216)
    raw = bytes(range(256)) * 3
    assert unshuffle_planes(shuffle_planes(raw)) == raw
    assert shuffle_planes(bytes([1, 2, 3, 4, 5, 6, 7, 8])) == bytes([1, 5, 2, 6, 3, 7, 4, 8])
    for trial in range(25):
        nscans = rng.randint(1, 60)
        scans = []
        for _ in range(nscans):
            c = rng.choice([0, 0, 1, rng.randint(2, 300)])
            tofs = sorted(rng.sample(range(0, 396769), c))
            scans.append([(t, rng.choice([9, 10, rng.randint(9, 3000), rng.randint(9, 65535)])) for t in tofs])
        if trial == 0:
            scans[0] = [(0, 1), (1, 255), (2, 256), (396768, 65535)]
        intens, counts = decode_frame(encode_frame(scans), nscans, 396769)
        expect = [i for s in scans for _, i in s]
        assert list(intens) == expect, trial
        assert counts == [len(s) for s in scans]
        le = to_u16_le(intens)
        assert le == b"".join(struct.pack("<H", v) for v in expect)
    _expect_fail(lambda: to_u16_le(decode_frame(encode_frame([[(5, 65536)]]), 1, 396769)[0]), "u16 overflow")
    _expect_fail(lambda: decode_frame(encode_frame([[(5, 1), (5, 2)]]), 1, 396769), "zero tof delta")
    _expect_fail(lambda: decode_frame(encode_frame([[(396769, 1)]]), 1, 396769), "out-of-range tof")
    _expect_fail(lambda: decode_frame(encode_frame([[(3, 0)]]), 1, 396769), "zero intensity")
    _expect_fail(lambda: decode_frame(encode_frame([[(3, 1)], [(4, 1)]]), 3, 396769), "scan-count mismatch")
    blob = bytearray(encode_frame([[(3, 7)]]))
    blob[0] += 1
    _expect_fail(lambda: decode_frame(bytes(blob), 1, 396769), "bad size field")
    # scale derivation and overflow guard
    k = 0.666737
    dec = []
    for fid in range(20):
        rs, rm = rng.randint(1000, 10**7), rng.randint(100, 30000)
        dec.append((fid, round(k * rs), round(k * rm), rs, rm))
    assert abs(derive_scale(dec) - k) < 1e-5
    bad = list(dec)
    bad[3] = (3, dec[3][1] + 5000, dec[3][2], dec[3][3], dec[3][4])
    _expect_fail(lambda: derive_scale(bad), "inconsistent SummedIntensities")
    _expect_fail(lambda: derive_scale([(0, 10**6, 100, 10**6, 150)]), "k outside range")
    check_overflow([(1, 17825), (2, 40)], k)
    _expect_fail(lambda: check_overflow([(1, 17825), (2, 44000)], k), "overflowing MaxIntensity")
    print("tdf_intensity self-test ok")


if __name__ == "__main__":
    self_test()
