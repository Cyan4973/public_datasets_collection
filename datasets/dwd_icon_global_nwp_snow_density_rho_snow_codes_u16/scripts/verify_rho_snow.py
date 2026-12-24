#!/usr/bin/env python3
"""Independent verification of dwd_icon_global_nwp_snow_density_rho_snow_codes_u16.

Re-derives every sample from the pinned GRIB2 files with a GRIB2 section walker written
separately from scripts/icon_rho_snow.py and with the second CCSDS/AEC decoder of the
accepted WW recipe (verify_ww.aec_decode: byte-window bit reader, explicit CCSDS inverse
mapping; it shares no code with aec.py, which build.sh uses), and requires byte equality
with the built samples. Then checks the sample index, the single code lattice
(R = 0.0 bit pattern 0x00000000, E = -7, D = 0, 16 bits, no bitmap, category 1 /
number 61), the realized scope (3-4 consecutive 6-hourly runs, complete 12-hourly step
lists), non-degeneracy under the same zero policy as build (code 0 = no snow must be the
modal code, snow support >= 5%, >= 1000 distinct codes), uniqueness and manifest totals.

Usage: verify_rho_snow.py <data_root> <manifest.toml>
"""
import array
import collections
import datetime
import hashlib
import json
import os
import sys
import tomllib
from multiprocessing import Pool

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "datasets", "dwd_icon_global_nwp_significant_weather_ww_codes_u8", "scripts"))
from verify_ww import aec_decode  # noqa: E402  (second, independent AEC decoder)

DATASET_ID = "dwd_icon_global_nwp_snow_density_rho_snow_codes_u16"
SERIES = "rho_snow_codes_u16"
N = 2949120
SAMPLE_BYTES = 2 * N


def steps_for(run):
    last = 180 if run[11:13] in ("00", "12") else 120
    return list(range(0, last + 1, 12))


def fail(msg):
    raise SystemExit("VERIFY FAILED: " + msg)


def walk(data):
    """Separate GRIB2 walker: dict of sections keyed by number, asserts one message per file."""
    assert data[0:4] == b"GRIB" and data[6] == 0 and data[7] == 2, "indicator section"
    assert int.from_bytes(data[8:16], "big") == len(data), "message length = file size"
    assert data[-4:] == b"7777", "end section"
    out = {}
    off = 16
    while off < len(data) - 4:
        ln = int.from_bytes(data[off:off + 4], "big")
        num = data[off + 4]
        assert ln >= 5 and num not in out, "section %d" % num
        out[num] = data[off:off + ln]
        off += ln
    assert off == len(data) - 4, "sections end at trailer"
    assert sorted(out) in ([1, 2, 3, 4, 5, 6, 7], [1, 3, 4, 5, 6, 7]), "section set"
    return out


def header(data, run, step_h):
    s = walk(data)
    s1, s3, s4, s5, s6 = s[1], s[3], s[4], s[5], s[6]
    assert int.from_bytes(s1[5:7], "big") == 78, "centre"
    y = int.from_bytes(s1[12:14], "big")
    assert "%04d-%02d-%02dT%02d:%02d" % (y, s1[14], s1[15], s1[16], s1[17]) == run, "reference time"
    assert int.from_bytes(s3[12:14], "big") == 101 and int.from_bytes(s3[6:10], "big") == N, "grid 3.101"
    assert int.from_bytes(s3[15:18], "big") == 26 and s3[19:35].hex() == "a27b8de618c411e4820ab5b098c6a5c0", "grid uuid"
    assert int.from_bytes(s4[7:9], "big") == 0 and (s4[9], s4[10]) == (1, 61), "product 4.0 parameter 1/61"
    assert s4[11] == 2 and s4[22] == 1 and s4[28] == 255, "process / surfaces"
    mult = {0: 1, 1: 60}[s4[17]]
    assert int.from_bytes(s4[18:22], "big") * mult == step_h * 60, "forecast step"
    assert int.from_bytes(s5[5:9], "big") == N and int.from_bytes(s5[9:11], "big") == 42, "template 5.42"
    assert s5[11:15] == b"\x00\x00\x00\x00", "R must be +0.0"
    assert s5[15:17] == b"\x80\x07", "E must be -7"
    assert s5[17:19] in (b"\x00\x00", b"\x80\x00") and s5[19] == 16 and s5[20] == 0, "D = 0, 16 bits"
    assert (s5[21], s5[22], int.from_bytes(s5[23:25], "big")) == (0x0E, 32, 128), "ccsds parameters"
    assert len(s6) == 6 and s6[5] == 255, "no bitmap"
    return s[7][5:]


def rederive(task):
    path, run, step_h = task
    with open(path, "rb") as fh:
        data = fh.read()
    payload = header(data, run, step_h)
    raw = aec_decode(payload)
    if len(raw) != N or min(raw) < 0 or max(raw) > 65535:
        raise ValueError("decoded value count/range")
    a = array.array("H", raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def read_tsv(path):
    with open(path) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]


def main():
    data_root, manifest_path = sys.argv[1], sys.argv[2]
    with open(manifest_path, "rb") as fh:
        man = tomllib.load(fh)
    prim = {s["id"]: s for s in man["series"] if s.get("role") == "primary"}
    if sorted(prim) != [SERIES]:
        fail("manifest primary series %s != [%s]" % (sorted(prim), SERIES))
    ser = prim[SERIES]
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("uint", 16, "little"):
        fail("manifest numeric type")
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    src = read_tsv(os.path.join(dl, "sources.tsv"))
    if any(r["param"] != "RHO_SNOW" for r in src):
        fail("non-RHO_SNOW row in sources.tsv")
    runs = sorted({r["run"] for r in src})
    if not 3 <= len(runs) <= 4:
        fail("%d runs in sources.tsv" % len(runs))
    t = [datetime.datetime.strptime(r, "%Y-%m-%dT%H:%M") for r in runs]
    if any(b - a != datetime.timedelta(hours=6) for a, b in zip(t, t[1:])):
        fail("runs not consecutive 6-hourly: %s" % runs)
    for run in runs:
        got = sorted(int(r["step_h"]) for r in src if r["run"] == run)
        if got != steps_for(run):
            fail("run %s steps %s" % (run, got))
    tasks = []
    for r in src:
        p = os.path.join(dl, "grib", r["local_name"])
        if not r["url"].startswith("https://opendata.dwd.de/weather/nwp/v1/m/icon/p/RHO_SNOW/r/"):
            fail("unexpected source url %s" % r["url"])
        with open(p, "rb") as fh:
            blob = fh.read()
        if len(blob) != int(r["size"]) or hashlib.sha256(blob).hexdigest() != r["sha256"]:
            fail("pinned size/sha256 mismatch: %s" % r["local_name"])
        tasks.append((p, r["run"], int(r["step_h"])))

    with open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")) as fh:
        idx = [json.loads(l) for l in fh if l.strip()]
    by_key = {}
    for row in idx:
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES), ("numeric_kind", "uint"),
                          ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2),
                          ("sample_size_bytes", SAMPLE_BYTES), ("value_count", N), ("role", "primary"),
                          ("grib_parameter", "RHO_SNOW"), ("grib_reference_value_hex", "00000000"),
                          ("grib_reference_value_R", 0.0), ("grib_binary_scale_factor", -7),
                          ("grib_decimal_scale_factor", 0)):
            if row.get(key) != want:
                fail("index field %s=%r in %s" % (key, row.get(key), row.get("sample_path")))
        by_key[(row["run_time_utc"], row["forecast_step_hours"])] = row
    if len(idx) != len(src) or len(by_key) != len(src):
        fail("index rows %d vs sources %d" % (len(idx), len(src)))
    d = os.path.join(data_root, "samples", DATASET_ID, SERIES)
    nb = len([n for n in os.listdir(d) if n.endswith(".bin")])
    if nb != len(src) or len(os.listdir(d)) != nb:
        fail("%d .bin files (%d entries) vs %d sources" % (nb, len(os.listdir(d)), len(src)))

    workers = max(1, min(16, (os.cpu_count() or 2) - 1))
    n_ok = 0
    total_bytes = 0
    series_hist = collections.Counter()
    digests = set()
    with Pool(workers) as pool:
        for (path, run, step_h), codes in zip(tasks, pool.imap(rederive, tasks)):
            row = by_key.get((run, step_h))
            if row is None:
                fail("no index row for %s +%d h" % (run, step_h))
            sp = os.path.join(data_root, row["sample_path"])
            if row["sample_path"].startswith("/") or not row["sample_path"].startswith(
                    "samples/%s/%s/" % (DATASET_ID, SERIES)) or not os.path.isfile(sp):
                fail("bad sample_path %s" % row["sample_path"])
            if row.get("source_sha256") != next(r["sha256"] for r in src if r["run"] == run and int(r["step_h"]) == step_h):
                fail("index source_sha256 mismatch for %s" % row["sample_path"])
            with open(sp, "rb") as fh:
                stored = fh.read()
            if stored != codes:
                fail("sample %s differs from independent re-derivation" % row["sample_path"])
            vals = array.array("H")
            vals.frombytes(stored)
            if sys.byteorder != "little":
                vals.byteswap()
            hist = collections.Counter(vals)
            top_code, top_n = hist.most_common(1)[0]
            zero = hist.get(0, 0) / N
            if len(hist) < 1000 or top_code != 0 or zero >= 0.95:
                fail("%s degenerate: distinct=%d top=%d zero=%.4f" % (row["sample_path"], len(hist), top_code, zero))
            if row.get("top_code") != top_code or abs(row.get("top_code_share", -1) - top_n / N) > 1e-6 or \
                    abs(row.get("zero_code_share", -1) - zero) > 1e-6 or row.get("distinct_codes") != len(hist):
                fail("index stats mismatch for %s" % row["sample_path"])
            nz_min = min(c for c in hist if c)
            if row.get("min") != min(hist) or row.get("max") != max(hist) or row.get("min_nonzero") != nz_min:
                fail("index min/max mismatch for %s" % row["sample_path"])
            dg = hashlib.sha256(stored).hexdigest()
            if dg in digests or row.get("sample_sha256") != dg:
                fail("duplicate or mis-hashed sample %s" % row["sample_path"])
            digests.add(dg)
            n_ok += 1
            total_bytes += len(stored)
            series_hist.update(hist)
            print("ok %s distinct=%d zero=%.4f min_nz=%d (%.2f kg/m3) max=%d (%.2f kg/m3)" % (
                os.path.basename(sp), len(hist), zero, nz_min, nz_min / 128.0, max(hist), max(hist) / 128.0),
                flush=True)
    if ser["sample_count"] != n_ok or ser["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d vs realized %d/%d" % (
            ser["sample_count"], ser["total_size_bytes"], n_ok, total_bytes))
    tot = sum(series_hist.values())
    top = series_hist.most_common(4)
    print("verified series=%s runs=%s samples=%d bytes=%d distinct=%d top4=%s" % (
        SERIES, ",".join(runs), n_ok, total_bytes, len(series_hist),
        " ".join("%d:%.4f" % (c, k / tot) for c, k in top)))


if __name__ == "__main__":
    try:
        main()
    except (AssertionError, ValueError, KeyError) as exc:
        fail("%s: %s" % (type(exc).__name__, exc))
