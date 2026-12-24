#!/usr/bin/env python3
"""Author-time, content-blind tile selection and header pinning.

Input: members.tsv written by list_members.py (every member of every
22_mo zip, from the live directory listing and each zip's central directory).

Selection (size only, no point content inspected):
  * population: '*_22_mo.laz' members (deflate, method 8) of all 100 zips;
  * eligible: compressed size within [MIN_BYTES, MAX_BYTES] (5..15 MB). The
    band drops slivers (tiles touched by a road corner, a few kB) and the
    large dense tiles (up to 198 MB) so download and pure-Python decode time
    stay bounded;
  * from EVERY zip (sorted by name), take the first eligible member by name.
    Zips with no eligible member contribute nothing.

For each pick, the member's span [local_header_offset, span_end) is pinned.
A small range GET of the span start is used to parse the local file header
(checks name, method 8, no data descriptor, span length = 30 + name + extra +
compressed size) and to inflate the first bytes of the member, from which the
LAS public header is parsed: LAS 1.2, compressed PDRF 3 (byte 104 = 0x83),
34-byte records, scale 0.001 on X/Y/Z, Z offset 0 (X/Y offsets vary by sheet,
e.g. 530000 or 540000 easting), system identifier
'Leica Pegasus TRK'. The legacy point count and header min/max Z are pinned.
Writes sources.tsv. Network I/O is curl only.
Usage: select_tiles.py MEMBERS_TSV OUT_TSV
"""
import re
import struct
import subprocess
import sys
import zlib

BASE = "https://b5m.gipuzkoa.eus/lidar/2022/22_mo/"
UA = "openzl-public-datasets-b5m-mm2022/1.0"
MIN_BYTES, MAX_BYTES = 5_000_000, 15_000_000
PROBE = 8192


def curl_range(url, a, b):
    return subprocess.run(["curl", "-fsS", "-L", "--max-time", "120", "--retry", "5", "--retry-delay", "3",
                           "--user-agent", UA, "-r", f"{a}-{b}", url],
                          check=True, capture_output=True).stdout


def las_header(raw):
    if raw[:4] != b"LASF" or raw[24:26] != b"\x01\x02":
        raise SystemExit("not a LAS 1.2 header")
    system = raw[26:58].split(b"\0")[0].decode("ascii", "replace").strip()
    software = raw[58:90].split(b"\0")[0].decode("ascii", "replace").strip()
    pf = raw[104]
    (rlen, npts) = struct.unpack_from("<HI", raw, 105)
    scale = struct.unpack_from("<3d", raw, 131)
    offset = struct.unpack_from("<3d", raw, 155)
    maxx, minx, maxy, miny, maxz, minz = struct.unpack_from("<6d", raw, 179)
    return dict(system=system, software=software, pf=pf, rlen=rlen, npts=npts, scale=scale,
                offset=offset, minx=minx, maxx=maxx, miny=miny, maxy=maxy, minz=minz, maxz=maxz)


def main():
    members, out = sys.argv[1], sys.argv[2]
    rows = [l.split("\t") for l in open(members, encoding="utf-8").read().splitlines()[1:]]
    laz = [r for r in rows if re.fullmatch(r"[A-Z]{2}\d{4}_22_mo\.laz", r[2])]
    zips = sorted({r[0] for r in rows})
    print(f"zips={len(zips)} laz_members={len(laz)} laz_bytes={sum(int(r[6]) for r in laz)}")
    picks = []
    for z in zips:
        elig = sorted((r for r in laz if r[0] == z and MIN_BYTES <= int(r[6]) <= MAX_BYTES),
                      key=lambda r: r[2])
        if elig:
            picks.append(elig[0])
    print(f"zips_with_eligible={len(picks)}")
    res = ["zip\tmember\tcrc32\tcompressed_size\tuncompressed_size\tspan_start\tspan_end_incl"
           "\tdata_offset\tpoint_count\tmin_z\tmax_z\turl"]
    tot_c = tot_pts = 0
    for z, _zs, name, method, _fl, crc, csize, usize, off, end in picks:
        csize, usize, off, end = int(csize), int(usize), int(off), int(end)
        if method != "8":
            raise SystemExit(f"{name}: method {method}")
        url = BASE + z
        head = curl_range(url, off, off + 30 + 256 + PROBE - 1)
        (sig, _v, flags, meth, _t, _d, _crc, _cs, _us, nlen, xlen) = struct.unpack_from("<IHHHHHIIIHH", head, 0)
        if sig != 0x04034B50 or meth != 8 or flags & 0x8:
            raise SystemExit(f"{name}: bad local header sig={sig:x} method={meth} flags={flags}")
        if head[30:30 + nlen].decode("cp437") != name:
            raise SystemExit(f"{name}: local name mismatch")
        data_off = off + 30 + nlen + xlen
        if data_off + csize != end:
            raise SystemExit(f"{name}: span {off}..{end} != header+data {data_off}+{csize}")
        d = zlib.decompressobj(-15)
        raw = d.decompress(head[30 + nlen + xlen:])
        h = las_header(raw)
        if (h["pf"], h["rlen"], h["scale"], h["offset"][2]) != (0x83, 34, (0.001,) * 3, 0.0):
            raise SystemExit(f"{name}: unexpected layout {h}")
        if h["system"] != "Leica Pegasus TRK":
            raise SystemExit(f"{name}: system {h['system']!r}")
        tot_c += csize
        tot_pts += h["npts"]
        res.append(f"{z}\t{name}\t{crc}\t{csize}\t{usize}\t{off}\t{end - 1}\t{data_off}\t{h['npts']}"
                   f"\t{h['minz']!r}\t{h['maxz']!r}\t{url}")
        print(f"{name} csize={csize} points={h['npts']} z={h['minz']}..{h['maxz']} "
              f"sw={h['software']!r}", flush=True)
    open(out, "w", encoding="utf-8").write("\n".join(res) + "\n")
    print(f"tiles={len(res) - 1} compressed_bytes={tot_c} points={tot_pts} primary_bytes={4 * tot_pts}")


if __name__ == "__main__":
    main()
