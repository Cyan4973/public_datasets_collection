#!/usr/bin/env python3
"""Author-time selection of the pinned MMS1 FPI DES fast-survey segment files.

Used only by discover.sh (network I/O is done there with curl).

  candidates <listing_dir> <out.tsv>
      Parse the S3 ListObjectsV2 pages (list_<year>_<page>.xml), keep v3.4.0
      keys of the selected years whose segment has no other version on S3 and
      whose size is within [MIN_SIZE, MAX_SIZE]; write key/size/etag/lastmod.

  select <candidates.tsv> <prefix_dir> <out sources.tsv>
      For every candidate, parse the first PREFIX bytes (CDR, GDR, zVDR chain)
      to read MaxRec of mms1_des_dist_fast and require dtype FLOAT, dims
      [32,16,32], GZIP flag, and size/(MaxRec+1) >= MIN_BYTES_PER_RECORD
      (real fast-survey distributions are nearly incompressible, about
      85-140 KB per record for dist + disterr; empty or all-zero segments
      shrink to 2-7 KB per record). Then pick PER_YEAR files per year evenly spaced in time.
"""

from __future__ import annotations

import collections
import re
import struct
import sys
from pathlib import Path

YEARS = ["2015", "2016", "2017", "2019", "2020", "2021", "2022", "2023", "2024"]
VERSION = "3.4.0"
MIN_SIZE = 8_000_000
MAX_SIZE = 15_000_000
MIN_BYTES_PER_RECORD = 40_000
PER_YEAR = 6
VAR = "mms1_des_dist_fast"
# Standard-range FPI DES fast-survey energy tables (about 6.5 eV-27.5 keV, or
# 11.7 eV-25.9 keV for 0-2). The low-energy table energies_des_12-14.txt
# (4.4-868 eV) is a separate regime and is excluded, as are correction tables
# with a mask (e.g. *_e10mask_*, which fills energy step 10 in every record).
ALLOWED_ENERGY_TABLES = {"energies_des_0-2.txt", "energies_des_3-5.txt", "energies_des_15-17.txt"}
KEY_RE = re.compile(
    r"^spdf/cdaweb/data/mms/mms1/fpi/fast/l2/des-dist/(\d{4})/(\d{2})/"
    r"mms1_fpi_fast_l2_des-dist_(\d{14})_v(\d+\.\d+\.\d+)\.cdf$")


def parse_listings(listing_dir: Path):
    rows = []
    for p in sorted(listing_dir.glob("list_*.xml")):
        t = p.read_text()
        if "<ListBucketResult" not in t:
            raise SystemExit(f"{p}: not an S3 ListBucketResult page")
        for m in re.finditer(r"<Contents>(.*?)</Contents>", t, re.S):
            c = m.group(1)
            key = re.search(r"<Key>(.*?)</Key>", c).group(1)
            size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
            etag = re.search(r"<ETag>(.*?)</ETag>", c).group(1).replace("&quot;", "").strip('"')
            lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
            rows.append((key, size, etag, lm))
    return rows


def cmd_candidates(listing_dir: str, out: str) -> None:
    rows = parse_listings(Path(listing_dir))
    versions = collections.defaultdict(set)
    for key, *_ in rows:
        m = KEY_RE.match(key)
        if m:
            versions[m.group(3)].add(m.group(4))
    keep = []
    for key, size, etag, lm in rows:
        m = KEY_RE.match(key)
        if not m:
            continue
        year, _mon, seg, ver = m.groups()
        if year not in YEARS or ver != VERSION or versions[seg] != {VERSION}:
            continue
        if not seg.startswith(year):
            continue
        if MIN_SIZE <= size <= MAX_SIZE:
            keep.append((seg, year, key, size, etag, lm))
    keep.sort()
    with open(out, "w") as f:
        f.write("segment\tyear\tkey\tsize_bytes\tetag\tlast_modified\n")
        for r in keep:
            f.write("\t".join(map(str, r)) + "\n")
    print(f"listed {len(rows)} objects; {len(keep)} candidates", file=sys.stderr)
    for y in YEARS:
        print(f"  {y}: {sum(1 for r in keep if r[1] == y)}", file=sys.stderr)


def header_dist(prefix: bytes):
    """(dtype, dims, flags, max_rec) of VAR from a file prefix, or raise."""
    def rec(off):
        if off + 12 > len(prefix):
            raise ValueError(f"record at {off} beyond prefix")
        return struct.unpack(">qi", prefix[off:off + 12])

    if prefix[:8] != bytes.fromhex("cdf300010000ffff"):
        raise ValueError("not an uncompressed CDF v3")
    rs, rt = rec(8)
    if rt != 1:
        raise ValueError("no CDR")
    gdr, _ver, _rel, enc, _flags = struct.unpack(">qiiii", prefix[20:44])
    if enc != 6:
        raise ValueError(f"encoding {enc}")
    rs, rt = rec(gdr)
    if rt != 2:
        raise ValueError("no GDR")
    (_rh, zh) = struct.unpack(">qq", prefix[gdr + 12:gdr + 28])
    off = zh
    while off:
        rs, rt = rec(off)
        if rt != 8 or off + rs > len(prefix):
            raise ValueError(f"zVDR at {off} beyond prefix or bad type")
        raw = prefix[off + 12:off + rs]
        nxt, dtype, max_rec, _vh, _vt, flags = struct.unpack_from(">qiiqqi", raw, 0)
        p = 8 + 4 + 4 + 8 + 8 + 4 + 4 + 12 + 20
        name = raw[p:p + 256].split(b"\x00", 1)[0].decode("ascii", "replace")
        p += 256
        (nd,) = struct.unpack_from(">i", raw, p)
        dims = list(struct.unpack_from(f">{nd}i", raw, p + 4))
        if name == VAR:
            return dtype, dims, flags, max_rec
        off = nxt
    raise ValueError(f"{VAR} not found")


def global_strings(prefix: bytes, names: set[str]) -> dict[str, list[str]]:
    """Character values of the named global attributes, from a file prefix.

    Walks GDR -> ADR chain; for each global-scope ADR (scope 1 or 3) whose name
    is wanted, walks its gEntry AEDR chain (record type 5). Raises if a record
    needed for a wanted attribute lies beyond the prefix or is malformed."""
    def rec(off, rtype):
        if off < 8 or off + 12 > len(prefix):
            raise ValueError(f"record at {off} beyond prefix")
        rs, rt = struct.unpack(">qi", prefix[off:off + 12])
        if rt != rtype or rs < 12 or off + rs > len(prefix):
            raise ValueError(f"record at {off}: type {rt} size {rs} (want type {rtype} in prefix)")
        return prefix[off + 12:off + rs]

    gdr = struct.unpack(">q", prefix[20:28])[0]
    graw = rec(gdr, 2)
    adr_head = struct.unpack_from(">q", graw, 16)[0]
    num_attr = struct.unpack_from(">i", graw, 36)[0]
    out: dict[str, list[str]] = {}
    off, seen = adr_head, 0
    while off and set(out) != names:
        seen += 1
        if seen > num_attr:
            raise ValueError("ADR chain longer than GDR NumAttr")
        raw = rec(off, 4)
        nxt, agr_head, scope = struct.unpack_from(">qqi", raw, 0)
        name = raw[56:56 + 256].split(b"\x00", 1)[0].decode("ascii", "replace")
        if scope in (1, 3) and name in names:
            vals, e = [], agr_head
            while e:
                eraw = rec(e, 5)
                enext, _anum, dtype, _num, nelems = struct.unpack_from(">qiiii", eraw, 0)
                if dtype not in (51, 52):
                    raise ValueError(f"global {name}: dtype {dtype}, expected CDF_CHAR/UCHAR")
                vals.append(eraw[44:44 + nelems].split(b"\x00", 1)[0].decode("ascii", "replace"))
                e = enext
            out[name] = vals
        off = nxt
    missing = names - set(out)
    if missing:
        raise ValueError(f"global attributes {sorted(missing)} not found")
    return out


def table_reason(energy_table: list[str], correction_table: list[str]) -> str | None:
    """Why a file's FPI tables make it ineligible (None if eligible)."""
    if len(energy_table) != 1 or energy_table[0] not in ALLOWED_ENERGY_TABLES:
        return f"energy table {energy_table}"
    if len(correction_table) != 1 or "mask" in correction_table[0]:
        return f"correction table {correction_table}"
    return None


def cmd_select(cands: str, prefix_dir: str, out: str) -> None:
    lines = Path(cands).read_text().splitlines()[1:]
    by_year = collections.defaultdict(list)
    rejected = collections.Counter()
    tables: dict[str, tuple[str, str]] = {}
    for ln in lines:
        seg, year, key, size, etag, lm = ln.split("\t")
        size = int(size)
        p = Path(prefix_dir) / (seg + ".bin")
        try:
            prefix = p.read_bytes()
            dtype, dims, flags, max_rec = header_dist(prefix)
            ga = global_strings(prefix, {"Energy_table_name", "Correction_table_name"})
        except (OSError, ValueError, struct.error) as exc:
            print(f"  skip {seg}: {exc}", file=sys.stderr)
            rejected["header"] += 1
            continue
        if dtype != 21 or dims != [32, 16, 32] or not flags & 4 or max_rec < 0:
            rejected["schema"] += 1
            continue
        nrec = max_rec + 1
        if size / nrec < MIN_BYTES_PER_RECORD:
            print(f"  skip {seg}: {size / nrec:.0f} bytes/record ({nrec} records)", file=sys.stderr)
            rejected["low_bytes_per_record"] += 1
            continue
        why = table_reason(ga["Energy_table_name"], ga["Correction_table_name"])
        if why:
            print(f"  skip {seg}: {why}", file=sys.stderr)
            rejected["energy_table" if why.startswith("energy") else "mask_correction_table"] += 1
            continue
        tables[seg] = (ga["Energy_table_name"][0], ga["Correction_table_name"][0])
        by_year[year].append((seg, year, key, size, etag, lm, nrec))
    chosen = []
    for y in YEARS:
        c = sorted(by_year[y])
        n = len(c)
        if n <= PER_YEAR:
            print(f"  year {y}: only {n} eligible candidates, taking all", file=sys.stderr)
            chosen += c
            continue
        chosen += [c[(2 * k + 1) * n // (2 * PER_YEAR)] for k in range(PER_YEAR)]
    eligible = sum(len(v) for v in by_year.values())
    print(f"{len(lines)} candidates, {eligible} eligible", file=sys.stderr)
    for y in YEARS:
        print(f"  {y}: {len(by_year[y])} eligible", file=sys.stderr)
    for r in chosen:
        print(f"  chosen {r[0]} {r[6]} records {r[3]} bytes {tables[r[0]][0]} {tables[r[0]][1]}",
              file=sys.stderr)
    with open(out, "w") as f:
        f.write("segment\tyear\tkey\tsize_bytes\tetag\tlast_modified\tdist_records\n")
        for r in chosen:
            f.write("\t".join(map(str, r)) + "\n")
    tot = sum(r[3] for r in chosen)
    prim = sum(r[6] for r in chosen) * 16384 * 4
    print(f"rejected {dict(rejected)}; chosen {len(chosen)} files, {tot} bytes, "
          f"primary {prim} bytes", file=sys.stderr)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "candidates":
        cmd_candidates(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 5 and sys.argv[1] == "select":
        cmd_select(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        raise SystemExit(__doc__)
