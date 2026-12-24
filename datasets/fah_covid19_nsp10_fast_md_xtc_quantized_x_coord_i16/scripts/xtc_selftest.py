"""Self-test for xtc_decode.py against an independent Python port of the
GROMACS xdrfile compressor (xdrfile_compress_coord_float, integer lattice
input). Synthetic frames exercise: run-length small deltas (water-like
triplets and protein-like chains), the first-pair interchange, unchanged-run
flags (persistent run), smallidx increases and decreases, large jumps that break
runs, and the large-integer path (box range > 0xFFFFFF). Exits non-zero on
any mismatch.
"""

from __future__ import annotations

import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xtc_decode as X  # noqa: E402

M = X.MAGICINTS
FIRSTIDX = X.FIRSTIDX
LASTIDX = X.LASTIDX


class BitWriter:
    def __init__(self):
        self.acc = 0
        self.nbits = 0

    def sendbits(self, n, v):
        if v < 0 or v >= (1 << n) and n > 0:
            raise AssertionError(f"value {v} does not fit in {n} bits")
        self.acc = (self.acc << n) | v
        self.nbits += n

    def sendints(self, nbits, sizes, nums):
        # mirror of xdrfile.c sendints for three ints
        tmp = nums[0]
        out = []
        while True:
            out.append(tmp & 0xFF)
            tmp >>= 8
            if tmp == 0:
                break
        for i in (1, 2):
            if nums[i] >= sizes[i] or nums[i] < 0:
                raise AssertionError("major breakdown in sendints")
            tmp = nums[i]
            for b in range(len(out)):
                tmp = out[b] * sizes[i] + tmp
                out[b] = tmp & 0xFF
                tmp >>= 8
            while tmp:
                out.append(tmp & 0xFF)
                tmp >>= 8
        nb = len(out)
        if nbits >= nb * 8:
            for b in out:
                self.sendbits(8, b)
            self.sendbits(nbits - nb * 8, 0)
        else:
            for b in out[:-1]:
                self.sendbits(8, b)
            self.sendbits(nbits - (nb - 1) * 8, out[-1])

    def getbytes(self):
        pad = (-self.nbits) % 8
        total = (self.nbits + pad) // 8
        return (self.acc << pad).to_bytes(total, "big")


def compress(coords_in, natoms):
    """Return (minint, maxint, smallidx, payload) for integer coords."""
    lint = list(coords_in)
    minint = [min(lint[a::3]) for a in range(3)]
    maxint = [max(lint[a::3]) for a in range(3)]
    mindiff = None
    for i in range(1, natoms - 1):
        d = sum(abs(lint[3 * i + a] - lint[3 * i + 3 + a]) for a in range(3))
        mindiff = d if mindiff is None or d < mindiff else mindiff
    sizeint = [maxint[a] - minint[a] + 1 for a in range(3)]
    if (sizeint[0] | sizeint[1] | sizeint[2]) > 0xFFFFFF:
        bitsizeint = [X.sizeofint(s) for s in sizeint]
        bitsize = 0
    else:
        bitsize = X.sizeofints(sizeint)
    smallidx = FIRSTIDX
    while smallidx < LASTIDX and M[smallidx] < mindiff:
        smallidx += 1
    start_smallidx = smallidx
    maxidx = min(LASTIDX - 1, smallidx + 8)  # stay inside the table
    minidx = maxidx - 8
    smaller = M[max(FIRSTIDX, smallidx - 1)] // 2
    smallnum = M[smallidx] // 2
    sizesmall = M[smallidx]
    larger = M[maxidx] // 2
    w = BitWriter()
    prevcoord = [0, 0, 0]
    prevrun = -1
    i = 0
    stats = {"runs": 0, "swaps": 0, "idx_up": 0, "idx_down": 0, "flag0": 0}
    while i < natoms:
        is_small = 0
        t = 3 * i
        if (smallidx < maxidx and i >= 1
                and abs(lint[t] - prevcoord[0]) < larger
                and abs(lint[t + 1] - prevcoord[1]) < larger
                and abs(lint[t + 2] - prevcoord[2]) < larger):
            is_smaller = 1
        elif smallidx > minidx:
            is_smaller = -1
        else:
            is_smaller = 0
        if i + 1 < natoms:
            if (abs(lint[t] - lint[t + 3]) < smallnum
                    and abs(lint[t + 1] - lint[t + 4]) < smallnum
                    and abs(lint[t + 2] - lint[t + 5]) < smallnum):
                for a in range(3):
                    lint[t + a], lint[t + 3 + a] = lint[t + 3 + a], lint[t + a]
                is_small = 1
                stats["swaps"] += 1
        tmp = [lint[t + a] - minint[a] for a in range(3)]
        if bitsize == 0:
            for a in range(3):
                w.sendbits(bitsizeint[a], tmp[a])
        else:
            w.sendints(bitsize, sizeint, tmp)
        prevcoord = lint[t:t + 3]
        i += 1
        run = 0
        tmpcoord = []
        if is_small == 0 and is_smaller == -1:
            is_smaller = 0
        while is_small and run < 8 * 3:
            t = 3 * i
            if is_smaller == -1 and sum((lint[t + a] - prevcoord[a]) ** 2 for a in range(3)) >= smaller * smaller:
                is_smaller = 0
            for a in range(3):
                tmpcoord.append(lint[t + a] - prevcoord[a] + smallnum)
            run += 3
            prevcoord = lint[t:t + 3]
            i += 1
            is_small = 0
            t = 3 * i
            if (i < natoms
                    and abs(lint[t] - prevcoord[0]) < smallnum
                    and abs(lint[t + 1] - prevcoord[1]) < smallnum
                    and abs(lint[t + 2] - prevcoord[2]) < smallnum):
                is_small = 1
        if run != prevrun or is_smaller != 0:
            prevrun = run
            w.sendbits(1, 1)
            w.sendbits(5, run + is_smaller + 1)
        else:
            w.sendbits(1, 0)
            stats["flag0"] += 1
        if run:
            stats["runs"] += 1
        for k in range(0, run, 3):
            w.sendints(smallidx, [sizesmall] * 3, tmpcoord[k:k + 3])
        if is_smaller != 0:
            smallidx += is_smaller
            if is_smaller < 0:
                stats["idx_down"] += 1
                smallnum = smaller
                smaller = M[smallidx - 1] // 2
            else:
                stats["idx_up"] += 1
                smaller = smallnum
                smallnum = M[smallidx] // 2
            sizesmall = M[smallidx]
    return minint, maxint, start_smallidx, w.getbytes(), stats


def make_frame_bytes(coords, natoms, step, time, precision=1000.0):
    minint, maxint, smallidx, payload, stats = compress(coords, natoms)
    box = (7.5, 0.0, 0.0, 0.0, 7.5, 0.0, 3.75, 3.75, 5.3)
    head = X.HEAD.pack(X.MAGIC, natoms, step, time, *box, natoms)
    ch = X.COORD_HEAD.pack(precision, *minint, *maxint, smallidx, len(payload))
    pad = b"\0" * ((-len(payload)) % 4)
    return head + ch + payload + pad, stats


def synth(rng, natoms, mode):
    c = []
    x, y, z = 5000, 5000, 3000
    for i in range(natoms):
        if mode == "water":
            if i % 3 == 0:
                x, y, z = rng.randint(0, 7000), rng.randint(0, 7000), rng.randint(0, 7000)
            else:
                x, y, z = x + rng.randint(-90, 90), y + rng.randint(-90, 90), z + rng.randint(-90, 90)
        elif mode == "chain":
            r = rng.random()
            if r < 0.04:
                step = 900  # occasional long jump breaks runs, lowers smallidx
            elif r < 0.5:
                step = 60
            else:
                step = 140
            x += rng.randint(-step, step)
            y += rng.randint(-step, step)
            z += rng.randint(-step, step)
        elif mode == "large":
            if i % 2 == 0 or i < 2:
                x, y, z = rng.choice((-1, 1)) * (2 ** 24) + rng.randint(-99, 99), rng.randint(-50, 50), rng.randint(0, 2 ** 20)
            else:
                x, y, z = x + rng.randint(-40, 40), y + rng.randint(-40, 40), z + rng.randint(-40, 40)
        elif mode == "dense":
            x += rng.randint(-3, 3)
            y += rng.randint(-3, 3)
            z += rng.randint(-3, 3)
        c += [x, y, z]
    return c


def main():
    rng = random.Random(20261223)
    total = {"runs": 0, "swaps": 0, "idx_up": 0, "idx_down": 0, "flag0": 0}
    frames = []
    expected = []
    step = 0
    for mode in ("water", "chain", "large", "dense", "chain", "water"):
        for natoms in (10, 11, 37, 500, 1866):
            coords = synth(rng, natoms, mode)
            fb, st = make_frame_bytes(coords, natoms, step, step / 250.0)
            for k in total:
                total[k] += st[k]
            frames.append((fb, natoms))
            expected.append(coords)
            step += 5000
    # decode each frame on its own and as one concatenated multi-frame file
    large_frames = 0
    for (fb, natoms), coords in zip(frames, expected):
        got = list(X.iter_frames(fb, natoms))
        h = got[0][0]
        if max(h["maxint"][a] - h["minint"][a] + 1 for a in range(3)) > 0xFFFFFF:
            large_frames += 1
        assert len(got) == 1, "frame count"
        assert got[0][1] == coords, f"round-trip mismatch natoms={natoms}"
    same = [(fb, n) for fb, n in frames if n == 1866]
    blob = b"".join(fb for fb, _ in same)
    exp = [c for (fb, n), c in zip(frames, expected) if n == 1866]
    got = list(X.iter_frames(blob, 1866, 1000.0))
    assert [c for _, c in got] == exp, "multi-frame mismatch"
    # corruption must be detected (truncation / overrun / bad magic)
    bad = 0
    try:
        list(X.iter_frames(blob[:-8], 1866))
    except X.XtcError:
        bad += 1
    try:
        corrupt = bytearray(blob)
        corrupt[0:4] = struct.pack(">i", 1996)
        list(X.iter_frames(bytes(corrupt), 1866))
    except X.XtcError:
        bad += 1
    assert bad == 2, "corruption not detected"
    assert large_frames > 0, "self-test did not exercise the large-integer path"
    for k in ("runs", "swaps", "idx_up", "idx_down", "flag0"):
        assert total[k] > 0, f"self-test did not exercise {k}"
    print(f"xtc_selftest=ok frames={len(frames)} large_int_frames={large_frames} coverage={total}")


if __name__ == "__main__":
    main()
