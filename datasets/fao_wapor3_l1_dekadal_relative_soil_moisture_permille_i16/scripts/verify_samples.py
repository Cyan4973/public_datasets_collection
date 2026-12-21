#!/usr/bin/env python3
"""Independent verifier for fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16.

Does NOT import wapor_cog.py. It re-walks each local COG prefix with its own
BigTIFF reader, decodes IFD 6 with a separate prefix/suffix-table LZW decoder,
re-crops the 1920x960 overview, byte-compares against the sample, and
re-checks the -9999 nodata policy, value bounds, fill and degeneracy, the
sample index fields and the manifest totals.

Usage: verify_samples.py selftest
       verify_samples.py RECIPE_DIR DOWNLOAD_DIR DATA_ROOT
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "fao_wapor3_l1_dekadal_relative_soil_moisture_permille_i16"
SERIES_ID = "rsm_d_ov6_i16"
W, H, T = 1920, 960, 256
NODATA = -9999
MAX_CODE = 1000  # permille of available water (field capacity)


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


# ---------------- LZW, prefix/suffix table, code-at-a-time -----------------
def unlzw(src: bytes, want: int) -> bytes:
    prefix = [0] * 4096
    suffix = list(range(256)) + [0] * 3840
    length = [1] * 256 + [0] * 3840
    out = bytearray()
    bits = int.from_bytes(src, "big")
    total = len(src) * 8
    pos = 0
    nxt = 258
    width = 9
    old = -1
    while True:
        if pos + width > total:
            fail("LZW stream ended without EOI")
        code = (bits >> (total - pos - width)) & ((1 << width) - 1)
        pos += width
        if code == 257:
            break
        if code == 256:
            nxt, width, old = 258, 9, -1
            continue
        if old < 0:
            if code > 255:
                fail("LZW bad first code")
            out.append(code)
            old = code
            continue
        if code < nxt:
            c = code
            kwk = False
        elif code == nxt:
            c = old
            kwk = True
        else:
            fail("LZW code beyond table")
        s = bytearray(length[c])
        i = length[c] - 1
        while c >= 256:
            s[i] = suffix[c]
            c = prefix[c]
            i -= 1
        s[0] = c
        if kwk:
            s.append(s[0])
        if nxt < 4096:
            prefix[nxt] = old
            suffix[nxt] = s[0]
            length[nxt] = length[old] + 1
            nxt += 1
        out += s
        old = code
        if nxt + 1 >= (1 << width) and width < 12:
            width += 1
    if len(out) != want:
        fail(f"LZW produced {len(out)} bytes, expected {want}")
    return bytes(out)


def lzw_compress(data: bytes) -> bytes:
    """Tiny encoder for the self-test only (no clears)."""
    table = {bytes([i]): i for i in range(256)}
    nxt, width, acc, nb = 258, 9, 0, 0
    out = bytearray()

    def put(c):
        nonlocal acc, nb
        acc = (acc << width) | c
        nb += width
        while nb >= 8:
            nb -= 8
            out.append((acc >> nb) & 255)

    put(256)
    w = b""
    for ch in data:
        wc = w + bytes([ch])
        if wc in table:
            w = wc
            continue
        put(table[w])
        if nxt < 4094:
            table[wc] = nxt
            nxt += 1
            if nxt >= (1 << width) and width < 12:
                width += 1
        w = bytes([ch])
    if w:
        put(table[w])
        if nxt < 4094:
            nxt += 1
            if nxt >= (1 << width) and width < 12:
                width += 1
    put(257)
    if nb:
        out.append((acc << (8 - nb)) & 255)
    return bytes(out)


# ---------------- BigTIFF walk ----------------------------------------------
def ifd_chain(buf: bytes) -> list[dict]:
    if buf[:8] != b"II\x2b\x00\x08\x00\x00\x00":
        fail("not a little-endian BigTIFF")
    (off,) = struct.unpack_from("<Q", buf, 8)
    out = []
    while off:
        (n,) = struct.unpack_from("<Q", buf, off)
        d = {}
        for k in range(n):
            e = off + 8 + 20 * k
            tag, typ, cnt = struct.unpack_from("<HHQ", buf, e)
            size = {2: 1, 3: 2, 4: 4, 12: 8, 16: 8}.get(typ)
            if size is None:
                d[tag] = None
                continue
            nbytes = size * cnt
            p = e + 12 if nbytes <= 8 else struct.unpack_from("<Q", buf, e + 12)[0]
            raw = buf[p:p + nbytes]
            if len(raw) != nbytes:
                fail(f"tag {tag} value outside prefix")
            if typ == 2:
                d[tag] = raw.rstrip(b"\x00").decode("ascii", "replace")
            else:
                d[tag] = struct.unpack("<%d%s" % (cnt, {3: "H", 4: "I", 12: "d", 16: "Q"}[typ]), raw)
        d["@"] = off
        out.append(d)
        (off,) = struct.unpack_from("<Q", buf, off + 8 + 20 * n)
        if len(out) > 20:
            fail("IFD chain too long")
    return out


def rederive(buf: bytes) -> bytes:
    chain = ifd_chain(buf)
    if len(chain) != 10:
        fail(f"{len(chain)} IFDs (want 10)")
    if chain[0][256][0] != 122880 or chain[0][257][0] != 61440:
        fail("IFD0 size")
    t = chain[6]
    expect = {256: W, 257: H, 254: 1, 258: 16, 259: 5, 277: 1, 317: 1, 322: T, 323: T, 339: 2}
    for tag, v in expect.items():
        if t.get(tag) != (v,):
            fail(f"IFD6 tag {tag}={t.get(tag)} want {v}")
    if t.get(42113) != "-9999":
        fail("IFD6 nodata tag")
    offs, cnts = t[324], t[325]
    tiles_x, tiles_y = (W + T - 1) // T, (H + T - 1) // T
    if len(offs) != tiles_x * tiles_y:
        fail("IFD6 tile count")
    rows = [bytearray() for _ in range(H)]
    for k in range(len(offs)):
        ty, tx = k // tiles_x, k % tiles_x
        tile = unlzw(buf[offs[k]:offs[k] + cnts[k]], T * T * 2)
        cw = min(T, W - tx * T) * 2
        for r in range(T):
            y = ty * T + r
            if y < H:
                rows[y] += tile[r * T * 2:r * T * 2 + cw]
    out = b"".join(rows)
    if len(out) != W * H * 2:
        fail("stitched size")
    return out


def semantics(raw: bytes, label: str) -> dict:
    vals = struct.unpack("<%dh" % (len(raw) // 2), raw)
    c = Counter(vals)
    n = len(vals)
    nod = c.get(NODATA, 0)
    valid = {v: k for v, k in c.items() if v != NODATA}
    if not valid:
        fail(f"{label}: no valid pixels")
    lo, hi = min(valid), max(valid)
    if lo < 0 or hi > MAX_CODE:
        fail(f"{label}: valid range {lo}..{hi} outside [0, {MAX_CODE}] (only -9999 may be negative)")
    if (n - nod) < 0.15 * n:
        fail(f"{label}: valid fraction below 0.15")
    if len(valid) < 500:
        fail(f"{label}: {len(valid)} distinct valid values")
    top_v, top_n = c.most_common(1)[0]
    if top_n >= 0.80 * n:
        fail(f"{label}: value {top_v} covers {top_n / n:.3f} of pixels")
    return {"nodata": nod, "distinct_valid": len(valid), "min_valid": lo, "max_valid": hi,
            "zeros": c.get(0, 0), "fulls": c.get(MAX_CODE, 0),
            "above_u8": sum(k for v, k in valid.items() if v > 255), "top_value": top_v, "top_n": top_n}


def check_one(args: tuple) -> dict:
    dekad, prefix_path, sample_path = args
    sample = Path(sample_path).read_bytes()
    ref = rederive(Path(prefix_path).read_bytes())
    if ref != sample:
        fail(f"{dekad}: re-derived raster differs from sample")
    st = semantics(sample, dekad)
    st["dekad"] = dekad
    st["sha256"] = hashlib.sha256(sample).hexdigest()
    return st


def manifest_numbers(text: str) -> tuple[int, int]:
    sc = re.search(r"^sample_count\s*=\s*(\d+)", text, re.M)
    tb = re.search(r"^total_size_bytes\s*=\s*(\d+)", text, re.M)
    if not sc or not tb:
        fail("manifest sample_count/total_size_bytes not found")
    return int(sc.group(1)), int(tb.group(1))


def main() -> int:
    if sys.argv[1:] == ["selftest"]:
        import random
        rnd = random.Random(3)
        for data in (b"A" * 5000, b"ABABABAB" * 900, bytes(rnd.randrange(256) for _ in range(20000)),
                     bytes(rnd.randrange(4) for _ in range(60000))):
            if unlzw(lzw_compress(data), len(data)) != data:
                fail("selftest LZW round trip")
        print("verify_selftest_ok")
        return 0
    recipe, dl, root = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    plan_lines = (recipe / "sources.tsv").read_text().splitlines()
    head = plan_lines[0].split("\t")
    plan = [dict(zip(head, ln.split("\t"))) for ln in plan_lines[1:] if ln.strip()]
    dekads = [p["dekad"] for p in plan]
    if dekads != sorted(dekads) or len(set(dekads)) != len(dekads):
        fail("plan dekads not unique/sorted")
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    if len(rows) != len(plan):
        fail(f"index has {len(rows)} rows, plan {len(plan)}")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    want_names = sorted(f"wapor3_l1_rsm_d_{m}_ov6.bin" for m in dekads)
    if on_disk != want_names:
        fail("sample directory contents differ from plan")
    jobs = []
    for p, r in zip(plan, rows):
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
               "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": W * H * 2,
               "value_count": W * H, "dekad": p["dekad"],
               "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/wapor3_l1_rsm_d_{p['dekad']}_ov6.bin"}
        for k, v in exp.items():
            if r.get(k) != v:
                fail(f"index row {p['dekad']} field {k}={r.get(k)!r} want {v!r}")
        sp = root / r["sample_path"]
        if sp.stat().st_size != W * H * 2:
            fail(f"{sp} size")
        jobs.append((p["dekad"], str(dl / "prefixes" / f"{p['raster_code']}.prefix"), str(sp)))
    with ProcessPoolExecutor(max_workers=min(32, os.cpu_count() or 4)) as ex:
        stats = list(ex.map(check_one, jobs))
    shas = set()
    for r, st in zip(rows, stats):
        for k in ("min_valid", "max_valid", "distinct_valid"):
            if r.get(k) != st[k]:
                fail(f"{st['dekad']}: index {k}={r.get(k)} recomputed {st[k]}")
        if r.get("nodata_count") != st["nodata"] or r.get("sha256") != st["sha256"]:
            fail(f"{st['dekad']}: index nodata_count/sha256 mismatch")
        if r.get("zero_count") != st["zeros"] or r.get("full_count") != st["fulls"] \
                or r.get("valid_above_255") != st["above_u8"]:
            fail(f"{st['dekad']}: index zero/full/above-255 counts mismatch")
        if st["sha256"] in shas:
            fail(f"{st['dekad']}: duplicate sample content")
        shas.add(st["sha256"])
        print(f"ok {st['dekad']} nodata={st['nodata'] / (W * H):.4f} zeros={st['zeros']} fulls={st['fulls']} "
              f"distinct={st['distinct_valid']} min={st['min_valid']} max={st['max_valid']} >255={st['above_u8']}")
    # the land mask is nearly static; report variation
    nods = {st["nodata"] for st in stats}
    if len(nods) != 1:
        print(f"note: nodata counts vary across dekads: {sorted(nods)[:5]}...")
    if any(st["above_u8"] == 0 for st in stats):
        fail("a sample has no valid value above 255: 16-bit width not exercised")
    n = W * H
    tv = sum(n - st["nodata"] for st in stats)
    print("collection: nodata_frac %.4f..%.4f; zero share of valid %.4f (all pixels %.4f); "
          "1000 share of valid %.4f (all pixels %.4f); valid>255 share %.4f" % (
              min(st["nodata"] for st in stats) / n, max(st["nodata"] for st in stats) / n,
              sum(st["zeros"] for st in stats) / tv, sum(st["zeros"] for st in stats) / (n * len(stats)),
              sum(st["fulls"] for st in stats) / tv, sum(st["fulls"] for st in stats) / (n * len(stats)),
              sum(st["above_u8"] for st in stats) / tv))
    sc, tb = manifest_numbers((recipe / "manifest.toml").read_text())
    total = sum(r["sample_size_bytes"] for r in rows)
    if sc != len(rows) or tb != total:
        fail(f"manifest sample_count/total_size_bytes {sc}/{tb} vs realized {len(rows)}/{total}")
    print(f"verify_ok samples={len(rows)} total_bytes={total} distinct_nodata_counts={len(nods)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
