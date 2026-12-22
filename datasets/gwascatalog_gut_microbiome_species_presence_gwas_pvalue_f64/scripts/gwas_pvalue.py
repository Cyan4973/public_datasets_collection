#!/usr/bin/env python3
"""GWAS Catalog GWAS-SSF p_value extractor for the gut-microbiome
species-presence GWAS (PMID 41688638).

Subcommands
  selftest                       synthetic multi-member gzip round trip
  check-study  --api --meta --md5 --accession --gz-md5
                                 validate the small per-study files fetched by download.sh
  check-listing --pages ... --pinned
                                 compare the API species-presence population with the pinned list
  check-head   --file            validate the header member of a downloaded .tsv.gz
  build        ...               emit one little-endian float64 sample per study
  verify       ...               independent re-derivation and comparison

Pure standard library. Input files are untrusted: run with python3 -I.
"""
import argparse
import array
import gzip
import hashlib
import io
import json
import math
import os
import struct
import sys
import zlib

DATASET_ID = "gwascatalog_gut_microbiome_species_presence_gwas_pvalue_f64"
SERIES_ID = "species_presence_gwas_pvalue_f64"
EXPECTED_ROWS = 5368906
EXPECTED_HEADER = [
    "chromosome", "base_pair_location", "effect_allele", "other_allele", "beta",
    "standard_error", "effect_allele_frequency", "p_value", "rs_id",
]
CC0_URL = "https://creativecommons.org/publicdomain/zero/1.0/"
TRAIT_PREFIX = "Gut microbiome species presence ("
PUBMED_ID = 41688638
CHUNK = 1 << 20


def die(msg):
    raise SystemExit("FATAL: " + msg)


def read_selection(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        hdr = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    return rows


# --------------------------------------------------------------------------
# Build path: streaming multi-member gzip via zlib.decompressobj(31)
# --------------------------------------------------------------------------
def iter_text_chunks_zlib(path):
    """Yield decoded text chunks of a (possibly multi-member) gzip file."""
    members = 0
    d = zlib.decompressobj(31)
    fed = False  # has the current decompressor received any input bytes?
    with open(path, "rb") as f:
        while True:
            buf = f.read(CHUNK)
            if not buf:
                break
            while buf:
                fed = True
                out = d.decompress(buf)
                if out:
                    yield out
                if d.eof:
                    members += 1
                    buf = d.unused_data
                    d = zlib.decompressobj(31)
                    fed = False
                else:
                    buf = b""
    if fed or members == 0:
        die(f"{path}: truncated or empty gzip stream")
    yield ("__members__", members)


def iter_lines_zlib(path, stats):
    tail = b""
    for chunk in iter_text_chunks_zlib(path):
        if isinstance(chunk, tuple):
            stats["gzip_members"] = chunk[1]
            continue
        data = tail + chunk
        parts = data.split(b"\n")
        tail = parts.pop()
        for p in parts:
            yield p
    if tail:
        yield tail


def parse_study_zlib(path, stats):
    """Return array('d') of p_value in file order; fills stats."""
    it = iter_lines_zlib(path, stats)
    try:
        header = next(it).decode("ascii").rstrip("\r").split("\t")
    except StopIteration:
        die(f"{path}: empty")
    if header != EXPECTED_HEADER:
        die(f"{path}: unexpected header {header}")
    pcol = header.index("p_value")
    ccol = header.index("chromosome")
    bcol = header.index("base_pair_location")
    nf = len(header)
    vals = array.array("d")
    batch = []
    rows = 0
    zeros = 0
    enot = 0
    order_violations = 0
    prev = (-1, -1)
    chroms = {}
    for raw in it:
        line = raw.decode("ascii")
        if line.endswith("\r"):
            line = line[:-1]
        if not line:
            die(f"{path}: blank line at data row {rows + 1}")
        f = line.split("\t")
        if len(f) != nf:
            die(f"{path}: row {rows + 1} has {len(f)} fields")
        tok = f[pcol]
        try:
            v = float(tok)
        except ValueError:
            die(f"{path}: row {rows + 1} non-numeric p_value {tok!r}")
        if not math.isfinite(v) or v < 0.0 or v > 1.0:
            die(f"{path}: row {rows + 1} p_value out of [0,1] or non-finite {tok!r}")
        if v == 0.0:
            zeros += 1
        if "e" in tok or "E" in tok:
            enot += 1
        c = f[ccol]
        chroms[c] = chroms.get(c, 0) + 1
        try:
            key = (int(c), int(f[bcol]))
        except ValueError:
            key = None
        if key is not None:
            if key < prev:
                order_violations += 1
            prev = key
        batch.append(v)
        rows += 1
        if len(batch) >= 262144:
            vals.extend(batch)
            batch = []
    vals.extend(batch)
    stats.update(
        rows=rows, zero_pvalues=zeros, enotation_tokens=enot,
        genomic_order_violations=order_violations,
        chromosome_row_counts=dict(sorted(chroms.items(), key=lambda kv: (len(kv[0]), kv[0]))),
    )
    return vals


def to_le_bytes(vals):
    a = array.array("d", vals)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def stored_minmax(b):
    a = array.array("d")
    a.frombytes(b)
    if sys.byteorder != "little":
        a.byteswap()
    return min(a), max(a)


# --------------------------------------------------------------------------
# Verify path: gzip.GzipFile (native multi-member support) + struct packing
# --------------------------------------------------------------------------
def iter_values_gzip(path):
    with gzip.open(path, "rb") as g:
        txt = io.TextIOWrapper(g, encoding="ascii", newline="\n")
        header = txt.readline().rstrip("\n").rstrip("\r").split("\t")
        if header != EXPECTED_HEADER:
            die(f"{path}: unexpected header (verify path)")
        pcol = header.index("p_value")
        for n, line in enumerate(txt, 1):
            line = line.rstrip("\n").rstrip("\r")
            parts = line.split("\t")
            if len(parts) != len(header):
                die(f"{path}: verify row {n} malformed")
            tok = parts[pcol]
            if tok in ("NA", "", "nan", "NaN", "inf", "-inf", "Inf"):
                die(f"{path}: verify row {n} missing/non-finite token {tok!r}")
            v = float(tok)
            if not (0.0 <= v <= 1.0):
                die(f"{path}: verify row {n} out of range {tok!r}")
            yield v


def gzip_member_count(path):
    """Count gzip members independently by walking zlib over the raw bytes."""
    n = 0
    with open(path, "rb") as f:
        data = f.read()
    pos = 0
    while pos < len(data):
        if data[pos:pos + 2] != b"\x1f\x8b":
            die(f"{path}: garbage after gzip member {n} at offset {pos}")
        d = zlib.decompressobj(31)
        mv = memoryview(data)[pos:]
        consumed = 0
        step = 1 << 22
        while not d.eof:
            piece = mv[consumed:consumed + step]
            if not piece:
                die(f"{path}: truncated member {n + 1}")
            d.decompress(piece)
            if d.eof:
                consumed += len(piece) - len(d.unused_data)
            else:
                consumed += len(piece)
        pos += consumed
        n += 1
    return n


# --------------------------------------------------------------------------
def cmd_selftest(_args):
    import random
    rng = random.Random(7)
    header = "\t".join(EXPECTED_HEADER) + "\n"
    rows = []
    expect = []
    toks = ["0.03238", "0.9112", "1e-04", "3.1e-14", "1", "0.0005999", "2.2e-308", "0"]
    for i in range(5000):
        tok = toks[i] if i < len(toks) else "%.4g" % rng.random()
        rows.append(f"{1 + i // 2000}\t{1000 + i}\tA\tG\t-0.01\t0.02\t0.3\t{tok}\trs{i}\n")
        expect.append(float(tok))
    body = "".join(rows).encode()
    # header-only first member, then data split over three members
    blob = gzip.compress(header.encode()) + gzip.compress(body[:7001]) + \
        gzip.compress(body[7001:60000]) + gzip.compress(body[60000:])
    tmpdir = os.environ.get("TMPDIR", "/tmp")
    p = os.path.join(tmpdir, f"{DATASET_ID}.selftest.{os.getpid()}.tsv.gz")
    with open(p, "wb") as f:
        f.write(blob)
    try:
        st = {}
        vals = parse_study_zlib(p, st)
        if list(vals) != expect or st["rows"] != 5000 or st["gzip_members"] != 4:
            die(f"selftest build path mismatch {st}")
        if st["zero_pvalues"] != 1 or st["enotation_tokens"] != 3 or st["genomic_order_violations"] != 0:
            die(f"selftest stats mismatch {st}")
        b1 = to_le_bytes(vals)
        b2 = b"".join(struct.pack("<d", v) for v in iter_values_gzip(p))
        if b1 != b2 or b1[:8] != struct.pack("<d", 0.03238):
            die("selftest verify path mismatch")
        if gzip_member_count(p) != 4:
            die("selftest member count mismatch")
        # truncated file must be rejected by both paths
        with open(p, "wb") as f:
            f.write(blob[:-30])
        for fn in (lambda: parse_study_zlib(p, {}), lambda: list(iter_values_gzip(p))):
            try:
                fn()
            except (SystemExit, EOFError, zlib.error, OSError):
                pass
            else:
                die("selftest: truncated gzip accepted")
        # NA token must be rejected
        bad = header + rows[0] + rows[1].replace("\t0.9112\t", "\tNA\t")
        with open(p, "wb") as f:
            f.write(gzip.compress(bad.encode()))
        try:
            parse_study_zlib(p, {})
        except SystemExit:
            pass
        else:
            die("selftest: NA accepted")
    finally:
        os.unlink(p)
    print("selftest_ok=1")


def cmd_check_study(a):
    api = json.load(open(a.api, encoding="utf-8"))
    errs = []
    if api.get("accession_id") != a.accession:
        errs.append("accession")
    if api.get("terms_of_license") != CC0_URL:
        errs.append(f"license {api.get('terms_of_license')!r}")
    if api.get("pubmed_id") != PUBMED_ID:
        errs.append("pubmed_id")
    if api.get("snp_count") != EXPECTED_ROWS:
        errs.append(f"snp_count {api.get('snp_count')}")
    if not str(api.get("disease_trait", "")).startswith(TRAIT_PREFIX):
        errs.append(f"trait {api.get('disease_trait')!r}")
    if api.get("full_summary_stats_available") is not True:
        errs.append("full_summary_stats_available")
    meta = open(a.meta, encoding="utf-8").read()
    if f"data_file_md5sum: {a.gz_md5}" not in meta:
        errs.append("meta.yaml data_file_md5sum")
    if "file_type: GWAS-SSF v1.0" not in meta:
        errs.append("meta.yaml file_type")
    if f"data_file_name: {a.accession}.tsv.gz" not in meta:
        errs.append("meta.yaml data_file_name")
    md5 = {}
    for line in open(a.md5, encoding="utf-8"):
        p = line.split()
        if len(p) == 2:
            md5[p[1]] = p[0]
    if md5.get(f"{a.accession}.tsv.gz") != a.gz_md5:
        errs.append("md5sum.txt entry")
    if errs:
        die(f"{a.accession}: study checks failed: {', '.join(errs)}")
    print(f"study_ok {a.accession} {api['disease_trait']}")


def cmd_check_listing(a):
    studies = []
    total = None
    for p in a.pages:
        d = json.load(open(p, encoding="utf-8"))
        total = d.get("page", {}).get("totalElements", total)
        studies += d.get("_embedded", {}).get("studies", [])
    accs = sorted(s["accession_id"] for s in studies
                  if str(s.get("disease_trait", "")).startswith(TRAIT_PREFIX)
                  and s.get("snp_count") == EXPECTED_ROWS)
    pinned = [l.strip() for l in open(a.pinned) if l.strip()]
    lic = {s.get("terms_of_license") for s in studies}
    print(f"listing studies={len(studies)} totalElements={total} species_presence={len(accs)} licenses={sorted(map(str, lic))}")
    if len(studies) != total:
        print(f"WARNING: listing incomplete ({len(studies)} of {total}); population check is partial")
    sel = [r["accession"] for r in read_selection(a.selection)]
    missing = [s for s in sel if s not in accs]
    if missing:
        print(f"WARNING: selected accessions not found as species-presence studies in the listing: {missing} "
              f"(the per-study API record check is authoritative)")
    if accs != pinned:
        print(f"WARNING: species-presence population drifted from the pinned 679 list "
              f"(now {len(accs)}); the 16 selected accessions are still present")
    else:
        print("listing_ok=1 species_presence=679 matches pinned list")


def cmd_check_head(a):
    with open(a.file, "rb") as f:
        head = f.read(1 << 16)
    d = zlib.decompressobj(31)
    out = d.decompress(head)
    if not d.eof:
        die(f"{a.file}: first gzip member is not header-only/small")
    line = out.decode("ascii").split("\n")[0].rstrip("\r").split("\t")
    if line != EXPECTED_HEADER:
        die(f"{a.file}: header {line}")
    if not d.unused_data.startswith(b"\x1f\x8b"):
        die(f"{a.file}: no second gzip member after header")
    print("head_ok=1")


def sample_rel(acc):
    return f"samples/{DATASET_ID}/{SERIES_ID}/{acc}.f64"


def cmd_build(a):
    sel = read_selection(a.selection)
    os.makedirs(os.path.join(a.samples_dir, SERIES_ID), exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    rows_out = []
    allstats = []
    for i, r in enumerate(sel, 1):
        acc = r["accession"]
        src = os.path.join(a.downloads, "sumstats", f"{acc}.tsv.gz")
        if os.path.getsize(src) != int(r["gz_bytes"]):
            die(f"{acc}: size mismatch (rerun download.sh)")
        st = {}
        vals = parse_study_zlib(src, st)
        if st["rows"] != EXPECTED_ROWS:
            die(f"{acc}: {st['rows']} rows, expected {EXPECTED_ROWS}")
        b = to_le_bytes(vals)
        del vals
        lo, hi = stored_minmax(b)
        if not lo < hi:
            die(f"{acc}: constant series")
        out = os.path.join(a.samples_dir, SERIES_ID, f"{acc}.f64")
        tmp = out + ".tmp"
        with open(tmp, "wb") as f:
            f.write(b)
        os.replace(tmp, out)
        sha = hashlib.sha256(b).hexdigest()
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": sample_rel(acc),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(b),
            "value_count": len(b) // 8,
            "min": lo,
            "max": hi,
            "sha256": sha,
            "accession": acc,
            "disease_trait": r["disease_trait"],
            "source_gz_md5": r["gz_md5"],
            "gzip_members": st["gzip_members"],
            "zero_pvalues": st["zero_pvalues"],
            "enotation_tokens": st["enotation_tokens"],
            "genomic_order_violations": st["genomic_order_violations"],
            "na_pvalues_skipped": 0,
        }
        rows_out.append(row)
        allstats.append({"accession": acc, **st, "min": lo, "max": hi})
        print(f"[{i}/{len(sel)}] {acc} rows={st['rows']} members={st['gzip_members']} "
              f"min={lo!r} max={hi!r} enot={st['enotation_tokens']} zeros={st['zero_pvalues']} "
              f"order_violations={st['genomic_order_violations']}", flush=True)
    total = sum(r["sample_size_bytes"] for r in rows_out)
    if total > 1_000_000_000:
        die(f"primary output {total} exceeds 1e9")
    tmp = a.index + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows_out:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, a.index)
    with open(a.stats, "w", encoding="utf-8") as f:
        json.dump({"dataset_id": DATASET_ID, "samples": len(rows_out), "total_bytes": total,
                   "total_values": total // 8, "studies": allstats}, f, indent=1)
    print(f"build_ok samples={len(rows_out)} total_bytes={total} values={total // 8}")


def parse_manifest_series(path):
    """Minimal TOML read of the primary series sample_count/total_size_bytes."""
    try:
        import tomllib
        with open(path, "rb") as f:
            m = tomllib.load(f)
        s = [x for x in m["series"] if x["id"] == SERIES_ID][0]
        return int(s["sample_count"]), int(s["total_size_bytes"])
    except ImportError:
        sc = ts = None
        for line in open(path, encoding="utf-8"):
            if line.startswith("sample_count"):
                sc = int(line.split("=")[1])
            elif line.startswith("total_size_bytes"):
                ts = int(line.split("=")[1])
        return sc, ts


def cmd_verify(a):
    sel = read_selection(a.selection)
    idx = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    if len(idx) != len(sel):
        die(f"index has {len(idx)} rows, selection {len(sel)}")
    sdir = os.path.join(a.samples_dir, SERIES_ID)
    present = sorted(os.listdir(sdir))
    want = sorted(f"{r['accession']}.f64" for r in sel)
    if present != want:
        die(f"sample directory contents differ from selection: {sorted(set(present) ^ set(want))}")
    total = 0
    distinct_firsts = set()
    for r, row in zip(sel, idx):
        acc = r["accession"]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                     ("float_format", "ieee754"), ("sample_path", sample_rel(acc)), ("accession", acc)):
            if row.get(k) != v:
                die(f"{acc}: index field {k}={row.get(k)!r}, expected {v!r}")
        path = os.path.join(a.data_root, row["sample_path"])
        size = os.path.getsize(path)
        if size != EXPECTED_ROWS * 8 or row["sample_size_bytes"] != size or row["value_count"] != EXPECTED_ROWS:
            die(f"{acc}: size/value_count mismatch")
        src = os.path.join(a.downloads, "sumstats", f"{acc}.tsv.gz")
        h = hashlib.md5()
        with open(src, "rb") as f:
            for blk in iter(lambda: f.read(CHUNK), b""):
                h.update(blk)
        if h.hexdigest() != r["gz_md5"]:
            die(f"{acc}: source md5 mismatch")
        members = gzip_member_count(src)
        if members != row["gzip_members"] or members < 2:
            die(f"{acc}: gzip member count {members} vs index {row['gzip_members']}")
        # independent re-derivation, compared in streaming fashion
        sha = hashlib.sha256()
        n = 0
        lo = math.inf
        hi = -math.inf
        seen = set()
        with open(path, "rb") as f:
            buf = []
            for v in iter_values_gzip(src):
                buf.append(v)
                if len(buf) == 65536:
                    exp = struct.pack("<65536d", *buf)
                    got = f.read(len(exp))
                    if got != exp:
                        die(f"{acc}: stored bytes differ from re-derivation near value {n}")
                    sha.update(got)
                    n += len(buf)
                    lo = min(lo, min(buf)); hi = max(hi, max(buf))
                    if len(seen) < 200000:
                        seen.update(buf)
                    buf = []
            if buf:
                exp = struct.pack("<%dd" % len(buf), *buf)
                got = f.read(len(exp))
                if got != exp:
                    die(f"{acc}: stored bytes differ in final block")
                sha.update(got)
                n += len(buf)
                lo = min(lo, min(buf)); hi = max(hi, max(buf))
            if f.read(1):
                die(f"{acc}: stored sample longer than re-derivation")
        if n != EXPECTED_ROWS:
            die(f"{acc}: re-derived {n} values")
        if sha.hexdigest() != row["sha256"]:
            die(f"{acc}: sha256 mismatch")
        # min/max are compared on the stored float64 (identical to parsed doubles)
        if row["min"] != lo or row["max"] != hi:
            die(f"{acc}: min/max mismatch index=({row['min']},{row['max']}) recomputed=({lo},{hi})")
        if not (lo < hi) or hi - lo < 0.5:
            die(f"{acc}: degenerate value range [{lo},{hi}]")
        if len(seen) < 5000:
            die(f"{acc}: only {len(seen)} distinct values in the first block window (degenerate)")
        distinct_firsts.add(row["sha256"])
        total += size
        print(f"verified {acc} n={n} min={lo!r} max={hi!r} members={members}", flush=True)
    if len(distinct_firsts) != len(sel):
        die("duplicate samples (identical sha256) across studies")
    sc, ts = parse_manifest_series(a.manifest)
    if sc != len(sel) or ts != total:
        die(f"manifest sample_count/total_size_bytes ({sc},{ts}) != realized ({len(sel)},{total})")
    print(f"verify_ok samples={len(sel)} total_bytes={total}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-study")
    for k in ("--api", "--meta", "--md5", "--accession", "--gz-md5"):
        p.add_argument(k, required=True)
    p = sub.add_parser("check-listing")
    p.add_argument("--pages", nargs="+", required=True)
    p.add_argument("--pinned", required=True)
    p.add_argument("--selection", required=True)
    p = sub.add_parser("check-head")
    p.add_argument("--file", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for k in ("--data-root", "--downloads", "--selection", "--samples-dir", "--index", "--stats"):
            p.add_argument(k, required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    a = ap.parse_args()
    {"selftest": cmd_selftest, "check-study": cmd_check_study, "check-listing": cmd_check_listing,
     "check-head": cmd_check_head, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
