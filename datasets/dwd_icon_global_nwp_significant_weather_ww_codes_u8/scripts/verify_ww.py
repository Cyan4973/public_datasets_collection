#!/usr/bin/env python3
"""Independent verification of dwd_icon_global_nwp_significant_weather_ww_codes_u8.

Re-derives every sample from the pinned GRIB2 files with a separate GRIB2
section walker and a second, independently written CCSDS/AEC decoder (byte
window bit reader, explicit CCSDS inverse mapping) that shares no code with
scripts/aec.py or scripts/icon_ww.py, and requires byte equality with the
built samples. Then checks the sample index, manifest totals, realized scope
(runs and forecast steps), code-table conformance and non-degeneracy.

Usage: verify_ww.py <data_root> <manifest.toml>
"""
import collections
import datetime
import hashlib
import json
import os
import struct
import sys
import tomllib
from multiprocessing import Pool

DATASET_ID = "dwd_icon_global_nwp_significant_weather_ww_codes_u8"
SERIES_ID = "ww_codes_u8"
N = 2949120
WW = {0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77,
      80, 81, 82, 85, 86, 95, 96, 99}
STEPS = {"00": list(range(12, 181, 12)), "12": list(range(12, 181, 12)),
         "06": list(range(12, 121, 12)), "18": list(range(12, 121, 12))}


def fail(msg):
    raise SystemExit("VERIFY FAILED: " + msg)


# ---------------------------------------------------------------- GRIB2 walk
def walk(data):
    assert data[:4] == b"GRIB" and data[7] == 2 and data[6] == 0, "indicator section"
    assert int.from_bytes(data[8:16], "big") == len(data), "total length"
    assert data[len(data) - 4:] == b"7777", "end section"
    secs = {}
    off = 16
    while data[off:off + 4] != b"7777":
        ln = int.from_bytes(data[off:off + 4], "big")
        num = data[off + 4]
        assert num not in secs, "duplicate section"
        secs[num] = data[off:off + ln]
        off += ln
    assert off == len(data) - 4, "sections end at trailer"
    return secs


def header_and_payload(data, run, step_h):
    s = walk(data)
    s1, s3, s4, s5, s6, s7 = s[1], s[3], s[4], s[5], s[6], s[7]
    assert int.from_bytes(s1[5:7], "big") == 78, "centre"
    assert "%04d-%02d-%02dT%02d:%02d" % (int.from_bytes(s1[12:14], "big"), s1[14], s1[15], s1[16], s1[17]) == run, "reference time"
    assert int.from_bytes(s3[12:14], "big") == 101 and int.from_bytes(s3[6:10], "big") == N, "grid 3.101"
    assert int.from_bytes(s3[15:18], "big") == 26 and s3[19:35].hex() == "a27b8de618c411e4820ab5b098c6a5c0", "grid uuid"
    assert int.from_bytes(s4[7:9], "big") == 0 and (s4[9], s4[10]) == (19, 25), "product 4.0 19/25"
    minutes = int.from_bytes(s4[18:22], "big") * (60 if s4[17] == 1 else 1)
    assert s4[17] in (0, 1) and minutes == step_h * 60, "forecast step"
    assert int.from_bytes(s5[5:9], "big") == N and int.from_bytes(s5[9:11], "big") == 42, "5.42"
    assert s5[11:15] == b"\x00\x00\x00\x00", "R = 0"
    e_raw = int.from_bytes(s5[15:17], "big")
    assert e_raw in (0x8009, 0x800A), "E"
    assert s5[17:19] == b"\x00\x00" and s5[19] == 16 and s5[20] == 0, "D, nbits"
    assert (s5[21], s5[22], int.from_bytes(s5[23:25], "big")) == (0x0E, 32, 128), "ccsds parameters"
    assert s6[5] == 255, "bitmap indicator"
    return e_raw & 0x7FFF, s7[5:]


# ---------------------------------------------------------- second AEC decoder
class Bits:
    __slots__ = ("d", "p", "nbits")

    def __init__(self, d):
        self.d = d
        self.p = 0
        self.nbits = len(d) * 8

    def get(self, n):
        p = self.p
        a = p >> 3
        b = (p + n + 7) >> 3
        v = int.from_bytes(self.d[a:b], "big")
        self.p = p + n
        return (v >> (b * 8 - p - n)) & ((1 << n) - 1)

    def fs(self):
        zeros = 0
        d = self.d
        while True:
            p = self.p
            a = p >> 3
            w = int.from_bytes(d[a:a + 8], "big")
            avail = (min(a + 8, len(d)) - a) * 8 - (p & 7)
            if avail <= 0:
                raise ValueError("FS runs past end of stream")
            w &= (1 << avail) - 1
            if w:
                z = avail - w.bit_length()
                self.p = p + z + 1
                return zeros + z
            zeros += avail
            self.p = p + avail


def aec_decode(payload):
    br = Bits(payload)
    J, RSI, NB = 32, 128, 16
    xmax = 65535
    out = bytearray()
    raw = []
    for _r in range(N // (J * RSI)):
        mapped = []
        refv = None
        blk = 0
        while blk < RSI:
            first = blk == 0
            oid = br.get(4)
            if oid == 15:
                block = [br.get(NB) for _ in range(J)]
                if first:
                    refv = block[0]
                    block[0] = 0
                mapped += block
                blk += 1
                continue
            if oid == 0:
                second_ext = br.get(1)
                if first:
                    refv = br.get(NB)
                if second_ext:
                    vals = [0] if first else []
                    while len(vals) < J:
                        m = br.fs()
                        beta = 0
                        while (beta + 1) * (beta + 2) // 2 <= m:
                            beta += 1
                        b2 = m - beta * (beta + 1) // 2
                        if len(vals) % 2 == 0:
                            vals.append(beta - b2)
                        vals.append(b2)
                    mapped += vals
                    blk += 1
                    continue
                f = br.fs()
                if f == 4:
                    count = min(RSI - blk, 64 - blk % 64)
                elif f < 4:
                    count = f + 1
                else:
                    count = f
                mapped += [0] * (count * J)
                blk += count
                if blk > RSI:
                    raise ValueError("zero run beyond RSI")
                continue
            k = oid - 1
            if first:
                refv = br.get(NB)
            cnt = J - 1 if first else J
            msb = [br.fs() for _ in range(cnt)]
            lsb = [br.get(k) if k else 0 for _ in range(cnt)]
            mapped += ([0] if first else []) + [(m << k) + l for m, l in zip(msb, lsb)]
            blk += 1
        if len(mapped) != J * RSI:
            raise ValueError("RSI length")
        prev = refv
        raw.append(prev)
        for delta_m in mapped[1:]:
            theta = min(prev, xmax - prev)
            if delta_m <= 2 * theta:
                delta = delta_m // 2 if delta_m % 2 == 0 else -(delta_m + 1) // 2
            elif theta == prev:
                delta = delta_m - theta
            else:
                delta = theta - delta_m
            prev = prev + delta
            raw.append(prev)
    tail = br.nbits - br.p
    if not 0 <= tail < 8 or (tail and br.get(tail) != 0):
        raise ValueError("stream does not end with < 8 zero padding bits")
    return raw


def rederive(task):
    path, run, step_h = task
    with open(path, "rb") as fh:
        data = fh.read()
    shift, payload = header_and_payload(data, run, step_h)
    raw = aec_decode(payload)
    if len(raw) != N:
        raise ValueError("count")
    unit = 1 << shift
    codes = bytearray(N)
    for i, x in enumerate(raw):
        q, r = divmod(x, unit)
        if r:
            raise ValueError("value %d at %d not an integer multiple of 2^%d" % (x, i, shift))
        codes[i] = q
    return bytes(codes), shift


def main():
    data_root, manifest_path = sys.argv[1], sys.argv[2]
    with open(manifest_path, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must have exactly one primary series %s" % SERIES_ID)
    ser = prim[0]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("uint", 8, "little"):
        fail("manifest numeric type")
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    with open(os.path.join(dl, "sources.tsv")) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        src = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    runs = sorted({r["run"] for r in src})
    if not 3 <= len(runs) <= 4:
        fail("%d runs in sources.tsv" % len(runs))
    times = [datetime.datetime.strptime(r, "%Y-%m-%dT%H:%M") for r in runs]
    for a, b in zip(times, times[1:]):
        # consecutive 6-hourly runs (one rolling window, no gaps)
        if b - a != datetime.timedelta(hours=6):
            fail("runs not consecutive: %s" % runs)
    for run in runs:
        got = sorted(int(r["step_h"]) for r in src if r["run"] == run)
        if got != STEPS[run[11:13]]:
            fail("run %s steps %s" % (run, got))
    tasks = []
    for r in src:
        p = os.path.join(dl, "grib", r["local_name"])
        with open(p, "rb") as fh:
            blob = fh.read()
        if len(blob) != int(r["size"]) or hashlib.sha256(blob).hexdigest() != r["sha256"]:
            fail("pinned size/sha256 mismatch: %s" % r["local_name"])
        tasks.append((p, r["run"], int(r["step_h"])))

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        idx = [json.loads(l) for l in fh if l.strip()]
    by_name = {}
    for row in idx:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                          ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                          ("sample_size_bytes", N), ("value_count", N)):
            if row.get(key) != want:
                fail("index field %s=%r in %s" % (key, row.get(key), row.get("sample_path")))
        by_name[(row["run_time_utc"], row["forecast_step_hours"])] = row
    if len(idx) != len(src) or len(by_name) != len(src):
        fail("index rows %d vs sources %d" % (len(idx), len(src)))
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    bins = sorted(n for n in os.listdir(out_dir) if n.endswith(".bin"))
    if len(bins) != len(src):
        fail("%d .bin files in output vs %d sources" % (len(bins), len(src)))

    workers = max(1, min(16, (os.cpu_count() or 2) - 1))
    total_hist = collections.Counter()
    digests = set()
    total_bytes = 0
    with Pool(workers) as pool:
        for (path, run, step_h), (codes, shift) in zip(tasks, pool.imap(rederive, tasks)):
            row = by_name.get((run, step_h))
            if row is None:
                fail("no index row for %s +%d h" % (run, step_h))
            sp = os.path.join(data_root, row["sample_path"])
            if row["sample_path"].startswith("/") or not os.path.isfile(sp):
                fail("bad sample_path %s" % row["sample_path"])
            with open(sp, "rb") as fh:
                stored = fh.read()
            if stored != codes:
                fail("sample %s differs from independent re-derivation" % row["sample_path"])
            hist = collections.Counter(codes)
            bad = set(hist) - WW
            if bad:
                fail("%s: codes outside WW set %s" % (row["sample_path"], sorted(bad)))
            top_code, top = hist.most_common(1)[0]
            share = top / N
            precip = sum(v for c, v in hist.items() if c >= 50) / N
            if len(hist) < 10 or share >= 0.80 or precip < 0.01:
                fail("%s degenerate: distinct=%d top=%d share=%.3f precip=%.4f" % (
                    row["sample_path"], len(hist), top_code, share, precip))
            if row.get("max_code") != top_code or abs(row.get("max_code_share", -1) - share) > 1e-6:
                fail("index stats mismatch for %s" % row["sample_path"])
            if row.get("min") != min(hist) or row.get("max") != max(hist):
                fail("index min/max mismatch for %s" % row["sample_path"])
            d = hashlib.sha256(codes).hexdigest()
            if d in digests or row.get("sample_sha256") != d:
                fail("duplicate or mis-hashed sample %s" % row["sample_path"])
            digests.add(d)
            total_hist.update(hist)
            total_bytes += len(stored)
            print("ok %s 2^-%d distinct=%d top=%d share=%.4f precip=%.4f" % (
                os.path.basename(sp), shift, len(hist), top_code, share, precip), flush=True)
    if len(total_hist) < 20:
        fail("only %d distinct codes in the whole collection" % len(total_hist))
    if ser["sample_count"] != len(src) or ser["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d vs realized %d/%d" % (
            ser["sample_count"], ser["total_size_bytes"], len(src), total_bytes))
    n = sum(total_hist.values())
    print("verified samples=%d runs=%d bytes=%d distinct_codes=%d" % (len(src), len(runs), total_bytes, len(total_hist)))
    print("collection code shares: " + " ".join("%d:%.4f" % (c, total_hist[c] / n) for c in sorted(total_hist)))


if __name__ == "__main__":
    try:
        main()
    except (AssertionError, ValueError) as exc:
        fail(str(exc))
