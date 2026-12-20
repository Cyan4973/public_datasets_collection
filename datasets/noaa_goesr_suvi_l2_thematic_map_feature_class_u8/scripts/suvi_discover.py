#!/usr/bin/env python3
"""Resolve and pin the SUVI L2 thematic maps used by this recipe (metadata only).

Network I/O goes through curl (subprocess): S3 ListObjectsV2 day listings with
continuation tokens, then one 11,520-byte range GET per examined candidate to
read the primary FITS header. No whole file is downloaded.

Selection rule (fixed calendar):
  satellites GOES-16, GOES-18, GOES-19 (GOES-17 has no suvi-l2-thmap product);
  selection days = 2021-01-01 + 15*k days, k = 0.. while day <= CUTOFF;
  per satellite and selection day: list the day directory, keep keys matching
  (dr|dn)_suvi-l2-thmap_g<SAT>_s<start>Z_e<end>Z_v<ver>.fits, group by start
  time, prefer the 'dn_' file (DATA_SRC 'Non-Realtime', NCEI science run) and
  fall back to 'dr_' (DATA_SRC 'Realtime'), highest version within a prefix
  (on 2026-12-20 no selection day held both prefixes, so the preference did
  not affect the pinned set), then take the first start time >= 12:00:00 UTC whose object size is
  1,653,120 bytes and whose primary header reads BITPIX=8, NAXIS1=NAXIS2=1280,
  EMPTY=F, DEGRADED=F, ECLIPSE=0, INST_ID matching the satellite and DATE-BEG
  matching the file name (at most 15 candidates examined per day).
  Days without a listing (outside the satellite's coverage) are skipped.
Writes sources.tsv (one row per pinned map) to --out; logs to stderr.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET

sys.dont_write_bytecode = True  # python3 -I ignores PYTHONDONTWRITEBYTECODE
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suvi_fits as S  # noqa: E402

BUCKET = "https://archive.data.noaa.gov/satellite-spaceweather"
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
SATS = ["16", "18", "19"]
ANCHOR = dt.date(2021, 1, 1)
STEP = 15
CUTOFF = dt.date(2026, 12, 15)
MAX_CANDIDATES = 15
HDR_BYTES = 4 * S.BLOCK


def curl(args: list[str]) -> bytes:
    cmd = ["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "5",
           "--retry-delay", "3", "--connect-timeout", "30", "--max-time", "120"] + args
    return subprocess.run(cmd, check=True, stdout=subprocess.PIPE).stdout


def list_prefix(prefix: str) -> list[dict]:
    out, token = [], None
    while True:
        q = {"list-type": "2", "prefix": prefix}
        if token:
            q["continuation-token"] = token
        root = ET.fromstring(curl([BUCKET + "?" + urllib.parse.urlencode(q)]))
        for c in root.findall(NS + "Contents"):
            out.append({
                "key": c.findtext(NS + "Key"),
                "etag": c.findtext(NS + "ETag").strip('"'),
                "size": int(c.findtext(NS + "Size")),
                "last_modified": c.findtext(NS + "LastModified"),
            })
        token = root.findtext(NS + "NextContinuationToken")
        if root.findtext(NS + "IsTruncated") != "true" or not token:
            return out


def vkey(ver: str) -> tuple:
    return tuple(int(x) for x in ver.split("-"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    days = []
    d = ANCHOR
    while d <= CUTOFF:
        days.append(d)
        d += dt.timedelta(days=STEP)
    cols = ["satellite", "day", "start", "prefix", "version", "filename", "key", "url", "size_bytes",
            "etag_md5", "last_modified", "inst_id", "orb_slot", "data_src", "candidates_examined"]
    rows = []
    with tempfile.TemporaryDirectory(prefix="suvi_discover.") as work:
        hdr_path = os.path.join(work, "hdr.bin")
        for sat in SATS:
            for day in days:
                prefix = f"GOES-R/GOES-{sat}/SUVI/suvi-l2-thmap/{day:%Y/%m/%d}/"
                objs = list_prefix(prefix)
                if not objs:
                    print(f"G{sat} {day}: no listing (outside coverage)", file=sys.stderr)
                    continue
                by_start: dict = {}
                for o in objs:
                    name = o["key"].rsplit("/", 1)[1]
                    m = S.KEY_RE.match(name)
                    if not m or m.group(2) != sat or not m.group(3).startswith(f"{day:%Y%m%d}"):
                        continue
                    o.update(prefix=m.group(1), start=m.group(3), version=m.group(5), filename=name)
                    by_start.setdefault(o["start"], []).append(o)
                starts = sorted(s for s in by_start if s[9:] >= "120000")
                chosen, examined = None, 0
                for start in starts[:MAX_CANDIDATES]:
                    examined += 1
                    cands = sorted(by_start[start], key=lambda o: (o["prefix"] != "dn", tuple(-x for x in vkey(o["version"]))))
                    o = cands[0]
                    if o["size"] != S.FILE_BYTES or "-" in o["etag"]:
                        print(f"G{sat} {day}: reject {o['filename']} size={o['size']} etag={o['etag']}", file=sys.stderr)
                        continue
                    url = f"{BUCKET}/{o['key']}"
                    with open(hdr_path, "wb") as fh:
                        fh.write(curl(["--range", f"0-{HDR_BYTES - 1}", url]))
                    try:
                        hdr, _ = S.read_header(open(hdr_path, "rb").read(), 0)
                        problems = []
                        if hdr.get("BITPIX") != 8 or hdr.get("NAXIS") != 2 or hdr.get("NAXIS1") != S.NAX or hdr.get("NAXIS2") != S.NAX:
                            problems.append("shape/bitpix")
                        if hdr.get("EMPTY") is not False or hdr.get("DEGRADED") is not False:
                            problems.append(f"EMPTY={hdr.get('EMPTY')} DEGRADED={hdr.get('DEGRADED')}")
                        if hdr.get("ECLIPSE") != 0:
                            problems.append(f"ECLIPSE={hdr.get('ECLIPSE')}")
                        S.expect_identity(hdr, sat, start)
                    except ValueError as exc:
                        problems = [str(exc)]
                    if problems:
                        print(f"G{sat} {day}: reject {o['filename']}: {'; '.join(problems)}", file=sys.stderr)
                        continue
                    chosen = (o, url, hdr)
                    break
                if not chosen:
                    print(f"G{sat} {day}: no valid map >= 12:00 UTC among {examined} candidates; day skipped", file=sys.stderr)
                    continue
                o, url, hdr = chosen
                rows.append([f"{sat}", f"{day}", o["start"], o["prefix"], o["version"], o["filename"], o["key"], url,
                             str(o["size"]), o["etag"], o["last_modified"], str(hdr.get("INST_ID")),
                             str(hdr.get("ORB_SLOT")), str(hdr.get("DATA_SRC")), str(examined)])
                print(f"G{sat} {day}: pinned {o['filename']} ({hdr.get('ORB_SLOT')}, {hdr.get('DATA_SRC')})", file=sys.stderr)
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in rows:
            fh.write("\t".join(x.replace("\t", " ") for x in r) + "\n")
    os.replace(tmp, args.out)
    per = {s: sum(1 for r in rows if r[0] == s) for s in SATS}
    print(f"wrote {args.out}: {len(rows)} maps {json.dumps(per)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
