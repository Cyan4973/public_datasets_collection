#!/usr/bin/env python3
"""Pure-stdlib reader for one whole (little-endian, v4) bigWig file.

Layout reference: Kent et al. 2010 (BigWig and BigBed), UCSC bbiFile.h /
bwgCreate.c / cirTree.c / bPlusTree.c.  All integers are little-endian
(magic 0x888FFC26 read LE).  Only the full-resolution data section is read;
zoom-level summaries are never touched.

Sub-commands used by the shell scripts:

  check FILE        structural check of a downloaded file (header, chrom tree,
                    R-tree tiling of the data section, chromosome inventory)
  selftest          build synthetic bigWigs and parse them (incl. negative cases)
"""
from __future__ import annotations

import struct
import sys
import zlib
from array import array

BIGWIG_MAGIC = 0x888FFC26
BPT_MAGIC = 0x78CA8C91
CIRTREE_MAGIC = 0x2468ACE0
HEADER_FMT = "<IHHQQQHHQQI"  # 56 bytes; extensionOffset (u64) follows at 56
ZOOM_FMT = "<IIQQ"  # 24 bytes per zoom level
SECTION_FMT = "<IIIIIBBH"  # 24 bytes
SECTION_TYPES = {1: "bedGraph", 2: "variableStep", 3: "fixedStep"}


class BigWigError(ValueError):
    pass


# ---------------------------------------------------------------- header --
def parse_header(blob: bytes) -> dict:
    if len(blob) < 64:
        raise BigWigError(f"file too short: {len(blob)} bytes")
    (magic, version, zoom_levels, chrom_tree_offset, full_data_offset,
     full_index_offset, field_count, defined_field_count, autosql_offset,
     total_summary_offset, uncompress_buf_size) = struct.unpack_from(HEADER_FMT, blob, 0)
    (extension_offset,) = struct.unpack_from("<Q", blob, 56)
    if magic != BIGWIG_MAGIC:
        raise BigWigError(f"bad bigWig magic 0x{magic:08x} (big-endian files unsupported)")
    if version < 3:
        raise BigWigError(f"unsupported bigWig version {version}")
    if not (64 + 24 * zoom_levels <= chrom_tree_offset < full_data_offset < full_index_offset <= len(blob)):
        raise BigWigError("inconsistent header offsets")
    zooms = []
    for i in range(zoom_levels):
        red, _res, data_off, index_off = struct.unpack_from(ZOOM_FMT, blob, 64 + 24 * i)
        zooms.append({"reduction": red, "data_offset": data_off, "index_offset": index_off})
    return {
        "version": version,
        "zoom_levels": zoom_levels,
        "chrom_tree_offset": chrom_tree_offset,
        "full_data_offset": full_data_offset,
        "full_index_offset": full_index_offset,
        "uncompress_buf_size": uncompress_buf_size,
        "zooms": zooms,
    }


def data_count(blob: bytes, hdr: dict) -> int:
    return struct.unpack_from("<Q", blob, hdr["full_data_offset"])[0]


# ------------------------------------------------------------ chrom tree --
def parse_chrom_tree(blob: bytes, hdr: dict) -> dict[str, tuple[int, int]]:
    """name -> (chromId, size).  chromIds are assigned in the B+ tree's
    lexical key order (1, 10, 11, ..., 19, 2, 20, ...), so they are looked up
    by name, never inferred from a numeric chromosome order."""
    off = hdr["chrom_tree_offset"]
    magic, _block_size, key_size, val_size, item_count, _r = struct.unpack_from("<IIIIQQ", blob, off)
    if magic != BPT_MAGIC:
        raise BigWigError(f"bad chrom B+ tree magic 0x{magic:08x}")
    if val_size != 8:
        raise BigWigError(f"unexpected chrom tree valSize {val_size}")
    chroms: dict[str, tuple[int, int]] = {}

    def walk(node_off: int, depth: int) -> None:
        if depth > 32:
            raise BigWigError("chrom tree too deep")
        is_leaf, _res, count = struct.unpack_from("<BBH", blob, node_off)
        p = node_off + 4
        for _ in range(count):
            key = blob[p:p + key_size].rstrip(b"\x00").decode("ascii")
            p += key_size
            if is_leaf:
                cid, csize = struct.unpack_from("<II", blob, p)
                if key in chroms:
                    raise BigWigError(f"duplicate chrom {key}")
                chroms[key] = (cid, csize)
            else:
                walk(struct.unpack_from("<Q", blob, p)[0], depth + 1)
            p += 8

    walk(off + 32, 0)
    if len(chroms) != item_count:
        raise BigWigError(f"chrom tree has {len(chroms)} leaves, header says {item_count}")
    if sorted(c[0] for c in chroms.values()) != list(range(len(chroms))):
        raise BigWigError("chrom ids are not 0..n-1")
    return chroms


# ----------------------------------------------------------------- R-tree --
def parse_rtree(blob: bytes, hdr: dict) -> tuple[dict, list[tuple]]:
    """Full-resolution cirTree.  Leaves: (c0, b0, c1, b1, offset, size)."""
    base = hdr["full_index_offset"]
    (magic, block_size, item_count, _sc, _sb, _ec, _eb, end_file_offset,
     items_per_slot, _res) = struct.unpack_from("<IIQIIIIQII", blob, base)
    if magic != CIRTREE_MAGIC:
        raise BigWigError(f"bad cirTree magic 0x{magic:08x}")
    leaves: list[tuple] = []

    def walk(off: int, depth: int) -> None:
        if depth > 32 or not (base < off < len(blob)):
            raise BigWigError("bad R-tree node")
        is_leaf, _r, count = struct.unpack_from("<BBH", blob, off)
        p = off + 4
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
        raise BigWigError(f"R-tree has {len(leaves)} leaves, header says {item_count}")
    return {"item_count": item_count, "end_file_offset": end_file_offset}, leaves


def plan_blocks(blob: bytes) -> tuple[dict, dict, dict[int, list[tuple]]]:
    """Return (header, chroms, {chromId: [(offset, size, start, end), ...]}).

    Fails unless all full-resolution blocks tile the data section without
    gaps in offset order, each block covers one chromosome, and the blocks of
    each chromosome are one consecutive run in genomic order.
    """
    hdr = parse_header(blob)
    chroms = parse_chrom_tree(blob, hdr)
    rhdr, leaves = parse_rtree(blob, hdr)
    if data_count(blob, hdr) != len(leaves):
        raise BigWigError(f"data count {data_count(blob, hdr)} != R-tree leaves {len(leaves)}")
    leaves = sorted(leaves, key=lambda x: x[4])
    expect = hdr["full_data_offset"] + 8
    per: dict[int, list[tuple]] = {}
    order: list[int] = []
    for c0, b0, c1, b1, off, size in leaves:
        if off != expect:
            raise BigWigError(f"data blocks do not tile: expected offset {expect}, got {off}")
        if c0 != c1:
            raise BigWigError(f"block at {off} spans chroms {c0}..{c1}")
        if c0 not in per:
            per[c0] = []
            order.append(c0)
        elif order[-1] != c0:
            raise BigWigError(f"chromId {c0} blocks are not consecutive")
        if per[c0] and (b0, b1) < (per[c0][-1][2], per[c0][-1][3]):
            raise BigWigError(f"chromId {c0} blocks are not in genomic order")
        per[c0].append((off, size, b0, b1))
        expect = off + size
    if expect != rhdr["end_file_offset"] or expect != hdr["full_index_offset"]:
        raise BigWigError("data section end does not match index start")
    return hdr, chroms, per


# ----------------------------------------------------------- data blocks --
def decode_chrom(blob: bytes, blocks: list[tuple], chrom_id: int, chrom_size: int,
                 compressed: bool, keep_values: bool = True):
    """Decode every full-resolution block of one chromosome.

    Returns (values array('f') or None, stats).  Only type-1 (bedGraph)
    sections are accepted; types 2/3 (variableStep/fixedStep) are fatal.
    """
    values = array("f") if keep_values else None
    n_items = covered = multi_bp = zero_len = 0
    prev_end = 0
    first_start = None
    for off, size, b0, b1 in blocks:
        raw = blob[off:off + size]
        if len(raw) != size:
            raise BigWigError("truncated block")
        data = zlib.decompress(raw) if compressed else raw
        cid, cstart, cend, _step, _span, stype, _r, count = struct.unpack_from(SECTION_FMT, data, 0)
        if cid != chrom_id:
            raise BigWigError(f"section chromId {cid} != {chrom_id}")
        if stype != 1:
            raise BigWigError(f"section type {stype} ({SECTION_TYPES.get(stype, '?')}) not supported")
        if count == 0 or len(data) != 24 + 12 * count:
            raise BigWigError(f"section length {len(data)} != 24 + 12*{count}")
        if cstart != b0 or cend != b1:
            raise BigWigError("section bounds disagree with R-tree leaf")
        recs = array("I")
        recs.frombytes(data[24:])
        if sys.byteorder != "little":
            recs.byteswap()
        starts, ends = recs[0::3], recs[1::3]
        if starts[0] != cstart or ends[-1] != cend:
            raise BigWigError("section header bounds disagree with items")
        pe = prev_end
        for s, e in zip(starts, ends):
            # Ensembl's writer emits a few zero-length items (start == end) at
            # its internal chunk boundaries; the next item starts at end + 1,
            # so the value belongs to the skipped base.  They are kept (one
            # value per stored item) and counted; overlaps/reversals are fatal.
            if s < pe or e < s:
                raise BigWigError(f"items overlap or reversed at {s}-{e} (prev end {pe})")
            if e == s:
                zero_len += 1
            elif e - s > 1:
                multi_bp += 1
            covered += e - s
            pe = e
        if pe > chrom_size:
            raise BigWigError("item beyond chromosome end")
        prev_end = pe
        if first_start is None:
            first_start = cstart
        if keep_values:
            vals = array("f")
            vals.frombytes(recs[2::3].tobytes())  # native-order bit patterns -> native floats
            values.extend(vals)
        n_items += count
    return values, {"items": n_items, "blocks": len(blocks), "first_start": first_start,
                    "last_end": prev_end, "covered_bp": covered, "multi_bp_items": multi_bp,
                    "zero_length_items": zero_len}


# -------------------------------------------------------------- selftest --
def build_synthetic(chrom_items: dict[str, list[tuple[int, int, float]]],
                    items_per_block: int = 3, zoom_levels: int = 2,
                    section_type: int = 1) -> bytes:
    """Write a minimal but layout-faithful bigWig (bedGraph sections, zlib).

    chromIds follow lexical (byte) order of names, as bedGraphToBigWig does;
    blocks are written in chromId order.  Chrom tree is two-level when there
    are more than 4 chroms so the non-leaf path is exercised.
    """
    names = sorted(chrom_items)
    ids = {n: i for i, n in enumerate(names)}
    sizes = {n: max(e for _, e, _ in chrom_items[n]) + 100 for n in names}
    key_size = max(len(n) for n in names)
    blocks = []
    for n in names:
        it = chrom_items[n]
        for i in range(0, len(it), items_per_block):
            ch = it[i:i + items_per_block]
            body = struct.pack(SECTION_FMT, ids[n], ch[0][0], ch[-1][1], 0, 0, section_type, 0, len(ch))
            body += b"".join(struct.pack("<IIf", s, e, v) for s, e, v in ch)
            blocks.append((ids[n], ch[0][0], ch[-1][1], zlib.compress(body)))
    header_len = 64 + 24 * zoom_levels
    total_summary_offset = header_len
    chrom_tree_offset = total_summary_offset + 40
    # B+ tree: leaves of up to 4 keys, one root above them if needed
    per_leaf = 4
    groups = [names[i:i + per_leaf] for i in range(0, len(names), per_leaf)]
    bpt = struct.pack("<IIIIQQ", BPT_MAGIC, per_leaf, key_size, 8, len(names), 0)
    node_base = chrom_tree_offset + 32
    if len(groups) == 1:
        bpt += struct.pack("<BBH", 1, 0, len(names))
        for n in names:
            bpt += n.encode().ljust(key_size, b"\x00") + struct.pack("<II", ids[n], sizes[n])
    else:
        root_len = 4 + len(groups) * (key_size + 8)
        leaf_len = 4 + per_leaf * (key_size + 8)
        root = struct.pack("<BBH", 0, 0, len(groups))
        leaves_b = b""
        for gi, g in enumerate(groups):
            root += g[0].encode().ljust(key_size, b"\x00") + struct.pack("<Q", node_base + root_len + gi * leaf_len)
            node = struct.pack("<BBH", 1, 0, len(g))
            for n in g:
                node += n.encode().ljust(key_size, b"\x00") + struct.pack("<II", ids[n], sizes[n])
            leaves_b += node.ljust(leaf_len, b"\x00")
        bpt += root + leaves_b
    full_data_offset = chrom_tree_offset + len(bpt)
    data = struct.pack("<Q", len(blocks))
    offsets = []
    for b in blocks:
        offsets.append((full_data_offset + len(data), len(b[3])))
        data += b[3]
    full_index_offset = full_data_offset + len(data)
    leaf_groups = [list(range(i, min(i + 2, len(blocks)))) for i in range(0, len(blocks), 2)]
    root_size = 4 + 24 * len(leaf_groups)
    pos = full_index_offset + 48 + root_size
    root = struct.pack("<BBH", 0, 0, len(leaf_groups))
    leaf_nodes = []
    for grp in leaf_groups:
        node = struct.pack("<BBH", 1, 0, len(grp))
        for j in grp:
            cid, s, e, _ = blocks[j]
            node += struct.pack("<IIIIQQ", cid, s, cid, e, offsets[j][0], offsets[j][1])
        g0, g1 = blocks[grp[0]], blocks[grp[-1]]
        root += struct.pack("<IIIIQ", g0[0], g0[1], g1[0], g1[2], pos)
        leaf_nodes.append(node)
        pos += len(node)
    rt = struct.pack("<IIQIIIIQII", CIRTREE_MAGIC, 2, len(blocks), blocks[0][0], blocks[0][1],
                     blocks[-1][0], blocks[-1][2], full_index_offset, 1, 0)
    rt += root + b"".join(leaf_nodes)
    zoom_data_offset = full_index_offset + len(rt)
    zoom_blob = b"\xEE" * 64  # garbage: must never be read
    hdr = struct.pack(HEADER_FMT, BIGWIG_MAGIC, 4, zoom_levels, chrom_tree_offset,
                      full_data_offset, full_index_offset, 0, 0, 0, total_summary_offset, 32768)
    hdr += struct.pack("<Q", 0)
    for z in range(zoom_levels):
        hdr += struct.pack(ZOOM_FMT, 40 * 4 ** z, 0, zoom_data_offset, zoom_data_offset + 32)
    return hdr + b"\x00" * 40 + bpt + data + rt + zoom_blob


def selftest() -> None:
    import random
    rng = random.Random(113)
    items = {}
    names = ["1", "2", "9", "10", "11", "19", "20", "21", "22", "CAAJGN020000003.1"]
    for n in names:
        pos = rng.randrange(0, 50)
        lst = []
        for _ in range(rng.randrange(4, 14)):
            s = pos + (rng.randrange(0, 5) if rng.random() < 0.3 else 0)
            e = s + (1 if rng.random() < 0.8 else rng.randrange(2, 40))
            lst.append((s, e, round(rng.uniform(-12.0, 6.0), 3)))
            pos = e
        items[n] = lst
    # zero-length item as written by Ensembl at chunk boundaries: [p, p) then [p+1, ...)
    lst = items["2"]
    p = lst[-1][1] + 3
    lst += [(p, p, 1.25), (p + 1, p + 2, -0.5)]
    blob = build_synthetic(items)
    hdr, chroms, per = plan_blocks(blob)
    # lexical id order: "1" < "10" < "11" < "19" < "2" < "20" ...
    assert chroms["1"][0] == 0 and chroms["10"][0] == 1 and chroms["2"][0] == 4, chroms
    for n in names:
        cid, csize = chroms[n]
        vals, st = decode_chrom(blob, per[cid], cid, csize, True)
        want = array("f", [v for _, _, v in items[n]])
        assert vals.tobytes() == want.tobytes(), n
        assert st["items"] == len(items[n])
        assert st["covered_bp"] == sum(e - s for s, e, _ in items[n])
        assert st["zero_length_items"] == sum(1 for s, e, _ in items[n] if e == s)
    assert decode_chrom(blob, per[chroms["2"][0]], chroms["2"][0], chroms["2"][1], True)[1]["zero_length_items"] == 1
    # negative: overlapping and reversed items must be fatal
    for bad_items in ([(10, 20, 1.0), (15, 30, 2.0), (40, 41, 3.0)], [(10, 20, 1.0), (30, 25, 2.0), (40, 41, 3.0)]):
        b3 = build_synthetic({"1": bad_items, "2": [(5, 6, 0.5)]})
        h3, c3, p3 = plan_blocks(b3)
        try:
            decode_chrom(b3, p3[c3["1"][0]], c3["1"][0], c3["1"][1], True)
            raise AssertionError(f"bad items accepted: {bad_items}")
        except BigWigError:
            pass
    # negative: section type 2 / 3 must be fatal
    for t in (2, 3):
        b2 = build_synthetic(items, section_type=t)
        h2, c2, p2 = plan_blocks(b2)
        cid, csize = c2["1"]
        try:
            decode_chrom(b2, p2[cid], cid, csize, True)
            raise AssertionError(f"type {t} accepted")
        except BigWigError:
            pass
    bad = bytearray(blob)
    struct.pack_into("<I", bad, 0, 0x12345678)
    try:
        parse_header(bytes(bad))
        raise AssertionError("bad magic accepted")
    except BigWigError:
        pass
    cid, csize = chroms["2"]
    try:
        decode_chrom(blob, per[cid], cid + 1, csize, True)
        raise AssertionError("wrong chromId accepted")
    except BigWigError:
        pass
    try:
        plan_blocks(blob[:hdr["full_index_offset"] + 60])
        raise AssertionError("truncated index accepted")
    except (BigWigError, struct.error):
        pass
    print(f"selftest ok: {len(names)} chroms, {sum(len(v) for v in items.values())} items, "
          "lexical chromId order, zero-length items, overlap and type-2/3 rejection checked")


# ------------------------------------------------------------------- CLI --
def check(path: str) -> None:
    with open(path, "rb") as fh:
        blob = fh.read()
    hdr, chroms, per = plan_blocks(blob)
    if not hdr["uncompress_buf_size"]:
        raise BigWigError("uncompressed bigWig not expected")
    by_id = {cid: (n, sz) for n, (cid, sz) in chroms.items()}
    nblocks = sum(len(v) for v in per.values())
    print(f"bigwig ok version={hdr['version']} zoom_levels={hdr['zoom_levels']} chroms={len(chroms)} "
          f"chroms_with_data={len(per)} blocks={nblocks}")
    for cid in sorted(per):
        n, sz = by_id[cid]
        print(f"  chromId={cid} name={n} size={sz} blocks={len(per[cid])}")


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "check":
        check(argv[1])
    elif argv[0] == "selftest":
        selftest()
    else:
        print(f"unknown command {argv[0]}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except BigWigError as exc:
        print(f"FATAL bigWig: {exc}", file=sys.stderr)
        sys.exit(1)
