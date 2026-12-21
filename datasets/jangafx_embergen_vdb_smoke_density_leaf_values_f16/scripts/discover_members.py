"""Regenerate scripts/members.tsv from a fetched GroundExplosionVDB.zip tail.

Documents how the pinned member table was derived (not called by the pipeline).
Fetch the tail first, e.g.
  curl -r 694053302-694118837 -o tail.bin "<direct link scraped from the file page>"
then: python3 -I discover_members.py tail.bin > members.tsv

Selection: frames 10..174 step 4 (42 frames). Frames 0-9 are ignition ramp-up
(<= 1.9 MB raw, mostly empty bricks), frames 175-187 are dissipation and
188-199 are 1.7 KB empty files.
"""
import struct
import sys

ZIP_SIZE = 694118838
d = open(sys.argv[1], "rb").read()
base = ZIP_SIZE - len(d)
i = d.rfind(b"PK\x05\x06")
_, _, _, _, n, cdsize, cdoff, _ = struct.unpack_from("<IHHHHIIH", d, i)
p = cdoff - base
entries = []
for _ in range(n):
    (_, _, _, fl, meth, _, _, crc, cs, us, nl, el, cl, _, _, _, lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", d, p)
    entries.append((d[p + 46:p + 46 + nl].decode(), fl, meth, crc, cs, us, lho))
    p += 46 + nl + el + cl
offsets = sorted(e[6] for e in entries) + [cdoff]
want = {f"ground_explosion/ground_explosion_VDB/ground_explosion_{k:04d}.vdb" for k in range(10, 175, 4)}
want |= {"LICENSE.txt", "README.txt"}
print("#member\tcrc32\tcompressed_size\tuncompressed_size\trange_start\trange_end")
for name, fl, meth, crc, cs, us, lho in entries:
    if name in want:
        assert fl == 0 and meth == 8
        print(f"{name}\t{crc:08x}\t{cs}\t{us}\t{lho}\t{offsets[offsets.index(lho) + 1] - 1}")
