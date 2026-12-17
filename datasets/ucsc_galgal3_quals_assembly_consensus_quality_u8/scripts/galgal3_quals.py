#!/usr/bin/env python3
"""Build uint8 per-base assembly consensus quality samples from galGal3.quals.fa.gz.

Pure standard library. One streaming pass over the gzip text:
- a line starting with '>' opens a record (one assembled sequence);
- every other line holds whitespace-separated decimal quality integers
  (UCSC writes them as fixed-width "%3d" fields, 20 per line).

Every token of every record is converted and range-checked (0..99), every
record length is checked against chromInfo (the file holds 56 of the 57
chromInfo sequences; chrUn_random is absent upstream and pinned as such), and only the 31 placed autosome
records are written, one uint8 file per record. The AGP of each written record
is then used to check that every assembly gap base carries quality 0 and that
quality 99 occurs only inside finished-clone (F/D) components.

Subcommands:
  precheck  quick semantic check of the first record of the quals file
  build     full build (samples, index, stats)
"""

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import sys
import tarfile

DATASET_ID = "ucsc_galgal3_quals_assembly_consensus_quality_u8"
SERIES_ID = "galgal3_consensus_quality_u8"

PLACED_AUTOSOME_RE = re.compile(r"^chr([0-9]+|E22C19W28_E50C23|E64)$")
EXPECTED_KEPT = 31
EXPECTED_KEPT_VALUES = 957966592
EXPECTED_ALL_RECORDS = 57
EXPECTED_ALL_VALUES = 1100480441
MAX_PRIMARY_BYTES = 1000000000
# chromInfo lists chrUn_random (63,870,806 bases, unplaced) but galGal3.quals.fa.gz has no
# record for it; it is outside the placed-autosome rule anyway.
ABSENT_FROM_QUALS = {"chrUn_random"}
EXPECTED_QUALS_RECORDS = 56
EXPECTED_QUALS_VALUES = 1036609635
QMAX = 99

# token -> value lookup; any other token raises KeyError (fatal)
LUT = {str(i).encode(): i for i in range(QMAX + 1)}
LUT.update({("0" + str(i)).encode(): i for i in range(10)})  # tolerate "07" style
_lookup = LUT.__getitem__

READ_BYTES = 1 << 23
PINNED = True


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def natural_key(name):
    m = re.match(r"^chr([0-9]+)$", name)
    if m:
        return (0, int(m.group(1)), name)
    return (1, 0, name)


def load_chrominfo(path):
    sizes = {}
    with gzip.open(path, "rt") as fh:
        for line in fh:
            f = line.rstrip("\n").split("\t")
            if len(f) < 2:
                die("malformed chromInfo line: %r" % line)
            if f[0] in sizes:
                die("duplicate chromInfo name " + f[0])
            sizes[f[0]] = int(f[1])
    if PINNED and (len(sizes) != EXPECTED_ALL_RECORDS or sum(sizes.values()) != EXPECTED_ALL_VALUES):
        die("chromInfo has %d records / %d bases, expected %d / %d"
            % (len(sizes), sum(sizes.values()), EXPECTED_ALL_RECORDS, EXPECTED_ALL_VALUES))
    return sizes


def kept_names(sizes):
    names = sorted((n for n in sizes if PLACED_AUTOSOME_RE.match(n)), key=natural_key)
    total = sum(sizes[n] for n in names)
    if PINNED and (len(names) != EXPECTED_KEPT or total != EXPECTED_KEPT_VALUES):
        die("placed-autosome selection gives %d records / %d values, expected %d / %d"
            % (len(names), total, EXPECTED_KEPT, EXPECTED_KEPT_VALUES))
    if total > MAX_PRIMARY_BYTES:
        die("selection exceeds the 1,000,000,000-byte primary cap")
    return names


def iter_segments(path):
    """Yield ('header', name) and ('data', bytes_of_values) events."""
    with gzip.open(path, "rb") as fh:
        buf = b""
        while True:
            chunk = fh.read(READ_BYTES)
            if not chunk:
                break
            buf += chunk
            cut = buf.rfind(b"\n")
            if cut < 0:
                if len(buf) > (1 << 26):
                    die("no newline within 64 MiB")
                continue
            seg = buf[:cut + 1]
            buf = buf[cut + 1:]
            yield from _parse_segment(seg)
        if buf.strip():
            yield from _parse_segment(buf + b"\n")


def _parse_segment(seg):
    pos = 0
    n = len(seg)
    while pos < n:
        h = seg.find(b">", pos)
        if h < 0:
            body = seg[pos:]
            pos = n
        else:
            if h > 0 and seg[h - 1:h] != b"\n":
                die("'>' inside a data line")
            body = seg[pos:h]
            pos = h  # header handled after data
        if body:
            toks = body.split()
            if toks:
                try:
                    yield ("data", bytes(map(_lookup, toks)))
                except KeyError as exc:
                    die("quality token out of 0..%d or malformed: %r" % (QMAX, exc.args[0]))
        if h >= 0:
            e = seg.find(b"\n", h)
            name = seg[h + 1:e].strip().split()
            if not name:
                die("empty FASTA header")
            yield ("header", name[0].decode("ascii"))
            pos = e + 1


def parse_agp(tar_path, wanted):
    """Return {chrom: (gaps, finished, last_end)} with 0-based half-open intervals."""
    out = {}
    with tarfile.open(tar_path, "r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile() or not member.name.endswith(".agp"):
                continue
            chrom = os.path.basename(member.name)[:-4]
            if chrom not in wanted:
                continue
            gaps, fin = [], []
            last_end = 0
            for line in io.TextIOWrapper(tf.extractfile(member), encoding="ascii"):
                if not line.strip() or line.startswith("#"):
                    continue
                f = line.rstrip("\n").split("\t")
                if f[0] != chrom:
                    die("AGP %s has row for %s" % (member.name, f[0]))
                s, e = int(f[1]) - 1, int(f[2])
                if s != last_end:
                    die("AGP %s not contiguous at %d" % (chrom, s))
                last_end = e
                if f[4] in ("N", "U"):
                    gaps.append((s, e))
                elif f[4] in ("F", "D"):
                    fin.append((s, e))
            out[chrom] = (gaps, fin, last_end)
    missing = [c for c in wanted if c not in out]
    if missing:
        die("AGP missing for " + ",".join(missing))
    return out


def precheck(args):
    """Semantic smoke test on the first record: header, token range, line shape."""
    with gzip.open(args.quals, "rb") as fh:
        first = fh.readline().rstrip(b"\n")
        if first != b">chr1":
            die("first line of quals file is %r, expected b'>chr1'" % first[:40])
        count = 0
        hist = [0] * (QMAX + 1)
        for _ in range(50000):
            line = fh.readline()
            if not line or line.startswith(b">"):
                break
            toks = line.split()
            if len(toks) != 20 or len(line.rstrip(b"\n")) != 60:
                die("unexpected data line shape %r" % line[:80])
            for v in map(int, toks):
                if not 0 <= v <= QMAX:
                    die("quality %d out of range" % v)
                hist[v] += 1
            count += len(toks)
    distinct = sum(1 for c in hist if c)
    print("precheck_ok first_record=chr1 values_checked=%d distinct=%d share97=%.3f"
          % (count, distinct, hist[97] / max(count, 1)))
    if distinct < 20:
        die("first record looks degenerate (distinct=%d)" % distinct)


def build(args):
    sizes = load_chrominfo(args.chrominfo)
    keep = kept_names(sizes)
    keep_set = set(keep)
    os.makedirs(args.samples_dir, exist_ok=True)

    seen = {}
    order = []
    hist = {}
    cur = None
    cur_n = 0
    cur_fh = None
    cur_hash = None
    cur_hist = None

    def close_record():
        nonlocal cur_fh
        if cur is None:
            return
        seen[cur] = cur_n
        if cur_fh is not None:
            cur_fh.close()
            cur_fh = None
            os.replace(part_path(cur), final_path(cur))
            hist[cur] = (cur_hist, cur_hash.hexdigest())

    def final_path(name):
        return os.path.join(args.samples_dir, name + ".bin")

    def part_path(name):
        return final_path(name) + ".part"

    for kind, payload in iter_segments(args.quals):
        if kind == "header":
            close_record()
            if payload in seen or payload == cur:
                die("duplicate record " + payload)
            if payload not in sizes:
                die("record %s not in chromInfo" % payload)
            cur = payload
            cur_n = 0
            order.append(cur)
            if cur in keep_set:
                cur_fh = open(part_path(cur), "wb")
                cur_hash = hashlib.sha256()
                cur_hist = [0] * (QMAX + 1)
            print("record %s size=%d keep=%s" % (cur, sizes[cur], cur in keep_set), flush=True)
            continue
        if cur is None:
            die("data before first header")
        cur_n += len(payload)
        if cur_n > sizes[cur]:
            die("record %s exceeds chromInfo size %d" % (cur, sizes[cur]))
        if cur_fh is not None:
            cur_fh.write(payload)
            cur_hash.update(payload)
            for v in range(QMAX + 1):
                c = payload.count(v)
                if c:
                    cur_hist[v] += c
    close_record()

    missing = set(sizes) - set(seen)
    extra = set(seen) - set(sizes)
    if extra:
        die("records in quals file not in chromInfo: %s" % sorted(extra))
    if missing & keep_set:
        die("kept records absent from quals file: %s" % sorted(missing & keep_set))
    if PINNED and missing != ABSENT_FROM_QUALS:
        die("records absent from quals file %s, expected exactly %s"
            % (sorted(missing), sorted(ABSENT_FROM_QUALS)))
    bad = {n: (seen[n], sizes[n]) for n in seen if seen[n] != sizes[n]}
    if bad:
        die("record length mismatches vs chromInfo: %s" % bad)
    if PINNED and (len(seen) != EXPECTED_QUALS_RECORDS or sum(seen.values()) != EXPECTED_QUALS_VALUES):
        die("quals file has %d records / %d values, expected %d / %d"
            % (len(seen), sum(seen.values()), EXPECTED_QUALS_RECORDS, EXPECTED_QUALS_VALUES))
    print("all %d quals records match chromInfo lengths (%d values); absent from quals: %s"
          % (len(seen), sum(seen.values()), sorted(missing)))

    agp = parse_agp(args.agp, keep_set)
    rows = []
    stats = {"dataset_id": DATASET_ID, "record_order_in_source": order, "records": {}}
    total_bytes = 0
    g_hist = [0] * (QMAX + 1)
    for name in keep:
        path = final_path(name)
        n = os.path.getsize(path)
        if n != sizes[name]:
            die("%s has %d bytes, expected %d" % (path, n, sizes[name]))
        h, sha = hist[name]
        gaps, fin, agp_end = agp[name]
        if agp_end != sizes[name]:
            die("AGP %s ends at %d, chromInfo size %d" % (name, agp_end, sizes[name]))
        with open(path, "rb") as fh:
            data = fh.read()
        gap_bases = 0
        for s, e in gaps:
            if data.count(0, s, e) != e - s:
                die("%s: AGP gap %d-%d holds non-zero quality" % (name, s + 1, e))
            gap_bases += e - s
        fin_bases = sum(e - s for s, e in fin)
        q99_in_fin = sum(data.count(99, s, e) for s, e in fin)
        if q99_in_fin != h[99]:
            die("%s: %d quality-99 bases outside finished (F/D) AGP components" % (name, h[99] - q99_in_fin))
        del data
        distinct = sum(1 for c in h if c)
        vmin = min(v for v in range(QMAX + 1) if h[v])
        vmax = max(v for v in range(QMAX + 1) if h[v])
        if distinct < 2:
            die("%s is constant" % name)
        for v in range(QMAX + 1):
            g_hist[v] += h[v]
        total_bytes += n
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, args.data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "record": name,
            "min": vmin,
            "max": vmax,
            "sha256": sha,
        })
        stats["records"][name] = {
            "values": n,
            "distinct": distinct,
            "min": vmin,
            "max": vmax,
            "zero_values": h[0],
            "agp_gap_bases": gap_bases,
            "zero_outside_gaps": h[0] - gap_bases,
            "q97_values": h[97],
            "q99_values": h[99],
            "agp_finished_bases": fin_bases,
            "share_97_overall": round(h[97] / n, 6),
            "share_97_non_gap": round(h[97] / max(n - h[0], 1), 6),
        }
    if (PINNED and total_bytes != EXPECTED_KEPT_VALUES) or total_bytes > MAX_PRIMARY_BYTES:
        die("total primary bytes %d != expected %d" % (total_bytes, EXPECTED_KEPT_VALUES))
    stats["total_values"] = total_bytes
    stats["histogram"] = {str(v): c for v, c in enumerate(g_hist) if c}
    stats["share_97_overall"] = round(g_hist[97] / total_bytes, 6)
    stats["share_0_overall"] = round(g_hist[0] / total_bytes, 6)
    stats["share_99_overall"] = round(g_hist[99] / total_bytes, 6)

    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    with open(args.index, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print("build_ok samples=%d total_bytes=%d share97=%.4f share0=%.4f share99=%.4f"
          % (len(rows), total_bytes, stats["share_97_overall"], stats["share_0_overall"],
             stats["share_99_overall"]))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("precheck")
    p.add_argument("--quals", required=True)
    b = sub.add_parser("build")
    b.add_argument("--quals", required=True)
    b.add_argument("--chrominfo", required=True)
    b.add_argument("--agp", required=True)
    b.add_argument("--samples-dir", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    b.add_argument("--data-root", required=True)
    b.add_argument("--no-pin", action="store_true",
                   help="skip the pinned galGal3 record/value counts (synthetic self-tests only)")
    args = ap.parse_args()
    global PINNED
    if getattr(args, "no_pin", False):
        PINNED = False
    if args.cmd == "precheck":
        precheck(args)
    else:
        build(args)


if __name__ == "__main__":
    main()
