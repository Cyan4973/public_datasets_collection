#!/usr/bin/env python3
"""Self-test for unlzw.py on synthetic Unix-compress streams.

A reference LZW encoder (compress 4.x layout: block mode, 8-code group
padding at each width change and CLEAR) produces .Z streams for random and
repetitive inputs at maxbits 10/12/16, with and without CLEAR after the table
fills. Each stream must decode to the original bytes with unlzw.py and, when
the gzip CLI is present, with `gzip -dc` too (confirming the encoder is
conformant). Exits non-zero on any mismatch.
"""
import os
import random
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from unlzw import unlzw, LZWError  # noqa: E402


def compress(data, maxbits=16, clear_when_full=True):
    out = bytearray(b"\x1f\x9d" + bytes([0x80 | maxbits]))
    maxmax = 1 << maxbits
    st = {"n": 9, "maxcode": 511, "acc": 0, "nacc": 0, "ncodes": 0, "free": 257, "clear": False}

    def emit(v, n):
        st["acc"] |= v << st["nacc"]
        st["nacc"] += n
        while st["nacc"] >= 8:
            out.append(st["acc"] & 255)
            st["acc"] >>= 8
            st["nacc"] -= 8

    def output(code):
        emit(code, st["n"])
        st["ncodes"] += 1
        if st["free"] > st["maxcode"] or st["clear"]:
            while st["ncodes"] % 8:
                emit(0, st["n"])
                st["ncodes"] += 1
            st["ncodes"] = 0
            if st["clear"]:
                st["n"] = 9
                st["clear"] = False
            else:
                st["n"] += 1
            st["maxcode"] = maxmax if st["n"] == maxbits else (1 << st["n"]) - 1

    table = {}
    ent = data[0]
    for c in data[1:]:
        k = (ent, c)
        if k in table:
            ent = table[k]
            continue
        output(ent)
        if st["free"] < maxmax:
            table[k] = st["free"]
            st["free"] += 1
        elif clear_when_full:
            table.clear()
            st["free"] = 257
            st["clear"] = True
            output(256)
        ent = c
    output(ent)
    if st["nacc"]:
        out.append(st["acc"] & 255)
    return bytes(out)


def main():
    rng = random.Random(20261130)
    cases = []
    for n in (1, 2, 100, 5000, 60000):
        for alpha in (2, 16, 256):
            cases.append(bytes(rng.randrange(alpha) for _ in range(n)))
    cases.append(b"a" * 50000)
    cases.append(bytes(range(256)) * 200)
    gz = shutil.which("gzip")
    tested = 0
    for d in cases:
        for mb in (10, 12, 16):
            for cl in (True, False):
                z = compress(d, mb, cl)
                if unlzw(z) != d:
                    raise SystemExit("unlzw mismatch n=%d maxbits=%d clear=%s" % (len(d), mb, cl))
                if gz:
                    g = subprocess.run([gz, "-dc"], input=z, capture_output=True)
                    if g.stdout != d:
                        raise SystemExit("reference encoder not gzip-conformant n=%d maxbits=%d" % (len(d), mb))
                tested += 1
    try:
        unlzw(b"\x1f\x8b\x08")
        raise SystemExit("bad magic accepted")
    except LZWError:
        pass
    print("unlzw selftest ok: %d synthetic streams%s" % (tested, " (gzip cross-checked)" if gz else ""))


if __name__ == "__main__":
    main()
