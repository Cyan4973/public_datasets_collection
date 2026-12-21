#!/usr/bin/env python3
"""Self-test of spk_rover.py on synthetic DAF/SPK files in both byte orders.

Builds kernels with a two-record summary chain (29 decoy segments plus a
rover type-9 track of 250 states, either as one segment, whose epoch
directory has two entries, or split into four abutting segments that share
their boundary states and are listed latest first, as SPKMERGE does), decodes
them, checks that x and epochs round-trip bit-exactly in time order with the
boundary duplicates kept, and checks that corrupted variants are rejected.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_rover as spk  # noqa: E402


def type9_words(states: list[float], epochs: list[float]) -> list[float]:
    n = len(epochs)
    ndir = (n - 1) // 100
    return states + epochs + [epochs[100 * (k + 1) - 1] for k in range(ndir)] + [1.0, float(n)]


def make_kernel(endian: str, rover: str, n: int = 250, n_decoys: int = 29, extra_rover_seg: bool = False,
                bad_n: bool = False, bad_epoch: bool = False, split: tuple[int, ...] = (),
                gap: bool = False) -> tuple[bytes, list[float], list[float]]:
    fmt = b"BIG-IEEE" if endian == ">" else b"LTL-IEEE"
    target = spk.ROVER_TARGET[rover]
    # x values on a 1e-10 lattice with repeated stop states
    xs = []
    for i in range(n):
        xs.append(-2487.1711795150 + (i // 2) * 0.0000500812 if rover == "msl" else 701.3831234567 + (i // 2) * 1.234e-5)
    epochs = [6.0e8 + 37.5 * i for i in range(n)]
    states = []
    for i in range(n):
        states += [xs[i], 1000.0 + i * 1e-4, -300.0 - i * 1e-4, 0.0, 0.0, 0.0]
    # rover track split into abutting segments that share their boundary state
    cuts = [0, *split, n - 1]
    rover_segs = []  # (et pair, words), time order
    for a, b in zip(cuts, cuts[1:]):
        words = type9_words(states[6 * a : 6 * (b + 1)], epochs[a : b + 1])
        rover_segs.append(((epochs[a], epochs[b]), words))
    if gap and len(rover_segs) > 1:
        (e0, e1), w = rover_segs[1]
        rover_segs[1] = ((e0 + 1.0, e1), w)
    if bad_n:
        rover_segs[0][1][-1] += 1.0
    if bad_epoch:
        w = rover_segs[0][1]
        k = int(w[-1])
        w[6 * k + 10], w[6 * k + 11] = w[6 * k + 11], w[6 * k + 10]
    # expected native concatenation (boundary states duplicated)
    xs_cat, ep_cat = [], []
    for a, b in zip(cuts, cuts[1:]):
        xs_cat += xs[a : b + 1]
        ep_cat += epochs[a : b + 1]

    # records: 1 file record, 2 comment, 3-4 summary, 5-6 names, data from 7
    data_start_word = 6 * 128 + 1
    decoy = [float(i) for i in range(20)]
    segments = []  # (summary tuple, words)
    word = data_start_word
    nrov = len(rover_segs)
    nsegs = n_decoys + nrov + (1 if extra_rover_seg else 0)
    rover_pos = 17  # rover segments listed latest first, as SPKMERGE does
    for k in range(nsegs):
        if rover_pos <= k < rover_pos + nrov:
            et, words = rover_segs[nrov - 1 - (k - rover_pos)]
            ids = (target, 499, 10014, 9)
        elif extra_rover_seg and k == nsegs - 1:
            words = decoy
            ids = (target, 399, 1, 2)
            et = (0.0, 1.0)
        else:
            words = decoy
            ids = (-76000 - k, -76, 1, 8)
            et = (0.0, 1.0)
        segments.append((et, ids, word, word + len(words) - 1, words))
        word += len(words)
    data = b"".join(struct.pack(endian + f"{len(s[4])}d", *s[4]) for s in segments)
    free = word

    def summary_record(chunk, nxt, prv):
        rec = struct.pack(endian + "3d", float(nxt), float(prv), float(len(chunk)))
        for et, ids, a, b, _ in chunk:
            rec += struct.pack(endian + "2d6i", et[0], et[1], ids[0], ids[1], ids[2], ids[3], a, b)
        return rec.ljust(1024, b"\0")

    first, second = segments[:25], segments[25:]
    rec3 = summary_record(first, 5 if second else 0, 0)
    rec5 = summary_record(second, 0, 3) if second else b"\0" * 1024
    filerec = bytearray(1024)
    filerec[0:8] = b"DAF/SPK "
    filerec[8:16] = struct.pack(endian + "ii", 2, 6)
    filerec[16:76] = b"SYNTHETIC ROVER SPK".ljust(60)
    filerec[76:88] = struct.pack(endian + "iii", 3, 5 if second else 3, free)
    filerec[88:96] = fmt
    ftp = b"FTPSTR:\r:\n:\r\n:\r\x00:\x81:\x10\xce:ENDFTP"
    filerec[699 : 699 + len(ftp)] = ftp
    blob = bytes(filerec) + b"\0" * 1024 + rec3 + b" " * 1024 + rec5 + b" " * 1024 + data
    pad = (-len(blob)) % 1024
    return blob + b"\0" * pad, xs_cat, ep_cat


def expect_fail(label: str, fn) -> None:
    try:
        fn()
    except spk.SPKError:
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def decode_all(blob: bytes, rover: str) -> tuple[bytes, bytes, list[dict], int]:
    header, summaries = spk.read_kernel(blob)
    segs = spk.select_rover_segments(summaries, rover)
    xb, eb = b"", b""
    for seg in segs:
        dec = spk.decode_type9(blob, seg, header["endian"])
        assert dec["degree"] == 1
        assert all(v == 0.0 for i, v in enumerate(dec["states"]) if i % 6 >= 3)
        assert list(dec["states"][0::6]) == list(struct.unpack(f"<{dec['n']}d", spk.x_bytes_le(blob, seg, header["endian"], dec["n"])))
        xb += spk.x_bytes_le(blob, seg, header["endian"], dec["n"])
        eb += spk.epoch_bytes_le(blob, seg, header["endian"], dec["n"])
    return xb, eb, summaries, len(segs)


def run_one(endian: str, rover: str) -> None:
    for split, nseg in (((), 1), ((40, 130, 199), 4)):
        blob, xs, epochs = make_kernel(endian, rover, split=split)
        header, _ = spk.read_kernel(blob)
        assert header["binary_format"] == ("BIG-IEEE" if endian == ">" else "LTL-IEEE")
        xb, eb, summaries, got = decode_all(blob, rover)
        assert got == nseg and len(summaries) == 29 + nseg, (got, len(summaries))
        assert len(xs) == 250 + len(split)
        assert xb == struct.pack(f"<{len(xs)}d", *xs), "x bytes mismatch"
        assert eb == struct.pack(f"<{len(epochs)}d", *epochs), "epoch bytes mismatch"

    b2, _, _ = make_kernel(endian, rover, extra_rover_seg=True)
    expect_fail("rover segment with wrong centre/frame/type", lambda: decode_all(b2, rover))
    b3, _, _ = make_kernel(endian, rover, bad_n=True)
    expect_fail("bad N", lambda: decode_all(b3, rover))
    b4, _, _ = make_kernel(endian, rover, bad_epoch=True)
    expect_fail("decreasing epochs", lambda: decode_all(b4, rover))
    b5, _, _ = make_kernel(endian, rover, split=(100,), gap=True)
    expect_fail("non-abutting segments", lambda: decode_all(b5, rover))
    blob, _, _ = make_kernel(endian, rover)
    other = "m2020" if rover == "msl" else "msl"
    expect_fail("wrong rover", lambda: decode_all(blob, other))
    expect_fail("truncated", lambda: decode_all(blob[:-1024], rover))
    bad = bytearray(blob)
    bad[0:8] = b"DAF/CK  "
    expect_fail("wrong idword", lambda: spk.read_kernel(bytes(bad)))


def main() -> int:
    for endian in (">", "<"):
        for rover in ("msl", "m2020"):
            run_one(endian, rover)
    print("selftest ok: synthetic DAF/SPK type-9 kernels, BIG-IEEE and LTL-IEEE, both rovers")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
