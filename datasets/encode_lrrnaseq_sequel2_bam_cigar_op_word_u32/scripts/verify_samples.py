#!/usr/bin/env python3
"""Independent verifier: re-derive every sample from the BAM prefixes.

Usage: verify_samples.py RECIPE_DIR DATA_ROOT

Does not import bamcigar.py. Own pieces: gzip-member inflation (wbits=31,
member by member; an unfinished trailing member is discarded), own header
parse, own record walker with an extra BAI-bin == reg2bin(CIGAR span) check on
every mapped record, own record policy (mapped, primary chr1-22/X/Y; CG:B,I
substitution for kSmN placeholder CIGARs). Compares bytes and sha256 with each
sample, checks the index rows, exclusions, op codes, upper-byte use,
degeneracy, floors and the manifest totals.
"""
from __future__ import annotations

import hashlib
import json
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "encode_lrrnaseq_sequel2_bam_cigar_op_word_u32"
SERIES_ID = "bam_cigar_op_word_u32"
PREFIX_BYTES = 8388608
MIN_WORDS = 20000
KEEP_REFS = {"chr%d" % i for i in range(1, 23)} | {"chrX", "chrY"}
CONSUMES_REF = {0, 2, 3, 7, 8}


def fail(msg: str) -> None:
    raise SystemExit("FATAL: " + msg)


def inflate_members(data: bytes) -> bytes:
    parts = []
    rest = data
    while rest:
        d = zlib.decompressobj(31)
        try:
            out = d.decompress(rest)
        except zlib.error:
            break  # truncated member header/deflate at the cut
        if not d.eof:
            break  # unfinished trailing member: discarded
        parts.append(out)
        rest = d.unused_data
    return b"".join(parts)


def reg2bin(beg: int, end: int) -> int:
    end -= 1
    if beg >> 14 == end >> 14:
        return ((1 << 15) - 1) // 7 + (beg >> 14)
    if beg >> 17 == end >> 17:
        return ((1 << 12) - 1) // 7 + (beg >> 17)
    if beg >> 20 == end >> 20:
        return ((1 << 9) - 1) // 7 + (beg >> 20)
    if beg >> 23 == end >> 23:
        return ((1 << 6) - 1) // 7 + (beg >> 23)
    if beg >> 26 == end >> 26:
        return ((1 << 3) - 1) // 7 + (beg >> 26)
    return 0


def cg_tag(rec: bytes, q: int):
    sizes = {"c": 1, "C": 1, "s": 2, "S": 2, "i": 4, "I": 4, "f": 4}
    while q < len(rec):
        tag, ty = rec[q:q + 2], chr(rec[q + 2])
        q += 3
        if ty in "AcC":
            q += 1
        elif ty in "sS":
            q += 2
        elif ty in "iIf":
            q += 4
        elif ty in "ZH":
            q = rec.index(0, q) + 1
        elif ty == "B":
            sub, cnt = chr(rec[q]), int.from_bytes(rec[q + 1:q + 5], "little", signed=True)
            if tag == b"CG" and sub == "I":
                return list(struct.unpack_from("<%dI" % cnt, rec, q + 5))
            q += 5 + cnt * sizes[sub]
        else:
            fail("unknown aux type %r" % ty)
    return None


def derive(data: bytes):
    buf = inflate_members(data)
    if buf[:4] != b"BAM\x01":
        fail("no BAM magic")
    l_text = int.from_bytes(buf[4:8], "little", signed=True)
    text = buf[8:8 + l_text].decode("ascii", "replace")
    p = 8 + l_text
    n_ref = int.from_bytes(buf[p:p + 4], "little", signed=True)
    p += 4
    names = []
    for _ in range(n_ref):
        ln = int.from_bytes(buf[p:p + 4], "little", signed=True)
        names.append(buf[p + 4:p + 3 + ln].decode())
        p += 8 + ln
    words = []
    recs = kept = 0
    first = last = None
    while True:
        if p + 4 > len(buf):
            break
        bs = int.from_bytes(buf[p:p + 4], "little", signed=True)
        if p + 4 + bs > len(buf):
            break
        r = buf[p + 4:p + 4 + bs]
        refid, pos = struct.unpack_from("<ii", r, 0)
        lrn, bin_, ncig, flag = r[8], struct.unpack_from("<H", r, 10)[0], struct.unpack_from("<H", r, 12)[0], struct.unpack_from("<H", r, 14)[0]
        lseq = struct.unpack_from("<i", r, 16)[0]
        cig = list(struct.unpack_from("<%dI" % ncig, r, 32 + lrn))
        tail = 32 + lrn + 4 * ncig + (lseq + 1) // 2 + lseq
        if tail > bs:
            fail("record overruns block_size")
        if ncig == 2 and cig[0] == ((lseq << 4) | 4) and (cig[1] & 15) == 3:
            real = cg_tag(r, tail)
            if real is not None:
                cig = real
        recs += 1
        if not flag & 4 and refid >= 0:
            span = sum(w >> 4 for w in cig if (w & 15) in CONSUMES_REF) or 1
            if bin_ != reg2bin(pos, pos + span):
                fail("BAI bin mismatch at record %d (bin %d vs %d)" % (recs, bin_, reg2bin(pos, pos + span)))
        if not flag & 4 and refid >= 0 and names[refid] in KEEP_REFS:
            kept += 1
            if any((w & 15) > 8 for w in cig):
                fail("op code > 8")
            words.extend(cig)
            if first is None:
                first = [names[refid], pos + 1]
            last = [names[refid], pos + 1]
        p += 4 + bs
    return words, text, recs, kept, first, last


def main() -> None:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    lines = (recipe / "sources.tsv").read_text().splitlines()
    cols = lines[0].split("\t")
    srcs = [dict(zip(cols, l.split("\t"))) for l in lines[1:]]
    if len(srcs) != 84:
        fail("expected 84 pinned sources, got %d" % len(srcs))
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = {json.loads(l)["accession"]: json.loads(l) for l in idx_path.read_text().splitlines()}
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    excluded = stats["excluded"]
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f.stem for f in out_dir.glob("*.u32")}
    if on_disk != set(index):
        fail("sample files and index rows differ")
    tot_v = tot_b = 0
    sizes = []
    agg = [0] * 9
    for s in srcs:
        acc = s["accession"]
        data = (root / "downloads" / DATASET_ID / "prefix" / f"{acc}.bam.prefix").read_bytes()
        if len(data) != PREFIX_BYTES:
            fail(f"{acc} prefix size {len(data)}")
        words, text, recs, kept, first, last = derive(data)
        if "SO:coordinate" not in text or "minimap2" not in text or "VN:2.15-r905" not in text:
            fail(f"{acc} header lacks SO:coordinate / minimap2 2.15-r905")
        n = len(words)
        counts: dict = {}
        for w in words:
            counts[w] = counts.get(w, 0) + 1
        top = max(counts.values()) if counts else 0
        expect_excl = None
        if n < MIN_WORDS:
            expect_excl = "few"
        elif top / n >= 0.8:
            expect_excl = "fill"
        if expect_excl:
            if acc not in excluded or acc in index:
                fail(f"{acc} should be excluded ({expect_excl})")
            print(f"{acc} excluded as expected: {excluded[acc]}")
            continue
        if acc in excluded or acc not in index:
            fail(f"{acc} missing from index")
        row = index[acc]
        payload = struct.pack("<%dI" % n, *words)
        disk = (root / row["sample_path"]).read_bytes()
        if disk != payload or hashlib.sha256(disk).hexdigest() != row["sha256"]:
            fail(f"{acc} sample bytes differ from independent re-derivation")
        expect_row = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                      "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * n, "value_count": n,
                      "min": min(words), "max": max(words), "records_kept": kept,
                      "first_kept_record": first, "last_kept_record": last}
        for k, v in expect_row.items():
            if row.get(k) != v:
                fail(f"{acc} index field {k}={row.get(k)!r} expected {v!r}")
        if not row["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail(f"{acc} sample_path")
        ops = [0] * 9
        for w in words:
            ops[w & 15] += 1
        big = sum(1 for w in words if w > 65535)
        if len(counts) < 100:
            fail(f"{acc} only {len(counts)} distinct words")
        if big / n < 0.001:
            fail(f"{acc} upper bytes almost unused ({big}/{n} words > 65535)")
        if ops[3] / n < 0.05:
            fail(f"{acc} hardly spliced: N fraction {ops[3] / n:.3f}")
        for i in range(9):
            agg[i] += ops[i]
        tot_v += n
        tot_b += 4 * n
        sizes.append(n)
        print(f"{acc} ok words={n} records={kept}/{recs} >65535={big / n:.3f} "
              + " ".join("%s=%.3f" % ("MIDNSHP=X"[i], ops[i] / n) for i in range(9) if ops[i]))
    stale = set(excluded) - {s["accession"] for s in srcs}
    if stale:
        fail(f"unknown excluded accessions {stale}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if not (tot_v >= 10000 or tot_b >= 100000) or median < 1000:
        fail("acceptance floors not met")
    if tot_b > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    man = (recipe / "manifest.toml").read_text()
    sc = int(re.search(r"(?m)^sample_count\s*=\s*(\d+)", man).group(1))
    tb = int(re.search(r"(?m)^total_size_bytes\s*=\s*(\d+)", man).group(1))
    if sc != len(sizes) or tb != tot_b:
        fail(f"manifest sample_count/total_size_bytes {sc}/{tb} != realized {len(sizes)}/{tot_b}")
    print(f"verify ok: {len(sizes)} samples, {len(excluded)} excluded, {tot_v} values, {tot_b} bytes, median {median} values")
    print("aggregate op mix: " + " ".join("%s=%.4f" % ("MIDNSHP=X"[i], agg[i] / tot_v) for i in range(9) if agg[i]))


if __name__ == "__main__":
    main()
