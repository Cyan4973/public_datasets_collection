#!/usr/bin/env python3
"""Independent re-derivation of encode_rnaseq_star_bam_template_length_i32.

Usage: verify_samples.py RECIPE_DIR DATA_ROOT

Does not import bamtlen.py. Differences from the build path:
  * BGZF blocks are inflated as complete gzip members (zlib wbits=31, which
    checks CRC32 and ISIZE itself), with BSIZE read from the fixed htslib
    extra-field layout (XLEN 6, 'BC' subfield) instead of a generic scan;
  * the BAM header is parsed from head.bin directly (head.json is not used);
  * the record sync point is re-found with a separate scan (memoryview
    offsets, its own plausibility predicate) and must equal the one recorded
    by the build;
  * records are walked with explicit int.from_bytes offsets.
Then the same record policy is applied and the result must be byte-identical
to the sample file (sha256 too). Also checks floors, degenerate samples, the
fill policy and the manifest totals.
"""
from __future__ import annotations

import collections
import hashlib
import json
import statistics
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "encode_rnaseq_star_bam_template_length_i32"
SERIES_ID = "bam_template_length_i32"
CHAIN = 64


def u32(b, o):
    return int.from_bytes(b[o:o + 4], "little")


def i32(b, o):
    return int.from_bytes(b[o:o + 4], "little", signed=True)


def inflate_from(buf: bytes, start: int) -> bytes:
    out = []
    p = start
    while p + 18 <= len(buf):
        if buf[p:p + 4] != b"\x1f\x8b\x08\x04" or buf[p + 10:p + 12] != b"\x06\x00" or buf[p + 12:p + 14] != b"BC":
            raise SystemExit(f"non-htslib BGZF header at {p}")
        bsize = int.from_bytes(buf[p + 16:p + 18], "little") + 1
        if p + bsize > len(buf):
            break
        d = zlib.decompressobj(31)
        piece = d.decompress(buf[p:p + bsize])
        if not d.eof or d.unused_data:
            raise SystemExit(f"gzip member at {p} not exactly BSIZE")
        out.append(piece)
        p += bsize
    return b"".join(out)


def header(buf: bytes):
    data = inflate_from(buf, 0)
    if data[:4] != b"BAM\x01":
        raise SystemExit("head.bin lacks BAM magic")
    p = 8 + i32(data, 4)
    n = i32(data, p)
    p += 4
    names, lens = [], []
    for _ in range(n):
        ln = i32(data, p)
        names.append(data[p + 4:p + 3 + ln].decode())
        lens.append(i32(data, p + 4 + ln))
        p += 8 + ln
    return names, lens, p


def rec_fields(data, o, lens):
    """Return (next, ref, pos, flag, tlen) or None (incomplete) or False (implausible)."""
    if o + 36 > len(data):
        return None
    bs = i32(data, o)
    if bs < 34 or bs > 65536:
        return False
    if o + 4 + bs > len(data):
        return None
    ref, pos = i32(data, o + 4), i32(data, o + 8)
    lrn = data[o + 12]
    ncig = int.from_bytes(data[o + 16:o + 18], "little")
    flag = int.from_bytes(data[o + 18:o + 20], "little")
    lseq = i32(data, o + 20)
    nref, npos, tlen = i32(data, o + 24), i32(data, o + 28), i32(data, o + 32)
    if not (-1 <= ref < len(lens) and -1 <= nref < len(lens)):
        return False
    if ref >= 0 and not 0 <= pos < lens[ref]:
        return False
    if ref < 0 and pos != -1:
        return False
    if nref >= 0 and not -1 <= npos < lens[nref]:
        return False
    if lrn < 2 or not 0 <= lseq <= 100000 or 32 + lrn + 4 * ncig + (lseq + 1) // 2 + lseq > bs:
        return False
    nm = data[o + 36:o + 36 + lrn]
    if nm[-1] != 0 or b"\x00" in nm[:-1] or any(c < 33 or c > 126 for c in nm[:-1]):
        return False
    return o + 4 + bs, ref, pos, flag, tlen


def sortkey(ref, pos):
    return (ref, pos) if ref >= 0 else (1 << 30, 0)


def find_sync(data, lens):
    for i in range(0, len(data) - 36):
        p, last, good = i, None, 0
        while good < CHAIN:
            r = rec_fields(data, p, lens)
            if not r:
                break
            k = sortkey(r[1], r[2])
            if last is not None and k < last:
                break
            last, p, good = k, r[0], good + 1
        if good == CHAIN:
            return i
    raise SystemExit("verify: no sync point")


def derive_window(buf, names, lens, first_record, w):
    if w["byte_offset"] == 0:
        data = inflate_from(buf, 0)
        start = first_record
    else:
        if w["bgzf_skip"] >= 65536 + 18:
            raise SystemExit("implausible bgzf_skip")
        # The recorded block start must be the first offset carrying an htslib
        # BGZF header whose complete member inflates as gzip.
        j = buf.find(b"\x1f\x8b\x08\x04")
        while True:
            if j < 0:
                raise SystemExit("no BGZF block in window")
            ok = False
            if buf[j + 10:j + 14] == b"\x06\x00BC":
                bsize = int.from_bytes(buf[j + 16:j + 18], "little") + 1
                if j + bsize <= len(buf):
                    try:
                        d = zlib.decompressobj(31)
                        d.decompress(buf[j:j + bsize])
                        ok = d.eof and not d.unused_data
                    except zlib.error:
                        ok = False
            if ok:
                break
            j = buf.find(b"\x1f\x8b\x08\x04", j + 1)
        if j != w["bgzf_skip"]:
            raise SystemExit(f"first BGZF block {j} != recorded bgzf_skip {w['bgzf_skip']}")
        data = inflate_from(buf, j)
        start = find_sync(data, lens)
        if start != w["sync_offset"]:
            raise SystemExit(f"sync mismatch {start} != {w['sync_offset']}")
    chrom, pos0 = w["target"].split(":")
    target = (names.index(chrom), int(pos0))
    out = []
    p, last, recs = start, None, 0
    while True:
        r = rec_fields(data, p, lens)
        if r is None:
            break
        if r is False:
            raise SystemExit(f"implausible record after sync at {p}")
        p, ref, pos, flag, tlen = r
        k = sortkey(ref, pos)
        if last is not None and k < last:
            raise SystemExit("coordinate order violated")
        last = k
        if k < target:
            continue
        recs += 1
        if flag & 1 and not flag & 4 and not flag & 8:
            out.append(tlen)
    if recs != w["records"] or len(out) != w["kept"]:
        raise SystemExit(f"record count mismatch {recs}/{len(out)} vs {w['records']}/{w['kept']}")
    return out


def main() -> None:
    recipe, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    dl = data_root / "downloads" / DATASET_ID
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    targets = [ln.split("\t")[1] + ":" + ln.split("\t")[2] for ln in (recipe / "targets.tsv").read_text().splitlines()[1:]]
    pinned = {ln.split("\t")[0] for ln in (recipe / "sources.tsv").read_text().splitlines()[1:]}
    seen = set()
    sizes, values = [], []
    for row in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4), ("role", "primary")):
            if row.get(k) != v:
                raise SystemExit(f"bad {k} in {row['sample_path']}")
        acc = row["accession"]
        if acc not in pinned or acc in seen:
            raise SystemExit(f"unexpected or duplicate accession {acc}")
        seen.add(acc)
        if [w["target"] for w in row["windows"]] != targets:
            raise SystemExit(f"{acc}: loci differ from targets.tsv")
        names, lens, first = header((dl / acc / "head.bin").read_bytes())
        derived = []
        prev_end = 0
        for w in row["windows"]:
            if w["byte_offset"] < prev_end:
                raise SystemExit(f"{acc}: overlapping windows")
            buf = (dl / acc / f"w{w['locus']}.bin").read_bytes()
            if len(buf) != w["byte_length"]:
                raise SystemExit(f"{acc}: window size mismatch")
            derived.extend(derive_window(buf, names, lens, first, w))
            prev_end = w["byte_offset"] + w["byte_length"]
        raw = b"".join(v.to_bytes(4, "little", signed=True) for v in derived)
        path = data_root / row["sample_path"]
        disk = path.read_bytes()
        if disk != raw:
            raise SystemExit(f"{acc}: sample bytes differ from independent re-derivation")
        if len(raw) != row["sample_size_bytes"] or len(derived) != row["value_count"]:
            raise SystemExit(f"{acc}: size/count mismatch")
        if hashlib.sha256(raw).hexdigest() != row["sha256"]:
            raise SystemExit(f"{acc}: sha256 mismatch")
        c = collections.Counter(derived)
        top = c.most_common(1)[0][1] / len(derived)
        if len(c) < 100 or top >= 0.8:
            raise SystemExit(f"{acc}: degenerate sample distinct={len(c)} top={top:.3f}")
        if min(derived) != row["min"] or max(derived) != row["max"]:
            raise SystemExit(f"{acc}: min/max mismatch")
        if c.get(0, 0) / len(derived) > 0.05:
            raise SystemExit(f"{acc}: zero TLEN fraction {c.get(0, 0) / len(derived):.3f} > 5% (record policy broken?)")
        sizes.append(len(raw))
        values.append(len(derived))
        print(f"verified {acc} values={len(derived)} distinct={len(c)} top={top:.4f}", flush=True)

    total = sum(sizes)
    if len(rows) < 20 or sum(values) < 10000 or total < 100 * 1024 or statistics.median(values) < 1000:
        raise SystemExit("floors not met")
    if total > 1_000_000_000:
        raise SystemExit("primary bytes exceed cap")
    if stats["sample_count"] != len(rows) or stats["total_primary_bytes"] != total:
        raise SystemExit("ingest_stats mismatch")
    excluded = {e["accession"] for e in stats["excluded"]}
    if seen | excluded != pinned:
        raise SystemExit(f"pinned files unaccounted for: {sorted(pinned - seen - excluded)}")
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    print(f"verify ok samples={len(rows)} primary_values={sum(values)} primary_bytes={total} "
          f"median_values={statistics.median(values)} excluded={len(excluded)}")


if __name__ == "__main__":
    main()
