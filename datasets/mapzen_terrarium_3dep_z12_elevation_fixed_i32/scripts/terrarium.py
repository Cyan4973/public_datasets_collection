#!/usr/bin/env python3
"""Strict Terrarium PNG decoder, builder and verifier (pure standard library).

Terrarium encoding (tilezen/joerd docs/formats.md):
    elevation_m = (R * 256 + G + B / 256) - 32768
The emitted int32 code is the exact fixed-point integer behind that formula,
in units of 1/256 m:
    code = R * 65536 + G * 256 + B - 32768 * 256      (= elevation_m * 256)

Subcommands:
    selftest                      synthetic PNG round trips (all filter types)
    check-png <file>...           structural check used by download.sh
    build  --repo-root R --data-dir D --sources S
    verify --repo-root R --data-dir D --sources S
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import struct
import sys
import zlib
from array import array
from pathlib import Path

DATASET_ID = "mapzen_terrarium_3dep_z12_elevation_fixed_i32"
SERIES_ID = "terrarium_elevation_i32"
WIDTH = 256
HEIGHT = 256
BPP = 3
STRIDE = WIDTH * BPP
VALUES = WIDTH * HEIGHT
OFFSET = 32768 * 256
PNG_SIG = b"\x89PNG\r\n\x1a\n"
# Plausible CONUS interior range: -100 m .. 4500 m, in 1/256 m units.
CODE_MIN = -100 * 256
CODE_MAX = 4500 * 256
EXPECTED_TILES = 324
EXPECTED_SOURCE_BYTES = 35762458


# --------------------------------------------------------------------------- PNG
class PngError(ValueError):
    pass


def parse_png(data: bytes) -> tuple[bytes, dict]:
    """Validate chunk structure; return the concatenated IDAT payload and IHDR."""
    if data[:8] != PNG_SIG:
        raise PngError("bad PNG signature")
    pos = 8
    ihdr = None
    idat = []
    idat_closed = False
    seen_iend = False
    while pos < len(data):
        if pos + 8 > len(data):
            raise PngError("truncated chunk header")
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if len(body) != length or pos + 12 + length > len(data):
            raise PngError("truncated chunk body")
        (crc,) = struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PngError(f"CRC mismatch in {ctype!r}")
        pos += 12 + length
        if ihdr is None and ctype != b"IHDR":
            raise PngError("first chunk is not IHDR")
        if ctype == b"IHDR":
            if ihdr is not None or length != 13:
                raise PngError("bad IHDR")
            w, h, depth, ctype_c, comp, filt, inter = struct.unpack(">IIBBBBB", body)
            ihdr = dict(width=w, height=h, depth=depth, color_type=ctype_c,
                        compression=comp, filter=filt, interlace=inter)
        elif ctype == b"IDAT":
            if idat_closed:
                raise PngError("non-contiguous IDAT chunks")
            idat.append(body)
        elif ctype == b"IEND":
            seen_iend = True
            if pos != len(data):
                raise PngError("trailing bytes after IEND")
            break
        else:
            if idat:
                idat_closed = True
            if ctype[0:1].isupper() and ctype not in (b"PLTE",):
                raise PngError(f"unknown critical chunk {ctype!r}")
    if not seen_iend:
        raise PngError("missing IEND")
    if not idat:
        raise PngError("no IDAT")
    want = dict(width=WIDTH, height=HEIGHT, depth=8, color_type=2,
                compression=0, filter=0, interlace=0)
    if ihdr != want:
        raise PngError(f"unsupported IHDR {ihdr}")
    return b"".join(idat), ihdr


def inflate_exact(payload: bytes) -> bytes:
    d = zlib.decompressobj()
    raw = d.decompress(payload)
    raw += d.flush()
    if not d.eof:
        raise PngError("incomplete zlib stream")
    if d.unused_data:
        raise PngError("trailing data after zlib stream")
    if len(raw) != HEIGHT * (1 + STRIDE):
        raise PngError(f"bad inflated size {len(raw)}")
    return raw


def unfilter_rows(raw: bytes) -> tuple[bytearray, list[int]]:
    """Row-oriented PNG unfilter (build path). Returns pixels and filter counts."""
    out = bytearray(HEIGHT * STRIDE)
    prev = bytearray(STRIDE)
    counts = [0] * 5
    for row in range(HEIGHT):
        base = row * (1 + STRIDE)
        ft = raw[base]
        if ft > 4:
            raise PngError(f"bad filter type {ft} at row {row}")
        counts[ft] += 1
        line = bytearray(raw[base + 1:base + 1 + STRIDE])
        if ft == 1:
            for i in range(BPP, STRIDE):
                line[i] = (line[i] + line[i - BPP]) & 0xFF
        elif ft == 2:
            for i in range(STRIDE):
                line[i] = (line[i] + prev[i]) & 0xFF
        elif ft == 3:
            for i in range(STRIDE):
                left = line[i - BPP] if i >= BPP else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif ft == 4:
            for i in range(STRIDE):
                if i >= BPP:
                    a = line[i - BPP]
                    c = prev[i - BPP]
                else:
                    a = c = 0
                b = prev[i]
                p = a + b - c
                pa = abs(p - a)
                pb = abs(p - b)
                pc = abs(p - c)
                if pa <= pb and pa <= pc:
                    pred = a
                elif pb <= pc:
                    pred = b
                else:
                    pred = c
                line[i] = (line[i] + pred) & 0xFF
        out[row * STRIDE:(row + 1) * STRIDE] = line
        prev = line
    return out, counts


def unfilter_pixels(raw: bytes) -> bytearray:
    """Independent pixel/channel-oriented unfilter (verify path)."""
    img = [[0] * STRIDE for _ in range(HEIGHT)]
    for y in range(HEIGHT):
        ft = raw[y * (1 + STRIDE)]
        if ft > 4:
            raise PngError(f"bad filter type {ft}")
        src = raw[y * (1 + STRIDE) + 1:(y + 1) * (1 + STRIDE)]
        cur = img[y]
        up = img[y - 1] if y else [0] * STRIDE
        for x in range(WIDTH):
            for ch in range(BPP):
                i = x * BPP + ch
                a = cur[i - BPP] if x else 0
                b = up[i]
                c = up[i - BPP] if x else 0
                if ft == 0:
                    pred = 0
                elif ft == 1:
                    pred = a
                elif ft == 2:
                    pred = b
                elif ft == 3:
                    pred = (a + b) // 2
                else:
                    pa, pb, pc = abs(b - c), abs(a - c), abs(a + b - 2 * c)
                    pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                cur[i] = (src[i] + pred) % 256
    return bytearray(v for row in img for v in row)


def rgb_to_codes(pix: bytes) -> array:
    r, g, b = pix[0::3], pix[1::3], pix[2::3]
    vals = array("i", [(rr << 16) + (gg << 8) + bb - OFFSET for rr, gg, bb in zip(r, g, b)])
    if len(vals) != VALUES:
        raise PngError("bad value count")
    return vals


def codes_le_bytes(vals: array) -> bytes:
    v = array("i", vals)
    if sys.byteorder != "little":
        v.byteswap()
    return v.tobytes()


def decode_tile(data: bytes, independent: bool = False) -> tuple[array, list[int] | None]:
    payload, _ = parse_png(data)
    raw = inflate_exact(payload)
    if independent:
        return rgb_to_codes(unfilter_pixels(raw)), None
    pix, counts = unfilter_rows(raw)
    return rgb_to_codes(pix), counts


# ------------------------------------------------------------------- self test
def _encode_png(pix: bytes, filters: list[int], chunk_split: int = 3) -> bytes:
    """Reference encoder used only by the self test."""
    rows = []
    prev = bytes(STRIDE)
    for y in range(HEIGHT):
        line = pix[y * STRIDE:(y + 1) * STRIDE]
        ft = filters[y % len(filters)]
        enc = bytearray(STRIDE)
        for i in range(STRIDE):
            a = line[i - BPP] if i >= BPP else 0
            b = prev[i]
            c = prev[i - BPP] if i >= BPP else 0
            if ft == 0:
                pred = 0
            elif ft == 1:
                pred = a
            elif ft == 2:
                pred = b
            elif ft == 3:
                pred = (a + b) >> 1
            else:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
            enc[i] = (line[i] - pred) & 0xFF
        rows.append(bytes([ft]) + bytes(enc))
        prev = line
    comp = zlib.compress(b"".join(rows), 9)

    def chunk(t: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 2, 0, 0, 0)
    parts = [PNG_SIG, chunk(b"IHDR", ihdr)]
    step = max(1, len(comp) // chunk_split + 1)
    for k in range(0, len(comp), step):
        parts.append(chunk(b"IDAT", comp[k:k + step]))
    parts.append(chunk(b"IEND", b""))
    return b"".join(parts)


def selftest() -> None:
    rng = random.Random(20261216)
    # Smooth synthetic terrain codes covering negative and >4000 m values.
    codes = []
    for y in range(HEIGHT):
        for x in range(WIDTH):
            elev = -50.0 + 4400.0 * (x * y) / (255 * 255) + rng.uniform(-3, 3)
            codes.append(max(-OFFSET, min(OFFSET - 1, round(elev * 256))))
    pix = bytearray()
    for c in codes:
        u = c + OFFSET
        pix += bytes(((u >> 16) & 255, (u >> 8) & 255, u & 255))
    noise = bytes(rng.randrange(256) for _ in range(HEIGHT * STRIDE))
    cases = {
        "f0": [0], "f1": [1], "f2": [2], "f3": [3], "f4": [4],
        "mixed": [0, 1, 2, 3, 4, 4, 3, 1, 2, 0],
    }
    for name, filters in cases.items():
        for label, img in (("terrain", bytes(pix)), ("noise", noise)):
            png = _encode_png(img, filters, chunk_split=1 + len(name))
            payload, _ = parse_png(png)
            raw = inflate_exact(payload)
            a, counts = unfilter_rows(raw)
            b = unfilter_pixels(raw)
            assert bytes(a) == img, (name, label, "row unfilter")
            assert bytes(b) == img, (name, label, "pixel unfilter")
            assert sum(counts) == HEIGHT and all(counts[f] for f in set(filters))
            if label == "terrain":
                vals, _ = decode_tile(png)
                assert list(vals) == codes, (name, "codes")
                le = codes_le_bytes(vals)
                assert struct.unpack("<i", le[:4])[0] == codes[0]
    # Known-value check of the formula: R=128,G=0,B=0 -> 0 m; R=128,G=1,B=128 -> 1.5 m.
    assert list(rgb_to_codes(bytes([128, 0, 0] * VALUES))[:1]) == [0]
    assert list(rgb_to_codes(bytes([128, 1, 128] * VALUES))[:1]) == [384]
    assert list(rgb_to_codes(bytes([127, 255, 255] * VALUES))[:1]) == [-1]
    # Rejections.
    good = _encode_png(bytes(pix), [4])
    bad_crc = bytearray(good)
    bad_crc[40] ^= 0xFF
    for label, blob in (
        ("sig", b"x" + good[1:]),
        ("crc", bytes(bad_crc)),
        ("trunc", good[:-20]),
    ):
        try:
            decode_tile(blob)
        except PngError:
            pass
        else:
            raise AssertionError(f"accepted corrupt PNG ({label})")
    # Wrong IHDR (RGBA colour type 6).
    ihdr = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 6, 0, 0, 0)
    blob = good[:16] + ihdr + struct.pack(">I", zlib.crc32(b"IHDR" + ihdr) & 0xFFFFFFFF) + good[33:]
    try:
        parse_png(blob)
    except PngError:
        pass
    else:
        raise AssertionError("accepted colour type 6")
    # Bad filter byte.
    rows = bytearray(inflate_exact(parse_png(good)[0]))
    rows[(1 + STRIDE) * 7] = 5
    try:
        unfilter_rows(bytes(rows))
    except PngError:
        pass
    else:
        raise AssertionError("accepted filter type 5")
    print("selftest ok: filters 0-4 + mixed, multi-IDAT, terrain+noise, both unfilters, rejections")


# ------------------------------------------------------------------- recipe io
def read_sources(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, l.split("\t"))) for l in lines[1:] if l.strip()]
    if len(rows) != EXPECTED_TILES:
        raise SystemExit(f"unexpected source count {len(rows)}")
    if sum(int(r["size_bytes"]) for r in rows) != EXPECTED_SOURCE_BYTES:
        raise SystemExit("unexpected pinned source bytes")
    for r in rows:
        if r["z"] != "12" or not all(s.startswith("ned13/") for s in r["imagery_sources"].split(";")):
            raise SystemExit(f"source row violates selection rule: {r}")
    return rows


def tile_name(r: dict) -> str:
    return f"z12_x{int(r['x']):04d}_y{int(r['y']):04d}"


def tile_stats(vals: array) -> dict:
    lo, hi = min(vals), max(vals)
    counts: dict[int, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    mode_count = max(counts.values())
    low = [0] * 256
    for v in vals:
        low[v & 255] += 1
    return {
        "min": lo,
        "max": hi,
        "distinct": len(counts),
        "mode_fraction": mode_count / VALUES,
        "zero_count": counts.get(0, 0),
        "low_byte_distinct": sum(1 for c in low if c),
        "low_byte_max_fraction": max(low) / VALUES,
        "low_byte_zero_fraction": low[0] / VALUES,
        "sum": sum(vals),
    }


def check_tile(name: str, st: dict) -> None:
    problems = []
    if st["min"] < CODE_MIN or st["max"] > CODE_MAX:
        problems.append(f"range {st['min']/256:.2f}..{st['max']/256:.2f} m outside -100..4500")
    if st["max"] == st["min"]:
        problems.append("constant tile")
    if st["mode_fraction"] > 0.5:
        problems.append(f"flat fill: mode covers {st['mode_fraction']:.3f}")
    if st["zero_count"] > VALUES // 1000:
        problems.append(f"zero fill: {st['zero_count']} pixels at exactly 0 m")
    if st["distinct"] < 1000:
        problems.append(f"only {st['distinct']} distinct codes")
    # Hollow fixed point = whole-metre data (low byte 0). A single non-zero
    # low-byte value can legitimately be frequent: a hydro-flattened lake or
    # reservoir surface is one code (up to ~18% of a tile here); that case is
    # bounded by the 50% mode check above instead.
    if st["low_byte_distinct"] < 200 or st["low_byte_zero_fraction"] > 0.05:
        problems.append(f"fractional byte hollow: distinct={st['low_byte_distinct']} "
                        f"zero_low_byte_frac={st['low_byte_zero_fraction']:.3f}")
    if problems:
        raise SystemExit(f"{name}: " + "; ".join(problems))


def md5_of(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def build(repo: Path, data_dir: str, sources: Path) -> None:
    rows = read_sources(sources)
    dd = repo / data_dir
    dl = dd / "downloads" / DATASET_ID / "tiles"
    out_dir = dd / "samples" / DATASET_ID / SERIES_ID
    idx_dir = dd / "index" / DATASET_ID
    filt_dir = dd / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    per_tile = []
    filt_total = [0] * 5
    for n, r in enumerate(rows, 1):
        name = tile_name(r)
        src = dl / f"{name}.png"
        data = src.read_bytes()
        if len(data) != int(r["size_bytes"]) or md5_of(data) != r["md5"]:
            raise SystemExit(f"{name}: local tile does not match pinned size/MD5")
        vals, counts = decode_tile(data)
        for i, c in enumerate(counts):
            filt_total[i] += c
        st = tile_stats(vals)
        check_tile(name, st)
        payload = codes_le_bytes(vals)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        (dd / rel).write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": VALUES,
            "sample_shape": [HEIGHT, WIDTH],
            "tile_z": 12, "tile_x": int(r["x"]), "tile_y": int(r["y"]),
            "source_md5": r["md5"],
            "min": st["min"], "max": st["max"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        per_tile.append({"tile": name, **{k: st[k] for k in (
            "min", "max", "distinct", "mode_fraction", "zero_count",
            "low_byte_distinct", "low_byte_max_fraction", "low_byte_zero_fraction")}})
        if n % 50 == 0:
            print(f"decoded {n}/{len(rows)}", flush=True)
    with open(idx_dir / "samples.jsonl", "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "tiles": len(rows),
        "values": VALUES * len(rows),
        "bytes": 4 * VALUES * len(rows),
        "min_m": min(t["min"] for t in per_tile) / 256,
        "max_m": max(t["max"] for t in per_tile) / 256,
        "max_mode_fraction": max(t["mode_fraction"] for t in per_tile),
        "max_low_byte_max_fraction": max(t["low_byte_max_fraction"] for t in per_tile),
        "max_low_byte_zero_fraction": max(t["low_byte_zero_fraction"] for t in per_tile),
        "filter_type_rows": filt_total,
        "per_tile": per_tile,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({k: v for k, v in summary.items() if k != "per_tile"}))


def verify(repo: Path, data_dir: str, sources: Path) -> None:
    rows = read_sources(sources)
    dd = repo / data_dir
    dl = dd / "downloads" / DATASET_ID / "tiles"
    idx = dd / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in idx.read_text().splitlines() if l.strip()]
    if len(index) != len(rows):
        raise SystemExit(f"index has {len(index)} rows, expected {len(rows)}")
    by_path = {}
    for row in index:
        if row["sample_path"] in by_path:
            raise SystemExit("duplicate sample_path in index")
        by_path[row["sample_path"]] = row
    out_dir = dd / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*.bin"))
    if on_disk != sorted(f"{tile_name(r)}.bin" for r in rows):
        raise SystemExit("sample files on disk do not match the pinned tile list")
    seen_hashes = set()
    gmin, gmax = None, None
    low_hist = [0] * 256
    for n, r in enumerate(rows, 1):
        name = tile_name(r)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"missing index row for {rel}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                  "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                  "sample_size_bytes": 4 * VALUES, "value_count": VALUES}
        for k, v in expect.items():
            if row.get(k) != v:
                raise SystemExit(f"{rel}: index field {k}={row.get(k)!r} != {v!r}")
        payload = (dd / rel).read_bytes()
        if len(payload) != 4 * VALUES:
            raise SystemExit(f"{rel}: bad size {len(payload)}")
        data = (dl / f"{name}.png").read_bytes()
        if len(data) != int(r["size_bytes"]) or md5_of(data) != r["md5"]:
            raise SystemExit(f"{name}: local tile does not match pinned size/MD5")
        vals, _ = decode_tile(data, independent=True)
        if codes_le_bytes(vals) != payload:
            raise SystemExit(f"{rel}: independent re-decode differs from sample bytes")
        stored = array("i")
        stored.frombytes(payload)
        if sys.byteorder != "little":
            stored.byteswap()
        st = tile_stats(stored)
        check_tile(name, st)
        if row.get("min") != st["min"] or row.get("max") != st["max"]:
            raise SystemExit(f"{rel}: index min/max mismatch")
        h = hashlib.sha256(payload).hexdigest()
        if row.get("sha256") != h:
            raise SystemExit(f"{rel}: sha256 mismatch")
        if h in seen_hashes:
            raise SystemExit(f"{rel}: duplicate sample payload")
        seen_hashes.add(h)
        gmin = st["min"] if gmin is None else min(gmin, st["min"])
        gmax = st["max"] if gmax is None else max(gmax, st["max"])
        for v in stored:
            low_hist[v & 255] += 1
        if n % 50 == 0:
            print(f"verified {n}/{len(rows)}", flush=True)
    total = VALUES * len(rows)
    if max(low_hist) / total > 0.01:
        raise SystemExit("fractional low byte is not spread across the corpus")
    if gmax - gmin < 1000 * 256:
        raise SystemExit("corpus elevation span implausibly small for CONUS")
    print(json.dumps({"verified_tiles": len(rows), "values": total, "bytes": 4 * total,
                      "min_m": gmin / 256, "max_m": gmax / 256,
                      "low_byte_max_fraction": max(low_hist) / total}))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    cp = sub.add_parser("check-png")
    cp.add_argument("files", nargs="+")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "check-png":
        for f in a.files:
            try:
                payload, _ = parse_png(Path(f).read_bytes())
                inflate_exact(payload)
            except PngError as e:
                raise SystemExit(f"{f}: invalid Terrarium PNG: {e}")
        print(f"check-png ok files={len(a.files)}")
    elif a.cmd == "build":
        build(Path(a.repo_root), a.data_dir, Path(a.sources))
    else:
        verify(Path(a.repo_root), a.data_dir, Path(a.sources))


if __name__ == "__main__":
    main()
