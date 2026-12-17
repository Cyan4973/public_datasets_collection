#!/usr/bin/env python3
"""Author-time selection for cdaweb_mms1_hpca_brst_hplus_flux_f64.

Not part of the download/build/verify path.

  candidates <listing_dir> <candidates.tsv>
      Parse the S3 ListObjectsV2 pages of
      spdf/cdaweb/data/mms/mms1/hpca/brst/l2/ion/2017/01/, keep keys
      mms1_hpca_brst_l2_ion_<start>_v4.1.0.cdf whose burst start time exists in
      exactly one version on S3, sort by start time and keep every STRIDE-th
      one (list index i with i % STRIDE == OFFSET).
  select <candidates.tsv> <prefix_dir> <sources.tsv>
      Read MaxRec, data type, dims and compression of mms1_hpca_hplus_flux from
      the first 64 KiB of each chosen object (zVDR chain only) and write the
      pinned sources.tsv.
"""

from __future__ import annotations

import collections
import html
import re
import struct
import sys
from pathlib import Path

PREFIX = "spdf/cdaweb/data/mms/mms1/hpca/brst/l2/ion/2017/01/"
KEY_RE = re.compile(r"^" + re.escape(PREFIX) + r"mms1_hpca_brst_l2_ion_(\d{14})_v(\d+\.\d+\.\d+)\.cdf$")
VERSION = "4.1.0"
STRIDE = 6
OFFSET = 3
VAR = b"mms1_hpca_hplus_flux"
HEADER = ["start", "key", "size_bytes", "etag", "last_modified", "flux_records"]


def parse_listing(listing_dir: Path) -> list[dict]:
    rows = []
    for f in sorted(listing_dir.glob("*.xml")):
        t = f.read_text()
        if "<IsTruncated>" not in t:
            raise SystemExit(f"{f}: not an S3 ListObjectsV2 page")
        for c in re.findall(r"<Contents>(.*?)</Contents>", t, re.S):
            key = html.unescape(re.search(r"<Key>(.*?)</Key>", c).group(1))
            size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
            etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", c).group(1)).strip('"')
            lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
            rows.append({"key": key, "size_bytes": size, "etag": etag, "last_modified": lm})
    return rows


def cmd_candidates(listing_dir: Path, out: Path) -> None:
    rows = parse_listing(listing_dir)
    if len({r["key"] for r in rows}) != len(rows):
        raise SystemExit("duplicate keys across listing pages")
    parsed = []
    for r in rows:
        m = KEY_RE.match(r["key"])
        if not m:
            print(f"ignored non-matching key {r['key']}")
            continue
        parsed.append((m.group(1), m.group(2), r))
    versions = collections.Counter(v for _, v, _ in parsed)
    per_start = collections.Counter(s for s, _, _ in parsed)
    multi = sorted(s for s, c in per_start.items() if c > 1)
    cands = sorted((s, r) for s, v, r in parsed if v == VERSION and per_start[s] == 1)
    chosen = [c for i, c in enumerate(cands) if i % STRIDE == OFFSET]
    print(f"listed {len(rows)} keys; versions {dict(versions)}; starts with >1 version: {multi}; "
          f"eligible v{VERSION} {len(cands)} ({sum(r['size_bytes'] for _, r in cands)} B); "
          f"chosen {len(chosen)} ({sum(r['size_bytes'] for _, r in chosen)} B)")
    with open(out, "w") as f:
        f.write("start\tkey\tsize_bytes\tetag\tlast_modified\n")
        for s, r in chosen:
            f.write(f"{s}\t{r['key']}\t{r['size_bytes']}\t{r['etag']}\t{r['last_modified']}\n")


def prefix_var(buf: bytes, name: bytes) -> tuple[int, int, list[int], int]:
    """(data type, MaxRec, dims, zVDR flags) of zVariable `name` from a file
    prefix; raises if the zVDR chain leaves the prefix."""
    def be(fmt, off):
        if off < 0 or off + struct.calcsize(">" + fmt) > len(buf):
            raise SystemExit(f"prefix too short (need offset {off})")
        return struct.unpack_from(">" + fmt, buf, off)

    if buf[:8] != bytes.fromhex("cdf300010000ffff"):
        raise SystemExit("not an uncompressed CDF v3")
    gdr = be("q", 20)[0]
    off = be("q", gdr + 20)[0]
    seen = set()
    while off:
        if off in seen or be("i", off + 8)[0] != 8:
            raise SystemExit(f"bad zVDR at {off}")
        seen.add(off)
        nxt, dtype, maxrec = be("qii", off + 12)
        flags = be("i", off + 12 + 32)[0]
        vname = buf[off + 84:off + 84 + 256].split(b"\0", 1)[0]
        if vname == name:
            nd = be("i", off + 12 + 328)[0]
            return dtype, maxrec, list(be(f"{nd}i", off + 12 + 332)), flags
        off = nxt
    raise SystemExit(f"{name!r} not found in prefix")


def cmd_select(cands: Path, prefix_dir: Path, out: Path) -> None:
    lines = cands.read_text().splitlines()
    hdr = lines[0].split("\t")
    rows = []
    for ln in lines[1:]:
        r = dict(zip(hdr, ln.split("\t")))
        buf = (prefix_dir / f"{r['start']}.bin").read_bytes()
        dtype, maxrec, dims, flags = prefix_var(buf, VAR)
        if dtype != 22 or dims != [16, 63] or not flags & 1 or not flags & 4 or maxrec < 0:
            raise SystemExit(f"{r['key']}: dtype {dtype} dims {dims} flags {flags} maxrec {maxrec}")
        r["flux_records"] = str(maxrec + 1)
        rows.append(r)
    with open(out, "w") as f:
        f.write("\t".join(HEADER) + "\n")
        for r in rows:
            f.write("\t".join(r[k] for k in HEADER) + "\n")
    recs = [int(r["flux_records"]) for r in rows]
    print(f"wrote {out}: {len(rows)} files, {sum(int(r['size_bytes']) for r in rows)} bytes, "
          f"flux records {sum(recs)} (min {min(recs)}, max {max(recs)})")


def main() -> None:
    if len(sys.argv) == 4 and sys.argv[1] == "candidates":
        return cmd_candidates(Path(sys.argv[2]), Path(sys.argv[3]))
    if len(sys.argv) == 5 and sys.argv[1] == "select":
        return cmd_select(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
