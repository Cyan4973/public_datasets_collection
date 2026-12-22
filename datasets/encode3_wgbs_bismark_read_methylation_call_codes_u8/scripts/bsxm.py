#!/usr/bin/env python3
"""Pure-stdlib decoder for Bismark BAM prefixes: per-read XM:Z call strings.

Subcommands:
  selftest                 build synthetic BGZF/BAM inputs and check the decoder
  check PREFIX.bam [MINREADS]
                           validate a downloaded prefix (header pins + records)

Library use (build_samples.py): decode_prefix(bytes) -> PrefixDecode.

Decoding policy:
  * BGZF blocks are walked from offset 0; each block's BC subfield gives its
    size, the deflate payload is inflated raw (wbits=-15) and CRC32/ISIZE are
    checked. A block that runs past the end of the fetched prefix is the
    trailing partial block and is dropped; a malformed complete block is fatal.
  * The BAM header (magic, l_text, text, n_ref, refs) must be complete.
  * Records are walked in file order. The trailing partial record (its
    block_size runs past the inflated data) is dropped. Every complete record
    must pass strict checks (sizes, refID/pos inside @SQ, NUL-terminated
    printable name, flag 0 or 16 = single-end mapped) and its aux area is walked tag by tag by type
    (A c C s S i I f Z H B) until it ends exactly at the record end. Exactly one
    XM:Z tag must be present, its length must equal l_seq and its bytes must be
    a subset of '.zZxXhHuU'. Any violation is fatal (no silent skipping).
"""
from __future__ import annotations

import re
import struct
import sys
import zlib
from dataclasses import dataclass, field

XM_ALPHABET = frozenset(b".zZxXhHuU")
AUX_FIXED = {ord("A"): 1, ord("c"): 1, ord("C"): 1, ord("s"): 2, ord("S"): 2,
             ord("i"): 4, ord("I"): 4, ord("f"): 4}
B_SUB = {ord("c"): 1, ord("C"): 1, ord("s"): 2, ord("S"): 2, ord("i"): 4, ord("I"): 4, ord("f"): 4}
NAME_RE = re.compile(rb"[!-?A-~]+")
GRCH38_CHR1 = 248956422


class DecodeError(Exception):
    pass


@dataclass
class PrefixDecode:
    header_text: str
    refs: list
    blocks: int
    complete_block_bytes: int
    inflated_bytes: int
    records_end: int            # offset in inflated stream after last complete record
    xm: bytearray = field(default_factory=bytearray)
    read_lengths: list = field(default_factory=list)
    flags: dict = field(default_factory=dict)


def inflate_bgzf(data: bytes) -> tuple[bytes, int, int]:
    """Inflate all complete BGZF blocks of a prefix. Returns (inflated, n_blocks, bytes_used)."""
    out = bytearray()
    off = 0
    n = 0
    total = len(data)
    while off < total:
        if total - off < 18:
            break  # partial header at the very end
        if data[off:off + 4] != b"\x1f\x8b\x08\x04":
            raise DecodeError(f"bad BGZF magic at {off}")
        xlen = struct.unpack_from("<H", data, off + 10)[0]
        if off + 12 + xlen > total:
            break
        bsize = None
        p = off + 12
        end_x = off + 12 + xlen
        while p + 4 <= end_x:
            si1, si2, slen = data[p], data[p + 1], struct.unpack_from("<H", data, p + 2)[0]
            if si1 == 66 and si2 == 67 and slen == 2:
                bsize = struct.unpack_from("<H", data, p + 4)[0] + 1
            p += 4 + slen
        if bsize is None or p != end_x:
            raise DecodeError(f"BGZF block at {off} lacks a BC subfield")
        if off + bsize > total:
            break  # trailing partial block
        cdata = data[off + 12 + xlen: off + bsize - 8]
        crc, isize = struct.unpack_from("<II", data, off + bsize - 8)
        try:
            raw = zlib.decompress(cdata, -15)
        except zlib.error as e:
            raise DecodeError(f"inflate failed at block {off}: {e}") from None
        if len(raw) != isize or (zlib.crc32(raw) & 0xFFFFFFFF) != crc:
            raise DecodeError(f"CRC/ISIZE mismatch in block at {off}")
        out += raw
        off += bsize
        n += 1
    return bytes(out), n, off


def parse_header(buf: bytes) -> tuple[str, list, int]:
    if len(buf) < 12 or buf[:4] != b"BAM\x01":
        raise DecodeError("missing BAM magic")
    l_text = struct.unpack_from("<i", buf, 4)[0]
    p = 8 + l_text
    if l_text < 0 or p + 4 > len(buf):
        raise DecodeError("BAM header text incomplete")
    text = buf[8:p].rstrip(b"\0").decode("ascii")
    n_ref = struct.unpack_from("<i", buf, p)[0]
    p += 4
    refs = []
    for _ in range(n_ref):
        if p + 4 > len(buf):
            raise DecodeError("BAM reference list incomplete")
        l_name = struct.unpack_from("<i", buf, p)[0]
        if p + 4 + l_name + 4 > len(buf):
            raise DecodeError("BAM reference list incomplete")
        name = buf[p + 4: p + 4 + l_name].rstrip(b"\0").decode("ascii")
        l_ref = struct.unpack_from("<i", buf, p + 4 + l_name)[0]
        refs.append((name, l_ref))
        p += 4 + l_name + 4
    return text, refs, p


def check_header_pins(text: str, refs: list) -> None:
    """ENCODE3 single-end Bismark v0.15.0 / Bowtie1, unsorted, GRCh38.

    Single-end ENCODE3 BAMs are merges of per-chunk Bismark runs, so the header
    carries one @PG per chunk (ID:Bismark, ID:Bismark-<hex>, ...); every one of
    them must be Bismark v0.15.0 --bowtie1 on a single FASTQ input.
    """
    lines = text.split("\n")
    hd = [l for l in lines if l.startswith("@HD\t")]
    if len(hd) != 1 or "\tSO:unsorted" not in hd[0]:
        raise DecodeError(f"@HD must be SO:unsorted, got {hd}")
    pg = [l for l in lines if l.startswith("@PG\t")]
    bis = [l for l in pg if re.search(r"\tID:Bismark(\t|-)", l + "\t")]
    if not bis or len(bis) != len(pg):
        raise DecodeError(f"every @PG must be a Bismark entry, got {pg}")
    for l in bis:
        if "\tVN:v0.15.0" not in l or "--bowtie1" not in l:
            raise DecodeError(f"@PG is not Bismark v0.15.0 --bowtie1: {l}")
        if " -1 " in l or " -2 " in l:
            raise DecodeError(f"@PG is a paired-end Bismark run: {l}")
    names = dict(refs)
    if names.get("chr1") != GRCH38_CHR1:
        raise DecodeError(f"reference chr1 length {names.get('chr1')} is not GRCh38")


def _walk_aux(r: bytes, q: int) -> bytes | None:
    """Walk aux tags from offset q to the end of record r; return XM:Z bytes."""
    end = len(r)
    xm = None
    while q < end:
        if q + 3 > end:
            raise DecodeError("truncated aux tag header")
        tag = r[q:q + 2]
        typ = r[q + 2]
        q += 3
        if typ in AUX_FIXED:
            q += AUX_FIXED[typ]
        elif typ in (90, 72):  # 'Z', 'H'
            e = r.find(b"\0", q)
            if e < 0:
                raise DecodeError(f"unterminated {chr(typ)} aux {tag!r}")
            if tag == b"XM":
                if typ != 90:
                    raise DecodeError("XM tag is not type Z")
                if xm is not None:
                    raise DecodeError("duplicate XM tag")
                xm = r[q:e]
            q = e + 1
        elif typ == 66:  # 'B'
            if q + 5 > end:
                raise DecodeError("truncated B aux")
            sub = r[q]
            if sub not in B_SUB:
                raise DecodeError(f"bad B subtype {sub}")
            cnt = struct.unpack_from("<i", r, q + 1)[0]
            if cnt < 0:
                raise DecodeError("negative B count")
            q += 5 + cnt * B_SUB[sub]
        else:
            raise DecodeError(f"bad aux type {typ} for tag {tag!r}")
    if q != end:
        raise DecodeError("aux area overruns record end")
    return xm


def decode_prefix(data: bytes, check_pins: bool = True) -> PrefixDecode:
    buf, n_blocks, used = inflate_bgzf(data)
    text, refs, p = parse_header(buf)
    if check_pins:
        check_header_pins(text, refs)
    res = PrefixDecode(text, refs, n_blocks, used, len(buf), p)
    n_ref = len(refs)
    total = len(buf)
    while p + 4 <= total:
        bs = struct.unpack_from("<i", buf, p)[0]
        if bs < 32 or bs > 1 << 20:
            raise DecodeError(f"bad block_size {bs} at {p}")
        if p + 4 + bs > total:
            break  # trailing partial record
        r = buf[p + 4: p + 4 + bs]
        ref_id, pos, l_rn, _mapq, _bin, n_cig, flag, l_seq, nref_id, npos, _tlen = struct.unpack_from("<iiBBHHHiiii", r, 0)
        if not (0 <= ref_id < n_ref) or not (0 <= pos < refs[ref_id][1]):
            raise DecodeError(f"record at {p}: refID/pos {ref_id}/{pos} outside @SQ")
        if not (-1 <= nref_id < n_ref):
            raise DecodeError(f"record at {p}: bad next refID {nref_id}")
        if flag & ~0x10:
            raise DecodeError(f"record at {p}: flag {flag} is not a single-end mapped Bismark record (0 or 16)")
        if l_rn < 2 or 32 + l_rn > bs or r[32 + l_rn - 1] != 0 or not NAME_RE.fullmatch(r[32:32 + l_rn - 1]):
            raise DecodeError(f"record at {p}: bad read name")
        if l_seq <= 0:
            raise DecodeError(f"record at {p}: empty sequence")
        q = 32 + l_rn + 4 * n_cig + (l_seq + 1) // 2 + l_seq
        if q > bs:
            raise DecodeError(f"record at {p}: fixed fields overrun block")
        xm = _walk_aux(r, q)
        if xm is None:
            raise DecodeError(f"record at {p}: no XM:Z tag")
        if len(xm) != l_seq:
            raise DecodeError(f"record at {p}: XM length {len(xm)} != l_seq {l_seq}")
        if not XM_ALPHABET.issuperset(xm):
            raise DecodeError(f"record at {p}: XM has codes outside .zZxXhHuU: {sorted(set(xm) - XM_ALPHABET)}")
        res.xm += xm
        res.read_lengths.append(l_seq)
        res.flags[flag] = res.flags.get(flag, 0) + 1
        p += 4 + bs
    res.records_end = p
    return res


# ------------------------------------------------------------------ selftest

def _bgzf_block(raw: bytes) -> bytes:
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    cdata = c.compress(raw) + c.flush()
    bsize = 12 + 6 + len(cdata) + 8
    hdr = b"\x1f\x8b\x08\x04" + b"\0\0\0\0" + b"\0\xff" + struct.pack("<H", 6) + b"BC" + struct.pack("<HH", 2, bsize - 1)
    return hdr + cdata + struct.pack("<II", zlib.crc32(raw) & 0xFFFFFFFF, len(raw))


def _bgzf(raw: bytes, chunk: int = 7000) -> bytes:
    return b"".join(_bgzf_block(raw[i:i + chunk]) for i in range(0, len(raw), chunk))


def _record(name: bytes, ref_id: int, pos: int, flag: int, seq_len: int, aux: bytes) -> bytes:
    rn = name + b"\0"
    cigar = struct.pack("<I", (seq_len << 4) | 0)
    seq = bytes((seq_len + 1) // 2)
    qual = bytes([30]) * seq_len
    body = struct.pack("<iiBBHHHiiii", ref_id, pos, len(rn), 40, 4680, 1, flag, seq_len, -1, -1, 0)
    body += rn + cigar + seq + qual + aux
    return struct.pack("<i", len(body)) + body


def _synthetic(n_reads: int = 400, seed: int = 7):
    import random
    rng = random.Random(seed)
    text = ("@HD\tVN:1.0\tSO:unsorted\n"
            "@SQ\tSN:chr1\tLN:248956422\n@SQ\tSN:chr2\tLN:242193529\n"
            "@PG\tID:Bismark\tVN:v0.15.0\tCL:\"bismark --bowtie1 -n 1 -l 28 --multi 2 input X_rep1_100_trimmed.fq\"\n"
            "@PG\tID:Bismark-2CEF6D54\tVN:v0.15.0\tCL:\"bismark --bowtie1 -n 1 -l 28 --multi 2 input X_rep1_101_trimmed.fq\"\n").encode()
    refs = [(b"chr1\0", GRCH38_CHR1), (b"chr2\0", 242193529)]
    hdr = b"BAM\x01" + struct.pack("<i", len(text)) + text + struct.pack("<i", len(refs))
    for nm, ln in refs:
        hdr += struct.pack("<i", len(nm)) + nm + struct.pack("<i", ln)
    recs = []
    xms = []
    codes = b".........zZxXhHhh..uU"
    for i in range(n_reads):
        L = rng.choice([100, 100, 100, 99, 85, 37])
        xm = bytes(rng.choice(codes) for _ in range(L))
        aux_parts = [
            b"NMC" + bytes([rng.randrange(5)]),
            b"MDZ" + b"10A5\0",
            b"XMZ" + xm + b"\0",
            b"XRZ" + b"CT\0",
            b"XGZ" + b"GA\0",
        ]
        if i % 3 == 0:  # exotic types before XM to exercise the walker
            arr = struct.pack("<i", 3) + struct.pack("<3H", 1, 2, 3)
            aux_parts.insert(0, b"ZBBS" + arr)
            aux_parts.insert(1, b"ZHH" + b"1AE301\0")
            aux_parts.insert(2, b"ZAA" + b"Q")
            aux_parts.insert(3, b"ZFf" + struct.pack("<f", 1.5))
            aux_parts.insert(4, b"ZIi" + struct.pack("<i", -7))
            aux_parts.insert(5, b"ZXZ" + b"XMZ-not-a-tag\0")  # substring trap
        flag = rng.choice([0, 16])
        recs.append(_record(f"r{i}:1:2".encode(), rng.randrange(2), rng.randrange(1000000), flag, L, b"".join(aux_parts)))
        xms.append(xm)
    return hdr, recs, xms


def selftest() -> None:
    hdr, recs, xms = _synthetic()
    raw = hdr + b"".join(recs)
    data = _bgzf(raw)
    d = decode_prefix(data)
    assert bytes(d.xm) == b"".join(xms), "full decode mismatch"
    assert d.read_lengths == [len(x) for x in xms]
    assert d.records_end == len(raw)
    # truncated prefixes: must give exactly a whole-record prefix of the stream
    for cut in (len(data) // 3, len(data) // 2 + 11, len(data) - 5):
        t = decode_prefix(data[:cut])
        k = len(t.read_lengths)
        assert 0 < k < len(xms), (cut, k)
        assert bytes(t.xm) == b"".join(xms[:k]), f"truncated decode at {cut} is not a record prefix"
    # corrupted CRC is detected
    bad = bytearray(data)
    first = struct.unpack_from("<H", bad, 16)[0] + 1
    bad[first - 8] ^= 0xFF
    try:
        decode_prefix(bytes(bad))
        raise AssertionError("CRC corruption not detected")
    except DecodeError:
        pass
    # missing XM, bad alphabet, wrong header pins are all fatal
    # record 1 has no substring trap, so its first b"XMZ" is the real tag
    assert recs[1].count(b"XMZ") == 1
    for label, pos_delta, new in (("missing XM", 1, b"Q"), ("alphabet", 3, b"A")):
        rr = list(recs)
        r = bytearray(rr[1])
        r[r.index(b"XMZ") + pos_delta] = new[0]
        rr[1] = bytes(r)
        try:
            decode_prefix(_bgzf(hdr + b"".join(rr)))
            raise AssertionError(f"{label} not detected")
        except DecodeError:
            pass
    for old, new in ((b"SO:unsorted", b"SO:coordin"), (b"2CEF6D54\tVN:v0.15.0", b"2CEF6D54\tVN:v0.22.1"),
                     (b"--bowtie1", b"--bowtie2"), (b"input X_rep1_101", b"-1 a -2 b X_rep1_101")):
        h2 = hdr.replace(old, new)
        try:
            decode_prefix(_bgzf(h2 + b"".join(recs)))
            raise AssertionError(f"header pin {old!r} not enforced")
        except DecodeError:
            pass
    rr = list(recs)
    r = bytearray(rr[1])
    struct.pack_into("<H", r, 4 + 14, 99)
    rr[1] = bytes(r)
    try:
        decode_prefix(_bgzf(hdr + b"".join(rr)))
        raise AssertionError("paired flag not rejected")
    except DecodeError:
        pass
    print(f"bsxm selftest ok: {len(xms)} reads, {len(d.xm)} codes, truncation/CRC/XM/alphabet/flag/header checks pass")


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "selftest":
        selftest()
        return 0
    if len(argv) >= 3 and argv[1] == "check":
        minreads = int(argv[3]) if len(argv) > 3 else 5000
        data = open(argv[2], "rb").read()
        try:
            d = decode_prefix(data)
        except DecodeError as e:
            print(f"INVALID {argv[2]}: {e}")
            return 2
        if len(d.read_lengths) < minreads:
            print(f"INVALID {argv[2]}: only {len(d.read_lengths)} complete reads")
            return 2
        counts = {chr(c): d.xm.count(c) for c in sorted(XM_ALPHABET) if d.xm.count(c)}
        print(f"ok {argv[2]} reads={len(d.read_lengths)} codes={len(d.xm)} blocks={d.blocks} counts={counts}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
