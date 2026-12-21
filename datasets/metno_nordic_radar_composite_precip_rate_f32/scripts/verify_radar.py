#!/usr/bin/env python3
"""Independent verifier for metno_nordic_radar_composite_precip_rate_f32.

Re-parses every downloaded DAP2 .dods frame with its own code path (DDS text
parsed by regex, lengths read with struct, byte order checked by byte-lane
slicing rather than array.byteswap), compares it bit-for-bit with the stored
little-endian sample, recomputes the per-frame statistics from float32
values, and checks the sample index and the manifest totals.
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
import tomllib
from collections import Counter

DATASET_ID = "metno_nordic_radar_composite_precip_rate_f32"
SERIES_ID = "lwe_precipitation_rate_f32"
NY, NX = 2134, 1694
N = NY * NX
FILL = struct.unpack(">f", bytes.fromhex("7cf00000"))[0]  # 9.96921e36
REQUIRED_INDEX = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def parse_dods(path, rel_path):
    blob = open(path, "rb").read()
    k = blob.find(b"\nData:\n")
    if k < 0:
        fail("%s: no DAP2 Data marker" % path)
    dds = blob[:k].decode("ascii")
    m = re.fullmatch(
        r"Dataset \{\s*Grid \{\s*ARRAY:\s*Float32 lwe_precipitation_rate\[time = 1\]\[Yc = (\d+)\]\[Xc = (\d+)\];"
        r"\s*MAPS:\s*Int32 time\[time = 1\];\s*Float32 Yc\[Yc = (\d+)\];\s*Float32 Xc\[Xc = (\d+)\];"
        r"\s*\} lwe_precipitation_rate;\s*\} remotesensing/reflectivity-nordic/(\S+);\s*", dds)
    if not m:
        fail("%s: DDS does not describe a single lwe_precipitation_rate frame" % path)
    ny, nx, ny2, nx2, rel = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4)), m.group(5)
    if (ny, nx, ny2, nx2) != (NY, NX, NY, NX) or rel != rel_path:
        fail("%s: DDS dims/file %r" % (path, m.groups()))
    body = blob[k + 7:]
    pos = 0
    parts = []
    for count, width in ((N, 4), (1, 4), (NY, 4), (NX, 4)):
        c1, c2 = struct.unpack(">II", body[pos:pos + 8])
        if c1 != count or c2 != count:
            fail("%s: XDR counts %d/%d != %d" % (path, c1, c2, count))
        pos += 8
        parts.append(body[pos:pos + count * width])
        pos += count * width
    if pos != len(body):
        fail("%s: %d trailing bytes" % (path, len(body) - pos))
    data_be, time_be, yc_be, xc_be = parts
    epoch = struct.unpack(">i", time_be)[0]
    yc = struct.unpack(">%df" % NY, yc_be)
    xc = struct.unpack(">%df" % NX, xc_be)
    if yc[0] != 1125000.0 or any(yc[j] - yc[j + 1] != 1000.0 for j in range(NY - 1)):
        fail("%s: Yc is not the 1 km nordiclcc axis" % path)
    if xc[0] != -796000.0 or any(xc[i + 1] - xc[i] != 1000.0 for i in range(NX - 1)):
        fail("%s: Xc is not the 1 km nordiclcc axis" % path)
    return data_be, epoch


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file-list", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)

    with open(a.file_list, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    hdr = lines[0].split("\t")
    pins = [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:] if ln]
    sums = dict(ln.split("\t") for ln in open(os.path.join(dl, "sha256.tsv"), encoding="utf-8").read().splitlines())

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    recs = [json.loads(ln) for ln in open(idx_path, encoding="utf-8") if ln.strip()]
    if len(recs) != len(pins):
        fail("index has %d rows, file_list pins %d" % (len(recs), len(pins)))

    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir) if f.endswith(".bin"))
    if len(on_disk) != len(pins) or set(os.listdir(sample_dir)) != set(on_disk):
        fail("sample dir has %d .bin files (and/or stray files), expected %d" % (len(on_disk), len(pins)))

    series_values = set()
    seen_hash = set()
    total_bytes = 0
    total_values = 0
    for pin, rec in zip(pins, recs):
        date = pin["date"]
        for key in REQUIRED_INDEX:
            if key not in rec:
                fail("index row for %s lacks %s" % (date, key))
        if (rec["dataset_id"], rec["series_id"], rec["numeric_kind"], rec["bit_width"], rec["endianness"],
                rec["element_size_bytes"], rec["value_count"], rec["sample_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "float", 32, "little", 4, N, 4 * N):
            fail("index row typing/size wrong for %s: %r" % (date, rec))
        want_epoch = calendar.timegm((int(date[:4]), int(date[4:6]), 15, 12, 0, 0))
        if date[6:] != "15" or int(pin["epoch"]) != want_epoch or rec["time_epoch"] != want_epoch:
            fail("%s is not the pinned 15th-12:00-UTC frame" % date)
        if rec["source_rel_path"] != pin["rel_path"] or rec["time_index"] != int(pin["time_index"]):
            fail("index source mismatch for %s" % date)

        dods = os.path.join(dl, "dods", date + ".dods")
        h = hashlib.sha256(open(dods, "rb").read()).hexdigest()
        if sums.get(date) != h:
            fail("%s sha256 != download record" % dods)
        data_be, epoch = parse_dods(dods, pin["rel_path"])
        if epoch != want_epoch:
            fail("%s time map %d != %d" % (dods, epoch, want_epoch))

        spath = os.path.join(root, rec["sample_path"])
        smp = open(spath, "rb").read()
        if len(smp) != 4 * N:
            fail("%s size %d" % (spath, len(smp)))
        # bit-exact byte-order check by byte lanes: LE byte i == BE byte 3-i
        for lane in range(4):
            if smp[lane::4] != data_be[3 - lane::4]:
                fail("%s differs from the source frame (byte lane %d)" % (spath, lane))
        sh = hashlib.sha256(smp).hexdigest()
        if sh != rec["sha256"]:
            fail("%s sha256 != index" % spath)
        if sh in seen_hash:
            fail("duplicate sample %s" % spath)
        seen_hash.add(sh)

        vals = array.array("f")
        vals.frombytes(smp)
        if sys.byteorder != "little":
            vals.byteswap()
        hist = Counter(vals)
        fill = hist.pop(FILL, 0)
        if any(v != v for v in hist):
            fail("%s contains NaN" % spath)
        if any(v < 0 or v == float("inf") for v in hist):
            fail("%s contains negative/inf values" % spath)
        if max(smp[3::4]) >= 0x80:  # sign bit of any LE word: negative or -0.0
            fail("%s contains a sign-bit-set value (negative or -0.0)" % spath)
        zero = hist.get(0.0, 0)
        positive = N - fill - zero
        valid_keys = list(hist)
        mn, mx = min(valid_keys), max(valid_keys)
        top = max([fill] + list(hist.values()))
        distinct = len(hist) + (1 if fill else 0)
        if not (0.20 <= fill / N <= 0.79):
            fail("%s fill fraction %.4f" % (spath, fill / N))
        if top / N >= 0.80:
            fail("%s single value covers %.4f" % (spath, top / N))
        if positive < 1000 or len([v for v in hist if v > 0]) < 20:
            fail("%s degenerate (positive=%d)" % (spath, positive))
        if mx > 100000.0:
            fail("%s implausible max %.3f" % (spath, mx))
        got = (rec["fill_count"], rec["zero_count"], rec["positive_count"], rec["distinct_values"],
               rec["min_valid"], rec["max_valid"])
        if got != (fill, zero, positive, distinct, mn, mx):
            fail("%s index stats %r != recomputed %r" % (spath, got, (fill, zero, positive, distinct, mn, mx)))
        series_values.update(hist)
        total_bytes += len(smp)
        total_values += N
        print("ok %s fill=%.4f zero=%.4f positive=%.4f distinct=%d max=%.4g" % (
            date, fill / N, zero / N, positive / N, distinct, mx), flush=True)

    if len(series_values) < 150:
        fail("series has only %d distinct valid values" % len(series_values))

    man = tomllib.load(open(a.manifest, "rb"))
    if man["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id")
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series %s" % SERIES_ID)
    s = prim[0]
    if s["sample_count"] != len(recs) or s["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d" % (
            s["sample_count"], s["total_size_bytes"], len(recs), total_bytes))
    if (s["numeric_kind"], s["bit_width"], s["endianness"]) != ("float", 32, "little"):
        fail("manifest typing")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print("VERIFY OK: %d samples, %d values, %d bytes, %d distinct valid values in series" % (
        len(recs), total_values, total_bytes, len(series_values)))


if __name__ == "__main__":
    main()
