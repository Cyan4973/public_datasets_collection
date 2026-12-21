#!/usr/bin/env python3
"""Parse UCSC dm6 phastCons124way wigFix.gz files into exact uint16 milli-unit samples.

Subcommands
  validate  stream-parse every pinned chromosome file and fail on any format
            deviation (download-time semantic check); writes a JSON summary.
  build     same strict parse, then emit one little-endian uint16 sample per
            fixedStep section of at least MIN_BASES bases, plus samples.jsonl
            and build_stats.json.
  selftest  run the parser on synthetic inputs (good and malformed).

Value policy: each data line must match ^[01]\\.[0-9]{3}$ and is converted with
integer arithmetic (int_part*1000 + frac). Anything above 1000 (i.e. 1.001 to
1.999) is fatal: a phastCons posterior probability cannot exceed 1.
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

DATASET_ID = "ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16"
SERIES_ID = "phastcons124way_posterior_milli_u16"
CHROMS = ["chr2L", "chr2R", "chr3L", "chr3R", "chr4", "chrX", "chrY"]
MIN_BASES = 1000
MAXV = 1000
FILL_FLAG = 0.80
MAX_CONSTANT_FRACTION = 0.01
VALUE_RE = re.compile(rb"^([01])\.([0-9]{3})$")
HEADER_RE = re.compile(rb"^fixedStep chrom=(\S+) start=([1-9][0-9]*) step=([0-9]+)(?: span=([0-9]+))?$")


class FormatError(Exception):
    pass


def parse_value(tok):
    m = VALUE_RE.match(tok)
    if not m:
        raise FormatError("malformed value line %r" % tok[:40])
    v = int(m.group(1)) * 1000 + int(m.group(2))
    if v > MAXV:
        raise FormatError("value %r above 1.000" % tok)
    return v


def iter_sections(path, chrom):
    """Yield (start1, array('H'), stats) per fixedStep section, strictly validated."""
    stats = collections.Counter()
    cache = {}
    cur = None
    start1 = None
    prev_end1 = 0  # exclusive end (1-based) of the previous section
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
                cur = array.array("H")
                stats["headers"] += 1
                continue
            if cur is None:
                raise FormatError("%s line %d: data before first header" % (path, lineno))
            v = parse_value(line)
            cache[line] = v  # at most 1001 distinct valid tokens
            cur.append(v)
    if cur is None or len(cur) == 0:
        raise FormatError("%s: no data" % path)
    yield start1, cur, stats


def process(downloads, mode, samples_dir=None, index_path=None, stats_path=None, data_root=None):
    hist = collections.Counter()
    per_chrom = {}
    index_rows = []
    total_kept = 0
    sample_modes = []  # (mode_share, chrom, start0, n, mode_value)
    constant_samples = []
    for chrom in CHROMS:
        path = os.path.join(downloads, "%s.phastCons124way.wigFix.gz" % chrom)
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
            start0 = start1 - 1
            end0 = start0 + n
            mv, mc = c.most_common(1)[0]
            sample_modes.append((mc / n, chrom, start0, n, mv))
            if len(c) < 2:
                constant_samples.append("%s:%d-%d value=%d" % (chrom, start0, end0, mv))
            if mode == "build":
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
                    "numeric_kind": "uint",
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
                    "mode_value": mv,
                    "mode_count": mc,
                    "count_eq_0": c.get(0, 0),
                    "count_eq_1000": c.get(MAXV, 0),
                    "count_gt_255": sum(k_c for k, k_c in c.items() if k > 255),
                    "sha256": hashlib.sha256(data).hexdigest(),
                })
        if not chrom_hist:
            raise FormatError("%s: no section of at least %d bases" % (chrom, MIN_BASES))
        hist.update(chrom_hist)
        total_kept += kept_bases
        cm, cc = chrom_hist.most_common(1)[0]
        per_chrom[chrom] = {
            "sections": n_sec, "bases": n_bases,
            "kept_sections": kept_sec, "kept_bases": kept_bases,
            "short_sections_dropped": short_sec, "short_bases_dropped": short_bases,
            "headers": st["headers"], "headers_with_span1": st["headers_with_span1"],
            "abutting_sections": st["abutting_sections"],
            "kept_min": min(chrom_hist), "kept_max": max(chrom_hist),
            "kept_distinct": len(chrom_hist),
            "kept_mode_value": cm, "kept_mode_share": cc / kept_bases,
            "kept_share_eq_0": chrom_hist.get(0, 0) / kept_bases,
            "kept_share_eq_1000": chrom_hist.get(MAXV, 0) / kept_bases,
            "kept_share_gt_255": sum(v for k, v in chrom_hist.items() if k > 255) / kept_bases,
        }
        print("chrom=%s sections=%d bases=%d kept_sections=%d kept_bases=%d short_sections=%d short_bases=%d mode=%d share=%.4f"
              % (chrom, n_sec, n_bases, kept_sec, kept_bases, short_sec, short_bases, cm, cc / kept_bases), flush=True)
    mode_val, mode_cnt = hist.most_common(1)[0]
    n_samples = len(sample_modes)
    sample_modes.sort(reverse=True)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "min_bases": MIN_BASES,
        "per_chrom": per_chrom,
        "kept_samples": n_samples,
        "kept_values": total_kept,
        "kept_bytes": 2 * total_kept,
        "short_sections_dropped": sum(p["short_sections_dropped"] for p in per_chrom.values()),
        "short_bases_dropped": sum(p["short_bases_dropped"] for p in per_chrom.values()),
        "all_bases": sum(p["bases"] for p in per_chrom.values()),
        "distinct_values": len(hist),
        "min": min(hist), "max": max(hist),
        "mode_value": mode_val, "mode_share": mode_cnt / total_kept,
        "share_eq_0": hist.get(0, 0) / total_kept,
        "share_eq_1000": hist.get(MAXV, 0) / total_kept,
        "share_gt_255": sum(v for k, v in hist.items() if k > 255) / total_kept,
        "constant_samples": constant_samples,
        "samples_mode_share_ge_0_8": [
            {"chrom": c, "start0": s, "values": n, "mode_value": mv, "mode_share": round(ms, 5)}
            for ms, c, s, n, mv in sample_modes if ms >= FILL_FLAG],
        "max_sample_mode_share": round(sample_modes[0][0], 5),
        "median_sample_mode_share": round(sample_modes[n_samples // 2][0], 5),
        "sum_milli": sum(k * v for k, v in hist.items()),
        "top20": [[k, v] for k, v in hist.most_common(20)],
    }
    if summary["mode_share"] >= 0.5:
        raise FormatError("degenerate: mode %d holds %.3f of values" % (mode_val, summary["mode_share"]))
    if len(hist) < 900:
        raise FormatError("degenerate: only %d distinct values" % len(hist))
    if len(constant_samples) > MAX_CONSTANT_FRACTION * n_samples:
        raise FormatError("degenerate: %d constant samples of %d" % (len(constant_samples), n_samples))
    if mode == "build":
        index_rows.sort(key=lambda r: (CHROMS.index(r["chrom"]), r["chrom_start_0based"]))
        with open(index_path, "w") as fo:
            for r in index_rows:
                fo.write(json.dumps(r, sort_keys=True) + "\n")
        summary["histogram"] = {str(k): v for k, v in sorted(hist.items())}
    with open(stats_path, "w") as fo:
        json.dump(summary, fo, indent=1, sort_keys=True)
        fo.write("\n")
    s = dict(summary)
    for k in ("per_chrom", "top20", "histogram"):
        s.pop(k, None)
    print(json.dumps(s, sort_keys=True))


def selftest():
    tmp = tempfile.mkdtemp(prefix="wigfix_phastcons_selftest_")
    good = (b"fixedStep chrom=chr4 start=1 step=1\n" +
            b"".join(b"%s\n" % t for t in [b"0.994", b"0.999", b"1.000", b"1.000", b"0.000", b"0.001", b"0.256"]) +
            b"fixedStep chrom=chr4 start=100 step=1 span=1\n0.255\n0.010\n")
    p = os.path.join(tmp, "g.gz")
    with gzip.open(p, "wb") as f:
        f.write(good)
    secs = [(s, list(a)) for s, a, _ in iter_sections(p, "chr4")]
    assert secs == [(1, [994, 999, 1000, 1000, 0, 1, 256]), (100, [255, 10])], secs
    bad_cases = [
        b"fixedStep chrom=chr4 start=1 step=1\n0.57\n",
        b"fixedStep chrom=chr4 start=1 step=1\n.579\n",
        b"fixedStep chrom=chr4 start=1 step=1\n+0.579\n",
        b"fixedStep chrom=chr4 start=1 step=1\n-0.000\n",
        b"fixedStep chrom=chr4 start=1 step=1\n-0.100\n",
        b"fixedStep chrom=chr4 start=1 step=1\n00.579\n",
        b"fixedStep chrom=chr4 start=1 step=1\n0.5790\n",
        b"fixedStep chrom=chr4 start=1 step=1\n1.001\n",
        b"fixedStep chrom=chr4 start=1 step=1\n1.999\n",
        b"fixedStep chrom=chr4 start=1 step=1\n2.000\n",
        b"fixedStep chrom=chr4 start=1 step=1\n1e-3\n",
        b"fixedStep chrom=chr4 start=1 step=1\n 0.579\n",
        b"fixedStep chrom=chr4 start=1 step=1\n0.579 \n",
        b"fixedStep chrom=chr4 start=1 step=2\n0.579\n",
        b"fixedStep chrom=chr4 start=1 step=1 span=5\n0.579\n",
        b"fixedStep chrom=chr3L start=1 step=1\n0.579\n",
        b"variableStep chrom=chr4\n1 0.579\n",
        b"0.579\n",
        b"fixedStep chrom=chr4 start=10 step=1\n0.100\n0.200\nfixedStep chrom=chr4 start=11 step=1\n0.300\n",
        b"fixedStep chrom=chr4 start=1 step=1\nfixedStep chrom=chr4 start=5 step=1\n0.300\n",
        b"fixedStep chrom=chr4 start=1 step=1\n0.300",
        b"",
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
