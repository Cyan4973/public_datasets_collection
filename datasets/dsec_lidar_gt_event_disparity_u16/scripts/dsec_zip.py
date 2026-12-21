#!/usr/bin/env python3
"""Pure-stdlib helpers for the DSEC disparity_event recipe.

Subcommands (all read local files only; network I/O is done by curl in the
shell scripts):

  eocd TAIL_FILE ZIP_SIZE
      Parse the End Of Central Directory (and ZIP64 locator/record if present)
      from the last bytes of a zip whose total size is ZIP_SIZE. Prints
      "cd_offset cd_size entries" or "zip64_locator <eocd64_offset>" when the
      ZIP64 record has to be fetched separately.

  eocd64 EOCD64_FILE
      Parse a ZIP64 end-of-central-directory record; prints
      "cd_offset cd_size entries".

  select CD_FILE SEQ PER_SEQ
      Parse a central directory, keep *.png members in filename order, select
      PER_SEQ evenly spaced members, print one TSV row per member:
      seq name lho csize usize crc32 flags method name_len

  pin LOCAL_HEADER_FILE NAME CSIZE
      Parse a 30+ byte local file header for member NAME; prints
      "data_start_rel name_len extra_len flags method" (data_start_rel is
      relative to the local header offset).

  extract RANGE_FILE OUT_PNG NAME CSIZE USIZE CRC32HEX
      Validate a fetched [local header .. end of compressed data] range,
      inflate (method 8) or copy (method 0) it, check CRC32 / size and that the
      payload is a 640x480 16-bit grayscale non-interlaced PNG, then write it.

  selftest
      Synthetic round-trip tests of the zip parsing and the PNG decoder.

The module also exposes decode_png_gray16() used by build.sh / verify.sh.
"""
from __future__ import annotations

import io
import struct
import sys
import zipfile
import zlib
from array import array

PNG_SIG = b"\x89PNG\r\n\x1a\n"
EXPECTED_W, EXPECTED_H = 640, 480


# --------------------------------------------------------------------------
# ZIP parsing
# --------------------------------------------------------------------------

def parse_eocd(tail: bytes, zip_size: int):
    pos = tail.rfind(b"PK\x05\x06")
    if pos < 0 or pos + 22 > len(tail):
        raise ValueError("EOCD signature not found in tail")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen) = struct.unpack_from(
        "<IHHHHIIH", tail, pos)
    if disk != 0 or cd_disk != 0:
        raise ValueError("multi-disk zip unsupported")
    if n_total == 0xFFFF or cd_size == 0xFFFFFFFF or cd_off == 0xFFFFFFFF:
        loc = pos - 20
        if loc < 0 or tail[loc:loc + 4] != b"PK\x06\x07":
            raise ValueError("ZIP64 sentinel without locator in tail")
        (_s, _d, eocd64_off, _nd) = struct.unpack_from("<IIQI", tail, loc)
        return ("zip64", eocd64_off)
    tail_start = zip_size - len(tail)
    if tail_start + pos + 22 + clen != zip_size:
        raise ValueError("EOCD position inconsistent with zip size")
    if cd_off + cd_size != tail_start + pos:
        raise ValueError("central directory does not end at EOCD")
    return ("plain", cd_off, cd_size, n_total)


def parse_eocd64(rec: bytes):
    if rec[:4] != b"PK\x06\x06":
        raise ValueError("bad ZIP64 EOCD signature")
    (_sig, _sz, _vm, _vn, _d, _cd, _nd, n_total, cd_size, cd_off) = struct.unpack_from(
        "<IQHHIIQQQQ", rec, 0)
    return cd_off, cd_size, n_total


def parse_central_directory(cd: bytes):
    out = []
    p = 0
    while p + 46 <= len(cd) and cd[p:p + 4] == b"PK\x01\x02":
        (_sig, _vm, _vn, flags, method, _t, _d, crc, csize, usize, nlen, xlen, clen,
         _ds, _ia, _ea, lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, p)
        name = cd[p + 46:p + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        extra = cd[p + 46 + nlen:p + 46 + nlen + xlen]
        if 0xFFFFFFFF in (csize, usize, lho):
            q = 0
            while q + 4 <= len(extra):
                hid, hsz = struct.unpack_from("<HH", extra, q)
                body = extra[q + 4:q + 4 + hsz]
                if hid == 0x0001:
                    vals = list(struct.unpack_from("<%dQ" % (hsz // 8), body, 0))
                    if usize == 0xFFFFFFFF:
                        usize = vals.pop(0)
                    if csize == 0xFFFFFFFF:
                        csize = vals.pop(0)
                    if lho == 0xFFFFFFFF:
                        lho = vals.pop(0)
                q += 4 + hsz
        out.append({"name": name, "flags": flags, "method": method, "crc": crc,
                    "csize": csize, "usize": usize, "lho": lho, "name_len": nlen})
        p += 46 + nlen + xlen + clen
    return out


def evenly_spaced(n: int, k: int):
    if n <= k:
        return list(range(n))
    if k == 1:
        return [n // 2]
    return sorted({round(i * (n - 1) / (k - 1)) for i in range(k)})


def parse_local_header(buf: bytes, name: str):
    if len(buf) < 30 or buf[:4] != b"PK\x03\x04":
        raise ValueError("bad local header signature")
    (_sig, _ver, flags, method, _t, _d, _crc, _cs, _us, nlen, xlen) = struct.unpack_from(
        "<IHHHHHIIIHH", buf, 0)
    if len(buf) >= 30 + nlen:
        lname = buf[30:30 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        if lname != name:
            raise ValueError(f"local header name {lname!r} != {name!r}")
    return 30 + nlen + xlen, nlen, xlen, flags, method


def extract_member(rng: bytes, name: str, csize: int, usize: int, crc_hex: str) -> bytes:
    data_start, _nlen, _xlen, _flags, method = parse_local_header(rng, name)
    if len(rng) != data_start + csize:
        raise ValueError(f"range length {len(rng)} != header {data_start} + csize {csize}")
    comp = rng[data_start:data_start + csize]
    if method == 8:
        d = zlib.decompressobj(-15)
        payload = d.decompress(comp) + d.flush()
        if not d.eof:
            raise ValueError("deflate stream truncated")
    elif method == 0:
        payload = comp
    else:
        raise ValueError(f"unsupported compression method {method}")
    if len(payload) != usize:
        raise ValueError(f"uncompressed size {len(payload)} != {usize}")
    got = zlib.crc32(payload) & 0xFFFFFFFF
    if got != int(crc_hex, 16):
        raise ValueError(f"CRC32 {got:08x} != {crc_hex}")
    return payload


# --------------------------------------------------------------------------
# PNG decoding (16-bit grayscale, non-interlaced)
# --------------------------------------------------------------------------

def png_header(data: bytes):
    if data[:8] != PNG_SIG:
        raise ValueError("not a PNG")
    ln = struct.unpack_from(">I", data, 8)[0]
    if data[12:16] != b"IHDR" or ln != 13:
        raise ValueError("first chunk is not IHDR")
    return struct.unpack_from(">IIBBBBB", data, 16)


def check_png_header(data: bytes):
    w, h, bd, ct, comp, filt, inter = png_header(data)
    if (w, h, bd, ct, comp, filt, inter) != (EXPECTED_W, EXPECTED_H, 16, 0, 0, 0, 0):
        raise ValueError(f"unexpected IHDR w={w} h={h} depth={bd} color={ct} "
                         f"comp={comp} filter={filt} interlace={inter}")


def decode_png_gray16(data: bytes, check_crc: bool = True):
    """Return (width, height, array('H')) with native-order uint16 values."""
    width, height, bd, ct, comp, filt, inter = png_header(data)
    if bd != 16 or ct != 0 or comp != 0 or filt != 0 or inter != 0:
        raise ValueError(f"unsupported PNG depth={bd} color={ct} interlace={inter}")
    pos, n = 8, len(data)
    idat = bytearray()
    seen_end = False
    while pos + 12 <= n:
        ln = struct.unpack_from(">I", data, pos)[0]
        ctype = data[pos + 4:pos + 8]
        cdata = data[pos + 8:pos + 8 + ln]
        if len(cdata) != ln:
            raise ValueError("truncated PNG chunk")
        if check_crc:
            crc = struct.unpack_from(">I", data, pos + 8 + ln)[0]
            if zlib.crc32(ctype + cdata) & 0xFFFFFFFF != crc:
                raise ValueError(f"PNG chunk CRC mismatch in {ctype!r}")
        pos += 12 + ln
        if ctype == b"IDAT":
            idat += cdata
        elif ctype == b"IEND":
            seen_end = True
            break
    if not seen_end:
        raise ValueError("missing IEND")
    raw = zlib.decompress(bytes(idat))
    bpp = 2
    stride = width * bpp
    if len(raw) != (stride + 1) * height:
        raise ValueError(f"bad inflated size {len(raw)} != {(stride + 1) * height}")
    out = bytearray(height * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(height):
        ft = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if ft == 0:
            pass
        elif ft == 1:  # Sub
            for i in range(bpp, stride):
                line[i] = (line[i] + line[i - bpp]) & 0xFF
        elif ft == 2:  # Up
            line = bytearray((a + b) & 0xFF for a, b in zip(line, prev))
        elif ft == 3:  # Average
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                line[i] = (line[i] + ((a + prev[i]) >> 1)) & 0xFF
        elif ft == 4:  # Paeth
            for i in range(stride):
                a = line[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 0xFF
        else:
            raise ValueError(f"bad PNG filter type {ft}")
        out[y * stride:(y + 1) * stride] = line
        prev = line
    vals = array("H")
    vals.frombytes(bytes(out))
    if sys.byteorder == "little":
        vals.byteswap()  # PNG samples are big-endian
    return width, height, vals


# --------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------

def _encode_png_gray16(w, h, vals, filters):
    """Reference encoder: applies the given per-row filter types."""
    be = array("H", vals)
    if sys.byteorder == "little":
        be.byteswap()
    rawb = be.tobytes()
    stride = w * 2
    prev = bytearray(stride)
    out = bytearray()
    for y in range(h):
        line = rawb[y * stride:(y + 1) * stride]
        ft = filters[y % len(filters)]
        enc = bytearray(stride)
        for i in range(stride):
            a = line[i - 2] if i >= 2 else 0
            b = prev[i]
            c = prev[i - 2] if i >= 2 else 0
            if ft == 0:
                pr = 0
            elif ft == 1:
                pr = a
            elif ft == 2:
                pr = b
            elif ft == 3:
                pr = (a + b) >> 1
            else:
                pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            enc[i] = (line[i] - pr) & 0xFF
        out.append(ft)
        out += enc
        prev = bytearray(line)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)

    comp = zlib.compress(bytes(out), 9)
    half = len(comp) // 2
    return (PNG_SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, 0, 0, 0, 0))
            + chunk(b"IDAT", comp[:half]) + chunk(b"IDAT", comp[half:]) + chunk(b"IEND", b""))


def selftest():
    import random
    rnd = random.Random(1234)
    w, h = 37, 23
    vals = [0 if rnd.random() < 0.4 else rnd.randrange(0, 65536) for _ in range(w * h)]
    for i in range(0, w * h, 7):
        vals[i] = rnd.choice([0, 255, 256, 257, 65535, 0x8000, 0x00FF])
    for filters in ([0], [1], [2], [3], [4], [0, 1, 2, 3, 4], [4, 3, 2, 1, 0, 4]):
        png = _encode_png_gray16(w, h, vals, filters)
        ww, hh, dec = decode_png_gray16(png)
        assert (ww, hh) == (w, h) and list(dec) == vals, f"PNG mismatch filters={filters}"
    # zip round trip: deflated + stored members, data descriptor via streaming write
    pngs = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for k in range(9):
            name = f"{k * 2:06d}.png"
            data = _encode_png_gray16(w, h, vals[k:] + vals[:k], [k % 5])
            pngs[name] = data
            zf.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED if k % 3 else zipfile.ZIP_STORED)
        zf.writestr("readme.txt", b"x")
    z = buf.getvalue()
    tail = z[-300:]
    kind, cd_off, cd_size, n = parse_eocd(tail, len(z))
    assert kind == "plain" and n == 10
    ents = [e for e in parse_central_directory(z[cd_off:cd_off + cd_size]) if e["name"].endswith(".png")]
    ents.sort(key=lambda e: e["name"])
    sel = evenly_spaced(len(ents), 4)
    assert sel == [0, 3, 5, 8], sel
    for e in ents:
        rel, _nl, _xl, _fl, _m = parse_local_header(z[e["lho"]:e["lho"] + 30 + e["name_len"]], e["name"])
        rng = z[e["lho"]:e["lho"] + rel + e["csize"]]
        payload = extract_member(rng, e["name"], e["csize"], e["usize"], f"{e['crc']:08x}")
        assert payload == pngs[e["name"]]
        try:
            extract_member(rng, e["name"], e["csize"], e["usize"], f"{(e['crc'] ^ 1):08x}")
        except ValueError:
            pass
        else:
            raise AssertionError("CRC corruption not detected")
    # big-endian conversion sanity: value 0x0102 must become bytes 02 01 on little-endian disk
    png = _encode_png_gray16(2, 1, [0x0102, 0x8000], [0])
    _, _, dec = decode_png_gray16(png)
    assert list(dec) == [0x0102, 0x8000]
    if sys.byteorder == "little":
        assert dec.tobytes() == b"\x02\x01\x00\x80"
    print("selftest ok")


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "eocd":
        tail = open(argv[2], "rb").read()
        r = parse_eocd(tail, int(argv[3]))
        if r[0] == "zip64":
            print(f"zip64_locator {r[1]}")
        else:
            print(f"{r[1]} {r[2]} {r[3]}")
    elif cmd == "eocd64":
        cd_off, cd_size, n = parse_eocd64(open(argv[2], "rb").read())
        print(f"{cd_off} {cd_size} {n}")
    elif cmd == "select":
        cd = open(argv[2], "rb").read()
        seq, k = argv[3], int(argv[4])
        ents = [e for e in parse_central_directory(cd) if e["name"].lower().endswith(".png")]
        ents.sort(key=lambda e: e["name"])
        sys.stderr.write(f"{seq}: png_members={len(ents)}\n")
        for i in evenly_spaced(len(ents), k):
            e = ents[i]
            print("\t".join(str(x) for x in (seq, e["name"], e["lho"], e["csize"], e["usize"],
                                             f"{e['crc']:08x}", e["flags"], e["method"],
                                             e["name_len"], len(ents), i)))
    elif cmd == "pin":
        rel, nlen, xlen, flags, method = parse_local_header(open(argv[2], "rb").read(), argv[3])
        print(f"{rel} {nlen} {xlen} {flags} {method}")
    elif cmd == "extract":
        rng = open(argv[2], "rb").read()
        payload = extract_member(rng, argv[4], int(argv[5]), int(argv[6]), argv[7])
        check_png_header(payload)
        with open(argv[3] + ".tmp", "wb") as fh:
            fh.write(payload)
        import os
        os.replace(argv[3] + ".tmp", argv[3])
        print(f"ok {len(payload)}")
    elif cmd == "selftest":
        selftest()
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
