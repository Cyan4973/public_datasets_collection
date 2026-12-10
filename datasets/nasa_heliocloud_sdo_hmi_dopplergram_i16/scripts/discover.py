#!/usr/bin/env python3
"""Authoring-time resolver for the SDO/HMI Dopplergram frame list (writes sources.tsv).

Network I/O goes through curl (subprocess) so the ~/.curlrc proxy applies.
For each target date (Jan 1 and Jul 1 of 2010-07-01 .. 2022-07-01) it lists the
day's V prefix in the anonymous NASA GSFC HelioCloud bucket with ListObjectsV2
(lexicographic order = time order, because keys embed THHMMSS), range-reads the
14,400-byte primary + BINTABLE header of each key in that order and selects the
first one that passes the header regime with QUALITY == 0: the 00:00:00 TAI slot
whenever it exists and is clean, otherwise the first clean V key listed that day.
Not run by download.sh or build.sh.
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
HEADER_BYTES = 14400
COLUMNS = ["date", "key", "filename", "size_bytes", "etag", "last_modified", "slot_rule",
           "t_rec", "t_obs", "instrume", "quality", "datavals", "missvals", "totvals",
           "rsun_obs", "obs_vr", "datamedn", "datamin", "datamax", "datasum", "checksum"]


def curl(url: str, rng: str | None = None) -> bytes:
    cmd = ["curl", "-sfL", "--max-time", "120", "--retry", "3", url]
    if rng:
        cmd[1:1] = ["-r", rng]
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def target_dates() -> list[str]:
    out = ["20100701"]
    for year in range(2011, 2023):
        out += [f"{year}0101", f"{year}0701"]
    return out


def resolve(date: str) -> dict:
    prefix = f"sdac/sdo/hmi/{date}/V/"
    xml = curl(f"{BUCKET}/?list-type=2&max-keys=1000&prefix={prefix}")
    root = ElementTree.fromstring(xml)
    items = []
    for c in root.findall("s3:Contents", NS):
        items.append({
            "key": c.findtext("s3:Key", namespaces=NS),
            "size": int(c.findtext("s3:Size", namespaces=NS)),
            "etag": c.findtext("s3:ETag", namespaces=NS).strip('"'),
            "lm": c.findtext("s3:LastModified", namespaces=NS),
        })
    pat = re.compile(rf"^{re.escape(prefix)}sdo_hmi_h2_{date}T(\d{{6}})_V_v1\.fits$")
    items = [it for it in items if pat.match(it["key"])]
    if not items:
        raise SystemExit(f"no V keys for {date}")
    items.sort(key=lambda it: it["key"])
    # Selection rule: walk the day's V keys in listed (= time) order and take the
    # first whose header passes the regime and has QUALITY == 0 (so the 00:00:00
    # slot whenever it exists and is clean). Give up after 10 keys.
    skipped = []
    for first in items[:10]:
        hdr = curl(f"{BUCKET}/{first['key']}", f"0-{HEADER_BYTES - 1}")
        _, table, _, _, data_off, _ = hmi_fits.hdu_layout(hdr)
        if data_off != HEADER_BYTES:
            raise SystemExit(f"{date}: data offset {data_off} != {HEADER_BYTES}")
        probs = hmi_fits.regime_problems(table)
        if probs:
            skipped.append(f"{first['key'].rsplit('_', 3)[-3]}:regime")
            continue
        if table["QUALITY"] != 0:
            skipped.append(f"{first['key'].rsplit('_', 3)[-3]}:QUALITY=0x{int(table['QUALITY']):x}")
            continue
        break
    else:
        raise SystemExit(f"{date}: no clean V frame among the first 10 keys ({skipped})")
    if first["key"].endswith(f"{date}T000000_V_v1.fits"):
        rule = "slot_000000"
    else:
        rule = "first_clean_listed(" + ",".join(skipped) + ")"
    fname = first["key"].rsplit("/", 1)[1]
    if table["FILENAME"].strip() != fname:
        raise SystemExit(f"{date}: FILENAME {table['FILENAME']} != {fname}")
    return {
        "date": date, "key": first["key"], "filename": fname, "size_bytes": first["size"],
        "etag": first["etag"], "last_modified": first["lm"], "slot_rule": rule,
        "t_rec": table["T_REC"], "t_obs": table["T_OBS"], "instrume": table["INSTRUME"],
        "quality": table["QUALITY"], "datavals": table["DATAVALS"], "missvals": table["MISSVALS"],
        "totvals": table["TOTVALS"], "rsun_obs": repr(float(table["RSUN_OBS"])),
        "obs_vr": repr(float(table["OBS_VR"])), "datamedn": repr(float(table["DATAMEDN"])),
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
        print(f"{date} {row['filename']} size={row['size_bytes']} q={row['quality']} rule={row['slot_rule']}",
              file=sys.stderr)
        rows.append(row)
    with open(args.out, "w", newline="") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(str(r[c]) for c in COLUMNS) + "\n")
    print(f"wrote {len(rows)} rows, {sum(r['size_bytes'] for r in rows)} bytes", file=sys.stderr)


if __name__ == "__main__":
    main()
