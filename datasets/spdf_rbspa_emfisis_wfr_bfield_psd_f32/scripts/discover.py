#!/usr/bin/env python3
"""Authoring helper for discover.sh: parse S3 ListObjectsV2 pages of the
RBSP-A EMFISIS WFR L2 spectral-matrix-diagonal prefix (one page per year) and
write sources.tsv.

  eligible --pages P... --out KEYS
      write the keys passing the file-name filters below (one per line);
      discover.sh then fetches the first 64 KiB of each (CDF header + global
      attribute chain) into a heads directory.

  select --pages P... --count N --out TSV
      keep keys rbsp-a_wfr-spectral-matrix-diagonal_emfisis-l2_YYYYMMDD_vX.Y.Z.cdf
      whose file-name version is exactly v1.6.4 and whose size is 15,000,000..20,000,000 bytes
      (complete 6 s survey days; excludes short partial days and the rare
      double-size files), AND whose in-file global attributes (read from the
      64 KiB head in --heads) say Data_version '1.6.4' and Software_used
      'wfr_spectra_calibrator.pro, version1.2.1'. The file-name version alone
      is not enough: v1.6.4-named files dated 2015-10..2016-03 carry
      Data_version '1.1.3' and no Software_used (older processing chain), and
      a few carry Data_version '1.6.5'. Then, for k = 0..N-1, take the eligible day nearest
      to the date first + (k + 0.5) * (last - first) / N (ties -> earlier
      day; a day is never taken twice: the next-nearest unused day is used).
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

PREFIX = "spdf/cdaweb/data/rbsp/rbspa/l2/emfisis/wfr/spectral-matrix-diagonal/"
KEY_RE = re.compile(re.escape(PREFIX)
                    + r"(\d{4})/rbsp-a_wfr-spectral-matrix-diagonal_emfisis-l2_(\d{8})_(v\d+\.\d+\.\d+)\.cdf$")
VERSION = "v1.6.4"
MIN_SIZE, MAX_SIZE = 15_000_000, 20_000_000
CALIBRATOR = "wfr_spectra_calibrator.pro, version1.2.1"
HEAD_BYTES = 65536


def head_global_attributes(raw: bytes) -> dict[str, list]:
    """Global attributes from a CDF v3 file prefix (CDR -> GDR -> ADR chain).

    Uses cdf3's record and entry readers on a zero-padded image; variable
    descriptors (which lie beyond the prefix) are not touched."""
    if raw[:8] != bytes.fromhex("cdf300010000ffff"):
        raise SystemExit("head is not an uncompressed CDF v3 file")
    c = cdf3.CDF.__new__(cdf3.CDF)
    c.image = raw + bytes(64 * 1024 * 1024 - len(raw))
    c.container = {}
    c._record(8, cdf3.CDR)
    gdr, encoding = struct.unpack_from(">q", c.image, 20)[0], struct.unpack_from(">i", c.image, 36)[0]
    c.byte_order = ">" if encoding in cdf3.BIG_ENDIAN_ENCODINGS else "<"
    c._record(gdr, cdf3.GDR)
    adr = struct.unpack_from(">qiqqqq", c.image, gdr)[4]
    out: dict[str, list] = {}
    seen = set()
    while adr:
        if adr in seen or adr + 324 > len(raw):
            raise SystemExit("ADR chain loops or leaves the head prefix")
        seen.add(adr)
        c._record(adr, cdf3.ADR)
        (_, _, nxt, agr, scope) = struct.unpack_from(">qiqqi", c.image, adr)
        name = cdf3._cstr(c.image[adr + 68 : adr + 68 + 256])
        if scope in (1, 3):
            out[name] = [v for _n, v in c._entries(agr, cdf3.AGREDR)]
        adr = nxt
    return out


def contents(text: str):
    for c in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = html.unescape(re.search(r"<Key>(.*?)</Key>", c).group(1))
        size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
        etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", c).group(1)).strip('"')
        lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
        yield key, size, etag, lm


def parse_day(day: str) -> dt.date:
    return dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--pages", nargs="+", required=True)
    s.add_argument("--heads", required=True)
    s.add_argument("--count", type=int, required=True)
    s.add_argument("--out", required=True)
    e = sub.add_parser("eligible")
    e.add_argument("--pages", nargs="+", required=True)
    e.add_argument("--out", required=True)
    a = ap.parse_args()
    days: dict[str, tuple] = {}
    total = 0
    for p in a.pages:
        text = Path(p).read_text()
        if "<IsTruncated>false</IsTruncated>" not in text:
            raise SystemExit(f"{p}: listing page is truncated; paginate")
        for key, size, etag, lm in contents(text):
            total += 1
            m = KEY_RE.match(key)
            if not m:
                raise SystemExit(f"unexpected key {key}")
            year, day, version = m.groups()
            if day[:4] != year:
                raise SystemExit(f"key {key} in wrong year directory")
            if not re.fullmatch(r"[0-9a-f]{32}(-\d+)?", etag):
                raise SystemExit(f"unexpected ETag {etag} for {key}")
            if day in days:
                raise SystemExit(f"two keys for {day}")
            days[day] = (day, version, key, size, etag, lm)
    eligible = [days[d] for d in sorted(days)
                if days[d][1] == VERSION and MIN_SIZE <= days[d][3] <= MAX_SIZE]
    if a.cmd == "eligible":
        with open(a.out, "w") as f:
            f.write("".join(row[2] + "\n" for row in eligible))
        print(f"{len(eligible)} name-eligible keys", file=sys.stderr)
        return 0
    by_internal: dict[str, int] = {}
    kept = []
    for row in eligible:
        head = Path(a.heads) / row[2].rsplit("/", 1)[1]
        raw = head.read_bytes()
        if len(raw) != HEAD_BYTES:
            raise SystemExit(f"{head}: expected {HEAD_BYTES} bytes")
        ga = head_global_attributes(raw)
        lfid = [x.lower() for x in ga.get("Logical_file_id", [])]
        if lfid != [row[2].rsplit("/", 1)[1]]:
            raise SystemExit(f"{head}: Logical_file_id {lfid}")
        tag = f"{ga.get('Data_version')}/{CALIBRATOR in ga.get('Software_used', [])}"
        by_internal[tag] = by_internal.get(tag, 0) + 1
        if ga.get("Data_version") == [VERSION[1:]] and CALIBRATOR in ga.get("Software_used", []):
            kept.append(row)
    print(f"in-file Data_version/calibrator among name-eligible days: {by_internal}", file=sys.stderr)
    eligible = kept
    if len(eligible) < a.count:
        raise SystemExit(f"only {len(eligible)} eligible days")
    first, last = parse_day(eligible[0][0]), parse_day(eligible[-1][0])
    span = (last - first).days
    used: set[str] = set()
    chosen = []
    for k in range(a.count):
        target = first + dt.timedelta(days=(k + 0.5) * span / a.count)
        best = min((row for row in eligible if row[0] not in used),
                   key=lambda row: (abs((parse_day(row[0]) - target).days), row[0]))
        used.add(best[0])
        chosen.append(best)
    chosen.sort()
    with open(a.out, "w") as f:
        f.write("date\tversion\tkey\tsize_bytes\ts3_etag\tlast_modified\n")
        for row in chosen:
            f.write("\t".join(str(x) for x in row) + "\n")
    print(f"listed {total} keys, {len(days)} days, {len(eligible)} eligible ({VERSION} in name and header, "
          f"{MIN_SIZE}..{MAX_SIZE} B, {eligible[0][0]}..{eligible[-1][0]}); selected {a.count}, "
          f"{sum(r[3] for r in chosen)} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
