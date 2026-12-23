#!/usr/bin/env python3
"""Strict decoder for Sigma S6 OUT0 GeoTIFF radar images (pure stdlib).

Usage:
  s6_tiff.py selftest
  s6_tiff.py check <file.tif>...          # validate invariants, print summary
  s6_tiff.py build --table files.tsv --download-dir D --samples-dir S
                   --index I --stats J --data-root R

Every file must satisfy (otherwise the build stops; nothing is remapped):
  little-endian classic TIFF ('II*\\0'), one IFD, no SubIFD chain,
  256/257 ImageWidth/ImageLength = 1024, 258 BitsPerSample = 8,
  259 Compression = 1, 262 Photometric = 3 (palette), 277 SamplesPerPixel = 1
  (if present), 278 RowsPerStrip = 8, 284 PlanarConfig = 1 (if present),
  273/279 = 128 strips, each 8192 bytes (sum 1,048,576), inside the file,
  320 ColorMap = 768 SHORTs forming the identity grey ramp
  (R = G = B = i*257 for all i, or R = G = B = i),
  42113 GDAL_NODATA (ASCII) present and equal to "0".
The emitted sample is the concatenation of the 128 strips in order, i.e. the
1024x1024 palette-index raster row-major as stored (index == intensity).
"""
import hashlib
import json
import os
import struct
import sys

W = H = 1024
RPS = 8
NSTRIPS = H // RPS
STRIP = W * RPS
RASTER = W * H
FILE_SIZE = 1051674
TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8, 16: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d", 16: "Q"}


class TiffError(Exception):
    pass


def parse_ifd(buf):
    if len(buf) < 8 or buf[:4] != b"II*\x00":
        raise TiffError("not a little-endian classic TIFF")
    (off,) = struct.unpack_from("<I", buf, 4)
    if off + 2 > len(buf):
        raise TiffError("IFD offset out of range")
    (n,) = struct.unpack_from("<H", buf, off)
    if off + 2 + 12 * n + 4 > len(buf):
        raise TiffError("IFD truncated")
    tags = {}
    for k in range(n):
        tag, typ, cnt, val = struct.unpack_from("<HHII", buf, off + 2 + 12 * k)
        if typ not in TYPE_SIZES:
            raise TiffError(f"tag {tag}: unknown type {typ}")
        size = TYPE_SIZES[typ] * cnt
        if size <= 4:
            raw = buf[off + 2 + 12 * k + 8: off + 2 + 12 * k + 8 + size]
        else:
            if val + size > len(buf):
                raise TiffError(f"tag {tag}: data out of range")
            raw = buf[val: val + size]
        if typ == 2:
            value = raw.rstrip(b"\x00").decode("latin-1")
        elif typ in (5, 10):
            f = "<" + ("I" if typ == 5 else "i") * (2 * cnt)
            v = struct.unpack(f, raw)
            value = [v[2 * i] / v[2 * i + 1] if v[2 * i + 1] else float("nan") for i in range(cnt)]
        elif typ in (7,):
            value = raw
        else:
            value = list(struct.unpack("<" + TYPE_FMT[typ] * cnt, raw))
        if tag in tags:
            raise TiffError(f"duplicate tag {tag}")
        tags[tag] = (typ, cnt, value)
    (nxt,) = struct.unpack_from("<I", buf, off + 2 + 12 * n)
    if nxt != 0:
        raise TiffError("more than one IFD")
    return tags


def one(tags, tag):
    if tag not in tags:
        raise TiffError(f"missing tag {tag}")
    typ, cnt, val = tags[tag]
    if cnt != 1 or isinstance(val, (str, bytes)):
        raise TiffError(f"tag {tag}: expected one value, got count {cnt}")
    return val[0]


def decode(buf, check_size=True):
    """Return (raster bytes, info dict). Raises TiffError on any deviation."""
    if check_size and len(buf) != FILE_SIZE:
        raise TiffError(f"file size {len(buf)} != {FILE_SIZE}")
    tags = parse_ifd(buf)
    want = {256: W, 257: H, 258: 8, 259: 1, 262: 3, 278: RPS}
    for tag, v in want.items():
        got = one(tags, tag)
        if got != v:
            raise TiffError(f"tag {tag} = {got}, expected {v}")
    for tag, v in ((277, 1), (284, 1)):
        if tag in tags and one(tags, tag) != v:
            raise TiffError(f"tag {tag} = {one(tags, tag)}, expected {v}")
    for tag in (273, 279):
        if tag not in tags or tags[tag][1] != NSTRIPS:
            raise TiffError(f"tag {tag}: expected {NSTRIPS} strips")
    offs = tags[273][2]
    cnts = tags[279][2]
    if any(c != STRIP for c in cnts) or sum(cnts) != RASTER:
        raise TiffError("StripByteCounts are not 128 x 8192")
    for o in offs:
        if o + STRIP > len(buf):
            raise TiffError("strip out of range")
    if 320 not in tags or tags[320][1] != 768 or tags[320][0] != 3:
        raise TiffError("ColorMap missing or not 768 SHORTs")
    cmap = tags[320][2]
    r, g, b = cmap[0:256], cmap[256:512], cmap[512:768]
    if not (r == g == b):
        raise TiffError("ColorMap is not grey (R, G, B differ)")
    if r == [i * 257 for i in range(256)]:
        ramp = "i*257"
    elif r == list(range(256)):
        ramp = "i"
    else:
        raise TiffError("ColorMap is not the identity ramp")
    if 42113 not in tags or tags[42113][0] != 2:
        raise TiffError("GDAL_NODATA (42113) missing")
    nodata = tags[42113][2].strip()
    if nodata != "0":
        raise TiffError(f"GDAL_NODATA = {nodata!r}, expected '0'")
    raster = b"".join(buf[o: o + STRIP] for o in offs)
    info = {
        "colormap_ramp": ramp,
        "gdal_nodata": nodata,
        "first_strip_offset": offs[0],
        "strips_contiguous": all(offs[i + 1] == offs[i] + STRIP for i in range(NSTRIPS - 1)),
        "host_computer": tags[316][2] if 316 in tags and tags[316][0] == 2 else None,
    }
    if 33550 in tags:
        info["model_pixel_scale"] = tags[33550][2]
    if 33922 in tags:
        info["model_tiepoint"] = tags[33922][2]
    return raster, info


def histogram(raster):
    # bytes.count per value runs in C
    return [raster.count(bytes([v])) for v in range(256)]


def make_synthetic(raster, ramp="i*257", nodata="0", rps=RPS, contiguous=False):
    """Build a minimal TIFF mimicking the Sigma S6 layout for self-tests."""
    entries = []
    nstrips = H // rps
    strip = W * rps
    ifd_off = 8
    ntags = 13
    data_off = ifd_off + 2 + 12 * ntags + 4
    blobs = b""

    def add_blob(b):
        nonlocal blobs
        o = data_off + len(blobs)
        blobs += b
        if len(blobs) % 2:
            blobs += b"\x00"
        return o

    cm = [i * 257 if ramp == "i*257" else i for i in range(256)] * 3
    cm_off = add_blob(struct.pack("<768H", *cm))
    sw_off = add_blob(b"sigmaS6\x00")
    nd = nodata.encode() + b"\x00"
    nd_val = nd if len(nd) <= 4 else None
    nd_off = None if nd_val else add_blob(nd)
    scale_off = add_blob(struct.pack("<3d", 2e-4, 9.765625e-05, 0.0))
    cnt_off = add_blob(struct.pack(f"<{nstrips}I", *([strip] * nstrips)))
    offs_pos = len(blobs)
    off_off = add_blob(b"\x00" * 4 * nstrips)
    raster_start = data_off + len(blobs)
    # strips stored in reverse order unless contiguous, to test offset handling
    order = list(range(nstrips)) if contiguous else list(reversed(range(nstrips)))
    strip_offs = [0] * nstrips
    body = b""
    for k in order:
        strip_offs[k] = raster_start + len(body)
        body += raster[k * strip: (k + 1) * strip]
    blobs = blobs[:offs_pos] + struct.pack(f"<{nstrips}I", *strip_offs) + blobs[offs_pos + 4 * nstrips:]

    def ent(tag, typ, cnt, val_bytes):
        entries.append(struct.pack("<HHI", tag, typ, cnt) + val_bytes.ljust(4, b"\x00"))

    ent(256, 3, 1, struct.pack("<H", W))
    ent(257, 3, 1, struct.pack("<H", H))
    ent(258, 3, 1, struct.pack("<H", 8))
    ent(259, 3, 1, struct.pack("<H", 1))
    ent(262, 3, 1, struct.pack("<H", 3))
    ent(273, 4, nstrips, struct.pack("<I", off_off))
    ent(277, 3, 1, struct.pack("<H", 1))
    ent(278, 3, 1, struct.pack("<H", rps))
    ent(279, 4, nstrips, struct.pack("<I", cnt_off))
    ent(305, 2, 8, struct.pack("<I", sw_off))
    ent(320, 3, 768, struct.pack("<I", cm_off))
    ent(33550, 12, 3, struct.pack("<I", scale_off))
    if nd_val:
        ent(42113, 2, len(nd), nd_val)
    else:
        ent(42113, 2, len(nd), struct.pack("<I", nd_off))
    assert len(entries) == ntags
    return (b"II*\x00" + struct.pack("<I", ifd_off) + struct.pack("<H", ntags)
            + b"".join(entries) + b"\x00\x00\x00\x00" + blobs + body)


def selftest():
    import random
    rng = random.Random(1234)
    raster = bytes(rng.randrange(256) for _ in range(RASTER))
    for contiguous in (False, True):
        for ramp in ("i*257", "i"):
            t = make_synthetic(raster, ramp=ramp, contiguous=contiguous)
            got, info = decode(t, check_size=False)
            assert got == raster, "raster mismatch"
            assert info["colormap_ramp"] == ramp
            assert info["strips_contiguous"] == contiguous
    bad_cases = {
        "nodata": make_synthetic(raster, nodata="255"),
        "rps": make_synthetic(raster, rps=16),
    }
    t = bytearray(make_synthetic(raster))
    # corrupt one colormap entry
    tags = parse_ifd(bytes(t))
    t2 = bytearray(t)
    cm_off = struct.unpack_from("<I", t, 8 + 2 + 12 * 10 + 8)[0]
    struct.pack_into("<H", t2, cm_off + 2 * 5, 7)
    bad_cases["cmap"] = bytes(t2)
    bad_cases["be"] = b"MM\x00*" + bytes(t[4:])
    bad_cases["trunc"] = bytes(t[: len(t) - 100])
    for name, b in bad_cases.items():
        try:
            decode(b, check_size=False)
        except TiffError:
            continue
        raise AssertionError(f"selftest: bad case {name} accepted")
    try:
        decode(make_synthetic(raster), check_size=True)
        raise AssertionError("size check not enforced")
    except TiffError:
        pass
    print("s6_tiff selftest ok")


def read_table(path):
    with open(path, encoding="utf-8") as fh:
        lines = [l.rstrip("\n").split("\t") for l in fh if l.strip()]
    hdr = lines[0]
    return [dict(zip(hdr, r)) for r in lines[1:]]


def build(args):
    rows = read_table(args["--table"])
    dl = args["--download-dir"]
    sdir = os.path.join(args["--samples-dir"], "sigma_s6_radar_intensity_u8")
    root = os.path.abspath(args["--data-root"])
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(os.path.dirname(args["--index"]), exist_ok=True)
    os.makedirs(os.path.dirname(args["--stats"]), exist_ok=True)
    keep = set()
    out_rows = []
    tot_hist = [0] * 256
    ramps = {}
    for r in rows:
        name = r["filename"]
        src = os.path.join(dl, "files", name)
        with open(src, "rb") as fh:
            buf = fh.read()
        if len(buf) != int(r["size_bytes"]):
            raise SystemExit(f"{name}: size {len(buf)} != pinned {r['size_bytes']}")
        if hashlib.sha256(buf).hexdigest() != r.get("sha256"):
            raise SystemExit(f"{name}: sha256 does not match the pin in files.tsv")
        try:
            raster, info = decode(buf)
        except TiffError as e:
            raise SystemExit(f"{name}: {e}")
        hist = histogram(raster)
        mx = max(hist)
        if mx == RASTER:
            raise SystemExit(f"{name}: constant image")
        if mx / RASTER >= 0.8:
            raise SystemExit(f"{name}: one value fills {mx / RASTER:.3f} of the image")
        nonzero_values = sum(1 for v in range(1, 256) if hist[v])
        if nonzero_values < 16:
            raise SystemExit(f"{name}: only {nonzero_values} distinct non-zero values")
        for v in range(256):
            tot_hist[v] += hist[v]
        ramps[info["colormap_ramp"]] = ramps.get(info["colormap_ramp"], 0) + 1
        stem = name[:-4]
        out = os.path.join(sdir, stem + ".u8")
        tmp = out + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(raster)
        os.replace(tmp, out)
        keep.add(os.path.basename(out))
        vmin = min(v for v in range(256) if hist[v])
        vmax = max(v for v in range(256) if hist[v])
        out_rows.append({
            "dataset_id": "pangaea_mosaic_polarstern_sigma_s6_ice_radar_image_u8",
            "series_id": "sigma_s6_radar_intensity_u8",
            "sample_path": os.path.relpath(out, root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": RASTER,
            "value_count": RASTER,
            "shape": [H, W],
            "source_file": name,
            "source_url": r["url"],
            "leg": r["leg"],
            "pangaea_id": r["pangaea_id"],
            "date_time_utc": r["date_time"],
            "latitude": r["latitude"],
            "longitude": r["longitude"],
            "min": vmin,
            "max": vmax,
            "zero_fraction": round(hist[0] / RASTER, 6),
            "dominant_value_fraction": round(mx / RASTER, 6),
            "distinct_values": sum(1 for c in hist if c),
            "colormap_ramp": info["colormap_ramp"],
            "gdal_nodata": info["gdal_nodata"],
            "model_pixel_scale": info.get("model_pixel_scale"),
            "model_tiepoint": info.get("model_tiepoint"),
            "sha256": hashlib.sha256(raster).hexdigest(),
        })
    for f in os.listdir(sdir):
        if f not in keep:
            os.remove(os.path.join(sdir, f))
    tmp = args["--index"] + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for o in out_rows:
            fh.write(json.dumps(o, sort_keys=True) + "\n")
    os.replace(tmp, args["--index"])
    total = RASTER * len(out_rows)
    zf = sorted(o["zero_fraction"] for o in out_rows)
    stats = {
        "sample_count": len(out_rows),
        "total_size_bytes": total,
        "colormap_ramps": ramps,
        "global_zero_fraction": tot_hist[0] / total,
        "zero_fraction_min_median_max": [zf[0], zf[len(zf) // 2], zf[-1]],
        "max_dominant_value_fraction": max(o["dominant_value_fraction"] for o in out_rows),
        "global_histogram": tot_hist,
    }
    with open(args["--stats"], "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1)
    print(f"built {len(out_rows)} samples, {total} bytes; ramps={ramps}; "
          f"zero fraction min/median/max={stats['zero_fraction_min_median_max']}")


def parse_kv(argv):
    d = {}
    i = 0
    while i < len(argv):
        d[argv[i]] = argv[i + 1]
        i += 2
    return d


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "selftest":
        selftest()
    elif cmd == "check":
        bad = 0
        for p in argv[2:]:
            with open(p, "rb") as fh:
                buf = fh.read()
            try:
                raster, info = decode(buf)
            except TiffError as e:
                print(f"INVALID {p}: {e}")
                bad += 1
                continue
            hist = histogram(raster)
            print(f"ok {os.path.basename(p)} ramp={info['colormap_ramp']} nodata={info['gdal_nodata']} "
                  f"zero={hist[0] / RASTER:.3f} max_fill={max(hist) / RASTER:.3f} "
                  f"distinct={sum(1 for c in hist if c)} vmax={max(v for v in range(256) if hist[v])}")
        if bad:
            raise SystemExit(1)
    elif cmd == "build":
        build(parse_kv(argv[2:]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
