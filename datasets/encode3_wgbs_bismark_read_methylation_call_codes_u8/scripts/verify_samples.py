#!/usr/bin/env python3
"""Independent verifier for encode3_wgbs_bismark_read_methylation_call_codes_u8.

Usage: verify_samples.py RECIPE_DIR DATA_ROOT

Does NOT import bsxm.py. Re-derives every sample from the downloaded 2 MiB
prefixes with its own decoder (each BGZF block inflated as a gzip member with
zlib wbits=31, so zlib checks the CRC32/ISIZE trailer; own BAM header parse;
own record walker with a separate aux-tag skipper), then checks:
  * bytes and sha256 of every primary (.u8) and auxiliary (.u16) sample;
  * header pins (SO:unsorted, every @PG Bismark v0.15.0 --bowtie1 single-end,
    GRCh38 chr1 length) and record pins (flag 0/16, XM length == l_seq);
  * alphabet subset of '.zZxXhHuU' (stored ASCII, no remap);
  * degeneracy: >= 5 distinct codes, the CpG/CHG/CHH contexts all present
    ('z','Z','x','h' each > 0), '.' fraction inside [0.50, 0.95];
  * index rows (keys, sizes, roles), all 45 pinned accessions present;
  * floors (>= 10,000 primary values, median >= 1,000), the 1 GB cap and the
    manifest sample_count / total_size_bytes of both series.
"""
from __future__ import annotations

import hashlib
import json
import statistics
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "encode3_wgbs_bismark_read_methylation_call_codes_u8"
PRIMARY = "xm_call_codes_u8"
AUX = "xm_read_length_u16"
PREFIX = 2097152
EXPECTED = 45
ALPHABET = set(b".zZxXhHuU")
SKIP = {"A": 1, "c": 1, "C": 1, "s": 2, "S": 2, "i": 4, "I": 4, "f": 4}
BSIZE = {"c": 1, "C": 1, "s": 2, "S": 2, "i": 4, "I": 4, "f": 4}
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def inflate_members(data: bytes) -> bytes:
    """Inflate BGZF blocks as individual gzip members; drop the trailing partial one."""
    parts = []
    pos = 0
    n = len(data)
    mv = memoryview(data)
    while pos < n:
        if n - pos < 18:
            break
        if data[pos] != 0x1F or data[pos + 1] != 0x8B:
            fail(f"gzip member magic missing at {pos}")
        xlen = data[pos + 10] | (data[pos + 11] << 8)
        extra = data[pos + 12: pos + 12 + xlen]
        size = None
        i = 0
        while i + 4 <= len(extra):
            slen = extra[i + 2] | (extra[i + 3] << 8)
            if extra[i:i + 2] == b"BC":
                size = (extra[i + 4] | (extra[i + 5] << 8)) + 1
            i += 4 + slen
        if size is None:
            if pos + 12 + xlen > n:
                break
            fail(f"no BC subfield at {pos}")
        if pos + size > n:
            break
        d = zlib.decompressobj(31)
        try:
            out = d.decompress(mv[pos:pos + size])
        except zlib.error as e:
            fail(f"gzip member at {pos}: {e}")
        if not d.eof or d.unused_data:
            fail(f"gzip member at {pos} does not end at its BSIZE")
        parts.append(out)
        pos += size
    return b"".join(parts)


def rederive(data: bytes) -> tuple[bytes, list[int]]:
    raw = inflate_members(data)
    if raw[:4] != b"BAM\x01":
        fail("BAM magic")
    (lt,) = struct.unpack("<i", raw[4:8])
    text = raw[8:8 + lt].decode("ascii").rstrip("\0")
    off = 8 + lt
    (nref,) = struct.unpack("<i", raw[off:off + 4])
    off += 4
    reflen = []
    names = {}
    for _ in range(nref):
        (ln,) = struct.unpack("<i", raw[off:off + 4])
        nm = raw[off + 4: off + 4 + ln - 1].decode()
        (L,) = struct.unpack("<i", raw[off + 4 + ln: off + 8 + ln])
        reflen.append(L)
        names[nm] = L
        off += 8 + ln
    if off > len(raw):
        fail("header incomplete")
    hd = [x for x in text.splitlines() if x.startswith("@HD")]
    if len(hd) != 1 or "SO:unsorted" not in hd[0].split("\t"):
        fail(f"header @HD {hd}")
    pgs = [x for x in text.splitlines() if x.startswith("@PG")]
    if not pgs:
        fail("no @PG")
    for pg in pgs:
        f = dict(t.split(":", 1) for t in pg.split("\t")[1:] if ":" in t)
        if not (f.get("ID", "") == "Bismark" or f.get("ID", "").startswith("Bismark-")):
            fail(f"non-Bismark @PG {pg}")
        if f.get("VN") != "v0.15.0" or "--bowtie1" not in f.get("CL", "") or " -1 " in f.get("CL", "") or " -2 " in f.get("CL", ""):
            fail(f"@PG not single-end Bismark v0.15.0 --bowtie1: {pg}")
    if names.get("chr1") != 248956422:
        fail("not GRCh38")
    codes = bytearray()
    lens = []
    end = len(raw)
    while off + 4 <= end:
        (bs,) = struct.unpack("<i", raw[off:off + 4])
        if bs < 32:
            fail(f"block_size {bs}")
        if off + 4 + bs > end:
            break
        rec = raw[off + 4: off + 4 + bs]
        rid, pos = struct.unpack("<ii", rec[:8])
        lrn = rec[8]
        ncig, flag = struct.unpack("<HH", rec[12:16])
        (lseq,) = struct.unpack("<i", rec[16:20])
        if not (0 <= rid < nref and 0 <= pos < reflen[rid]):
            fail(f"record refID/pos {rid}/{pos}")
        if flag not in (0, 16):
            fail(f"flag {flag}")
        if lseq <= 0 or rec[32 + lrn - 1] != 0:
            fail("record name/seq")
        q = 32 + lrn + 4 * ncig + (lseq + 1) // 2 + lseq
        found = []
        while q < bs:
            tag = rec[q:q + 2]
            t = chr(rec[q + 2])
            q += 3
            if t in SKIP:
                q += SKIP[t]
            elif t == "Z" or t == "H":
                z = rec.index(b"\0", q)
                if tag == b"XM":
                    found.append((t, rec[q:z]))
                q = z + 1
            elif t == "B":
                sub = chr(rec[q])
                (cnt,) = struct.unpack("<i", rec[q + 1:q + 5])
                q += 5 + BSIZE[sub] * cnt
            else:
                fail(f"aux type {t!r}")
        if q != bs:
            fail("aux overrun")
        if len(found) != 1 or found[0][0] != "Z":
            fail(f"XM tags {len(found)}")
        xm = found[0][1]
        if len(xm) != lseq:
            fail("XM length != l_seq")
        codes += xm
        lens.append(lseq)
        off += 4 + bs
    return bytes(codes), lens


def main() -> None:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {PRIMARY, AUX} or series[PRIMARY]["role"] != "primary" or series[AUX]["role"] != "auxiliary":
        fail("manifest series/roles")
    lines = (recipe / "sources.tsv").read_text().splitlines()
    hdr = lines[0].split("\t")
    sources = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln]
    if len(sources) != EXPECTED or len({s["experiment"] for s in sources}) != EXPECTED:
        fail("sources.tsv must pin 45 BAMs from 45 distinct experiments")
    idx = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx.read_text().splitlines() if x.strip()]
    by = {}
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row missing {k}")
        if r["dataset_id"] != DATASET_ID or r["endianness"] != "little" or r["numeric_kind"] != "uint":
            fail("index row fields")
        by[(r["series_id"], r["source_accession"])] = r
    if len(rows) != 2 * EXPECTED:
        fail(f"index has {len(rows)} rows, expected {2 * EXPECTED}")

    prim_counts = []
    totals = {PRIMARY: [0, 0], AUX: [0, 0]}
    dot_fracs = []
    for s in sources:
        acc = s["accession"]
        data = (root / "downloads" / DATASET_ID / f"{acc}.prefix.bam").read_bytes()
        if len(data) != PREFIX:
            fail(f"{acc}: prefix size {len(data)}")
        codes, lens = rederive(data)
        aux = struct.pack(f"<{len(lens)}H", *lens)
        pr, ar = by.get((PRIMARY, acc)), by.get((AUX, acc))
        if pr is None or ar is None:
            fail(f"{acc}: index rows missing")
        if (pr["bit_width"], pr["element_size_bytes"], ar["bit_width"], ar["element_size_bytes"]) != (8, 1, 16, 2):
            fail(f"{acc}: widths")
        pbytes = (root / pr["sample_path"]).read_bytes()
        abytes = (root / ar["sample_path"]).read_bytes()
        if pbytes != codes:
            fail(f"{acc}: primary sample bytes differ from re-derivation")
        if abytes != aux:
            fail(f"{acc}: auxiliary sample bytes differ from re-derivation")
        if hashlib.sha256(pbytes).hexdigest() != pr["sha256"] or hashlib.sha256(abytes).hexdigest() != ar["sha256"]:
            fail(f"{acc}: sha256 mismatch")
        if pr["value_count"] != len(codes) or pr["sample_size_bytes"] != len(codes):
            fail(f"{acc}: primary counts")
        if ar["value_count"] != len(lens) or ar["sample_size_bytes"] != 2 * len(lens) or sum(lens) != len(codes):
            fail(f"{acc}: auxiliary counts")
        present = set(codes)
        if not present <= ALPHABET:
            fail(f"{acc}: codes outside alphabet {sorted(present - ALPHABET)}")
        if len(present) < 5 or not all(codes.count(c) > 0 for c in b"zZxh"):
            fail(f"{acc}: degenerate code set {sorted(chr(c) for c in present)}")
        dot = codes.count(b"."[0]) / len(codes)
        if not 0.50 <= dot <= 0.95:
            fail(f"{acc}: '.' fraction {dot:.4f} outside [0.50, 0.95]")
        if len(lens) < 5000 or min(lens) < 1 or max(lens) > 255:
            fail(f"{acc}: read count/length out of range")
        dot_fracs.append(dot)
        prim_counts.append(len(codes))
        totals[PRIMARY][0] += 1
        totals[PRIMARY][1] += len(codes)
        totals[AUX][0] += 1
        totals[AUX][1] += len(aux)
        print(f"ok {acc}: reads={len(lens)} codes={len(codes)} dot={dot:.4f}")

    for sid, (cnt, size) in totals.items():
        if series[sid]["sample_count"] != cnt or series[sid]["total_size_bytes"] != size:
            fail(f"manifest {sid}: sample_count/total_size_bytes {series[sid]['sample_count']}/{series[sid]['total_size_bytes']} != realized {cnt}/{size}")
    total = sum(prim_counts)
    med = statistics.median(prim_counts)
    if total < 10000 or med < 1000:
        fail("acceptance floors")
    if totals[PRIMARY][1] > 1_000_000_000:
        fail("1 GB cap")
    print(f"VERIFY OK: {len(prim_counts)} primary samples, {total} values ({totals[PRIMARY][1]} bytes), "
          f"median {med:.0f}, min {min(prim_counts)}, max {max(prim_counts)}; "
          f"'.' fraction {min(dot_fracs):.4f}-{max(dot_fracs):.4f} (fill warning expected); "
          f"auxiliary {totals[AUX][0]} samples {totals[AUX][1]} bytes")


if __name__ == "__main__":
    main()
