#!/usr/bin/env python3
"""Pure-stdlib bigBed reader for whole (locally downloaded) files.

Layout reference: Kent et al. 2010 (BigWig and BigBed), UCSC bbiFile.h /
bbiRead.c / bigBed.c.  All integers are little-endian (magic 0x8789F2EB read
LE; byte-swapped files are rejected).

File layout used here:

* 64-byte fixed header: magic u32, version u16, zoomLevels u16,
  chromTreeOffset u64, fullDataOffset u64, fullIndexOffset u64,
  fieldCount u16, definedFieldCount u16, autoSqlOffset u64,
  totalSummaryOffset u64, uncompressBufSize u32, extensionOffset u64.
* chromosome B+ tree (magic 0x78CA8C91): key = chrom name, value =
  (chromId u32, chromSize u32).
* full data section at fullDataOffset: u64 record count, then data blocks
  (zlib streams when uncompressBufSize > 0).  Each block holds records
  ``chromId u32, start u32, end u32, rest NUL-terminated``.
* full-resolution R-tree index (magic 0x2468ACE0) at fullIndexOffset whose
  leaves give (startChrom, startBase, endChrom, endBase, offset, size) per
  data block.

Sub-commands:

  check FILE           decode the whole file and print a validation summary
  selftest             build a synthetic bigBed and parse it (incl. negatives)
"""
from __future__ import annotations

import struct
import sys
import zlib

BIGBED_MAGIC = 0x8789F2EB
BPT_MAGIC = 0x78CA8C91
CIRTREE_MAGIC = 0x2468ACE0
HEADER_FMT = "<IHHQQQHHQQIQ"  # 64 bytes
ZOOM_FMT = "<IIQQ"


class BigBedError(ValueError):
    pass


def parse_header(blob: bytes) -> dict:
    if len(blob) < 64:
        raise BigBedError(f"file too short: {len(blob)} bytes")
    (magic, version, zoom_levels, chrom_tree_offset, full_data_offset,
     full_index_offset, field_count, defined_field_count, autosql_offset,
     total_summary_offset, uncompress_buf_size, extension_offset) = struct.unpack_from(HEADER_FMT, blob, 0)
    if magic != BIGBED_MAGIC:
        raise BigBedError(f"bad bigBed magic 0x{magic:08x}")
    if version < 3:
        raise BigBedError(f"unsupported bigBed version {version}")
    if not (64 + 24 * zoom_levels <= chrom_tree_offset < full_data_offset < full_index_offset < len(blob)):
        raise BigBedError("inconsistent header offsets")
    return {
        "version": version, "zoom_levels": zoom_levels,
        "chrom_tree_offset": chrom_tree_offset, "full_data_offset": full_data_offset,
        "full_index_offset": full_index_offset, "field_count": field_count,
        "defined_field_count": defined_field_count, "autosql_offset": autosql_offset,
        "total_summary_offset": total_summary_offset,
        "uncompress_buf_size": uncompress_buf_size, "extension_offset": extension_offset,
    }


def parse_chrom_tree(blob: bytes, hdr: dict) -> dict[str, tuple[int, int]]:
    """name -> (chromId, chromSize)."""
    off = hdr["chrom_tree_offset"]
    magic, _bs, key_size, val_size, item_count, _r = struct.unpack_from("<IIIIQQ", blob, off)
    if magic != BPT_MAGIC:
        raise BigBedError(f"bad chrom B+ tree magic 0x{magic:08x}")
    if val_size != 8:
        raise BigBedError(f"unexpected chrom tree valSize {val_size}")
    chroms: dict[str, tuple[int, int]] = {}

    def walk(node_off: int, depth: int) -> None:
        if depth > 32:
            raise BigBedError("chrom tree too deep")
        is_leaf, _res, count = struct.unpack_from("<BBH", blob, node_off)
        p = node_off + 4
        for _ in range(count):
            key = blob[p:p + key_size].rstrip(b"\x00").decode("ascii")
            p += key_size
            if is_leaf:
                cid, csize = struct.unpack_from("<II", blob, p)
                if key in chroms:
                    raise BigBedError(f"duplicate chrom {key}")
                chroms[key] = (cid, csize)
            else:
                walk(struct.unpack_from("<Q", blob, p)[0], depth + 1)
            p += 8

    walk(off + 32, 0)
    if len(chroms) != item_count:
        raise BigBedError(f"chrom tree has {len(chroms)} leaves, header says {item_count}")
    ids = sorted(c[0] for c in chroms.values())
    if ids != list(range(len(ids))):
        raise BigBedError("chrom ids are not 0..n-1")
    return chroms


def parse_rtree_leaves(blob: bytes, hdr: dict) -> list[tuple]:
    """Leaves (c0, b0, c1, b1, offset, size) of the full-resolution R-tree."""
    base = hdr["full_index_offset"]
    (magic, _bs, item_count, _sc, _sb, _ec, _eb, end_file_offset,
     _ips, _res) = struct.unpack_from("<IIQIIIIQII", blob, base)
    if magic != CIRTREE_MAGIC:
        raise BigBedError(f"bad cirTree magic 0x{magic:08x}")
    leaves: list[tuple] = []

    def walk(node_off: int, depth: int) -> None:
        if depth > 32 or node_off + 4 > len(blob):
            raise BigBedError("R-tree too deep or node outside file")
        is_leaf, _r, count = struct.unpack_from("<BBH", blob, node_off)
        p = node_off + 4
        if is_leaf:
            for _ in range(count):
                leaves.append(struct.unpack_from("<IIIIQQ", blob, p))
                p += 32
        else:
            for _ in range(count):
                walk(struct.unpack_from("<IIIIQ", blob, p)[4], depth + 1)
                p += 24

    walk(base + 48, 0)
    if len(leaves) != item_count:
        raise BigBedError(f"R-tree has {len(leaves)} leaves, header says {item_count}")
    leaves.sort(key=lambda x: x[4])
    expect = hdr["full_data_offset"] + 8
    for lf in leaves:
        if lf[4] != expect:
            raise BigBedError(f"data blocks do not tile: expected offset {expect}, got {lf[4]}")
        expect = lf[4] + lf[5]
    if expect != end_file_offset or expect != hdr["full_index_offset"]:
        raise BigBedError("data section end does not match index start")
    return leaves


def iter_records(blob: bytes, hdr: dict, leaves: list[tuple]):
    """Yield (chromId, start, end, rest_bytes) in file order."""
    compressed = hdr["uncompress_buf_size"] > 0
    for c0, b0, c1, b1, off, size in leaves:
        raw = blob[off:off + size]
        data = zlib.decompress(raw) if compressed else raw
        if compressed and len(data) > hdr["uncompress_buf_size"]:
            raise BigBedError("block larger than uncompressBufSize")
        p = 0
        n = len(data)
        first = True
        last = None
        while p < n:
            if p + 12 > n:
                raise BigBedError("truncated record header")
            cid, s, e = struct.unpack_from("<III", data, p)
            q = data.find(b"\x00", p + 12)
            if q < 0:
                raise BigBedError("unterminated rest string")
            if first:
                if (cid, s) != (c0, b0):
                    raise BigBedError("first record disagrees with R-tree leaf start")
                first = False
            last = (cid, e)
            yield cid, s, e, data[p + 12:q]
            p = q + 1
        if last is None:
            raise BigBedError("empty data block")
        if last != (c1, b1):
            raise BigBedError("last record disagrees with R-tree leaf end")


def record_count(blob: bytes, hdr: dict) -> int:
    return struct.unpack_from("<Q", blob, hdr["full_data_offset"])[0]


# -------------------------------------------------------------- selftest --
def build_synthetic(chrom_sizes: dict[str, int], records: list[tuple[str, int, int, str]],
                    items_per_block: int = 3, compress: bool = True) -> bytes:
    """Write a minimal, layout-faithful bigBed (bed4+ records, one zoom level).

    ``records`` must be sorted by (chromId, start); chromIds follow the sorted
    chrom names exactly as bedToBigBed assigns them.
    """
    names = sorted(chrom_sizes)
    cids = {n: i for i, n in enumerate(names)}
    key_size = max(len(n) for n in names)
    blocks = []  # (c0, b0, c1, b1, bytes)
    cur: list[tuple] = []

    def flush() -> None:
        if not cur:
            return
        body = b"".join(struct.pack("<III", cids[c], s, e) + r.encode() + b"\x00" for c, s, e, r in cur)
        blocks.append((cids[cur[0][0]], cur[0][1], cids[cur[-1][0]], cur[-1][2],
                       zlib.compress(body) if compress else body, len(body)))
        cur.clear()

    for rec in records:
        if cur and (len(cur) >= items_per_block or rec[0] != cur[-1][0]):
            flush()
        cur.append(rec)
    flush()
    zoom_levels = 1
    total_summary_offset = 64 + 24 * zoom_levels
    autosql = b"table bed\n\"x\"\n(\nstring chrom;\nuint chromStart;\nuint chromEnd;\nstring name;\n)\n\x00"
    autosql_offset = total_summary_offset + 40
    chrom_tree_offset = autosql_offset + len(autosql)
    # two-level chrom B+ tree when > 2 chroms, to exercise the non-leaf path
    bpt_hdr_len = 32
    groups = [names[i:i + 2] for i in range(0, len(names), 2)]
    root_len = 4 + len(groups) * (key_size + 8)
    pos = chrom_tree_offset + bpt_hdr_len + root_len
    root = struct.pack("<BBH", 0, 0, len(groups))
    leaves_b = b""
    for grp in groups:
        root += grp[0].encode().ljust(key_size, b"\x00") + struct.pack("<Q", pos)
        node = struct.pack("<BBH", 1, 0, len(grp))
        for n in grp:
            node += n.encode().ljust(key_size, b"\x00") + struct.pack("<II", cids[n], chrom_sizes[n])
        leaves_b += node
        pos += len(node)
    bpt = struct.pack("<IIIIQQ", BPT_MAGIC, 2, key_size, 8, len(names), 0) + root + leaves_b
    full_data_offset = chrom_tree_offset + len(bpt)
    data = struct.pack("<Q", len(records))
    offs = []
    for b in blocks:
        offs.append((full_data_offset + len(data), len(b[4])))
        data += b[4]
    full_index_offset = full_data_offset + len(data)
    lgroups = [list(range(i, min(i + 2, len(blocks)))) for i in range(0, len(blocks), 2)]
    rroot_len = 4 + 24 * len(lgroups)
    pos = full_index_offset + 48 + rroot_len
    rroot = struct.pack("<BBH", 0, 0, len(lgroups))
    rleaves = b""
    for grp in lgroups:
        node = struct.pack("<BBH", 1, 0, len(grp))
        for j in grp:
            c0, b0, c1, b1, _, _ = blocks[j]
            node += struct.pack("<IIIIQQ", c0, b0, c1, b1, offs[j][0], offs[j][1])
        g0, g1 = blocks[grp[0]], blocks[grp[-1]]
        rroot += struct.pack("<IIIIQ", g0[0], g0[1], g1[2], g1[3], pos)
        rleaves += node
        pos += len(node)
    rt = struct.pack("<IIQIIIIQII", CIRTREE_MAGIC, 2, len(blocks), blocks[0][0], blocks[0][1],
                     blocks[-1][2], blocks[-1][3], full_index_offset, 1, 0) + rroot + rleaves
    zoom_off = full_index_offset + len(rt)
    ubs = max(b[5] for b in blocks) if compress else 0
    hdr = struct.pack(HEADER_FMT, BIGBED_MAGIC, 4, zoom_levels, chrom_tree_offset, full_data_offset,
                      full_index_offset, 9, 9, autosql_offset, total_summary_offset, ubs, 0)
    hdr += struct.pack(ZOOM_FMT, 1000, 0, zoom_off, zoom_off + 32)
    return hdr + b"\x00" * 40 + autosql + bpt + data + rt + b"\x00" * 64


def synthetic_segmentation(seed: int = 11):
    """Random ChromHMM-like tiling: chrom sizes, and dense bed9 records."""
    import random
    rng = random.Random(seed)
    sizes = {"chr1": 200 * 57 + 37, "chr2": 200 * 40, "chr10": 200 * 33 + 199, "chrX": 200 * 21 + 1,
             "chrY": 200 * 9 + 50, "chrM": 16571}
    names = sorted(sizes)
    recs = []
    for n in names:
        nb = -(-sizes[n] // 200)
        b = 0
        while b < nb:
            run = min(nb - b, rng.choice([1, 1, 2, 3, 7, 15]))
            st = rng.randrange(1, 19)
            e = min((b + run) * 200, sizes[n])
            recs.append((n, b * 200, e, f"{st}_S{st}\x000\x00.".replace("\x00", "\t")))
            b += run
    return sizes, recs


def selftest() -> None:
    sizes, recs = synthetic_segmentation()
    for compress in (True, False):
        blob = build_synthetic(sizes, recs, items_per_block=4, compress=compress)
        hdr = parse_header(blob)
        chroms = parse_chrom_tree(blob, hdr)
        assert {k: v[1] for k, v in chroms.items()} == sizes
        leaves = parse_rtree_leaves(blob, hdr)
        got = list(iter_records(blob, hdr, leaves))
        names = sorted(sizes)
        want = [(names.index(c), s, e, r.encode()) for c, s, e, r in recs]
        assert got == want, "record mismatch"
        assert record_count(blob, hdr) == len(recs)
    # negatives
    blob = build_synthetic(sizes, recs, items_per_block=4)
    bad = bytearray(blob)
    struct.pack_into("<I", bad, 0, 0x888FFC26)
    try:
        parse_header(bytes(bad))
        raise AssertionError("bigWig magic accepted as bigBed")
    except BigBedError:
        pass
    hdr = parse_header(blob)
    leaves = parse_rtree_leaves(blob, hdr)
    bad = bytearray(blob)
    off = leaves[1][4]
    bad[off + 5] ^= 0xFF
    try:
        list(iter_records(bytes(bad), hdr, leaves))
        raise AssertionError("corrupt zlib block accepted")
    except (BigBedError, zlib.error):
        pass
    bad = bytearray(blob)
    struct.pack_into("<I", bad, hdr["chrom_tree_offset"], 0)
    try:
        parse_chrom_tree(bytes(bad), hdr)
        raise AssertionError("bad chrom tree accepted")
    except BigBedError:
        pass
    print(f"bigbed selftest ok: {len(sizes)} chroms, {len(recs)} records, {len(leaves)} blocks")


def check(path: str) -> None:
    with open(path, "rb") as fh:
        blob = fh.read()
    hdr = parse_header(blob)
    chroms = parse_chrom_tree(blob, hdr)
    leaves = parse_rtree_leaves(blob, hdr)
    n = 0
    for _ in iter_records(blob, hdr, leaves):
        n += 1
    if n != record_count(blob, hdr):
        raise BigBedError(f"decoded {n} records, header count {record_count(blob, hdr)}")
    print(f"bigbed ok version={hdr['version']} chroms={len(chroms)} blocks={len(leaves)} records={n} "
          f"fieldCount={hdr['field_count']} definedFieldCount={hdr['defined_field_count']}")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "selftest":
        selftest()
    elif argv[0] == "check":
        check(argv[1])
    else:
        print(f"unknown command {argv[0]}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (BigBedError, zlib.error, struct.error) as exc:
        print(f"FATAL bigBed: {exc}", file=sys.stderr)
        sys.exit(1)
