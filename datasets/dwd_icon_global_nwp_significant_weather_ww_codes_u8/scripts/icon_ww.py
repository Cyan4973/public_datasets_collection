#!/usr/bin/env python3
"""DWD ICON global WW (significant weather) GRIB2 helper: plan, check, build, selftest.

Pure standard library. Network I/O is done by download.sh with curl; this
script only parses local files.

Subcommands
  selftest                          AEC round-trip self-test + synthetic GRIB2 message test
  plan <listings_dir> <plan.tsv>    choose runs/steps from saved nginx listings
  check <file> <run> <step_h>       full semantic check of one downloaded GRIB2 file (JSON out)
  build <data_root> <dataset_id>    decode every pinned file listed in sources.tsv
"""
import collections
import hashlib
import json
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aec  # noqa: E402

DATASET_ID = "dwd_icon_global_nwp_significant_weather_ww_codes_u8"
SERIES_ID = "ww_codes_u8"
BASE = "https://opendata.dwd.de/weather/nwp/v1/m/icon/p/WW/r/"
NPOINTS = 2949120
GRID_UUID = "a27b8de618c411e4820ab5b098c6a5c0"  # ICON R03B07 global grid, numberOfGridUsed 26
NUMBER_OF_GRID_USED = 26
# DWD subset of WMO code table 4677 used by the ICON WW diagnostic
WW_CODES = frozenset([0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 71, 73, 75, 77,
                      80, 81, 82, 85, 86, 95, 96, 99])
ALLOWED_E = (-9, -10)  # binary scale factor chosen by DWD's packer (all probed steps >= 1 h use -9)
MAX_RUNS = 4
MIN_RUNS = 3
STEP_EVERY_H = 12
FIRST_STEP_H = 12      # step 0 (analysis) excluded: no precipitation states, different packing
LAST_STEP_H = {"00": 180, "12": 180, "06": 120, "18": 120}
MAX_SINGLE_CODE_SHARE = 0.80


def target_steps(run_hour):
    return list(range(FIRST_STEP_H, LAST_STEP_H[run_hour] + 1, STEP_EVERY_H))


def step_name(h):
    return "PT%03dH00M.grib2" % h


def run_tag(run):
    # "2026-12-22T06:00" -> "2026122206"
    return run[0:4] + run[5:7] + run[8:10] + run[11:13]


# --------------------------------------------------------------------------
# GRIB2
# --------------------------------------------------------------------------

class GribError(ValueError):
    pass


def _sm16(b):
    v = struct.unpack(">H", b)[0]
    return -(v & 0x7FFF) if v & 0x8000 else v


def parse_message(data, run=None, step_h=None):
    """Walk one GRIB2 message, assert the pinned ICON-global WW layout, return info + payload."""
    if len(data) < 16 or data[:4] != b"GRIB":
        raise GribError("not a GRIB message")
    if data[7] != 2:
        raise GribError("edition %d != 2" % data[7])
    if data[6] != 0:
        raise GribError("discipline %d != 0" % data[6])
    total = struct.unpack(">Q", data[8:16])[0]
    if total != len(data):
        raise GribError("message length %d != file size %d (exactly one message per file)" % (total, len(data)))
    if data[-4:] != b"7777":
        raise GribError("missing 7777 trailer")
    p = 16
    secs = {}
    order = []
    while p < total - 4:
        if p + 5 > total - 4:
            raise GribError("truncated section header")
        L, n = struct.unpack(">IB", data[p:p + 5])
        if L < 5 or p + L > total - 4:
            raise GribError("bad section %d length %d" % (n, L))
        if n in secs:
            raise GribError("section %d repeated (multi-field message not allowed)" % n)
        secs[n] = data[p:p + L]
        order.append(n)
        p += L
    if p != total - 4:
        raise GribError("sections do not end at the 7777 trailer")
    if [x for x in order if x != 2] != [1, 3, 4, 5, 6, 7]:
        raise GribError("unexpected section order %s" % order)
    s1, s3, s4, s5, s6, s7 = (secs[i] for i in (1, 3, 4, 5, 6, 7))
    info = {}
    centre = struct.unpack(">H", s1[5:7])[0]
    if centre != 78:
        raise GribError("originating centre %d != 78 (DWD)" % centre)
    year = struct.unpack(">H", s1[12:14])[0]
    reft = "%04d-%02d-%02dT%02d:%02d" % (year, s1[14], s1[15], s1[16], s1[17])
    if s1[18] != 0:
        raise GribError("reference time seconds != 0")
    if s1[11] != 1:
        raise GribError("significance of reference time %d != 1 (start of forecast)" % s1[11])
    info["master_table_version"] = s1[9]
    info["reference_time"] = reft
    if run is not None and reft != run:
        raise GribError("reference time %s != run directory %s" % (reft, run))
    # Section 3: template 3.101 (general unstructured grid), 2,949,120 points
    if s3[5] != 0:
        raise GribError("source of grid definition %d != 0" % s3[5])
    npts = struct.unpack(">I", s3[6:10])[0]
    tmpl3 = struct.unpack(">H", s3[12:14])[0]
    if tmpl3 != 101 or npts != NPOINTS or len(s3) != 35:
        raise GribError("grid template %d npts %d (want 3.101, %d)" % (tmpl3, npts, NPOINTS))
    ngrid = int.from_bytes(s3[15:18], "big")
    uuid = s3[19:35].hex()
    if ngrid != NUMBER_OF_GRID_USED or uuid != GRID_UUID:
        raise GribError("grid number %d uuid %s (want %d %s)" % (ngrid, uuid, NUMBER_OF_GRID_USED, GRID_UUID))
    # Section 4: product template 4.0, category 19 parameter 25 (weather, WMO 4677 ww)
    nv = struct.unpack(">H", s4[5:7])[0]
    tmpl4 = struct.unpack(">H", s4[7:9])[0]
    if nv != 0 or tmpl4 != 0 or len(s4) != 34:
        raise GribError("product template %d nv %d (want 4.0)" % (tmpl4, nv))
    if s4[9] != 19 or s4[10] != 25:
        raise GribError("parameter %d/%d != 19/25 (weather)" % (s4[9], s4[10]))
    if s4[11] != 2:
        raise GribError("type of generating process %d != 2 (forecast)" % s4[11])
    unit = s4[17]
    ftime = struct.unpack(">I", s4[18:22])[0]
    if unit == 0:
        fmin = ftime
    elif unit == 1:
        fmin = ftime * 60
    else:
        raise GribError("forecast time unit %d" % unit)
    info["forecast_minutes"] = fmin
    if step_h is not None and fmin != step_h * 60:
        raise GribError("forecast time %d min != step %d h" % (fmin, step_h))
    if s4[22] != 1:
        raise GribError("first fixed surface %d != 1 (ground)" % s4[22])
    # Section 5: template 5.42 (CCSDS)
    nvals = struct.unpack(">I", s5[5:9])[0]
    tmpl5 = struct.unpack(">H", s5[9:11])[0]
    if tmpl5 != 42 or nvals != NPOINTS or len(s5) != 25:
        raise GribError("data template %d nvals %d (want 5.42, %d)" % (tmpl5, nvals, NPOINTS))
    R = struct.unpack(">f", s5[11:15])[0]
    E = _sm16(s5[15:17])
    D = _sm16(s5[17:19])
    nbits = s5[19]
    origtype = s5[20]
    flags, bsize, rsi = s5[21], s5[22], struct.unpack(">H", s5[23:25])[0]
    if R != 0.0 or D != 0 or nbits != 16 or origtype != 0:
        raise GribError("R=%r D=%d nbits=%d type=%d (want 0.0, 0, 16, 0)" % (R, D, nbits, origtype))
    if E not in ALLOWED_E:
        raise GribError("binary scale factor %d not in %s" % (E, ALLOWED_E))
    if flags != 0x0E or bsize != 32 or rsi != 128:
        raise GribError("ccsds flags 0x%02x block %d rsi %d (want 0x0e, 32, 128)" % (flags, bsize, rsi))
    info["E"] = E
    # Section 6: no bitmap
    if len(s6) != 6 or s6[5] != 255:
        raise GribError("bitmap indicator %d != 255" % s6[5])
    info["payload_bytes"] = len(s7) - 5
    return info, s7[5:]


def decode_codes(data, run=None, step_h=None):
    """Decode one file into bytes of WW codes (uint8) in native ICON cell order."""
    info, payload = parse_message(data, run, step_h)
    xs = aec.decode(payload, NPOINTS, 16, 32, 128)
    shift = -info["E"]
    mask = (1 << shift) - 1
    for x in xs:
        if x & mask:
            raise GribError("stored value %d not a multiple of 2^%d (not an integer code)" % (x, shift))
    codes = bytes([x >> shift for x in xs])
    hist = collections.Counter(codes)
    bad = sorted(set(hist) - WW_CODES)
    if bad:
        raise GribError("codes outside the DWD WW set: %s" % bad)
    if len(codes) != NPOINTS:
        raise GribError("decoded %d values" % len(codes))
    return info, codes, hist


# --------------------------------------------------------------------------
# Planning from saved directory listings
# --------------------------------------------------------------------------

RUN_RE = re.compile(r'href="(\d{4}-\d\d-\d\dT\d\d)%3A00/"')
STEP_RE = re.compile(r'href="(PT\d{3}H00M\.grib2)">[^<]*</a>\s+\S+\s+\S+\s+(\d+)')


def cmd_plan(listing_dir, out_path):
    with open(os.path.join(listing_dir, "runs.html"), encoding="utf-8", errors="replace") as fh:
        runs = sorted(set(m + ":00" for m in RUN_RE.findall(fh.read())))
    complete, incomplete = [], []
    for run in runs:
        hh = run[11:13]
        if hh not in LAST_STEP_H:
            continue
        lp = os.path.join(listing_dir, "run_%s.html" % run_tag(run))
        listed = {}
        if os.path.exists(lp):
            with open(lp, encoding="utf-8", errors="replace") as fh:
                listed = {name: int(size) for name, size in STEP_RE.findall(fh.read())}
        steps = target_steps(hh)
        if all(step_name(h) in listed for h in steps):
            complete.append((run, [(h, listed[step_name(h)]) for h in steps]))
        else:
            incomplete.append(run)
    chosen = complete[-MAX_RUNS:]
    newest_complete = chosen[-1][0] if chosen else ""
    pending = [r for r in incomplete if r > newest_complete]
    with open(out_path + ".tmp", "w") as fh:
        fh.write("run\tstep_h\turl\tlisted_size\tlocal_name\n")
        for run, steps in chosen:
            for h, size in steps:
                url = BASE + run.replace(":", "%3A") + "/s/" + step_name(h)
                fh.write("%s\t%d\t%s\t%d\t%s_PT%03d.grib2\n" % (run, h, url, size, run_tag(run), h))
    os.replace(out_path + ".tmp", out_path)
    print("runs_listed=%d complete=%d chosen=%d pending_newer=%d files=%d" % (
        len(runs), len(complete), len(chosen), len(pending), sum(len(s) for _, s in chosen)))
    print("chosen_runs=" + ",".join(r for r, _ in chosen))
    print("pending_runs=" + ",".join(pending))


# --------------------------------------------------------------------------
# check / build
# --------------------------------------------------------------------------

def field_stats(hist):
    n = sum(hist.values())
    top_code, top_n = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "distinct_codes": len(hist),
        "max_code": top_code,
        "max_code_share": round(top_n / n, 6),
        "code_counts": {str(k): hist[k] for k in sorted(hist)},
    }


def cmd_check(path, run, step_h):
    with open(path, "rb") as fh:
        data = fh.read()
    info, codes, hist = decode_codes(data, run, int(step_h))
    out = dict(info)
    out.update(field_stats(hist))
    out["size"] = len(data)
    out["sha256"] = hashlib.sha256(data).hexdigest()
    print(json.dumps(out, sort_keys=True))


def read_sources(dl):
    rows = []
    with open(os.path.join(dl, "sources.tsv")) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def cmd_build(data_root, dataset_id):
    dl = os.path.join(data_root, "downloads", dataset_id)
    out_dir = os.path.join(data_root, "samples", dataset_id, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", dataset_id)
    filt_dir = os.path.join(data_root, "filtered", dataset_id)
    rows = read_sources(dl)
    runs = sorted(set(r["run"] for r in rows))
    if not (MIN_RUNS <= len(runs) <= MAX_RUNS):
        raise SystemExit("sources.tsv has %d runs (want %d..%d)" % (len(runs), MIN_RUNS, MAX_RUNS))
    for run in runs:
        got = sorted(int(r["step_h"]) for r in rows if r["run"] == run)
        if got != target_steps(run[11:13]):
            raise SystemExit("run %s has steps %s (want %s)" % (run, got, target_steps(run[11:13])))
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    if os.path.isdir(out_dir):
        for name in os.listdir(out_dir):
            if name.endswith(".bin"):
                os.remove(os.path.join(out_dir, name))
    os.makedirs(out_dir, exist_ok=True)
    index_rows = []
    total = collections.Counter()
    stats_lines = ["sample\trun\tstep_h\tE\tdistinct_codes\tmax_code\tmax_code_share\tcode_counts"]
    seen = {}
    rows.sort(key=lambda r: (r["run"], int(r["step_h"])))
    for i, r in enumerate(rows):
        path = os.path.join(dl, "grib", r["local_name"])
        with open(path, "rb") as fh:
            data = fh.read()
        if len(data) != int(r["size"]) or hashlib.sha256(data).hexdigest() != r["sha256"]:
            raise SystemExit("pinned size/sha256 mismatch for %s" % r["local_name"])
        step_h = int(r["step_h"])
        info, codes, hist = decode_codes(data, r["run"], step_h)
        st = field_stats(hist)
        if st["max_code_share"] >= MAX_SINGLE_CODE_SHARE:
            raise SystemExit("%s: code %d covers %.1f%% of cells" % (r["local_name"], st["max_code"], 100 * st["max_code_share"]))
        digest = hashlib.sha256(codes).hexdigest()
        if digest in seen:
            raise SystemExit("duplicate field %s == %s" % (r["local_name"], seen[digest]))
        seen[digest] = r["local_name"]
        name = "%s_PT%03d.bin" % (run_tag(r["run"]), step_h)
        with open(os.path.join(out_dir, name + ".tmp"), "wb") as fh:
            fh.write(codes)
        os.replace(os.path.join(out_dir, name + ".tmp"), os.path.join(out_dir, name))
        total.update(hist)
        index_rows.append({
            "dataset_id": dataset_id,
            "series_id": SERIES_ID,
            "sample_path": "samples/%s/%s/%s" % (dataset_id, SERIES_ID, name),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(codes),
            "value_count": len(codes),
            "role": "primary",
            "run_time_utc": r["run"],
            "forecast_step_hours": step_h,
            "grib_binary_scale_factor": info["E"],
            "source_url": r["url"],
            "source_sha256": r["sha256"],
            "sample_sha256": digest,
            "distinct_codes": st["distinct_codes"],
            "max_code": st["max_code"],
            "max_code_share": st["max_code_share"],
            "min": min(hist),
            "max": max(hist),
        })
        stats_lines.append("%s\t%s\t%d\t%d\t%d\t%d\t%.6f\t%s" % (
            name, r["run"], step_h, info["E"], st["distinct_codes"], st["max_code"], st["max_code_share"],
            json.dumps(st["code_counts"], separators=(",", ":"))))
        print("[%d/%d] %s E=%d distinct=%d top=%d share=%.4f" % (
            i + 1, len(rows), name, info["E"], st["distinct_codes"], st["max_code"], st["max_code_share"]), flush=True)
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "field_stats.tsv"), "w") as fh:
        fh.write("\n".join(stats_lines) + "\n")
    n = sum(total.values())
    print("samples=%d runs=%d values=%d bytes=%d" % (len(index_rows), len(runs), n, n))
    print("collection code shares: " + " ".join("%d:%.4f" % (k, total[k] / n) for k in sorted(total)))


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def _synthetic_message(codes, E=-9, run="2026-12-22T12:00", step_h=24):
    """Build a GRIB2 message with the pinned layout around an AEC payload (test only)."""
    xs = [c << -E for c in codes]
    payload = aec.encode(xs, 16, 32, 128, seed=3)
    y, mo, d, h = int(run[0:4]), int(run[5:7]), int(run[8:10]), int(run[11:13])
    s1 = struct.pack(">IBHHBBBHBBBBBBB", 21, 1, 78, 255, 19, 1, 1, y, mo, d, h, 0, 0, 0, 1)
    s2 = struct.pack(">IB", 7, 2) + b"\x00\x00"
    s3 = struct.pack(">IBBIBBH", 35, 3, 0, NPOINTS, 0, 0, 101) + bytes([6]) + \
        NUMBER_OF_GRID_USED.to_bytes(3, "big") + bytes([1]) + bytes.fromhex(GRID_UUID)
    s4 = struct.pack(">IBHH", 34, 4, 0, 0) + bytes([19, 25, 2, 0, 1, 0, 0, 0, 0]) + \
        struct.pack(">I", step_h * 60) + bytes([1, 0, 0, 0, 0, 0, 255, 255, 255, 255, 255, 255])
    s5 = struct.pack(">IBIH", 25, 5, NPOINTS, 42) + struct.pack(">f", 0.0) + \
        struct.pack(">H", 0x8000 | -E) + struct.pack(">H", 0) + bytes([16, 0, 0x0E, 32]) + struct.pack(">H", 128)
    s6 = struct.pack(">IBB", 6, 6, 255)
    s7 = struct.pack(">IB", 5 + len(payload), 7) + payload
    body = s1 + s2 + s3 + s4 + s5 + s6 + s7 + b"7777"
    return b"GRIB\x00\x00\x00\x02" + struct.pack(">Q", 16 + len(body)) + body


def cmd_selftest():
    import random
    seen = aec.selftest()
    rng = random.Random(7)
    codes = sorted(WW_CODES)
    # a field-sized synthetic code raster with runs (long, so the test stays fast)
    v = []
    while len(v) < NPOINTS:
        v.extend([rng.choice(codes)] * rng.choice([1, 5, 40, 900, 20000]))
    v = v[:NPOINTS]
    for E in (-9, -10):
        vv = [c if c < 64 or E == -9 else 3 for c in v]
        msg = _synthetic_message(vv, E=E)
        info, out, hist = decode_codes(msg, "2026-12-22T12:00", 24)
        if out != bytes(vv) or info["E"] != E:
            raise AssertionError("synthetic GRIB2 round trip failed (E=%d)" % E)
    # rejections
    msg = bytearray(_synthetic_message(v))
    bad_cases = {
        "parameter": (lambda m: m.__setitem__(16 + 21 + 7 + 35 + 10, 26)),
        "trailer": (lambda m: m.__setitem__(len(m) - 1, ord("8"))),
        "uuid": (lambda m: m.__setitem__(16 + 21 + 7 + 20, m[16 + 21 + 7 + 20] ^ 1)),
    }
    for name, fn in bad_cases.items():
        m = bytearray(msg)
        fn(m)
        try:
            decode_codes(bytes(m), "2026-12-22T12:00", 24)
        except (GribError, aec.AecError):
            continue
        raise AssertionError("corrupted %s not rejected" % name)
    for wrong in (("2026-12-22T06:00", 24), ("2026-12-22T12:00", 36)):
        try:
            decode_codes(bytes(msg), *wrong)
        except GribError:
            continue
        raise AssertionError("wrong run/step not rejected")
    vbad = list(v)
    vbad[12345] = 4  # not a WW code
    try:
        decode_codes(_synthetic_message(vbad), "2026-12-22T12:00", 24)
        raise AssertionError("invalid code not rejected")
    except GribError:
        pass
    print("selftest ok: aec options covered %s; synthetic GRIB2 messages decode and corruptions are rejected" % (
        ",".join(sorted(k for k in seen if k != "zero_blocks"))))


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "selftest":
        cmd_selftest()
    elif cmd == "plan":
        cmd_plan(argv[2], argv[3])
    elif cmd == "check":
        cmd_check(argv[2], argv[3], argv[4])
    elif cmd == "build":
        cmd_build(argv[2], argv[3])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    try:
        main(sys.argv)
    except (GribError, aec.AecError) as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(2)
