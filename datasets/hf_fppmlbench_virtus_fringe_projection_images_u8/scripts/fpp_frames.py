"""FPP-ML-Bench fringe frames: payload checks, strict PNG decoder, build.

Pure standard library. Subcommands:
  selftest                       round-trip synthetic PNGs through both decoders
  check-file PATH SIZE SHA KIND  download-time validation (KIND: card | png)
  build ...                      decode pinned frames into raw uint8 samples
"""
import argparse
import collections
import hashlib
import json
import operator
import os
import struct
import sys
import zlib
from itertools import accumulate, repeat

DATASET_ID = "hf_fppmlbench_virtus_fringe_projection_images_u8"
SERIES_ID = "fringe_image_u8"
REVISION = "4b4a095c2e8018a19dced96d5f8991c1b10ce874"
WIDTH = 960
HEIGHT = 960
VIEWS = ["A0", "A60", "A120", "A180", "A240", "A300"]
FRAMES = [0, 25, 43]
N_OBJECTS = 50
PNG_SIG = b"\x89PNG\r\n\x1a\n"
# Degeneracy bounds, shared with fpp_verify.py.
MIN_DISTINCT = 16
MAX_MODE_SHARE = 0.60
# Aggregate SHA-256 over "<sample name>\t<sample sha256>\n" lines in index
# order. Empty until pinned from the first real build.
AGGREGATE_SHA256 = "9c613c03c1c94a8df2d4f23cc2667d0415c969db440b7202a0f5b04a399cd38e"


class PngError(ValueError):
    pass


# ---------------------------------------------------------------- pins

def read_pins(path):
    rows = []
    with open(path) as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            p, size, sha = line.split("\t")
            rows.append((p, int(size), sha))
    return rows


def frame_pins(pins):
    """Return [(repo_path, size, sha, object, view, frame)] in sample order."""
    out = []
    for p, size, sha in pins:
        if p == "README.md":
            continue
        parts = p.split("/")
        if len(parts) != 4 or parts[0] != "fpp_synthetic_dataset":
            raise SystemExit(f"unexpected pinned path {p}")
        obj, view, fname = parts[1], parts[2], parts[3]
        if view not in VIEWS or not fname.startswith("A_") or not fname.endswith(".png"):
            raise SystemExit(f"unexpected pinned path {p}")
        out.append((p, size, sha, obj, view, int(fname[2:-4])))
    objects = sorted({r[3] for r in out})
    if len(objects) != N_OBJECTS:
        raise SystemExit(f"pins cover {len(objects)} objects, expected {N_OBJECTS}")
    want = [(o, v, k) for o in objects for v in VIEWS for k in FRAMES]
    got = [(r[3], r[4], r[5]) for r in out]
    if got != want:
        raise SystemExit("pins.tsv is not the full object x viewpoint x frame grid in sample order")
    return out


def sample_name(obj, view, frame):
    return f"{obj}__{view}__A_{frame}.bin"


# ---------------------------------------------------------------- decoder

def parse_png(data, width=WIDTH, height=HEIGHT):
    """Strict decoder for 8-bit grayscale non-interlaced PNG -> bytes (rows top-down)."""
    if data[:8] != PNG_SIG:
        raise PngError("bad PNG signature")
    pos = 8
    idat = []
    seen_ihdr = False
    idat_state = 0  # 0 before IDAT, 1 inside IDAT run, 2 after IDAT run
    ended = False
    while pos < len(data):
        if pos + 12 > len(data):
            raise PngError("truncated chunk header")
        (n,) = struct.unpack(">I", data[pos:pos + 4])
        ctype = data[pos + 4:pos + 8]
        end = pos + 8 + n
        if end + 4 > len(data):
            raise PngError("truncated chunk")
        body = data[pos + 8:end]
        (crc,) = struct.unpack(">I", data[end:end + 4])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PngError(f"CRC mismatch in {ctype!r}")
        pos = end + 4
        if not seen_ihdr:
            if ctype != b"IHDR":
                raise PngError("first chunk is not IHDR")
            if n != 13:
                raise PngError("bad IHDR length")
            w, h, bd, ct, cm, fm, il = struct.unpack(">IIBBBBB", body)
            if (w, h) != (width, height):
                raise PngError(f"geometry {w}x{h}, expected {width}x{height}")
            if bd != 8 or ct != 0:
                raise PngError(f"bit depth {bd} colour type {ct}, expected 8/0")
            if cm != 0 or fm != 0 or il != 0:
                raise PngError("unsupported compression/filter/interlace method")
            seen_ihdr = True
            continue
        if ctype == b"IDAT":
            if idat_state == 2:
                raise PngError("non-consecutive IDAT chunks")
            idat_state = 1
            idat.append(body)
            continue
        if idat_state == 1:
            idat_state = 2
        if ctype == b"IEND":
            ended = True
            if pos != len(data):
                raise PngError("data after IEND")
            break
        if ctype in (b"IHDR", b"PLTE"):
            raise PngError(f"unexpected {ctype!r} chunk")
        if not (ctype[0] & 0x20):
            raise PngError(f"unknown critical chunk {ctype!r}")
    if not ended:
        raise PngError("missing IEND")
    if not idat:
        raise PngError("no IDAT")
    d = zlib.decompressobj()
    stride = width + 1
    raw = d.decompress(b"".join(idat), stride * height + 1)
    if not d.eof or d.unused_data or d.unconsumed_tail or len(raw) != stride * height:
        raise PngError("zlib stream length mismatch")
    return unfilter(raw, width, height)


def _paeth(a, b, c):
    p = a + b - c
    pa = abs(p - a)
    pb = abs(p - b)
    pc = abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def unfilter(raw, width, height):
    out = bytearray(width * height)
    prev = bytes(width)
    stride = width + 1
    and_ = operator.and_
    add = operator.add
    for y in range(height):
        f = raw[y * stride]
        line = raw[y * stride + 1:(y + 1) * stride]
        if f == 0:
            cur = bytes(line)
        elif f == 1:
            cur = bytes(map(and_, accumulate(line), repeat(255)))
        elif f == 2:
            cur = bytes(map(and_, map(add, line, prev), repeat(255)))
        elif f == 3:
            buf = bytearray(line)
            left = 0
            for x in range(width):
                left = (buf[x] + ((left + prev[x]) >> 1)) & 255
                buf[x] = left
            cur = bytes(buf)
        elif f == 4:
            buf = bytearray(line)
            left = 0
            ul = 0
            for x in range(width):
                up = prev[x]
                left = (buf[x] + _paeth(left, up, ul)) & 255
                buf[x] = left
                ul = up
            cur = bytes(buf)
        else:
            raise PngError(f"bad filter type {f} on row {y}")
        out[y * width:(y + 1) * width] = cur
        prev = cur
    return bytes(out)


def image_stats(px):
    c = collections.Counter(px)
    mode_value, mode_count = max(c.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "min": min(c),
        "max": max(c),
        "mean": round(sum(k * v for k, v in c.items()) / len(px), 6),
        "distinct_values": len(c),
        "mode_value": mode_value,
        "mode_share": round(mode_count / len(px), 6),
    }


def degeneracy_error(st):
    if st["min"] == st["max"]:
        return "constant image"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"only {st['distinct_values']} distinct values"
    if st["mode_share"] > MAX_MODE_SHARE:
        return f"modal value share {st['mode_share']} > {MAX_MODE_SHARE}"
    return None


# ---------------------------------------------------------------- download checks

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for blk in iter(lambda: f.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def check_file(path, size, sha, kind):
    got = os.path.getsize(path)
    if got != size:
        print(f"reject {path}: size {got} != {size}", file=sys.stderr)
        return 1
    if sha256_file(path) != sha:
        print(f"reject {path}: sha256 mismatch", file=sys.stderr)
        return 1
    data = open(path, "rb").read()
    if kind == "card":
        text = data.decode("utf-8")
        if not text.startswith("---\nlicense: mit\n") or "VIRTUS-FPP" not in text \
                or "A_0.png" not in text:
            print(f"reject {path}: dataset card lacks licence/layout text", file=sys.stderr)
            return 1
    elif kind == "png":
        if data[:8] != PNG_SIG or data[12:16] != b"IHDR":
            print(f"reject {path}: not a PNG", file=sys.stderr)
            return 1
        ihdr = struct.unpack(">IIBBBBB", data[16:29])
        if ihdr != (WIDTH, HEIGHT, 8, 0, 0, 0, 0):
            print(f"reject {path}: IHDR {ihdr}", file=sys.stderr)
            return 1
    else:
        raise SystemExit(f"unknown kind {kind}")
    return 0


# ---------------------------------------------------------------- build

def build(args):
    pins = read_pins(args.pins)
    frames = frame_pins(pins)
    data_root = os.path.abspath(args.data_root)
    series_dir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(series_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    keep = {sample_name(r[3], r[4], r[5]) for r in frames}
    for fn in os.listdir(series_dir):
        if fn not in keep:
            os.remove(os.path.join(series_dir, fn))
    seen = {}
    rows = []
    per_frame = {k: {"samples": 0, "mode_share_max": 0.0, "distinct_min": 256} for k in FRAMES}
    agg = hashlib.sha256()
    for i, (p, size, sha, obj, view, k) in enumerate(frames):
        src = os.path.join(args.downloads, p)
        data = open(src, "rb").read()
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
            raise SystemExit(f"FATAL: {p} does not match its pin; re-run download.sh")
        try:
            px = parse_png(data)
        except PngError as e:
            raise SystemExit(f"FATAL: {p}: {e}")
        st = image_stats(px)
        err = degeneracy_error(st)
        if err:
            raise SystemExit(f"FATAL: {p}: degenerate: {err}")
        digest = hashlib.sha256(px).hexdigest()
        if digest in seen:
            raise SystemExit(f"FATAL: {p} decodes to the same pixels as {seen[digest]}")
        seen[digest] = p
        name = sample_name(obj, view, k)
        out = os.path.join(series_dir, name)
        tmp = out + ".tmp"
        with open(tmp, "wb") as f:
            f.write(px)
        os.replace(tmp, out)
        agg.update(f"{name}\t{digest}\n".encode())
        pf = per_frame[k]
        pf["samples"] += 1
        pf["mode_share_max"] = max(pf["mode_share_max"], st["mode_share"])
        pf["distinct_min"] = min(pf["distinct_min"], st["distinct_values"])
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(os.path.abspath(out), data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(px),
            "value_count": len(px),
            "sample_shape": [HEIGHT, WIDTH],
            "object": obj,
            "viewpoint": view,
            "frame_index": k,
            "source_path": p,
            "source_revision": REVISION,
            "source_size_bytes": size,
            "source_sha256": sha,
            "sample_sha256": digest,
        }
        row.update(st)
        rows.append(row)
        if (i + 1) % 100 == 0:
            print(f"decoded {i + 1}/{len(frames)}", flush=True)
    tmp = args.index + ".tmp"
    with open(tmp, "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, args.index)
    stats = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "objects": len({r["object"] for r in rows}),
        "viewpoints_per_object": len(VIEWS),
        "frames_per_viewpoint": FRAMES,
        "per_frame": {f"A_{k}": v for k, v in per_frame.items()},
        "mode_share_max": max(r["mode_share"] for r in rows),
        "mode_share_median": sorted(r["mode_share"] for r in rows)[len(rows) // 2],
        "aggregate_sha256": agg.hexdigest(),
    }
    with open(args.stats, "w") as f:
        json.dump(stats, f, indent=2, sort_keys=True)
        f.write("\n")
    print(json.dumps(stats, sort_keys=True))
    if AGGREGATE_SHA256 and agg.hexdigest() != AGGREGATE_SHA256:
        raise SystemExit(f"FATAL: aggregate sha256 {agg.hexdigest()} != pinned {AGGREGATE_SHA256}")


# ---------------------------------------------------------------- selftest

def _filter_rows(img, w, h, ftypes):
    """Encode raw scanlines with the given per-row filter types (PNG spec)."""
    out = bytearray()
    prev = bytes(w)
    for y in range(h):
        line = img[y * w:(y + 1) * w]
        f = ftypes[y % len(ftypes)]
        out.append(f)
        for x in range(w):
            a = line[x - 1] if x else 0
            b = prev[x]
            c = prev[x - 1] if x else 0
            pred = (0, a, b, (a + b) >> 1, _paeth(a, b, c))[f]
            out.append((line[x] - pred) & 255)
        prev = line
    return bytes(out)


def _chunk(t, body):
    return struct.pack(">I", len(body)) + t + body + struct.pack(">I", zlib.crc32(t + body) & 0xFFFFFFFF)


def make_png(img, w, h, ftypes, split=1, extra=(), ihdr=None, level=6):
    raw = _filter_rows(img, w, h, ftypes)
    z = zlib.compress(raw, level)
    parts = [z[i * len(z) // split:(i + 1) * len(z) // split] for i in range(split)]
    ih = ihdr if ihdr is not None else struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0)
    out = PNG_SIG + _chunk(b"IHDR", ih)
    for t, b in extra:
        out += _chunk(t, b)
    for p in parts:
        out += _chunk(b"IDAT", p)
    return out + _chunk(b"IEND", b"")


def _synthetic(w, h, seed):
    import random
    rnd = random.Random(seed)
    img = bytearray(w * h)
    for y in range(h):
        for x in range(w):
            img[y * w + x] = (rnd.randrange(256) if (x * y + seed) % 7 == 0
                              else (x * 3 + y * 5 + seed) & 255)
    return bytes(img)


def selftest():
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import fpp_verify as V
    decoders = [("build", parse_png, PngError), ("verify", V.decode_png, V.VerifyPngError)]
    cases = 0
    w, h = 37, 23
    for seed in range(4):
        img = _synthetic(w, h, seed)
        variants = [[f] for f in range(5)] + [[0, 1, 2, 3, 4], [4, 3, 2, 1, 0, 2]]
        for ft in variants:
            for split in (1, 3):
                extra = [(b"tEXt", b"k\x00v")] if split == 3 else []
                png = make_png(img, w, h, ft, split=split, extra=extra)
                for name, fn, _ in decoders:
                    if fn(png, w, h) != img:
                        raise SystemExit(f"selftest: {name} decoder mismatch seed={seed} filters={ft}")
                cases += 1
    # One full-size image with mixed filters.
    big = _synthetic(WIDTH, HEIGHT, 11)
    png = make_png(big, WIDTH, HEIGHT, [1, 2, 4, 3, 0, 1, 1])
    for name, fn, _ in decoders:
        if fn(png) != big:
            raise SystemExit(f"selftest: {name} decoder mismatch on full-size image")
    cases += 1
    # Malformed inputs must be rejected by both decoders.
    img = _synthetic(w, h, 5)
    good = make_png(img, w, h, [1])
    raw_ok = _filter_rows(img, w, h, [1])
    bad = {
        "signature": b"\x89PNG\r\n\x1a\x0b" + good[8:],
        "crc": good[:30] + bytes([good[30] ^ 1]) + good[31:],
        "bitdepth16": make_png(img, w, h, [1], ihdr=struct.pack(">IIBBBBB", w, h, 16, 0, 0, 0, 0)),
        "colour2": make_png(img, w, h, [1], ihdr=struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)),
        "interlace": make_png(img, w, h, [1], ihdr=struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 1)),
        "geometry": make_png(img, w, h, [1], ihdr=struct.pack(">IIBBBBB", w + 1, h, 8, 0, 0, 0, 0)),
        "no_iend": good[:-12],
        "trailing": good + b"\x00",
        "plte": make_png(img, w, h, [1], extra=[(b"PLTE", b"\x00\x00\x00")]),
        "critical": make_png(img, w, h, [1], extra=[(b"ABCD", b"x")]),
        "filter5": PNG_SIG + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(b"\x05" + raw_ok[1:])) + _chunk(b"IEND", b""),
        "short_zlib": PNG_SIG + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw_ok[:-1])) + _chunk(b"IEND", b""),
        "long_zlib": PNG_SIG + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw_ok + b"\x00")) + _chunk(b"IEND", b""),
        "truncated_zlib": PNG_SIG + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw_ok)[:-6]) + _chunk(b"IEND", b""),
        "split_idat": PNG_SIG + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw_ok)[:20]) + _chunk(b"tEXt", b"k\x00v")
        + _chunk(b"IDAT", zlib.compress(raw_ok)[20:]) + _chunk(b"IEND", b""),
    }
    for label, blob in bad.items():
        for name, fn, exc in decoders:
            try:
                fn(blob, w, h)
            except exc:
                continue
            raise SystemExit(f"selftest: {name} decoder accepted malformed PNG '{label}'")
    # Degeneracy checks.
    assert degeneracy_error(image_stats(bytes(100))) == "constant image"
    assert degeneracy_error(image_stats(bytes(range(8)) * 20)) is not None
    assert degeneracy_error(image_stats(bytes([7]) * 70 + bytes(range(30)))) is not None
    assert degeneracy_error(image_stats(bytes(range(256)) * 4)) is None
    print(f"selftest ok: {cases} round-trips x 2 decoders, {len(bad)} malformed PNGs rejected by both")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-file")
    c.add_argument("path")
    c.add_argument("size", type=int)
    c.add_argument("sha256")
    c.add_argument("kind", choices=["card", "png"])
    b = sub.add_parser("build")
    for a in ("--pins", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        b.add_argument(a, required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-file":
        sys.exit(check_file(args.path, args.size, args.sha256, args.kind))
    else:
        build(args)


if __name__ == "__main__":
    main()
