#!/usr/bin/env python3
"""Independent verifier for ccrs_modis_canada_snow_grain_size_1km_um_i16.

Re-decodes IFD 0 of every downloaded GeoTIFF with its own TIFF walker, its own
ZSTD frame loop (compression.zstd.ZstdDecompressor) and an unsigned mod-2^16
predictor undo (build uses a signed fast path), byte-compares with each sample,
checks the result against the exact GDAL statistics embedded in each file, and
re-applies the content policy, index fields and manifest totals.

  verify_samples.py selftest
  verify_samples.py RECIPE_DIR DOWNLOAD_DIR DATA_ROOT
"""
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from array import array
from collections import Counter
from itertools import accumulate

from compression import zstd

DATASET_ID = "ccrs_modis_canada_snow_grain_size_1km_um_i16"
SERIES_ID = "snow_grain_size_um_i16"
W, H, T = 5700, 4800, 512
MAX_ZERO_SHARE = 0.80
VALID_MAX = 2600
MIN_DISTINCT = 500
MIN_GT255_SHARE_OF_VALID = 0.30
MIN_VERTICAL_EQUAL = 0.15


def ifd0_tags(buf):
    if buf[:4] != b"II*\x00":
        raise SystemExit("FATAL: not classic LE TIFF")
    (off,) = struct.unpack_from("<I", buf, 4)
    (n,) = struct.unpack_from("<H", buf, off)
    tags = {}
    for i in range(n):
        tag, ty, cnt, val = struct.unpack_from("<HHII", buf, off + 2 + 12 * i)
        tags[tag] = (ty, cnt, val, off + 2 + 12 * i + 8)
    return tags


def tag_ints(buf, tags, tag):
    ty, cnt, val, pos = tags[tag]
    fmt = {3: "H", 4: "I"}[ty]
    size = struct.calcsize(fmt) * cnt
    start = pos if size <= 4 else val
    return list(struct.unpack_from("<%d%s" % (cnt, fmt), buf, start))


def tag_bytes(buf, tags, tag):
    ty, cnt, val, pos = tags[tag]
    return bytes(buf[pos:pos + cnt]) if cnt <= 4 else bytes(buf[val:val + cnt])


def decode(buf):
    tags = ifd0_tags(buf)
    for tag, want in ((256, W), (257, H), (258, 16), (259, 50000), (277, 1), (317, 2),
                      (322, T), (323, T), (339, 2)):
        if tag_ints(buf, tags, tag)[0] != want:
            raise SystemExit("FATAL: IFD0 tag %d != %d" % (tag, want))
    offs = tag_ints(buf, tags, 324)
    cnts = tag_ints(buf, tags, 325)
    across, down = -(-W // T), -(-H // T)
    if len(offs) != across * down:
        raise SystemExit("FATAL: tile count")
    out = bytearray(2 * W * H)
    for k, (o, c) in enumerate(zip(offs, cnts)):
        dec = zstd.ZstdDecompressor()
        raw = dec.decompress(bytes(buf[o:o + c]))
        if not dec.eof or len(raw) != 2 * T * T:
            raise SystemExit("FATAL: tile %d inflated badly" % k)
        u = array("H")
        u.frombytes(raw)
        ty, tx = divmod(k, across)
        rows = min(T, H - ty * T)
        cols = min(T, W - tx * T)
        for r in range(rows):
            acc = accumulate(u[r * T:r * T + cols])  # padding columns come after, never needed
            row = array("H", [v & 0xFFFF for v in acc]).tobytes()
            dst = 2 * ((ty * T + r) * W + tx * T)
            out[dst:dst + 2 * cols] = row
    return bytes(out), tag_bytes(buf, tags, 42112)


def check_grid(data, meta, name):
    g = array("h")
    g.frombytes(data)
    hist = Counter(g)
    n = len(g)
    zeros = hist.get(0, 0)
    if any(v < 0 for v in hist):
        raise SystemExit("FATAL: %s negative values present" % name)
    if max(hist) > VALID_MAX:
        raise SystemExit("FATAL: %s max %d > %d" % (name, max(hist), VALID_MAX))
    zero_share = zeros / n
    if zero_share >= MAX_ZERO_SHARE:
        raise SystemExit("FATAL: %s zero share %.4f >= %.2f should have been dropped" % (name, zero_share, MAX_ZERO_SHARE))
    if max(hist.values()) / n >= MAX_ZERO_SHARE:
        raise SystemExit("FATAL: %s single value dominates" % name)
    valid = n - zeros
    gt255 = sum(c for v, c in hist.items() if v > 255)
    if len(hist) < MIN_DISTINCT or gt255 / valid < MIN_GT255_SHARE_OF_VALID:
        raise SystemExit("FATAL: %s degenerate (distinct=%d gt255_share=%.3f)" % (name, len(hist), gt255 / valid))
    # spatial structure: vertical neighbours on every 7th row
    eq = tot = 0
    for y in range(0, H - 1, 7):
        a = g[y * W:(y + 1) * W]
        b = g[(y + 1) * W:(y + 2) * W]
        eq += sum(1 for p, q in zip(a, b) if p == q)
        tot += W
    if eq / tot < MIN_VERTICAL_EQUAL:
        raise SystemExit("FATAL: %s lacks raster structure (vertical equality %.3f)" % (name, eq / tot))
    m = meta.decode("utf-8", "replace")
    if "MODIS_Snow_GrainSize_1000m" not in m or 'STATISTICS_APPROXIMATE" sample="0">NO<' not in m:
        raise SystemExit("FATAL: %s GDAL metadata missing band name or exact statistics" % name)
    gs = {k: float(re.search(r'STATISTICS_%s" sample="0">([^<]+)<' % k, m).group(1))
          for k in ("MINIMUM", "MAXIMUM", "MEAN", "STDDEV")}
    mean = sum(v * c for v, c in hist.items()) / n
    sd = (sum(c * (v - mean) ** 2 for v, c in hist.items()) / n) ** 0.5
    if gs["MINIMUM"] != min(hist) or gs["MAXIMUM"] != max(hist) \
            or abs(gs["MEAN"] - mean) > 1e-6 * max(1, mean) or abs(gs["STDDEV"] - sd) > 1e-6 * max(1, sd):
        raise SystemExit("FATAL: %s disagrees with embedded GDAL statistics %r (mean %.9f sd %.9f)" % (name, gs, mean, sd))
    return {"zero_share": zero_share, "min": min(hist), "max": max(hist), "distinct": len(hist),
            "vertical_equal": eq / tot, "mean": mean}


def selftest():
    # unsigned predictor undo on a wrap-around row
    vals = [0, 32767, -32768, -1, 1, 2480, 0, -32768, 32767]
    u = [vals[0] & 0xFFFF] + [((b - a) & 0xFFFF) for a, b in zip(vals, vals[1:])]
    got = array("h", array("H", [v & 0xFFFF for v in accumulate(u)]).tobytes()).tolist()
    if got != vals:
        raise SystemExit("verify selftest FAILED")
    print("verify selftest ok")


def main(argv):
    if argv[1:] == ["selftest"]:
        selftest()
        return
    recipe_dir, download_dir, data_root = argv[1:4]
    man = tomllib.loads(open(os.path.join(recipe_dir, "manifest.toml"), encoding="utf-8").read())
    series = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    plan = []
    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        plan = [dict(zip(hdr, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]
    stats = json.load(open(os.path.join(data_root, "filtered", DATASET_ID, "build_stats.json"), encoding="utf-8"))
    dropped = set(stats["dropped"])
    index = [json.loads(ln) for ln in open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8")]
    by_key = {r["source_key"]: r for r in index}
    if set(by_key) | dropped != {p["key"] for p in plan} or set(by_key) & dropped:
        raise SystemExit("FATAL: index + dropped set does not equal the pinned plan")
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in index):
        raise SystemExit("FATAL: sample directory content differs from index")
    total = 0
    for p in plan:
        name = os.path.basename(p["key"])
        buf = open(os.path.join(download_dir, "tif", name), "rb").read()
        if len(buf) != int(p["size_bytes"]):
            raise SystemExit("FATAL: %s size changed" % name)
        data, meta = decode(buf)
        g = array("h")
        g.frombytes(data)
        zero_share = g.count(0) / len(g)
        if p["key"] in dropped:
            if zero_share < MAX_ZERO_SHARE:
                raise SystemExit("FATAL: %s dropped but zero share %.4f < %.2f" % (name, zero_share, MAX_ZERO_SHARE))
            print("dropped-ok %s zero_share=%.4f" % (name, zero_share))
            continue
        r = by_key[p["key"]]
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * W * H,
                "value_count": W * H, "sample_shape": [H, W], "source_etag": p["etag"],
                "composite_start_date": p["composite_date"]}
        for k, v in want.items():
            if r.get(k) != v:
                raise SystemExit("FATAL: index %s field %s = %r, expected %r" % (name, k, r.get(k), v))
        sample = open(os.path.join(data_root, r["sample_path"]), "rb").read()
        if sample != data:
            raise SystemExit("FATAL: %s sample bytes differ from independent decode" % r["sample_path"])
        if hashlib.sha256(sample).hexdigest() != r["sha256"]:
            raise SystemExit("FATAL: %s sha256 mismatch" % r["sample_path"])
        st = check_grid(data, meta, name)
        if (st["min"], st["max"], st["distinct"]) != (r["min"], r["max"], r["distinct_values"]) \
                or abs(st["zero_share"] - r["zero_share"]) > 1e-6:
            raise SystemExit("FATAL: %s index stats differ" % name)
        total += len(sample)
        print("ok %s zero_share=%.4f min=%d max=%d distinct=%d vertical_equal=%.3f mean=%.3f"
              % (r["sample_path"], st["zero_share"], st["min"], st["max"], st["distinct"],
                 st["vertical_equal"], st["mean"]))
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        raise SystemExit("FATAL: manifest sample_count/total_size_bytes (%d/%d) != realized (%d/%d)"
                         % (series["sample_count"], series["total_size_bytes"], len(index), total))
    if total > 1_000_000_000:
        raise SystemExit("FATAL: primary output exceeds 1 GB")
    print("verify ok samples=%d dropped=%d total_bytes=%d" % (len(index), len(dropped), total))


if __name__ == "__main__":
    main(sys.argv)
