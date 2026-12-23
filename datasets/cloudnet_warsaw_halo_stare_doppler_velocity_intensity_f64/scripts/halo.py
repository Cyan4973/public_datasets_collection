#!/usr/bin/env python3
"""HALO Photonics StreamLine vertical-stare .hpl decoder for the Warsaw
Cloudnet recipe (system 0821-213).

Subcommands:
  selftest                       synthetic positive/negative decoder tests
  check-meta  --sources --meta   compare one /api/raw-files/<uuid> record with the pin
  check-file  --sources --filename --file
                                 size + md5 + full structural decode
  build       --sources --downloads --data-root --manifest
  verify      --sources --downloads --data-root --manifest

Two decoders are implemented on purpose:
  * decode_split  (build, check-file): bytes.split on CRLF, whitespace token
    split, positional field checks, float().
  * decode_regex  (verify): one compiled regular expression per gate line
    applied to the text decoded as ASCII, line iteration via str.splitlines.
verify re-packs its own arrays and compares them byte-for-byte with the
samples written by build.

Pure standard library.  Output is little-endian IEEE-754 float64.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import math
import os
import re
import sys
import tomllib

DATASET_ID = "cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64"
SOURCES_SHA256 = "5a959d270677c1ccccd1695e2349378860e09f2ecbae7b4157e41d4089ed4994"
EXPECTED_FILES = 24
INSTRUMENT_UUID = "c8231fca-052b-4baa-a5e1-4963fb609801"
INSTRUMENT_PID = "https://hdl.handle.net/21.12132/3.c8231fca052b4baa"
INSTRUMENT_SERIAL = "0821-213"
SITE = "warsaw"

NGATES = 333
# Pinned header values (exact strings after the tab).
HEADER_PINS = {
    "System ID": "213",
    "Number of gates": "333",
    "Range gate length (m)": "30.0",
    "Gate length (pts)": "10",
    "Pulses/ray": "10000",
    "Scan type": "Stare",
    "Resolution (m/s)": "0.0382",
}
FMT5 = "i3,1x,f6.4,1x,f8.6,1x,e12.6,1x,f6.4 - repeat for no. gates"
FMT4 = "i3,1x,f6.4,1x,f8.6,1x,e12.6 - repeat for no. gates"
LAYOUTS = {FMT5: 5, FMT4: 4}

# Velocity lattice: v = k * STEP rounded to 4 decimals by the firmware (with a
# last-digit wobble of +/-1 from single-precision arithmetic), k in -512..511.
# STEP fitted on probe data (Nyquist 19.5689 m/s / 512 = 0.0382205; the best
# fit over all 1,024 printed levels is 0.03822043).
STEP = 0.03822043
LATTICE_TOL = 1.5e-4
K_MIN, K_MAX = -512, 511
V_ABS_MAX = 19.6
I_MIN_EXCL, I_MAX_EXCL = 0.0, 1000.0   # fatal sanity bound; realized range recorded
MIN_RAYS = 3000
ELEV_MIN, ELEV_MAX = 89.5, 90.5

SERIES = ("halo_stare_doppler_velocity_f64", "halo_stare_intensity_snr_plus_1_f64")
# Degeneracy thresholds (identical in build and verify).
MIN_DISTINCT = {SERIES[0]: 200, SERIES[1]: 1000}
MAX_MODE_SHARE = {SERIES[0]: 0.80, SERIES[1]: 0.50}


class DecodeError(Exception):
    pass


# ----------------------------------------------------------------- sources

def load_sources(path):
    raw = open(path, "rb").read()
    got = hashlib.sha256(raw).hexdigest()
    if got != SOURCES_SHA256:
        raise SystemExit(f"FATAL: sources.tsv sha256 {got} != pinned {SOURCES_SHA256}")
    lines = raw.decode("ascii").splitlines()
    head = lines[0].split("\t")
    if head != ["slot", "date", "hour", "uuid", "filename", "size", "md5"]:
        raise SystemExit("FATAL: unexpected sources.tsv header")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]
    if len(rows) != EXPECTED_FILES:
        raise SystemExit(f"FATAL: sources.tsv has {len(rows)} rows, expected {EXPECTED_FILES}")
    for r in rows:
        m = re.fullmatch(r"Stare_213_(\d{8})_(\d\d)\.hpl", r["filename"])
        if not m or m.group(1) != r["date"].replace("-", "") or m.group(2) != r["hour"]:
            raise SystemExit("FATAL: bad sources row " + repr(r))
    return rows


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ----------------------------------------------------------------- shared checks

def on_lattice(v):
    k = round(v / STEP)
    return K_MIN <= k <= K_MAX and abs(v - k * STEP) <= LATTICE_TOL and abs(v) <= V_ABS_MAX


def check_header_fields(fields, filename, hour):
    for key, want in HEADER_PINS.items():
        got = fields.get(key)
        if got != want:
            raise DecodeError(f"header {key!r} = {got!r}, expected {want!r}")
    if fields.get("Filename") != filename:
        raise DecodeError(f"header Filename {fields.get('Filename')!r} != {filename!r}")
    st = fields.get("Start time", "")
    date = filename[10:18]
    if not re.fullmatch(date + " " + hour + r":\d\d:\d\d\.\d\d", st):
        raise DecodeError(f"header Start time {st!r} does not match {date} {hour}h")


def check_ray_line(t, el, hour, prev_t):
    if not (int(hour) <= t < int(hour) + 1.05):
        raise DecodeError(f"ray time {t} outside hour {hour}")
    if prev_t is not None and t < prev_t:
        raise DecodeError(f"ray time not monotone: {t} after {prev_t}")
    if not (ELEV_MIN <= el <= ELEV_MAX):
        raise DecodeError(f"ray elevation {el} is not vertical")


# ----------------------------------------------------------------- decoder 1 (split)

def decode_split(data: bytes, filename: str, hour: str):
    """Return (velocity list, intensity list, info dict)."""
    nul = 0
    if b"\x00" in data:
        z = data.index(b"\x00")
        if data[z:].strip(b"\x00"):
            raise DecodeError("NUL bytes inside the data (not only trailing padding)")
        nul = len(data) - z
        data = data[:z]
    if not data.endswith(b"\r\n"):
        raise DecodeError("file does not end with CRLF (truncated line)")
    lines = data[:-2].split(b"\r\n")
    star = None
    for i, ln in enumerate(lines[:40]):
        if ln.startswith(b"****"):
            star = i
            break
    if star is None:
        raise DecodeError("no '****' header terminator in the first 40 lines")
    fields = {}
    fmt_line = None
    for i, ln in enumerate(lines[:star]):
        s = ln.decode("ascii")
        if "\t" in s:
            k, v = s.split("\t", 1)
            fields[k.rstrip(":")] = v
        if s.startswith("Data line 2:"):
            fmt_line = lines[i + 1].decode("ascii")
    check_header_fields(fields, filename, hour)
    if fmt_line not in LAYOUTS:
        raise DecodeError(f"unknown gate-line format {fmt_line!r}")
    hdr_nf = LAYOUTS[fmt_line]
    body = lines[star + 1:]
    # The header format line is not authoritative: real Warsaw files declare
    # the 4-field format but append a spectral-width column on every gate
    # line.  The layout is taken from the first gate line and every gate line
    # of the file must have that same field count.
    nf = len(body[1].split()) if len(body) > 1 else 0
    if nf not in (4, 5):
        raise DecodeError(f"first gate line has {nf} fields (expected 4 or 5)")
    block = NGATES + 1
    if len(body) % block:
        raise DecodeError(f"body has {len(body)} lines, not a multiple of {block} (partial ray)")
    nrays = len(body) // block
    if nrays < MIN_RAYS:
        raise DecodeError(f"only {nrays} rays (< {MIN_RAYS})")
    vel = []
    inten = []
    prev_t = None
    gate_ids = [str(g).encode() for g in range(NGATES)]
    for r in range(nrays):
        base = r * block
        rf = body[base].split()
        if len(rf) != 5:
            raise DecodeError(f"ray {r}: ray line has {len(rf)} fields")
        t = float(rf[0])
        el = float(rf[2])
        check_ray_line(t, el, hour, prev_t)
        prev_t = t
        for g in range(NGATES):
            f = body[base + 1 + g].split()
            if len(f) != nf:
                raise DecodeError(f"ray {r} gate {g}: {len(f)} fields, layout has {nf}")
            if f[0] != gate_ids[g]:
                raise DecodeError(f"ray {r}: gate index {f[0]!r}, expected {g}")
            vs, ist = f[1], f[2]
            # f6.4 / f8.6 decimals: exactly 4 / 6 fractional digits, no exponent
            if vs[-5:-4] != b"." or ist[-7:-6] != b".":
                raise DecodeError(f"ray {r} gate {g}: bad decimal token {vs!r} {ist!r}")
            v = float(vs)
            x = float(ist)
            if not on_lattice(v):
                raise DecodeError(f"ray {r} gate {g}: velocity {vs!r} off the 0.0382 m/s lattice")
            if not (I_MIN_EXCL < x < I_MAX_EXCL):
                raise DecodeError(f"ray {r} gate {g}: intensity {ist!r} out of range")
            float(f[3])
            vel.append(v)
            inten.append(x)
    info = {"rays": nrays, "gates": NGATES, "layout_fields": nf, "header_layout_fields": hdr_nf,
            "nul_padding_bytes": nul}
    return vel, inten, info


# ----------------------------------------------------------------- decoder 2 (regex)

HDR_RE = re.compile(r"^([^\t]+):\t(.*)$")
RAY_RE = re.compile(r"^\s*(\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s*$")
GATE_RE = {
    5: re.compile(r"^\s*(\d{1,3}) (-?\d{1,2}\.\d{4}) (-?\d+\.\d{6}) +(-?\d\.\d{6}E[-+]\d+) (\d+\.\d{4}) ?$"),
    4: re.compile(r"^\s*(\d{1,3}) (-?\d{1,2}\.\d{4}) (-?\d+\.\d{6}) +(-?\d\.\d{6}E[-+]\d+) ?$"),
}


def decode_regex(data: bytes, filename: str, hour: str):
    text = data.rstrip(b"\x00").decode("ascii")
    if "\x00" in text:
        raise DecodeError("embedded NUL")
    if not text.endswith("\r\n"):
        raise DecodeError("truncated final line")
    lines = text.splitlines()
    try:
        star = next(i for i, ln in enumerate(lines) if ln.startswith("**** "))
    except StopIteration:
        raise DecodeError("no header terminator")
    fields = {}
    for ln in lines[:star]:
        m = HDR_RE.match(ln)
        if m:
            fields[m.group(1)] = m.group(2)
    check_header_fields(fields, filename, hour)
    di = next(i for i, ln in enumerate(lines[:star]) if ln.startswith("Data line 2:"))
    hdr_nf = LAYOUTS.get(lines[di + 1])
    if hdr_nf is None:
        raise DecodeError("unknown layout")
    # data layout from the first gate line (see decode_split)
    first_gate = lines[star + 2] if len(lines) > star + 2 else ""
    nf = next((n for n in (5, 4) if GATE_RE[n].match(first_gate)), None)
    if nf is None:
        raise DecodeError(f"first gate line matches no layout: {first_gate[:60]!r}")
    gre = GATE_RE[nf]
    vel = []
    inten = []
    expect = 0       # next gate index; -1 means a ray line is expected
    nrays = 0
    prev_t = None
    for ln in lines[star + 1:]:
        if expect == 0 and nrays == 0 or expect == NGATES:
            m = RAY_RE.match(ln)
            if not m:
                raise DecodeError(f"expected ray line, got {ln[:60]!r}")
            t = float(m.group(1))
            check_ray_line(t, float(m.group(3)), hour, prev_t)
            prev_t = t
            nrays += 1
            expect = 0
            continue
        m = gre.match(ln)
        if not m or int(m.group(1)) != expect:
            raise DecodeError(f"ray {nrays}: bad gate line for gate {expect}: {ln[:60]!r}")
        v = float(m.group(2))
        x = float(m.group(3))
        if not on_lattice(v) or not (I_MIN_EXCL < x < I_MAX_EXCL):
            raise DecodeError(f"ray {nrays} gate {expect}: value check failed")
        vel.append(v)
        inten.append(x)
        expect += 1
    if expect != NGATES:
        raise DecodeError("partial final ray")
    if nrays < MIN_RAYS:
        raise DecodeError(f"only {nrays} rays")
    return vel, inten, {"rays": nrays, "gates": NGATES, "layout_fields": nf,
                        "header_layout_fields": hdr_nf}


# ----------------------------------------------------------------- packing / stats

def pack_f64(values):
    a = array.array("d", values)
    if a.itemsize != 8:
        raise SystemExit("double is not 8 bytes")
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def unpack_f64(raw):
    a = array.array("d")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def stats(values, sid):
    # min/max from the stored (float64) values: these ARE the stored values.
    c = collections.Counter(values)
    mode_val, mode_n = c.most_common(1)[0]
    n = len(values)
    st = {
        "min": min(values),
        "max": max(values),
        "distinct": len(c),
        "mode_value": mode_val,
        "mode_share": round(mode_n / n, 6),
        "mean": round(math.fsum(values) / n, 6),
    }
    if any(math.isnan(v) or math.isinf(v) for v in (st["min"], st["max"])):
        raise DecodeError(f"{sid}: non-finite value")
    if st["min"] == st["max"]:
        raise DecodeError(f"{sid}: constant sample")
    if st["distinct"] < MIN_DISTINCT[sid]:
        raise DecodeError(f"{sid}: only {st['distinct']} distinct values")
    if st["mode_share"] >= MAX_MODE_SHARE[sid]:
        raise DecodeError(f"{sid}: mode share {st['mode_share']} too high")
    # 1,024 lattice levels; allow at most two printed strings per level (last-digit wobble)
    if sid == SERIES[0] and st["distinct"] > 2 * (K_MAX - K_MIN + 1):
        raise DecodeError(f"{sid}: {st['distinct']} distinct values exceeds the lattice size")
    return st


# ----------------------------------------------------------------- self-test

def synth(n_rays=3, layout=5, mutate=None, nul=0, hdr_layout=None):
    if hdr_layout is None:
        hdr_layout = layout
    hdr = [
        "Filename:\tStare_213_20240101_12.hpl",
        "System ID:\t213",
        "Number of gates:\t333",
        "Range gate length (m):\t30.0",
        "Gate length (pts):\t10",
        "Pulses/ray:\t10000",
        "No. of rays in file:\t1",
        "Scan type:\tStare",
        "Focus range:\t65535",
        "Start time:\t20240101 12:00:01.10",
        "Resolution (m/s):\t0.0382",
        "Range of measurement (center of gate) = (range gate + 0.5) * Gate length",
        "Data line 1: Decimal time (hours)  Azimuth (degrees)  Elevation (degrees) Pitch (degrees) Roll (degrees)",
        "f9.6,1x,f6.2,1x,f6.2",
        "Data line 2: Range Gate  Doppler (m/s)  Intensity (SNR + 1)  Beta (m-1 sr-1) Spectral Width",
        FMT5 if hdr_layout == 5 else FMT4,
        "**** Instrument spectral width = 7.796967",
    ]
    out = list(hdr)
    vals_v, vals_i = [], []
    for r in range(n_rays):
        out.append(f"{12 + r * 0.0003:.8f} 360.00  90.00 -0.11 -0.40")
        for g in range(NGATES):
            k = ((r * 7 + g * 13) % 1024) - 512
            v = round(k * STEP, 4)
            x = round(1.0 + ((r * 333 + g) % 997) / 1000.0 + 0.000001 * g, 6)
            vs = f"{v:.4f}"
            line = f"{g:3d} {vs} {x:.6f} {-1.5e-6:13.6E}".replace("E-06", "E-6")
            if layout == 5:
                line += " 0.0382 "
            else:
                line += " "
            out.append(line)
            vals_v.append(float(vs))
            vals_i.append(float(f"{x:.6f}"))
    if mutate:
        out = mutate(out)
    data = ("\r\n".join(out) + "\r\n").encode("ascii") + b"\x00" * nul
    return data, vals_v, vals_i


def cmd_selftest(_args):
    global MIN_RAYS
    saved = MIN_RAYS
    MIN_RAYS = 1
    try:
        fn, hr = "Stare_213_20240101_12.hpl", "12"
        for layout in (5, 4):
            for hdr_layout in (5, 4):
                for nul in (0, 777):
                    data, ev, ei = synth(layout=layout, nul=nul, hdr_layout=hdr_layout)
                    for dec in (decode_split, decode_regex):
                        v, i, info = dec(data, fn, hr)
                        if pack_f64(v) != pack_f64(ev) or pack_f64(i) != pack_f64(ei):
                            raise SystemExit(f"selftest: {dec.__name__} layout {layout} value mismatch")
                        if (info["rays"] != 3 or info["layout_fields"] != layout
                                or info["header_layout_fields"] != hdr_layout):
                            raise SystemExit("selftest: info mismatch")
        H = 17  # header lines

        def setl(idx, new):
            def f(lines):
                lines = list(lines)
                lines[idx] = new(lines[idx]) if callable(new) else new
                return lines
            return f

        neg = {
            "gates 334": setl(2, "Number of gates:\t334"),
            "resolution": setl(10, "Resolution (m/s):\t0.0764"),
            "scan VAD": setl(7, "Scan type:\tVAD"),
            "pulses": setl(5, "Pulses/ray:\t20000"),
            "gate length": setl(3, "Range gate length (m):\t18.0"),
            "filename": setl(0, "Filename:\tStare_213_20240101_13.hpl"),
            "start time": setl(9, "Start time:\t20240101 13:00:01.10"),
            "gate index skip": setl(H + 1 + 5, lambda s: "  6" + s[3:]),
            "off lattice": setl(H + 1 + 7, lambda s: s[:4] + "0.0500" + s[s.index(" ", 5):]),
            "nan token": setl(H + 1 + 9, lambda s: s[:4] + "NaN" + s[s.index(" ", 5):]),
            "intensity <=0": setl(H + 1 + 11, lambda s: " ".join(s.split()[:2] + ["-0.500000"] + s.split()[3:])),
            "4 fields in 5 layout": setl(H + 1 + 12, lambda s: " ".join(s.split()[:4])),
            "6 fields in 5 layout": setl(H + 1 + 12, lambda s: s + " 0.0382"),
            "first gate 3 fields": setl(H + 1, lambda s: " ".join(s.split()[:3])),
            "partial ray": lambda L: L[:-3],
            "ray elevation": setl(H, lambda s: s.replace("90.00", "75.00")),
            "time backwards": setl(H + 2 * 334, "12.00010000 360.00  90.00 -0.11 -0.40"),
            "time outside hour": setl(H + 334, "11.90000000 360.00  90.00 -0.11 -0.40"),
            "unknown layout": setl(15, "i3,1x,f6.4,1x,f8.6 - repeat for no. gates"),
            "|v|>19.6": setl(H + 1 + 20, lambda s: s[:4] + "-19.6071" + s[s.index(" ", 5):]),
        }
        for name, mut in neg.items():
            data, _, _ = synth(mutate=mut)
            for dec in (decode_split, decode_regex):
                try:
                    dec(data, fn, hr)
                except (DecodeError, ValueError, StopIteration):
                    continue
                raise SystemExit(f"selftest: {dec.__name__} accepted negative case {name!r}")
        # embedded NUL (not trailing) must fail
        data, _, _ = synth()
        bad = data[:5000] + b"\x00" + data[5001:]
        for dec in (decode_split, decode_regex):
            try:
                dec(bad, fn, hr)
            except (DecodeError, ValueError, UnicodeDecodeError):
                continue
            raise SystemExit(f"selftest: {dec.__name__} accepted embedded NUL")
        # lattice helper
        assert on_lattice(-19.5689) and on_lattice(19.5306) and on_lattice(-16.9317) and on_lattice(0.0)
        assert not on_lattice(0.0191) and not on_lattice(19.6071)
        # little-endian packing
        assert pack_f64([1.0]) == b"\x00\x00\x00\x00\x00\x00\xf0\x3f"
    finally:
        MIN_RAYS = saved
    print("selftest ok")


# ----------------------------------------------------------------- download checks

def cmd_check_meta(args):
    rows = load_sources(args.sources)
    rec = json.load(open(args.meta))
    pin = next((r for r in rows if r["uuid"] == rec.get("uuid")), None)
    if pin is None:
        raise SystemExit(f"FATAL: meta uuid {rec.get('uuid')} not pinned")
    checks = {
        "filename": (rec.get("filename"), pin["filename"]),
        "measurementDate": (rec.get("measurementDate"), pin["date"]),
        "size": (str(rec.get("size")), pin["size"]),
        "checksum": (rec.get("checksum"), pin["md5"]),
        "status": (rec.get("status"), "processed"),
        "site": (rec.get("site", {}).get("id"), SITE),
        "instrument.uuid": (rec.get("instrument", {}).get("uuid"), INSTRUMENT_UUID),
        "instrument.pid": (rec.get("instrument", {}).get("pid"), INSTRUMENT_PID),
        "instrument.serialNumber": (rec.get("instrument", {}).get("serialNumber"), INSTRUMENT_SERIAL),
        "instrument.instrumentId": (rec.get("instrument", {}).get("instrumentId"), "halo-doppler-lidar"),
    }
    for k, (got, want) in checks.items():
        if got != want:
            raise SystemExit(f"FATAL: {pin['filename']}: API {k} = {got!r}, pinned {want!r}")
    print(f"meta ok {pin['filename']}")


def cmd_check_file(args):
    rows = load_sources(args.sources)
    pin = next((r for r in rows if r["filename"] == args.filename), None)
    if pin is None:
        print(f"check-file: {args.filename} not pinned", file=sys.stderr)
        return 1
    size = os.path.getsize(args.file)
    if size != int(pin["size"]):
        print(f"check-file: {args.filename}: size {size} != {pin['size']}", file=sys.stderr)
        return 1
    md5 = md5_file(args.file)
    if md5 != pin["md5"]:
        print(f"check-file: {args.filename}: md5 {md5} != {pin['md5']}", file=sys.stderr)
        return 1
    try:
        v, i, info = decode_split(open(args.file, "rb").read(), pin["filename"], pin["hour"])
    except (DecodeError, ValueError, UnicodeDecodeError) as e:
        print(f"check-file: {args.filename}: decode failed: {e}", file=sys.stderr)
        return 1
    print(f"file ok {args.filename} rays={info['rays']} layout={info['layout_fields']} nul={info['nul_padding_bytes']}")
    return 0


# ----------------------------------------------------------------- build / verify

def series_dirs(data_root):
    return {sid: os.path.join(data_root, "samples", DATASET_ID, sid) for sid in SERIES}


def sample_name(pin):
    return pin["filename"][:-4] + ".f64"


def cmd_build(args):
    rows = load_sources(args.sources)
    dirs = series_dirs(args.data_root)
    for d in dirs.values():
        os.makedirs(d, exist_ok=True)
        for fn in os.listdir(d):
            if fn.endswith(".f64"):
                os.remove(os.path.join(d, fn))
    index_dir = os.path.join(args.data_root, "index", DATASET_ID)
    filt_dir = os.path.join(args.data_root, "filtered", DATASET_ID)
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    index_rows = []
    per_file = []
    seen = {sid: {} for sid in SERIES}
    layouts = set()
    for pin in rows:
        path = os.path.join(args.downloads, "hpl", pin["filename"])
        if os.path.getsize(path) != int(pin["size"]) or md5_file(path) != pin["md5"]:
            raise SystemExit(f"FATAL: {pin['filename']}: local file does not match pin")
        data = open(path, "rb").read()
        try:
            vel, inten, info = decode_split(data, pin["filename"], pin["hour"])
        except (DecodeError, ValueError, UnicodeDecodeError) as e:
            raise SystemExit(f"FATAL: {pin['filename']}: {e}")
        layouts.add((info["header_layout_fields"], info["layout_fields"]))
        rec = {"slot": pin["slot"], "filename": pin["filename"], **info}
        for sid, vals in zip(SERIES, (vel, inten)):
            try:
                st = stats(vals, sid)
            except DecodeError as e:
                raise SystemExit(f"FATAL: {pin['filename']}: {e}")
            raw = pack_f64(vals)
            digest = hashlib.sha256(raw).hexdigest()
            if digest in seen[sid]:
                raise SystemExit(f"FATAL: {sid}: {pin['filename']} duplicates {seen[sid][digest]}")
            seen[sid][digest] = pin["filename"]
            out = os.path.join(dirs[sid], sample_name(pin))
            with open(out + ".part", "wb") as f:
                f.write(raw)
            os.replace(out + ".part", out)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": os.path.relpath(out, args.data_root),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": len(vals),
                "sample_shape": [info["rays"], NGATES],
                "source_file": pin["filename"],
                "source_uuid": pin["uuid"],
                "slot": pin["slot"],
                "min": st["min"],
                "max": st["max"],
                "distinct_values": st["distinct"],
                "mode_value": st["mode_value"],
                "mode_share": st["mode_share"],
                "mean": st["mean"],
                "sha256": digest,
            }
            index_rows.append(row)
            rec[sid] = st
        per_file.append(rec)
        print(f"built {pin['filename']} rays={info['rays']} "
              f"v[{rec[SERIES[0]]['min']},{rec[SERIES[0]]['max']}] d={rec[SERIES[0]]['distinct']} "
              f"I[{rec[SERIES[1]]['min']},{rec[SERIES[1]]['max']}] d={rec[SERIES[1]]['distinct']}", flush=True)
    # Velocity and intensity are gate-line fields 2 and 3 in both layouts, so a
    # different layout across files does not change the extracted quantities;
    # the (header, data) layout pairs are recorded in ingest_stats.json.
    print("layouts (header_fields, data_fields): " + json.dumps(sorted(layouts)))
    with open(os.path.join(index_dir, "samples.jsonl.part"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(index_dir, "samples.jsonl.part"), os.path.join(index_dir, "samples.jsonl"))
    totals = {sid: {"sample_count": sum(1 for r in index_rows if r["series_id"] == sid),
                    "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows if r["series_id"] == sid),
                    "value_count": sum(r["value_count"] for r in index_rows if r["series_id"] == sid)}
              for sid in SERIES}
    json.dump({"files": per_file, "totals": totals, "layouts": [list(x) for x in sorted(layouts)]},
              open(os.path.join(filt_dir, "ingest_stats.json"), "w"), indent=1)
    print("totals " + json.dumps(totals))
    check_manifest(args.manifest, totals)


def check_manifest(manifest_path, totals):
    doc = tomllib.loads(open(manifest_path, encoding="utf-8").read())
    ser = {s["id"]: s for s in doc.get("series", [])}
    bad = []
    for sid in SERIES:
        s = ser.get(sid)
        if s is None:
            bad.append(f"{sid} missing from manifest")
            continue
        for k in ("sample_count", "total_size_bytes"):
            if s.get(k) != totals[sid][k]:
                bad.append(f"{sid}.{k}: manifest {s.get(k)} != realized {totals[sid][k]}")
    if bad:
        raise SystemExit("FATAL: manifest mismatch: " + "; ".join(bad))
    print("manifest totals ok")


def cmd_verify(args):
    rows = load_sources(args.sources)
    dirs = series_dirs(args.data_root)
    idx_path = os.path.join(args.data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(ln) for ln in open(idx_path)]
    by_key = {(r["series_id"], r["source_file"]): r for r in index}
    if len(index) != len(SERIES) * len(rows) or len(by_key) != len(index):
        raise SystemExit(f"FATAL: index has {len(index)} rows, expected {len(SERIES) * len(rows)}")
    for sid, d in dirs.items():
        files = sorted(fn for fn in os.listdir(d) if not fn.startswith("."))
        want = sorted(sample_name(p) for p in rows)
        if files != want:
            raise SystemExit(f"FATAL: {sid}: sample files differ from pins")
    totals = {sid: {"sample_count": 0, "total_size_bytes": 0, "value_count": 0} for sid in SERIES}
    digests = {sid: set() for sid in SERIES}
    for pin in rows:
        path = os.path.join(args.downloads, "hpl", pin["filename"])
        if os.path.getsize(path) != int(pin["size"]) or md5_file(path) != pin["md5"]:
            raise SystemExit(f"FATAL: {pin['filename']}: local file does not match pin")
        try:
            vel, inten, info = decode_regex(open(path, "rb").read(), pin["filename"], pin["hour"])
        except (DecodeError, ValueError, UnicodeDecodeError, StopIteration) as e:
            raise SystemExit(f"FATAL: verify decode {pin['filename']}: {e}")
        for sid, vals in zip(SERIES, (vel, inten)):
            r = by_key.get((sid, pin["filename"]))
            if r is None:
                raise SystemExit(f"FATAL: no index row for {sid} {pin['filename']}")
            sample = os.path.join(dirs[sid], sample_name(pin))
            raw = open(sample, "rb").read()
            if raw != pack_f64(vals):
                raise SystemExit(f"FATAL: {sid} {pin['filename']}: sample bytes differ from independent decode")
            stored = unpack_f64(raw)
            if sid == SERIES[0]:
                if any(not on_lattice(v) for v in stored):
                    raise SystemExit(f"FATAL: {sid} {pin['filename']}: stored velocity off lattice")
            else:
                if not all(I_MIN_EXCL < x < I_MAX_EXCL for x in stored):
                    raise SystemExit(f"FATAL: {sid} {pin['filename']}: intensity out of range")
            try:
                st = stats(list(stored), sid)
            except DecodeError as e:
                raise SystemExit(f"FATAL: {pin['filename']}: {e}")
            expect = {
                "dataset_id": DATASET_ID, "numeric_kind": "float", "bit_width": 64,
                "endianness": "little", "element_size_bytes": 8, "float_format": "ieee754",
                "sample_size_bytes": len(raw), "value_count": len(stored),
                "sample_path": os.path.relpath(sample, args.data_root),
                "sample_shape": [info["rays"], NGATES],
                "min": st["min"], "max": st["max"], "distinct_values": st["distinct"],
                "mode_share": st["mode_share"], "sha256": hashlib.sha256(raw).hexdigest(),
            }
            for k, want in expect.items():
                if r.get(k) != want:
                    raise SystemExit(f"FATAL: index {sid} {pin['filename']} {k}: {r.get(k)!r} != {want!r}")
            if len(stored) != info["rays"] * NGATES or len(raw) != 8 * len(stored):
                raise SystemExit("FATAL: size mismatch")
            if expect["sha256"] in digests[sid]:
                raise SystemExit(f"FATAL: {sid}: duplicate sample {pin['filename']}")
            digests[sid].add(expect["sha256"])
            totals[sid]["sample_count"] += 1
            totals[sid]["total_size_bytes"] += len(raw)
            totals[sid]["value_count"] += len(stored)
        print(f"verified {pin['filename']} rays={info['rays']}", flush=True)
    print("totals " + json.dumps(totals))
    check_manifest(args.manifest, totals)
    for sid in SERIES:
        if totals[sid]["value_count"] < 10000:
            raise SystemExit(f"FATAL: {sid} below floor")
    print("verify ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-meta")
    p.add_argument("--sources", required=True)
    p.add_argument("--meta", required=True)
    p = sub.add_parser("check-file")
    p.add_argument("--sources", required=True)
    p.add_argument("--filename", required=True)
    p.add_argument("--file", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    fn = {"selftest": cmd_selftest, "check-meta": cmd_check_meta, "check-file": cmd_check_file,
          "build": cmd_build, "verify": cmd_verify}[args.cmd]
    rc = fn(args)
    sys.exit(rc or 0)


if __name__ == "__main__":
    main()
