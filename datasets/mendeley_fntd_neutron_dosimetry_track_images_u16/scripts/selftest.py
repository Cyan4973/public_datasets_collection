"""Self-test for the zip readers (A and B) and PNG decoders (A and B) on
synthetic inputs: 16-bit greyscale PNGs using all five filter types (fixed and
mixed per row, split IDAT, tIME chunk, values 0..65535 incl. wrap-around
deltas), packed in a zip written with data descriptors (flag bit 3) like the
upstream archive, split into a prefix and a CD tail. Also checks that
malformed or out-of-policy inputs are rejected."""
from __future__ import annotations

import io
import random
import struct
import sys
import zipfile
import zlib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fntd_independent as indep  # noqa: E402
import fntd_png  # noqa: E402
import fntd_zip  # noqa: E402

TOP = "Dataset of Fluorescent Nuclear Track Detector imag/"


def chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def encode_png(values: list[int], w: int, h: int, filters, *, depth=16, ctype=0, interlace=0,
               split=3, extra_after=b"", bad_crc=False, raw_override=None) -> bytes:
    be = b"".join(struct.pack(">H", v) for v in values)
    stride = w * 2
    prev = bytes(stride)
    raw = bytearray()
    for y in range(h):
        line = be[y * stride:(y + 1) * stride]
        ft = filters(y)
        enc = bytearray(stride)
        for i in range(stride):
            a = line[i - 2] if i >= 2 else 0
            b = prev[i]
            c = prev[i - 2] if i >= 2 else 0
            pred = (0, a, b, (a + b) >> 1, paeth(a, b, c))[ft]
            enc[i] = (line[i] - pred) & 0xFF
        raw.append(ft)
        raw += enc
        prev = line
    if raw_override is not None:
        raw = raw_override(raw)
    comp = zlib.compress(bytes(raw), 9)
    parts = [comp[i * len(comp) // split:(i + 1) * len(comp) // split] for i in range(split)]
    ihdr = struct.pack(">IIBBBBB", w, h, depth, ctype, 0, 0, interlace)
    out = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"tIME", b"\x07\xe9\x07\x0b\x10\x1c\x37")
    for p in parts:
        out += chunk(b"IDAT", p)
    out += chunk(b"IEND", b"") + extra_after
    if bad_crc:
        out = bytearray(out)
        out[40] ^= 0x01  # inside IHDR/tIME region
        out = bytes(out)
    return out


class Unseekable(io.RawIOBase):
    def __init__(self):
        self.buf = bytearray()

    def writable(self):
        return True

    def write(self, b):
        self.buf += b
        return len(b)


def make_zip(members: list[tuple[str, bytes]]) -> bytes:
    sink = Unseekable()
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in members:
            with zf.open(name, "w") as fh:  # unseekable -> data descriptors
                fh.write(data)
    return bytes(sink.buf)


def expect_fail(label, fn):
    try:
        fn()
    except Exception:
        return
    raise SystemExit(f"selftest: expected rejection not raised: {label}")


def main() -> None:
    rng = random.Random(20261220)
    w, h = 37, 23
    images = {}
    schedules = [lambda y: 0, lambda y: 1, lambda y: 2, lambda y: 3, lambda y: 4,
                 lambda y: y % 5, lambda y: (3 * y + 1) % 5]
    for k, sched in enumerate(schedules):
        vals = [rng.choice((0, 65535, rng.randrange(65536), 1000 + 2 * rng.randrange(800)))
                for _ in range(w * h)]
        images[k + 1] = (vals, encode_png(vals, w, h, sched))
    # A larger "realistic" frame (smooth background + spots) with all filters
    W2 = 64
    vals = [(900 + 2 * ((x * 7 + y * 3) % 200) + (30000 if (x - 20) ** 2 + (y - 30) ** 2 < 9 else 0)) & 0xFFFE
            for y in range(W2) for x in range(W2)]
    images[8] = (vals, encode_png(vals, W2, W2, lambda y: (y * 2) % 5))

    # decoders on each PNG
    for k, (vals, png) in images.items():
        ww = w if k < 8 else W2
        hh = h if k < 8 else W2
        width, height, le, hist = fntd_png.decode_gray16(png, ww, hh)
        got = list(struct.unpack(f"<{width * height}H", le))
        if got != vals:
            raise SystemExit(f"selftest: decoder A mismatch on image {k}")
        wb, hb, arr = indep.png16_to_values(png)
        if (wb, hb) != (ww, hh) or list(arr) != vals:
            raise SystemExit(f"selftest: decoder B mismatch on image {k}")
        if sys.byteorder == "little" and arr.tobytes() != le:
            raise SystemExit("selftest: decoder A/B byte layouts differ")
    # SWAR add
    for _ in range(200):
        n = rng.randrange(1, 64)
        a = bytes(rng.randrange(256) for _ in range(n))
        b = bytes(rng.randrange(256) for _ in range(n))
        if fntd_png.add_mod256(a, b) != bytes((x + y) & 255 for x, y in zip(a, b)):
            raise SystemExit("selftest: add_mod256 mismatch")

    # zip with the upstream layout: imagesTr members first, then others
    tr = [(f"{TOP}imagesTr/PTB_all_energies_1mm_no_background_{k:04d}_0000.png", images[k][1]) for k in (3, 1, 8, 2, 7, 5, 4, 6)]
    others = [(f"{TOP}labelsTr/PTB_all_energies_1mm_no_background_0001.png", b"label" * 50),
              (f"{TOP}imagesTs/ss0601_02_03/ss0601_02_03_001_0000.png", images[1][1])]
    z = make_zip(tr + others)
    eocd = z[-22:]
    n_ent, cd_size, cd_off = struct.unpack("<HII", eocd[10:20])
    tail = z[cd_off:]
    entries = fntd_zip.parse_cd_tail(tail, len(z), cd_off, cd_size, n_ent)
    if not all(e["flags"] & 0x08 for e in entries):
        raise SystemExit("selftest: synthetic zip lacks data descriptors")
    prefix_len = min(e["offset"] for e in entries if "/imagesTr/" not in e["name"])
    prefix = z[:prefix_len]
    trs = [e for e in entries if "/imagesTr/" in e["name"]]
    if len(trs) != 8 or max(fntd_zip.member_end(e, prefix) for e in trs) != prefix_len:
        raise SystemExit("selftest: prefix geometry")
    a_map = {e["name"]: fntd_zip.read_member(prefix, e) for e in trs}
    b_map = {name: data for _o, name, _c, _cs, _us, data in indep.walk_prefix(prefix)}
    if a_map != b_map or a_map != dict(tr):
        raise SystemExit("selftest: zip readers disagree with source members")
    zf = zipfile.ZipFile(io.BytesIO(z))
    for name, data in tr:
        if zf.read(name) != data:
            raise SystemExit("selftest: stdlib zipfile cross-check failed")

    # rejections
    base_vals = images[1][0]
    expect_fail("bit depth 8", lambda: fntd_png.decode_gray16(encode_png(base_vals, w, h, lambda y: 0, depth=8)))
    expect_fail("colour type 2", lambda: fntd_png.decode_gray16(encode_png(base_vals, w, h, lambda y: 0, ctype=2)))
    expect_fail("interlaced", lambda: fntd_png.decode_gray16(encode_png(base_vals, w, h, lambda y: 0, interlace=1)))
    expect_fail("wrong size", lambda: fntd_png.decode_gray16(images[1][1], 504, 504))
    expect_fail("bad CRC A", lambda: fntd_png.decode_gray16(encode_png(base_vals, w, h, lambda y: 0, bad_crc=True)))
    expect_fail("bad CRC B", lambda: indep.png16_to_values(encode_png(base_vals, w, h, lambda y: 0, bad_crc=True)))
    expect_fail("trailing A", lambda: fntd_png.decode_gray16(encode_png(base_vals, w, h, lambda y: 0, extra_after=b"xx")))
    expect_fail("trailing B", lambda: indep.png16_to_values(encode_png(base_vals, w, h, lambda y: 0, extra_after=b"xx")))

    def bad_filter(raw):
        raw[0] = 5
        return raw
    expect_fail("filter 5 A", lambda: fntd_png.decode_gray16(encode_png(base_vals, w, h, lambda y: 0, raw_override=bad_filter)))
    expect_fail("filter 5 B", lambda: indep.png16_to_values(encode_png(base_vals, w, h, lambda y: 0, raw_override=bad_filter)))
    expect_fail("short raw", lambda: fntd_png.decode_gray16(encode_png(base_vals, w, h, lambda y: 0, raw_override=lambda r: r[:-1])))
    bad = bytearray(prefix)
    e0 = min(trs, key=lambda e: e["offset"])
    bad[e0["offset"] + 60] ^= 0xFF
    expect_fail("corrupt member A", lambda: fntd_zip.read_member(bytes(bad), e0))
    expect_fail("corrupt member B", lambda: list(indep.walk_prefix(bytes(bad))))
    expect_fail("truncated prefix B", lambda: list(indep.walk_prefix(prefix[:-5])))
    expect_fail("tail geometry", lambda: fntd_zip.parse_cd_tail(tail, len(z), cd_off, cd_size, n_ent + 1))
    print("selftest ok: 8 synthetic PNGs (all 5 filters) x 2 decoders, data-descriptor zip x 2 readers, 15 rejections")


if __name__ == "__main__":
    main()
