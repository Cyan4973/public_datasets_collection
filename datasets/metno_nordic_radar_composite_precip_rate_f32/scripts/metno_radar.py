#!/usr/bin/env python3
"""MET Norway Nordic radar composite: lwe_precipitation_rate frames via OPeNDAP.

Pure standard library. Subcommands:
  pin      (discover.sh) resolve file_list.tsv from catalogs, time axes, DAS
  url      print the pinned .dods / .das URL of one file_list row
  check    validate one downloaded .dods frame (and its .das) against the pin
  build    decode every pinned frame into a raw little-endian float32 sample

DAP2 binary layout of the response to
  <file>.dods?lwe_precipitation_rate[t:1:t][0:1:2133][0:1:1693]
(a Grid, so its three map vectors follow the array):
  DDS text, then b"\\nData:\\n", then XDR big-endian:
    u32 N, u32 N, N x f32         lwe_precipitation_rate (N = 3,614,996)
    u32 1, u32 1, 1 x i32         time map (epoch seconds)
    u32 2134, u32 2134, 2134 x f32  Yc map (m)
    u32 1694, u32 1694, 1694 x f32  Xc map (m)
The f32 words are byte-swapped to little-endian without any float
conversion, so every stored bit pattern equals the published one.
"""
import argparse
import array
import calendar
import hashlib
import json
import os
import re
import struct
import sys
import time

DATASET_ID = "metno_nordic_radar_composite_precip_rate_f32"
SERIES_ID = "lwe_precipitation_rate_f32"
PRODUCT = "yrwms-nordic.mos.pcappi-0-dbz.noclass-clfilter-novpr-clcorr-block.nordiclcc-1000"
DAP_BASE = "https://thredds.met.no/thredds/dodsC/remotesensing/reflectivity-nordic"
NY, NX = 2134, 1694
N = NY * NX  # 3,614,996
FILL_WORD = 0x7CF00000  # float32 9.96921e36, the variable's _FillValue
XC_SHA256 = "f909c00935ee58d527cfee789231e67dcc5d56bffd3986fcf86955e319c9a7b8"
YC_SHA256 = "634e7b0756e78930df80b7c4ce23c0cf5ef1a101527df3bf266f919c788060c8"
PAYLOAD_LEN = 8 + 4 * N + 8 + 4 + 8 + 4 * NY + 8 + 4 * NX  # 14,475,332 (+383 B DDS header = 14,475,715)
FILE_LIST_COLUMNS = [
    "date", "rel_path", "time_index", "epoch", "catalog_size_mb",
    "catalog_modified", "node_count", "missing_nodes",
]
# Frame-level sanity bounds (shared by download, build and verify).
FILL_FRAC_MIN, FILL_FRAC_MAX = 0.20, 0.79
SINGLE_VALUE_MAX_FRAC = 0.80
MIN_POSITIVE_CELLS = 1000
MIN_DISTINCT_POSITIVE = 20
MAX_RATE_MM_H = 100000.0  # sanity only: published clutter/hail artefacts exceed 2000 mm/h (2024-06-15: 2544.5)


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def name_for(date):
    return "%s.%s.nc" % (PRODUCT, date)


def rel_for(date):
    return "%s/%s/%s" % (date[:4], date[4:6], name_for(date))


def dods_url(row):
    t = int(row["time_index"])
    return "%s/%s.dods?lwe_precipitation_rate%%5B%d:1:%d%%5D%%5B0:1:%d%%5D%%5B0:1:%d%%5D" % (
        DAP_BASE, row["rel_path"], t, t, NY - 1, NX - 1)


def das_url(row):
    return "%s/%s.das" % (DAP_BASE, row["rel_path"])


def expected_dds(row):
    return (
        "Dataset {\n"
        "    Grid {\n"
        "     ARRAY:\n"
        "        Float32 lwe_precipitation_rate[time = 1][Yc = %d][Xc = %d];\n"
        "     MAPS:\n"
        "        Int32 time[time = 1];\n"
        "        Float32 Yc[Yc = %d];\n"
        "        Float32 Xc[Xc = %d];\n"
        "    } lwe_precipitation_rate;\n"
        "} remotesensing/reflectivity-nordic/%s;\n"
        "\n"
        "Data:\n" % (NY, NX, NY, NX, row["rel_path"])
    ).encode("ascii")


def read_file_list(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != FILE_LIST_COLUMNS:
            die("file_list.tsv header %r" % header)
        for line in fh:
            if not line.strip():
                continue
            vals = line.rstrip("\n").split("\t")
            if len(vals) != len(FILE_LIST_COLUMNS):
                die("bad file_list row %r" % line)
            row = dict(zip(FILE_LIST_COLUMNS, vals))
            if row["rel_path"] != rel_for(row["date"]):
                die("rel_path mismatch for %s" % row["date"])
            rows.append(row)
    return rows


def parse_das(text):
    m = re.search(r'mosaic_info \{\s*String nodes "([^"]*)";\s*String missing_nodes "([^"]*)";', text)
    if not m:
        die("DAS has no mosaic_info nodes/missing_nodes")
    nodes = [n for n in m.group(1).split(",") if n]
    missing = m.group(2)
    lw = re.search(r"lwe_precipitation_rate \{(.*?)\n    \}", text, re.S)
    if not lw:
        die("DAS has no lwe_precipitation_rate block")
    blk = lw.group(1)
    for needle in ('Float32 _FillValue 9.96921E36;', 'String units "mm/h";',
                   'String standard_name "lwe_precipitation_rate";',
                   'String grid_mapping "projection_lambert";'):
        if needle not in blk:
            die("DAS lwe_precipitation_rate lacks %r" % needle)
    if 'String proj4 "+proj=lcc +lat_0=63 +lon_0=15 +lat_1=63 +lat_2=63 +no_defs +R=6.371e+06";' not in text:
        die("DAS projection is not the nordiclcc Lambert grid")
    return nodes, missing


# ---------------------------------------------------------------- pin
def cmd_pin(args):
    rows = []
    for fn in sorted(os.listdir(args.catalogs)):
        if not fn.endswith(".xml"):
            continue
        ym = fn[:6]
        date = ym + "15"
        name = name_for(date)
        xml = open(os.path.join(args.catalogs, fn), encoding="utf-8").read()
        names = re.findall(r'<dataset name="([^"]+\.nc)"', xml)
        if any("laea" in n for n in names):
            die("catalog %s lists non-nordiclcc files" % fn)
        m = re.search(r'<dataset name="%s"[^>]*>\s*<dataSize units="([KMG])bytes">([0-9.]+)</dataSize>\s*'
                      r'<date type="modified">([^<]+)</date>' % re.escape(name), xml)
        if not m:
            print("skip %s: no file for the 15th" % ym, file=sys.stderr)
            continue
        scale = {"K": 1e-3, "M": 1.0, "G": 1e3}[m.group(1)]
        size_mb, modified = "%.1f" % (float(m.group(2)) * scale), m.group(3)
        ttxt = open(os.path.join(args.times, name + ".txt"), encoding="utf-8").read()
        tm = re.search(r"time\[(\d+)\]\n([0-9, ]+)", ttxt)
        if not tm:
            die("cannot parse time axis of %s" % name)
        epochs = [int(v) for v in tm.group(2).split(",")]
        if len(epochs) != int(tm.group(1)):
            die("time axis length mismatch for %s" % name)
        want = calendar.timegm((int(date[:4]), int(date[4:6]), 15, 12, 0, 0))
        if want not in epochs:
            die("%s has no 12:00 UTC frame" % name)
        tidx = epochs.index(want)
        nodes, missing = parse_das(open(os.path.join(args.das, name + ".das"), encoding="utf-8").read())
        rows.append([date, rel_for(date), str(tidx), str(want), size_mb, modified,
                     str(len(nodes)), missing or "-"])
        print("%s t=%d n_time=%d nodes=%d missing=%s" % (date, tidx, len(epochs), len(nodes), missing or "-"))
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(FILE_LIST_COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    print("pinned %d frames -> %s" % (len(rows), args.out))


def cmd_url(args):
    rows = {r["date"]: r for r in read_file_list(args.file_list)}
    row = rows.get(args.date) or die("date %s not pinned" % args.date)
    print(dods_url(row) if args.kind == "dods" else das_url(row))


# ---------------------------------------------------------------- decode
def decode_frame(path, row):
    """Return (words_le array('I'), stats dict); die on any deviation."""
    with open(path, "rb") as fh:
        blob = fh.read()
    head = expected_dds(row)
    if not blob.startswith(head):
        snippet = blob[:200].decode("latin-1", "replace")
        die("%s: unexpected DDS header (HTML/error body?): %r" % (path, snippet))
    p = memoryview(blob)[len(head):]
    if len(p) != PAYLOAD_LEN:
        die("%s: payload %d bytes != %d" % (path, len(p), PAYLOAD_LEN))
    off = 0

    def counts(expect):
        nonlocal off
        a, b = struct.unpack_from(">II", p, off)
        if a != expect or b != expect:
            die("%s: XDR length words %d,%d != %d" % (path, a, b, expect))
        off += 8

    counts(N)
    words = array.array("I")
    if words.itemsize != 4:
        die("array('I') itemsize != 4 on this platform")
    words.frombytes(p[off:off + 4 * N])
    off += 4 * N
    if sys.byteorder == "little":
        words.byteswap()  # XDR big-endian -> native little-endian, bits unchanged
    counts(1)
    (epoch,) = struct.unpack_from(">i", p, off)
    off += 4
    if epoch != int(row["epoch"]):
        die("%s: time map %d != pinned epoch %s" % (path, epoch, row["epoch"]))
    counts(NY)
    if hashlib.sha256(p[off:off + 4 * NY]).hexdigest() != YC_SHA256:
        die("%s: Yc map differs from the nordiclcc-1000 grid" % path)
    off += 4 * NY
    counts(NX)
    if hashlib.sha256(p[off:off + 4 * NX]).hexdigest() != XC_SHA256:
        die("%s: Xc map differs from the nordiclcc-1000 grid" % path)
    off += 4 * NX
    assert off == PAYLOAD_LEN
    return words, frame_stats(words, path)


def frame_stats(words, label):
    from collections import Counter
    hist = Counter(words)
    fill = hist.pop(FILL_WORD, 0)
    zero = hist.get(0, 0)
    for w in hist:
        if w & 0x80000000:
            die("%s: negative or -0.0 value word 0x%08x" % (label, w))
        if (w & 0x7F800000) == 0x7F800000:
            die("%s: NaN/Inf word 0x%08x" % (label, w))
    positive = N - fill - zero
    distinct_pos = len(hist) - (1 if zero else 0)
    max_word = max(hist) if hist else 0
    min_word = min(hist) if hist else 0
    max_v = struct.unpack("<f", struct.pack("<I", max_word))[0]
    min_v = struct.unpack("<f", struct.pack("<I", min_word))[0]
    top = max([fill] + list(hist.values()))
    st = {
        "fill_count": fill, "zero_count": zero, "positive_count": positive,
        "distinct_values": len(hist) + (1 if fill else 0),
        "distinct_positive_values": distinct_pos,
        "min_valid": min_v, "max_valid": max_v,
        "fill_fraction": fill / N, "top_value_fraction": top / N,
    }
    if not (FILL_FRAC_MIN <= st["fill_fraction"] <= FILL_FRAC_MAX):
        die("%s: fill fraction %.4f outside [%.2f, %.2f]" % (label, st["fill_fraction"], FILL_FRAC_MIN, FILL_FRAC_MAX))
    if st["top_value_fraction"] >= SINGLE_VALUE_MAX_FRAC:
        die("%s: one value covers %.4f of the frame" % (label, st["top_value_fraction"]))
    if positive < MIN_POSITIVE_CELLS or distinct_pos < MIN_DISTINCT_POSITIVE:
        die("%s: degenerate frame (positive=%d distinct_positive=%d)" % (label, positive, distinct_pos))
    if max_v > MAX_RATE_MM_H:
        die("%s: max rate %.3f mm/h implausible" % (label, max_v))
    return st


def check_das(path, row):
    nodes, missing = parse_das(open(path, encoding="utf-8").read())
    if str(len(nodes)) != row["node_count"] or (missing or "-") != row["missing_nodes"]:
        die("%s: mosaic_info nodes=%d missing=%r differ from pin (%s, %s)" % (
            path, len(nodes), missing, row["node_count"], row["missing_nodes"]))


def cmd_check(args):
    rows = {r["date"]: r for r in read_file_list(args.file_list)}
    row = rows.get(args.date) or die("date %s not pinned" % args.date)
    if args.das:
        check_das(args.das, row)
    _, st = decode_frame(args.dods, row)
    print("ok %s fill=%.4f zero=%d positive=%d distinct=%d max=%.4g" % (
        args.date, st["fill_fraction"], st["zero_count"], st["positive_count"],
        st["distinct_values"], st["max_valid"]))


# ---------------------------------------------------------------- build
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_build(args):
    rows = read_file_list(args.file_list)
    dl = args.downloads
    sums = {}
    with open(os.path.join(dl, "sha256.tsv"), encoding="utf-8") as fh:
        for line in fh:
            d, s = line.split()
            sums[d] = s
    out_dir = os.path.join(args.data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(args.data_root, "index", DATASET_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(idx_dir, exist_ok=True)
    for fn in os.listdir(out_dir):
        if fn.endswith(".bin") or fn.endswith(".tmp"):
            os.remove(os.path.join(out_dir, fn))
    index_rows = []
    total = 0
    t0 = time.time()
    for row in rows:
        d = row["date"]
        dods = os.path.join(dl, "dods", d + ".dods")
        das = os.path.join(dl, "das", d + ".das")
        if not os.path.exists(dods) or not os.path.exists(das):
            die("missing download for %s (run download.sh)" % d)
        if sums.get(d) != sha256_file(dods):
            die("sha256 mismatch for %s" % dods)
        check_das(das, row)
        words, st = decode_frame(dods, row)
        fn = "%s_%s_t%03d_1200utc.bin" % (d, "nordiclcc1000", int(row["time_index"]))
        dst = os.path.join(out_dir, fn)
        data = words.tobytes() if sys.byteorder == "little" else _swapped(words)
        with open(dst + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(dst + ".tmp", dst)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(dst, args.data_root),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": N,
            "shape": [NY, NX],
            "axes": ["Yc", "Xc"],
            "source_url": dods_url(row),
            "source_rel_path": row["rel_path"],
            "time_index": int(row["time_index"]),
            "time_epoch": int(row["epoch"]),
            "time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(int(row["epoch"]))),
            "mosaic_node_count": int(row["node_count"]),
            "mosaic_missing_nodes": row["missing_nodes"],
            "fill_value": "9.96921e36 (word 0x7cf00000)",
            "fill_count": st["fill_count"],
            "zero_count": st["zero_count"],
            "positive_count": st["positive_count"],
            "distinct_values": st["distinct_values"],
            "min_valid": st["min_valid"],
            "max_valid": st["max_valid"],
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        index_rows.append(rec)
        total += len(data)
        print("%s t=%s fill=%.4f zero=%d positive=%d distinct=%d max=%.4g (%.0fs)" % (
            d, row["time_index"], st["fill_fraction"], st["zero_count"], st["positive_count"],
            st["distinct_values"], st["max_valid"], time.time() - t0), flush=True)
    idx = os.path.join(idx_dir, "samples.jsonl")
    with open(idx + ".tmp", "w", encoding="utf-8") as fh:
        for rec in index_rows:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    os.replace(idx + ".tmp", idx)
    print("built %d samples, %d bytes, %d values -> %s" % (len(index_rows), total, total // 4, idx))


def _swapped(words):
    w = array.array("I", words)
    w.byteswap()
    return w.tobytes()


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pin")
    p.add_argument("--catalogs", required=True)
    p.add_argument("--times", required=True)
    p.add_argument("--das", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("url")
    p.add_argument("--file-list", required=True)
    p.add_argument("--date", required=True)
    p.add_argument("--kind", choices=["dods", "das"], required=True)
    p = sub.add_parser("check")
    p.add_argument("--file-list", required=True)
    p.add_argument("--date", required=True)
    p.add_argument("--dods", required=True)
    p.add_argument("--das")
    p = sub.add_parser("build")
    p.add_argument("--file-list", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"pin": cmd_pin, "url": cmd_url, "check": cmd_check, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
