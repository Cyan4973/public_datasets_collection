#!/usr/bin/env python3
"""Pure-stdlib tooling for the Microsoft Fluent Emoji 3D render recipe.

Subcommands:
  selftest   round-trip synthetic 256x256 RGBA PNGs through both decoders
  plan       write a curl config for pinned files that are missing or invalid
  promote    validate downloaded .part files (git blob SHA-1 + PNG structure)
  check      require every pinned file to be present, hash-exact and well formed
  build      decode every pinned PNG and emit one interleaved RGBA sample each
  verify     re-decode with the independent per-byte reference decoder and
             compare against the emitted samples and index

Two unfilter implementations exist on purpose: build uses a word-parallel
(SWAR) path for Sub/Up/Average, verify uses a plain per-byte reference
implementation of the PNG specification. The self-test checks both against a
synthetic encoder that uses all five filter types and split IDAT chunks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import struct
import sys
import unicodedata
import zlib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "github_fluentui_emoji_3d_render_rgba_u8"
SERIES_ID = "fluent_emoji_3d_rgba_u8"
COMMIT = "1ffb34c752ecf5d402f04cfb4b392c77f57c54bc"
RAW_BASE = f"https://raw.githubusercontent.com/microsoft/fluentui-emoji/{COMMIT}/"
SIG = b"\x89PNG\r\n\x1a\n"
WIDTH = HEIGHT = 256
CHANNELS = 4
BPP = 4
STRIDE = WIDTH * CHANNELS
EXPECTED_IHDR = (WIDTH, HEIGHT, 8, 6, 0, 0, 0)
SAMPLE_BYTES = WIDTH * HEIGHT * CHANNELS
EXPECTED_SOURCES = 1575
MAX_PNG_BYTES = 2_000_000


class PngError(ValueError):
    pass


# ---------------------------------------------------------------- sources
def read_sources(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != ["git_blob_sha1", "repo_path", "emoji_folder", "tone_folder"]:
        raise SystemExit(f"bad sources header in {path}")
    for line in lines[1:]:
        sha, repo_path, folder, tone = line.split("\t")
        if len(sha) != 40 or any(c not in "0123456789abcdef" for c in sha):
            raise SystemExit(f"bad blob id {sha!r}")
        if tone not in ("none", "Default"):
            raise SystemExit(f"unexpected tone folder {tone!r}")
        rows.append({"sha": sha, "path": repo_path, "folder": folder, "tone": tone})
    if len(rows) != EXPECTED_SOURCES or len({r["sha"] for r in rows}) != len(rows):
        raise SystemExit(f"expected {EXPECTED_SOURCES} unique pinned files, found {len(rows)}")
    if [r["path"].encode() for r in rows] != sorted(r["path"].encode() for r in rows):
        raise SystemExit("sources.tsv is not sorted by repo_path bytes")
    return rows


def git_blob_sha1(data: bytes) -> str:
    h = hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def raw_url(repo_path: str) -> str:
    from urllib.parse import quote

    return RAW_BASE + quote(repo_path, safe="/-_.")


def sample_stem(index: int, repo_path: str) -> str:
    stem = Path(repo_path).stem
    ascii_stem = unicodedata.normalize("NFKD", stem).encode("ascii", "ignore").decode()
    safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in ascii_stem.lower())
    return f"{index:04d}_{safe}"


# ---------------------------------------------------------------- PNG parse
def parse_png(data: bytes) -> tuple[tuple, bytes]:
    """Strict chunk walk. Returns (IHDR tuple, concatenated IDAT payload)."""
    if data[:8] != SIG:
        raise PngError("bad PNG signature")
    pos = 8
    ihdr = None
    idat = []
    idat_state = 0  # 0 before, 1 inside run, 2 after run
    seen_iend = False
    first = True
    while pos < len(data):
        if pos + 12 > len(data):
            raise PngError("truncated chunk header")
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        ctype = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise PngError("truncated chunk body")
        body = data[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length : end])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PngError(f"CRC mismatch in {ctype!r}")
        if first:
            if ctype != b"IHDR" or length != 13:
                raise PngError("first chunk is not a 13-byte IHDR")
            ihdr = struct.unpack(">IIBBBBB", body)
            first = False
        elif ctype == b"IHDR":
            raise PngError("duplicate IHDR")
        if ctype == b"IDAT":
            if idat_state == 2:
                raise PngError("non-consecutive IDAT chunks")
            idat_state = 1
            idat.append(body)
        elif idat_state == 1:
            idat_state = 2
        if ctype == b"IEND":
            seen_iend = True
            pos = end
            break
        pos = end
    if not seen_iend:
        raise PngError("missing IEND")
    if pos != len(data):
        raise PngError("trailing bytes after IEND")
    if not idat:
        raise PngError("no IDAT")
    return ihdr, b"".join(idat)


def inflate_checked(ihdr: tuple, payload: bytes) -> bytes:
    if ihdr != EXPECTED_IHDR:
        raise PngError(f"IHDR {ihdr} != required {EXPECTED_IHDR} (256x256, 8-bit, colour type 6, non-interlaced)")
    d = zlib.decompressobj()
    raw = d.decompress(payload, HEIGHT * (STRIDE + 1) + 1)
    if d.unconsumed_tail or not d.eof or d.unused_data:
        raise PngError("zlib stream not exactly consumed")
    if len(raw) != HEIGHT * (STRIDE + 1):
        raise PngError(f"inflated size {len(raw)} != {HEIGHT * (STRIDE + 1)}")
    return raw


# ---------------------------------------------------------------- unfilter (fast)
_LO7 = 0x7F7F7F7F
_HI1 = 0x80808080
_FE = 0xFEFEFEFE


def _add_lanes(a: int, b: int) -> int:
    return ((a & _LO7) + (b & _LO7)) ^ ((a ^ b) & _HI1)


def _avg_lanes(a: int, b: int) -> int:
    return (a & b) + (((a ^ b) & _FE) >> 1)


def unfilter_fast(raw: bytes) -> bytes:
    out = bytearray(HEIGHT * STRIDE)
    prior = bytes(STRIDE)
    words = STRIDE // 4
    lo7_row = int.from_bytes(b"\x7f" * STRIDE, "little")
    hi1_row = int.from_bytes(b"\x80" * STRIDE, "little")
    for y in range(HEIGHT):
        base = y * (STRIDE + 1)
        ftype = raw[base]
        line = raw[base + 1 : base + 1 + STRIDE]
        if ftype == 0:
            cur = bytes(line)
        elif ftype == 2:
            a = int.from_bytes(line, "little")
            b = int.from_bytes(prior, "little")
            s = ((a & lo7_row) + (b & lo7_row)) ^ ((a ^ b) & hi1_row)
            cur = s.to_bytes(STRIDE, "little")
        elif ftype == 1:
            src = struct.unpack("<%dI" % words, line)
            res = [0] * words
            left = 0
            for i in range(words):
                left = _add_lanes(src[i], left)
                res[i] = left
            cur = struct.pack("<%dI" % words, *res)
        elif ftype == 3:
            src = struct.unpack("<%dI" % words, line)
            up = struct.unpack("<%dI" % words, prior)
            res = [0] * words
            left = 0
            for i in range(words):
                left = _add_lanes(src[i], _avg_lanes(left, up[i]))
                res[i] = left
            cur = struct.pack("<%dI" % words, *res)
        elif ftype == 4:
            c = bytearray(line)
            p = prior
            for i in range(BPP):
                c[i] = (c[i] + p[i]) & 0xFF
            for i in range(BPP, STRIDE):
                a = c[i - BPP]
                b = p[i]
                cc = p[i - BPP]
                pa = b - cc
                pb = a - cc
                pc = pa + pb
                if pa < 0:
                    pa = -pa
                if pb < 0:
                    pb = -pb
                if pc < 0:
                    pc = -pc
                if pa <= pb and pa <= pc:
                    pr = a
                elif pb <= pc:
                    pr = b
                else:
                    pr = cc
                c[i] = (c[i] + pr) & 0xFF
            cur = bytes(c)
        else:
            raise PngError(f"bad filter type {ftype} on row {y}")
        out[y * STRIDE : (y + 1) * STRIDE] = cur
        prior = cur
    return bytes(out)


# ---------------------------------------------------------------- unfilter (reference)
def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def unfilter_reference(raw: bytes) -> bytes:
    """Literal per-byte transcription of PNG spec section 9 (filter method 0)."""
    out = bytearray()
    prior = [0] * STRIDE
    for y in range(HEIGHT):
        base = y * (STRIDE + 1)
        ftype = raw[base]
        cur = [0] * STRIDE
        for x in range(STRIDE):
            fx = raw[base + 1 + x]
            a = cur[x - BPP] if x >= BPP else 0
            b = prior[x]
            c = prior[x - BPP] if x >= BPP else 0
            if ftype == 0:
                v = fx
            elif ftype == 1:
                v = fx + a
            elif ftype == 2:
                v = fx + b
            elif ftype == 3:
                v = fx + ((a + b) >> 1)
            elif ftype == 4:
                v = fx + _paeth(a, b, c)
            else:
                raise PngError(f"bad filter type {ftype} on row {y}")
            cur[x] = v & 0xFF
        out.extend(cur)
        prior = cur
    return bytes(out)


def decode_rgba(data: bytes, reference: bool = False) -> bytes:
    ihdr, payload = parse_png(data)
    raw = inflate_checked(ihdr, payload)
    return unfilter_reference(raw) if reference else unfilter_fast(raw)


def structural_check(data: bytes) -> None:
    ihdr, payload = parse_png(data)
    inflate_checked(ihdr, payload)


# ---------------------------------------------------------------- self-test
def _encode_png(pixels: bytes, filters: list[int], idat_split: int) -> bytes:
    rows = []
    prior = [0] * STRIDE
    for y in range(HEIGHT):
        line = list(pixels[y * STRIDE : (y + 1) * STRIDE])
        ft = filters[y % len(filters)]
        enc = []
        for x in range(STRIDE):
            a = line[x - BPP] if x >= BPP else 0
            b = prior[x]
            c = prior[x - BPP] if x >= BPP else 0
            pred = (0, a, b, (a + b) >> 1, _paeth(a, b, c))[ft]
            enc.append((line[x] - pred) & 0xFF)
        rows.append(bytes([ft]) + bytes(enc))
        prior = line
    comp = zlib.compress(b"".join(rows), 9)

    def chunk(t: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)

    parts = [comp[i : i + idat_split] for i in range(0, len(comp), idat_split)]
    out = SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", *EXPECTED_IHDR))
    out += chunk(b"tEXt", b"Comment\0synthetic")
    for p in parts:
        out += chunk(b"IDAT", p)
    return out + chunk(b"IEND", b"")


def cmd_selftest(_args) -> int:
    rng = random.Random(20261130)
    cases = []
    # noise, smooth gradient with transparent border, and extremes (255/0 wrap)
    noise = bytes(rng.randrange(256) for _ in range(SAMPLE_BYTES))
    grad = bytearray(SAMPLE_BYTES)
    for y in range(HEIGHT):
        for x in range(WIDTH):
            o = (y * WIDTH + x) * 4
            inside = (x - 128) ** 2 + (y - 128) ** 2 < 100 ** 2
            grad[o : o + 4] = bytes([(x * 3) & 255, (y * 5) & 255, (x + y) & 255, 255 if inside else 0])
    extreme = bytes(rng.choice((0, 1, 127, 128, 254, 255)) for _ in range(SAMPLE_BYTES))
    cases = [(noise, [0, 1, 2, 3, 4], 997), (bytes(grad), [4, 3, 2, 1, 0, 4, 4], 8192), (extreme, [3, 4, 1, 2, 0], 50)]
    for idx, (pix, filters, split) in enumerate(cases):
        png = _encode_png(pix, filters, split)
        fast = decode_rgba(png)
        ref = decode_rgba(png, reference=True)
        if fast != pix or ref != pix:
            print(f"selftest case {idx}: decode mismatch fast={fast == pix} ref={ref == pix}", file=sys.stderr)
            return 1
    # rejection cases
    good = _encode_png(cases[1][0], [0], 65536)
    bad_ihdr = bytearray(good)
    body = struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0)
    bad_ihdr[16:29] = body
    bad_ihdr[29:33] = struct.pack(">I", zlib.crc32(b"IHDR" + body) & 0xFFFFFFFF)
    interlaced = bytearray(good)
    body = struct.pack(">IIBBBBB", 256, 256, 8, 6, 0, 0, 1)
    interlaced[16:29] = body
    interlaced[29:33] = struct.pack(">I", zlib.crc32(b"IHDR" + body) & 0xFFFFFFFF)
    corrupt = bytearray(good)
    corrupt[60] ^= 0xFF
    for name, blob in (("colour type 2", bad_ihdr), ("interlaced", interlaced), ("CRC", corrupt), ("truncated", good[:-5])):
        try:
            decode_rgba(bytes(blob))
        except PngError:
            continue
        print(f"selftest: {name} PNG was not rejected", file=sys.stderr)
        return 1
    if git_blob_sha1(b"") != "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391":
        print("selftest: git blob hash wrong", file=sys.stderr)
        return 1
    print("selftest ok: 3 synthetic PNGs (all 5 filters, split IDAT) decode byte-exact with fast and reference paths; 4 malformed variants rejected")
    return 0


# ---------------------------------------------------------------- download helpers
def _cfg_quote(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def cmd_plan(args) -> int:
    rows = read_sources(Path(args.sources))
    d = Path(args.download_dir)
    d.mkdir(parents=True, exist_ok=True)
    need = []
    for r in rows:
        final = d / f"{r['sha']}.png"
        if final.is_file() and git_blob_sha1(final.read_bytes()) == r["sha"]:
            continue
        if final.exists():
            final.unlink()
        need.append(r)
    with open(args.curl_config, "w", encoding="utf-8") as f:
        for r in need:
            f.write(f"url = {_cfg_quote(raw_url(r['path']))}\n")
            f.write(f"output = {_cfg_quote(str(d / (r['sha'] + '.png.part')))}\n")
    print(f"plan: pinned={len(rows)} cached_valid={len(rows) - len(need)} to_fetch={len(need)}")
    return 0


def cmd_promote(args) -> int:
    rows = read_sources(Path(args.sources))
    d = Path(args.download_dir)
    promoted = bad = 0
    for r in rows:
        part = d / f"{r['sha']}.png.part"
        if not part.exists():
            continue
        data = part.read_bytes()
        if len(data) > MAX_PNG_BYTES or git_blob_sha1(data) != r["sha"]:
            print(f"reject {r['path']}: size={len(data)} git blob {git_blob_sha1(data)} != pinned {r['sha']}")
            part.unlink()
            bad += 1
            continue
        try:
            structural_check(data)
        except PngError as exc:
            # The bytes match the pinned blob, so this is a recipe-level fact, not a transport error.
            raise SystemExit(f"pinned file {r['path']} fails PNG validation: {exc}")
        part.rename(d / f"{r['sha']}.png")
        promoted += 1
    print(f"promote: promoted={promoted} rejected={bad}")
    return 0


def _check_one(item):
    path, sha = item
    data = Path(path).read_bytes()
    if git_blob_sha1(data) != sha:
        return f"{path}: git blob mismatch"
    try:
        structural_check(data)
    except PngError as exc:
        return f"{path}: {exc}"
    return None


def cmd_check(args) -> int:
    rows = read_sources(Path(args.sources))
    d = Path(args.download_dir)
    missing = [r["path"] for r in rows if not (d / f"{r['sha']}.png").is_file()]
    if missing:
        print(f"check: {len(missing)} pinned files missing, e.g. {missing[:3]}", file=sys.stderr)
        return 1
    items = [(str(d / f"{r['sha']}.png"), r["sha"]) for r in rows]
    with ProcessPoolExecutor(max_workers=_workers()) as ex:
        problems = [p for p in ex.map(_check_one, items, chunksize=32) if p]
    if problems:
        for p in problems[:10]:
            print("check:", p, file=sys.stderr)
        return 1
    total = sum(Path(p).stat().st_size for p, _ in items)
    print(f"check ok: {len(items)} PNGs, git blob SHA-1 exact, IHDR {EXPECTED_IHDR}, zlib size exact; total_bytes={total}")
    return 0


# ---------------------------------------------------------------- build / verify
def _workers() -> int:
    return max(1, min(16, (os.cpu_count() or 2)))


def _stats(rgba: bytes) -> dict:
    alpha = rgba[3::4]
    hist = [0] * 256
    for v in set(rgba):
        hist[v] = rgba.count(bytes([v]))
    mode_val = max(range(256), key=lambda v: hist[v])
    alpha0 = alpha.count(0)
    alpha255 = alpha.count(255)
    transparent_nonzero_rgb = 0
    if alpha0:
        for i in range(0, len(rgba), 4):
            if rgba[i + 3] == 0 and (rgba[i] or rgba[i + 1] or rgba[i + 2]):
                transparent_nonzero_rgb += 1
    return {
        "min": min(rgba),
        "max": max(rgba),
        "distinct_values": sum(1 for h in hist if h),
        "mode_value": mode_val,
        "mode_fraction": hist[mode_val] / len(rgba),
        "alpha0_pixel_fraction": alpha0 / (len(rgba) // 4),
        "alpha255_pixel_fraction": alpha255 / (len(rgba) // 4),
        "alpha0_pixels_with_nonzero_rgb": transparent_nonzero_rgb,
        "distinct_rgb_values": len(set(rgba[0::4]) | set(rgba[1::4]) | set(rgba[2::4])),
    }


def _build_one(item):
    src, dst, sha = item
    data = Path(src).read_bytes()
    if git_blob_sha1(data) != sha:
        raise SystemExit(f"{src}: git blob mismatch at build time")
    rgba = decode_rgba(data)
    tmp = Path(dst + ".tmp")
    tmp.write_bytes(rgba)
    tmp.rename(dst)
    st = _stats(rgba)
    st["sample_sha256"] = hashlib.sha256(rgba).hexdigest()
    st["png_bytes"] = len(data)
    return st


def cmd_build(args) -> int:
    rows = read_sources(Path(args.sources))
    data_root = Path(args.data_root)
    d = Path(args.download_dir)
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*"):
        stale.unlink()
    items = []
    for i, r in enumerate(rows):
        src = d / f"{r['sha']}.png"
        if not src.is_file():
            raise SystemExit(f"missing local download {src} ({r['path']}); run download.sh")
        items.append((str(src), str(out_dir / f"{sample_stem(i, r['path'])}.bin"), r["sha"]))
    with ProcessPoolExecutor(max_workers=_workers()) as ex:
        stats = list(ex.map(_build_one, items, chunksize=8))
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    seen = {}
    with open(index_path, "w", encoding="utf-8") as f:
        for r, (src, dst, sha), st in zip(rows, items, stats):
            if st["sample_sha256"] in seen:
                raise SystemExit(f"duplicate decoded raster: {r['path']} == {seen[st['sample_sha256']]}")
            seen[st["sample_sha256"]] = r["path"]
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": os.path.relpath(dst, data_root),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": SAMPLE_BYTES,
                "value_count": SAMPLE_BYTES,
                "shape": [HEIGHT, WIDTH, CHANNELS],
                "axes": ["y", "x", "channel_rgba"],
                "source_repo_path": r["path"],
                "source_url": raw_url(r["path"]),
                "source_git_blob_sha1": sha,
                "emoji_folder": r["folder"],
                "tone_folder": r["tone"],
                **st,
            }
            f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    _write_summary(stats, Path(args.stats), len(rows))
    print(f"build ok: samples={len(rows)} bytes={len(rows) * SAMPLE_BYTES} index={index_path}")
    return 0


def _write_summary(stats: list[dict], path: Path, n: int) -> None:
    def q(vals, p):
        s = sorted(vals)
        return s[min(len(s) - 1, int(p * (len(s) - 1) + 0.5))]

    mode = [s["mode_fraction"] for s in stats]
    a0 = [s["alpha0_pixel_fraction"] for s in stats]
    summary = {
        "dataset_id": DATASET_ID,
        "samples": n,
        "total_bytes": n * SAMPLE_BYTES,
        "png_bytes_total": sum(s["png_bytes"] for s in stats),
        "mode_fraction": {"mean": sum(mode) / n, "median": q(mode, 0.5), "p95": q(mode, 0.95), "max": max(mode)},
        "samples_mode_fraction_ge_0_8": sum(1 for m in mode if m >= 0.8),
        "alpha0_pixel_fraction": {"mean": sum(a0) / n, "median": q(a0, 0.5), "p95": q(a0, 0.95), "max": max(a0), "min": min(a0)},
        "samples_with_nonzero_rgb_under_alpha0": sum(1 for s in stats if s["alpha0_pixels_with_nonzero_rgb"]),
        "mode_value_histogram": {str(v): sum(1 for s in stats if s["mode_value"] == v) for v in sorted({s["mode_value"] for s in stats})},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("summary:", json.dumps(summary, sort_keys=True))


def _verify_one(item):
    src, sample, sha, expect_sha256 = item
    data = Path(src).read_bytes()
    if git_blob_sha1(data) != sha:
        return f"{src}: git blob mismatch"
    try:
        rgba = decode_rgba(data, reference=True)
    except PngError as exc:
        return f"{src}: {exc}"
    got = Path(sample).read_bytes()
    if got != rgba:
        return f"{sample}: bytes differ from reference decode"
    if hashlib.sha256(got).hexdigest() != expect_sha256:
        return f"{sample}: sha256 differs from index"
    alpha = got[3::4]
    rgb_distinct = len(set(got[0::4]) | set(got[1::4]) | set(got[2::4]))
    if min(got) == max(got):
        return f"{sample}: constant sample"
    if alpha.count(0) == len(alpha) or alpha.count(255) == len(alpha):
        return f"{sample}: degenerate alpha plane (all 0 or all 255)"
    if rgb_distinct < 16:
        return f"{sample}: only {rgb_distinct} distinct colour-channel values"
    if alpha.count(0) / len(alpha) > 0.97:
        return f"{sample}: more than 97% fully transparent pixels"
    return None


def cmd_verify(args) -> int:
    import tomllib

    rows = read_sources(Path(args.sources))
    data_root = Path(args.data_root)
    d = Path(args.download_dir)
    index = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(index) != len(rows):
        print(f"verify: index rows {len(index)} != pinned sources {len(rows)}", file=sys.stderr)
        return 1
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        print("verify: manifest series missing", file=sys.stderr)
        return 1
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != len(rows) * SAMPLE_BYTES:
        print(f"verify: manifest scope {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{len(rows) * SAMPLE_BYTES}", file=sys.stderr)
        return 1
    out_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    items = []
    problems = []
    for i, (r, row) in enumerate(zip(rows, index)):
        expect_rel = os.path.relpath(out_dir / f"{sample_stem(i, r['path'])}.bin", data_root)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": expect_rel, "numeric_kind": "uint",
            "bit_width": 8, "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": SAMPLE_BYTES,
            "value_count": SAMPLE_BYTES, "source_repo_path": r["path"], "source_git_blob_sha1": r["sha"],
        }
        for k, v in want.items():
            if row.get(k) != v:
                problems.append(f"index row {i}: {k}={row.get(k)!r} expected {v!r}")
        sample = data_root / expect_rel
        if not sample.is_file() or sample.stat().st_size != SAMPLE_BYTES:
            problems.append(f"{sample}: missing or wrong size")
            continue
        items.append((str(d / f"{r['sha']}.png"), str(sample), r["sha"], row.get("sample_sha256", "")))
    expected_names = sorted(Path(it[1]).name for it in items)
    if on_disk != expected_names:
        problems.append(f"sample directory holds {len(on_disk)} files, expected exactly {len(expected_names)}")
    if len({row.get("sample_sha256") for row in index}) != len(index):
        problems.append("duplicate decoded rasters in index")
    if problems:
        for p in problems[:20]:
            print("verify:", p, file=sys.stderr)
        return 1
    with ProcessPoolExecutor(max_workers=_workers()) as ex:
        problems = [p for p in ex.map(_verify_one, items, chunksize=4) if p]
    if problems:
        for p in problems[:20]:
            print("verify:", p, file=sys.stderr)
        return 1
    mode = sorted(row["mode_fraction"] for row in index)
    a0 = sorted(row["alpha0_pixel_fraction"] for row in index)
    print(
        f"verify ok: {len(items)} samples re-decoded with the per-byte reference unfilter and matched byte-exact; "
        f"mode_fraction median={mode[len(mode) // 2]:.3f} max={mode[-1]:.3f}; "
        f"alpha0 pixel fraction median={a0[len(a0) // 2]:.3f} max={a0[-1]:.3f}"
    )
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("plan")
    p.add_argument("--sources", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--curl-config", required=True)
    for name in ("promote", "check"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--download-dir", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {
        "selftest": cmd_selftest, "plan": cmd_plan, "promote": cmd_promote, "check": cmd_check,
        "build": cmd_build, "verify": cmd_verify,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
