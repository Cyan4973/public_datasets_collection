#!/usr/bin/env python3
"""Independent verifier for freedoom_v0130_map_vertexes_x_i16.

Re-decodes the three IWADs from the local release zips with its own directory
walker (array module, no shared code with freedoom_maps.py), re-applies the
pinned provenance dispositions and the duplicate/constant policy, and checks
every emitted sample byte-for-byte, every index row, the manifest counts and
the acceptance floors.
"""
import array
import csv
import hashlib
import json
import os
import re
import statistics
import sys
import tomllib
import zipfile

DATASET_ID = "freedoom_v0130_map_vertexes_x_i16"
SERIES_ID = "vertex_x_i16"
HERE = os.path.dirname(os.path.abspath(__file__))
RECIPE = os.path.dirname(HERE)

MEMBERS = [
    ("freedoom-0.13.0.zip", "freedoom-0.13.0/freedoom1.wad", "freedoom1.wad", 36),
    ("freedoom-0.13.0.zip", "freedoom-0.13.0/freedoom2.wad", "freedoom2.wad", 32),
    ("freedm-0.13.0.zip", "freedm-0.13.0/freedm.wad", "freedm.wad", 32),
]
SEQ = ("THINGS", "LINEDEFS", "SIDEDEFS", "VERTEXES", "SEGS", "SSECTORS",
       "NODES", "SECTORS", "REJECT", "BLOCKMAP")


def fail(msg):
    print("VERIFY FAIL:", msg)
    sys.exit(1)


def i32(b, off):
    return int.from_bytes(b[off:off + 4], "little", signed=True)


def walk(data):
    if data[:4] != b"IWAD":
        fail("WAD is not an IWAD")
    n, off = i32(data, 4), i32(data, 8)
    if not (0 < n and off + 16 * n <= len(data)):
        fail("WAD directory out of range")
    out = []
    for k in range(n):
        e = off + 16 * k
        pos, size = i32(data, e), i32(data, e + 4)
        name = bytes(data[e + 8:e + 16]).rstrip(b"\0").decode("ascii")
        if "\0" in name:
            name = name.split("\0")[0]
        if pos < 0 or size < 0 or pos + size > len(data):
            fail(f"lump {name} out of range")
        out.append((name, pos, size))
    return out


def maps_of(data):
    d = walk(data)
    names = [x[0] for x in d]
    if {"TEXTMAP", "BEHAVIOR", "ENDMAP", "ZNODES"} & set(names):
        fail("non-vanilla map lumps present")
    res = {}
    for k, (name, pos, size) in enumerate(d):
        if re.fullmatch(r"E[1-9]M[1-9]|MAP\d\d", name):
            if size or tuple(names[k + 1:k + 11]) != SEQ:
                fail(f"{name} is not a vanilla binary map")
            _, vp, vs = d[k + 4]
            if vs <= 0 or vs & 3:
                fail(f"{name} VERTEXES length {vs}")
            if name in res:
                fail(f"duplicate {name}")
            res[name] = bytes(data[vp:vp + vs])
    return res


def main():
    data_root = sys.argv[1]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    prov = {}
    with open(os.path.join(HERE, "map_provenance_v0.13.0.tsv"), newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            prov[(r["wad"], r["map"])] = r
    if len(prov) != 100:
        fail(f"provenance has {len(prov)} rows, expected 100")
    manifest = tomllib.load(open(os.path.join(RECIPE, "manifest.toml"), "rb"))
    pins = {}
    for res in manifest["resources"]:
        for k, v in res.items():
            if k.startswith("wad_sha256_"):
                pins[k[len("wad_sha256_"):] + ".wad"] = v
    recorded = {}
    rp = os.path.join(dl, "wad.sha256")
    if os.path.exists(rp):
        for line in open(rp):
            h, n = line.split()
            recorded[n] = h

    expected = {}  # rel path -> (bytes, wad, map)
    seen = set()
    excluded = 0
    for zname, member, wad, nmaps in MEMBERS:
        with zipfile.ZipFile(os.path.join(dl, zname)) as z:
            data = z.read(member)
        sha = hashlib.sha256(data).hexdigest()
        pin = pins.get(wad) or recorded.get(wad)
        if not pin or sha != pin:
            fail(f"{wad} sha256 {sha} does not match pin {pin}")
        mp = maps_of(data)
        if len(mp) != nmaps:
            fail(f"{wad}: {len(mp)} maps, expected {nmaps}")
        for name, vb in mp.items():
            p = prov.get((wad, name))
            if p is None:
                fail(f"{wad} {name} lacks provenance")
            if hashlib.sha256(vb).hexdigest() != p["vertexes_sha256"]:
                fail(f"{wad} {name} VERTEXES differs from tag source")
            if p["disposition"] == "exclude":
                excluded += 1
                continue
            a = array.array("h")
            a.frombytes(vb)
            if sys.byteorder != "little":
                a.byteswap()
            xs = a[0::2]
            if len(set(xs)) < 2:
                fail(f"{wad} {name} constant")
            if sys.byteorder != "little":
                xs.byteswap()
            xb = xs.tobytes()
            h = hashlib.sha256(xb).hexdigest()
            if h in seen:
                fail(f"{wad} {name} duplicates another map")
            seen.add(h)
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{wad[:-4]}_{name}.bin"
            expected[rel] = (xb, wad, name)

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path)]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} rows, expected {len(expected)}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f}"
               for f in os.listdir(os.path.join(data_root, "samples", DATASET_ID, SERIES_ID))}
    if on_disk != set(expected):
        fail(f"sample files differ from expected: extra {sorted(on_disk - set(expected))[:5]} "
             f"missing {sorted(set(expected) - on_disk)[:5]}")
    counts = []
    for r in rows:
        rel = r["sample_path"]
        if rel not in expected:
            fail(f"unexpected index row {rel}")
        xb = expected[rel][0]
        got = open(os.path.join(data_root, rel), "rb").read()
        if got != xb:
            fail(f"{rel} bytes differ from re-derivation")
        n = len(xb) // 2
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(xb), "value_count": n}
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{rel}: index {k}={r.get(k)!r} != {v!r}")
        a = array.array("h")
        a.frombytes(xb)
        if r.get("min") != min(a) or r.get("max") != max(a):
            fail(f"{rel}: index min/max mismatch")
        counts.append(n)
    total_vals = sum(counts)
    med = statistics.median(counts)
    if total_vals < 10000 and 2 * total_vals < 100000:
        fail("below volume floor")
    if med < 1000:
        fail(f"median {med} < 1000")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != 2 * total_vals:
        fail(f"manifest counts {series['sample_count']}/{series['total_size_bytes']} != "
             f"{len(rows)}/{2 * total_vals}")
    if excluded != sum(1 for p in prov.values() if p["disposition"] == "exclude"):
        fail("exclusion count mismatch")
    print(f"verify ok: {len(rows)} samples, {total_vals} values, {2 * total_vals} bytes, "
          f"median {med}, min {min(counts)}, max {max(counts)}, excluded {excluded}")


if __name__ == "__main__":
    main()
