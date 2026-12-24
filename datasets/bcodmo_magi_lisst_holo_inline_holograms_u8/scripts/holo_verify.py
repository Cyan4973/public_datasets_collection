#!/usr/bin/env python3
"""Independent verifier for bcodmo_magi_lisst_holo_inline_holograms_u8.

Does not import holo_tool.py. Re-walks the pinned central directory with its
own parser, re-derives the slot selection (canonical 004-NNNN.pgm members in
central-directory order, every 40th, degenerate frames replaced by the next
member of the window), re-inflates every candidate span, and checks that each
sample file is byte-identical to the re-extracted pixel block, that index rows
carry the required fields and values, that no sample is degenerate or
duplicated, that the sample directory holds exactly the indexed files, and
that the manifest's sample_count and total_size_bytes match.
usage: holo_verify.py <data_root> <recipe_dir>
"""
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib

DATASET_ID = "bcodmo_magi_lisst_holo_inline_holograms_u8"
SERIES_ID = "lisst_holo_hologram_u8"
CD_SHA256 = "3c4fd7df29462d5ae73a9f21eea3a000793b490bb6c51a0b3deec46c398772fc"
CD_OFFSET = 12255454910
HEADER = b"P5\n1600 1200 255\n"
NPIX = 1600 * 1200
FAIL = []


def fail(msg):
    FAIL.append(msg)
    print("FAIL:", msg)


def walk_cd(data):
    ents, p = [], 0
    while p < len(data):
        assert data[p:p + 4] == b"PK\x01\x02", f"bad CD signature at {p}"
        flags, method = struct.unpack_from("<HH", data, p + 8)
        crc, cs, us = struct.unpack_from("<III", data, p + 16)
        nl, el, cl = struct.unpack_from("<HHH", data, p + 28)
        lo = struct.unpack_from("<I", data, p + 42)[0]
        name = data[p + 46:p + 46 + nl].decode()
        ex = data[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q < len(ex):
            tag, ln = struct.unpack_from("<HH", ex, q)
            if tag == 1:
                vals = list(struct.unpack_from("<" + "Q" * (ln // 8), ex, q + 4))
                if us == 0xFFFFFFFF:
                    us = vals.pop(0)
                if cs == 0xFFFFFFFF:
                    cs = vals.pop(0)
                if lo == 0xFFFFFFFF:
                    lo = vals.pop(0)
            q += 4 + ln
        ents.append(dict(name=name, flags=flags, method=method, crc=crc, cs=cs, us=us, lo=lo))
        p += 46 + nl + el + cl
    for a, b in zip(ents, ents[1:] + [None]):
        a["hi"] = (b["lo"] if b else CD_OFFSET) - 1
    return ents


def extract(path, e):
    blob = open(path, "rb").read()
    if len(blob) != e["hi"] - e["lo"] + 1:
        raise ValueError("span length")
    if blob[:4] != b"PK\x03\x04":
        raise ValueError("local signature")
    nl, el = struct.unpack_from("<HH", blob, 26)
    if blob[30:30 + nl].decode() != e["name"]:
        raise ValueError("local name")
    raw = zlib.decompress(blob[30 + nl + el:30 + nl + el + e["cs"]], -15)
    if len(raw) != e["us"] or zlib.crc32(raw) != e["crc"]:
        raise ValueError("inflate size / CRC")
    if not raw.startswith(HEADER) or len(raw) - len(HEADER) - NPIX != 2048:
        raise ValueError("PGM layout")
    trailer = raw[len(HEADER) + NPIX:]
    if trailer[182:186] != b"1493":
        raise ValueError("trailer serial")
    return raw[len(HEADER):len(HEADER) + NPIX]


def stats(px):
    counts = [px.count(bytes([v])) for v in range(256)]
    present = [v for v in range(256) if counts[v]]
    return dict(min=present[0], max=present[-1], distinct=len(present),
                mode_share=max(counts) / NPIX, mean=sum(v * c for v, c in enumerate(counts)) / NPIX)


def bad_frame(s):
    return s["max"] - s["min"] < 64 or s["mode_share"] > 0.5


def main():
    root, recipe = sys.argv[1], sys.argv[2]
    dl = os.path.join(root, "downloads", DATASET_ID)
    cd = open(os.path.join(dl, "cd.bin"), "rb").read()
    if hashlib.sha256(cd).hexdigest() != CD_SHA256:
        fail("central directory sha256 mismatch")
        return 1
    allents = walk_cd(cd)
    if len(allents) != 9142:
        fail(f"{len(allents)} CD entries")
    canon = [e for e in allents if re.fullmatch(r"004-\d{4}\.pgm", e["name"])]
    extras = [e["name"] for e in allents if e not in canon]
    if extras != ["004-2427 copy.pgm", "004-4225 copy.pgm"] or len(canon) != 9140:
        fail(f"unexpected non-canonical members {extras} / canonical {len(canon)}")
    for e in allents:
        if e["method"] != 8 or e["us"] != len(HEADER) + NPIX + 2048:
            fail(f"{e['name']}: method/size")

    expected = []
    for slot in range((len(canon) + 39) // 40):
        for k in range(40):
            i = slot * 40 + k
            if i >= len(canon):
                break
            e = canon[i]
            path = os.path.join(dl, "members", e["name"][:-4] + ".zipspan")
            px = extract(path, e)
            s = stats(px)
            if bad_frame(s):
                continue
            expected.append((slot, k, e, px, s))
            break
    print(f"re-derived {len(expected)} selected frames from {len(canon)} canonical members")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(idx_path)]
    if len(rows) != len(expected):
        fail(f"index rows {len(rows)} != re-derived selection {len(expected)}")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    seen = set()
    total = 0
    for row, (slot, k, e, px, s) in zip(rows, expected):
        req = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, numeric_kind="uint", bit_width=8,
                   endianness="little", element_size_bytes=1, sample_size_bytes=NPIX, value_count=NPIX,
                   source_member=e["name"], slot=slot, attempt=k)
        for key, val in req.items():
            if row.get(key) != val:
                fail(f"{e['name']}: index {key}={row.get(key)!r} expected {val!r}")
        path = os.path.join(root, row["sample_path"])
        if os.path.dirname(os.path.abspath(path)) != os.path.abspath(sdir):
            fail(f"{row['sample_path']} outside the series directory")
        data = open(path, "rb").read()
        if data != px:
            fail(f"{row['sample_path']}: bytes differ from re-extracted {e['name']}")
        if row.get("sha256") != hashlib.sha256(data).hexdigest():
            fail(f"{row['sample_path']}: sha256 field")
        if (row.get("min"), row.get("max"), row.get("distinct")) != (s["min"], s["max"], s["distinct"]):
            fail(f"{row['sample_path']}: min/max/distinct fields")
        if abs(row.get("mean", -1) - s["mean"]) > 1e-3:
            fail(f"{row['sample_path']}: mean field")
        if bad_frame(s) or s["distinct"] < 64:
            fail(f"{row['sample_path']}: degenerate frame")
        h = hashlib.sha256(data).digest()
        if h in seen:
            fail(f"{row['sample_path']}: duplicate frame")
        seen.add(h)
        total += len(data)
    on_disk = sorted(os.listdir(sdir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in rows):
        fail("sample directory does not match index")

    man = tomllib.load(open(os.path.join(recipe, "manifest.toml"), "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    else:
        ser = ser[0]
        if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
            fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
                 f"!= realized {len(rows)}/{total}")
    means = sorted(s["mean"] for *_x, s in expected)
    print(f"samples={len(rows)} bytes={total} mean_range={means[0]:.2f}..{means[-1]:.2f}" if means else "no samples")
    if len(rows) < 200:
        fail(f"only {len(rows)} samples")
    if FAIL:
        print(f"verify FAILED with {len(FAIL)} problems")
        return 1
    print("verify OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
