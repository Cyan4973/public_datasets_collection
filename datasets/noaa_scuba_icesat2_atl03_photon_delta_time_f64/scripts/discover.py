#!/usr/bin/env python3
"""Resolve the pinned member list (sources.tsv) for the SCuBA ATL03 delta_time recipe.

Documentation of how sources.tsv was produced; build/verify never run this.
Network I/O goes through curl (subprocess); Python only parses the bytes.

Steps:
  1. ListObjectsV2 over the whole bucket (anonymous) to pin size and ETag of
     the 18 regional yearly zips named in ZIPS.
  2. For each zip, read the End-Of-Central-Directory record (tail range GET),
     follow the ZIP64 locator when present, then fetch the central directory by
     range and parse every entry (sizes and local-header offset from the
     ZIP64 extra field when the 32-bit fields are saturated).
  3. Keep members whose name matches
     SCUBA_<gtXy>_ATL03_<YYYYmmddHHMMSS>_<RRRRCCSS>_006_<vv>.las, with
     uncompressed size >= MIN_USIZE bytes (about >= 1,150 photons at 50 B/record).
  4. Sort by (zip key, member name); take every STRIDE-th member starting at 0.
     Reject any duplicate (granule id, beam) key.
  5. Fetch each chosen member's local header (small range GET) to compute the
     exact data offset (30 + name length + local extra length), and check the
     local header against the central directory (name, method).
  6. Write sources.tsv.

Usage: python3 -I scripts/discover.py --out sources.tsv [--scratch DIR]
"""
import argparse
import json
import os
import re
import struct
import subprocess
import sys

BASE = "https://noaa-nos-scuba-icesat2-pds.s3.amazonaws.com/"
ZIPS = [
    "2019/SCuBA_10U_AK_2019_0.zip",
    "2019/SCuBA_14R_TX_2019_0.zip",
    "2019/SCuBA_17S_SC_GA_2019_0.zip",
    "2020/SCuBA_17S_SC_GA_2020_0.zip",
    "2020/SCuBA_1R_QW_2020_0.zip",
    "2020/SCuBA_3R_HI_2020_0.zip",
    "2021/SCuBA_11S_CA_2021_1.zip",
    "2021/SCuBA_14R_TX_2021_1.zip",
    "2021/SCuBA_8V_AK_2021_1.zip",
    "2022/SCuBA_10T_WA_OR_2022_2.zip",
    "2022/SCuBA_10U_AK_2022_0.zip",
    "2022/SCuBA_14R_TX_2022_0.zip",
    "2023/SCuBA_17S_SC_GA_2023_2.zip",
    "2023/SCuBA_18T_MI_OH_PA_NY_2023_1.zip",
    "2023/SCuBA_3R_HI_2023_5.zip",
    "2024/SCuBA_10U_AK_2024q1_0.zip",
    "2024/SCuBA_14R_TX_2024q1_1.zip",
    "2024/SCuBA_17S_SC_GA_2024q1_0.zip",
]
MIN_USIZE = 60000
STRIDE = 20
NAME_RE = re.compile(r"SCUBA_(gt[123][lr])_ATL03_(\d{14})_(\d{8})_(006)_(\d{2})\.las$")


def curl(args):
    r = subprocess.run(["curl", "-sSfL", "--max-time", "300", "--retry", "5"] + args,
                       capture_output=True, check=True)
    return r.stdout


def rng(key, a, b):
    data = curl(["-r", f"{a}-{b}", BASE + key])
    if len(data) != b - a + 1:
        raise SystemExit(f"short range read {key} {a}-{b}: {len(data)}")
    return data


def list_bucket():
    objs = {}
    token = None
    while True:
        args = ["-G", BASE, "--data-urlencode", "list-type=2"]
        if token:
            args += ["--data-urlencode", f"continuation-token={token}"]
        xml = curl(args).decode()
        for m in re.finditer(r"<Key>([^<]*)</Key><LastModified>([^<]*)</LastModified>"
                             r"<ETag>([^<]*)</ETag><Size>(\d+)</Size>", xml):
            objs[m.group(1)] = (int(m.group(4)), m.group(3).replace("&quot;", "").strip('"'),
                                m.group(2))
        t = re.search(r"<NextContinuationToken>([^<]*)</NextContinuationToken>", xml)
        if not t:
            return objs
        token = t.group(1)


def read_cd(key, size):
    tail = min(size, 1 << 16)
    t = rng(key, size - tail, size - 1)
    i = t.rfind(b"PK\x05\x06")
    if i < 0:
        raise SystemExit(f"{key}: no EOCD")
    _, _, _, _, ne, cdsize, cdoff, _ = struct.unpack("<IHHHHIIH", t[i:i + 22])
    if cdoff == 0xFFFFFFFF or ne == 0xFFFF or cdsize == 0xFFFFFFFF:
        j = t.rfind(b"PK\x06\x07", 0, i)
        if j < 0:
            raise SystemExit(f"{key}: ZIP64 locator missing")
        _, _, z64off, _ = struct.unpack("<IIQI", t[j:j + 20])
        z = rng(key, z64off, z64off + 55)
        if z[:4] != b"PK\x06\x06":
            raise SystemExit(f"{key}: bad ZIP64 EOCD")
        ne, cdsize, cdoff = struct.unpack("<QQQ", z[32:56])
    cd = rng(key, cdoff, cdoff + cdsize - 1)
    out = []
    p = 0
    for _ in range(ne):
        if cd[p:p + 4] != b"PK\x01\x02":
            raise SystemExit(f"{key}: bad CD entry at {p}")
        (_, _, flag, meth, _, _, crc, cs, us, nl, el, cl, _, _, _, lho) = struct.unpack(
            "<HHHHHHIIIHHHHHII", cd[p + 4:p + 46])
        name = cd[p + 46:p + 46 + nl].decode("utf-8")
        ex = cd[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q + 4 <= len(ex):
            hid, hl = struct.unpack("<HH", ex[q:q + 4])
            body = ex[q + 4:q + 4 + hl]
            if hid == 1:
                k = 0
                if us == 0xFFFFFFFF:
                    us = struct.unpack("<Q", body[k:k + 8])[0]; k += 8
                if cs == 0xFFFFFFFF:
                    cs = struct.unpack("<Q", body[k:k + 8])[0]; k += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack("<Q", body[k:k + 8])[0]; k += 8
            q += 4 + hl
        out.append(dict(name=name, method=meth, flag=flag, crc=crc, csize=cs, usize=us, lho=lho))
        p += 46 + nl + el + cl
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--scratch", default=None, help="optional dir to cache central directories")
    a = ap.parse_args()
    objs = list_bucket()
    print(f"bucket objects: {len(objs)}", file=sys.stderr)
    members = []
    for key in ZIPS:
        size, etag, lm = objs[key]
        cache = os.path.join(a.scratch, key.replace("/", "__") + ".json") if a.scratch else None
        if cache and os.path.exists(cache):
            cd = json.load(open(cache))
        else:
            cd = read_cd(key, size)
            if cache:
                json.dump(cd, open(cache, "w"))
        n = 0
        for m in cd:
            mm = NAME_RE.search(m["name"])
            if not mm:
                continue
            n += 1
            if m["usize"] < MIN_USIZE:
                continue
            if m["method"] != 8 or (m["flag"] & 0x1):
                raise SystemExit(f"unexpected method/flag {m}")
            m.update(zip=key, zip_size=size, zip_etag=etag, beam=mm.group(1),
                     granule=f"ATL03_{mm.group(2)}_{mm.group(3)}_{mm.group(4)}_{mm.group(5)}")
            members.append(m)
        print(f"{key}: {len(cd)} entries, {n} las", file=sys.stderr)
    members.sort(key=lambda m: (m["zip"], m["name"]))
    sel = members[0::STRIDE]
    seen = set()
    for m in sel:
        k = (m["granule"][:-3], m["beam"])  # granule id + beam, any version
        if k in seen:
            raise SystemExit(f"duplicate granule-beam {k}")
        seen.add(k)
        lh = rng(m["zip"], m["lho"], m["lho"] + 29)
        sig, _, flag, meth, _, _, _, _, _, nl, el = struct.unpack("<IHHHHHIIIHH", lh)
        if sig != 0x04034B50 or meth != m["method"]:
            raise SystemExit(f"bad local header {m['name']}")
        nm = rng(m["zip"], m["lho"] + 30, m["lho"] + 30 + nl - 1).decode("utf-8")
        if nm != m["name"]:
            raise SystemExit(f"local name mismatch {nm} != {m['name']}")
        m["data_offset"] = m["lho"] + 30 + nl + el
    with open(a.out, "w") as o:
        o.write("\t".join(["sample_id", "zip_key", "zip_size", "zip_etag", "member_name",
                           "local_header_offset", "data_offset", "compressed_size",
                           "uncompressed_size", "crc32"]) + "\n")
        for m in sel:
            sid = f"{m['granule']}_{m['beam']}"
            o.write("\t".join(map(str, [sid, m["zip"], m["zip_size"], m["zip_etag"], m["name"],
                                        m["lho"], m["data_offset"], m["csize"], m["usize"],
                                        f"{m['crc']:08x}"])) + "\n")
    print(f"selected {len(sel)} of {len(members)} members; compressed "
          f"{sum(m['csize'] for m in sel)} uncompressed {sum(m['usize'] for m in sel)}",
          file=sys.stderr)


if __name__ == "__main__":
    main()
