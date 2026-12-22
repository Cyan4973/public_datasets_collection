#!/usr/bin/env python3
"""Pure-stdlib BGZF/BAM prefix decoder for native CIGAR words (build side).

Commands:
  bamcigar.py selftest
  bamcigar.py check-prefix PREFIX_FILE      # used by download.sh

Library:
  inflate_prefix(data)  -> (inflated bytes, compressed bytes used, n_blocks)
  parse_header(buf)     -> (header_text, [(name, length)], offset_of_first_record)
  walk(buf, off, refs)  -> iterator of Record, stops at the first record cut
                           by the prefix end (never yields partial records)
  extract(data)         -> (words list, stats dict)

Record policy (shared with verify_samples.py, which re-implements it):
  keep a record when FLAG lacks 0x4 (unmapped) and its reference is one of the
  24 GRCh38 primary nuclear chromosomes chr1..chr22, chrX, chrY. ERCC/SIRV
  spike-ins, chrM, chrEBV, *_random, chrUn_* and unmapped records are dropped
  (and counted). Secondary/supplementary records (0x100/0x800) are kept in
  native order if present (counted; none were seen in probes). For a kept
  record, every uint32 word of cigar[n_cigar_op] is emitted unchanged. If the
  record uses the >65535-op placeholder CIGAR (kSmN with a CG:B,I tag), the
  CG:B,I array (the real CIGAR, same word encoding) is emitted instead and
  counted.
"""
from __future__ import annotations

import struct
import sys
import zlib
from typing import Iterator, NamedTuple

PRIMARY = {f"chr{i}" for i in range(1, 23)} | {"chrX", "chrY"}
BGZF_MAGIC = b"\x1f\x8b\x08\x04"
EOF_BLOCK = bytes.fromhex("1f8b08040000000000ff0600424302001b0003000000000000000000")


class BamError(Exception):
    pass


def inflate_prefix(data: bytes) -> tuple[bytes, int, int]:
    """Inflate every complete BGZF block of a byte prefix; drop the cut tail."""
    out = []
    off = 0
    n = 0
    while off + 18 <= len(data):
        if data[off:off + 4] != BGZF_MAGIC:
            raise BamError(f"bad BGZF magic at compressed offset {off}")
        xlen = struct.unpack_from("<H", data, off + 10)[0]
        if off + 12 + xlen > len(data):
            break
        bsize = None
        p = off + 12
        while p + 4 <= off + 12 + xlen:
            si1, si2, slen = data[p], data[p + 1], struct.unpack_from("<H", data, p + 2)[0]
            if si1 == 66 and si2 == 67 and slen == 2:
                bsize = struct.unpack_from("<H", data, p + 4)[0]
            p += 4 + slen
        if bsize is None:
            raise BamError(f"BGZF block at {off} lacks the BC subfield")
        end = off + bsize + 1
        if end > len(data):
            break  # block cut by the prefix end
        cdata = data[off + 12 + xlen:end - 8]
        crc, isize = struct.unpack_from("<II", data, end - 8)
        raw = zlib.decompress(cdata, -15)
        if len(raw) != isize or (zlib.crc32(raw) & 0xFFFFFFFF) != crc:
            raise BamError(f"BGZF block at {off}: CRC32/ISIZE mismatch")
        out.append(raw)
        off = end
        n += 1
    return b"".join(out), off, n


def parse_header(buf: bytes) -> tuple[str, list[tuple[str, int]], int]:
    if buf[:4] != b"BAM\x01":
        raise BamError("missing BAM\\1 magic")
    l_text = struct.unpack_from("<i", buf, 4)[0]
    text = buf[8:8 + l_text].split(b"\0", 1)[0].decode("ascii", "replace")
    p = 8 + l_text
    n_ref = struct.unpack_from("<i", buf, p)[0]
    p += 4
    refs = []
    for _ in range(n_ref):
        l_name = struct.unpack_from("<i", buf, p)[0]
        name = buf[p + 4:p + 4 + l_name - 1].decode("ascii")
        l_ref = struct.unpack_from("<i", buf, p + 4 + l_name)[0]
        refs.append((name, l_ref))
        p += 8 + l_name
    if p > len(buf):
        raise BamError("header cut by the prefix")
    return text, refs, p


class Record(NamedTuple):
    refid: int
    pos: int
    flag: int
    cigar: tuple
    used_cg: bool


_BSZ = {"c": 1, "C": 1, "s": 2, "S": 2, "i": 4, "I": 4, "f": 4}


def _find_cg(rec: bytes, q: int) -> tuple | None:
    while q < len(rec):
        tag = rec[q:q + 2]
        ty = chr(rec[q + 2])
        q += 3
        if ty in "cCA":
            q += 1
        elif ty in "sS":
            q += 2
        elif ty in "iIf":
            q += 4
        elif ty in "ZH":
            z = rec.index(b"\0", q)
            q = z + 1
        elif ty == "B":
            st = chr(rec[q])
            n = struct.unpack_from("<i", rec, q + 1)[0]
            if tag == b"CG" and st == "I":
                return struct.unpack_from(f"<{n}I", rec, q + 5)
            q += 5 + n * _BSZ[st]
        else:
            raise BamError(f"bad aux type {ty!r}")
    return None


def walk(buf: bytes, off: int, refs: list) -> Iterator[Record]:
    n_ref = len(refs)
    while off + 4 <= len(buf):
        bs = struct.unpack_from("<i", buf, off)[0]
        if bs < 32:
            raise BamError(f"block_size {bs} < 32 at {off}")
        if off + 4 + bs > len(buf):
            return  # record cut by the prefix end
        rec = buf[off + 4:off + 4 + bs]
        refid, pos, lrn, _mapq, _bin, ncig, flag, lseq = struct.unpack_from("<iiBBHHHi", rec, 0)
        if not (-1 <= refid < n_ref) or lrn < 1 or lseq < 0:
            raise BamError(f"implausible record at {off}")
        need = 32 + lrn + 4 * ncig + (lseq + 1) // 2 + lseq
        if need > bs or rec[32 + lrn - 1] != 0:
            raise BamError(f"inconsistent record sizes at {off}")
        cig = struct.unpack_from(f"<{ncig}I", rec, 32 + lrn)
        used_cg = False
        if ncig == 2 and (cig[0] & 15) == 4 and (cig[0] >> 4) == lseq and (cig[1] & 15) == 3:
            cg = _find_cg(rec, need)
            if cg is not None:
                cig = cg
                used_cg = True
        for w in cig:
            if (w & 15) > 8:
                raise BamError(f"CIGAR op code {w & 15} > 8 at {off}")
        yield Record(refid, pos, flag, cig, used_cg)
        off += 4 + bs


def extract(data: bytes) -> tuple[list, dict]:
    buf, used, nblk = inflate_prefix(data)
    text, refs, off = parse_header(buf)
    words: list = []
    st = {
        "prefix_bytes": len(data), "bgzf_bytes_used": used, "bgzf_blocks": nblk, "inflated_bytes": len(buf),
        "records_total": 0, "records_kept": 0, "dropped_unmapped": 0, "dropped_nonprimary_ref": 0,
        "kept_secondary": 0, "kept_supplementary": 0, "cg_tag_records": 0, "kept_zero_cigar": 0,
        "first_kept": None, "last_kept": None, "contig_runs": [], "op_counts": [0] * 9,
    }
    prev_ref = None
    prev_pos = -1
    for r in walk(buf, off, refs):
        st["records_total"] += 1
        if r.refid != prev_ref:
            st["contig_runs"].append(refs[r.refid][0] if r.refid >= 0 else "*")
            prev_ref = r.refid
        elif r.refid >= 0 and r.pos < prev_pos:
            raise BamError("records not sorted within a contig run")
        prev_pos = r.pos
        if r.flag & 0x4:
            st["dropped_unmapped"] += 1
            continue
        name = refs[r.refid][0] if r.refid >= 0 else "*"
        if name not in PRIMARY:
            st["dropped_nonprimary_ref"] += 1
            continue
        st["records_kept"] += 1
        st["kept_secondary"] += bool(r.flag & 0x100)
        st["kept_supplementary"] += bool(r.flag & 0x800)
        st["cg_tag_records"] += r.used_cg
        st["kept_zero_cigar"] += not r.cigar
        key = [name, r.pos + 1]
        if st["first_kept"] is None:
            st["first_kept"] = key
        st["last_kept"] = key
        words.extend(r.cigar)
        for w in r.cigar:
            st["op_counts"][w & 15] += 1
    st["header_hd"] = next((l for l in text.splitlines() if l.startswith("@HD")), "")
    st["header_pg_minimap2"] = next((l.split("\tCL:")[0] for l in text.splitlines() if l.startswith("@PG") and "minimap2" in l), "")
    st["n_ref"] = len(refs)
    return words, st


# ---------------------------------------------------------------- selftest --
def _bgzf(raw: bytes) -> bytes:
    out = []
    for i in range(0, len(raw), 60000):
        chunk = raw[i:i + 60000]
        co = zlib.compressobj(6, zlib.DEFLATED, -15)
        cdata = co.compress(chunk) + co.flush()
        bsize = 12 + 6 + len(cdata) + 8 - 1
        out.append(BGZF_MAGIC + b"\0\0\0\0\0\xff" + struct.pack("<HBBHH", 6, 66, 67, 2, bsize) + cdata
                   + struct.pack("<II", zlib.crc32(chunk) & 0xFFFFFFFF, len(chunk)))
    return b"".join(out) + EOF_BLOCK


def _rec(refid, pos, flag, cigar, seqlen, name=b"r", tags=b""):
    lrn = len(name) + 1
    body = struct.pack("<iiBBHHHiiii", refid, pos, lrn, 60, 4680, len(cigar), flag, seqlen, -1, -1, 0)
    body += name + b"\0" + struct.pack(f"<{len(cigar)}I", *cigar) + b"\x11" * ((seqlen + 1) // 2) + b"\xff" * seqlen + tags
    return struct.pack("<i", len(body)) + body


def synth() -> tuple[bytes, list]:
    import random
    rng = random.Random(7)
    refs = [("chr1", 248956422), ("chrM", 16569), ("ERCC-00002", 1061), ("chr19", 58617616), ("chrUn_GL000220v1", 161802)]
    text = b"@HD\tVN:1.6\tSO:coordinate\n@PG\tID:minimap2\tPN:minimap2\tVN:2.15-r905\tCL:minimap2 -ax splice\n"
    hdr = b"BAM\x01" + struct.pack("<i", len(text)) + text + struct.pack("<i", len(refs))
    for n, l in refs:
        hdr += struct.pack("<i", len(n) + 1) + n.encode() + b"\0" + struct.pack("<i", l)
    recs = []
    expect = []
    for refid in (3, 2, 1, 4, 0):  # per-contig sorted chunks in arbitrary order
        pos = 1000
        for _ in range(400):
            pos += rng.randrange(0, 5000)
            nops = rng.randrange(1, 12)
            cig = [(rng.randrange(1, 4_000_000) << 4) | rng.choice((0, 0, 3, 3, 4, 1, 2)) for _ in range(nops)]
            flag = rng.choice((0, 16, 0, 16, 4, 0x800))
            if flag & 4:
                cig = []
            tags = b"NMC\x03"
            recs.append(_rec(refid, pos, flag, cig, rng.randrange(0, 300), b"q%d" % len(recs), tags))
            if not flag & 4 and refs[refid][0] in PRIMARY:
                expect.extend(cig)
    # one placeholder-CIGAR record carrying CG:B,I
    real = [(i % 50 + 1) << 4 | (i % 3) for i in range(70000)]
    lseq = 10
    tags = b"CGBI" + struct.pack("<i", len(real)) + struct.pack(f"<{len(real)}I", *real)
    recs.append(_rec(0, 10**8, 0, [(lseq << 4) | 4, (5000 << 4) | 3], lseq, b"long", tags))
    expect.extend(real)
    return _bgzf(hdr + b"".join(recs)), expect


def selftest() -> None:
    data, expect = synth()
    words, st = extract(data)
    assert words == expect, "full decode mismatch"
    assert st["cg_tag_records"] == 1 and st["dropped_unmapped"] > 0 and st["dropped_nonprimary_ref"] > 0
    assert st["kept_supplementary"] > 0 and st["contig_runs"] == ["chr19", "ERCC-00002", "chrM", "chrUn_GL000220v1", "chr1"]
    # truncated prefixes must give an exact prefix of the expected stream
    for cut in (len(data) // 7, len(data) // 3, len(data) // 2 + 333, len(data) - 40):
        w, _ = extract(data[:cut])
        assert w == expect[:len(w)], f"truncated decode at {cut} is not a prefix"
    # corruption inside a complete block must be detected
    bad = bytearray(data)
    bad[200] ^= 0xFF
    try:
        extract(bytes(bad))
    except (BamError, zlib.error):
        pass
    else:
        raise AssertionError("corruption not detected")
    print(f"selftest ok: {len(expect)} words, {st['records_total']} records")


def check_prefix(path: str) -> None:
    data = open(path, "rb").read()
    if data[:4] != BGZF_MAGIC or data[12:14] != b"BC":
        raise SystemExit(f"FATAL: {path} is not BGZF (first bytes {data[:16].hex()})")
    words, st = extract(data)
    if "SO:coordinate" not in st["header_hd"]:
        raise SystemExit(f"FATAL: {path} @HD not coordinate sorted: {st['header_hd']!r}")
    if "VN:2.15-r905" not in st["header_pg_minimap2"]:
        raise SystemExit(f"FATAL: {path} @PG minimap2 version unexpected: {st['header_pg_minimap2']!r}")
    if st["records_total"] < 1000:
        raise SystemExit(f"FATAL: {path} has only {st['records_total']} complete records")
    print(f"prefix ok: blocks={st['bgzf_blocks']} records={st['records_total']} kept={st['records_kept']} "
          f"words={len(words)} runs={','.join(st['contig_runs'][:6])}")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        selftest()
    elif len(sys.argv) == 3 and sys.argv[1] == "check-prefix":
        check_prefix(sys.argv[2])
    else:
        raise SystemExit(__doc__)
