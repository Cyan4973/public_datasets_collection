#!/usr/bin/env python3
"""Validate one downloaded CA21_Bunds LAZ tile against its pinned sources.tsv facts.

The bucket's MinIO ETags are all-zero placeholders, so content cannot be
checked against a server digest. Checks instead: exact byte size; LAS 1.2
signature; compressed point data record format 2 with 29-byte records;
generating software 'Agisoft Metashape'; scale 0.001 on X, Y and Z; the
pinned legacy point count, header X offset and header X min/max; a LASzip VLR
present. Prints the SHA-256 on success (recorded in download_plan.tsv),
exits non-zero otherwise.
Usage: check_payload.py FILE SIZE POINT_COUNT X_OFFSET X_MIN X_MAX
"""
import hashlib
import struct
import sys


def main():
    path, size, count = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    x_offset, x_min, x_max = float(sys.argv[4]), float(sys.argv[5]), float(sys.argv[6])
    sha = hashlib.sha256()
    total = 0
    with open(path, "rb") as fh:
        head = fh.read(4096)
        fh.seek(0)
        while True:
            block = fh.read(8 << 20)
            if not block:
                break
            total += len(block)
            sha.update(block)
    if total != size:
        raise SystemExit(f"size mismatch: {total} != {size}")
    if len(head) < 227 or head[:4] != b"LASF" or head[24:26] != b"\x01\x02":
        raise SystemExit("not a LAS 1.2 file")
    software = head[58:90].rstrip(b"\0").decode("ascii", "replace")
    pf = head[104]
    (rlen,) = struct.unpack_from("<H", head, 105)
    (n,) = struct.unpack_from("<I", head, 107)
    scale = struct.unpack_from("<3d", head, 131)
    offset = struct.unpack_from("<3d", head, 155)
    hmax_x, hmin_x = struct.unpack_from("<2d", head, 179)
    if pf != 0x82 or rlen != 29:
        raise SystemExit(f"unexpected point format byte {pf} / record length {rlen}")
    if software != "Agisoft Metashape":
        raise SystemExit(f"unexpected generating software {software!r}")
    if scale != (0.001, 0.001, 0.001):
        raise SystemExit(f"unexpected scale {scale}")
    if n != count:
        raise SystemExit(f"point count {n} != pinned {count}")
    if offset[0] != x_offset or (hmin_x, hmax_x) != (x_min, x_max):
        raise SystemExit(f"X offset/bounds {offset[0]!r} {hmin_x!r}..{hmax_x!r} not as pinned")
    if b"laszip encoded" not in head:
        raise SystemExit("no LASzip VLR in the header region")
    print(sha.hexdigest())


if __name__ == "__main__":
    main()
