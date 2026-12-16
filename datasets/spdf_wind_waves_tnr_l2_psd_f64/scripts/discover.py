#!/usr/bin/env python3
"""Authoring helper for discover.sh (metadata only): choose the pinned
Wind/WAVES TNR L2 days and write sources.tsv.

  candidates --pages P... --count N --per-target K --out KEYS
      Parse the S3 ListObjectsV2 pages (one per year directory) of
      spdf/cdaweb/data/wind/waves/tnr_l2/, keep keys
      wi_l2_wav_tnr_YYYYMMDD_vNN.cdf whose size is in [SIZE_MIN, SIZE_MAX]
      (excludes truncated days and the ~2x larger 2.2 s cadence days of the
      early mission), place N targets evenly over the listed date span
      (target_k = first + (k + 0.5) * span / N) and write, for every target,
      the K size-eligible keys nearest in date (ties -> earlier day). discover.sh
      then fetches the first 64 KiB of each (CDR, GDR, global attributes and
      the first zVDRs, including Epoch).

  select --pages P... --heads DIR --count N --per-target K --out TSV
      For every target in order, take the first of its K candidates (nearest
      first) that is not already taken and whose 64 KiB head shows
        * Logical_file_id == file stem, Logical_source WI_L2_WAV_TNR,
          Descriptor wav_tnr, Data_version == the file-name version digits,
        * MODS == the two pipeline entries of the 2025 GSFC reprocessing
          (identical code path for every pinned file),
        * Epoch (CDF_TIME_TT2000) MaxRec+1 in [REC_MIN, REC_MAX], i.e. a
          (nearly) complete day at the 4.4 s TNR cadence.
      MODE/ANT_A and the cadence itself are checked again on the full file by
      the build (days failing them are skipped and recorded, never mixed).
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

PREFIX = "spdf/cdaweb/data/wind/waves/tnr_l2/"
KEY_RE = re.compile(re.escape(PREFIX) + r"(\d{4})/wi_l2_wav_tnr_(\d{8})_v(\d{2})\.cdf$")
SIZE_MIN, SIZE_MAX = 3_500_000, 12_000_000
REC_MIN, REC_MAX = 17_000, 20_000
HEAD_BYTES = 65536
MODS = [
    "2025-09-09: Coded by Vratislav Krupar (vratislav.krupar@nasa.gov)",
    "2025-11-14: Updated for ISTP: MODE/ANT FORMAT & FORM_PTR; FREQ_LABEL in Hz; Parents attribute.",
]


def contents(text: str):
    for c in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = html.unescape(re.search(r"<Key>(.*?)</Key>", c).group(1))
        size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
        etag = html.unescape(re.search(r"<ETag>(.*?)</ETag>", c).group(1)).strip('"')
        lm = re.search(r"<LastModified>(.*?)</LastModified>", c).group(1)
        yield key, size, etag, lm


def parse_day(day: str) -> dt.date:
    return dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))


def load_listing(pages: list[str]) -> list[tuple]:
    days: dict[str, tuple] = {}
    for p in pages:
        text = Path(p).read_text()
        if "<IsTruncated>false</IsTruncated>" not in text:
            raise SystemExit(f"{p}: listing page is truncated; paginate")
        for key, size, etag, lm in contents(text):
            m = KEY_RE.match(key)
            if not m:
                raise SystemExit(f"unexpected key {key}")
            year, day, ver = m.groups()
            if day[:4] != year:
                raise SystemExit(f"key {key} in wrong year directory")
            if not re.fullmatch(r"[0-9a-f]{32}", etag):
                raise SystemExit(f"unexpected (multipart?) ETag {etag} for {key}")
            if day in days:
                raise SystemExit(f"two keys for {day}")
            days[day] = (day, "v" + ver, key, size, etag, lm)
    return [days[d] for d in sorted(days)]


def targets(listing: list[tuple], count: int, per_target: int) -> list[list[tuple]]:
    first, last = parse_day(listing[0][0]), parse_day(listing[-1][0])
    span = (last - first).days
    eligible = [r for r in listing if SIZE_MIN <= r[3] <= SIZE_MAX]
    out = []
    for k in range(count):
        t = first + dt.timedelta(days=(k + 0.5) * span / count)
        ranked = sorted(eligible, key=lambda r: (abs((parse_day(r[0]) - t).days), r[0]))
        out.append(ranked[:per_target])
    return out


def head_facts(raw: bytes) -> dict:
    """Global attributes and Epoch MaxRec from a CDF v3 file prefix."""
    if raw[:8] != bytes.fromhex("cdf300010000ffff"):
        raise SystemExit("head is not an uncompressed CDF v3 file")
    c = cdf3.CDF.__new__(cdf3.CDF)
    c.image = raw
    c.container = {}
    c._record(8, cdf3.CDR)
    gdr = struct.unpack_from(">q", raw, 20)[0]
    encoding = struct.unpack_from(">i", raw, 36)[0]
    if encoding != 6:
        raise SystemExit(f"encoding {encoding} is not IBMPC")
    c.byte_order = "<"
    c._record(gdr, cdf3.GDR)
    _, _, _rvdr, zvdr, adr = struct.unpack_from(">qiqqq", raw, gdr)
    ga: dict[str, list] = {}
    seen = set()
    while adr:
        if adr in seen or adr + 324 > len(raw):
            raise SystemExit("ADR chain loops or leaves the head prefix")
        seen.add(adr)
        c._record(adr, cdf3.ADR)
        (_, _, nxt, agr, scope) = struct.unpack_from(">qiqqi", raw, adr)
        name = cdf3._cstr(raw[adr + 68: adr + 68 + 256])
        if scope not in (1, 3):
            break  # global ADRs precede the variable-scope ADRs in these files
        ga[name] = [v for _n, v in c._entries(agr, cdf3.AGREDR)]
        adr = nxt
    epoch_rec = None
    off = zvdr
    while off and off + 344 <= len(raw):
        (_, _, nxt, dtype, max_rec) = struct.unpack_from(">qiqii", raw, off)
        name = cdf3._cstr(raw[off + 84: off + 84 + 256])
        if name == "Epoch":
            if dtype != 33:
                raise SystemExit("Epoch is not CDF_TIME_TT2000")
            epoch_rec = max_rec + 1
            break
        off = nxt
    return {"ga": ga, "records": epoch_rec}


def head_ok(row: tuple, heads: Path) -> tuple[bool, str]:
    raw = (heads / row[2].rsplit("/", 1)[1]).read_bytes()
    if len(raw) != HEAD_BYTES:
        raise SystemExit(f"head of {row[2]} has {len(raw)} bytes")
    f = head_facts(raw)
    ga = f["ga"]
    stem = row[2].rsplit("/", 1)[1][:-4]
    checks = [
        (ga.get("Logical_file_id") == [stem], "Logical_file_id"),
        (ga.get("Logical_source") == ["WI_L2_WAV_TNR"], "Logical_source"),
        (ga.get("Descriptor") == ["wav_tnr"], "Descriptor"),
        (ga.get("Data_version") == [row[1][1:]], "Data_version"),
        (ga.get("MODS") == MODS, "MODS"),
        (f["records"] is not None and REC_MIN <= f["records"] <= REC_MAX, f"records={f['records']}"),
    ]
    for ok, what in checks:
        if not ok:
            return False, what
    return True, f"records={f['records']}"


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("candidates", "select"):
        s = sub.add_parser(name)
        s.add_argument("--pages", nargs="+", required=True)
        s.add_argument("--count", type=int, required=True)
        s.add_argument("--per-target", type=int, required=True)
        s.add_argument("--out", required=True)
        if name == "select":
            s.add_argument("--heads", required=True)
    a = ap.parse_args()
    listing = load_listing(a.pages)
    groups = targets(listing, a.count, a.per_target)
    if a.cmd == "candidates":
        keys = sorted({r[2] for g in groups for r in g})
        Path(a.out).write_text("".join(k + "\n" for k in keys))
        print(f"listed {len(listing)} days {listing[0][0]}..{listing[-1][0]}; "
              f"{len(keys)} candidate keys for {a.count} targets", file=sys.stderr)
        return 0
    used: set[str] = set()
    chosen = []
    for k, group in enumerate(groups):
        pick = None
        for row in group:
            if row[0] in used:
                continue
            ok, why = head_ok(row, Path(a.heads))
            print(f"target {k}: {row[0]} {row[1]} {row[3]} B -> {'OK' if ok else 'reject'} ({why})",
                  file=sys.stderr)
            if ok:
                pick = row
                break
        if pick is None:
            print(f"target {k}: no eligible candidate among {len(group)}; skipped", file=sys.stderr)
            continue
        used.add(pick[0])
        chosen.append(pick)
    chosen.sort()
    with open(a.out, "w") as fh:
        fh.write("date\tversion\tkey\tsize_bytes\ts3_etag\tlast_modified\n")
        for row in chosen:
            fh.write("\t".join(str(x) for x in row) + "\n")
    print(f"selected {len(chosen)} of {a.count} targets, {sum(r[3] for r in chosen)} bytes", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
