#!/usr/bin/env python3
"""10x Cell Ranger ATAC / ARC fragment-start helper (pure standard library).

Subcommands
  selftest      synthetic BGZF + tabix round trip through both decoders
  check-pages   license content checks on the pinned Wayback snapshots
  check-tbi     tabix index identity + derived byte range == pinned range
  check-range   BGZF tiling, per-block CRC/ISIZE, end virtual offset, sha256
  build         decoder A -> samples + samples.jsonl
  verify        decoder B (independent) -> byte-equal check + invariants

Byte ranges: each fragments.tsv.gz is coordinate sorted and BGZF compressed,
with chr21 immediately followed by chr22. The tabix (.tbi) index gives, per
reference, the virtual offsets (coffset << 16 | uoffset) of the first and
one-past-last record. A downloaded range starts at the chr21 start block and
ends with the block holding the chr22 end virtual offset.
"""
import argparse
import array
import gzip
import hashlib
import html
import json
import os
import re
import struct
import sys
import zlib

DATASET_ID = "tenx_cellranger_atac_chr22_fragment_start_bp_u32"
SERIES_ID = "fragment_start_bp_u32"
CHROMS = ("chr21", "chr22")
# GRCh38 (GRCh38-2020-A reference FASTA) primary assembly lengths.
CHROM_LEN = {"chr21": 46709983, "chr22": 50818468}
META_BIN = 37450  # htslib pseudo-bin for tabix/BAI (min_shift 14, depth 5)
LICENSE_SENTENCE = re.compile(
    r"This dataset is licensed under the Creative Commons Attribution 4\.0 "
    r"International \( ?CC BY 4\.0 ?\) ?license\."
)
CDN = "https://cf.10xgenomics.com/samples/"


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


# ----------------------------------------------------------------- tables

def read_tsv(path, ncols_min):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            f = line.split("\t")
            if len(f) < ncols_min:
                die(f"{path}: short row {line!r}")
            rows.append(f)
    return rows


def load_datasets(path):
    out = []
    for f in read_tsv(path, 9):
        out.append({
            "dataset": f[0], "cdn_path": f[1], "pipeline": f[2],
            "object_size": int(f[3]), "etag": f[4], "tbi_size": int(f[5]),
            "tbi_md5": f[6], "range_start": int(f[7]), "range_end": int(f[8]),
            "range_sha256": f[9] if len(f) > 9 else "",
        })
    return out


def tbi_name(ds):
    return ds["cdn_path"].rsplit("/", 1)[1] + ".tbi"


def range_name(ds):
    return f"{ds['dataset']}.chr21_chr22.bgzf"


# ----------------------------------------------------------------- tabix

def parse_tbi(data):
    """Return (header, {name: {'chunk_min','chunk_max','meta_beg','meta_end','n_mapped'}})."""
    d = gzip.decompress(data)
    if d[:4] != b"TBI\x01":
        die("tabix magic missing")
    n_ref, fmt, col_seq, col_beg, col_end, meta, skip, l_nm = struct.unpack_from("<8i", d, 4)
    p = 36
    names = d[p:p + l_nm].split(b"\0")[:n_ref]
    p += l_nm
    if len(names) != n_ref:
        die("tabix name table truncated")
    refs = {}
    for i in range(n_ref):
        (n_bin,) = struct.unpack_from("<i", d, p)
        p += 4
        cmin = cmax = None
        meta_chunks = None
        for _ in range(n_bin):
            b, nc = struct.unpack_from("<Ii", d, p)
            p += 8
            chunks = [struct.unpack_from("<QQ", d, p + 16 * k) for k in range(nc)]
            p += 16 * nc
            if b == META_BIN:
                meta_chunks = chunks
                continue
            for s, e in chunks:
                cmin = s if cmin is None else min(cmin, s)
                cmax = e if cmax is None else max(cmax, e)
        (n_intv,) = struct.unpack_from("<i", d, p)
        p += 4 + 8 * n_intv
        r = {"chunk_min": cmin, "chunk_max": cmax}
        if meta_chunks and len(meta_chunks) == 2:
            r["meta_beg"], r["meta_end"] = meta_chunks[0]
            r["n_mapped"], r["n_unmapped"] = meta_chunks[1]
        refs[names[i].decode("ascii")] = r
    header = {"format": fmt, "col_seq": col_seq, "col_beg": col_beg, "col_end": col_end,
              "meta": meta, "skip": skip, "names": [n.decode("ascii") for n in names]}
    return header, refs


def tbi_blocks(data):
    """Validated chr21/chr22 virtual offsets from regular bins (build path)."""
    hdr, refs = parse_tbi(data)
    if (hdr["format"], hdr["col_seq"], hdr["col_beg"], hdr["col_end"], hdr["meta"], hdr["skip"]) != (0x10000, 1, 2, 3, ord("#"), 0):
        die(f"unexpected tabix configuration {hdr}")
    names = hdr["names"]
    for c in CHROMS:
        if c not in refs:
            die(f"tabix lacks {c}")
    if names.index("chr22") != names.index("chr21") + 1:
        die("chr22 does not directly follow chr21 in the tabix reference order")
    out = {}
    for c in CHROMS:
        r = refs[c]
        if "n_mapped" not in r:
            die(f"tabix {c}: no meta pseudo-bin")
        if (r["chunk_min"], r["chunk_max"]) != (r["meta_beg"], r["meta_end"]):
            die(f"tabix {c}: regular-bin span disagrees with meta pseudo-bin")
        out[c] = (r["chunk_min"], r["chunk_max"], r["n_mapped"])
    if out["chr21"][1] != out["chr22"][0]:
        die("chr21 end virtual offset != chr22 start virtual offset")
    return out


# ----------------------------------------------------------------- BGZF (decoder A)

def iter_bgzf_blocks(buf):
    """Yield (coffset, payload) for each BGZF block; CRC32 and ISIZE checked."""
    p = 0
    n = len(buf)
    while p < n:
        if n - p < 28:
            die(f"truncated BGZF block header at {p}")
        if buf[p] != 31 or buf[p + 1] != 139 or buf[p + 2] != 8 or not (buf[p + 3] & 4):
            die(f"not a BGZF block at {p}")
        (xlen,) = struct.unpack_from("<H", buf, p + 10)
        q = p + 12
        bsize = None
        while q < p + 12 + xlen:
            si1, si2, slen = buf[q], buf[q + 1], struct.unpack_from("<H", buf, q + 2)[0]
            if si1 == 66 and si2 == 67 and slen == 2:
                bsize = struct.unpack_from("<H", buf, q + 4)[0] + 1
            q += 4 + slen
        if bsize is None:
            die(f"BGZF block at {p} lacks BC subfield")
        if p + bsize > n:
            die(f"BGZF block at {p} (size {bsize}) runs past the range end {n}")
        cdata = buf[p + 12 + xlen:p + bsize - 8]
        crc, isize = struct.unpack_from("<II", buf, p + bsize - 8)
        payload = zlib.decompress(cdata, -15)
        if len(payload) != isize or (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
            die(f"BGZF block at {p}: CRC/ISIZE mismatch")
        yield p, payload
        p += bsize


def check_range_structure(buf, range_start, blocks):
    """Range tiles into whole BGZF blocks and holds both chromosome spans."""
    starts = {}
    total = 0
    for coff, payload in iter_bgzf_blocks(buf):
        starts[range_start + coff] = (total, len(payload))
        total += len(payload)
    end_abs = range_start + len(buf)
    beg_v = blocks["chr21"][0]
    end_v = blocks["chr22"][1]
    if beg_v >> 16 != range_start or range_start not in starts:
        die("range does not start at the chr21 start block")
    ec, eu = end_v >> 16, end_v & 0xFFFF
    if eu:
        if ec not in starts or ec != max(starts):
            die("range does not end with the block holding the chr22 end offset")
        if eu > starts[ec][1]:
            die("chr22 end uoffset beyond its block payload")
    elif ec != end_abs:
        die("range end does not meet the chr22 end block boundary")
    mid = blocks["chr21"][1] >> 16
    if mid not in starts and mid != end_abs:
        die("chr21/chr22 boundary block not inside range")
    return total


def clamp_pieces(blocks, spans, end_abs):
    """Stream (chrom, bytes) pieces: block at absolute coffset c covers virtual
    offsets [c<<16, (c<<16)+len); each chromosome is the half-open virtual span
    [vbeg, vend) from the tabix index. Checks every span endpoint lands on a
    real block (or on the range end with uoffset 0)."""
    hit = {}
    for c, payload in blocks:
        lo_v = c << 16
        hi_v = lo_v + len(payload)
        for chrom, (vb, ve) in spans:
            for v in (vb, ve):
                if v >> 16 == c:
                    if (v & 0xFFFF) > len(payload):
                        die(f"virtual offset {c}:{v & 0xFFFF} beyond block payload {len(payload)}")
                    hit[v] = True
            a = max(vb, lo_v)
            b = min(ve, hi_v)
            if a < b:
                yield chrom, payload[a - lo_v:b - lo_v]
    for chrom, (vb, ve) in spans:
        if vb not in hit:
            die(f"{chrom}: start virtual offset not inside range")
        if ve not in hit and ve != end_abs << 16:
            die(f"{chrom}: end virtual offset not inside range")


def line_batches(pieces, batch=1 << 22):
    """Group (chrom, bytes) pieces into (chrom, whole-lines bytes) batches."""
    cur = None
    buf = []
    size = 0
    for chrom, piece in pieces:
        if chrom != cur:
            if buf:
                yield cur, b"".join(buf)
            cur, buf, size = chrom, [], 0
        buf.append(piece)
        size += len(piece)
        if size >= batch:
            joined = b"".join(buf)
            cut = joined.rfind(b"\n") + 1
            if cut:
                yield cur, joined[:cut]
            buf = [joined[cut:]]
            size = len(buf[0])
    if buf:
        yield cur, b"".join(buf)


def decode_a(buf, range_start, blocks):
    """Build decoder: BGZF block walk + per-line split/int with full field validation."""
    spans = [(c, (blocks[c][0], blocks[c][1])) for c in CHROMS]
    walk = ((range_start + coff, payload) for coff, payload in iter_bgzf_blocks(buf))
    out = {c: array.array("I") for c in CHROMS}
    prev = {c: -1 for c in CHROMS}
    for chrom, text in line_batches(clamp_pieces(walk, spans, range_start + len(buf))):
        if not text.endswith(b"\n"):
            die(f"{chrom} block does not end on a line boundary")
        vals = out[chrom]
        clen = CHROM_LEN[chrom]
        cb = chrom.encode()
        p = prev[chrom]
        for line in text[:-1].split(b"\n"):
            f = line.split(b"\t")
            if len(f) != 5 or f[0] != cb:
                die(f"{chrom}: malformed or foreign row {line[:80]!r}")
            s = int(f[1])
            e = int(f[2])
            if not (0 <= s < e <= clen) or int(f[4]) < 1 or not f[3].endswith(b"-1"):
                die(f"{chrom}: invalid row {line[:80]!r}")
            if s < p:
                die(f"{chrom}: start not sorted at {line[:80]!r}")
            p = s
            vals.append(s)
        prev[chrom] = p
    for chrom in CHROMS:
        if len(out[chrom]) != blocks[chrom][2]:
            die(f"{chrom}: decoded {len(out[chrom])} rows, tabix n_mapped {blocks[chrom][2]}")
    return out


# ----------------------------------------------------------------- decoder B (verify)

ROW_RE = re.compile(rb"(chr2[12])\t(\d+)\t(\d+)\t[ACGT]{16}-1\t[1-9]\d*\n")


def gzip_members(buf, window=65536):
    """Standard gzip member walk via zlib(31); yields (coffset, payload)."""
    mv = memoryview(buf)
    p = 0
    n = len(buf)
    while p < n:
        d = zlib.decompressobj(31)
        payload = d.decompress(mv[p:p + window])
        if not d.eof:
            die(f"gzip member at {p} longer than {window} bytes or truncated")
        used = min(window, n - p) - len(d.unused_data)
        yield p, payload
        p += used


def decode_b(buf, range_start, meta):
    """Verify decoder: gzip member walk, spans from the tabix meta pseudo-bin,
    regex row matching that must cover every byte of each span."""
    spans = [(c, (meta[c][0], meta[c][1])) for c in CHROMS]
    walk = ((range_start + coff, payload) for coff, payload in gzip_members(buf))
    out = {c: array.array("I") for c in CHROMS}
    for chrom, text in line_batches(clamp_pieces(walk, spans, range_start + len(buf))):
        vals = out[chrom]
        cb = chrom.encode()
        covered = 0
        for m in ROW_RE.finditer(text):
            if m.start() != covered or m.group(1) != cb:
                die(f"verify {chrom}: unmatched text {text[covered:covered + 80]!r}")
            covered = m.end()
            vals.append(int(m.group(2)))
        if covered != len(text):
            die(f"verify {chrom}: trailing unmatched text {text[covered:covered + 80]!r}")
    for chrom in CHROMS:
        if len(out[chrom]) != meta[chrom][2]:
            die(f"verify {chrom}: {len(out[chrom])} rows != n_mapped {meta[chrom][2]}")
    return out


def meta_offsets(data):
    _, refs = parse_tbi(data)
    return {c: (refs[c]["meta_beg"], refs[c]["meta_end"], refs[c]["n_mapped"]) for c in CHROMS}


# ----------------------------------------------------------------- commands

def strip_html(t):
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", t)
    t = re.sub(r"(?s)<!--.*?-->", "", t)
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"\s+", " ", html.unescape(t))


def cmd_check_pages(a):
    ds = {d["dataset"]: d for d in load_datasets(a.datasets)}
    pages = read_tsv(a.pages, 4)
    seen = set()
    for name, ts, slug, sha in pages:
        if name not in ds:
            die(f"pages.tsv dataset {name} not in datasets.tsv")
        raw = open(os.path.join(a.pages_dir, slug + ".html"), "rb").read().decode("utf-8", "replace")
        text = strip_html(raw)
        if not LICENSE_SENTENCE.search(text):
            die(f"{slug}: CC BY 4.0 sentence missing")
        if "creativecommons.org/licenses/by/4.0" not in raw:
            die(f"{slug}: CC BY 4.0 link missing")
        if CDN.split("//")[1] + ds[name]["cdn_path"] not in raw:
            die(f"{slug}: page does not link {ds[name]['cdn_path']}")
        seen.add(name)
        print(f"license_ok dataset={name} snapshot={ts}")
    if seen != set(ds):
        die(f"datasets without license snapshot: {sorted(set(ds) - seen)}")


def find_ds(path, name):
    for d in load_datasets(path):
        if d["dataset"] == name:
            return d
    die(f"dataset {name} not pinned")


def cmd_check_tbi(a):
    ds = find_ds(a.datasets, a.dataset)
    data = open(a.tbi, "rb").read()
    if len(data) != ds["tbi_size"] or hashlib.md5(data).hexdigest() != ds["tbi_md5"]:
        die(f"{a.dataset}: tbi size/md5 mismatch")
    b = tbi_blocks(data)
    if b["chr21"][0] >> 16 != ds["range_start"]:
        die(f"{a.dataset}: tbi chr21 start block {b['chr21'][0] >> 16} != pinned {ds['range_start']}")
    ec, eu = b["chr22"][1] >> 16, b["chr22"][1] & 0xFFFF
    ok = (ds["range_end"] - ec + 1 in range(28, 65537)) if eu else (ds["range_end"] == ec - 1)
    if not ok:
        die(f"{a.dataset}: pinned range end {ds['range_end']} inconsistent with tbi end {ec}:{eu}")
    print(f"tbi_ok dataset={a.dataset} chr21_n={b['chr21'][2]} chr22_n={b['chr22'][2]} "
          f"range={ds['range_start']}-{ds['range_end']}")


def cmd_check_range(a):
    ds = find_ds(a.datasets, a.dataset)
    buf = open(a.range, "rb").read()
    want = ds["range_end"] - ds["range_start"] + 1
    if len(buf) != want:
        die(f"{a.dataset}: range length {len(buf)} != {want}")
    blocks = tbi_blocks(open(a.tbi, "rb").read())
    total = check_range_structure(buf, ds["range_start"], blocks)
    sha = hashlib.sha256(buf).hexdigest()
    if ds["range_sha256"] and sha != ds["range_sha256"]:
        die(f"{a.dataset}: range sha256 {sha} != pinned {ds['range_sha256']}")
    # first record must be chr21 and the last record before the end offset chr22
    print(f"range_ok dataset={a.dataset} bytes={len(buf)} inflated={total} sha256={sha} "
          f"pinned={'yes' if ds['range_sha256'] else 'no'}")


def paths(root):
    return {
        "dl": os.path.join(root, "downloads", DATASET_ID),
        "samples": os.path.join(root, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(root, "index", DATASET_ID),
        "filtered": os.path.join(root, "filtered", DATASET_ID),
    }


def sample_rel(name, chrom):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{name}__{chrom}.bin"


def stats(vals):
    # vals are sorted (checked by both decoders), so distinct = 1 + nonzero deltas
    zero = sum(1 for i in range(1, len(vals)) if vals[i] == vals[i - 1])
    return {"min": min(vals), "max": max(vals), "distinct": len(vals) - zero,
            "zero_delta_fraction": round(zero / max(1, len(vals) - 1), 6)}


def cmd_build(a):
    if sys.byteorder != "little":
        die("little-endian host required")
    P = paths(a.data_root)
    os.makedirs(P["samples"], exist_ok=True)
    os.makedirs(P["index"], exist_ok=True)
    os.makedirs(P["filtered"], exist_ok=True)
    rows = []
    for ds in load_datasets(a.datasets):
        tbi = open(os.path.join(P["dl"], "tbi", tbi_name(ds)), "rb").read()
        if hashlib.md5(tbi).hexdigest() != ds["tbi_md5"]:
            die(f"{ds['dataset']}: tbi md5 mismatch")
        blocks = tbi_blocks(tbi)
        buf = open(os.path.join(P["dl"], "ranges", range_name(ds)), "rb").read()
        if len(buf) != ds["range_end"] - ds["range_start"] + 1:
            die(f"{ds['dataset']}: range length mismatch")
        if ds["range_sha256"] and hashlib.sha256(buf).hexdigest() != ds["range_sha256"]:
            die(f"{ds['dataset']}: range sha256 mismatch")
        out = decode_a(buf, ds["range_start"], blocks)
        del buf
        for chrom in CHROMS:
            vals = out[chrom]
            raw = vals.tobytes()
            rel = sample_rel(ds["dataset"], chrom)
            tmp = os.path.join(a.data_root, rel) + ".tmp"
            with open(tmp, "wb") as fh:
                fh.write(raw)
            os.replace(tmp, os.path.join(a.data_root, rel))
            st = stats(vals)
            row = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(raw), "value_count": len(vals),
                "tenx_dataset": ds["dataset"], "pipeline": ds["pipeline"], "chromosome": chrom,
                "chromosome_length_bp": CHROM_LEN[chrom], "source_url": CDN + ds["cdn_path"],
                "sha256": hashlib.sha256(raw).hexdigest(), **st,
            }
            rows.append(row)
            print(f"sample {ds['dataset']} {chrom} values={len(vals)} min={st['min']} max={st['max']} "
                  f"distinct={st['distinct']} zero_delta={st['zero_delta_fraction']}")
    idx = os.path.join(P["index"], "samples.jsonl")
    with open(idx + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx + ".tmp", idx)
    summary = {"samples": len(rows), "values": sum(r["value_count"] for r in rows),
               "bytes": sum(r["sample_size_bytes"] for r in rows)}
    with open(os.path.join(P["filtered"], "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(f"build_summary {json.dumps(summary)}")


def manifest_series(recipe_dir):
    import tomllib
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        m = tomllib.load(fh)
    return [s for s in m["series"] if s["id"] == SERIES_ID][0]


def cmd_verify(a):
    P = paths(a.data_root)
    dsl = load_datasets(a.datasets)
    idx = [json.loads(l) for l in open(os.path.join(P["index"], "samples.jsonl"), encoding="utf-8") if l.strip()]
    by_key = {(r["tenx_dataset"], r["chromosome"]): r for r in idx}
    if len(by_key) != len(idx) or len(idx) != 2 * len(dsl):
        die(f"index has {len(idx)} rows, expected {2 * len(dsl)} unique dataset/chromosome rows")
    total_bytes = 0
    for ds in dsl:
        tbi = open(os.path.join(P["dl"], "tbi", tbi_name(ds)), "rb").read()
        meta = meta_offsets(tbi)
        buf = open(os.path.join(P["dl"], "ranges", range_name(ds)), "rb").read()
        if ds["range_sha256"] and hashlib.sha256(buf).hexdigest() != ds["range_sha256"]:
            die(f"verify {ds['dataset']}: range sha256 mismatch")
        out = decode_b(buf, ds["range_start"], meta)
        del buf
        for chrom in CHROMS:
            r = by_key.get((ds["dataset"], chrom))
            if r is None:
                die(f"verify: no index row for {ds['dataset']} {chrom}")
            vals = out[chrom]
            raw = vals.tobytes()
            path = os.path.join(a.data_root, r["sample_path"])
            got = open(path, "rb").read()
            if got != raw:
                die(f"verify {ds['dataset']} {chrom}: sample bytes differ from independent decode")
            expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                      "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                      "sample_size_bytes": len(raw), "value_count": len(vals),
                      "sample_path": sample_rel(ds["dataset"], chrom),
                      "sha256": hashlib.sha256(raw).hexdigest(), **stats(vals)}
            for k, v in expect.items():
                if r.get(k) != v:
                    die(f"verify {ds['dataset']} {chrom}: index {k}={r.get(k)!r} expected {v!r}")
            # invariants: sorted, in chromosome bounds, not degenerate
            if any(vals[i] < vals[i - 1] for i in range(1, len(vals))):
                die(f"verify {ds['dataset']} {chrom}: values decrease")
            if vals[-1] >= CHROM_LEN[chrom]:
                die(f"verify {ds['dataset']} {chrom}: value beyond chromosome length")
            st = expect
            if len(vals) < 100000 or st["distinct"] < 50000:
                die(f"verify {ds['dataset']} {chrom}: degenerate sample ({len(vals)} values, {st['distinct']} distinct)")
            if st["zero_delta_fraction"] >= 0.8:
                die(f"verify {ds['dataset']} {chrom}: repeated-start fraction {st['zero_delta_fraction']} >= 0.8")
            if st["max"] - st["min"] < 0.5 * CHROM_LEN[chrom]:
                die(f"verify {ds['dataset']} {chrom}: span covers under half the chromosome")
            total_bytes += len(raw)
            print(f"verified {ds['dataset']} {chrom} values={len(vals)}")
    s = manifest_series(a.recipe_dir)
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != total_bytes:
        die(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(idx)}/{total_bytes}")
    print(f"verify_ok samples={len(idx)} bytes={total_bytes}")


# ----------------------------------------------------------------- selftest

def bgzf_block(payload):
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    cdata = c.compress(payload) + c.flush()
    bsize = 12 + 6 + len(cdata) + 8
    hdr = struct.pack("<BBBBIBBH", 31, 139, 8, 4, 0, 0, 255, 6) + struct.pack("<BBHH", 66, 67, 2, bsize - 1)
    return hdr + cdata + struct.pack("<II", zlib.crc32(payload) & 0xFFFFFFFF, len(payload))


def make_tbi(names, spans):
    """spans[name] = (vbeg, vend, n). One regular bin + meta pseudo-bin per ref."""
    nm = b"".join(n.encode() + b"\0" for n in names)
    out = b"TBI\x01" + struct.pack("<8i", len(names), 0x10000, 1, 2, 3, 35, 0, len(nm)) + nm
    for n in names:
        b, e, cnt = spans[n]
        out += struct.pack("<i", 2)
        out += struct.pack("<Ii", 4681, 1) + struct.pack("<QQ", b, e)
        out += struct.pack("<Ii", META_BIN, 2) + struct.pack("<QQ", b, e) + struct.pack("<QQ", cnt, 0)
        out += struct.pack("<i", 0)
    return gzip.compress(out)


def synth(block_text, end_on_boundary):
    import random
    rng = random.Random(7)
    rows = {}
    lines = [b"# id=synthetic\n", b"# primary_contig=chr21\n"]
    for chrom, n in (("chr1", 40), ("chr21", 500), ("chr22", 700), ("chr3", 30)):
        pos = 5000000
        rows[chrom] = []
        for _ in range(n):
            pos += rng.choice([0, 0, 1, 7, 150, 9000])
            bc = "".join(rng.choice("ACGT") for _ in range(16))
            rows[chrom].append(pos)
            lines.append(f"{chrom}\t{pos}\t{pos + rng.randint(20, 600)}\t{bc}-1\t{rng.randint(1, 9)}\n".encode())
    # pack into blocks of ~block_text bytes, splitting lines arbitrarily
    data = b"".join(lines)
    chr22_end = data.index(b"chr3\t")
    blocks = []
    p = 0
    while p < len(data):
        q = min(len(data), p + block_text)
        if end_on_boundary and p < chr22_end < q:
            q = chr22_end
        blocks.append(data[p:q])
        p = q
    # virtual offsets
    file = b""
    starts = []
    for blk in blocks:
        starts.append((len(file), sum(len(x) for x in blocks[:len(starts)])))
        file += bgzf_block(blk)
    file += bgzf_block(b"")

    def voff(upos):
        for (coff, ustart), blk in zip(starts, blocks):
            if ustart <= upos < ustart + len(blk):
                return coff << 16 | (upos - ustart)
        raise AssertionError

    def vend(upos):  # one-past-last: htslib reports next block start at a boundary
        for (coff, ustart), blk in zip(starts, blocks):
            if ustart < upos <= ustart + len(blk):
                if upos == ustart + len(blk):
                    nxt = [c for c, u in starts if u == upos]
                    return (nxt[0] if nxt else len(file) - 28) << 16
                return coff << 16 | (upos - ustart)
        raise AssertionError

    b21 = data.index(b"chr21\t")
    b22 = data.index(b"chr22\t")
    spans = {"chr1": (voff(data.index(b"chr1\t")), voff(b21), 40),
             "chr21": (voff(b21), voff(b22), 500),
             "chr22": (voff(b22), vend(chr22_end), 700),
             "chr3": (voff(chr22_end), vend(len(data)), 30)}
    tbi = make_tbi(["chr1", "chr21", "chr22", "chr3"], spans)
    rs = spans["chr21"][0] >> 16
    ec, eu = spans["chr22"][1] >> 16, spans["chr22"][1] & 0xFFFF
    if eu:
        (bs,) = struct.unpack_from("<H", file, ec + 16)
        re_incl = ec + bs
    else:
        re_incl = ec - 1
    return file[rs:re_incl + 1], rs, tbi, rows


def cmd_selftest(_a):
    for block_text, boundary in ((97, False), (311, True), (5000, False), (64, True)):
        rng_bytes, rs, tbi, rows = synth(block_text, boundary)
        blocks = tbi_blocks(tbi)
        check_range_structure(rng_bytes, rs, blocks)
        A = decode_a(rng_bytes, rs, blocks)
        B = decode_b(rng_bytes, rs, meta_offsets(tbi))
        for c in CHROMS:
            assert list(A[c]) == rows[c], (block_text, c)
            assert A[c].tobytes() == B[c].tobytes(), (block_text, c)
            assert A[c].tobytes()[:4] == struct.pack("<I", rows[c][0])
    # corruption must be caught
    rng_bytes, rs, tbi, _ = synth(311, False)
    bad = bytearray(rng_bytes)
    bad[40] ^= 0x55
    try:
        list(iter_bgzf_blocks(bytes(bad)))
    except SystemExit:
        pass
    except zlib.error:
        pass
    else:
        die("selftest: corrupted block not detected")
    print("selftest_ok")


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("selftest")
    p = sp.add_parser("check-pages")
    p.add_argument("--datasets", required=True)
    p.add_argument("--pages", required=True)
    p.add_argument("--pages-dir", required=True)
    p = sp.add_parser("check-tbi")
    p.add_argument("--datasets", required=True)
    p.add_argument("--dataset", required=True)
    p.add_argument("--tbi", required=True)
    p = sp.add_parser("check-range")
    p.add_argument("--datasets", required=True)
    p.add_argument("--dataset", required=True)
    p.add_argument("--tbi", required=True)
    p.add_argument("--range", required=True)
    for name in ("build", "verify"):
        p = sp.add_parser(name)
        p.add_argument("--datasets", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    {"selftest": cmd_selftest, "check-pages": cmd_check_pages, "check-tbi": cmd_check_tbi,
     "check-range": cmd_check_range, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
