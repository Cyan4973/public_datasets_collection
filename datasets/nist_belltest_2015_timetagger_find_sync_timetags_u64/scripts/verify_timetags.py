#!/usr/bin/env python3
"""Independent verification of the NIST Bell-test find_sync timetag samples.

Separate implementation from build_timetags.py: parses the ZIP end-of-central-
directory and central/local headers by hand (tolerating the leading
PK\\x07\\x08 split-archive marker), raw-inflates the member with zlib, checks
CRC-32 and sizes, decodes records with struct.iter_unpack('<QQQ'), drops
channel-64 wall-clock markers and re-derives both series, then checks byte
equality with every emitted sample, the index statistics, the inventory,
manifest totals and degeneracy rules.
"""
import argparse
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "nist_belltest_2015_timetagger_find_sync_timetags_u64"
PRIMARY = "timetag_u64"
AUX = "channel_u8"


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_member(path, expected_name):
    b = Path(path).read_bytes()
    e = b.rfind(b"PK\x05\x06")
    if e < 0 or len(b) - e != 22:
        fail(f"{path}: EOCD not at end")
    _sig, _d, _cdd, n_disk, n_tot, cd_size, cd_off, _cml = struct.unpack("<IHHHHIIH", b[e:e + 22])
    if n_disk != 1 or n_tot != 1 or cd_off + cd_size != e:
        fail(f"{path}: expected exactly one central-directory entry")
    c = struct.unpack("<IHHHHHHIIIHHHHHII", b[cd_off:cd_off + 46])
    if c[0] != 0x02014B50:
        fail(f"{path}: bad central header")
    method, crc, csize, usize, fnl, exl, cml, loff = c[4], c[7], c[8], c[9], c[10], c[11], c[12], c[16]
    name = b[cd_off + 46:cd_off + 46 + fnl].decode("latin1")
    if name != expected_name or method != 8:
        fail(f"{path}: member {name!r} method {method}")
    lh = struct.unpack("<IHHHHHIIIHH", b[loff:loff + 30])
    if lh[0] != 0x04034B50 or lh[9] != fnl:
        fail(f"{path}: bad local header at {loff}")
    start = loff + 30 + lh[9] + lh[10]
    d = zlib.decompressobj(-15)
    data = d.decompress(b[start:start + csize]) + d.flush()
    if not d.eof or len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
        fail(f"{path}: inflate/CRC/size mismatch")
    return data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    manifest = tomllib.loads(Path(a.manifest).read_text())
    lines = Path(a.sources).read_text().splitlines()
    hdr = lines[0].split("\t")
    rows = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:]]
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    by_path = {x["sample_path"]: x for x in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    if len(index) != 2 * len(rows):
        fail(f"index rows {len(index)} != 2 x {len(rows)}")

    seen_hash = set()
    totals = {PRIMARY: [0, 0, 0], AUX: [0, 0, 0]}
    prim_counts = []
    for r in rows:
        zpath = Path(a.download_dir) / r["station"] / r["date"] / (r["member"] + ".zip")
        data = read_member(zpath, r["member"])
        if len(data) % 24:
            fail(f"{zpath}: length not multiple of 24")
        times, chans, stamps = [], [], []
        xfer_expected = 0
        for ch, tag, xf in struct.iter_unpack("<QQQ", data):
            if xf != xfer_expected:
                fail(f"{zpath}: transfer number {xf} where {xfer_expected} expected")
            if ch == 64:
                if not (20150918000000 <= tag < 20150921000000):
                    fail(f"{zpath}: marker stamp {tag}")
                stamps.append(tag)
                xfer_expected += 1
                continue
            if ch > 7:
                fail(f"{zpath}: channel {ch}")
            times.append(tag)
            chans.append(ch)
        if ch != 64:
            fail(f"{zpath}: does not end with a marker")
        n = len(times)
        if n < 100_000:
            fail(f"{zpath}: only {n} events")
        back = sum(1 for i in range(1, n) if times[i] < times[i - 1])
        eq = sum(1 for i in range(1, n) if times[i] == times[i - 1])
        if back > 10:
            fail(f"{zpath}: {back} backsteps")
        distinct = len(set(times))
        if distinct < 0.9 * n:
            fail(f"{zpath}: degenerate timetags ({distinct} distinct of {n})")
        if chans.count(6) == 0 or chans.count(2) + chans.count(4) == 0:
            fail(f"{zpath}: missing sync or setting channels")
        if len(set(chans)) < 3:
            fail(f"{zpath}: degenerate channel stream")
        name = f"{r['station']}_{r['date']}_{r['run']}"
        tb = struct.pack(f"<{n}Q", *times)
        cb = bytes(chans)
        h = hashlib.sha256(tb).hexdigest()
        if h in seen_hash:
            fail(f"{name}: duplicate primary sample")
        seen_hash.add(h)
        for sid, blob, width, vals in ((PRIMARY, tb, 64, times), (AUX, cb, 8, chans)):
            rel = f"samples/{DATASET_ID}/{sid}/{name}.bin"
            row = by_path.get(rel)
            if row is None:
                fail(f"{rel} missing from index")
            p = root / rel
            if p.read_bytes() != blob:
                fail(f"{rel}: bytes differ from independent decode")
            exp = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "uint",
                   "bit_width": width, "endianness": "little", "element_size_bytes": width // 8,
                   "sample_size_bytes": len(blob), "value_count": n, "min": min(vals),
                   "max": max(vals), "sha256": hashlib.sha256(blob).hexdigest(),
                   "station": r["station"], "source_key": r["key"]}
            if sid == PRIMARY:
                exp.update({"first": times[0], "last": times[-1], "backsteps": back,
                            "equal_steps": eq, "distinct_values": distinct,
                            "marker_records": len(stamps), "wallclock_stamps": stamps,
                            "records": len(data) // 24})
            for k, v in exp.items():
                if row.get(k) != v:
                    fail(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
            totals[sid][0] += 1
            totals[sid][1] += len(blob)
            totals[sid][2] += n
        prim_counts.append(n)
        print(f"ok {name} events={n} markers={len(stamps)} back={back} eq={eq} distinct={distinct}")

    for sid in (PRIMARY, AUX):
        d = root / "samples" / DATASET_ID / sid
        files = sorted(d.glob("*.bin"))
        if len(files) != totals[sid][0]:
            fail(f"{sid}: {len(files)} files on disk != {totals[sid][0]}")
        ser = next((s for s in manifest["series"] if s["id"] == sid), None)
        if ser is None:
            fail(f"manifest lacks series {sid}")
        if ser["sample_count"] != totals[sid][0] or ser["total_size_bytes"] != totals[sid][1]:
            fail(f"{sid}: manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
                 f"!= realized {totals[sid][0]}/{totals[sid][1]}")
    prim_counts.sort()
    k = len(prim_counts)
    median = prim_counts[k // 2] if k % 2 else (prim_counts[k // 2 - 1] + prim_counts[k // 2]) / 2
    if median < 1000 or totals[PRIMARY][2] < 10_000:
        fail("below floor")
    if totals[PRIMARY][1] > 1_000_000_000:
        fail("primary bytes above 1 GB cap")
    print(f"VERIFY OK samples={totals[PRIMARY][0]} primary_values={totals[PRIMARY][2]} "
          f"primary_bytes={totals[PRIMARY][1]} aux_bytes={totals[AUX][1]} median_values={median}")


if __name__ == "__main__":
    main()
