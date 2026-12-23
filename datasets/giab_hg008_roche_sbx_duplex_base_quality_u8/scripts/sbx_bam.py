#!/usr/bin/env python3
"""BGZF / BAM / BAI helper for giab_hg008_roche_sbx_duplex_base_quality_u8.

Pure standard library. Subcommands:

  header <header_prefix.bgzf>
      Decode the BAM header from a leading byte range, check it is a
      coordinate-sorted Roche SBX-D BAM (@RG PL:SBX, PM:SBX-D, ppa2bam),
      and print the first 23 reference names/lengths as JSON.

  plan <bam_tag> <bai> <header_prefix.bgzf> [--target BYTES]
      Derive the window table rows (TSV, no header) from the BAI linear
      index: for each of chr1..chr22,chrX and each fraction f in FRACTIONS,
      the start virtual offset is the first non-zero linear-index entry at or
      after 16 kb window floor(f * ref_len / 16384); the window end is the
      first later linear-index entry whose compressed offset is at least
      TARGET bytes past the start compressed offset. A window is therefore
      exactly the whole BGZF blocks [start_coff, end_coff).

  bai-voffsets <bai> <ref_id> <win16k>
      Print "<start_voffset> <end_coff>" for one window (used by download.sh
      to re-derive the pinned values from the downloaded BAI).

  check-window <window.bgzf> <block_offset> <ref_id>
      Walk every BGZF block (magic, BC extra field, BSIZE), raw-inflate it,
      check CRC32 and ISIZE, require the blocks to tile the file exactly, and
      require the record at <block_offset> to be a plausible alignment on
      <ref_id>. Prints a one-line summary.

  decode <window.bgzf> <block_offset> <ref_id> <out.bin> <stats.json>
      Emit the QUAL bytes of every primary record (flag & 0x900 == 0) in
      stored record order as raw uint8; drop records whose QUAL is missing
      (l_seq == 0 or QUAL[0] == 0xFF); drop the trailing partial record.
      Every value must lie in {5, 22, 39}, otherwise exit non-zero.
"""
import json
import struct
import sys
import zlib

BGZF_MAGIC = b"\x1f\x8b\x08\x04"
CHROMS = ["chr%d" % i for i in range(1, 23)] + ["chrX"]
FRACTIONS = ("0.30", "0.70")
LINEAR_SHIFT = 14  # 16 kb linear-index windows
ALLOWED = (5, 22, 39)
PSEUDO_BIN = 37450


def die(msg):
    sys.stderr.write("FATAL: %s\n" % msg)
    sys.exit(1)


def iter_bgzf_blocks(buf, strict_tail=True):
    """Yield (offset, bsize, payload) for each complete BGZF block of buf.

    Checks magic, the BC subfield, CRC32 and ISIZE. With strict_tail the
    blocks must tile buf exactly; otherwise a trailing partial block stops
    iteration silently.
    """
    off = 0
    n = len(buf)
    while off < n:
        if n - off < 18:
            if strict_tail:
                die("trailing %d bytes do not form a BGZF block" % (n - off))
            return
        if buf[off:off + 4] != BGZF_MAGIC:
            die("bad BGZF magic at offset %d" % off)
        xlen = struct.unpack_from("<H", buf, off + 10)[0]
        p = off + 12
        xend = p + xlen
        bsize = None
        while p + 4 <= xend:
            si1, si2, slen = buf[p], buf[p + 1], struct.unpack_from("<H", buf, p + 2)[0]
            if si1 == 66 and si2 == 67 and slen == 2:
                bsize = struct.unpack_from("<H", buf, p + 4)[0] + 1
            p += 4 + slen
        if bsize is None:
            die("BGZF block at %d lacks the BC subfield" % off)
        if off + bsize > n:
            if strict_tail:
                die("BGZF block at %d (bsize %d) overruns the window" % (off, bsize))
            return
        crc, isize = struct.unpack_from("<II", buf, off + bsize - 8)
        payload = zlib.decompress(bytes(buf[xend:off + bsize - 8]), -15)
        if len(payload) != isize:
            die("ISIZE mismatch at block %d" % off)
        if zlib.crc32(payload) & 0xFFFFFFFF != crc:
            die("CRC32 mismatch at block %d" % off)
        yield off, bsize, payload
        off += bsize


def inflate_window(path, strict_tail=True):
    buf = open(path, "rb").read()
    out = bytearray()
    nblocks = 0
    for _, _, payload in iter_bgzf_blocks(buf, strict_tail):
        out += payload
        nblocks += 1
    return bytes(out), nblocks, len(buf)


# --------------------------------------------------------------- header
def parse_header(path):
    data, _, _ = inflate_window(path, strict_tail=False)
    if data[:4] != b"BAM\x01":
        die("not a BAM (magic %r)" % data[:4])
    l_text = struct.unpack_from("<i", data, 4)[0]
    if 8 + l_text + 4 > len(data):
        die("header prefix too short for l_text=%d" % l_text)
    text = data[8:8 + l_text].decode("ascii", "replace")
    p = 8 + l_text
    n_ref = struct.unpack_from("<i", data, p)[0]
    p += 4
    refs = []
    for _ in range(n_ref):
        if p + 4 > len(data):
            die("header prefix truncated inside the reference list")
        l_name = struct.unpack_from("<i", data, p)[0]
        p += 4
        name = data[p:p + l_name - 1].decode("ascii")
        p += l_name
        l_ref = struct.unpack_from("<i", data, p)[0]
        p += 4
        refs.append((name, l_ref))
    return text, refs


def check_header(text, refs):
    lines = text.split("\n")
    if not lines[0].startswith("@HD") or "SO:coordinate" not in lines[0]:
        die("@HD is not coordinate-sorted: %r" % lines[0])
    rg = [l for l in lines if l.startswith("@RG")]
    if len(rg) != 1:
        die("expected exactly one @RG line, got %d" % len(rg))
    fields = dict(f.split(":", 1) for f in rg[0].split("\t")[1:] if ":" in f)
    if fields.get("PL", "").strip() != "SBX" or fields.get("PM", "").strip() != "SBX-D":
        die("@RG is not PL:SBX PM:SBX-D: %r" % rg[0])
    if not any(l.startswith("@PG\tID:ppa2bam\t") for l in lines):
        die("@PG ppa2bam basecaller line missing")
    names = [r[0] for r in refs[:len(CHROMS)]]
    if names != CHROMS:
        die("first references are not chr1..chr22,chrX: %r" % names)
    return fields


# --------------------------------------------------------------- BAI
def parse_bai(path):
    b = open(path, "rb").read()
    if b[:4] != b"BAI\x01":
        die("not a BAI")
    n_ref = struct.unpack_from("<i", b, 4)[0]
    p = 8
    out = []
    for _ in range(n_ref):
        n_bin = struct.unpack_from("<i", b, p)[0]
        p += 4
        meta = None
        for _ in range(n_bin):
            bin_id, n_chunk = struct.unpack_from("<Ii", b, p)
            p += 8
            if bin_id == PSEUDO_BIN and n_chunk == 2:
                _, _, n_mapped, n_unmapped = struct.unpack_from("<QQQQ", b, p)
                meta = (n_mapped, n_unmapped)
            p += 16 * n_chunk
        n_intv = struct.unpack_from("<i", b, p)[0]
        p += 4
        lin = list(struct.unpack_from("<%dQ" % n_intv, b, p))
        p += 8 * n_intv
        out.append({"linear": lin, "meta": meta})
    return out


def window_offsets(bai_refs, ref_id, win, target):
    lin = bai_refs[ref_id]["linear"]
    i = win
    while i < len(lin) and lin[i] == 0:
        i += 1
    if i >= len(lin):
        die("no linear-index entry at or after window %d of ref %d" % (win, ref_id))
    start = lin[i]
    coff = start >> 16
    for j in range(i + 1, len(lin)):
        if (lin[j] >> 16) - coff >= target:
            return i, start, lin[j] >> 16
    die("ref %d: no linear-index entry %d bytes past window %d" % (ref_id, target, win))


# --------------------------------------------------------------- records
def walk_records(data, start, ref_id, stats):
    """Yield QUAL bytes of kept records; update stats."""
    p = start
    n = len(data)
    first = True
    while p + 4 <= n:
        block_size = struct.unpack_from("<i", data, p)[0]
        if block_size < 32 or block_size > 1 << 24:
            die("implausible block_size %d at decompressed offset %d" % (block_size, p))
        if p + 4 + block_size > n:
            stats["trailing_partial_bytes"] = n - p
            break
        (rid, pos, l_read_name, mapq, bin_, n_cigar, flag, l_seq,
         next_rid, next_pos, tlen) = struct.unpack_from("<iiBBHHHiiii", data, p + 4)
        if rid != ref_id:
            die("record at %d has refID %d, expected %d" % (p, rid, ref_id))
        if l_read_name < 2 or l_seq < 0:
            die("implausible record header at %d" % p)
        q = p + 4 + 32 + l_read_name + 4 * n_cigar + (l_seq + 1) // 2
        if q + l_seq > p + 4 + block_size:
            die("QUAL overruns record at %d" % p)
        if data[p + 4 + 32 + l_read_name - 1] != 0:
            die("read name not NUL-terminated at %d" % p)
        if first:
            stats["first_pos"] = pos
            first = False
        stats["last_pos"] = pos
        stats["records"] += 1
        if flag & 0x900:
            stats["dropped_secondary_supplementary"] += 1
        elif l_seq == 0 or data[q] == 0xFF:
            stats["dropped_missing_qual"] += 1
        else:
            stats["kept_records"] += 1
            if flag & 0x10:
                stats["kept_reverse"] += 1
            if flag & 0x4:
                stats["kept_unmapped_placed"] += 1
            if flag & 0x400:
                stats["kept_duplicate_flagged"] += 1
            yield data[q:q + l_seq]
        p += 4 + block_size


def new_stats():
    return {"records": 0, "kept_records": 0, "dropped_secondary_supplementary": 0,
            "dropped_missing_qual": 0, "kept_reverse": 0, "kept_unmapped_placed": 0,
            "kept_duplicate_flagged": 0, "trailing_partial_bytes": 0}


# --------------------------------------------------------------- commands
def cmd_header(args):
    text, refs = parse_header(args[0])
    fields = check_header(text, refs)
    print(json.dumps({"rg_pl": fields["PL"].strip(), "rg_pm": fields["PM"].strip(),
                      "n_ref": len(refs), "refs": refs[:len(CHROMS)]}))


def cmd_plan(args):
    target = 1 << 20
    if "--target" in args:
        k = args.index("--target")
        target = int(args[k + 1])
        args = args[:k] + args[k + 2:]
    tag, bai_path, hdr_path = args
    text, refs = parse_header(hdr_path)
    check_header(text, refs)
    bai = parse_bai(bai_path)
    for rid, chrom in enumerate(CHROMS):
        length = refs[rid][1]
        for f in FRACTIONS:
            win = int(float(f) * length) >> LINEAR_SHIFT
            i, voff, end_coff = window_offsets(bai, rid, win, target)
            coff, boff = voff >> 16, voff & 0xFFFF
            print("\t".join(str(x) for x in (
                tag, chrom, rid, f, win, i, voff, coff, boff, end_coff,
                end_coff - coff, "-")))


def cmd_bai_voffsets(args):
    bai = parse_bai(args[0])
    rid, win = int(args[1]), int(args[2])
    target = int(args[3]) if len(args) > 3 else 1 << 20
    _, voff, end_coff = window_offsets(bai, rid, win, target)
    print(voff, end_coff)


def cmd_check_window(args):
    path, boff, rid = args[0], int(args[1]), int(args[2])
    data, nblocks, nbytes = inflate_window(path, strict_tail=True)
    if boff >= len(data):
        die("block offset %d beyond decompressed window" % boff)
    stats = new_stats()
    nq = 0
    for q in walk_records(data, boff, rid, stats):
        nq += len(q)
        if stats["records"] >= 50:
            break
    if stats["kept_records"] == 0:
        die("no primary records with QUAL near the window start")
    print("window_ok file=%s bytes=%d blocks=%d decompressed=%d first_pos=%d"
          % (path.rsplit("/", 1)[-1], nbytes, nblocks, len(data), stats["first_pos"]))


def decode_window(path, boff, rid):
    """Return (qual_bytes, stats) for one window; die on any value outside ALLOWED."""
    data, nblocks, nbytes = inflate_window(path, strict_tail=True)
    if boff >= len(data):
        die("block offset %d beyond decompressed window" % boff)
    stats = new_stats()
    stats.update({"window_bytes": nbytes, "bgzf_blocks": nblocks, "decompressed_bytes": len(data)})
    out = bytearray()
    for q in walk_records(data, boff, rid, stats):
        out += q
    out = bytes(out)
    counts = {v: out.count(bytes((v,))) for v in ALLOWED}
    if sum(counts.values()) != len(out):
        bad = sorted(set(out) - set(ALLOWED))
        die("QUAL values outside {5,22,39} in %s: %r" % (path, bad[:20]))
    stats["value_count"] = len(out)
    stats["histogram"] = {str(v): counts[v] for v in ALLOWED}
    return out, stats


def cmd_decode(args):
    path, boff, rid, out_path, stats_path = args[0], int(args[1]), int(args[2]), args[3], args[4]
    out, stats = decode_window(path, boff, rid)
    with open(out_path, "wb") as fh:
        fh.write(out)
    with open(stats_path, "w") as fh:
        json.dump(stats, fh, sort_keys=True)
    print("decoded %s values=%d kept_records=%d records=%d hist=%s"
          % (path.rsplit("/", 1)[-1], len(out), stats["kept_records"], stats["records"],
             stats["histogram"]))


def main():
    if len(sys.argv) < 2:
        die(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    {"header": cmd_header, "plan": cmd_plan, "bai-voffsets": cmd_bai_voffsets,
     "check-window": cmd_check_window, "decode": cmd_decode}.get(cmd, lambda a: die("unknown command " + cmd))(args)


if __name__ == "__main__":
    main()
