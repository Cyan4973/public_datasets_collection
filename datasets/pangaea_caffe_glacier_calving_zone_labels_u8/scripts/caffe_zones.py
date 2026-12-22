#!/usr/bin/env python3
"""CaFFe (PANGAEA.940950) zone label maps: zip-member + PNG decoding, pure stdlib.

Subcommands
  selftest                      synthetic PNG (all 5 filter types) + synthetic zip member tests
  check-cd   --tail --table     validate the fetched central directory/EOCD against the pinned table
  list       --table            print selected members: basename start end length
  check-member --table --basename --file   validate one fetched zip-member range
  build      ...                decode every selected member into raw uint8 samples + index

The zip is data_raw.zip (2,858,650,015 bytes). Each selected member is range-fetched
as [local header offset, local header offset + local header length + compressed size).
The local header length (30 + name length + local extra length) is read from the
LOCAL header, never derived from the central directory (whose extra field differs).
"""
import argparse
import hashlib
import io
import json
import os
import struct
import sys
import zlib
from array import array
from itertools import accumulate
from operator import add

DATASET_ID = "pangaea_caffe_glacier_calving_zone_labels_u8"
SERIES_ID = "caffe_zone_label_u8"
ZIP_SIZE = 2858650015
CD_OFFSET = 2858255282
CD_SIZE = 394711
CD_ENTRIES = 2735
ZONE_COUNT = 681
ALLOWED_CODES = (0, 64, 127, 254)
PNG_SIG = b"\x89PNG\r\n\x1a\n"

TABLE_FIELDS = [
    "basename", "member_path", "split", "glacier", "date", "mission",
    "pixel_spacing_m", "quality_factor", "orbit",
    "local_header_offset", "local_header_len", "compressed_size",
    "uncompressed_size", "crc32", "width", "height", "selected",
]
INT_FIELDS = {"local_header_offset", "local_header_len", "compressed_size",
              "uncompressed_size", "crc32", "width", "height", "selected"}


def die(msg):
    print("ERROR: " + msg, file=sys.stderr)
    sys.exit(1)


# ----------------------------------------------------------------------------- table

def read_table(path):
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != TABLE_FIELDS:
            die("unexpected table header in %s" % path)
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) != len(TABLE_FIELDS):
                die("bad table row: %r" % line)
            row = dict(zip(TABLE_FIELDS, parts))
            for k in INT_FIELDS:
                row[k] = int(row[k])
            rows.append(row)
    names = [r["basename"] for r in rows]
    if len(rows) != ZONE_COUNT or len(set(names)) != ZONE_COUNT:
        die("table must list %d unique zone maps" % ZONE_COUNT)
    if names != sorted(names):
        die("table must be sorted by basename")
    for i, r in enumerate(rows):
        if r["selected"] != (1 if i % 8 == 0 else 0):
            die("selection is not the pinned every-8th-in-basename-order stride at %s" % r["basename"])
    return rows


def selected_rows(rows):
    return [r for r in rows if r["selected"] == 1]


# ----------------------------------------------------------------------------- zip

def parse_eocd_cd(tail, tail_offset):
    """Parse EOCD + central directory from bytes starting at absolute tail_offset."""
    if len(tail) < 22 or tail[-22:-18] != b"PK\x05\x06":
        die("EOCD signature not at end of tail")
    (_sig, disk, cdisk, n_disk, n_total, cd_size, cd_off, clen) = struct.unpack("<IHHHHIIH", tail[-22:])
    if clen != 0 or disk != 0 or cdisk != 0 or n_disk != n_total:
        die("unexpected EOCD fields")
    rel = cd_off - tail_offset
    if rel < 0 or rel + cd_size != len(tail) - 22:
        die("central directory not where EOCD says")
    entries = {}
    p = rel
    end = rel + cd_size
    while p < end:
        if tail[p:p + 4] != b"PK\x01\x02":
            die("bad central directory signature at %d" % p)
        (_s, _vm, _vn, flags, method, _mt, _md, crc, cs, us, nl, el, cl, _ds, _ia, _ea, lho) = \
            struct.unpack("<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        name = tail[p + 46:p + 46 + nl].decode("utf-8")
        entries[name] = dict(flags=flags, method=method, crc32=crc, compressed_size=cs,
                             uncompressed_size=us, local_header_offset=lho)
        p += 46 + nl + el + cl
    return dict(n_total=n_total, cd_size=cd_size, cd_offset=cd_off, entries=entries)


def parse_local_member(buf, expect_name=None):
    """Parse a range starting at a local file header; return (name, header dict, data offset)."""
    if len(buf) < 30 or buf[:4] != b"PK\x03\x04":
        die("local file header signature missing")
    (_sig, _ver, flags, method, _mt, _md, crc, cs, us, nl, el) = struct.unpack("<IHHHHHIIIHH", buf[:30])
    name = buf[30:30 + nl].decode("utf-8")
    if expect_name is not None and name != expect_name:
        die("local header name %r != expected %r" % (name, expect_name))
    return name, dict(flags=flags, method=method, crc32=crc, compressed_size=cs,
                      uncompressed_size=us), 30 + nl + el


def inflate_member(buf, row):
    name, hdr, off = parse_local_member(buf, row["member_path"])
    if off != row["local_header_len"]:
        die("%s: local header length %d != pinned %d" % (name, off, row["local_header_len"]))
    if hdr["method"] != 8 or hdr["flags"] & 0x0009:
        die("%s: expected plain deflate member without data descriptor/encryption" % name)
    if len(buf) != off + row["compressed_size"]:
        die("%s: range length %d != header+compressed %d" % (name, len(buf), off + row["compressed_size"]))
    d = zlib.decompressobj(-15)
    data = d.decompress(buf[off:]) + d.flush()
    if not d.eof or d.unused_data:
        die("%s: deflate stream not cleanly terminated" % name)
    if len(data) != row["uncompressed_size"]:
        die("%s: inflated %d bytes != CD size %d" % (name, len(data), row["uncompressed_size"]))
    if zlib.crc32(data) & 0xFFFFFFFF != row["crc32"]:
        die("%s: CRC32 mismatch" % name)
    return data


# ----------------------------------------------------------------------------- PNG

def png_chunks(png):
    if png[:8] != PNG_SIG:
        die("not a PNG")
    p = 8
    while p < len(png):
        if p + 8 > len(png):
            die("truncated PNG chunk header")
        ln, typ = struct.unpack(">I4s", png[p:p + 8])
        body = png[p + 8:p + 8 + ln]
        if len(body) != ln or p + 12 + ln > len(png):
            die("truncated PNG chunk %r" % typ)
        crc = struct.unpack(">I", png[p + 8 + ln:p + 12 + ln])[0]
        if zlib.crc32(typ + body) & 0xFFFFFFFF != crc:
            die("PNG chunk CRC mismatch in %r" % typ)
        yield typ, body
        p += 12 + ln
        if typ == b"IEND":
            break


def png_gray8_ihdr_and_idat(png):
    ihdr = None
    idat = []
    seen_end = False
    for typ, body in png_chunks(png):
        if typ == b"IHDR":
            ihdr = struct.unpack(">IIBBBBB", body)
        elif typ == b"IDAT":
            idat.append(body)
        elif typ == b"IEND":
            seen_end = True
    if ihdr is None or not idat or not seen_end:
        die("PNG missing IHDR/IDAT/IEND")
    w, h, bd, ct, cm, fm, il = ihdr
    if (bd, ct, cm, fm, il) != (8, 0, 0, 0, 0):
        die("PNG must be 8-bit grayscale, non-interlaced; got bd=%d ct=%d il=%d" % (bd, ct, il))
    if w <= 0 or h <= 0:
        die("PNG has empty dimensions")
    return w, h, b"".join(idat)


def _low_bytes(values, typecode):
    """Low byte of each int (mod 256) via C-level array cast (little-endian host required)."""
    arr = array(typecode, values)
    return memoryview(arr).cast("B")[::arr.itemsize].tobytes()


def unfilter_gray8(raw, w, h):
    """Undo PNG scanline filters for bpp=1. Returns (pixels bytes, filter-type counts)."""
    stride = w + 1
    if len(raw) != stride * h:
        die("IDAT inflated to %d bytes, expected %d" % (len(raw), stride * h))
    out = bytearray(w * h)
    prior = bytes(w)
    counts = [0, 0, 0, 0, 0]
    for y in range(h):
        ft = raw[y * stride]
        line = raw[y * stride + 1:(y + 1) * stride]
        if ft == 0:
            cur = bytes(line)
        elif ft == 1:
            cur = _low_bytes(accumulate(line), "Q")
        elif ft == 2:
            cur = _low_bytes(map(add, line, prior), "H")
        elif ft == 3:
            c = bytearray(w)
            left = 0
            for i in range(w):
                left = (line[i] + ((left + prior[i]) >> 1)) & 0xFF
                c[i] = left
            cur = bytes(c)
        elif ft == 4:
            c = bytearray(w)
            left = 0
            upleft = 0
            for i in range(w):
                up = prior[i]
                pp = left + up - upleft
                pa = abs(pp - left)
                pb = abs(pp - up)
                pc = abs(pp - upleft)
                if pa <= pb and pa <= pc:
                    pred = left
                elif pb <= pc:
                    pred = up
                else:
                    pred = upleft
                left = (line[i] + pred) & 0xFF
                c[i] = left
                upleft = up
            cur = bytes(c)
        else:
            die("invalid PNG filter type %d on row %d" % (ft, y))
        counts[ft] += 1
        out[y * w:(y + 1) * w] = cur
        prior = cur
    return bytes(out), counts


def decode_zone_png(png):
    w, h, idat = png_gray8_ihdr_and_idat(png)
    d = zlib.decompressobj()
    raw = d.decompress(idat) + d.flush()
    if not d.eof:
        die("IDAT zlib stream truncated")
    pix, counts = unfilter_gray8(raw, w, h)
    return w, h, pix, counts


def histogram(pix):
    return {v: pix.count(bytes([v])) for v in range(256) if bytes([v]) in pix}


# ----------------------------------------------------------------------------- selftest

def _ref_filter(rows_, w, ftypes):
    """Reference PNG forward filter (bpp=1), straightforward per-pixel."""
    out = bytearray()
    prior = [0] * w
    for row, ft in zip(rows_, ftypes):
        out.append(ft)
        for i in range(w):
            a = row[i - 1] if i else 0
            b = prior[i]
            c = prior[i - 1] if i else 0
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
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            out.append((row[i] - pred) & 0xFF)
        prior = list(row)
    return bytes(out)


def _chunk(typ, body):
    return struct.pack(">I", len(body)) + typ + body + struct.pack(">I", zlib.crc32(typ + body) & 0xFFFFFFFF)


def make_png(pix_rows, w, ftypes, split_idat=3):
    raw = _ref_filter(pix_rows, w, ftypes)
    comp = zlib.compress(raw, 9)
    step = max(1, len(comp) // split_idat)
    parts = [comp[i:i + step] for i in range(0, len(comp), step)]
    png = PNG_SIG + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, len(pix_rows), 8, 0, 0, 0, 0))
    for part in parts:
        png += _chunk(b"IDAT", part)
    return png + _chunk(b"IEND", b"")


def selftest():
    if sys.byteorder != "little":
        die("little-endian host required for the array-cast unfilter fast paths")
    import random
    import zipfile
    rng = random.Random(940950)
    for w, h in ((1, 1), (2, 7), (37, 23), (300, 41)):
        rows_ = []
        for y in range(h):
            if y % 3 == 0:
                rows_.append([rng.choice(ALLOWED_CODES) for _ in range(w)])
            else:
                rows_.append([rng.randrange(256) for _ in range(w)])
        ftypes = [(y * 7 + w) % 5 for y in range(h)]
        for forced in (None, 0, 1, 2, 3, 4):
            ft = ftypes if forced is None else [forced] * h
            png = make_png(rows_, w, ft)
            dw, dh, pix, counts = decode_zone_png(png)
            want = bytes(v for r in rows_ for v in r)
            if (dw, dh) != (w, h) or pix != want:
                die("selftest unfilter mismatch w=%d h=%d filters=%s" % (w, h, forced))
            if sum(counts) != h:
                die("selftest filter count mismatch")
    # zip member path: local header length read from local header (with a local extra field).
    png = make_png([[0, 64, 127, 254] * 5] * 4, 20, [1, 2, 3, 4])
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zi = zipfile.ZipInfo("data_raw/zones/train/X_2000-01-01_TSX_6_1_001_zones.png")
        zi.compress_type = zipfile.ZIP_DEFLATED
        zi.extra = struct.pack("<HH", 0xCAFE, 4) + b"abcd"
        zf.writestr(zi, png)
    blob = bio.getvalue()
    name, hdr, off = parse_local_member(blob)
    member = blob[:off + hdr["compressed_size"]]
    row = dict(member_path=name, local_header_len=off, compressed_size=hdr["compressed_size"],
               uncompressed_size=len(png), crc32=zlib.crc32(png) & 0xFFFFFFFF)
    if inflate_member(member, row) != png:
        die("selftest zip member mismatch")
    if off != 30 + len(name) + 8:
        die("selftest local header length wrong")
    cd = parse_eocd_cd(blob, 0)
    e = cd["entries"][name]
    if e["local_header_offset"] != 0 or e["crc32"] != row["crc32"]:
        die("selftest central directory parse mismatch")
    print("selftest ok: PNG unfilter (types 0-4, multi-IDAT) and zip local/central parsing")


# ----------------------------------------------------------------------------- commands

def cmd_check_cd(args):
    tail = open(args.tail, "rb").read()
    if len(tail) != ZIP_SIZE - CD_OFFSET:
        die("tail length %d != %d" % (len(tail), ZIP_SIZE - CD_OFFSET))
    cd = parse_eocd_cd(tail, CD_OFFSET)
    if (cd["n_total"], cd["cd_size"], cd["cd_offset"]) != (CD_ENTRIES, CD_SIZE, CD_OFFSET):
        die("EOCD does not match pinned entries/size/offset")
    zones = {n for n in cd["entries"] if n.startswith("data_raw/zones/") and n.endswith("_zones.png")}
    rows = read_table(args.table)
    if zones != {r["member_path"] for r in rows}:
        die("zone members in central directory differ from the pinned table")
    for r in rows:
        e = cd["entries"][r["member_path"]]
        for k in ("crc32", "compressed_size", "uncompressed_size", "local_header_offset"):
            if e[k] != r[k]:
                die("%s: CD %s=%d != table %d" % (r["basename"], k, e[k], r[k]))
        if e["method"] != 8:
            die("%s: not deflate" % r["basename"])
    print("central directory ok: %d entries, %d zone maps match the pinned table, %d selected"
          % (cd["n_total"], len(rows), len(selected_rows(rows))))


def cmd_list(args):
    for r in selected_rows(read_table(args.table)):
        start = r["local_header_offset"]
        length = r["local_header_len"] + r["compressed_size"]
        print("%s\t%d\t%d\t%d" % (r["basename"], start, start + length - 1, length))


def check_member_file(row, path):
    buf = open(path, "rb").read()
    png = inflate_member(buf, row)
    w, h, _idat = png_gray8_ihdr_and_idat(png)
    if (w, h) != (row["width"], row["height"]):
        die("%s: IHDR %dx%d != pinned %dx%d" % (row["basename"], w, h, row["width"], row["height"]))
    return png


def cmd_check_member(args):
    rows = {r["basename"]: r for r in read_table(args.table)}
    if args.basename not in rows or rows[args.basename]["selected"] != 1:
        die("not a selected member: %s" % args.basename)
    check_member_file(rows[args.basename], args.file)


def cmd_build(args):
    rows = selected_rows(read_table(args.table))
    data_root = os.path.abspath(args.data_root)
    out_dir = os.path.join(args.samples_dir, SERIES_ID)
    if os.path.isdir(args.samples_dir):
        for root, _dirs, files in os.walk(args.samples_dir):
            for f in files:
                os.remove(os.path.join(root, f))
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    agg = hashlib.sha256()
    index_rows = []
    total_hist = {}
    total_bytes = 0
    for n, r in enumerate(rows, 1):
        member = os.path.join(args.download_dir, r["basename"] + ".zipmember")
        png = check_member_file(r, member)
        w, h, pix, counts = decode_zone_png(png)
        hist = histogram(pix)
        bad = sorted(set(hist) - set(ALLOWED_CODES))
        if bad:
            die("%s: values outside {0,64,127,254}: %s" % (r["basename"], bad))
        if len(hist) < 2:
            die("%s: constant label map" % r["basename"])
        stem = r["basename"][:-len(".png")]
        path = os.path.join(out_dir, stem + ".u8")
        with open(path, "wb") as fh:
            fh.write(pix)
        sha = hashlib.sha256(pix).hexdigest()
        agg.update(sha.encode() + b"\n")
        for k, v in hist.items():
            total_hist[k] = total_hist.get(k, 0) + v
        total_bytes += len(pix)
        dominant = max(hist.values()) / len(pix)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(path, data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(pix),
            "value_count": len(pix),
            "shape": [h, w],
            "axes": ["row", "column"],
            "source_member": r["member_path"],
            "split": r["split"],
            "glacier": r["glacier"],
            "acquisition_date": r["date"],
            "mission": r["mission"],
            "pixel_spacing_m": r["pixel_spacing_m"],
            "png_filter_type_counts": counts,
            "value_histogram": {str(k): v for k, v in sorted(hist.items())},
            "dominant_value_fraction": round(dominant, 6),
            "min": min(hist),
            "max": max(hist),
            "sha256": sha,
        })
        print("[%d/%d] %s %dx%d hist=%s" % (n, len(rows), stem, w, h,
                                            {k: v for k, v in sorted(hist.items())}), flush=True)
    with open(args.index, "w", encoding="utf-8") as fh:
        for ir in index_rows:
            fh.write(json.dumps(ir, sort_keys=True) + "\n")
    dom = [ir["dominant_value_fraction"] for ir in index_rows]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(index_rows),
        "total_size_bytes": total_bytes,
        "value_histogram": {str(k): v for k, v in sorted(total_hist.items())},
        "maps_with_dominant_value_ge_0p8": sum(1 for d in dom if d >= 0.8),
        "aggregate_sha256": agg.hexdigest(),
        "missions": sorted({ir["mission"] for ir in index_rows}),
        "glaciers": sorted({ir["glacier"] for ir in index_rows}),
    }
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps(stats, sort_keys=True))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-cd")
    p.add_argument("--tail", required=True)
    p.add_argument("--table", required=True)
    p = sub.add_parser("list")
    p.add_argument("--table", required=True)
    p = sub.add_parser("check-member")
    p.add_argument("--table", required=True)
    p.add_argument("--basename", required=True)
    p.add_argument("--file", required=True)
    p = sub.add_parser("build")
    for a in ("--table", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(a, required=True)
    args = ap.parse_args()
    {"selftest": lambda a: selftest(), "check-cd": cmd_check_cd, "list": cmd_list,
     "check-member": cmd_check_member, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
