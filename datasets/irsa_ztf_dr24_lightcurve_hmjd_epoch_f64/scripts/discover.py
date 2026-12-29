"""Resolve and pin the ZTF DR24 lightcurve files used by this recipe.

Run manually (metadata only; never fetches column data). Network I/O is done
with curl; Python only parses what curl returns.

Source: IRSA's original ZTF DR24 lightcurve release,
https://irsa.ipac.caltech.edu/data/ZTF/lc/lc_dr24/ : 187,936 Parquet files,
one per field / CCD / quadrant / filter (ztf_<field>_<z[gri]>_c<ccd>_q<q>_dr24.parquet),
listed (sorted) in checksum.md5 with their MD5s.

Selection (deterministic):
  1. Read the file list from checksum.md5 (M = 187,936 entries, sorted).
  2. N_SAMPLES evenly spaced start positions: floor((2k + 1) * M / (2N)).
  3. From each start, walk forward in list order to the first file that
     (a) is not already chosen and (b) holds at most MAX_VALUES hmjd level
     slots (= epochs) in its footer. MAX_VALUES bounds one sample to 64 MiB
     of float64 so that the whole recipe stays under 1 GB without cutting any
     file; files above it (the densest high-cadence quadrants, ~15% of files
     in a 60-file probe) are skipped, never truncated.
  4. Per chosen file: a ranged GET of the 8-byte tail (its headers give the
     ETag and, via Content-Range, the object size), then a ranged GET of the
     Thrift footer. The file must have one row group, and its hmjd leaf
     (hmjd.list.item) must be a SNAPPY DOUBLE with max_def 3 / max_rep 1 and
     min/max statistics.

Writes resources.tsv next to the recipe:

  path size etag md5 footer_len footer_sha256 num_rows chunk_start chunk_len
  chunk_uncompressed num_values stat_min stat_max

usage: python3 -I discover.py <out.tsv>
"""

from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ztfpq  # noqa: E402

BASE = "https://irsa.ipac.caltech.edu/data/ZTF/lc/lc_dr24/"
COLUMN = "hmjd.list.item"
N_SAMPLES = 50
MAX_VALUES = 1 << 23
LOOKAHEAD = 32


def curl(url, rng=None, headers=False):
    args = ["curl", "--fail", "--silent", "--show-error", "--max-time", "300", "--retry", "8", "--retry-all-errors", "--retry-delay", "5"]
    if rng:
        args += ["--range", rng]
    if headers:
        args += ["--dump-header", "/dev/stderr"]
    p = subprocess.run(args + [url], capture_output=True, check=True)
    return (p.stdout, p.stderr.decode("latin-1")) if headers else p.stdout


def header(text, name):
    val = None
    for line in text.replace("\r", "").split("\n"):
        k, _, v = line.partition(":")
        if k.strip().lower() == name:
            val = v.strip()
    return val


def probe(rel):
    url = BASE + rel
    last8, hdr = curl(url, "-8", headers=True)
    etag = header(hdr, "etag").strip('"')
    size = int(header(hdr, "content-range").rsplit("/", 1)[1])
    flen = ztfpq.footer_length(last8)
    tail = curl(url, f"{size - flen - 8}-{size - 1}")
    meta = ztfpq.read_footer(tail)
    leaf = ztfpq.schema_leaves(meta)[COLUMN]
    if (leaf["type"], leaf["max_def"], leaf["max_rep"]) != (ztfpq.DOUBLE, 3, 1):
        raise SystemExit(f"{rel}: unexpected hmjd leaf {leaf}")
    if len(meta[4]) != 1:
        raise SystemExit(f"{rel}: {len(meta[4])} row groups")
    nrows, info, st = ztfpq.row_group_chunk(meta, 0, COLUMN)
    if nrows != meta[3] or info["codec"] != 1 or not st or "min" not in st:
        raise SystemExit(f"{rel}: unexpected row count, codec or statistics")
    return (size, etag, flen, hashlib.sha256(tail).hexdigest(), meta[3], info["start"], info["length"],
            info["uncompressed"], info["num_values"], repr(st["min"]), repr(st["max"]))


def main():
    out = sys.argv[1]
    entries = []
    for line in curl(BASE + "checksum.md5").decode().splitlines():
        h, _, name = line.partition("  ")
        name = name.strip()
        if not name.startswith("./") or not name.endswith("_dr24.parquet"):
            raise SystemExit(f"unexpected checksum.md5 line {line!r}")
        entries.append((name[2:], h))
    m = len(entries)
    starts = [((2 * k + 1) * m) // (2 * N_SAMPLES) for k in range(N_SAMPLES)]
    # optional on-disk probe cache (scratch, outside the repo) so an interrupted run can resume
    cache_path = os.environ.get("ZTF_DISCOVER_CACHE")
    cache = {}
    if cache_path and os.path.exists(cache_path):
        with open(cache_path) as fh:
            cache = {k: tuple(v) for k, v in json.load(fh).items()}
    while True:
        # Resolve the walk-forward selection in k order from the probes cached so
        # far; collect the files whose footer is still needed and probe them in
        # parallel. Lookahead only adds probes; the
        # outcome equals a purely sequential walk.
        rows, chosen, skipped, need = [], set(), [], set()
        for i in starts:
            start = i
            while True:
                rel, md5 = entries[i]
                if rel in chosen:
                    i += 1
                    continue
                if rel not in cache:
                    # speculative lookahead: also probe the next few files of this walk
                    for j in range(i, min(i + (LOOKAHEAD if i > start else 1), m)):
                        if entries[j][0] not in cache:
                            need.add(entries[j][0])
                    break
                r = cache[rel]
                if r[8] <= MAX_VALUES:
                    chosen.add(rel)
                    rows.append((rel, r[0], r[1], md5) + r[2:])
                    break
                skipped.append((rel, r[8]))
                i += 1
        if not need:
            break
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            for rel, r in zip(sorted(need), pool.map(probe, sorted(need))):
                cache[rel] = r
        if cache_path:
            with open(cache_path, "w") as fh:
                json.dump(cache, fh)
        print(f"probed {len(cache)} footers", file=sys.stderr)
    for rel, n in skipped:
        print(f"skip {rel} values={n}", file=sys.stderr)
    for r in rows:
        print(f"{r[0]} rows={r[6]} chunk={r[8]} values={r[10]} min={r[11]} max={r[12]}", file=sys.stderr)
    with open(out, "w") as fh:
        fh.write("# path\tsize\tetag\tmd5\tfooter_len\tfooter_sha256\tnum_rows\tchunk_start\tchunk_len\t"
                 "chunk_uncompressed\tnum_values\tstat_min\tstat_max\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    print(f"files_listed={m} pinned={len(rows)} skipped_over_cap={len(skipped)} chunk_bytes={sum(r[8] for r in rows)} "
          f"footer_bytes={sum(r[4] + 8 for r in rows)} values={sum(r[10] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
