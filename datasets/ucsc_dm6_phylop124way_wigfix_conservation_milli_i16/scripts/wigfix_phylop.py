#!/usr/bin/env python3
"""Parse UCSC dm6 phyloP124way wigFix.gz files into exact int16 milli-unit samples.

Subcommands
  validate  stream-parse every pinned chromosome file and fail on any format
            deviation (download-time semantic check); writes a JSON summary.
  build     same strict parse, then emit one little-endian int16 sample per
            fixedStep section of at least MIN_BASES bases, plus samples.jsonl
            and build_stats.json.
  selftest  run the parser on synthetic inputs (good and malformed).

Value policy: each data line must match ^-?(0|[1-9][0-9]*)\\.[0-9]{3}$; it is
converted with integer arithmetic (sign * (int_part*1000 + frac)). "-0.000"
maps to 0 (counted). Values outside [-20000, 20000] (the UCSC phyloP clip,
confirmed by the bigWig total summary min -20.0 / max 20.0) are fatal.
Header policy: "fixedStep chrom=<file chrom> start=<int>=1.. step=1" with an
optional span=1; any other key/value, other chrom, step or span is fatal.
Sections must be in increasing order and non-overlapping.
"""
import argparse
import array
import collections
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile

DATASET_ID = "ucsc_dm6_phylop124way_wigfix_conservation_milli_i16"
SERIES_ID = "phylop124way_milli_i16"
CHROMS = ["chr2L", "chr2R", "chr3L", "chr3R", "chr4", "chrX", "chrY"]
MIN_BASES = 1000
CLIP = 20000
VALUE_RE = re.compile(rb"^(-?)(0|[1-9][0-9]*)\.([0-9]{3})$")
HEADER_RE = re.compile(rb"^fixedStep chrom=(\S+) start=([1-9][0-9]*) step=([0-9]+)(?: span=([0-9]+))?$")


class FormatError(Exception):
    pass


def parse_value(tok, stats):
    m = VALUE_RE.match(tok)
    if not m:
        raise FormatError("malformed value line %r" % tok[:40])
    v = int(m.group(2)) * 1000 + int(m.group(3))
    if m.group(1):
        if v == 0:
            stats["neg_zero_tokens"] += 1
        v = -v
    if v < -CLIP or v > CLIP:
        raise FormatError("value %r outside +-%d milli" % (tok, CLIP))
    return v


def iter_sections(path, chrom):
    """Yield (start1, array('h')) per fixedStep section, strictly validated."""
    stats = collections.Counter()
    cache = {}
    cur = None
    start1 = None
    prev_end1 = 0  # exclusive end in 1-based coordinates of previous section
    lineno = 0
    with gzip.open(path, "rb") as fh:
        for raw in fh:
            lineno += 1
            if not raw.endswith(b"\n"):
                raise FormatError("%s line %d: missing final newline" % (path, lineno))
            line = raw[:-1]
            v = cache.get(line)
            if v is not None:
                cur.append(v)
                if v == 0 and line[0] == 45:  # b"-0.000"
                    stats["neg_zero_tokens"] += 1
                continue
            if line.startswith(b"fixedStep"):
                m = HEADER_RE.match(line)
                if not m:
                    raise FormatError("%s line %d: bad header %r" % (path, lineno, line[:120]))
                if m.group(1).decode() != chrom:
                    raise FormatError("%s line %d: chrom %r != %s" % (path, lineno, m.group(1), chrom))
                if m.group(3) != b"1":
                    raise FormatError("%s line %d: step != 1" % (path, lineno))
                if m.group(4) is not None:
                    if m.group(4) != b"1":
                        raise FormatError("%s line %d: span != 1" % (path, lineno))
                    stats["headers_with_span1"] += 1
                if cur is not None:
                    if len(cur) == 0:
                        raise FormatError("%s: empty section at start=%d" % (path, start1))
                    yield start1, cur, stats
                    prev_end1 = start1 + len(cur)
                s = int(m.group(2))
                if s < prev_end1:
                    raise FormatError("%s line %d: section start %d overlaps/precedes previous end %d"
                                      % (path, lineno, s, prev_end1))
                if s == prev_end1 and prev_end1 > 0:
                    stats["abutting_sections"] += 1
                start1 = s
                cur = array.array("h")
                stats["headers"] += 1
                continue
            if cur is None:
                raise FormatError("%s line %d: data before first header" % (path, lineno))
            v = parse_value(line, stats)
            if len(cache) < 200000:
                cache[line] = v
            cur.append(v)
    if cur is None or len(cur) == 0:
        raise FormatError("%s: no data" % path)
    yield start1, cur, stats


def process(downloads, mode, samples_dir=None, index_path=None, stats_path=None, data_root=None):
    hist = collections.Counter()
    per_chrom = {}
    index_rows = []
    total_kept = 0
    for chrom in CHROMS:
        path = os.path.join(downloads, "%s.phyloP124way.wigFix.gz" % chrom)
        if not os.path.isfile(path):
            raise FormatError("missing %s" % path)
        n_sec = n_bases = kept_sec = kept_bases = short_sec = short_bases = 0
        st = None
        chrom_hist = collections.Counter()
        for start1, arr, st in iter_sections(path, chrom):
            n_sec += 1
            n = len(arr)
            n_bases += n
            if n < MIN_BASES:
                short_sec += 1
                short_bases += n
                continue
            kept_sec += 1
            kept_bases += n
            c = collections.Counter(arr)
            chrom_hist.update(c)
            if len(c) < 2:
                raise FormatError("%s:%d constant section of %d bases" % (chrom, start1, n))
            if mode == "build":
                start0 = start1 - 1
                end0 = start0 + n
                name = "%s_%d_%d.bin" % (chrom, start0, end0)
                out = os.path.join(samples_dir, SERIES_ID, name)
                if sys.byteorder != "little":
                    arr.byteswap()
                data = arr.tobytes()
                with open(out, "wb") as fo:
                    fo.write(data)
                index_rows.append({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": os.path.relpath(out, data_root),
                    "numeric_kind": "int",
                    "bit_width": 16,
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": len(data),
                    "value_count": n,
                    "chrom": chrom,
                    "chrom_start_0based": start0,
                    "chrom_end_0based_exclusive": end0,
                    "wigfix_start_1based": start1,
                    "min": min(c),
                    "max": max(c),
                    "distinct_values": len(c),
                    "clip_high_count": c.get(CLIP, 0),
                    "clip_low_count": c.get(-CLIP, 0),
                    "sha256": hashlib.sha256(data).hexdigest(),
                })
        if not chrom_hist:
            raise FormatError("%s: no section of at least %d bases" % (chrom, MIN_BASES))
        hist.update(chrom_hist)
        total_kept += kept_bases
        per_chrom[chrom] = {
            "sections": n_sec, "bases": n_bases,
            "kept_sections": kept_sec, "kept_bases": kept_bases,
            "short_sections_dropped": short_sec, "short_bases_dropped": short_bases,
            "headers": st["headers"], "headers_with_span1": st["headers_with_span1"],
            "abutting_sections": st["abutting_sections"],
            "neg_zero_tokens": st["neg_zero_tokens"],
            "kept_min": min(chrom_hist), "kept_max": max(chrom_hist),
            "kept_clip_high": chrom_hist.get(CLIP, 0), "kept_clip_low": chrom_hist.get(-CLIP, 0),
        }
        print("chrom=%s sections=%d bases=%d kept_sections=%d kept_bases=%d short_sections=%d short_bases=%d"
              % (chrom, n_sec, n_bases, kept_sec, kept_bases, short_sec, short_bases), flush=True)
    mode_val, mode_cnt = hist.most_common(1)[0]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "min_bases": MIN_BASES,
        "per_chrom": per_chrom,
        "kept_samples": sum(p["kept_sections"] for p in per_chrom.values()),
        "kept_values": total_kept,
        "kept_bytes": 2 * total_kept,
        "short_sections_dropped": sum(p["short_sections_dropped"] for p in per_chrom.values()),
        "short_bases_dropped": sum(p["short_bases_dropped"] for p in per_chrom.values()),
        "all_bases": sum(p["bases"] for p in per_chrom.values()),
        "distinct_values": len(hist),
        "min": min(hist), "max": max(hist),
        "mode_value": mode_val, "mode_share": mode_cnt / total_kept,
        "clip_high_share": hist.get(CLIP, 0) / total_kept,
        "clip_low_share": hist.get(-CLIP, 0) / total_kept,
        "zero_share": hist.get(0, 0) / total_kept,
        "neg_zero_tokens": sum(p["neg_zero_tokens"] for p in per_chrom.values()),
        "sum_milli": sum(k * v for k, v in hist.items()),
        "top20": [[k, v] for k, v in hist.most_common(20)],
    }
    if summary["mode_share"] >= 0.5:
        raise FormatError("degenerate: mode %d holds %.3f of values" % (mode_val, summary["mode_share"]))
    if len(hist) < 10000:
        raise FormatError("degenerate: only %d distinct values" % len(hist))
    if mode == "build":
        index_rows.sort(key=lambda r: (CHROMS.index(r["chrom"]), r["chrom_start_0based"]))
        hist_out = {str(k): v for k, v in sorted(hist.items())}
        with open(index_path, "w") as fo:
            for r in index_rows:
                fo.write(json.dumps(r, sort_keys=True) + "\n")
        summary["histogram"] = hist_out
        with open(stats_path, "w") as fo:
            json.dump(summary, fo, indent=1, sort_keys=True)
            fo.write("\n")
    else:
        with open(stats_path, "w") as fo:
            json.dump(summary, fo, indent=1, sort_keys=True)
            fo.write("\n")
    s = dict(summary)
    s.pop("per_chrom", None)
    s.pop("top20", None)
    s.pop("histogram", None)
    print(json.dumps(s, sort_keys=True))


def selftest():
    tmp = tempfile.mkdtemp(prefix="wigfix_selftest_")
    good = (b"fixedStep chrom=chr4 start=1 step=1\n" +
            b"".join(b"%s\n" % t for t in [b"0.579", b"-0.000", b"20.000", b"-20.000", b"-6.021", b"15.955", b"0.000"]) +
            b"fixedStep chrom=chr4 start=100 step=1 span=1\n1.234\n-12.376\n")
    p = os.path.join(tmp, "g.gz")
    with gzip.open(p, "wb") as f:
        f.write(good)
    secs = [(s, list(a)) for s, a, _ in iter_sections(p, "chr4")]
    assert secs == [(1, [579, 0, 20000, -20000, -6021, 15955, 0]), (100, [1234, -12376])], secs
    bad_cases = [
        b"fixedStep chrom=chr4 start=1 step=1\n0.57\n",
        b"fixedStep chrom=chr4 start=1 step=1\n.579\n",
        b"fixedStep chrom=chr4 start=1 step=1\n+0.579\n",
        b"fixedStep chrom=chr4 start=1 step=1\n00.579\n",
        b"fixedStep chrom=chr4 start=1 step=1\n0.5790\n",
        b"fixedStep chrom=chr4 start=1 step=1\n20.001\n",
        b"fixedStep chrom=chr4 start=1 step=1\n-20.001\n",
        b"fixedStep chrom=chr4 start=1 step=1\n1e3\n",
        b"fixedStep chrom=chr4 start=1 step=1\n 0.579\n",
        b"fixedStep chrom=chr4 start=1 step=2\n0.579\n",
        b"fixedStep chrom=chr4 start=1 step=1 span=5\n0.579\n",
        b"fixedStep chrom=chr3L start=1 step=1\n0.579\n",
        b"variableStep chrom=chr4\n1 0.579\n",
        b"0.579\n",
        b"fixedStep chrom=chr4 start=10 step=1\n0.1\n",
        b"fixedStep chrom=chr4 start=10 step=1\n0.100\n0.200\nfixedStep chrom=chr4 start=11 step=1\n0.300\n",
        b"fixedStep chrom=chr4 start=1 step=1\nfixedStep chrom=chr4 start=5 step=1\n0.300\n",
        b"fixedStep chrom=chr4 start=1 step=1\n0.300",
    ]
    for i, case in enumerate(bad_cases):
        q = os.path.join(tmp, "b%d.gz" % i)
        with gzip.open(q, "wb") as f:
            f.write(case)
        try:
            list(iter_sections(q, "chr4"))
        except FormatError:
            continue
        raise AssertionError("bad case %d accepted: %r" % (i, case))
    print("selftest_ok good_sections=%d bad_cases_rejected=%d" % (len(secs), len(bad_cases)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["validate", "build", "selftest"])
    ap.add_argument("--downloads")
    ap.add_argument("--samples-dir")
    ap.add_argument("--index")
    ap.add_argument("--stats")
    ap.add_argument("--data-root")
    ap.add_argument("--chroms", help="comma list (testing only; default all 7)")
    a = ap.parse_args()
    if a.chroms:
        CHROMS[:] = a.chroms.split(",")
    try:
        if a.cmd == "selftest":
            selftest()
        elif a.cmd == "validate":
            process(a.downloads, "validate", stats_path=a.stats)
        else:
            os.makedirs(os.path.join(a.samples_dir, SERIES_ID), exist_ok=True)
            process(a.downloads, "build", a.samples_dir, a.index, a.stats, a.data_root)
    except FormatError as e:
        print("FATAL: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
