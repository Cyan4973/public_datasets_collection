#!/usr/bin/env python3
"""Independent verification for pangaea_caffe_glacier_calving_zone_labels_u8.

Does not import the build module. For every selected member it re-parses the zip
local header, re-inflates and CRC-checks the PNG, re-inflates the concatenated IDAT
stream, and then applies the PNG *forward* filter of each scanline's declared filter
type to the emitted uint8 sample, requiring a byte-exact match with the IDAT scanline
bytes. This checks the build's inverse-filter output through the opposite transform.
It also checks the value set {0,64,127,254}, non-constancy, index rows, sha256,
manifest sample_count/total_size_bytes, and that no stray sample files exist.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib
from array import array
from operator import sub

ALLOWED = b"\x00\x40\x7f\xfe"
REQUIRED_INDEX = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def low(vals):
    a = array("h", vals)
    return memoryview(a).cast("B")[::2].tobytes()


def forward_filter(ft, cur, prior):
    w = len(cur)
    if ft == 0:
        return bytes(cur)
    if ft == 1:
        return low(map(sub, cur, b"\x00" + cur[:-1]))
    if ft == 2:
        return low(map(sub, cur, prior))
    out = bytearray(w)
    for i in range(w):
        a = cur[i - 1] if i else 0
        b = prior[i]
        if ft == 3:
            pred = (a + b) // 2
        elif ft == 4:
            c = prior[i - 1] if i else 0
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            pred = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
        else:
            fail("invalid filter type %d" % ft)
        out[i] = (cur[i] - pred) % 256
    return bytes(out)


def selftest():
    # Forward filter on a tiny known example (Sub/Up/Avg/Paeth) checked by hand.
    prior = bytes([10, 20, 30])
    cur = bytes([12, 0, 255])
    assert forward_filter(1, cur, prior) == bytes([12, 244, 255])
    assert forward_filter(2, cur, prior) == bytes([2, 236, 225])
    assert forward_filter(3, cur, prior) == bytes([7, 240, 240])
    # Paeth: i0 a=0,b=10,c=0 -> p=10 -> pred b=10 -> 2; i1 a=12,b=20,c=10 -> p=22 pa=10 pb=2 pc=12 -> b=20 -> 236;
    # i2 a=0,b=30,c=20 -> p=10 pa=10 pb=20 pc=10 -> a=0 -> 255
    assert forward_filter(4, cur, prior) == bytes([2, 236, 255])
    if sys.byteorder != "little":
        fail("little-endian host required")


def read_members(path):
    with open(path, encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        rows = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh]
    return [r for r in rows if r["selected"] == "1"]


def main():
    ap = argparse.ArgumentParser()
    for a in ("--manifest", "--table", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        ap.add_argument(a, required=True)
    args = ap.parse_args()
    selftest()
    manifest = tomllib.load(open(args.manifest, "rb"))
    dataset_id = manifest["dataset_id"]
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1:
        fail("expected exactly one primary series")
    ser = series[0]
    sel = read_members(args.table)
    if len(sel) != ser["sample_count"]:
        fail("table selects %d maps, manifest sample_count %d" % (len(sel), ser["sample_count"]))

    index = [json.loads(l) for l in open(args.index, encoding="utf-8") if l.strip()]
    if len(index) != len(sel):
        fail("index has %d rows, expected %d" % (len(index), len(sel)))
    data_root = os.path.abspath(args.data_root)
    seen_paths = set()
    total = 0
    dominant_ge_08 = 0
    agg = hashlib.sha256()
    for n, (r, ir) in enumerate(zip(sel, index), 1):
        missing = REQUIRED_INDEX - set(ir)
        if missing:
            fail("index row missing %s" % sorted(missing))
        if (ir["dataset_id"], ir["series_id"], ir["numeric_kind"], ir["bit_width"], ir["endianness"],
                ir["element_size_bytes"]) != (dataset_id, ser["id"], "uint", 8, "little", 1):
            fail("bad typed fields in index row %d" % n)
        if ir["source_member"] != r["member_path"]:
            fail("index order/source mismatch at %s" % r["basename"])
        # --- zip local member
        buf = open(os.path.join(args.download_dir, r["basename"] + ".zipmember"), "rb").read()
        sig, _v, flags, method, _t, _d, crc, cs, us, nl, el = struct.unpack("<IHHHHHIIIHH", buf[:30])
        if sig != 0x04034B50 or method != 8 or buf[30:30 + nl].decode() != r["member_path"]:
            fail("%s: bad local header" % r["basename"])
        data_off = 30 + nl + el
        if len(buf) - data_off != int(r["compressed_size"]):
            fail("%s: compressed length mismatch" % r["basename"])
        png = zlib.decompress(buf[data_off:], -15)
        if len(png) != int(r["uncompressed_size"]) or (zlib.crc32(png) & 0xFFFFFFFF) != int(r["crc32"]):
            fail("%s: inflated size/CRC mismatch" % r["basename"])
        # --- PNG chunks
        if png[:8] != b"\x89PNG\r\n\x1a\n":
            fail("%s: PNG signature" % r["basename"])
        p, idat, ihdr = 8, [], None
        while p < len(png):
            ln = int.from_bytes(png[p:p + 4], "big")
            typ = png[p + 4:p + 8]
            body = png[p + 8:p + 8 + ln]
            if typ == b"IHDR":
                ihdr = body
            elif typ == b"IDAT":
                idat.append(body)
            p += 12 + ln
            if typ == b"IEND":
                break
        w, h = int.from_bytes(ihdr[0:4], "big"), int.from_bytes(ihdr[4:8], "big")
        if ihdr[8:13] != b"\x08\x00\x00\x00\x00":
            fail("%s: PNG not 8-bit gray non-interlaced" % r["basename"])
        if (w, h) != (int(r["width"]), int(r["height"])) or ir["shape"] != [h, w]:
            fail("%s: dimension mismatch" % r["basename"])
        raw = zlib.decompress(b"".join(idat))
        if len(raw) != (w + 1) * h:
            fail("%s: IDAT size" % r["basename"])
        # --- sample
        spath = os.path.join(data_root, ir["sample_path"])
        sample = open(spath, "rb").read()
        if len(sample) != w * h or ir["sample_size_bytes"] != w * h or ir["value_count"] != w * h:
            fail("%s: sample size mismatch" % r["basename"])
        seen_paths.add(os.path.abspath(spath))
        prior = bytes(w)
        for y in range(h):
            cur = sample[y * w:(y + 1) * w]
            ft = raw[y * (w + 1)]
            if forward_filter(ft, cur, prior) != raw[y * (w + 1) + 1:(y + 1) * (w + 1)]:
                fail("%s: row %d does not re-filter to the source IDAT scanline" % (r["basename"], y))
            prior = cur
        if sample.translate(None, ALLOWED):
            fail("%s: values outside {0,64,127,254}" % r["basename"])
        hist = {v: sample.count(bytes([v])) for v in ALLOWED}
        hist = {v: c for v, c in hist.items() if c}
        if len(hist) < 2:
            fail("%s: constant map" % r["basename"])
        if {str(k): v for k, v in sorted(hist.items())} != ir["value_histogram"]:
            fail("%s: histogram mismatch with index" % r["basename"])
        if min(hist) != ir["min"] or max(hist) != ir["max"]:
            fail("%s: min/max mismatch" % r["basename"])
        sha = hashlib.sha256(sample).hexdigest()
        if sha != ir["sha256"]:
            fail("%s: sha256 mismatch" % r["basename"])
        agg.update(sha.encode() + b"\n")
        if max(hist.values()) >= 0.8 * len(sample):
            dominant_ge_08 += 1
        total += len(sample)
        print("[%d/%d] ok %s %dx%d" % (n, len(sel), r["basename"], w, h), flush=True)

    on_disk = set()
    for root, _d, files in os.walk(args.samples_dir):
        for f in files:
            on_disk.add(os.path.abspath(os.path.join(root, f)))
    if on_disk != seen_paths:
        fail("stray or missing sample files: %d on disk vs %d indexed" % (len(on_disk), len(seen_paths)))
    if total != ser["total_size_bytes"]:
        fail("total bytes %d != manifest total_size_bytes %d" % (total, ser["total_size_bytes"]))
    stats = json.load(open(args.stats))
    if stats["aggregate_sha256"] != agg.hexdigest() or stats["total_size_bytes"] != total:
        fail("ingest_stats aggregate mismatch")
    values = sorted(index, key=lambda x: x["value_count"])
    median = values[len(values) // 2]["value_count"]
    if total < 100_000 or median < 1000:
        fail("below floor")
    print("verify ok: %d maps, %d bytes, median %d values, maps with a value >=80%%: %d"
          % (len(index), total, median, dominant_ge_08))


if __name__ == "__main__":
    main()
