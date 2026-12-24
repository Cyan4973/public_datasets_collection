#!/usr/bin/env python3
"""Author-time discovery: list every LAZ member of every 22_mo distribution zip.

Input: the saved Apache directory listing of
https://b5m.gipuzkoa.eus/lidar/2022/22_mo/ (ellipsoidal-height folder only;
the 22_mo_RedNAP08 orthometric twin is a different folder and is never read).
For every '<sheet>_22_mo.zip' link it
  * gets the exact zip size with a curl HEAD request,
  * range-GETs the zip tail (64 KiB + 22 bytes, more if the central directory
    is larger) and parses the End Of Central Directory record and the central
    directory with the standard library (struct; no zipfile network I/O),
  * records, for every member: name, compression method, general-purpose
    flags, CRC32, compressed and uncompressed size, local-header offset and
    the exclusive end of the member's byte span (next member's local-header
    offset, or the central-directory start for the last member).
Writes members.tsv. Not part of download/build; documents how sources.tsv was
resolved. Network I/O is curl only.
Usage: list_members.py LISTING_HTML OUT_TSV
"""
import re
import struct
import subprocess
import sys

BASE = "https://b5m.gipuzkoa.eus/lidar/2022/22_mo/"
UA = "openzl-public-datasets-b5m-mm2022/1.0"


def curl(args):
    return subprocess.run(["curl", "-fsS", "-L", "--max-time", "120", "--retry", "5",
                           "--retry-delay", "3", "--user-agent", UA] + args,
                          check=True, capture_output=True).stdout


def zip_size(url):
    head = curl(["-I", url]).decode("latin-1")
    sizes = re.findall(r"(?im)^content-length:\s*(\d+)", head)
    if not sizes:
        raise SystemExit(f"{url}: no content-length")
    return int(sizes[-1])


def parse_central(url, size):
    want = min(size, 65536 + 22)
    tail = curl(["-r", f"{size - want}-{size - 1}", url])
    if len(tail) != want:
        raise SystemExit(f"{url}: short tail {len(tail)} != {want}")
    pos = tail.rfind(b"PK\x05\x06")
    if pos < 0:
        raise SystemExit(f"{url}: no EOCD")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, _clen) = struct.unpack_from(
        "<IHHHHIIH", tail, pos)
    if disk or cd_disk or n_disk != n_total or cd_off == 0xFFFFFFFF or n_total == 0xFFFF:
        raise SystemExit(f"{url}: multi-disk or ZIP64 archive not supported")
    if cd_off + cd_size != size - (want - pos):
        raise SystemExit(f"{url}: EOCD offsets inconsistent")
    start_in_tail = cd_off - (size - want)
    if start_in_tail < 0:
        cd = curl(["-r", f"{cd_off}-{cd_off + cd_size - 1}", url])
    else:
        cd = tail[start_in_tail:start_in_tail + cd_size]
    if len(cd) != cd_size:
        raise SystemExit(f"{url}: short central directory")
    entries = []
    p = 0
    for _ in range(n_total):
        (sig, _vm, _vn, flags, method, _t, _d, crc, csize, usize, nlen, xlen, clen, _dn,
         _ia, _ea, off) = struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, p)
        if sig != 0x02014B50:
            raise SystemExit(f"{url}: bad central header at {p}")
        name = cd[p + 46:p + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        if 0xFFFFFFFF in (csize, usize, off):
            raise SystemExit(f"{url}: ZIP64 member {name} not supported")
        entries.append([name, method, flags, crc, csize, usize, off])
        p += 46 + nlen + xlen + clen
    if p != cd_size:
        raise SystemExit(f"{url}: central directory length mismatch")
    offs = sorted(e[6] for e in entries) + [cd_off]
    for e in entries:
        e.append(offs[offs.index(e[6]) + 1])  # exclusive span end
    return entries


def main():
    listing, out = sys.argv[1], sys.argv[2]
    html = open(listing, encoding="utf-8", errors="replace").read()
    zips = sorted(set(re.findall(r'href="([A-Z]{2}\d{2}_22_mo\.zip)"', html)))
    print(f"zips in listing={len(zips)}", flush=True)
    rows = ["zip\tzip_size\tmember\tmethod\tflags\tcrc32\tcompressed_size\tuncompressed_size"
            "\tlocal_header_offset\tspan_end"]
    total = 0
    for z in zips:
        url = BASE + z
        size = zip_size(url)
        total += size
        entries = parse_central(url, size)
        for name, method, flags, crc, csize, usize, off, end in entries:
            rows.append(f"{z}\t{size}\t{name}\t{method}\t{flags}\t{crc:08x}\t{csize}\t{usize}\t{off}\t{end}")
        n_laz = sum(1 for e in entries if e[0].lower().endswith(".laz"))
        print(f"{z} size={size} members={len(entries)} laz={n_laz}", flush=True)
    open(out, "w", encoding="utf-8").write("\n".join(rows) + "\n")
    print(f"zips={len(zips)} bytes={total} member_rows={len(rows) - 1}")


if __name__ == "__main__":
    main()
