#!/usr/bin/env python3
"""KCC LASM BMP helper (pure stdlib).

Commands
  selftest                                   decode synthetic odd-width BMPs and check byte-exactness
  table   --table T --selection S            validate the PANGAEA 864227 textfile table and re-derive the pinned selection
  list    --selection S                      print "<file>\t<url>\t<kB>" for each selected file
  check-prefix --prefix P --kb K --total N   validate a >=1146-byte header prefix; N = server-reported total size (or 0)
  check-file --file F --kb K                 full structural validation of a downloaded BMP
  decode  --file F --out O                   write the pixel matrix (padding stripped, rows top-down) as raw uint8; print JSON stats

Format accepted (anything else is fatal): 'BM' magic, BITMAPINFOHEADER family (header size >= 40),
planes 1, 8 bits per pixel, BI_RGB (compression 0), 256-entry palette (or biClrUsed 0) that is the
identity grey ramp (B=G=R=index), bfOffBits = 14 + header size + 4*256, and file size exactly
bfOffBits + rowstride*|height| with rowstride = ceil(width/4)*4.
"""
import argparse
import hashlib
import json
import os
import struct
import sys

DATASET_ID = "pangaea_kcc_colle_gnifetti_lasm_ice_microstructure_u8"
EXCLUDED_BAGS = {"26", "32", "80", "81"}
STRIDE = 11
EXPECTED_ROWS = 92
EXPECTED_SELECTED = 7
URL_PREFIX = "https://hs.pangaea.de/Projects/Colle_Gnifetti/LASM/"


class BmpError(Exception):
    pass


def parse_header(buf, file_size=None):
    if len(buf) < 54:
        raise BmpError("prefix too short (%d bytes)" % len(buf))
    if buf[:2] != b"BM":
        raise BmpError("missing BM magic (got %r)" % buf[:2])
    bf_size, bf_off = struct.unpack_from("<I4xI", buf, 2)
    hsize, width, height, planes, bpp, comp, img_size, xppm, yppm, clr_used, clr_imp = struct.unpack_from(
        "<IiiHHIIiiII", buf, 14)
    if hsize < 40:
        raise BmpError("unsupported DIB header size %d" % hsize)
    if planes != 1 or bpp != 8 or comp != 0:
        raise BmpError("need planes=1 bpp=8 BI_RGB, got planes=%d bpp=%d compression=%d" % (planes, bpp, comp))
    if clr_used not in (0, 256):
        raise BmpError("palette has %d entries, need 256" % clr_used)
    if width <= 0 or height == 0:
        raise BmpError("bad dimensions %dx%d" % (width, height))
    pal_off = 14 + hsize
    if bf_off != pal_off + 1024:
        raise BmpError("bfOffBits %d != 14 + %d + 1024" % (bf_off, hsize))
    if len(buf) < bf_off:
        raise BmpError("prefix shorter than pixel offset %d" % bf_off)
    pal = buf[pal_off:pal_off + 1024]
    for k in range(256):
        if pal[4 * k:4 * k + 3] != bytes((k, k, k)):
            raise BmpError("palette entry %d is not grey identity: %r" % (k, pal[4 * k:4 * k + 4]))
    rows = abs(height)
    stride = (width + 3) // 4 * 4
    expect = bf_off + stride * rows
    if bf_size not in (0, expect):
        raise BmpError("bfSize %d != expected %d" % (bf_size, expect))
    if file_size is not None and file_size != expect:
        raise BmpError("file size %d != expected %d (%dx%d)" % (file_size, expect, width, rows))
    return {
        "offset": bf_off, "width": width, "height": rows, "bottom_up": height > 0,
        "stride": stride, "file_size": expect, "x_ppm": xppm, "y_ppm": yppm, "header_size": hsize,
    }


def kb_matches(size, kb):
    # PANGAEA 'File size [kByte]' is size/1024 rounded to the nearest integer.
    return abs(size / 1024.0 - kb) <= 0.5 + 1e-9


def decode_to(path, out_path):
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) != size:
        raise BmpError("short read")
    h = parse_header(data, size)
    off, w, rows, stride = h["offset"], h["width"], h["height"], h["stride"]
    order = range(rows - 1, -1, -1) if h["bottom_up"] else range(rows)
    sha = hashlib.sha256()
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as out:
        chunk = []
        for r in order:
            s = off + r * stride
            chunk.append(data[s:s + w])
            if len(chunk) == 256:
                blob = b"".join(chunk)
                sha.update(blob)
                out.write(blob)
                chunk = []
        if chunk:
            blob = b"".join(chunk)
            sha.update(blob)
            out.write(blob)
    os.replace(tmp, out_path)
    del data
    with open(out_path, "rb") as fh:
        pix = fh.read()
    n = len(pix)
    if n != w * rows:
        raise BmpError("decoded %d values, want %d" % (n, w * rows))
    hist = [pix.count(bytes((v,))) for v in range(256)]
    present = [v for v in range(256) if hist[v]]
    mean = sum(v * c for v, c in enumerate(hist)) / n
    cum, p50 = 0, None
    for v in range(256):
        cum += hist[v]
        if p50 is None and cum * 2 >= n:
            p50 = v
    return {
        "width": w, "height": rows, "bottom_up": h["bottom_up"], "x_ppm": h["x_ppm"], "y_ppm": h["y_ppm"],
        "header_offset": off, "value_count": n, "sha256": sha.hexdigest(),
        "min": present[0], "max": present[-1], "distinct_values": len(present),
        "mean": round(mean, 4), "median": p50,
        "zero_fraction": round(hist[0] / n, 6), "frac_255": round(hist[255] / n, 6),
        "mode": max(range(256), key=lambda v: hist[v]),
    }


def read_table(path):
    text = open(path, encoding="utf-8").read()
    if "*/\n" not in text:
        raise BmpError("table has no PANGAEA header terminator")
    head, body = text.split("*/\n", 1)
    if "PANGAEA.864227" not in head:
        raise BmpError("table is not PANGAEA.864227")
    if "Creative Commons Attribution 3.0 Unported (CC-BY-3.0)" not in head:
        raise BmpError("license line CC-BY-3.0 not found in table header")
    lines = [l for l in body.splitlines() if l.strip()]
    if lines[0].split("\t") != ["Depth ice/snow [m]", "Sample label", "File name", "File size [kByte]", "URL file"]:
        raise BmpError("unexpected column header %r" % lines[0])
    rows = []
    for l in lines[1:]:
        f = l.split("\t")
        if len(f) != 5:
            raise BmpError("bad row %r" % l)
        depth, label, name, kb, url = f
        if name != "KCC_LASM_%s.bmp" % label or url != URL_PREFIX + name:
            raise BmpError("inconsistent row %r" % l)
        rows.append({"depth_m": float(depth), "label": label, "file": name, "kb": int(kb), "url": url})
    if len(rows) != EXPECTED_ROWS:
        raise BmpError("table has %d rows, want %d" % (len(rows), EXPECTED_ROWS))
    for a, b in zip(rows, rows[1:]):
        if not b["depth_m"] > a["depth_m"]:
            raise BmpError("table not in increasing depth order at %s" % b["label"])
    return rows


def derive_selection(rows):
    pop = [r for r in rows if r["label"].split("_")[0] not in EXCLUDED_BAGS]
    sel = []
    for i in range(0, len(pop), STRIDE):
        r = dict(pop[i])
        r["population_index"] = i
        r["population_size"] = len(pop)
        sel.append(r)
    return sel


def read_selection(path):
    out = []
    for line in open(path, encoding="utf-8"):
        if line.startswith("#") or not line.strip():
            continue
        f = line.rstrip("\n").split("\t")
        if f[0] == "population_index":
            continue
        out.append({"population_index": int(f[0]), "depth_m": float(f[1]), "label": f[2], "file": f[3],
                    "kb": int(f[4]), "url": f[5]})
    if len(out) != EXPECTED_SELECTED:
        raise BmpError("selection has %d rows, want %d" % (len(out), EXPECTED_SELECTED))
    return out


def make_bmp(width, height, pixels_topdown, bottom_up=True, pad_byte=0):
    stride = (width + 3) // 4 * 4
    rows = [bytes(pixels_topdown[r * width:(r + 1) * width]) + bytes([pad_byte]) * (stride - width)
            for r in range(height)]
    if bottom_up:
        rows = rows[::-1]
    pix = b"".join(rows)
    pal = b"".join(bytes((k, k, k, 0)) for k in range(256))
    off = 14 + 108 + 1024
    dib = struct.pack("<IiiHHIIiiII", 108, width, height if bottom_up else -height, 1, 8, 0, len(pix),
                      50000, 50000, 256, 256) + bytes(108 - 40)
    return b"BM" + struct.pack("<IHHI", off + len(pix), 0, 0, off) + dib + pal + pix


def selftest():
    import random
    import tempfile
    rng = random.Random(864227)
    with tempfile.TemporaryDirectory(prefix="lasm_selftest_") as td:
        for (w, h, bu) in ((7, 5, True), (13, 4, False), (6371, 3, True), (8, 6, True), (1, 1, True)):
            px = [rng.randrange(256) for _ in range(w * h)]
            if w * h > 1:
                px[0], px[1] = 0, 255
            p = os.path.join(td, "t.bmp")
            with open(p, "wb") as fh:
                fh.write(make_bmp(w, h, px, bottom_up=bu, pad_byte=0xAB))
            o = os.path.join(td, "t.u8")
            st = decode_to(p, o)
            got = open(o, "rb").read()
            assert got == bytes(px), "decode mismatch %dx%d bottom_up=%s" % (w, h, bu)
            assert st["value_count"] == w * h and st["width"] == w and st["height"] == h
            assert st["sha256"] == hashlib.sha256(bytes(px)).hexdigest()
        # rejections
        good = make_bmp(5, 3, list(range(15)))
        bad_cases = {
            "magic": b"XX" + good[2:],
            "bpp": good[:28] + struct.pack("<H", 24) + good[30:],
            "comp": good[:30] + struct.pack("<I", 1) + good[34:],
            "palette": good[:14 + 108 + 4 * 7] + bytes((9, 9, 9, 0)) + good[14 + 108 + 4 * 8:],
            "truncated": good[:-1],
        }
        for name, blob in bad_cases.items():
            p = os.path.join(td, "bad.bmp")
            with open(p, "wb") as fh:
                fh.write(blob)
            try:
                decode_to(p, os.path.join(td, "bad.u8"))
            except BmpError:
                continue
            raise AssertionError("bad case %s accepted" % name)
    assert kb_matches(108306030, 105768) and kb_matches(124693626, 121771) and not kb_matches(124693626 + 1024, 121771)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--table")
    ap.add_argument("--selection")
    ap.add_argument("--prefix")
    ap.add_argument("--file")
    ap.add_argument("--out")
    ap.add_argument("--kb", type=int)
    ap.add_argument("--total", type=int, default=0)
    a = ap.parse_args()
    try:
        if a.cmd == "selftest":
            selftest()
        elif a.cmd == "table":
            rows = read_table(a.table)
            derived = derive_selection(rows)
            pinned = read_selection(a.selection)
            key = lambda r: (r["population_index"], r["label"], r["file"], r["kb"], r["url"], r["depth_m"])
            if [key(r) for r in derived] != [key(r) for r in pinned]:
                raise BmpError("re-derived selection differs from pinned selection:\n%s\n%s" % (
                    [key(r) for r in derived], [key(r) for r in pinned]))
            print("table ok: %d rows, population %d, selected %d (%s)" % (
                len(rows), derived[0]["population_size"], len(derived), " ".join(r["label"] for r in derived)))
        elif a.cmd == "list":
            for r in read_selection(a.selection):
                print("%s\t%s\t%d" % (r["file"], r["url"], r["kb"]))
        elif a.cmd == "check-prefix":
            buf = open(a.prefix, "rb").read()
            h = parse_header(buf)
            if not kb_matches(h["file_size"], a.kb):
                raise BmpError("header-implied size %d does not match table %d kB" % (h["file_size"], a.kb))
            if a.total and a.total != h["file_size"]:
                raise BmpError("server total %d != header-implied size %d" % (a.total, h["file_size"]))
            print(h["file_size"])
        elif a.cmd == "check-file":
            size = os.path.getsize(a.file)
            with open(a.file, "rb") as fh:
                buf = fh.read(4096)
            h = parse_header(buf, size)
            if not kb_matches(size, a.kb):
                raise BmpError("size %d does not match table %d kB" % (size, a.kb))
            print("%dx%d" % (h["width"], h["height"]))
        elif a.cmd == "decode":
            print(json.dumps(decode_to(a.file, a.out), sort_keys=True))
        else:
            ap.error("unknown command %s" % a.cmd)
    except BmpError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
