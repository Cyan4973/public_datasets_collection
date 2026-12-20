#!/usr/bin/env python3
"""Resolve the pinned file set (sources.tsv) for this recipe.

Used by discover.sh only (not by download/build/verify):
  discover.py select  <listing.xml>...           -> selected.tsv on stdout
  discover.py pin     <selected.tsv> <hdr_dir>   -> sources.tsv on stdout

Selection rule (deterministic, listing-only): keys of
spdf/cdaweb/data/reach/dosimeter/l1c/all/YYYY/ named
reach_all_l1c_prelim_YYYYMMDDt000000_v1.0.0.cdf (a file that starts at
00:00:00, i.e. a full UTC day) with object size >= 37,000,000 bytes (at least
~30 reporting sensors for most of the day), sorted by date; keep list index i
with i % STEP == OFFSET.

Pinning: for each selected key discover.sh fetched bytes 0..262143 (with
If-Match on the listed ETag); the dose_rate zVDR, its VXR and the VVR header
must lie inside it. The pinned range end is the dose_rate zVDR's VDRnext
pointer (the next variable's descriptor, which follows the dose_rate VVR and
the attribute entries written right after it).

Generation-process filter (pin): only files whose global attribute
UDL_Source is exactly "PROVISIONAL" are pinned. From 2025-04-29 on the
files say "QUICKLOOK": a different upstream generation process that stores
full-precision (unrounded) binary64 rates instead of 6-significant-digit
decimals and has scattered single-record NaN dropouts. With STEP=24,
OFFSET=12 the select step yields 40 keys (2022-10-26 .. 2026-04-08); the
filter keeps the 29 PROVISIONAL ones (2022-10-26 .. 2025-04-02) and drops
the 11 QUICKLOOK ones (2025-04-29 .. 2026-04-08). The global attributes lie
before the zVDRs, so the 256 KiB header fetch holds UDL_Source.
"""

from __future__ import annotations

import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from reachcdf import CDFPrefix  # noqa: E402

PREFIX = "spdf/cdaweb/data/reach/dosimeter/l1c/all/"
NAME_RE = re.compile(r"^" + re.escape(PREFIX) +
                     r"(\d{4})/reach_all_l1c_prelim_(\d{8})t000000_v1\.0\.0\.cdf$")
MIN_SIZE = 37_000_000
STEP = 24
OFFSET = 12
REQUIRED_UDL_SOURCE = "PROVISIONAL"


def select(listings: list[str]) -> None:
    rows = []
    for path in listings:
        text = open(path, encoding="utf-8").read()
        if "<IsTruncated>false</IsTruncated>" not in text:
            raise SystemExit(f"{path}: listing truncated or malformed")
        for c in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            key = re.search(r"<Key>([^<]+)</Key>", c).group(1)
            size = int(re.search(r"<Size>(\d+)</Size>", c).group(1))
            etag = re.search(r"<ETag>([^<]+)</ETag>", c).group(1).replace("&quot;", "").strip('"')
            m = NAME_RE.match(key)
            if not m or size < MIN_SIZE:
                continue
            if m.group(1) != m.group(2)[:4]:
                raise SystemExit(f"{key}: year directory mismatch")
            if not re.fullmatch(r"[0-9a-f]{32}", etag):
                raise SystemExit(f"{key}: unexpected (multipart?) ETag {etag}")
            rows.append((m.group(2), key, size, etag))
    rows.sort()
    print(f"candidates={len(rows)}", file=sys.stderr)
    for i, r in enumerate(rows):
        if i % STEP == OFFSET:
            print("\t".join(map(str, r)))


def pin(selected: str, hdr_dir: str) -> None:
    print("date\tkey\tsize\tetag\trange_end\tdose_rate_records\tvvr_offset\tsensors\tudl_source")
    for line in open(selected, encoding="utf-8"):
        date, key, size, etag = line.rstrip("\n").split("\t")
        data = open(os.path.join(hdr_dir, os.path.basename(key)), "rb").read()
        c = CDFPrefix(data, int(size))
        udl = c.gattr("UDL_Source")
        if udl != REQUIRED_UDL_SOURCE:
            print(f"drop {date}: UDL_Source={udl!r}", file=sys.stderr)
            continue
        dr = c.zvars["dose_rate"]
        nxt = struct.unpack(">q", data[dr.offset + 12:dr.offset + 20])[0]
        (first, last, vvr, rs), = c.leaves("dose_rate")
        if not vvr + rs < nxt <= c.eof:
            raise SystemExit(f"{key}: next VDR {nxt} not after dose_rate VVR end {vvr + rs}")
        ns = dr.dims[0]
        ids = struct.unpack(f"<{ns}i", c.read_raw("sensor_ids"))
        raw = c.read_raw("dosimeter_flavors")
        ne = c.zvars["dosimeter_flavors"].num_elems
        flav = [raw[i:i + ne].decode("ascii").strip("\0 ") for i in range(0, len(raw), ne)]
        letters = [re.fullmatch(r"DOSE[12] \(Flavor ([A-Z])\) in rad/second", f).group(1) for f in flav]
        sensors = ",".join(f"{ids[s]}:{letters[2 * s]}{letters[2 * s + 1]}" for s in range(ns))
        print("\t".join([date, key, size, etag, str(nxt), str(dr.max_rec + 1), str(vvr), sensors, udl]))


if __name__ == "__main__":
    if sys.argv[1] == "select":
        select(sys.argv[2:])
    elif sys.argv[1] == "pin":
        pin(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit("usage: discover.py select|pin ...")
