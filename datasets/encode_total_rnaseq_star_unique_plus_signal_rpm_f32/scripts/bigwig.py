#!/usr/bin/env python3
"""Pure-stdlib bigWig reader for partial (range-fetched) files.

The recipe never holds a whole bigWig.  For each file, download.sh fetches:

* ``head.bin``  -- bytes [0, fullDataOffset + 8): fixed header, zoom headers,
  autoSql, total summary, chromosome B+ tree, and the u64 data-section count.
* ``index.bin`` -- bytes [fullIndexOffset, first zoom dataOffset): the complete
  R-tree (cirTree) index of full-resolution data blocks.
* ``<chrom>.bin`` -- the contiguous byte span holding every full-resolution
  data block of one chromosome, as located by the R-tree.

Layout reference: Kent et al. 2010 (BigWig and BigBed), UCSC bbiFile.h /
bwgCreate.c.  All integers are little-endian (magic 0x888FFC26 read LE).

Sub-commands used by the shell scripts:

  head-need   HEAD                       -> bytes required for head.bin
  index-range HEAD FILE_SIZE             -> "start end_inclusive" of the R-tree
  plan        HEAD INDEX CHROMS          -> TSV of contiguous per-chrom spans
  check-span  HEAD INDEX CHROM SPAN      -> decompress + validate one span,
                                            including the RPM lattice fit
  selftest                               -> build a synthetic bigWig and parse it
"""
from __future__ import annotations

import collections
import math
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
def parse_header(head: bytes) -> dict:
    if len(head) < 64:
        raise BigWigError(f"header too short: {len(head)} bytes")
    (magic, version, zoom_levels, chrom_tree_offset, full_data_offset,
     full_index_offset, field_count, defined_field_count, autosql_offset,
     total_summary_offset, uncompress_buf_size) = struct.unpack_from(HEADER_FMT, head, 0)
    (extension_offset,) = struct.unpack_from("<Q", head, 56)
    if magic != BIGWIG_MAGIC:
        raise BigWigError(f"bad bigWig magic 0x{magic:08x} (big-endian files unsupported)")
    if version < 3:
        raise BigWigError(f"unsupported bigWig version {version}")
    if not (64 + 24 * zoom_levels <= chrom_tree_offset < full_data_offset < full_index_offset):
        raise BigWigError("inconsistent header offsets")
    zooms = []
    need = 64 + 24 * zoom_levels
    if len(head) < need:
        raise BigWigError("header truncated before zoom headers")
    for i in range(zoom_levels):
        red, _res, data_off, index_off = struct.unpack_from(ZOOM_FMT, head, 64 + 24 * i)
        zooms.append({"reduction": red, "data_offset": data_off, "index_offset": index_off})
    return {
        "version": version,
        "zoom_levels": zoom_levels,
        "chrom_tree_offset": chrom_tree_offset,
        "full_data_offset": full_data_offset,
        "full_index_offset": full_index_offset,
        "field_count": field_count,
        "defined_field_count": defined_field_count,
        "autosql_offset": autosql_offset,
        "total_summary_offset": total_summary_offset,
        "uncompress_buf_size": uncompress_buf_size,
        "extension_offset": extension_offset,
        "zooms": zooms,
    }


def head_need(head: bytes) -> int:
    return parse_header(head)["full_data_offset"] + 8


def index_range(hdr: dict, file_size: int) -> tuple[int, int]:
    """[start, end) of the full-resolution R-tree index."""
    start = hdr["full_index_offset"]
    if not hdr["zooms"]:
        raise BigWigError("no zoom levels: cannot bound the R-tree index range")
    end = min(z["data_offset"] for z in hdr["zooms"])
    if not (start < end <= file_size):
        raise BigWigError(f"bad index range {start}..{end} for file size {file_size}")
    return start, end


def data_count(head: bytes, hdr: dict) -> int:
    off = hdr["full_data_offset"]
    if len(head) < off + 8:
        raise BigWigError("head.bin does not reach the data-section count")
    return struct.unpack_from("<Q", head, off)[0]


# ------------------------------------------------------------ chrom tree --
def parse_chrom_tree(head: bytes, hdr: dict) -> dict[str, tuple[int, int]]:
    off = hdr["chrom_tree_offset"]
    magic, block_size, key_size, val_size, item_count, _r = struct.unpack_from("<IIIIQQ", head, off)
    if magic != BPT_MAGIC:
        raise BigWigError(f"bad chrom B+ tree magic 0x{magic:08x}")
    if val_size != 8:
        raise BigWigError(f"unexpected chrom tree valSize {val_size}")
    chroms: dict[str, tuple[int, int]] = {}

    def walk(node_off: int, depth: int) -> None:
        if depth > 32:
            raise BigWigError("chrom tree too deep")
        is_leaf, _res, count = struct.unpack_from("<BBH", head, node_off)
        p = node_off + 4
        for _ in range(count):
            key = head[p:p + key_size].rstrip(b"\x00").decode("ascii")
            p += key_size
            if is_leaf:
                cid, csize = struct.unpack_from("<II", head, p)
                p += 8
                if key in chroms:
                    raise BigWigError(f"duplicate chrom {key}")
                chroms[key] = (cid, csize)
            else:
                (child,) = struct.unpack_from("<Q", head, p)
                p += 8
                walk(child, depth + 1)

    walk(off + 32, 0)
    if len(chroms) != item_count:
        raise BigWigError(f"chrom tree has {len(chroms)} leaves, header says {item_count}")
    ids = sorted(c[0] for c in chroms.values())
    if ids != list(range(len(ids))):
        raise BigWigError("chrom ids are not 0..n-1")
    return chroms


# ----------------------------------------------------------------- R-tree --
def parse_rtree(index: bytes, index_start: int) -> tuple[dict, list[tuple]]:
    """Return (rtree header, leaf list).  Leaves: (c0, b0, c1, b1, offset, size)."""
    def at(file_off: int) -> int:
        rel = file_off - index_start
        if rel < 0 or rel >= len(index):
            raise BigWigError(f"R-tree offset {file_off} outside fetched index range")
        return rel

    (magic, block_size, item_count, sc, sb, ec, eb, end_file_offset,
     items_per_slot, _res) = struct.unpack_from("<IIQIIIIQII", index, 0)
    if magic != CIRTREE_MAGIC:
        raise BigWigError(f"bad cirTree magic 0x{magic:08x}")
    rhdr = {"block_size": block_size, "item_count": item_count,
            "end_file_offset": end_file_offset, "items_per_slot": items_per_slot}
    leaves: list[tuple] = []

    def walk(file_off: int, depth: int) -> None:
        if depth > 32:
            raise BigWigError("R-tree too deep")
        rel = at(file_off)
        is_leaf, _r, count = struct.unpack_from("<BBH", index, rel)
        p = rel + 4
        if is_leaf:
            for _ in range(count):
                leaves.append(struct.unpack_from("<IIIIQQ", index, p))
                p += 32
        else:
            for _ in range(count):
                child = struct.unpack_from("<IIIIQ", index, p)[4]
                p += 24
                walk(child, depth + 1)

    walk(index_start + 48, 0)
    if len(leaves) != item_count:
        raise BigWigError(f"R-tree has {len(leaves)} leaves, header says {item_count}")
    return rhdr, leaves


def plan_spans(head: bytes, index: bytes, chrom_names: list[str]) -> list[dict]:
    """Locate, for each requested chromosome, the contiguous byte span of its blocks.

    Fails unless (a) all blocks of the data section tile it without gaps in
    offset order, (b) every block covers exactly one chromosome, and (c) the
    blocks of each requested chromosome form one run of consecutive blocks.
    """
    hdr = parse_header(head)
    chroms = parse_chrom_tree(head, hdr)
    rhdr, leaves = parse_rtree(index, hdr["full_index_offset"])
    n_sections = data_count(head, hdr)
    if n_sections != len(leaves):
        raise BigWigError(f"data count {n_sections} != R-tree leaves {len(leaves)}")
    leaves = sorted(leaves, key=lambda x: x[4])
    expect = hdr["full_data_offset"] + 8
    for c0, b0, c1, b1, off, size in leaves:
        if off != expect:
            raise BigWigError(f"data blocks do not tile: expected offset {expect}, got {off}")
        if c0 != c1:
            raise BigWigError(f"block at {off} spans chroms {c0}..{c1}")
        expect = off + size
    if expect != rhdr["end_file_offset"] or expect != hdr["full_index_offset"]:
        raise BigWigError("data section end does not match index start")
    out = []
    for name in chrom_names:
        if name not in chroms:
            raise BigWigError(f"chrom {name} missing from chrom tree")
        cid, csize = chroms[name]
        idx = [i for i, lf in enumerate(leaves) if lf[0] == cid]
        if not idx:
            raise BigWigError(f"chrom {name} has no data blocks")
        if idx != list(range(idx[0], idx[-1] + 1)):
            raise BigWigError(f"chrom {name} blocks are not consecutive")
        blocks = [leaves[i] for i in idx]
        for prev, cur in zip(blocks, blocks[1:]):
            if (cur[1], cur[3]) < (prev[1], prev[3]):
                raise BigWigError(f"chrom {name} blocks are not in genomic order")
        start = blocks[0][4]
        end = blocks[-1][4] + blocks[-1][5]
        out.append({"chrom": name, "chrom_id": cid, "chrom_size": csize,
                    "start": start, "end": end, "n_blocks": len(blocks),
                    "blocks": [(b[4], b[5], b[1], b[3]) for b in blocks]})
    return out


# ----------------------------------------------------------- data blocks --
def decode_span(span: bytes, plan: dict, compressed: bool, keep_values: bool = True):
    """Decode every block of one chromosome span.

    Returns (values array('f') or None, stats dict).  Only type-1 (bedGraph)
    sections are accepted; anything else is a hard error.
    """
    if len(span) != plan["end"] - plan["start"]:
        raise BigWigError(f"span size {len(span)} != planned {plan['end'] - plan['start']}")
    values = array("f") if keep_values else None
    n_items = 0
    prev_end = 0
    first_start = None
    covered = 0
    for off, size, b0, b1 in plan["blocks"]:
        rel = off - plan["start"]
        raw = span[rel:rel + size]
        if len(raw) != size:
            raise BigWigError("truncated block")
        data = zlib.decompress(raw) if compressed else raw
        (cid, cstart, cend, step, span_bp, stype, _r, count) = struct.unpack_from(SECTION_FMT, data, 0)
        if cid != plan["chrom_id"]:
            raise BigWigError(f"section chromId {cid} != {plan['chrom_id']}")
        if stype != 1:
            raise BigWigError(f"section type {stype} ({SECTION_TYPES.get(stype, '?')}) not supported")
        if len(data) != 24 + 12 * count or count == 0:
            raise BigWigError(f"section length {len(data)} != 24 + 12*{count}")
        if cstart != b0 or cend != b1:
            raise BigWigError("section bounds disagree with R-tree leaf")
        if cstart < prev_end:
            raise BigWigError("sections overlap / out of order")
        recs = array("I")
        recs.frombytes(data[24:])
        if sys.byteorder != "little":
            recs.byteswap()
        starts = recs[0::3]
        ends = recs[1::3]
        if starts[0] != cstart or ends[-1] != cend:
            raise BigWigError("section header bounds disagree with items")
        pe = prev_end
        for s, e in zip(starts, ends):
            if s < pe or e <= s:
                raise BigWigError(f"items overlap or empty at {s}-{e}")
            pe = e
            covered += e - s
        if ends[-1] > plan["chrom_size"]:
            raise BigWigError("item beyond chromosome end")
        prev_end = pe
        if first_start is None:
            first_start = cstart
        if keep_values:
            vals = array("f")
            vals.frombytes(recs[2::3].tobytes())
            values.extend(vals)
        n_items += count
    stats = {"items": n_items, "blocks": len(plan["blocks"]), "first_start": first_start,
             "last_end": prev_end, "covered_bp": covered}
    return values, stats


# ------------------------------------------------------------ RPM lattice --
def f32_ulp(v: float) -> float:
    """Spacing of IEEE binary32 values at |v| (normal range)."""
    if v == 0.0:
        return 2.0 ** -149
    return 2.0 ** (math.frexp(abs(v))[1] - 24)


def lattice_fit(values) -> dict:
    """Fit STAR's RPM lattice v ~= k * step (step = 1e6 / N_unique).

    STAR --outWigNorm RPM writes count * 1e6/N_unique as %.5f text, which
    bedGraphToBigWig parses to binary32.  So every stored value must lie
    within 0.5e-5 (decimal rounding) + 0.5 ulp32 (binary32 rounding) of an
    integer multiple k >= 1 of one per-file step.  The step is seeded with the
    smallest positive value (k = 1) and refined by least squares over
    progressively larger k.  Raises BigWigError if any value is off-lattice,
    negative/non-finite, or the implied N_unique is implausible.
    """
    counts = collections.Counter(values)
    for v in counts:
        if not math.isfinite(v) or v <= 0.0:
            raise BigWigError(f"value {v} is not a positive finite RPM")
    pos = sorted(counts)
    step = pos[0]
    for lim in (8, 64, 512, 4096, 1 << 62):
        num = den = 0.0
        for v, m in counts.items():
            k = round(v / step)
            if 1 <= k <= lim:
                num += k * v * m
                den += k * k * m
        step = num / den
    # Rigorous feasibility: with k fixed by the estimate, the set of steps
    # consistent with every value is the intersection of the intervals
    # [(v - tol)/k, (v + tol)/k]; it must be non-empty.
    lo, hi = 0.0, math.inf
    kmax = 0
    for v in pos:
        k = round(v / step)
        if k < 1:
            raise BigWigError(f"value {v} rounds to k={k} on step {step:.9g}")
        tol = 0.5e-5 + 0.5 * f32_ulp(v) + 1e-12
        lo = max(lo, (v - tol) / k)
        hi = min(hi, (v + tol) / k)
        kmax = max(kmax, k)
    if lo > hi:
        raise BigWigError(f"values are off the RPM lattice: no common step (k_max {kmax}, "
                          f"interval [{lo:.12g}, {hi:.12g}] empty)")
    step = (lo + hi) / 2
    n_unique = 1e6 / step
    if round(pos[0] / step) != 1:
        raise BigWigError("smallest value is not one read (k != 1)")
    if not (1e5 <= n_unique <= 1e10):
        raise BigWigError(f"implied unique-read count {n_unique:.4g} is implausible for RPM")
    return {"step": step, "step_lo": lo, "step_hi": hi, "n_unique": n_unique, "k_max": kmax,
            "distinct": len(counts)}


# -------------------------------------------------------------- selftest --
def _build_synthetic(chrom_items: dict[str, list[tuple[int, int, float]]],
                     items_per_block: int = 3, zoom_levels: int = 1) -> bytes:
    """Write a minimal but layout-faithful bigWig (bedGraph sections, zlib)."""
    names = sorted(chrom_items)
    chrom_ids = {n: i for i, n in enumerate(names)}
    sizes = {n: max(e for _, e, _ in chrom_items[n]) + 100 for n in names}
    key_size = max(len(n) for n in names)
    # blocks
    blocks = []  # (cid, start, end, compressed bytes)
    for n in names:
        it = chrom_items[n]
        for i in range(0, len(it), items_per_block):
            chunk = it[i:i + items_per_block]
            body = struct.pack(SECTION_FMT, chrom_ids[n], chunk[0][0], chunk[-1][1], 0, 0, 1, 0, len(chunk))
            body += b"".join(struct.pack("<IIf", s, e, v) for s, e, v in chunk)
            blocks.append((chrom_ids[n], chunk[0][0], chunk[-1][1], zlib.compress(body)))
    header_len = 64 + 24 * zoom_levels
    total_summary_offset = header_len
    chrom_tree_offset = total_summary_offset + 40
    bpt = struct.pack("<IIIIQQ", BPT_MAGIC, len(names), key_size, 8, len(names), 0)
    bpt += struct.pack("<BBH", 1, 0, len(names))
    for n in names:
        bpt += n.encode().ljust(key_size, b"\x00") + struct.pack("<II", chrom_ids[n], sizes[n])
    full_data_offset = chrom_tree_offset + len(bpt)
    data = struct.pack("<Q", len(blocks))
    offsets = []
    for b in blocks:
        offsets.append((full_data_offset + len(data), len(b[3])))
        data += b[3]
    full_index_offset = full_data_offset + len(data)
    # two-level R-tree: root non-leaf -> leaves of 2 items
    leaf_groups = [list(range(i, min(i + 2, len(blocks)))) for i in range(0, len(blocks), 2)]
    root_size = 4 + 24 * len(leaf_groups)
    leaf_base = full_index_offset + 48 + root_size
    leaf_nodes = []
    pos = leaf_base
    root = struct.pack("<BBH", 0, 0, len(leaf_groups))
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
    zoom_blob = b"\x00" * 64
    hdr = struct.pack(HEADER_FMT, BIGWIG_MAGIC, 4, zoom_levels, chrom_tree_offset,
                      full_data_offset, full_index_offset, 0, 0, 0, total_summary_offset, 32768)
    hdr += struct.pack("<Q", 0)
    for z in range(zoom_levels):
        hdr += struct.pack(ZOOM_FMT, 100 * (z + 1), 0, zoom_data_offset, zoom_data_offset + 32)
    summary = b"\x00" * 40
    return hdr + summary + bpt + data + rt + zoom_blob


def selftest() -> None:
    import random
    rng = random.Random(7)
    items = {}
    for n in ["chr1", "chr17", "chr2", "chrM"]:
        pos = rng.randrange(0, 50)
        lst = []
        for _ in range(rng.randrange(4, 12)):
            s = pos + rng.randrange(0, 5)
            e = s + rng.randrange(1, 40)
            lst.append((s, e, float(array("f", [round((1 if not lst else rng.randrange(1, 400)) * 1e6 / 37_123_457, 5)])[0])))
            pos = e
        items[n] = lst
    blob = _build_synthetic(items)
    hdr = parse_header(blob)
    assert head_need(blob) == hdr["full_data_offset"] + 8
    head = blob[:head_need(blob)]
    i0, i1 = index_range(hdr, len(blob))
    index = blob[i0:i1]
    plans = plan_spans(head, index, ["chr17", "chr2", "chrM", "chr1"])
    for p in plans:
        vals, st = decode_span(blob[p["start"]:p["end"]], p, hdr["uncompress_buf_size"] > 0)
        want = array("f", [v for _, _, v in items[p["chrom"]]])
        assert vals.tobytes() == want.tobytes(), p["chrom"]
        assert st["items"] == len(items[p["chrom"]])
        fit = lattice_fit(vals)
        assert abs(fit["n_unique"] - 37_123_457) / 37_123_457 < 1e-4, fit
    allv = array("f", [v for n in items for _, _, v in items[n]])
    fit = lattice_fit(allv)
    try:
        lattice_fit(array("f", list(allv) + [float(array("f", [fit["step"] * 2.5])[0])]))
        raise AssertionError("off-lattice value accepted")
    except BigWigError:
        pass
    try:
        lattice_fit(array("f", list(allv) + [-fit["step"]]))
        raise AssertionError("negative value accepted")
    except BigWigError:
        pass
    # negative tests
    bad = bytearray(blob)
    struct.pack_into("<I", bad, 0, 0x12345678)
    try:
        parse_header(bytes(bad))
        raise AssertionError("bad magic accepted")
    except BigWigError:
        pass
    p = plans[0]
    try:
        decode_span(blob[p["start"]:p["end"] - 1], p, True)
        raise AssertionError("truncated span accepted")
    except BigWigError:
        pass
    wrong = dict(p, chrom_id=p["chrom_id"] + 1)
    try:
        decode_span(blob[p["start"]:p["end"]], wrong, True)
        raise AssertionError("wrong chromId accepted")
    except BigWigError:
        pass
    print(f"selftest ok: {len(plans)} chroms, {sum(len(v) for v in items.values())} items")


# ------------------------------------------------------------------- CLI --
def _read(path: str) -> bytes:
    with open(path, "rb") as fh:
        return fh.read()


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "head-need":
        print(head_need(_read(argv[1])))
    elif cmd == "index-range":
        hdr = parse_header(_read(argv[1]))
        s, e = index_range(hdr, int(argv[2]))
        print(s, e - 1)
    elif cmd == "plan":
        for p in plan_spans(_read(argv[1]), _read(argv[2]), argv[3].split(",")):
            print(f"{p['chrom']}\t{p['chrom_id']}\t{p['chrom_size']}\t{p['start']}\t{p['end'] - 1}\t{p['n_blocks']}")
    elif cmd == "check-span":
        head, index = _read(argv[1]), _read(argv[2])
        hdr = parse_header(head)
        (p,) = plan_spans(head, index, [argv[3]])
        if not hdr["uncompress_buf_size"]:
            raise BigWigError("uncompressed bigWig not expected")
        vals, st = decode_span(_read(argv[4]), p, True)
        fit = lattice_fit(vals)
        print(f"span ok chrom={argv[3]} blocks={st['blocks']} items={st['items']} "
              f"first_start={st['first_start']} last_end={st['last_end']} covered_bp={st['covered_bp']} "
              f"rpm_step={fit['step']:.9g} n_unique={fit['n_unique']:.0f} k_max={fit['k_max']} "
              f"step_interval_width={fit['step_hi'] - fit['step_lo']:.3g}")
    elif cmd == "selftest":
        selftest()
    else:
        print(f"unknown command {cmd}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except BigWigError as exc:
        print(f"FATAL bigWig: {exc}", file=sys.stderr)
        sys.exit(1)
