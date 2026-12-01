#!/usr/bin/env python3
"""Build path for the 3DCrack pavement range images (pure standard library).

Commands:
  check-zip <zip>        structural check used by download.sh
  check-readme <readme>  licence-evidence check used by download.sh
  build <data_root>      decode every Train/Val/Test img/*.png to raw uint8

Reads members with zipfile (CRC-checked), decodes each PNG with a strict
decoder (IHDR must be 512x624, bit depth 8, colour type 0, no interlace),
writes rows top to bottom as one raw uint8 sample per image.
"""

import collections
import hashlib
import json
import os
import re
import struct
import sys
import zipfile
import zlib
from itertools import accumulate

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crack_pins as P  # noqa: E402

PNG_SIG = b"\x89PNG\r\n\x1a\n"
MEMBER_RE = re.compile(r"^3DCrack_v1/(Test|Train|Val)/img/(sample_\d{6})\.png$")
CVM_RE = re.compile(r"^3DCrack_v1/(Test|Train|Val)/CVM/(sample_\d{6})\.geojson$")


class PngError(ValueError):
    pass


def parse_png(data, want_w=P.WIDTH, want_h=P.HEIGHT):
    """Return (width, height, inflated scanline bytes) after strict checks."""
    if data[:8] != PNG_SIG:
        raise PngError("bad PNG signature")
    pos = 8
    ihdr = None
    idat = []
    idat_closed = False
    seen_iend = False
    first = True
    while pos < len(data):
        if pos + 12 > len(data):
            raise PngError("truncated chunk header")
        length, ctype = struct.unpack(">I4s", data[pos:pos + 8])
        end = pos + 12 + length
        if end > len(data):
            raise PngError("truncated chunk body")
        body = data[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", data[pos + 8 + length:end])
        if zlib.crc32(ctype + body) & 0xFFFFFFFF != crc:
            raise PngError(f"CRC mismatch in {ctype!r}")
        if first and ctype != b"IHDR":
            raise PngError("first chunk is not IHDR")
        first = False
        if ctype == b"IHDR":
            if ihdr is not None or length != 13:
                raise PngError("bad IHDR")
            ihdr = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            if idat_closed:
                raise PngError("non-consecutive IDAT chunks")
            idat.append(body)
        elif ctype == b"IEND":
            seen_iend = True
            pos = end
            break
        else:
            if idat:
                idat_closed = True
            if not (ctype[0] & 0x20):  # critical chunk (PLTE, unknown)
                raise PngError(f"unsupported critical chunk {ctype!r}")
        pos = end
    if not seen_iend:
        raise PngError("missing IEND")
    if pos != len(data):
        raise PngError("trailing bytes after IEND")
    if ihdr is None or not idat:
        raise PngError("missing IHDR or IDAT")
    w, h, bd, ct, cm, fm, im = ihdr
    if (w, h, bd, ct, cm, fm, im) != (want_w, want_h, 8, 0, 0, 0, 0):
        raise PngError(f"unexpected IHDR w={w} h={h} bd={bd} ct={ct} cm={cm} fm={fm} im={im}")
    d = zlib.decompressobj()
    raw = d.decompress(b"".join(idat))
    if not d.eof or d.unused_data:
        raise PngError("IDAT zlib stream not cleanly terminated")
    if len(raw) != h * (w + 1):
        raise PngError(f"inflated length {len(raw)} != {h * (w + 1)}")
    return w, h, raw


def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def unfilter(w, h, raw):
    """Undo PNG scanline filters for 1 byte per pixel; returns bytes (h*w)."""
    out = bytearray(w * h)
    prev = bytes(w)
    mask = (255).__and__
    for y in range(h):
        base = y * (w + 1)
        ft = raw[base]
        line = raw[base + 1:base + 1 + w]
        if ft == 0:
            cur = bytes(line)
        elif ft == 1:
            cur = bytes(map(mask, accumulate(line)))
        elif ft == 2:
            cur = bytes(map(mask, map(int.__add__, line, prev)))
        elif ft == 3:
            buf = bytearray(line)
            left = 0
            for x in range(w):
                left = (buf[x] + ((left + prev[x]) >> 1)) & 255
                buf[x] = left
            cur = bytes(buf)
        elif ft == 4:
            buf = bytearray(line)
            left = 0
            upleft = 0
            for x in range(w):
                up = prev[x]
                left = (buf[x] + _paeth(left, up, upleft)) & 255
                buf[x] = left
                upleft = up
            cur = bytes(buf)
        else:
            raise PngError(f"invalid filter type {ft} on row {y}")
        out[y * w:(y + 1) * w] = cur
        prev = cur
    return bytes(out)


def decode_png(data, want_w=P.WIDTH, want_h=P.HEIGHT):
    w, h, raw = parse_png(data, want_w, want_h)
    return unfilter(w, h, raw)


def stats(pix):
    cnt = collections.Counter(pix)
    mode_count = max(cnt.values())
    mode_value = min(v for v, c in cnt.items() if c == mode_count)  # ties -> smallest value
    return {
        "min": min(cnt),
        "max": max(cnt),
        "distinct": len(cnt),
        "mode_value": mode_value,
        "mode_fraction": round(mode_count / len(pix), 6),
        "mean": round(sum(v * c for v, c in cnt.items()) / len(pix), 6),
    }


def check_degenerate(name, st):
    if st["min"] == st["max"]:
        raise SystemExit(f"FATAL: {name} is constant")
    if st["distinct"] < P.MIN_DISTINCT:
        raise SystemExit(f"FATAL: {name} has only {st['distinct']} distinct values")
    if st["mode_fraction"] > P.MAX_MODE_FRACTION:
        raise SystemExit(f"FATAL: {name} modal value covers {st['mode_fraction']:.3f} of pixels")


def list_members(zf):
    infos = zf.infolist()
    if len(infos) != P.ZIP_ENTRIES:
        raise SystemExit(f"FATAL: zip has {len(infos)} entries, expected {P.ZIP_ENTRIES}")
    imgs, cvm = [], set()
    for info in infos:
        m = MEMBER_RE.match(info.filename)
        if m:
            if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                raise SystemExit(f"FATAL: {info.filename} uses compression {info.compress_type}")
            imgs.append(info.filename)
            continue
        c = CVM_RE.match(info.filename)
        if c:
            cvm.add((c.group(1), c.group(2)))
    imgs.sort()
    per_split = collections.Counter(MEMBER_RE.match(n).group(1) for n in imgs)
    if dict(per_split) != P.SPLIT_IMAGE_COUNTS:
        raise SystemExit(f"FATAL: img counts {dict(per_split)} != {P.SPLIT_IMAGE_COUNTS}")
    cvm_split = collections.Counter(s for s, _ in cvm)
    if dict(cvm_split) != P.SPLIT_CVM_COUNTS:
        raise SystemExit(f"FATAL: CVM counts {dict(cvm_split)} != {P.SPLIT_CVM_COUNTS}")
    return imgs, cvm


def cmd_check_readme(path):
    data = open(path, "rb").read()
    if len(data) != P.README_BYTES or hashlib.sha256(data).hexdigest() != P.README_SHA256:
        raise SystemExit("FATAL: README.md size/sha256 differs from the pinned revision")
    text = data.decode("utf-8")
    for snippet in P.README_LICENSE_SNIPPETS:
        if snippet not in text:
            raise SystemExit(f"FATAL: README.md lacks licence/source text {snippet!r}")
    print("readme_check=ok license=CC-BY-4.0")


def cmd_check_zip(path):
    with zipfile.ZipFile(path) as zf:
        imgs, cvm = list_members(zf)
        for name in imgs:
            with zf.open(name) as fh:
                head = fh.read(33)
            if head[:8] != PNG_SIG or head[12:16] != b"IHDR":
                raise SystemExit(f"FATAL: {name} is not a PNG")
            w, h, bd, ct, cm, fm, im = struct.unpack(">IIBBBBB", head[16:29])
            if (w, h, bd, ct, im) != (P.WIDTH, P.HEIGHT, 8, 0, 0):
                raise SystemExit(f"FATAL: {name} IHDR {w}x{h} bd={bd} ct={ct} im={im}")
    print(f"zip_check=ok img_members={len(imgs)} cvm_members={len(cvm)}")


def cmd_build(data_root):
    dl = os.path.join(data_root, "downloads", P.DATASET_ID)
    zpath = os.path.join(dl, P.ZIP_NAME)
    out_dir = os.path.join(data_root, "samples", P.DATASET_ID, P.SERIES_ID)
    idx_dir = os.path.join(data_root, "index", P.DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", P.DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    if os.path.getsize(zpath) != P.ZIP_BYTES:
        raise SystemExit("FATAL: zip size differs from pin")
    h = hashlib.sha256()
    with open(zpath, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != P.ZIP_SHA256:
        raise SystemExit("FATAL: zip sha256 differs from pin")
    for f in os.listdir(out_dir):
        if f.endswith(".bin") or f.endswith(".tmp"):
            os.remove(os.path.join(out_dir, f))

    rows, seen, dropped = [], {}, {}
    with zipfile.ZipFile(zpath) as zf:
        imgs, cvm = list_members(zf)
        for i, name in enumerate(imgs):
            split, stem = MEMBER_RE.match(name).groups()
            try:
                pix = decode_png(zf.read(name))
            except PngError as exc:
                raise SystemExit(f"FATAL: {name}: {exc}")
            digest = hashlib.sha256(pix).hexdigest()
            if digest in seen:
                dropped[name] = seen[digest]
                continue
            seen[digest] = name
            st = stats(pix)
            check_degenerate(name, st)
            fname = f"{split.lower()}_{stem}.bin"
            tmp = os.path.join(out_dir, fname + ".tmp")
            with open(tmp, "wb") as fh:
                fh.write(pix)
            os.replace(tmp, os.path.join(out_dir, fname))
            rows.append({
                "dataset_id": P.DATASET_ID,
                "series_id": P.SERIES_ID,
                "sample_path": f"samples/{P.DATASET_ID}/{P.SERIES_ID}/{fname}",
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(pix),
                "value_count": len(pix),
                "sample_shape": [P.HEIGHT, P.WIDTH],
                "sample_axes": ["image_row", "image_column"],
                "source_member": name,
                "split": split,
                "has_crack": (split, stem) in cvm,
                "sha256": digest,
                **st,
            })
            if (i + 1) % 200 == 0:
                print(f"decoded {i + 1}/{len(imgs)}", flush=True)
    if dropped != P.EXPECTED_DUPLICATES:
        raise SystemExit(f"FATAL: duplicate set {dropped} != pinned {P.EXPECTED_DUPLICATES}")
    if len(rows) != P.EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL: {len(rows)} samples, expected {P.EXPECTED_SAMPLES}")
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    agg = hashlib.sha256("".join(
        f"{os.path.basename(r['sample_path'])}\t{r['sha256']}\n" for r in rows).encode()).hexdigest()
    if P.AGGREGATE_SHA256 and agg != P.AGGREGATE_SHA256:
        raise SystemExit(f"FATAL: aggregate sha256 {agg} != pinned {P.AGGREGATE_SHA256}")
    summary = {
        "samples": len(rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in rows),
        "per_split": dict(collections.Counter(r["split"] for r in rows)),
        "crack_free": sum(1 for r in rows if not r["has_crack"]),
        "dropped_duplicates": dropped,
        "aggregate_sha256": agg,
        "distinct_min": min(r["distinct"] for r in rows),
        "distinct_median": sorted(r["distinct"] for r in rows)[len(rows) // 2],
        "mode_fraction_max": max(r["mode_fraction"] for r in rows),
        "saturated_255_samples": sum(1 for r in rows if r["max"] == 255),
        "zero_min_samples": sum(1 for r in rows if r["min"] == 0),
    }
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print("build_summary " + json.dumps(summary, sort_keys=True))


def main(argv):
    if len(argv) != 3 or argv[1] not in ("check-zip", "check-readme", "build"):
        raise SystemExit(__doc__)
    {"check-zip": cmd_check_zip, "check-readme": cmd_check_readme, "build": cmd_build}[argv[1]](argv[2])


if __name__ == "__main__":
    main(sys.argv)
