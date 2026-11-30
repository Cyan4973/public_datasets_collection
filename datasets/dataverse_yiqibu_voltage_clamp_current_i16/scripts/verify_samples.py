#!/usr/bin/env python3
"""Independent verifier for dataverse_yiqibu_voltage_clamp_current_i16.

Re-derives every sample from the local ABF files with its own header decoding
(it does not import abf1.py), and checks the index and manifest against it.
"""
import argparse
import array
import csv
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "dataverse_yiqibu_voltage_clamp_current_i16"
SERIES_ID = "voltage_clamp_im_i16"
MIN_DISTINCT = 50          # a real 10 kHz current trace has hundreds of codes
MAX_SATURATED_FRACTION = 0.001
MAX_MODE_FRACTION = 0.5
RAIL = 32766               # |code| >= 32766 counts as rail; observed clip value is -32766
ANCHOR = b"\x5a"           # partial-overlap anchor byte (even offsets only)
KEY_BYTES = 64             # 32 int16 values per overlap key


def overlap_keys(data):
    """8-byte digests of the 64-byte windows starting at even offsets whose
    byte is 0x5a; windows of 32 identical int16 values are skipped."""
    keys = set()
    n = len(data)
    i = data.find(ANCHOR)
    while i != -1 and i + KEY_BYTES <= n:
        if i % 2 == 0:
            w = data[i:i + KEY_BYTES]
            if w != w[:2] * (KEY_BYTES // 2):
                keys.add(hashlib.blake2b(w, digest_size=8).digest())
        i = data.find(ANCHOR, i + 1)
    return keys


def first_differences(raw):
    v = array.array("h")
    v.frombytes(raw)
    if sys.byteorder != "little":
        v.byteswap()
    d = array.array("h", [((b - a + 32768) & 0xFFFF) - 32768 for a, b in zip(v, v[1:])])
    if sys.byteorder != "little":
        d.byteswap()
    return d.tobytes()


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def decode_header(path):
    with open(path, "rb") as fh:
        b = fh.read(6144)
    if len(b) != 6144 or b[:4] != b"ABF ":
        fail("%s: not an ABF1 file" % path)
    ver = struct.unpack_from("<f", b, 4)[0]
    opmode, = struct.unpack_from("<h", b, 8)
    acq, = struct.unpack_from("<i", b, 10)
    ptr, = struct.unpack_from("<i", b, 40)
    fmt, = struct.unpack_from("<h", b, 100)
    nch, = struct.unpack_from("<h", b, 120)
    dt = struct.unpack_from("<f", b, 122)[0]
    adc_range = struct.unpack_from("<f", b, 244)[0]
    res, = struct.unpack_from("<i", b, 252)
    phys, = struct.unpack_from("<h", b, 410)
    name = b[442 + 10 * phys:452 + 10 * phys].decode("latin-1").strip(" \x00")
    units = b[602 + 8 * phys:610 + 8 * phys].decode("latin-1").strip(" \x00")
    pgain = struct.unpack_from("<f", b, 730 + 4 * phys)[0]
    iscale = struct.unpack_from("<f", b, 922 + 4 * phys)[0]
    sgain = struct.unpack_from("<f", b, 1050 + 4 * phys)[0]
    tel, = struct.unpack_from("<h", b, 4512 + 2 * phys)
    tgain = struct.unpack_from("<f", b, 4576 + 4 * phys)[0] if tel else 1.0
    if not (abs(ver - 1.83) < 1e-4 or abs(ver - 1.84) < 1e-4):
        fail("%s: ABF version %r" % (path, ver))
    if (opmode, fmt, nch) != (3, 0, 1) or abs(dt - 100.0) > 1e-3:
        fail("%s: opmode/format/channels/interval %r" % (path, (opmode, fmt, nch, dt)))
    if not name.startswith("Im_prim") or units != "pA":
        fail("%s: channel %r units %r" % (path, name, units))
    scale = adc_range / res / (iscale * sgain * pgain * tgain)
    return acq, ptr * 512, "%.6g" % scale


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()

    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly the one series %s" % SERIES_ID)
    series = series[0]
    if (series["numeric_kind"], series["bit_width"], series["endianness"], series["role"]) != (
            "int", 16, "little", "primary"):
        fail("manifest series typing")

    with open(os.path.join(a.recipe_dir, "sources.tsv"), newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    by_name = {r["filename"]: r for r in sources}
    if len(by_name) != len(sources):
        fail("duplicate source filenames")

    index_path = os.path.join(a.data_root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(index_path) if line.strip()]
    if len(rows) != len(sources):
        fail("index has %d rows, sources.tsv %d" % (len(rows), len(sources)))
    sample_dir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir) if f.endswith(".bin"))
    if len(on_disk) != len(rows):
        fail("sample directory holds %d .bin files, index %d" % (len(on_disk), len(rows)))

    seen_hash = {}
    key_owner = {"raw": {}, "delta": {}}
    seen_src = set()
    total_bytes = total_values = 0
    counts = []
    for row in rows:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "int"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if row.get(k) != v:
                fail("index row %s: %s=%r" % (row.get("sample_path"), k, row.get(k)))
        src = row["source_file"]
        if src not in by_name or src in seen_src:
            fail("index row source %r unknown or repeated" % src)
        seen_src.add(src)
        r = by_name[src]
        abf_path = os.path.join(a.data_root, "downloads", DATASET_ID, "abf", src)
        size = os.path.getsize(abf_path)
        if str(size) != r["size_bytes"]:
            fail("%s: size %d != pinned %s" % (src, size, r["size_bytes"]))
        acq, off, scale = decode_header(abf_path)
        if scale != "0.0305176" or scale != row["pa_per_code"]:
            fail("%s: pA/code %s" % (src, scale))
        if off + 2 * acq > size:
            fail("%s: data section exceeds file" % src)
        with open(abf_path, "rb") as fh:
            fh.seek(off)
            expect = fh.read(2 * acq)
        sp = os.path.join(a.data_root, row["sample_path"])
        if row["sample_path"] != os.path.join("samples", DATASET_ID, SERIES_ID, src[:-4] + ".bin"):
            fail("%s: unexpected sample path %s" % (src, row["sample_path"]))
        with open(sp, "rb") as fh:
            got = fh.read()
        if got != expect:
            fail("%s: sample bytes differ from the ABF data section" % src)
        if row["value_count"] != acq or row["sample_size_bytes"] != 2 * acq:
            fail("%s: index counts disagree with header" % src)
        digest = hashlib.sha256(got).hexdigest()
        if digest != row["sha256"]:
            fail("%s: sha256 mismatch" % src)
        if digest in seen_hash:
            fail("%s: duplicate of %s" % (src, seen_hash[digest]))
        seen_hash[digest] = src
        vals = struct.unpack("<%dh" % acq, got)
        hist = {}
        for v in vals:
            hist[v] = hist.get(v, 0) + 1
        vmin, vmax = min(hist), max(hist)
        if (vmin, vmax, len(hist)) != (row["min"], row["max"], row["distinct_values"]):
            fail("%s: min/max/distinct disagree with index" % src)
        if len(hist) < MIN_DISTINCT:
            fail("%s: degenerate (%d distinct codes)" % (src, len(hist)))
        if max(hist.values()) > MAX_MODE_FRACTION * acq:
            fail("%s: one code covers more than half the trace" % src)
        sat = sum(c for v, c in hist.items() if v >= RAIL or v <= -RAIL)
        if sat != row["saturated_values"] or sat > MAX_SATURATED_FRACTION * acq:
            fail("%s: saturated codes %d" % (src, sat))
        for domain, data in (("raw", got), ("delta", first_differences(got))):
            owners = key_owner[domain]
            for k in overlap_keys(data):
                other = owners.setdefault(k, src)
                if other != src:
                    fail("%s: %s-domain 64-byte window also occurs in %s (partial overlap)"
                         % (src, domain, other))
        total_bytes += len(got)
        total_values += acq
        counts.append(acq)

    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %r/%r != realized %d/%d" % (
            series["sample_count"], series["total_size_bytes"], len(rows), total_bytes))
    counts.sort()
    median = counts[len(counts) // 2]
    if median < 1000 or total_values < 10000:
        fail("below floor")
    if total_bytes > 1_000_000_000:
        fail("over 1 GB cap")
    print("verify ok samples=%d values=%d bytes=%d median_values=%d overlap_keys raw=%d delta=%d" % (
        len(rows), total_values, total_bytes, median, len(key_owner["raw"]), len(key_owner["delta"])))


if __name__ == "__main__":
    main()
