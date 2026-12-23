#!/usr/bin/env python3
"""GSE121141 Bismark coverage (.bismark.cov.gz) bounded-prefix tool.

Pure standard library. Subcommands:
  assemble-pins  build files.tsv from filelist.txt, the series matrix and a
                 heads.tsv probe (used by discover.sh)
  check-prefix   semantic validation of one downloaded 4 MiB gzip prefix
  build          emit one little-endian float64 sample per GSM prefix
  verify         independent re-derivation, byte compare, stats and totals
  selftest       synthetic round trip of both decode paths

Bismark coverage line: chrom \t start \t end \t methylation_percent \t
count_methylated \t count_unmethylated (start == end, 1-based). Column 4 is
Bismark's Perl-printed double ($m/($m+$u))*100, i.e. '%.15g' text. Only
column 4 is emitted, parsed with float(); the counts are used for validation
only (exact text identity with '%.15g' % (m/(m+u)*100)).
"""
import argparse
import collections
import csv
import gzip
import hashlib
import io
import json
import os
import re
import struct
import sys
import zlib

DATASET_ID = "ncbi_geo_gse121141_rrbs_bismark_cpg_methylation_percent_f64"
SERIES_ID = "rrbs_cpg_methylation_percent_f64"
PREFIX_BYTES = 4194304
HEAD_BYTES = 65536
NAME_SUFFIX = ".fq.gz_bismark_bt2_pe.bismark.cov.gz"
CHROM_RE = re.compile(rb"^chr[0-9A-Za-z_.]+$")
MIN_LINES = 100000
MIN_DISTINCT = 100
MAX_TOP_SHARE = 0.80
FILES_COLS = ["gsm", "title", "tissue", "age_months", "name", "size_bytes",
              "last_modified", "head64k_sha256", "prefix_sha256"]


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    raise SystemExit(1)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def read_files_tsv(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = None
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            if line.startswith("#"):
                header = line[1:].split("\t")
                continue
            parts = line.split("\t")
            if header is None or header != FILES_COLS:
                die("files.tsv header mismatch: %r" % header)
            if len(parts) == len(FILES_COLS) - 1:
                parts.append("")
            if len(parts) != len(FILES_COLS):
                die("files.tsv row has %d fields: %r" % (len(parts), line))
            rows.append(dict(zip(FILES_COLS, parts)))
    return rows


def gsm_url(gsm, name):
    return "https://ftp.ncbi.nlm.nih.gov/geo/samples/%snnn/%s/suppl/%s" % (gsm[:7], gsm, name)


# --------------------------------------------------------------------------
# Build decode path: zlib.decompressobj(31), cut at last newline, bytes split.
# --------------------------------------------------------------------------
def inflate_prefix_zlib(raw):
    if raw[:3] != b"\x1f\x8b\x08":
        raise ValueError("not a gzip/deflate stream (magic %r)" % raw[:3])
    d = zlib.decompressobj(31)
    text = d.decompress(raw)  # raises zlib.error on corrupt data mid-stream
    if d.eof:
        raise ValueError("gzip stream ended inside the prefix (file shorter than prefix?)")
    if d.unused_data:
        raise ValueError("unexpected trailing data after gzip member")
    cut = text.rfind(b"\n")
    if cut < 0:
        raise ValueError("no complete line in prefix")
    return text[: cut + 1], len(text) - cut - 1


def parse_lines_build(body):
    """Return (values list[float], stats dict). Fatal on any malformed line."""
    vals = []
    chrom_runs = []  # [chrom, count]
    prev = None
    nbad_text = 0
    for ln, line in enumerate(body.split(b"\n")[:-1], 1):
        f = line.split(b"\t")
        if len(f) != 6:
            raise ValueError("line %d: %d fields" % (ln, len(f)))
        chrom, s, e, pct, m, u = f
        if not CHROM_RE.match(chrom):
            raise ValueError("line %d: bad chrom %r" % (ln, chrom))
        if s != e or not s.isdigit() or int(s) < 1:
            raise ValueError("line %d: bad start/end %r %r" % (ln, s, e))
        if not (m.isdigit() and u.isdigit()):
            raise ValueError("line %d: bad counts %r %r" % (ln, m, u))
        mi, ui = int(m), int(u)
        if mi + ui < 1:
            raise ValueError("line %d: zero coverage" % ln)
        if ("%.15g" % (mi / (mi + ui) * 100)).encode() != pct:
            nbad_text += 1
            raise ValueError("line %d: percent text %r != %%.15g of %d/%d" % (ln, pct, mi, mi + ui))
        v = float(pct)
        if not (0.0 <= v <= 100.0):
            raise ValueError("line %d: percent out of range %r" % (ln, pct))
        if chrom != prev:
            chrom_runs.append([chrom.decode("ascii"), 0])
            prev = chrom
        chrom_runs[-1][1] += 1
        vals.append(v)
    seen = set()
    for c, _ in chrom_runs:
        if c in seen:
            raise ValueError("chromosome %s appears in two separate runs" % c)
        seen.add(c)
    return vals, {"chrom_runs": chrom_runs}


def value_stats(vals):
    n = len(vals)
    cnt = collections.Counter(vals)
    top_v, top_c = cnt.most_common(1)[0]
    f32_exact = sum(1 for v in vals if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    return {
        "value_count": n,
        "min": min(vals),
        "max": max(vals),
        "distinct_values": len(cnt),
        "top_value": top_v,
        "top_value_share": round(top_c / n, 6),
        "zero_share": round(cnt.get(0.0, 0) / n, 6),
        "hundred_share": round(cnt.get(100.0, 0) / n, 6),
        "integer_share": round(sum(c for v, c in cnt.items() if v == int(v)) / n, 6),
        "float32_exact_share": round(f32_exact / n, 6),
    }


def check_degenerate(st, label):
    if st["value_count"] < MIN_LINES:
        raise ValueError("%s: only %d complete lines (< %d)" % (label, st["value_count"], MIN_LINES))
    if st["distinct_values"] < MIN_DISTINCT:
        raise ValueError("%s: only %d distinct values" % (label, st["distinct_values"]))
    if st["top_value_share"] >= MAX_TOP_SHARE:
        raise ValueError("%s: top value share %.3f >= %.2f" % (label, st["top_value_share"], MAX_TOP_SHARE))
    if st["min"] == st["max"]:
        raise ValueError("%s: constant" % label)


def decode_build(raw):
    body, tail = inflate_prefix_zlib(raw)
    vals, meta = parse_lines_build(body)
    meta["dropped_partial_tail_bytes"] = tail
    meta["decompressed_complete_bytes"] = len(body)
    return vals, meta


# --------------------------------------------------------------------------
# Verify decode path: gzip.GzipFile read loop until EOFError + csv.reader.
# --------------------------------------------------------------------------
def inflate_prefix_gzip(raw):
    out = io.BytesIO()
    g = gzip.GzipFile(fileobj=io.BytesIO(raw), mode="rb")
    ended = False
    try:
        while True:
            chunk = g.read1(1 << 16)
            if not chunk:
                ended = True
                break
            out.write(chunk)
    except EOFError:
        pass
    if ended:
        raise ValueError("gzip stream ended cleanly inside the prefix")
    text = out.getvalue()
    return text[: text.rfind(b"\n") + 1]


def parse_lines_verify(body):
    vals = []
    chroms = []
    rdr = csv.reader(io.StringIO(body.decode("ascii")), delimiter="\t", quoting=csv.QUOTE_NONE)
    for ln, row in enumerate(rdr, 1):
        if len(row) != 6:
            raise ValueError("verify line %d: %d fields" % (ln, len(row)))
        chrom, s, e, pct, m, u = row
        if s != e:
            raise ValueError("verify line %d: start != end" % ln)
        mi, ui = int(m), int(u)
        if mi < 0 or ui < 0 or mi + ui == 0:
            raise ValueError("verify line %d: bad counts" % ln)
        v = float(pct)
        # independent consistency: the printed percent equals the count ratio
        # to within 15-significant-digit rounding
        ratio = 100.0 * mi / (mi + ui)
        if abs(v - ratio) > 1e-13 * max(1.0, ratio):
            raise ValueError("verify line %d: percent %r inconsistent with counts %d/%d" % (ln, pct, mi, ui))
        if not chroms or chroms[-1][0] != chrom:
            chroms.append([chrom, 0])
        chroms[-1][1] += 1
        vals.append(v)
    return vals, chroms


# --------------------------------------------------------------------------
def cmd_assemble_pins(a):
    sizes = {}
    with open(a.filelist, encoding="utf-8") as fh:
        for line in fh:
            p = line.rstrip("\n").split("\t")
            if len(p) >= 5 and p[0] == "File":
                sizes[p[1]] = int(p[3])
    heads = {}
    with open(a.heads, encoding="utf-8") as fh:
        for line in fh:
            name, length, lm, code, sha = line.rstrip("\n").split("\t")
            if code != "206":
                die("probe of %s returned %s" % (name, code))
            heads[name] = (int(length), lm, sha)
    with gzip.open(a.matrix, "rt", encoding="utf-8") as fh:
        mat = collections.defaultdict(list)
        for line in fh:
            if line.startswith("!Sample_"):
                p = line.rstrip("\n").split("\t")
                mat[p[0]].append([x.strip('"') for x in p[1:]])
    gsms = mat["!Sample_geo_accession"][0]
    titles = mat["!Sample_title"][0]
    tissue = age = None
    for row in mat["!Sample_characteristics_ch1"]:
        if row[0].startswith("tissue: "):
            tissue = [x[len("tissue: "):] for x in row]
        elif row[0].startswith("age,months: "):
            age = [x[len("age,months: "):] for x in row]
    meta = {g: (t, ti, ag) for g, t, ti, ag in zip(gsms, titles, tissue, age)}
    rows = []
    for name in sorted(sizes):
        if not name.endswith(NAME_SUFFIX):
            die("unexpected file type in filelist: %s" % name)
        gsm = name.split("_", 1)[0]
        if gsm not in meta:
            die("%s not in series matrix" % gsm)
        length, lm, sha = heads[name]
        if length != sizes[name]:
            die("%s HEAD size %d != filelist %d" % (name, length, sizes[name]))
        t, ti, ag = meta[gsm]
        rows.append([gsm, t, ti, ag, name, str(length), lm, sha, ""])
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("#" + "\t".join(FILES_COLS) + "\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    print("pinned %d files" % len(rows))


def cmd_check_prefix(a):
    raw = open(a.path, "rb").read()
    if len(raw) != PREFIX_BYTES:
        die("%s: prefix size %d != %d" % (a.path, len(raw), PREFIX_BYTES))
    if a.head_sha and sha256_bytes(raw[:HEAD_BYTES]) != a.head_sha:
        die("%s: first 64 KiB sha256 differs from pinned probe" % a.path)
    try:
        vals, meta = decode_build(raw)
        st = value_stats(vals)
        check_degenerate(st, a.gsm)
    except (ValueError, zlib.error) as exc:
        die("%s: %s" % (a.gsm, exc))
    chroms = ",".join("%s:%d" % (c, n) for c, n in meta["chrom_runs"])
    print("%s lines=%d distinct=%d zero=%.3f hundred=%.3f f32_exact=%.3f chroms=%s"
          % (a.gsm, st["value_count"], st["distinct_values"], st["zero_share"],
             st["hundred_share"], st["float32_exact_share"], chroms))
    print("SHA256 " + sha256_bytes(raw))


def load_sums(path):
    sums = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            sha, name = line.split()
            sums[name] = sha
    return sums


def prefix_name(gsm):
    return "%s.prefix.gz" % gsm


def get_prefix(row, downloads, sums):
    pn = prefix_name(row["gsm"])
    raw = open(os.path.join(downloads, pn), "rb").read()
    sha = sha256_bytes(raw)
    if len(raw) != PREFIX_BYTES:
        die("%s: size %d" % (pn, len(raw)))
    if sums.get(pn) != sha:
        die("%s: sha256 differs from SHA256SUMS" % pn)
    if row["prefix_sha256"] and row["prefix_sha256"] != sha:
        die("%s: sha256 differs from files.tsv pin" % pn)
    if sha256_bytes(raw[:HEAD_BYTES]) != row["head64k_sha256"]:
        die("%s: head sha256 differs from files.tsv pin" % pn)
    return raw, sha


def cmd_build(a):
    rows = read_files_tsv(a.files)
    sums = load_sums(os.path.join(a.downloads, "SHA256SUMS"))
    outdir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(outdir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    for f in os.listdir(outdir):
        if f.endswith(".bin"):
            os.remove(os.path.join(outdir, f))
    index_rows = []
    tot_vals = tot_bytes = 0
    agg = collections.Counter()
    for row in rows:
        raw, sha = get_prefix(row, a.downloads, sums)
        try:
            vals, meta = decode_build(raw)
        except (ValueError, zlib.error) as exc:
            die("%s: %s" % (row["gsm"], exc))
        blob = struct.pack("<%dd" % len(vals), *vals)
        stored = list(struct.unpack("<%dd" % len(vals), blob))  # stats from stored dtype
        st = value_stats(stored)
        try:
            check_degenerate(st, row["gsm"])
        except ValueError as exc:
            die(str(exc))
        path = os.path.join(outdir, row["gsm"] + ".bin")
        with open(path, "wb") as fh:
            fh.write(blob)
        rel = os.path.relpath(path, a.data_root)
        ir = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(blob),
            "value_count": len(vals),
            "gsm": row["gsm"],
            "title": row["title"],
            "tissue": row["tissue"],
            "age_months": int(row["age_months"]),
            "source_file": row["name"],
            "source_url": gsm_url(row["gsm"], row["name"]),
            "source_size_bytes": int(row["size_bytes"]),
            "prefix_bytes": PREFIX_BYTES,
            "prefix_sha256": sha,
            "dropped_partial_tail_bytes": meta["dropped_partial_tail_bytes"],
            "chromosomes": [{"chrom": c, "cpgs": n} for c, n in meta["chrom_runs"]],
        }
        for k in ("min", "max", "distinct_values", "top_value", "top_value_share", "zero_share",
                  "hundred_share", "integer_share", "float32_exact_share"):
            ir[k] = st[k]
        index_rows.append(ir)
        tot_vals += len(vals)
        tot_bytes += len(blob)
        agg["zero"] += round(st["zero_share"] * len(vals))
        agg["hundred"] += round(st["hundred_share"] * len(vals))
        agg["f32"] += round(st["float32_exact_share"] * len(vals))
        print("%s %s %sm values=%d zero=%.3f hundred=%.3f f32_exact=%.3f distinct=%d chroms=%s"
              % (row["gsm"], row["tissue"], row["age_months"], len(vals), st["zero_share"],
                 st["hundred_share"], st["float32_exact_share"], st["distinct_values"],
                 ",".join("%s:%d" % (c, n) for c, n in meta["chrom_runs"])))
    with open(a.index, "w", encoding="utf-8") as fh:
        for ir in index_rows:
            fh.write(json.dumps(ir, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(index_rows),
        "total_values": tot_vals, "total_size_bytes": tot_bytes,
        "zero_share": round(agg["zero"] / tot_vals, 6),
        "hundred_share": round(agg["hundred"] / tot_vals, 6),
        "float32_exact_share": round(agg["f32"] / tot_vals, 6),
        "median_values": sorted(r["value_count"] for r in index_rows)[len(index_rows) // 2],
    }
    with open(a.stats, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print("SUMMARY " + json.dumps(summary, sort_keys=True))


def cmd_verify(a):
    import tomllib
    rows = read_files_tsv(a.files)
    sums = load_sums(os.path.join(a.downloads, "SHA256SUMS"))
    idx = [json.loads(l) for l in open(a.index, encoding="utf-8") if l.strip()]
    if len(idx) != len(rows):
        die("index has %d rows, files.tsv %d" % (len(idx), len(rows)))
    by_gsm = {r["gsm"]: r for r in idx}
    outdir = os.path.join(a.samples_dir, SERIES_ID)
    bins = sorted(f for f in os.listdir(outdir) if f.endswith(".bin"))
    if bins != sorted(r["gsm"] + ".bin" for r in rows):
        die("sample directory content does not match files.tsv")
    tot_bytes = tot_vals = 0
    tissues = collections.Counter()
    for row in rows:
        raw, sha = get_prefix(row, a.downloads, sums)
        body = inflate_prefix_gzip(raw)
        try:
            vals, chroms = parse_lines_verify(body)
        except ValueError as exc:
            die("%s: %s" % (row["gsm"], exc))
        expect = b"".join(struct.pack("<d", v) for v in vals)
        ir = by_gsm.get(row["gsm"])
        if ir is None:
            die("%s missing from index" % row["gsm"])
        path = os.path.join(a.data_root, ir["sample_path"])
        got = open(path, "rb").read()
        if got != expect:
            die("%s: stored sample differs from independent re-derivation" % row["gsm"])
        stored = [x[0] for x in struct.iter_unpack("<d", got)]
        st = value_stats(stored)
        try:
            check_degenerate(st, row["gsm"])
        except ValueError as exc:
            die(str(exc))
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": len(stored),
            "prefix_sha256": sha, "tissue": row["tissue"],
            "chromosomes": [{"chrom": c, "cpgs": n} for c, n in chroms],
        }
        for k in ("min", "max", "distinct_values", "top_value_share", "zero_share",
                  "hundred_share", "float32_exact_share"):
            checks[k] = st[k]
        for k, v in checks.items():
            if ir.get(k) != v:
                die("%s: index field %s=%r, expected %r" % (row["gsm"], k, ir.get(k), v))
        tot_bytes += len(got)
        tot_vals += len(stored)
        tissues[row["tissue"]] += 1
        print("ok %s %s values=%d" % (row["gsm"], row["tissue"], len(stored)))
    man = tomllib.load(open(a.manifest, "rb"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        die("manifest must declare exactly one primary series %s" % SERIES_ID)
    s = prim[0]
    print("REALIZED sample_count=%d total_size_bytes=%d total_values=%d tissues=%s"
          % (len(rows), tot_bytes, tot_vals, dict(tissues)))
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != tot_bytes:
        die("manifest sample_count/total_size_bytes (%s/%s) != realized (%d/%d)"
            % (s["sample_count"], s["total_size_bytes"], len(rows), tot_bytes))
    vc = sorted(r["value_count"] for r in idx)
    if tot_vals < 10000 or vc[len(vc) // 2] < 1000:
        die("below acceptance floor")
    print("verify ok")


def cmd_selftest(a):
    import random
    rng = random.Random(121141)
    lines = []
    expect = []
    pos = 3000000
    for chrom in ("chr17", "chrM", "chr2"):
        for _ in range(30000):
            pos += rng.randint(1, 400)
            cov = rng.randint(1, 120)
            m = rng.choice([0, cov, rng.randint(0, cov)])
            pct = "%.15g" % (m / cov * 100)
            lines.append("%s\t%d\t%d\t%s\t%d\t%d\n" % (chrom, pos, pos, pct, m, cov - m))
            expect.append(float(pct))
    text = "".join(lines).encode()
    gz = gzip.compress(text, compresslevel=6, mtime=0)
    cut = len(gz) * 2 // 3
    raw = gz[:cut]
    vals, meta = decode_build(raw)
    n = len(vals)
    assert n > 1000 and vals == expect[:n], "build path mismatch"
    assert [c for c, _ in meta["chrom_runs"]] == ["chr17", "chrM", "chr2"][: len(meta["chrom_runs"])]
    body = inflate_prefix_gzip(raw)
    vals2, chroms2 = parse_lines_verify(body)
    assert vals2 == vals, "verify path disagrees with build path"
    # the dropped tail must be a strict prefix of the next source line
    full_lines = text.split(b"\n")
    assert meta["decompressed_complete_bytes"] == sum(len(l) + 1 for l in full_lines[:n])
    # corrupt mid-stream byte must be detected by at least one check
    bad = bytearray(raw)
    bad[len(bad) // 2] ^= 0xFF
    try:
        v3, _ = decode_build(bytes(bad))
        assert v3 != expect[: len(v3)] or len(v3) < n // 3, "corruption not detected"
    except (ValueError, zlib.error):
        pass
    # a complete (non-truncated) stream must be rejected
    try:
        decode_build(gz)
        raise AssertionError("complete stream accepted")
    except ValueError:
        pass
    # wrong percent text must be rejected
    badtxt = gzip.compress(b"chr1\t10\t10\t33.3333\t1\t2\n" * 5 + b"chr1\t11\t11\t1", mtime=0)
    try:
        decode_build(badtxt[:-10])
        raise AssertionError("bad percent text accepted")
    except (ValueError, zlib.error):
        pass
    print("selftest ok: %d synthetic values, both decode paths agree" % n)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("assemble-pins")
    p.add_argument("--filelist", required=True)
    p.add_argument("--matrix", required=True)
    p.add_argument("--heads", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-prefix")
    p.add_argument("path")
    p.add_argument("gsm")
    p.add_argument("--head-sha", default="")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--files", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    {"assemble-pins": cmd_assemble_pins, "check-prefix": cmd_check_prefix, "build": cmd_build,
     "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
