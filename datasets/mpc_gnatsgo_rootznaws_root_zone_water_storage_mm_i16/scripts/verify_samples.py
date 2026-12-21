#!/usr/bin/env python3
"""Independent re-derivation and checks for the gNATSGO rootznaws int16 samples.

Usage: verify_samples.py RECIPE_DIR DOWNLOAD_DIR DATA_ROOT
       verify_samples.py selftest

Does not import the build helpers: it re-parses the pinned plan, walks the
TIFF IFD chain with its own minimal reader, inflates IFD 3 tiles with
zlib.decompressobj, assembles rows through memoryviews, byte-compares every
sample, re-checks IFD3[i][j] == IFD0[8i][8j] on the downloaded native tile
(IFD 0 pointers re-read from the header), and recomputes all content checks
(same -9999 nodata policy as build).
"""
from __future__ import annotations

import array
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "mpc_gnatsgo_rootznaws_root_zone_water_storage_mm_i16"
SERIES_ID = "rootznaws_mm_i16"
NODATA = -9999
EXPECTED_SAMPLES = 50
SIDE = 2048
# same thresholds as build (gnatsgo_cog.BOUNDS), restated independently
MAX_FILL = 0.50
MIN_DISTINCT = 16
MIN_RANGE = 50
VAL_LO, VAL_HI = 0, 1500
MAX_TOP = 0.80
MIN_VEQ = 0.25
MIN_GT255 = 0.25


def u16(b, o):
    return int.from_bytes(b[o:o + 2], "little")


def u32(b, o):
    return int.from_bytes(b[o:o + 4], "little")


def ifd_n(buf: bytes, n: int) -> dict[int, list[int]]:
    """Return integer-valued tags of the n-th IFD (types SHORT/LONG only)."""
    if buf[:4] != b"II*\x00":
        raise ValueError("bad TIFF magic")
    off = u32(buf, 4)
    for _ in range(n):
        cnt = u16(buf, off)
        off = u32(buf, off + 2 + 12 * cnt)
        if off == 0:
            raise ValueError(f"IFD chain shorter than {n + 1}")
    cnt = u16(buf, off)
    tags = {}
    for i in range(cnt):
        p = off + 2 + 12 * i
        tag, typ, count = u16(buf, p), u16(buf, p + 2), u32(buf, p + 4)
        if typ not in (3, 4):
            continue
        size = 2 if typ == 3 else 4
        base = p + 8 if size * count <= 4 else u32(buf, p + 8)
        tags[tag] = [int.from_bytes(buf[base + size * j: base + size * (j + 1)], "little") for j in range(count)]
    return tags


def check_tags(t: dict, which: str) -> None:
    req = {258: [16], 259: [8], 339: [2], 322: [512], 323: [512], 277: [1]}
    for k, v in req.items():
        if t.get(k) != v:
            raise ValueError(f"{which} tag {k}={t.get(k)} expected {v}")
    if t.get(317, [1]) != [1]:
        raise ValueError(f"{which} predictor is not 1")


def inflate(blob: bytes, tw: int) -> bytes:
    d = zlib.decompressobj()
    raw = d.decompress(blob) + d.flush()
    if len(raw) != tw * tw * 2 or not d.eof:
        raise ValueError("bad inflate")
    return raw


def decode(hdr: bytes, span: bytes, span_start: int, level: int = 3) -> tuple[int, int, bytes]:
    t = ifd_n(hdr, level)
    check_tags(t, f"IFD{level}")
    w, h = t[256][0], t[257][0]
    tw = t[322][0]
    nx, ny = (w + tw - 1) // tw, (h + tw - 1) // tw
    offs, cnts = t[324], t[325]
    if len(offs) != nx * ny:
        raise ValueError("tile count mismatch")
    out = bytearray(w * h * 2)
    mv = memoryview(out)
    for k in range(nx * ny):
        lo = offs[k] - span_start
        if lo < 0 or lo + cnts[k] > len(span):
            raise ValueError(f"tile {k} outside span")
        src = memoryview(inflate(span[lo: lo + cnts[k]], tw))
        tx, ty = k % nx, k // nx
        cols = min(tw, w - tx * tw)
        for y in range(min(tw, h - ty * tw)):
            dst = ((ty * tw + y) * w + tx * tw) * 2
            mv[dst: dst + cols * 2] = src[y * tw * 2: (y * tw + cols) * 2]
    return w, h, bytes(out)


def i16(raw: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def native_check(hdr: bytes, sample: bytes, w: int, k0: int, ifd0_blob: bytes, level: int = 3) -> tuple[int, int, int]:
    """Count positions where sample[i][j] == IFD0[f*i][f*j] inside native tile k0."""
    t0 = ifd_n(hdr, 0)
    check_tags(t0, "IFD0")
    if t0[325][k0] != len(ifd0_blob):
        raise ValueError("IFD0 check tile length disagrees with header bytecount")
    tw = t0[322][0]
    nx0 = (t0[256][0] + tw - 1) // tw
    f = 1 << level
    base = i16(inflate(ifd0_blob, tw))
    s = i16(sample)
    ty, tx = divmod(k0, nx0)
    r0, c0 = ty * tw // f, tx * tw // f
    eq = tot = valid = 0
    for i in range(tw // f):
        srow = s[(r0 + i) * w + c0: (r0 + i) * w + c0 + tw // f]
        brow = base[f * i * tw: (f * i + 1) * tw: f]
        for a, b in zip(srow, brow):
            tot += 1
            if a == b:
                eq += 1
                valid += a != NODATA
    return eq, tot, valid


def content(raw: bytes, w: int, h: int) -> dict:
    a = i16(raw)
    counts: dict[int, int] = {}
    for v in a:
        counts[v] = counts.get(v, 0) + 1
    nod = counts.pop(NODATA, 0)
    keys = list(counts)
    valid = len(a) - nod
    veq = tot = 0
    for r in range(0, h - 1, 16):
        row, nxt = a[r * w:(r + 1) * w], a[(r + 1) * w:(r + 2) * w]
        veq += sum(map(lambda x, y: x == y, row, nxt))
        tot += w
    return {
        "n": len(a), "nod": nod, "distinct": len(keys),
        "min": min(keys) if keys else None, "max": max(keys) if keys else None,
        "gt255": (sum(c for v, c in counts.items() if v > 255) / valid) if valid else 0.0,
        "top": max(counts.values()) / len(a) if keys else 1.0,
        "veq": veq / tot,
    }


def read_plan(path: str) -> list[dict]:
    lines = open(path, encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]


def selftest() -> None:
    # Hand-built 4-IFD int16 TIFF: IFD0 = 1200x1040 (3x3 tiles of 512), IFD3 = 150x130 (1 tile),
    # IFD3 taken as IFD0[8i][8j]; a second variant shifts IFD3 by one overview row to prove the check bites.
    tw = 512
    w0, h0 = 1200, 1040
    full = [[NODATA if (i // 40 + j // 70) % 13 == 0 else ((i // 24) * 31 + (j // 36) * 7) % 700
             for j in range(w0)] for i in range(h0)]

    def tiles_of(grid, w, h):
        out = []
        for ty in range((h + tw - 1) // tw):
            for tx in range((w + tw - 1) // tw):
                t = array.array("h", [NODATA]) * (tw * tw)
                for y in range(tw):
                    i = ty * tw + y
                    if i >= h:
                        break
                    for x in range(min(tw, w - tx * tw)):
                        t[y * tw + x] = grid[i][tx * tw + x]
                if sys.byteorder != "little":
                    t.byteswap()
                out.append(zlib.compress(t.tobytes()))
        return out

    for shift, expect_ok in ((0, True), (1, False)):
        levels = []
        for lv in range(4):
            f = 1 << lv
            w, h = (w0 + f - 1) // f, (h0 + f - 1) // f
            g = [[full[min(f * i + (8 * shift if lv == 3 else 0), h0 - 1)][f * j] for j in range(w)] for i in range(h)]
            levels.append((w, h, g, tiles_of(g, w, h)))
        body = bytearray(b"II*\x00" + b"\x00" * 4)
        ptrs = []
        for (_, _, _, tl) in levels:
            p = []
            for c in tl:
                p.append((len(body), len(c)))
                body += c
            ptrs.append(p)
        ifd_pos = []
        for lv, (w, h, _, tl) in enumerate(levels):
            n = len(tl)
            offs_at = len(body)
            body += struct.pack("<%dI" % n, *[a for a, _ in ptrs[lv]])
            cnts_at = len(body)
            body += struct.pack("<%dI" % n, *[c for _, c in ptrs[lv]])
            ent = [(256, 4, 1, w), (257, 4, 1, h), (258, 3, 1, 16), (259, 3, 1, 8), (277, 3, 1, 1),
                   (317, 3, 1, 1), (322, 3, 1, tw), (323, 3, 1, tw),
                   (324, 4, n, offs_at if n > 1 else ptrs[lv][0][0]),
                   (325, 4, n, cnts_at if n > 1 else ptrs[lv][0][1]), (339, 3, 1, 2)]
            ifd_pos.append(len(body))
            body += struct.pack("<H", len(ent))
            for tag, typ, cnt, val in ent:
                body += struct.pack("<HHI", tag, typ, cnt) + (struct.pack("<HH", val, 0) if typ == 3 else struct.pack("<I", val))
            body += b"\x00" * 4
        for a, b in zip(ifd_pos, ifd_pos[1:]):
            struct.pack_into("<I", body, a + 2 + 12 * 11, b)
        struct.pack_into("<I", body, 4, ifd_pos[0])
        body = bytes(body)
        s3, c3 = ptrs[3][0]
        gw, gh, raw = decode(body, body[s3: s3 + c3], s3)
        w3, h3, g3, _ = levels[3]
        truth = array.array("h", [v for row in g3 for v in row])
        if sys.byteorder != "little":
            truth.byteswap()
        assert (gw, gh) == (w3, h3) == (150, 130) and raw == truth.tobytes(), "verify decoder selftest mismatch"
        k0 = 4  # centre native tile (row 1, col 1)
        o0, n0 = ptrs[0][k0]
        eq, tot, _ = native_check(body, raw, gw, k0, body[o0: o0 + n0])
        if (eq == tot) != expect_ok:
            raise SystemExit(f"verify selftest FAIL: native check shift={shift} gave {eq}/{tot}")
    c = content(raw, gw, gh)
    assert c["nod"] > 0 and c["min"] >= 0
    print("verify selftest ok: hand-built int16 4-IFD TIFF decoded byte-exact; stride-8 native check passes "
          "on decimated IFD3 and fails on one shifted by one overview row")


def main() -> None:
    if sys.argv[1:] == ["selftest"]:
        selftest()
        return
    recipe, dl, root = sys.argv[1:4]
    errors: list[str] = []
    manifest = tomllib.load(open(os.path.join(recipe, "manifest.toml"), "rb"))
    series = {s["id"]: s for s in manifest["series"]}
    s = series.get(SERIES_ID)
    if s is None or s.get("role") != "primary" or s.get("numeric_kind") != "int" or s.get("bit_width") != 16:
        raise SystemExit("FATAL: manifest lacks primary int16 series " + SERIES_ID)
    plan = read_plan(os.path.join(recipe, "sources.tsv"))
    if len(plan) != EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL: plan has {len(plan)} rows, expected {EXPECTED_SAMPLES}")
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(ln) for ln in open(idx_path, encoding="utf-8") if ln.strip()]
    by_item = {r["item_id"]: r for r in rows}
    if len(rows) != len(plan) or set(by_item) != {p["item_id"] for p in plan}:
        raise SystemExit("FATAL: index rows do not match the pinned plan items")
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(f"{p['item_id']}.bin" for p in plan):
        raise SystemExit(f"FATAL: sample directory content mismatch ({len(on_disk)} files)")
    total = 0
    shas = set()
    fills, gts = [], []
    for p in plan:
        iid = p["item_id"]
        r = by_item[iid]
        hdr = open(os.path.join(dl, "tiles", f"{iid}.hdr"), "rb").read()
        if hashlib.sha256(hdr).hexdigest() != p["header_sha256"]:
            errors.append(f"{iid}: header sha256 mismatch")
            continue
        span = open(os.path.join(dl, "tiles", f"{iid}.ifd3"), "rb").read()
        start = int(p["ifd3_span_start"])
        if len(span) != int(p["ifd3_span_end"]) - start:
            errors.append(f"{iid}: span length mismatch")
            continue
        w, h, raw = decode(hdr, span, start)
        if (w, h) != (SIDE, SIDE):
            errors.append(f"{iid}: IFD3 is {w}x{h}")
        sample = open(os.path.join(root, r["sample_path"]), "rb").read()
        if sample != raw:
            errors.append(f"{iid}: sample bytes differ from independent decode")
            continue
        k0 = int(p["ifd0_check_tile_index"])
        t0 = open(os.path.join(dl, "tiles", f"{iid}.ifd0t"), "rb").read()
        eq, tot, valid_eq = native_check(hdr, sample, w, k0, t0)
        if eq != tot or valid_eq < tot // 4:
            errors.append(f"{iid}: stride-8 native check {eq}/{tot} (valid {valid_eq})")
        sha = hashlib.sha256(sample).hexdigest()
        exp_meta = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                    "endianness": "little", "element_size_bytes": 2,
                    "sample_size_bytes": len(sample), "value_count": w * h, "sha256": sha,
                    "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{iid}.bin", "source_ifd": 3,
                    "decimation_check_matched": eq, "decimation_check_compared": tot}
        for k, v in exp_meta.items():
            if r.get(k) != v:
                errors.append(f"{iid}: index {k}={r.get(k)!r}, expected {v!r}")
        c = content(sample, w, h)
        fill = c["nod"] / c["n"]
        fills.append(fill)
        gts.append(c["gt255"])
        if fill > MAX_FILL:
            errors.append(f"{iid}: fill {fill:.4f} > {MAX_FILL}")
        if c["distinct"] < MIN_DISTINCT or c["min"] is None or c["max"] - c["min"] < MIN_RANGE:
            errors.append(f"{iid}: degenerate (distinct={c['distinct']})")
        elif not (VAL_LO <= c["min"] and c["max"] <= VAL_HI):
            errors.append(f"{iid}: values outside [{VAL_LO},{VAL_HI}] mm")
        if c["top"] >= MAX_TOP:
            errors.append(f"{iid}: one value covers {c['top']:.3f}")
        if c["veq"] < MIN_VEQ:
            errors.append(f"{iid}: vertical equality {c['veq']:.3f} < {MIN_VEQ}")
        if c["gt255"] < MIN_GT255:
            errors.append(f"{iid}: only {c['gt255']:.3f} of valid values exceed 255")
        if r.get("min_valid") != c["min"] or r.get("max_valid") != c["max"] or r.get("nodata_count") != c["nod"] \
                or r.get("distinct_valid_values") != c["distinct"] or abs(r.get("gt255_share_of_valid", -1) - c["gt255"]) > 1e-6:
            errors.append(f"{iid}: index stats disagree with recomputation")
        total += len(sample)
        shas.add(sha)
        print(f"ok {iid} fill={fill:.4f} distinct={c['distinct']} range={c['min']}..{c['max']} "
              f"gt255={c['gt255']:.3f} veq={c['veq']:.3f} native={eq}/{tot}", flush=True)
    if len(shas) != len(plan) and not errors:
        errors.append("duplicate samples")
    if s.get("sample_count") != len(rows):
        errors.append(f"manifest sample_count {s.get('sample_count')} != {len(rows)}")
    if s.get("total_size_bytes") != total:
        errors.append(f"manifest total_size_bytes {s.get('total_size_bytes')} != {total}")
    if total > 1_000_000_000:
        errors.append("primary bytes exceed 1 GB")
    if errors:
        for e in errors:
            print("ERROR:", e, file=sys.stderr)
        raise SystemExit(f"FATAL: verify found {len(errors)} problem(s)")
    print(f"verify_ok samples={len(rows)} bytes={total} fill_min={min(fills):.4f} fill_max={max(fills):.4f} "
          f"gt255_min={min(gts):.3f} gt255_max={max(gts):.3f}")


if __name__ == "__main__":
    main()
