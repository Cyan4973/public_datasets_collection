"""Resolve the pinned selection from a tail range of supershear_transition.zip
and a short prefix range of every selected member (discover.sh fetches both).

  discover.py <tail.bin> <total_size> <prefix_dir> > selection.tsv

For each data/<group>/<case>/stn_data/sliprate_data_stn_<k>.mat member it
records the byte range [local header, next local header), compressed and
uncompressed sizes and CRC-32 from the central directory, and the dims of the
MAT variable 'vdat', read by partially inflating the member prefix and the
vdat miCOMPRESSED stream (only the array-flags, dims and name subelements are
needed).
"""
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import zipcd  # noqa: E402


def vdat_dims(prefix, name):
    fnl, exl = struct.unpack_from("<HH", prefix, 26)
    if prefix[30:30 + fnl].decode() != name:
        raise SystemExit(f"prefix of {name}: local header name mismatch")
    mat = zlib.decompressobj(-15).decompress(prefix[30 + fnl + exl:])
    if not mat.startswith(b"MATLAB 5.0 MAT-file"):
        raise SystemExit(f"{name}: not MAT v5")
    off = 128
    seen = []
    while off + 8 <= len(mat):
        t, n = struct.unpack_from("<II", mat, off)
        if t != 15:
            raise SystemExit(f"{name}: top-level type {t} at {off}")
        m = zlib.decompressobj().decompress(mat[off + 8:off + 8 + min(n, 4096)])
        if struct.unpack_from("<I", m, 0)[0] != 14:
            raise SystemExit(f"{name}: compressed element is not miMATRIX")
        dt, dn = struct.unpack_from("<II", m, 24)
        dims = struct.unpack_from(f"<{dn // 4}i", m, 32)
        p = 32 + ((dn + 7) & ~7)
        nt = struct.unpack_from("<I", m, p)[0]
        if nt >> 16:
            nn = nt >> 16
            vname = m[p + 4:p + 4 + nn].decode()
        else:
            nn = struct.unpack_from("<I", m, p + 4)[0]
            vname = m[p + 8:p + 8 + nn].decode()
        seen.append(vname)
        if vname == "vdat":
            return list(dims), seen
        off += 8 + n
    raise SystemExit(f"{name}: vdat header not within prefix (saw {seen})")


def main():
    tail = open(sys.argv[1], "rb").read()
    total = int(sys.argv[2])
    pdir = sys.argv[3]
    ents, _ = zipcd.parse_tail(tail, total)
    sel = zipcd.selected(ents)
    cols = ["group", "case", "station", "member", "range_start", "range_end", "csize", "usize",
            "crc32", "vdat_rows", "vdat_cols", "var_order"]
    print("\t".join(cols))
    for g, c, k, e in sel:
        pf = os.path.join(pdir, f"{g}__{c}__stn{k}.prefix")
        dims, seen = vdat_dims(open(pf, "rb").read(), e["name"])
        if len(dims) != 2:
            raise SystemExit(f"{e['name']}: vdat rank {len(dims)}")
        print("\t".join(map(str, [g, c, k, e["name"], e["lho"], e["range_end"], e["csize"], e["usize"],
                                  e["crc"], dims[0], dims[1], ",".join(seen)])))


if __name__ == "__main__":
    main()
