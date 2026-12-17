#!/usr/bin/env python3
"""Synthetic self-test of both N-MNIST event decoders (build and verify)."""
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nmnist  # noqa: E402
import nmnist_verify  # noqa: E402


def encode(events):
    out = bytearray()
    for x, y, p, ts in events:
        w = (x << 32) | (y << 24) | (p << 23) | ts
        out += w.to_bytes(5, "big")
    return bytes(out)


def main():
    rng = random.Random(1234)
    for trial in range(200):
        n = rng.randint(1, 3000)
        ts = 0
        events = []
        for _ in range(n):
            ts = min(ts + rng.randint(0, 400), (1 << 23) - 1)
            events.append((rng.randint(0, 34), rng.randint(0, 34), rng.randint(0, 1), ts))
        # edge values on the bit-field boundaries
        if trial == 0:
            events = [(0, 0, 0, 0), (34, 34, 1, (1 << 23) - 1), (17, 3, 1, 0x400000), (1, 33, 0, 0x7FFFFF)]
        b = encode(events)
        x, y, pol, tsl = nmnist.decode_events(b)
        assert list(x) == [e[0] for e in events]
        assert list(y) == [e[1] for e in events]
        assert list(pol) == [e[2] for e in events]
        assert tsl == [e[3] for e in events]
        assert nmnist_verify.decode_word_stream(b) == events
        st, xs = nmnist.event_stats(b)
        assert st["n_events"] == len(events) and xs == bytes(e[0] for e in events)
    # timestamp decrease is counted, not fatal
    st, _ = nmnist.event_stats(encode([(1, 1, 0, 10), (2, 2, 1, 5), (3, 3, 0, 7)]))
    assert st["ts_decreases"] == 1, st
    # rejections
    rejects = 0
    for bad in (b"", b"\x00" * 4, b"\x00" * 6,
                encode([(35, 0, 0, 1)]), encode([(0, 35, 0, 1)]), encode([(240, 240, 0, 1)])):
        try:
            nmnist.event_stats(bad)
        except ValueError:
            rejects += 1
    assert rejects == 6, rejects
    for bad in (b"", b"\x00" * 7):
        try:
            nmnist_verify.decode_word_stream(bad)
            raise AssertionError("verify decoder accepted bad length")
        except ValueError:
            pass
    print("selftest_ok trials=200 rejections=6")


if __name__ == "__main__":
    main()
