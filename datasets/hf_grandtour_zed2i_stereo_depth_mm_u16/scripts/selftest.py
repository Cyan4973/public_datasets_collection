"""Self-test of zedlib on synthetic inputs (run from a scratch directory).

1. 16-bit grayscale PNGs encoded here with every filter type (0-4, cycled per
   row, plus a random mix), split over several IDAT chunks, must decode
   byte-exactly; bad CRC, wrong bit depth / colour type / interlace must fail.
2. Synthetic pax and ustar tars (built with the stdlib tarfile module) cut into
   512-aligned windows: find_member must return exactly the first depth PNG
   member that lies wholly inside the window, honour pax headers, skip
   non-matching members, and return None when the member is cut off.
3. A planted fake 'ustar' block with a wrong checksum inside member data must
   be ignored.
"""
from __future__ import annotations

import io
import random
import struct
import sys
import tarfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import zedlib  # noqa: E402


def chunk(t: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def encode(w, h, vals, filters, bd=16, ct=0, inter=0, n_idat=3):
    stride = 2 * w
    rows = [b"".join(struct.pack(">H", v) for v in vals[y * w:(y + 1) * w]) for y in range(h)]
    raw = bytearray()
    prev = bytes(stride)
    for y, row in enumerate(rows):
        ft = filters(y)
        raw.append(ft)
        for i in range(stride):
            x = row[i]
            a = row[i - 2] if i >= 2 else 0
            b = prev[i]
            c = prev[i - 2] if i >= 2 else 0
            pred = [0, a, b, (a + b) >> 1, paeth(a, b, c)][ft]
            raw.append((x - pred) & 0xFF)
        prev = row
    z = zlib.compress(bytes(raw), 9)
    parts = [z[i * len(z) // n_idat:(i + 1) * len(z) // n_idat] for i in range(n_idat)]
    ihdr = struct.pack(">IIBBBBB", w, h, bd, ct, 0, 0, inter)
    return zedlib.PNG_SIG + chunk(b"IHDR", ihdr) + b"".join(chunk(b"IDAT", p) for p in parts) + chunk(b"IEND", b"")


def test_png():
    rng = random.Random(7)
    w, h = 37, 23
    for mode in range(7):
        if mode < 5:
            filt = lambda y, m=mode: m
        elif mode == 5:
            filt = lambda y: y % 5
        else:
            fs = [rng.randrange(5) for _ in range(h)]
            filt = lambda y: fs[y]
        vals = [0 if rng.random() < 0.2 else rng.choice([rng.randrange(65536), 700 + rng.randrange(15000)])
                for _ in range(w * h)]
        png = encode(w, h, vals, filt)
        out = zedlib.decode_png_gray16(png, expect=(w, h))
        assert list(out) == vals, f"mismatch mode {mode}"
        le = out.tobytes() if sys.byteorder == "little" else None
        if le is not None:
            assert le == b"".join(struct.pack("<H", v) for v in vals)
    vals = [rng.randrange(65536) for _ in range(w * h)]
    good = encode(w, h, vals, lambda y: y % 5)
    bad = bytearray(good)
    bad[40] ^= 1
    for blob, label in [(bytes(bad), "crc"), (encode(w, h, vals, lambda y: 0, bd=8), "bd8"),
                        (encode(w, h, vals, lambda y: 0, ct=4), "ct4"),
                        (encode(w, h, vals, lambda y: 0, inter=1), "interlace")]:
        try:
            zedlib.decode_png_gray16(blob, expect=(w, h))
        except Exception:
            continue
        raise AssertionError(f"accepted bad PNG ({label})")
    try:
        zedlib.decode_png_gray16(good, expect=(w + 1, h))
        raise AssertionError("accepted wrong size")
    except ValueError:
        pass
    print("png: ok (filters 0-4, mixed, multi-IDAT, rejects)")


def make_tar(fmt, members):
    bio = io.BytesIO()
    with tarfile.open(fileobj=bio, mode="w", format=fmt) as tf:
        d = tarfile.TarInfo("zed2i_depth_image")
        d.type = tarfile.DIRTYPE
        tf.addfile(d)
        for name, data in members:
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mtime = 1731000000.25  # fractional mtime -> pax header in PAX_FORMAT
            tf.addfile(ti, io.BytesIO(data))
    return bio.getvalue()


def member_offsets(tar: bytes):
    offs = {}
    with tarfile.open(fileobj=io.BytesIO(tar), mode="r:") as tf:
        for ti in tf:
            # real (ustar) header block = offset_data - 512 (ti.offset points at a pax header if any)
            offs[ti.name] = (ti.offset_data - 512, ti.offset_data, ti.size)
    return offs


def test_tar():
    rng = random.Random(11)
    for fmt in (tarfile.PAX_FORMAT, tarfile.USTAR_FORMAT, tarfile.GNU_FORMAT):
        members = []
        for k in range(8):
            sz = rng.randrange(3000, 9000)
            data = bytearray(rng.randbytes(sz))
            if k == 3:  # planted fake ustar block with a bad checksum
                fake = bytearray(512)
                fake[0:30] = b"zed2i_depth_image/999999.png\0\0"
                fake[124:136] = b"00000000010\0"
                fake[148:156] = b"0000000\0"
                fake[257:263] = b"ustar\0"
                data[1024:1536] = fake
            members.append((f"zed2i_depth_image/{k:06d}.png", bytes(data)))
        members.insert(4, ("zed2i_depth_image/notes.txt", b"x" * 700))
        tar = make_tar(fmt, members)
        offs = member_offsets(tar)
        blobs = dict(members)
        names = [m for m, _ in members if m.endswith(".png")]
        for start in range(0, len(tar), 512):
            for wlen in (4096, 12288, 40960):
                win = tar[start:start + wlen]
                got = zedlib.find_member(win)
                # expected: first png member whose header block >= start
                exp = None
                for nm in names:
                    ho, do, sz = offs[nm]
                    if ho >= start:
                        exp = (nm, ho, do, sz)
                        break
                if exp is None or exp[2] + exp[3] > start + len(win):
                    # cut off (or pax header before it falls outside) -> may be None
                    if got is not None:
                        nm = got["name"]
                        assert got["data_offset"] + got["size"] <= len(win)
                        assert win[got["data_offset"]:got["data_offset"] + got["size"]] == blobs[nm]
                    continue
                assert got is not None, (fmt, start, wlen, exp)
                assert got["name"] == exp[0], (got, exp)
                assert start + got["data_offset"] == exp[2]
                assert win[got["data_offset"]:got["data_offset"] + got["size"]] == blobs[exp[0]]
        print(f"tar format {fmt}: ok ({len(tar)} bytes, all 512-aligned windows)")


if __name__ == "__main__":
    test_png()
    test_tar()
    print("selftest: ok")
