#!/usr/bin/env python3
"""Independent verifier for nist_mds2_2719_iontof_tofsims_ion_image_index_u8.

Does not import scripts/tofsims.py. Re-parses the pinned central directory,
re-inflates every m/z channel member from the downloaded byte runs, decodes the
TIFF/PackBits strips with its own code, re-applies the same degenerate and
duplicate rules, and compares every emitted sample and index row byte-for-byte
and field-for-field. Also checks manifest scope, floors and the 1 GB cap.

usage: verify.py --data-root DIR --manifest FILE
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import statistics
import struct
import sys
import tomllib
import zlib

DATASET_ID = "nist_mds2_2719_iontof_tofsims_ion_image_index_u8"
SERIES_ID = "tofsims_ion_image_index_u8"
CD_SHA256 = "a797bdc7bf9bf561c19ea052ca983213042f165a40490297df3fac5bbfeabae2"
CD_OFFSET = 5_734_172_598
RUNS = [(90, 13_615_329, "Acetaminophen_Particles"),
        (14_714_267, 46_597_949, "IJP_Acetaminophen_Array_1"),
        (47_104_485, 83_916_603, "IJP_Acetaminophen_Array_2"),
        (84_421_733, 162_857_048, "IJP_Acetaminophen_Array_3"),
        (163_754_093, 169_555_516, "Migraine_Medicine_Particles")]
KEYS = {"Acetaminophen_Particles": ("acetaminophen_particles", 512),
        "IJP_Acetaminophen_Array_1": ("ijp_array1", 768),
        "IJP_Acetaminophen_Array_2": ("ijp_array2", 768),
        "IJP_Acetaminophen_Array_3": ("ijp_array3", 768),
        "Migraine_Medicine_Particles": ("migraine_particles", 256)}
EXPECTED_CHANNELS = 1280
PAT = re.compile(r"^ToF-SIMS-NMFk NIST Data Publication/([A-Za-z_0-9]+)/(.+) \((\d+)\) - ([0-9.]+) u\.tif$")
MIN_LEVELS = 3
MAX_MODE_SHARE = 0.95


def fail(msg: str):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def cd_entries(buf: bytes):
    pos, res = 0, []
    while pos < len(buf):
        if buf[pos:pos + 4] != b"PK\x01\x02":
            fail(f"central directory signature at {pos}")
        flags, method = struct.unpack_from("<HH", buf, pos + 8)
        crc, csize, usize = struct.unpack_from("<III", buf, pos + 16)
        nlen, elen, clen = struct.unpack_from("<HHH", buf, pos + 28)
        loff = struct.unpack_from("<I", buf, pos + 42)[0]
        name = buf[pos + 46:pos + 46 + nlen].decode("cp437")
        ex = buf[pos + 46 + nlen:pos + 46 + nlen + elen]
        j = 0
        while j + 4 <= len(ex):
            hid, hsz = struct.unpack_from("<HH", ex, j)
            if hid == 1:
                vals = list(struct.unpack_from("<%dQ" % (hsz // 8), ex, j + 4))
                if usize == 0xFFFFFFFF:
                    usize = vals.pop(0)
                if csize == 0xFFFFFFFF:
                    csize = vals.pop(0)
                if loff == 0xFFFFFFFF:
                    loff = vals.pop(0)
            j += 4 + hsz
        res.append((loff, name, method, flags, crc, csize, usize))
        pos += 46 + nlen + elen + clen
    return res


def unpackbits(data: bytes, want: int) -> bytearray:
    res = bytearray()
    j = 0
    while j < len(data):
        n = data[j] - 256 if data[j] > 127 else data[j]
        j += 1
        if n >= 0:
            res.extend(data[j:j + n + 1])
            if j + n + 1 > len(data):
                fail("literal overrun")
            j += n + 1
        elif n != -128:
            if j >= len(data):
                fail("replicate overrun")
            res.extend(data[j:j + 1] * (1 - n))
            j += 1
        if len(res) > want:
            fail("PackBits row overrun")
    if len(res) != want:
        fail(f"PackBits row length {len(res)} != {want}")
    return res


def tiff_pixels(t: bytes, side: int) -> bytes:
    if t[:4] != b"II*\x00":
        fail("TIFF byte order")
    ifd = struct.unpack_from("<I", t, 4)[0]
    cnt = struct.unpack_from("<H", t, ifd)[0]
    ent = {}
    for i in range(cnt):
        tag, typ, n, v = struct.unpack_from("<HHII", t, ifd + 2 + 12 * i)
        ent[tag] = (typ, n, v, ifd + 2 + 12 * i + 8)

    def arr(tag):
        typ, n, v, at = ent[tag]
        sz = {3: 2, 4: 4}[typ]
        fmt = {3: "H", 4: "I"}[typ]
        src = at if sz * n <= 4 else v
        return struct.unpack_from("<%d%s" % (n, fmt), t, src)

    def one(tag):
        return arr(tag)[0]

    if one(256) != side or one(257) != side:
        fail(f"raster size {one(256)}x{one(257)} != {side}")
    if (one(258), one(259), one(262), one(277), one(278)) != (8, 32773, 3, 1, 1):
        fail("TIFF bits/compression/photometric/spp/rows-per-strip mismatch")
    if ent[320][1] != 768:
        fail("ColorMap length")
    offs, cnts = arr(273), arr(279)
    if len(offs) != side:
        fail("strip count")
    out = bytearray()
    for o, c in zip(offs, cnts):
        out += unpackbits(t[o:o + c], side)
    return bytes(out)


def peak_count(levels) -> int:
    for m in range(1, 256):
        ok = True
        for v in levels:
            k = round(v * m / 255)
            if not any(0 <= kk <= m and int(kk * 255 / m + 0.5) == v for kk in (k - 1, k, k + 1)):
                ok = False
                break
        if ok:
            return m
    return 255


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx = os.path.join(root, "index", DATASET_ID, "samples.jsonl")

    cd = open(os.path.join(dl, "cd.bin"), "rb").read()
    if hashlib.sha256(cd).hexdigest() != CD_SHA256:
        fail("central directory sha256")
    ents = sorted(cd_entries(cd))
    ends = {e[0]: (ents[i + 1][0] if i + 1 < len(ents) else CD_OFFSET) for i, e in enumerate(ents)}

    rows = {}
    for line in open(idx):
        r = json.loads(line)
        if r["sample_path"] in rows:
            fail(f"duplicate index row {r['sample_path']}")
        rows[r["sample_path"]] = r

    expected = []
    n_ch = 0
    seen = {}
    dropped = 0
    for k, (s, e, folder) in enumerate(RUNS):
        path = os.path.join(dl, "runs", f"run{k}_{folder}.zipspan")
        span = open(path, "rb").read()
        if len(span) != e - s:
            fail(f"{path} length")
        key, side = KEYS[folder]
        for (off, name, method, flags, crc, csize, usize) in ents:
            if not (s <= off < e):
                continue
            m = PAT.match(name)
            if not m or m.group(1) != folder:
                fail(f"unexpected member inside run {k}: {name}")
            n_ch += 1
            r0 = off - s
            if span[r0:r0 + 4] != b"PK\x03\x04":
                fail(f"{name}: local header")
            nl, el = struct.unpack_from("<HH", span, r0 + 26)
            if span[r0 + 30:r0 + 30 + nl].decode("cp437") != name or method != 8:
                fail(f"{name}: local name/method")
            d0 = r0 + 30 + nl + el
            if d0 + csize != ends[off] - s:
                fail(f"{name}: member data span")
            raw = zlib.decompress(span[d0:d0 + csize], -15)
            if len(raw) != usize or zlib.crc32(raw) != crc:
                fail(f"{name}: inflate size/CRC")
            px = tiff_pixels(raw, side)
            hist = collections.Counter(px)
            top = max(hist.values())
            sha = hashlib.sha256(px).hexdigest()
            if len(hist) < MIN_LEVELS or top > MAX_MODE_SHARE * len(px) or sha in seen:
                dropped += 1
                continue
            seen[sha] = name
            sp = os.path.join("samples", DATASET_ID, SERIES_ID,
                              f"{key}_p{int(m.group(3)):03d}_mz{m.group(4)}.u8")
            expected.append(sp)
            r = rows.get(sp)
            if r is None:
                fail(f"missing index row {sp}")
            fp = os.path.join(root, sp)
            if not os.path.isfile(fp) or open(fp, "rb").read() != px:
                fail(f"{sp}: sample bytes differ from re-decoded TIFF")
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                    "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                    "sample_size_bytes": len(px), "value_count": len(px), "shape": [side, side],
                    "folder": folder, "peak_index": int(m.group(3)), "mz_u": m.group(4),
                    "zip_member": name.split("/", 1)[1], "sha256": sha,
                    "distinct_levels": len(hist), "min": min(hist), "max": max(hist),
                    "zero_fraction": round(hist.get(0, 0) / len(px), 6),
                    "mode_share": round(top / len(px), 6),
                    "inferred_peak_count": peak_count(sorted(hist))}
            for f, v in want.items():
                if r.get(f) != v:
                    fail(f"{sp}: index field {f}={r.get(f)!r}, expected {v!r}")
            if max(hist) != 255:
                fail(f"{sp}: max index {max(hist)} != 255")
    if n_ch != EXPECTED_CHANNELS:
        fail(f"{n_ch} channel members in runs, expected {EXPECTED_CHANNELS}")
    if sorted(expected) != sorted(rows):
        fail("index rows differ from the re-derived sample set")
    on_disk = sorted(os.listdir(sdir))
    if on_disk != sorted(os.path.basename(p) for p in expected):
        fail("sample directory holds files outside the re-derived set")

    sizes = [rows[p]["value_count"] for p in expected]
    total = sum(sizes)
    med = statistics.median(sizes)
    if total < 10_000 or med < 1_000:
        fail(f"floor: total {total}, median {med}")
    if total > 1_000_000_000:
        fail(f"cap: {total} bytes")

    man = tomllib.load(open(a.manifest, "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series")
    if ser[0]["sample_count"] != len(expected) or ser[0]["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
             f"!= realized {len(expected)}/{total}")
    shapes = collections.Counter(tuple(rows[p]["shape"]) for p in expected)
    print(f"verify ok: {len(expected)} samples, {total} bytes, median {med:.0f} values, "
          f"{dropped} dropped of {n_ch}, shapes {dict(shapes)}")


if __name__ == "__main__":
    main()
