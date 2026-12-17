#!/usr/bin/env python3
"""Authoring-time resolver for the SDO/HMI Br frame list (writes sources.tsv).

Network I/O goes through curl (subprocess) so the ~/.curlrc proxy applies.
For each target date (1 January of 2011 .. 2023) it lists the day's B prefix
in the anonymous NASA GSFC HelioCloud bucket with ListObjectsV2, keeps only the
Br keys (sdo_hmi_h2_<date>T<HHMMSS>_Br_v1.fits; Bp, Bt and the *_err files are
ignored), sorts them by key (= T_REC order, since keys embed THHMMSS),
range-reads the 20,160-byte primary + BINTABLE header of each key in that
order and selects the first one that passes the header regime with
QUALITY == 0: the 00:00:00 TAI slot whenever it is clean, otherwise the
nearest later clean slot of the same day. Not run by download.sh or build.sh.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hmi_fits  # noqa: E402

BUCKET = "https://gov-nasa-hdrl-data1.s3.amazonaws.com"
NS = {"s3": "http://s3.amazonaws.com/doc/2006-03-01/"}
HEADER_BYTES = 20160
DATA_OFFSET = 17280
COLUMNS = ["date", "key", "filename", "size_bytes", "etag", "last_modified", "slot_rule",
           "hdr_filename", "t_rec", "t_obs", "instrume", "quality", "qual_me", "rsun_obs", "invnprcs",
           "datamedn", "datamin", "datamax", "datasum", "checksum"]


def curl(url: str, rng: str | None = None) -> bytes:
    cmd = ["curl", "-sfL", "--max-time", "120", "--retry", "3", url]
    if rng:
        cmd[1:1] = ["-r", rng]
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def target_dates() -> list[str]:
    return [f"{year}0101" for year in range(2011, 2024)]


def resolve(date: str) -> dict:
    prefix = f"sdac/sdo/hmi/{date}/B/"
    items = []
    token = None
    while True:
        url = f"{BUCKET}/?list-type=2&max-keys=1000&prefix={prefix}"
        if token:
            from urllib.parse import quote
            url += "&continuation-token=" + quote(token, safe="")
        root = ElementTree.fromstring(curl(url))
        for c in root.findall("s3:Contents", NS):
            items.append({
                "key": c.findtext("s3:Key", namespaces=NS),
                "size": int(c.findtext("s3:Size", namespaces=NS)),
                "etag": c.findtext("s3:ETag", namespaces=NS).strip('"'),
                "lm": c.findtext("s3:LastModified", namespaces=NS),
            })
        if root.findtext("s3:IsTruncated", namespaces=NS) != "true":
            break
        token = root.findtext("s3:NextContinuationToken", namespaces=NS)
    pat = re.compile(rf"^{re.escape(prefix)}sdo_hmi_h2_{date}T(\d{{6}})_Br_v1\.fits$")
    items = sorted((it for it in items if pat.match(it["key"])), key=lambda it: it["key"])
    if not items:
        raise SystemExit(f"no Br keys for {date}")
    skipped = []
    for first in items[:10]:
        hdr = curl(f"{BUCKET}/{first['key']}", f"0-{HEADER_BYTES - 1}")
        _, table, dups, comments, data_off, _ = hmi_fits.hdu_layout(hdr)
        slot = first["key"].rsplit("T", 1)[1][:6]
        if data_off != DATA_OFFSET:
            raise SystemExit(f"{date}: data offset {data_off} != {DATA_OFFSET}")
        if dups:
            raise SystemExit(f"{date}: duplicate keywords {dups}")
        probs = hmi_fits.regime_problems(table, comments)
        if probs:
            skipped.append(f"{slot}:regime")
            print(f"  {date} {slot} regime problems: {probs}", file=sys.stderr)
            continue
        if table["QUALITY"] != 0:
            skipped.append(f"{slot}:QUALITY=0x{int(table['QUALITY']):x}")
            continue
        break
    else:
        raise SystemExit(f"{date}: no clean Br frame among the first 10 keys ({skipped})")
    rule = "slot_000000" if not skipped else "first_clean_listed(" + ",".join(skipped) + ")"
    fname = first["key"].rsplit("/", 1)[1]
    if table["FILENAME"].strip().lower() != fname.lower():
        raise SystemExit(f"{date}: FILENAME {table['FILENAME']} != {fname}")
    return {
        "date": date, "key": first["key"], "filename": fname, "size_bytes": first["size"],
        "etag": first["etag"], "last_modified": first["lm"], "slot_rule": rule,
        "hdr_filename": table["FILENAME"].strip(), "t_rec": table["T_REC"], "t_obs": table["T_OBS"], "instrume": table["INSTRUME"],
        "quality": table["QUALITY"], "qual_me": table["QUAL_ME"],
        "rsun_obs": repr(float(table["RSUN_OBS"])), "invnprcs": table["INVNPRCS"],
        "datamedn": repr(float(table["DATAMEDN"])),
        "datamin": repr(float(table["DATAMIN"])), "datamax": repr(float(table["DATAMAX"])),
        "datasum": str(table["DATASUM"]).strip(), "checksum": str(table["CHECKSUM"]).strip(),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    rows = []
    for date in target_dates():
        row = resolve(date)
        print(f"{date} {row['filename']} size={row['size_bytes']} etag={row['etag']} q={row['quality']} "
              f"qme={row['qual_me']} rule={row['slot_rule']} min={row['datamin']} max={row['datamax']}",
              file=sys.stderr)
        rows.append(row)
    with open(args.out, "w", newline="") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]) for c in COLUMNS) + "\n")
    print(f"wrote {len(rows)} rows, {sum(r['size_bytes'] for r in rows)} bytes", file=sys.stderr)


if __name__ == "__main__":
    main()
