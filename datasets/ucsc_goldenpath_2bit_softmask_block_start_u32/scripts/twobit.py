#!/usr/bin/env python3
"""Pure-stdlib reader for the metadata part of UCSC .2bit files.

Only the file header, the sequence index and the per-sequence record headers
(dnaSize, N blocks, mask blocks, reserved) are parsed; the packed DNA payload
is never needed. Layout (all integers little-endian when the signature reads
0x1A412743 as LE, version 0 = 32-bit offsets):

  file header : signature u32, version u32, seqCount u32, reserved u32
  index       : seqCount x (nameSize u8, name[nameSize], offset u32)
  record      : dnaSize u32, nBlockCount u32, nBlockStarts[n] u32,
                nBlockSizes[n] u32, maskBlockCount u32, maskBlockStarts[m] u32,
                maskBlockSizes[m] u32, reserved u32, packedDna[ceil(dnaSize/4)]

Subcommands used by download.sh / build.sh:
  plan      header+index bytes -> TSV of kept main chromosomes
  nblocks   8-byte record prefix -> prints nBlockCount
  maskcount record head bytes    -> prints maskBlockCount
  validate  semantic checks of every fetched record header
  build     emit samples + index
  selftest  synthetic round-trip of the parser
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
from array import array

SIG = 0x1A412743
MAIN_CHROM_RE = re.compile(r"^chr([0-9]+[A-Z]?|[0-9]+[LR]|X|Y|Z|W)$")


def die(msg):
    sys.stderr.write("FATAL: " + msg + "\n")
    sys.exit(1)


def parse_header_index(buf):
    """Return (seq_count, index_end, [(name, offset), ...]) or raise ValueError."""
    if len(buf) < 16:
        raise ValueError("buffer shorter than 16-byte header")
    sig, version, count, reserved = struct.unpack_from("<IIII", buf, 0)
    if sig != SIG:
        if struct.unpack_from(">I", buf, 0)[0] == SIG:
            raise ValueError("big-endian .2bit not supported")
        raise ValueError("bad signature 0x%08X" % sig)
    if version != 0:
        raise ValueError("unsupported .2bit version %d (need 0, 32-bit offsets)" % version)
    if reserved != 0:
        raise ValueError("non-zero header reserved field %d" % reserved)
    if count == 0:
        raise ValueError("zero sequences")
    pos = 16
    entries = []
    for _ in range(count):
        if pos >= len(buf):
            raise ValueError("index truncated")
        n = buf[pos]
        pos += 1
        if n == 0 or pos + n + 4 > len(buf):
            raise ValueError("index truncated or empty name")
        name = buf[pos:pos + n].decode("ascii")
        pos += n
        (off,) = struct.unpack_from("<I", buf, pos)
        pos += 4
        entries.append((name, off))
    return count, pos, entries


def record_head_len(n_blocks):
    """Bytes of dnaSize + nBlockCount + nStarts + nSizes + maskBlockCount."""
    return 12 + 8 * n_blocks


def parse_record(head, mask):
    """head = record bytes [0, 12+8n); mask = [12+8n, 16+8n+8m).

    Returns dict with dna_size, n_starts, n_sizes, m_starts (array 'I'), m_sizes.
    """
    if len(head) < 12:
        raise ValueError("record head too short")
    dna_size, n = struct.unpack_from("<II", head, 0)
    if len(head) != record_head_len(n):
        raise ValueError("record head length %d != %d" % (len(head), record_head_len(n)))
    n_starts = array("I")
    n_sizes = array("I")
    n_starts.frombytes(head[8:8 + 4 * n])
    n_sizes.frombytes(head[8 + 4 * n:8 + 8 * n])
    (m,) = struct.unpack_from("<I", head, 8 + 8 * n)
    if len(mask) != 8 * m + 4:
        raise ValueError("mask part length %d != %d" % (len(mask), 8 * m + 4))
    m_starts = array("I")
    m_sizes = array("I")
    m_starts.frombytes(mask[0:4 * m])
    m_sizes.frombytes(mask[4 * m:8 * m])
    (reserved,) = struct.unpack_from("<I", mask, 8 * m)
    if sys.byteorder != "little":
        for a in (n_starts, n_sizes, m_starts, m_sizes):
            a.byteswap()
    return {
        "dna_size": dna_size,
        "n_count": n,
        "n_starts": n_starts,
        "n_sizes": n_sizes,
        "m_count": m,
        "m_starts": m_starts,
        "m_sizes": m_sizes,
        "reserved": reserved,
    }


def check_blocks(starts, sizes, dna_size, what):
    """Blocks must be non-empty, strictly ascending, disjoint, non-adjacent, in range."""
    prev_end = -1
    for i in range(len(starts)):
        s = starts[i]
        z = sizes[i]
        if z == 0:
            raise ValueError("%s block %d has size 0" % (what, i))
        if s <= prev_end:
            # s == prev_end would be adjacent: twoBit writers merge such runs
            raise ValueError("%s block %d start %d not > previous end %d" % (what, i, s, prev_end))
        e = s + z
        if e > dna_size:
            raise ValueError("%s block %d end %d > dnaSize %d" % (what, i, e, dna_size))
        prev_end = e
    return True


def record_total_len(rec):
    return 16 + 8 * rec["n_count"] + 8 * rec["m_count"] + (rec["dna_size"] + 3) // 4


# --------------------------------------------------------------------------- plan
def cmd_plan(a):
    buf = open(a.header_index, "rb").read()
    count, end, entries = parse_header_index(buf)
    if end != len(buf):
        die("%s: index ends at %d but file has %d bytes" % (a.header_index, end, len(buf)))
    if a.expect_seq_count and count != a.expect_seq_count:
        die("seqCount %d != pinned %d" % (count, a.expect_seq_count))
    offs = sorted(o for _, o in entries)
    if offs[0] != end:
        die("first record offset %d != index end %d" % (offs[0], end))
    if len(set(offs)) != len(offs):
        die("duplicate record offsets")
    nxt = {offs[i]: (offs[i + 1] if i + 1 < len(offs) else a.file_size) for i in range(len(offs))}
    if offs[-1] >= a.file_size:
        die("record offset beyond file size")
    kept = [(nm, o) for nm, o in entries if MAIN_CHROM_RE.match(nm)]
    if not kept:
        die("no main chromosomes")
    with open(a.out, "w") as f:
        for nm, o in kept:
            f.write("%s\t%d\t%d\n" % (nm, o, nxt[o]))
    dropped = len(entries) - len(kept)
    print("plan seq_count=%d index_bytes=%d kept=%d dropped=%d names=%s"
          % (count, end, len(kept), dropped, ",".join(nm for nm, _ in kept)))


def cmd_nblocks(a):
    b = open(a.prefix, "rb").read()
    if len(b) != 8:
        die("prefix must be 8 bytes")
    dna, n = struct.unpack("<II", b)
    if dna == 0:
        die("dnaSize 0")
    print(n)


def cmd_maskcount(a):
    b = open(a.head, "rb").read()
    if len(b) < 12:
        die("head too short")
    dna, n = struct.unpack_from("<II", b, 0)
    if len(b) != record_head_len(n):
        die("head length %d != %d" % (len(b), record_head_len(n)))
    (m,) = struct.unpack_from("<I", b, 8 + 8 * n)
    print(m)


# --------------------------------------------------------------- shared reading
def read_assemblies(path):
    rows = []
    with open(path) as f:
        hdr = None
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if hdr is None:
                hdr = parts
                continue
            rows.append(dict(zip(hdr, parts)))
    return rows


def read_plan(path):
    out = []
    with open(path) as f:
        for line in f:
            nm, o, nx = line.rstrip("\n").split("\t")
            out.append((nm, int(o), int(nx)))
    return out


def load_chrom(asm_dir, name, offset, next_offset):
    head = open(os.path.join(asm_dir, name + ".head.bin"), "rb").read()
    mask = open(os.path.join(asm_dir, name + ".mask.bin"), "rb").read()
    rec = parse_record(head, mask)
    if rec["reserved"] != 0:
        raise ValueError("%s reserved field %d != 0" % (name, rec["reserved"]))
    if rec["m_count"] == 0:
        raise ValueError("%s has maskBlockCount 0 (not soft-masked)" % name)
    check_blocks(rec["n_starts"], rec["n_sizes"], rec["dna_size"], name + " N")
    check_blocks(rec["m_starts"], rec["m_sizes"], rec["dna_size"], name + " mask")
    total = record_total_len(rec)
    if offset + total != next_offset:
        raise ValueError("%s record length %d does not tile to next offset (%d + %d != %d)"
                         % (name, total, offset, total, next_offset))
    return rec, mask


def cmd_validate(a):
    asms = read_assemblies(a.assemblies)
    summary = {}
    for row in asms:
        asm = row["assembly"]
        asm_dir = os.path.join(a.download_dir, asm)
        plan = read_plan(os.path.join(asm_dir, "plan.tsv"))
        if len(plan) != int(row["kept_chroms"]):
            die("%s: plan has %d chromosomes, pinned %s" % (asm, len(plan), row["kept_chroms"]))
        tot = 0
        digest = hashlib.sha256()
        for nm, o, nx in plan:
            try:
                rec, mask = load_chrom(asm_dir, nm, o, nx)
            except (ValueError, OSError) as e:
                die("%s %s: %s" % (asm, nm, e))
            tot += rec["m_count"]
            digest.update(mask[0:4 * rec["m_count"]])
        if tot != int(row["mask_blocks"]):
            die("%s: total mask blocks %d != pinned %s" % (asm, tot, row["mask_blocks"]))
        # content pin: sha256 of the concatenated maskBlockStarts bytes in plan order
        # (stands in for the per-file checksum UCSC does not publish)
        if digest.hexdigest() != row["starts_sha256"]:
            die("%s: starts sha256 %s != pinned %s" % (asm, digest.hexdigest(), row["starts_sha256"]))
        summary[asm] = {"chroms": len(plan), "mask_blocks": tot, "starts_sha256": digest.hexdigest()}
        print("validate_ok %s chroms=%d mask_blocks=%d" % (asm, len(plan), tot))
    with open(a.out, "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)


# -------------------------------------------------------------------------- build
def cmd_build(a):
    asms = read_assemblies(a.assemblies)
    rows = []
    stats = {}
    series_id = "softmask_block_start_u32"
    out_root = os.path.join(a.samples_dir, series_id)
    os.makedirs(out_root, exist_ok=True)
    for row in asms:
        asm = row["assembly"]
        asm_dir = os.path.join(a.download_dir, asm)
        plan = read_plan(os.path.join(asm_dir, "plan.tsv"))
        for nm, o, nx in plan:
            try:
                rec, mask = load_chrom(asm_dir, nm, o, nx)
            except (ValueError, OSError) as e:
                die("%s %s: %s" % (asm, nm, e))
            m = rec["m_count"]
            payload = mask[0:4 * m]  # maskBlockStarts, native LE uint32, verbatim
            fn = "%s.%s.bin" % (asm, nm)
            path = os.path.join(out_root, fn)
            with open(path, "wb") as f:
                f.write(payload)
            st = rec["m_starts"]
            gaps = [st[i + 1] - st[i] for i in range(0, m - 1)]
            rows.append({
                "dataset_id": a.dataset_id,
                "series_id": series_id,
                "sample_path": os.path.relpath(path, a.data_root),
                "assembly": asm,
                "chrom": nm,
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": m,
                "min": st[0],
                "max": st[m - 1],
                "dna_size": rec["dna_size"],
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            s = stats.setdefault(asm, {"chroms": 0, "values": 0, "bp": 0, "gap_sum": 0,
                                       "max_value": 0})
            s["chroms"] += 1
            s["values"] += m
            s["bp"] += rec["dna_size"]
            s["gap_sum"] += sum(gaps)
            s["max_value"] = max(s["max_value"], st[m - 1])
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    with open(a.index, "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    for asm, s in stats.items():
        s["mean_start_delta_bp"] = round(s["gap_sum"] / max(1, s["values"] - s["chroms"]), 2)
        s["blocks_per_mb"] = round(s["values"] / (s["bp"] / 1e6), 1)
    total_vals = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    summary = {"samples": len(rows), "values": total_vals, "bytes": total_bytes,
               "per_assembly": stats}
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    with open(a.stats, "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    print("build_ok samples=%d values=%d bytes=%d" % (len(rows), total_vals, total_bytes))
    for asm, s in stats.items():
        print("  %s chroms=%d values=%d mean_delta=%.1f blocks_per_mb=%.1f"
              % (asm, s["chroms"], s["values"], s["mean_start_delta_bp"], s["blocks_per_mb"]))


# ----------------------------------------------------------------------- selftest
def make_twobit(seqs):
    """seqs = [(name, dna_str)] -> bytes of a v0 .2bit with N and soft-mask blocks."""
    def runs(flags):
        out = []
        i = 0
        while i < len(flags):
            if flags[i]:
                j = i
                while j < len(flags) and flags[j]:
                    j += 1
                out.append((i, j - i))
                i = j
            else:
                i += 1
        return out

    code = {"T": 0, "C": 1, "A": 2, "G": 3}
    recs = []
    for name, dna in seqs:
        nb = runs([c in "Nn" for c in dna])
        mb = runs([c.islower() for c in dna])
        r = struct.pack("<II", len(dna), len(nb))
        r += b"".join(struct.pack("<I", s) for s, _ in nb)
        r += b"".join(struct.pack("<I", z) for _, z in nb)
        r += struct.pack("<I", len(mb))
        r += b"".join(struct.pack("<I", s) for s, _ in mb)
        r += b"".join(struct.pack("<I", z) for _, z in mb)
        r += struct.pack("<I", 0)
        up = dna.upper().replace("N", "T")
        packed = bytearray()
        for i in range(0, len(up), 4):
            chunk = up[i:i + 4].ljust(4, "T")
            v = 0
            for c in chunk:
                v = (v << 2) | code[c]
            packed.append(v)
        recs.append(r + bytes(packed))
    idx_len = sum(1 + len(n) + 4 for n, _ in seqs)
    off = 16 + idx_len
    hdr = struct.pack("<IIII", SIG, 0, len(seqs), 0)
    idx = b""
    for (name, _), r in zip(seqs, recs):
        idx += bytes([len(name)]) + name.encode() + struct.pack("<I", off)
        off += len(r)
    return hdr + idx + b"".join(recs), [len(r) for r in recs]


def cmd_selftest(a):
    import random
    rnd = random.Random(7)

    def rand_dna(n):
        s = []
        for _ in range(n):
            c = rnd.choice("ACGT")
            s.append(c)
        # random lower-case runs and N runs
        for _ in range(n // 40):
            p = rnd.randrange(n)
            L = rnd.randrange(1, 30)
            for k in range(p, min(n, p + L)):
                s[k] = s[k].lower()
        for _ in range(3):
            p = rnd.randrange(n)
            for k in range(p, min(n, p + rnd.randrange(1, 50))):
                s[k] = "N"
        s[0] = s[0].lower()  # mask at position 0
        return "".join(s)

    seqs = [("chr1", rand_dna(5003)), ("chr2A", rand_dna(1201)), ("chrUn_x", rand_dna(97)),
            ("chrX", rand_dna(4000)), ("chr1_random", rand_dna(50)), ("chrM", rand_dna(33))]
    blob, rlens = make_twobit(seqs)
    count, end, entries = parse_header_index(blob)
    assert count == len(seqs) and [e[0] for e in entries] == [s[0] for s in seqs]
    for (name, dna), (nm, off), rl in zip(seqs, entries, rlens):
        dna_size, n = struct.unpack_from("<II", blob, off)
        hl = record_head_len(n)
        head = blob[off:off + hl]
        (m,) = struct.unpack_from("<I", head, 8 + 8 * n)
        mask = blob[off + hl:off + hl + 8 * m + 4]
        rec = parse_record(head, mask)
        assert rec["dna_size"] == len(dna)
        assert record_total_len(rec) == rl
        exp = []
        prev = False
        for i, c in enumerate(dna):
            lo = c.islower()
            if lo and not prev:
                exp.append(i)
            prev = lo
        assert list(rec["m_starts"]) == exp, name
        assert sum(rec["m_sizes"]) == sum(1 for c in dna if c.islower())
        check_blocks(rec["m_starts"], rec["m_sizes"], rec["dna_size"], name)
        check_blocks(rec["n_starts"], rec["n_sizes"], rec["dna_size"], name)
    kept = [nm for nm, _ in entries if MAIN_CHROM_RE.match(nm)]
    assert kept == ["chr1", "chr2A", "chrX"], kept
    # negative checks
    bad = bytearray(blob)
    struct.pack_into("<I", bad, 4, 1)
    try:
        parse_header_index(bytes(bad))
        raise AssertionError("version 1 accepted")
    except ValueError:
        pass
    bad = bytearray(blob)
    struct.pack_into(">I", bad, 0, SIG)
    try:
        parse_header_index(bytes(bad))
        raise AssertionError("BE accepted")
    except ValueError:
        pass
    try:
        check_blocks(array("I", [5, 10]), array("I", [5, 3]), 100, "adj")
        raise AssertionError("adjacent accepted")
    except ValueError:
        pass
    try:
        check_blocks(array("I", [5, 98]), array("I", [2, 3]), 100, "oob")
        raise AssertionError("out-of-range accepted")
    except ValueError:
        pass
    for nm in ["chr1", "chr22", "chrX", "chrY", "chrZ", "chrW", "chr2A", "chr2B", "chr2L"]:
        assert MAIN_CHROM_RE.match(nm), nm
    for nm in ["chrM", "chrUn_NW_1", "chr1_KI270706v1_random", "chr1_alt", "chr19_fix",
               "chrUn", "chrLGE64", "chr1_GL1_alt"]:
        assert not MAIN_CHROM_RE.match(nm), nm
    print("selftest_ok")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plan")
    s.add_argument("--header-index", required=True)
    s.add_argument("--file-size", type=int, required=True)
    s.add_argument("--expect-seq-count", type=int, default=0)
    s.add_argument("--out", required=True)
    s = sub.add_parser("nblocks")
    s.add_argument("--prefix", required=True)
    s = sub.add_parser("maskcount")
    s.add_argument("--head", required=True)
    s = sub.add_parser("validate")
    s.add_argument("--assemblies", required=True)
    s.add_argument("--download-dir", required=True)
    s.add_argument("--out", required=True)
    s = sub.add_parser("build")
    s.add_argument("--assemblies", required=True)
    s.add_argument("--download-dir", required=True)
    s.add_argument("--samples-dir", required=True)
    s.add_argument("--index", required=True)
    s.add_argument("--stats", required=True)
    s.add_argument("--data-root", required=True)
    s.add_argument("--dataset-id", required=True)
    sub.add_parser("selftest")
    a = p.parse_args()
    {"plan": cmd_plan, "nblocks": cmd_nblocks, "maskcount": cmd_maskcount,
     "validate": cmd_validate, "build": cmd_build, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
