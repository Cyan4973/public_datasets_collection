#!/usr/bin/env python3
"""Synthetic self-test for holo_tool.py's ZIP64 / deflate / PGM path.

Builds a small ZIP64 archive with Python's zipfile (deflate, force_zip64)
holding fake LISST-Holo members (P5 header + 1600x1200 pixels + 2048-byte
trailer), including one ' copy' duplicate and one dark frame, then checks that
holo_tool parses the central directory, drops the duplicate, slices member
spans, inflates with CRC check, strips header/trailer and flags the dark frame.
Run: python3 -I selftest_zip.py <scratch_dir>
"""
import io
import os
import random
import struct
import sys
import zipfile

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import holo_tool as ht  # noqa: E402


def trailer(ts: int) -> bytes:
    t = bytearray(2048)
    t[0:4] = struct.pack("<I", ts)
    t[8:12] = struct.pack("<I", 2200000)
    t[182:186] = b"1493"
    return bytes(t)


def frame(seed: int, dark: bool) -> bytes:
    rnd = random.Random(seed)
    if dark:
        row = bytes(rnd.choice((0, 0, 0, 1, 2)) for _ in range(1600))
    else:
        row = bytes(rnd.randint(40, 200) for _ in range(1600))
    # vary rows cheaply so frames differ
    return b"".join(row[(r * 7) % 1600:] + row[:(r * 7) % 1600] for r in range(1200))


def main() -> int:
    scratch = sys.argv[1]
    os.makedirs(scratch, exist_ok=True)
    zpath = os.path.join(scratch, "synthetic.zip")
    members = [("004-0001.pgm", frame(1, False)), ("004-0002.pgm", frame(2, True)),
               ("004-0003.pgm", frame(3, False))]
    names = []
    with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for k, (name, px) in enumerate(members):
            raw = ht.PGM_HEADER + px + trailer(1433130789 + 60 * k)
            with zf.open(name, "w", force_zip64=True) as f:
                f.write(raw)
            names.append(name)
            if name == "004-0001.pgm":
                with zf.open("004-0001 copy.pgm", "w", force_zip64=True) as f:
                    f.write(raw)
    blob = open(zpath, "rb").read()
    i = blob.rfind(b"PK\x05\x06")
    _s, _d, _dc, _n, n_all, cd_size, cd_off, _cl = struct.unpack("<IHHHHIIH", blob[i:i + 22])
    if cd_off == 0xFFFFFFFF or n_all == 0xFFFF:
        j = blob.rfind(b"PK\x06\x06")
        (_sig, _sz, _vm, _vn, _dn, _dcd, _nd, n_all, cd_size, cd_off) = struct.unpack("<IQHHIIQQQQ", blob[j:j + 56])
    cd = blob[cd_off:cd_off + cd_size]
    cdp = os.path.join(scratch, "cd.bin")
    open(cdp, "wb").write(cd)
    ents = ht.load_cd(cdp, pinned=False)
    assert [e["name"] for e in ents] == names, [e["name"] for e in ents]
    ents[-1]["end"] = cd_off - 1
    results = []
    for k, e in enumerate(ents):
        span = os.path.join(scratch, f"m{k}.zipspan")
        open(span, "wb").write(blob[e["offset"]:e["end"] + 1])
        px, st = ht.examine(span, e)
        assert px == members[k][1], f"pixel mismatch for {e['name']}"
        results.append(ht.is_degenerate(st))
    assert results == [False, True, False], results
    # corruption must be caught (CRC-32 or deflate error)
    span = os.path.join(scratch, "m0.zipspan")
    b = bytearray(open(span, "rb").read())
    b[len(b) // 2] ^= 0xFF
    open(span, "wb").write(b)
    try:
        ht.examine(span, ents[0])
    except (ht.Bad, Exception) as exc:  # zlib.error or Bad
        print(f"selftest: injected corruption rejected as expected ({type(exc).__name__})")
    else:
        raise AssertionError("corrupted member accepted")
    print("selftest OK: ZIP64 CD walk, duplicate drop, span slicing, inflate+CRC, PGM split, degenerate rule")
    return 0


if __name__ == "__main__":
    sys.exit(main())
