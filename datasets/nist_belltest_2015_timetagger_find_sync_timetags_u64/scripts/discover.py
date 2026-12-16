#!/usr/bin/env python3
"""Resolve the pinned find_sync object list (sources.tsv) from an S3 listing
and 48 KiB range-GET prefixes of every find_sync zip (fetched by discover.sh).

Selection rule, applied to every key under belldata/rawdata_from_servers/
whose name contains "_find_sync.":
  1. drop near-empty stubs (Size < 1000 B; the 198-byte objects hold a
     zero-length member)
  2. drop exact duplicates by S3 ETag, keeping the copy whose station
     directory matches the member suffix (T1 = alice, T2 = bob); this removes
     bob/2015_09_19/01_02_find_sync.T1.dat.zip, a byte-identical copy of the
     alice file
  3. drop runs whose decoded prefix (first ~11k records) lacks the standard
     find_sync channel mix: the 100 kHz sync channel 6 AND at least one of the
     setting channels 2/4 must be present. This removes the two 18_32 runs
     (detector-only, no sync, 1-3k events) and bob 16_21 (sync channel only).
Usage: discover.py LISTING_XML PREFIX_DIR > sources.tsv
"""
import collections
import re
import struct
import sys
import zlib
from pathlib import Path


def prefix_channels(path: Path):
    b = path.read_bytes()
    if b[:4] == b"PK\x07\x08":
        b = b[4:]
    sig, _ver, _flg, meth, _t, _d, _crc, _csz, _usz, fnl, exl = struct.unpack("<IHHHHHIIIHH", b[:30])
    if sig != 0x04034B50 or meth != 8:
        raise SystemExit(f"{path}: unexpected local header sig={sig:#x} method={meth}")
    name = b[30:30 + fnl].decode("latin1")
    data = zlib.decompressobj(-15).decompress(b[30 + fnl + exl:])
    data = data[: len(data) // 24 * 24]
    ch = collections.Counter(r[0] for r in struct.iter_unpack("<QQQ", data))
    return name, ch


def main():
    listing = Path(sys.argv[1]).read_text()
    prefix_dir = Path(sys.argv[2])
    if "<IsTruncated>false</IsTruncated>" not in listing:
        raise SystemExit("listing truncated; paginate")
    objs = []
    for m in re.finditer(r"<Key>(.*?)</Key>.*?<ETag>(.*?)</ETag><Size>(\d+)</Size>", listing, re.S):
        key, etag, size = m.group(1), m.group(2).replace("&quot;", "").strip('"'), int(m.group(3))
        if "_find_sync." in key and key.endswith(".dat.zip"):
            objs.append((key, size, etag))
    seen = {}
    rows = []
    excluded = []
    for key, size, etag in objs:
        parts = key.split("/")
        station, date, fname = parts[2], parts[3], parts[4]
        if size < 1000:
            excluded.append((key, "stub"))
            continue
        suffix = fname.split(".")[1]
        home = {"T1": "alice", "T2": "bob"}[suffix]
        if etag in seen:
            if station == home:
                raise SystemExit(f"{key}: duplicate ETag of {seen[etag]} but in its home station; resolve by hand")
            excluded.append((key, f"duplicate_etag_of:{seen[etag]}"))
            continue
        seen[etag] = key
        if station != home:
            raise SystemExit(f"{key}: member suffix {suffix} does not match station {station}")
        member, ch = prefix_channels(prefix_dir / "_".join(parts[2:]))
        if member != fname[:-4]:
            raise SystemExit(f"{key}: member {member!r} != {fname[:-4]!r}")
        if not (ch.get(6, 0) > 0 and (ch.get(2, 0) + ch.get(4, 0)) > 0):
            excluded.append((key, "channel_mix:" + ",".join(f"{c}:{n}" for c, n in sorted(ch.items()))))
            continue
        run = fname.split("_find_sync")[0]
        rows.append((station, date, run, member, key, size, etag))
    print("station\tdate\trun\tmember\tkey\tbytes\tmd5")
    for r in rows:
        print("\t".join(str(x) for x in r))
    for key, why in excluded:
        print(f"excluded\t{key}\t{why}", file=sys.stderr)
    print(f"kept={len(rows)} bytes={sum(r[5] for r in rows)} excluded={len(excluded)}", file=sys.stderr)


if __name__ == "__main__":
    main()
