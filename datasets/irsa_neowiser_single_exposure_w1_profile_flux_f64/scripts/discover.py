"""Resolve and pin the NEOWISE-R single-exposure Parquet files used by this recipe.

Run manually (metadata only; never fetches column data). Network I/O is done
with curl; Python only parses what curl returns. Per survey year (year1..year11,
the `addendum/` release is excluded) and per pinned HEALPix order-5 pixel:

  * one S3 ListObjectsV2 call on the leaf partition prefix: it must hold
    exactly one object, part0.snappy.parquet (its key, size and ETag are pinned)
  * the year's row-counts-per-partition.csv (IRSA-published row counts)
  * two small range GETs: the 8-byte tail, then the Thrift footer

and writes resources.tsv next to the recipe:

  year pixel key size etag footer_len footer_sha256 num_rows
  chunk_start chunk_len chunk_uncompressed null_count

The pixel set (PIXELS) was chosen once from the year1..year11
row-counts-per-partition.csv files: HEALPix k5 nested pixels whose centre lies
at |galactic latitude| >= 65 deg and |ecliptic latitude| < 30 deg, present in
all 11 years, with the most uniform year-to-year row counts; three in the
north and three in the south galactic cap. See README.md.

usage: python3 -I discover.py <out.tsv>
"""

from __future__ import annotations

import csv
import hashlib
import io
import math
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import neopq  # noqa: E402

BUCKET = "https://nasa-irsa-wise.s3.us-west-2.amazonaws.com/"
ROOT = "wise/neowiser/catalogs/p1bs_psd/healpix_k5/"
YEARS = list(range(1, 12))
# HEALPix order 5 (nside 32), NESTED ordering, equatorial (ICRS) frame.
PIXELS = [6559, 6960, 2218, 4273, 4403, 9132]
COLUMN = "w1flux"


def curl(url, rng=None):
    args = ["curl", "--fail", "--silent", "--show-error", "--max-time", "120", "--retry", "5"]
    if rng:
        args += ["--range", rng]
    return subprocess.run(args + [url], capture_output=True, check=True).stdout


# ------------------------------------------------- HEALPix (documentation) --
JRLL = [2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4]
JPLL = [1, 3, 5, 7, 0, 2, 4, 6, 1, 3, 5, 7]


def _compress(v):
    r = i = 0
    while v:
        r |= (v & 1) << i
        v >>= 2
        i += 1
    return r


def pix2radec(order, pix):
    """Centre (ra, dec) in degrees of a NESTED HEALPix pixel."""
    ns = 1 << order
    face, ipf = divmod(pix, ns * ns)
    ix, iy = _compress(ipf), _compress(ipf >> 1)
    jr = JRLL[face] * ns - ix - iy - 1
    if jr < ns:
        nr, z, ks = jr, 1 - jr * jr / (3 * ns * ns), 0
    elif jr > 3 * ns:
        nr = 4 * ns - jr
        z, ks = -(1 - nr * nr / (3 * ns * ns)), 0
    else:
        nr, z, ks = ns, (2 * ns - jr) * 2 / (3 * ns), (jr - ns) & 1
    jp = (JPLL[face] * nr + ix - iy + 1 + ks) / 2
    if jp > 4 * ns:
        jp -= 4 * ns
    if jp < 1:
        jp += 4 * ns
    phi = (jp - (ks + 1) * 0.5) * (math.pi / 2 / nr)
    return math.degrees(phi), 90 - math.degrees(math.acos(z))


def galactic_b(ra, dec):
    ra, dec = math.radians(ra), math.radians(dec)
    rag, decg = math.radians(192.85948), math.radians(27.12825)
    return math.degrees(math.asin(math.sin(dec) * math.sin(decg) + math.cos(dec) * math.cos(decg) * math.cos(ra - rag)))


def ecliptic_b(ra, dec):
    e, ra, dec = math.radians(23.4392911), math.radians(ra), math.radians(dec)
    return math.degrees(math.asin(math.sin(dec) * math.cos(e) - math.cos(dec) * math.sin(e) * math.sin(ra)))


def main():
    out = sys.argv[1]
    rows = []
    for pix in PIXELS:
        ra, dec = pix2radec(5, pix)
        print(f"pixel {pix} ra={ra:.2f} dec={dec:.2f} b={galactic_b(ra, dec):.1f} beta={ecliptic_b(ra, dec):.1f}", file=sys.stderr)
    for year in YEARS:
        ydir = f"{ROOT}year{year}/"
        counts = {}
        for r in csv.DictReader(io.StringIO(curl(f"{BUCKET}{ydir}row-counts-per-partition.csv").decode())):
            counts[int(r["healpix_k5"])] = int(r["nrows"])
        for pix in PIXELS:
            prefix = f"{ydir}neowiser-healpix_k5-year{year}.parquet/healpix_k0={pix >> 10}/healpix_k5={pix}/"
            xml = curl(f"{BUCKET}?list-type=2&prefix={prefix}").decode()
            objs = re.findall(r"<Key>([^<]+)</Key>.*?<ETag>([^<]+)</ETag>.*?<Size>(\d+)</Size>", xml)
            objs = [(k, e.replace("&quot;", "").strip('"'), int(s)) for k, e, s in objs]
            if len(objs) != 1 or not objs[0][0].endswith("/part0.snappy.parquet"):
                raise SystemExit(f"year{year} pixel {pix}: expected a single part0 file, got {objs}")
            key, etag, size = objs[0]
            url = BUCKET + key
            flen = neopq.footer_length(curl(url, "-8"))
            tail = curl(url, f"-{flen + 8}")
            meta = neopq.read_footer(tail)
            if neopq.schema_leaves(meta).get(COLUMN) != (neopq.DOUBLE, 1):
                raise SystemExit(f"year{year} pixel {pix}: {COLUMN} is not an optional DOUBLE")
            if meta[3] != counts.get(pix):
                raise SystemExit(f"year{year} pixel {pix}: footer rows {meta[3]} != row-counts csv {counts.get(pix)}")
            rgs = neopq.column_chunks(meta, [COLUMN])
            if len(rgs) != 1:
                raise SystemExit(f"year{year} pixel {pix}: {len(rgs)} row groups")
            info = rgs[0][1][COLUMN]
            stats = neopq.column_statistics(meta, COLUMN)
            rows.append((year, pix, key, size, etag, flen, hashlib.sha256(tail).hexdigest(), meta[3],
                         info["start"], info["length"], info["uncompressed"], stats["null_count"]))
            print(f"year{year} pixel {pix} rows={meta[3]} chunk={info['length']} nulls={stats['null_count']}", file=sys.stderr)
    with open(out, "w") as fh:
        fh.write("# year\tpixel\tkey\tsize\tetag\tfooter_len\tfooter_sha256\tnum_rows\tchunk_start\tchunk_len\tchunk_uncompressed\tnull_count\n")
        for r in rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    print(f"pinned {len(rows)} files, chunk bytes {sum(r[9] for r in rows)}, footer bytes {sum(r[5] + 8 for r in rows)}, "
          f"rows {sum(r[7] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
