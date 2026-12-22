"""Payload checks for download.sh.

  dlcheck.py cd TAIL_FILE           re-parse the ZIP64 central directory and
                                    require the pinned offsets/sizes/CRCs
  dlcheck.py license MEMBER OUT_TXT decode the licence member, require the
                                    DAS1 CC BY-SA 3.0 block, write the text
  dlcheck.py member MEMBER          stream-inflate both layers of the DataLane
                                    member, check CRC32/sizes/descriptor and
                                    the CSV header
"""
import io
import os
import struct
import sys
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402
import spmdzip  # noqa: E402


def fail(msg):
    raise SystemExit(f"DLCHECK FAIL: {msg}")


def parse_cd(tail):
    """Return {name: (crc, csize, usize, offset, method, flags)} plus EOCD facts."""
    if len(tail) != pins.TAIL_LAST - pins.TAIL_FIRST + 1:
        fail(f"tail length {len(tail)}")
    # ZIP64 EOCD record directly follows the central directory.
    z = pins.CD_SIZE
    sig, _rs, _vm, _vn, _d, _cdd, n_disk, n_tot, cd_size, cd_off = struct.unpack("<IQHHIIQQQQ", tail[z:z + 56])
    if sig != 0x06064B50:
        fail(f"no ZIP64 EOCD at central-directory end (sig {sig:#x})")
    if (n_disk, n_tot, cd_size, cd_off) != (pins.CD_ENTRIES, pins.CD_ENTRIES, pins.CD_SIZE, pins.CD_OFFSET):
        fail(f"ZIP64 EOCD changed: entries={n_tot} cd_size={cd_size} cd_off={cd_off}")
    if struct.unpack("<I", tail[z + 56:z + 60])[0] != 0x07064B50:
        fail("ZIP64 EOCD locator missing")
    if struct.unpack("<I", tail[z + 76:z + 80])[0] != 0x06054B50:
        fail("EOCD missing")
    out = {}
    p = 0
    for _ in range(pins.CD_ENTRIES):
        (sig, _vm, _vn, fl, meth, _t, _dt, crc, cs, us, nl, el, cl, _dn, _ia, _ea,
         off) = struct.unpack("<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        if sig != 0x02014B50:
            fail(f"bad central-directory header at +{p}")
        name = tail[p + 46:p + 46 + nl].decode("cp437")
        ex = tail[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q + 4 <= len(ex):
            hid, hl = struct.unpack("<HH", ex[q:q + 4])
            body = ex[q + 4:q + 4 + hl]
            if hid == 1:
                r = 0
                if us == 0xFFFFFFFF:
                    us = struct.unpack("<Q", body[r:r + 8])[0]
                    r += 8
                if cs == 0xFFFFFFFF:
                    cs = struct.unpack("<Q", body[r:r + 8])[0]
                    r += 8
                if off == 0xFFFFFFFF:
                    off = struct.unpack("<Q", body[r:r + 8])[0]
                    r += 8
            q += 4 + hl
        out[name] = (crc, cs, us, off, meth, fl)
        p += 46 + nl + el + cl
    if p != pins.CD_SIZE:
        fail(f"central directory length {p} != {pins.CD_SIZE}")
    return out


def cmd_cd(path):
    cd = parse_cd(open(path, "rb").read())
    want = {
        pins.LANE_NAME: (pins.LANE_CRC, pins.LANE_CSIZE, pins.LANE_USIZE, pins.LANE_OFFSET, 8, 0x8),
        pins.LIC_NAME: (pins.LIC_CRC, pins.LIC_CSIZE, None, pins.LIC_OFFSET, 8, 0x8),
    }
    for name, w in want.items():
        got = cd.get(name)
        if got is None:
            fail(f"{name} not in central directory")
        for g, e, lab in zip(got, w, ("crc", "csize", "usize", "offset", "method", "flags")):
            if e is not None and g != e:
                fail(f"{name}: {lab} {g} != pinned {e}")
    # The byte ranges end where the next member's local header starts.
    offs = sorted(v[3] for v in cd.values())
    for start, nxt in ((pins.LANE_OFFSET, pins.LANE_NEXT_OFFSET), (pins.LIC_OFFSET, pins.LIC_NEXT_OFFSET)):
        i = offs.index(start)
        if offs[i + 1] != nxt:
            fail(f"next member after {start} is at {offs[i + 1]}, pinned {nxt}")
    print(f"central directory OK: {len(cd)} entries; {pins.LANE_NAME} @ {pins.LANE_OFFSET} "
          f"csize {pins.LANE_CSIZE} crc {pins.LANE_CRC:#010x}")


def cmd_license(path, out_txt):
    d = open(path, "rb").read()
    if len(d) != pins.LIC_LAST - pins.LIC_FIRST + 1:
        fail(f"licence member length {len(d)}")
    hlen, flags, _ = spmdzip.parse_local_header(d, pins.LIC_NAME)
    raw = d[hlen:hlen + pins.LIC_CSIZE]
    inner = zlib.decompressobj(-15).decompress(raw)
    if zlib.crc32(inner) != pins.LIC_CRC:
        fail("licence member CRC mismatch")
    z = zipfile.ZipFile(io.BytesIO(inner))
    text = z.read(pins.LIC_INNER_NAME).decode("latin-1").replace("\r\n", "\n")
    if pins.LIC_REQUIRED_BLOCK not in text:
        fail("DAS1 CC BY-SA 3.0 block not found in licence text")
    with open(out_txt, "w") as fh:
        fh.write(text)
    print("licence OK: 'Data Acquisition System 1' / UMTRI / CC BY-SA 3.0 Unported")


def cmd_member(path):
    if os.path.getsize(path) != pins.LANE_RANGE_BYTES:
        fail(f"member file size {os.path.getsize(path)} != {pins.LANE_RANGE_BYTES}")
    first = True
    n = 0
    for chunk in spmdzip.iter_csv_bytes(path, spmdzip.real_spec()):
        if first:
            head = chunk.split(b"\n", 1)[0].rstrip(b"\r")
            if head.startswith(b"\xef\xbb\xbf"):
                head = head[3:]
            if head.decode("ascii", "replace") != pins.CSV_HEADER:
                fail(f"CSV header {head[:200]!r}")
            first = False
        n += chunk.count(b"\n")
    print(f"member OK: outer CRC {pins.LANE_CRC:#010x}/{pins.LANE_USIZE} B, inner {pins.INNER_NAME} "
          f"CRC {pins.INNER_CRC:#010x}/{pins.INNER_USIZE} B, {n} lines")


def main():
    cmd = sys.argv[1]
    if cmd == "cd":
        cmd_cd(sys.argv[2])
    elif cmd == "license":
        cmd_license(sys.argv[2], sys.argv[3])
    elif cmd == "member":
        cmd_member(sys.argv[2])
    else:
        fail(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
