#!/usr/bin/env python3
"""DWD ICON global RHO_SNOW (snow density) GRIB2 helper: plan, check, build, selftest.

Pure standard library. Network I/O is done by download.sh with curl; this script
only parses local files. The CCSDS/AEC decoder is imported (not copied) from the
accepted recipe dwd_icon_global_nwp_significant_weather_ww_codes_u8, exactly as the
accepted dwd_icon_global_nwp_convection_level_heights_codes_u16 recipe does; the
GRIB2 section walker is adapted from the latter (single parameter, fixed lattice).

Subcommands
  selftest                                AEC self-test + synthetic GRIB2 message tests
  plan <listings_dir> <plan.tsv>          choose runs/steps from saved nginx listings
  check <file> <run> <step_h>             full semantic check of one GRIB2 file (JSON out)
  build <data_root> <dataset_id>          decode every pinned file listed in sources.tsv
"""
import array
import collections
import hashlib
import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
WW_SCRIPTS = os.path.join(REPO_ROOT, "datasets", "dwd_icon_global_nwp_significant_weather_ww_codes_u8", "scripts")
if not os.path.isfile(os.path.join(WW_SCRIPTS, "aec.py")):
    raise SystemExit("missing shared decoder %s/aec.py" % WW_SCRIPTS)
sys.path.insert(0, WW_SCRIPTS)
import aec  # noqa: E402

DATASET_ID = "dwd_icon_global_nwp_snow_density_rho_snow_codes_u16"
PARAM = "RHO_SNOW"
SERIES = "rho_snow_codes_u16"
BASE = "https://opendata.dwd.de/weather/nwp/v1/m/icon/p/RHO_SNOW/r/"
NPOINTS = 2949120
GRID_UUID = "a27b8de618c411e4820ab5b098c6a5c0"  # ICON R03B07 global grid, numberOfGridUsed 26
NUMBER_OF_GRID_USED = 26
CATEGORY, NUMBER = 1, 61          # discipline 0, category 1 (moisture), number 61 = snow density
FIRST_SURFACE, SECOND_SURFACE = 1, 255   # ground or water surface / missing
PINNED_R = 0.0
PINNED_E = -7
PINNED_R_HEX = struct.pack(">f", PINNED_R).hex()
MAX_RUNS = 4
MIN_RUNS = 3
STEP_EVERY_H = 12
LAST_STEP_H = {"00": 180, "12": 180, "06": 120, "18": 120}
# Field checks. Code 0 = no snow (ocean and snow-free land, ~88% of cells in December);
# it must be the modal code, and the snow-covered support must stay >= 5% of cells.
MAX_ZERO_SHARE = 0.95
MIN_DISTINCT_CODES = 1000


def target_steps(run_hour):
    return list(range(0, LAST_STEP_H[run_hour] + 1, STEP_EVERY_H))


def step_name(h):
    return "PT%03dH00M.grib2" % h


def run_tag(run):
    # "2026-12-24T06:00" -> "2026122406"
    return run[0:4] + run[5:7] + run[8:10] + run[11:13]


def local_name(run, h):
    return "%s_%s_PT%03d.grib2" % (PARAM, run_tag(run), h)


# --------------------------------------------------------------------------
# GRIB2
# --------------------------------------------------------------------------

class GribError(ValueError):
    pass


def _sm16(b):
    v = struct.unpack(">H", b)[0]
    return -(v & 0x7FFF) if v & 0x8000 else v


def sections(data):
    """Return {section number: bytes} for one complete GRIB2 message."""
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
    end = total - 4
    while p < end:
        if p + 5 > end:
            raise GribError("truncated section header")
        L, n = struct.unpack(">IB", data[p:p + 5])
        if L < 5 or p + L > end:
            raise GribError("bad section %d length %d" % (n, L))
        if n in secs:
            raise GribError("section %d repeated (multi-field message not allowed)" % n)
        secs[n] = data[p:p + L]
        order.append(n)
        p += L
    if p != end:
        raise GribError("sections do not end at the 7777 trailer")
    if [x for x in order if x != 2] != [1, 3, 4, 5, 6, 7]:
        raise GribError("unexpected section order %s" % order)
    return secs


def parse_header(secs, run=None, step_h=None):
    """Assert the pinned ICON-global RHO_SNOW layout; return info dict."""
    for n in (1, 3, 4, 5, 6):
        if secs.get(n) is None:
            raise GribError("section %d missing" % n)
    s1, s3, s4, s5, s6 = (secs[i] for i in (1, 3, 4, 5, 6))
    info = {"param": PARAM}
    if len(s1) != 21 or struct.unpack(">H", s1[5:7])[0] != 78:
        raise GribError("section 1 length %d / centre != 78 (DWD)" % len(s1))
    year = struct.unpack(">H", s1[12:14])[0]
    reft = "%04d-%02d-%02dT%02d:%02d" % (year, s1[14], s1[15], s1[16], s1[17])
    if s1[18] != 0 or s1[11] != 1:
        raise GribError("reference time seconds/significance")
    info["reference_time"] = reft
    if run is not None and reft != run:
        raise GribError("reference time %s != run directory %s" % (reft, run))
    # Section 3: template 3.101 (general unstructured grid), 2,949,120 points
    npts = struct.unpack(">I", s3[6:10])[0]
    tmpl3 = struct.unpack(">H", s3[12:14])[0]
    if s3[5] != 0 or tmpl3 != 101 or npts != NPOINTS or len(s3) != 35:
        raise GribError("grid template %d npts %d (want 3.101, %d)" % (tmpl3, npts, NPOINTS))
    ngrid = int.from_bytes(s3[15:18], "big")
    uuid = s3[19:35].hex()
    if ngrid != NUMBER_OF_GRID_USED or uuid != GRID_UUID:
        raise GribError("grid number %d uuid %s (want %d %s)" % (ngrid, uuid, NUMBER_OF_GRID_USED, GRID_UUID))
    # Section 4: product template 4.0, category 1 number 61
    nv = struct.unpack(">H", s4[5:7])[0]
    tmpl4 = struct.unpack(">H", s4[7:9])[0]
    if nv != 0 or tmpl4 != 0 or len(s4) != 34:
        raise GribError("product template %d nv %d (want 4.0)" % (tmpl4, nv))
    if (s4[9], s4[10]) != (CATEGORY, NUMBER):
        raise GribError("parameter %d/%d != %d/%d (RHO_SNOW)" % (s4[9], s4[10], CATEGORY, NUMBER))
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
    if s4[22] != FIRST_SURFACE or s4[28] != SECOND_SURFACE:
        raise GribError("fixed surfaces %d/%d != %d/%d" % (s4[22], s4[28], FIRST_SURFACE, SECOND_SURFACE))
    # Section 5: template 5.42 (CCSDS)
    nvals = struct.unpack(">I", s5[5:9])[0]
    tmpl5 = struct.unpack(">H", s5[9:11])[0]
    if tmpl5 != 42 or nvals != NPOINTS or len(s5) != 25:
        raise GribError("data template %d nvals %d (want 5.42, %d)" % (tmpl5, nvals, NPOINTS))
    R = struct.unpack(">f", s5[11:15])[0]
    E = _sm16(s5[15:17])
    D = _sm16(s5[17:19])
    nbits, origtype = s5[19], s5[20]
    flags, bsize, rsi = s5[21], s5[22], struct.unpack(">H", s5[23:25])[0]
    if D != 0 or nbits != 16 or origtype != 0:
        raise GribError("D=%d nbits=%d type=%d (want 0, 16, 0)" % (D, nbits, origtype))
    if E != PINNED_E:
        raise GribError("binary scale factor %d != %d" % (E, PINNED_E))
    if s5[11:15].hex() != PINNED_R_HEX:
        raise GribError("reference value %r (0x%s) != pinned 0.0" % (R, s5[11:15].hex()))
    if flags != 0x0E or bsize != 32 or rsi != 128:
        raise GribError("ccsds flags 0x%02x block %d rsi %d (want 0x0e, 32, 128)" % (flags, bsize, rsi))
    if len(s6) != 6 or s6[5] != 255:
        raise GribError("bitmap indicator %d != 255" % s6[5])
    info.update({"R": R, "R_hex": s5[11:15].hex(), "E": E, "D": D})
    return info


def decode_codes(data, run=None, step_h=None):
    """Decode one file into the 2,949,120 packed uint16 codes X in native ICON cell order."""
    secs = sections(data)
    info = parse_header(secs, run, step_h)
    payload = secs[7][5:]
    info["payload_bytes"] = len(payload)
    xs = aec.decode(payload, NPOINTS, 16, 32, 128)
    if len(xs) != NPOINTS:
        raise GribError("decoded %d values" % len(xs))
    codes = array.array("H", xs)
    if sys.byteorder != "little":
        codes.byteswap()
    return info, codes.tobytes(), collections.Counter(xs)


def field_stats(hist):
    n = sum(hist.values())
    top = hist.most_common(10)
    nz = [c for c in hist if c]
    return {
        "distinct_codes": len(hist),
        "top_code": top[0][0],
        "top_code_share": round(top[0][1] / n, 6),
        "zero_code_share": round(hist.get(0, 0) / n, 6),
        "min": min(hist),
        "max": max(hist),
        "min_nonzero": min(nz) if nz else 0,
        "top10": [[c, k] for c, k in top],
    }


def check_field(st):
    if st["distinct_codes"] < MIN_DISTINCT_CODES:
        raise GribError("only %d distinct codes" % st["distinct_codes"])
    if st["top_code"] != 0:
        raise GribError("modal code %d != 0 (no-snow code expected to dominate)" % st["top_code"])
    if st["zero_code_share"] >= MAX_ZERO_SHARE:
        raise GribError("snow-covered support only %.4f of cells" % (1 - st["zero_code_share"]))


# --------------------------------------------------------------------------
# Planning from saved directory listings
# --------------------------------------------------------------------------

RUN_RE = re.compile(r'href="(\d{4}-\d\d-\d\dT\d\d)%3A00/"')
STEP_RE = re.compile(r'href="(PT\d{3}H00M\.grib2)">[^<]*</a>\s+\S+\s+\S+\s+(\d+)')


def _listed(listing_dir):
    with open(os.path.join(listing_dir, "%s_runs.html" % PARAM), encoding="utf-8", errors="replace") as fh:
        runs = sorted(set(m + ":00" for m in RUN_RE.findall(fh.read())))
    out = {}
    for run in runs:
        lp = os.path.join(listing_dir, "%s_run_%s.html" % (PARAM, run_tag(run)))
        listed = {}
        if os.path.exists(lp):
            with open(lp, encoding="utf-8", errors="replace") as fh:
                listed = {name: int(size) for name, size in STEP_RE.findall(fh.read())}
        out[run] = listed
    return out


def cmd_plan(listing_dir, out_path):
    listed = _listed(listing_dir)
    runs = sorted(listed)
    complete, incomplete = [], []
    for run in runs:
        hh = run[11:13]
        if hh not in LAST_STEP_H:
            continue
        if all(step_name(h) in listed[run] for h in target_steps(hh)):
            complete.append(run)
        else:
            incomplete.append(run)
    chosen = complete[-MAX_RUNS:]
    newest = chosen[-1] if chosen else ""
    pending = [r for r in incomplete if r > newest]
    nfiles = 0
    total = 0
    with open(out_path + ".tmp", "w") as fh:
        fh.write("param\trun\tstep_h\turl\tlisted_size\tlocal_name\n")
        for run in chosen:
            for h in target_steps(run[11:13]):
                url = BASE + run.replace(":", "%3A") + "/s/" + step_name(h)
                size = listed[run][step_name(h)]
                fh.write("%s\t%s\t%d\t%s\t%d\t%s\n" % (PARAM, run, h, url, size, local_name(run, h)))
                nfiles += 1
                total += size
    os.replace(out_path + ".tmp", out_path)
    print("runs_listed=%d complete=%d chosen=%d pending_newer=%d plan_files=%d plan_bytes=%d" % (
        len(runs), len(complete), len(chosen), len(pending), nfiles, total))
    print("chosen_runs=" + ",".join(chosen))
    print("pending_runs=" + ",".join(pending))


def read_tsv(path):
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(header, line.rstrip("\n").split("\t"))) for line in fh if line.strip()]


# --------------------------------------------------------------------------
# check / build
# --------------------------------------------------------------------------

def cmd_check(path, run, step_h):
    with open(path, "rb") as fh:
        data = fh.read()
    info, _codes, hist = decode_codes(data, run, int(step_h))
    st = field_stats(hist)
    check_field(st)
    out = dict(info)
    out.update(st)
    out["size"] = len(data)
    out["sha256"] = hashlib.sha256(data).hexdigest()
    print(json.dumps(out, sort_keys=True))


def cmd_build(data_root, dataset_id):
    dl = os.path.join(data_root, "downloads", dataset_id)
    idx_dir = os.path.join(data_root, "index", dataset_id)
    filt_dir = os.path.join(data_root, "filtered", dataset_id)
    rows = read_tsv(os.path.join(dl, "sources.tsv"))
    runs = sorted(set(r["run"] for r in rows))
    if not (MIN_RUNS <= len(runs) <= MAX_RUNS):
        raise SystemExit("sources.tsv has %d runs (want %d..%d)" % (len(runs), MIN_RUNS, MAX_RUNS))
    for run in runs:
        got = sorted(int(r["step_h"]) for r in rows if r["run"] == run)
        if got != target_steps(run[11:13]):
            raise SystemExit("run %s has steps %s (want %s)" % (run, got, target_steps(run[11:13])))
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    out_dir = os.path.join(data_root, "samples", dataset_id, SERIES)
    if os.path.isdir(out_dir):
        for name in os.listdir(out_dir):
            if name.endswith(".bin") or name.endswith(".tmp"):
                os.remove(os.path.join(out_dir, name))
    os.makedirs(out_dir, exist_ok=True)
    index_rows = []
    stats_lines = ["series\tsample\trun\tstep_h\tR\tE\tdistinct_codes\ttop_code\ttop_code_share\tzero_code_share"
                   "\tmin_nonzero\tmax\ttop10"]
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
        check_field(st)
        digest = hashlib.sha256(codes).hexdigest()
        if digest in seen:
            raise SystemExit("duplicate field %s == %s" % (r["local_name"], seen[digest]))
        seen[digest] = r["local_name"]
        name = "%s_PT%03d.bin" % (run_tag(r["run"]), step_h)
        with open(os.path.join(out_dir, name + ".tmp"), "wb") as fh:
            fh.write(codes)
        os.replace(os.path.join(out_dir, name + ".tmp"), os.path.join(out_dir, name))
        index_rows.append({
            "dataset_id": dataset_id,
            "series_id": SERIES,
            "sample_path": "samples/%s/%s/%s" % (dataset_id, SERIES, name),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(codes),
            "value_count": NPOINTS,
            "role": "primary",
            "grib_parameter": PARAM,
            "run_time_utc": r["run"],
            "forecast_step_hours": step_h,
            "grib_reference_value_R": info["R"],
            "grib_reference_value_hex": info["R_hex"],
            "grib_binary_scale_factor": info["E"],
            "grib_decimal_scale_factor": info["D"],
            "source_url": r["url"],
            "source_sha256": r["sha256"],
            "sample_sha256": digest,
            "distinct_codes": st["distinct_codes"],
            "top_code": st["top_code"],
            "top_code_share": st["top_code_share"],
            "zero_code_share": st["zero_code_share"],
            "min": st["min"],
            "min_nonzero": st["min_nonzero"],
            "max": st["max"],
        })
        stats_lines.append("%s\t%s\t%s\t%d\t%r\t%d\t%d\t%d\t%.6f\t%.6f\t%d\t%d\t%s" % (
            SERIES, name, r["run"], step_h, info["R"], info["E"], st["distinct_codes"], st["top_code"],
            st["top_code_share"], st["zero_code_share"], st["min_nonzero"], st["max"],
            json.dumps(st["top10"], separators=(",", ":"))))
        print("[%d/%d] %s/%s distinct=%d zero=%.4f min_nz=%d max=%d" % (
            i + 1, len(rows), SERIES, name, st["distinct_codes"], st["zero_code_share"], st["min_nonzero"],
            st["max"]), flush=True)
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "field_stats.tsv"), "w") as fh:
        fh.write("\n".join(stats_lines) + "\n")
    print("series=%s runs=%s samples=%d bytes=%d" % (SERIES, ",".join(runs), len(index_rows),
                                                    sum(x["sample_size_bytes"] for x in index_rows)))


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def synthetic_message(xs, R=PINNED_R, E=PINNED_E, run="2026-12-24T00:00", step_h=24, cat=CATEGORY, num=NUMBER,
                      surface2=SECOND_SURFACE, bitmap=255):
    """Build a GRIB2 message with the pinned layout around an AEC payload (test only)."""
    payload = aec.encode(xs, 16, 32, 128, seed=3)
    y, mo, d, h = int(run[0:4]), int(run[5:7]), int(run[8:10]), int(run[11:13])
    s1 = struct.pack(">IBHHBBBHBBBBBBB", 21, 1, 78, 255, 19, 1, 1, y, mo, d, h, 0, 0, 0, 1)
    s2 = struct.pack(">IB", 7, 2) + b"\x00\x00"
    s3 = struct.pack(">IBBIBBH", 35, 3, 0, NPOINTS, 0, 0, 101) + bytes([6]) + \
        NUMBER_OF_GRID_USED.to_bytes(3, "big") + bytes([1]) + bytes.fromhex(GRID_UUID)
    s4 = struct.pack(">IBHH", 34, 4, 0, 0) + bytes([cat, num, 2, 0, 1, 0, 0, 0, 0]) + \
        struct.pack(">I", step_h * 60) + bytes([FIRST_SURFACE, 0, 0, 0, 0, 0, surface2, 0, 0, 0, 0, 0])
    s5 = struct.pack(">IBIH", 25, 5, NPOINTS, 42) + struct.pack(">f", R) + \
        struct.pack(">H", (0x8000 | -E) if E < 0 else E) + struct.pack(">H", 0) + bytes([16, 0, 0x0E, 32]) + \
        struct.pack(">H", 128)
    s6 = struct.pack(">IBB", 6, 6, bitmap)
    s7 = struct.pack(">IB", 5 + len(payload), 7) + payload
    body = s1 + s2 + s3 + s4 + s5 + s6 + s7 + b"7777"
    return b"GRIB\x00\x00\x00\x02" + struct.pack(">Q", 16 + len(body)) + body


def synthetic_field(seed):
    """Field-sized snow-like raster: long zero runs (ocean/no snow), a fixed 25600 plateau
    (ice sheet), and random walks of densities 6400..51200 (50..400 kg/m3)."""
    import random
    rng = random.Random(seed)
    v = []
    while len(v) < NPOINTS:
        u = rng.random()
        if u < 0.30:
            v.extend([0] * rng.choice([200, 1000, 3000]))
        elif u < 0.33:
            v.extend([25600] * rng.choice([30, 400, 3000]))
        else:
            x = rng.randrange(6400, 51201)
            for _ in range(rng.choice([16, 64, 256])):
                x = min(51200, max(6400, x + rng.randint(-300, 300)))
                v.append(x)
    return v[:NPOINTS]


def cmd_selftest():
    seen = aec.selftest()
    run, step = "2026-12-24T00:00", 24
    v = synthetic_field(17)
    msg = synthetic_message(v, run=run, step_h=step)
    info, out, hist = decode_codes(msg, run, step)
    expect = array.array("H", v)
    if sys.byteorder != "little":
        expect.byteswap()
    if out != expect.tobytes():
        raise AssertionError("synthetic GRIB2 round trip failed")
    if info["E"] != PINNED_E or info["R"] != 0.0 or sum(hist.values()) != NPOINTS:
        raise AssertionError("synthetic info wrong")
    st = field_stats(hist)
    check_field(st)
    bad = {
        "wrong parameter number": lambda: decode_codes(synthetic_message(v, num=60), run, step),
        "wrong category": lambda: decode_codes(synthetic_message(v, cat=0), run, step),
        "R != 0": lambda: decode_codes(synthetic_message(v, R=1.0), run, step),
        "R = -0.0": lambda: decode_codes(synthetic_message(v, R=-0.0), run, step),
        "E != -7": lambda: decode_codes(synthetic_message(v, E=-10), run, step),
        "second surface": lambda: decode_codes(synthetic_message(v, surface2=101), run, step),
        "bitmap present": lambda: decode_codes(synthetic_message(v, bitmap=0), run, step),
        "wrong run": lambda: decode_codes(msg, "2026-12-23T18:00", step),
        "wrong step": lambda: decode_codes(msg, run, 36),
        "trailer": lambda: decode_codes(msg[:-1] + b"8", run, step),
        "truncated": lambda: decode_codes(msg[:-100], run, step),
    }
    m = bytearray(msg)
    m[16 + 21 + 7 + 20] ^= 1
    bad["uuid"] = lambda: decode_codes(bytes(m), run, step)
    m2 = bytearray(msg)
    m2[16 + 21 + 7 + 35 + 34 + 19] = 12  # nbits 16 -> 12
    bad["nbits"] = lambda: decode_codes(bytes(m2), run, step)
    for name, fn in bad.items():
        try:
            fn()
        except (GribError, aec.AecError):
            continue
        raise AssertionError("corruption not rejected: %s" % name)
    for st_bad in ({"distinct_codes": 999, "top_code": 0, "top_code_share": 0.88, "zero_code_share": 0.88},
                   {"distinct_codes": 5000, "top_code": 25600, "top_code_share": 0.5, "zero_code_share": 0.3},
                   {"distinct_codes": 5000, "top_code": 0, "top_code_share": 0.96, "zero_code_share": 0.96}):
        try:
            check_field(st_bad)
        except GribError:
            continue
        raise AssertionError("degenerate field not rejected: %s" % st_bad)
    print("selftest ok: aec options covered %s; synthetic RHO_SNOW message decodes (zero share %.3f), "
          "%d corruptions rejected" % (",".join(sorted(k for k in seen if k != "zero_blocks")),
                                       st["zero_code_share"], len(bad)))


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
