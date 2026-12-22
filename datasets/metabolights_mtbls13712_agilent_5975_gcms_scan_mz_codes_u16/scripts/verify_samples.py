#!/usr/bin/env python3
"""Independent re-derivation of the MTBLS13712 samples.

Does not import the build decoder. It re-inflates each fetched member range
(checking size and CRC32 against members.tsv), then locates every scan
through index table 1 near the END of DATA.MS (scan start words, retention
times, TIC) instead of walking the scan length chain, re-extracts the m/z
words, and compares every sample file byte-for-byte (SHA-256), every index
row, and the manifest totals. It re-checks the value domain (m/z 40-600,
strictly descending within each scan) and rejects constant or degenerate
primary samples. There are no missing values: any inconsistency is fatal,
as in build.
"""
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

ID = "metabolights_mtbls13712_agilent_5975_gcms_scan_mz_codes_u16"
SERIES = {
    "mz_codes_u16": ("uint", 16, "primary"),
    "scan_pair_counts_u16": ("uint", 16, "auxiliary"),
    "scan_retention_ms_u32": ("uint", 32, "auxiliary"),
}
EXPECTED_RUNS = 333
CODE_MIN, CODE_MAX = 800, 12000


def fail(msg):
    raise SystemExit(f"FATAL: {msg}")


def load_members(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]


def inflate(path, row):
    buf = open(path, "rb").read()
    off, end = int(row["member_offset"]), int(row["range_end"])
    if len(buf) != end - off + 1 or buf[:4] != b"PK\x03\x04":
        fail(f"{row['run']}: bad member range file")
    nl, el = struct.unpack_from("<HH", buf, 26)
    o = zlib.decompressobj(-15)
    raw = o.decompress(buf[30 + nl + el:]) + o.flush()
    if not o.eof:
        fail(f"{row['run']}: DEFLATE stream not terminated")
    if len(o.unused_data) not in (12, 16):   # data descriptor (with or without signature)
        fail(f"{row['run']}: {len(o.unused_data)} bytes after the DEFLATE stream")
    if len(raw) != int(row["uncompressed_bytes"]) or "%08x" % (zlib.crc32(raw) & 0xFFFFFFFF) != row["crc32"]:
        fail(f"{row['run']}: inflated size/CRC mismatch")
    return raw


def extract(raw, run):
    if raw[0:2] != b"\x012" or raw[4:22] != b"\x11GC / MS DATA FILE":
        fail(f"{run}: not a ChemStation 'GC / MS DATA FILE'")
    name = raw[0x19:0x19 + raw[0x18]].decode("latin-1").strip()
    method = raw[0xE5:0xE5 + raw[0xE4]].decode("latin-1").strip()
    model = raw[0xD1:0xD1 + raw[0xD0]].decode("latin-1").strip()
    if name != run or method != "TH_STD_AUTO" or model != "MSD":
        fail(f"{run}: header name/method/model {name!r}/{method!r}/{model!r}")
    n = int.from_bytes(raw[0x116:0x11A], "big")
    first = 2 * int.from_bytes(raw[0x10A:0x10C], "big") - 2
    idx0 = 2 * int.from_bytes(raw[0x104:0x108], "big") - 2
    if len(raw) % 512 or not (0 <= len(raw) - (idx0 + 24 * n) < 512) or any(raw[idx0 + 24 * n:]):
        fail(f"{run}: index tables / padding inconsistent with file size")
    entries = [struct.unpack_from(">III", raw, idx0 + 12 * k) for k in range(n)]
    ms, npairs, rts = [], [], []
    expect = first
    prev_rt = -1
    for k, (word, rt, tic) in enumerate(entries):
        p = 2 * (word - 1)
        if p != expect:
            fail(f"{run}: index entry {k} points to {p}, expected contiguous {expect}")
        wc = int.from_bytes(raw[p:p + 2], "big")
        srt = int.from_bytes(raw[p + 2:p + 6], "big")
        npr = int.from_bytes(raw[p + 12:p + 14], "big")
        if srt != rt or 2 * wc != 28 + 4 * npr or rt <= prev_rt:
            fail(f"{run}: scan {k} rt/length inconsistent")
        if int.from_bytes(raw[p + 2 * wc - 4:p + 2 * wc], "big") != tic:
            fail(f"{run}: scan {k} TIC differs from index")
        if struct.unpack_from(">II", raw, idx0 + 12 * (n + k))[0:2] != (word, rt):
            fail(f"{run}: index table 2 entry {k} disagrees")
        v = struct.unpack_from(">%dH" % (2 * npr), raw, p + 18)[0::2]
        if v and (v[-1] < CODE_MIN or v[0] > CODE_MAX or any(a <= b for a, b in zip(v, v[1:]))):
            fail(f"{run}: scan {k} m/z words out of range or not strictly descending")
        ms.extend(v)
        npairs.append(npr)
        rts.append(rt)
        expect = p + 2 * wc
        prev_rt = rt
    if expect != idx0:
        fail(f"{run}: scans end at {expect}, index starts at {idx0}")
    return {"mz_codes_u16": ms, "scan_pair_counts_u16": npairs, "scan_retention_ms_u32": rts}


def pack_le(width, vals):
    fmt = "<%d%s" % (len(vals), "H" if width == 16 else "I")
    return struct.pack(fmt, *vals)


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    members = load_members(os.path.join(recipe_dir, "members.tsv"))
    if len(members) != EXPECTED_RUNS or any(not r["run"].startswith("TW") for r in members):
        fail(f"members.tsv must list the {EXPECTED_RUNS} experimental TW runs (no STDH standards)")
    member_dir = os.path.join(data_root, "downloads", ID, "members")
    index_path = os.path.join(data_root, "index", ID, "samples.jsonl")
    rows = [json.loads(ln) for ln in open(index_path, encoding="utf-8") if ln.strip()]
    by_path = {}
    for r in rows:
        if r["sample_path"] in by_path:
            fail(f"duplicate index row {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected_paths = set()
    totals = collections.defaultdict(lambda: [0, 0, 0])
    primary_counts = []
    for row in members:
        run = row["run"]
        series = extract(inflate(os.path.join(member_dir, f"{run}.datams.zipmember"), row), run)
        if len(series["mz_codes_u16"]) != sum(series["scan_pair_counts_u16"]):
            fail(f"{run}: pair count mismatch")
        for sid, (kind, width, role) in SERIES.items():
            vals = series[sid]
            blob = pack_le(width, vals)
            rel = f"samples/{ID}/{sid}/{run}.bin"
            expected_paths.add(rel)
            r = by_path.get(rel)
            if r is None:
                fail(f"missing index row {rel}")
            want = {"dataset_id": ID, "series_id": sid, "role": role, "numeric_kind": kind,
                    "bit_width": width, "endianness": "little", "element_size_bytes": width // 8,
                    "sample_size_bytes": len(blob), "value_count": len(vals),
                    "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(blob).hexdigest()}
            for k, v in want.items():
                if r.get(k) != v:
                    fail(f"{rel}: index {k}={r.get(k)!r}, re-derived {v!r}")
            path = os.path.join(data_root, rel)
            if os.path.getsize(path) != len(blob) or hashlib.sha256(open(path, "rb").read()).hexdigest() != want["sha256"]:
                fail(f"{rel}: file bytes differ from re-derivation")
            t = totals[sid]
            t[0] += 1
            t[1] += len(blob)
            t[2] += len(vals)
            if role == "primary":
                c = collections.Counter(vals)
                top = c.most_common(1)[0][1] / len(vals)
                lattice = sum(1 for v in vals if v % 20 in (16, 18, 0, 2, 4)) / len(vals)
                if len(vals) < 1000 or len(c) < 200 or top > 0.2 or lattice < 0.4:
                    fail(f"{rel}: degenerate primary sample (n={len(vals)} distinct={len(c)} "
                         f"top_share={top:.3f} near-nominal share={lattice:.3f})")
                primary_counts.append(len(vals))
            elif len(set(vals)) < 2:
                fail(f"{rel}: constant auxiliary sample")
        print(f"verified {run}: pairs={len(series['mz_codes_u16'])} scans={len(series['scan_pair_counts_u16'])}",
              flush=True)

    if set(by_path) != expected_paths:
        fail(f"index has unexpected rows: {sorted(set(by_path) - expected_paths)[:5]}")
    for sid in SERIES:
        d = os.path.join(data_root, "samples", ID, sid)
        on_disk = {f"samples/{ID}/{sid}/{f}" for f in os.listdir(d)}
        if on_disk != {p for p in expected_paths if f"/{sid}/" in p}:
            fail(f"{d}: stray or missing files")

    manifest = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(SERIES):
        fail(f"manifest series {sorted(mseries)} != {sorted(SERIES)}")
    for sid, (kind, width, role) in SERIES.items():
        s = mseries[sid]
        n, b, v = totals[sid]
        if (s["sample_count"], s["total_size_bytes"], s["numeric_kind"], s["bit_width"], s["role"]) != (n, b, kind, width, role):
            fail(f"manifest {sid}: declared ({s['sample_count']}, {s['total_size_bytes']}) realized ({n}, {b})")
        print(f"series {sid} ({role}): samples={n} bytes={b} values={v}")
    primary_counts.sort()
    print(f"primary median sample values={primary_counts[len(primary_counts) // 2]}")
    print("verify ok")


if __name__ == "__main__":
    main()
