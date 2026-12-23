#!/usr/bin/env python3
"""Shared constants, lattice fit and parsing helpers for
fairmast_xmo_omaha_mirnov_coil_adc_codes_i16.

All network I/O stays in curl (discover.sh / download.sh); this module only
parses what curl fetched.

Lattice model (see README "What the values are"):
  The archive stores xmo/omaha_1lz as float32 volts. Inside the 2 MHz-era
  calibration regime every non-saturated value is v = a*code + b to within
  float32 rounding, with a ~ 3.2348518e-4 V (= 5.3/16384 - 3.6 ppm, equal to
  (rail_hi - rail_lo)/16383) and b / a = 0.63482 (mod 1). The two saturation
  values RAIL_LO_V / RAIL_HI_V sit exactly 0.25 step below that lattice and
  16383 steps apart (the 14-bit full scale); they match the archive's
  ACQ216 channel-range table row (-2.6753, +2.6246) V to its 4 decimals.
  The integer anchor is chosen so that RAIL_LO_V lies 0.25 step below code
  -8192 (and RAIL_HI_V 0.25 step below +8191); non-rail codes then lie in the
  14-bit range -8192..8191. A saturated ADC reads its full-scale code, so the
  rails map to -8192 / +8191. A shot that holds both a rail value and the
  lattice value of the same full-scale code (e.g. 27687, a discover-probe
  observation, not an output shot) is not bijective and
  is dropped whole; codes never leave -8192..8191.

Subcommands (used by discover.sh):
  shots <listing.xml>...           print shot numbers from S3 CommonPrefixes
  token <listing.xml>              print NextContinuationToken (or nothing)
  range                            print the pinned shot range
  windows <eligible.txt>           print NBINS equal-rank windows over eligible shots
  check-zarray <.zarray>           exit 0 iff layout is eligible; prints shape
  classify <range_shots> <shots dir> <eligible out> <ineligible out>
                                   batch check-zarray; prints "<with_xmo> <missing>"
  objects <shot> <listing.xml>     print source rows (.zarray, .zattrs, chunks) or fail
  biggest <rows.tsv>               print the name of the largest listed chunk
  check-attrs <.zattrs> <shot>     exit 0 iff the pinned signal attributes match
  time-objects <shot> <listing.xml> <time.zarray>
                                   print source rows for xmo/time (.zarray, chunk 0, last chunk)
  time-check <time.zarray> <chunk0> <chunklast> <n>
                                   exit 0 iff dt = 5e-7 s uniform; prints t0, dt, t_last
  probe <chunk> <n> <chunk0>       exit 0 iff the probe chunk is on the calibration lattice,
                                   has >= 100 distinct values (degeneracy floor), its median
                                   code and the median code of the first 20,000 samples
                                   (from chunk 0) are within +/-500; prints stats
  ip-objects <shot> <listing.xml>  print source rows for amc/plasma_current (.zarray, .zattrs, 0)
  ip-check <.zarray> <.zattrs> <chunk0> <shot>
                                   exit 0 iff layout/attrs match and max finite Ip >= 100 kA
"""
from __future__ import annotations

import html
import json
import math
import os
import re
import struct
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import blosc_lz4  # noqa: E402

BASE = "https://s3.echo.stfc.ac.uk/mast"
SIGNAL = "xmo/omaha_1lz"
# Calibration regime boundary: shots <= 26541 (2011) have xmo values that are
# not on a 5.3/16384 lattice (different processing); from 26651 on every
# probed 2 MHz shot is on the lattice below. Shots >= 30100 are the 10 MHz era.
RANGE_LO, RANGE_HI, NBINS = 26600, 30100, 100
# 2 MHz era only: a 1-D trace of 0.6-1.0 s at dt = 0.5 us.
NPTS_MIN, NPTS_MAX = 1_200_000, 2_000_000
NCHUNKS = 16
DT_S = 5.0e-7
A_NOM = 5.3 / 16384                      # ACQ216 nominal +/-2.65 V over 2^14 codes
A_REL_TOL = 1e-3                         # screener bound on the fitted step
RAIL_LO_V = struct.unpack("<f", struct.pack("<f", -2.675097942352295))[0]
RAIL_HI_V = struct.unpack("<f", struct.pack("<f", 2.6245598793029785))[0]
A_RAIL = (RAIL_HI_V - RAIL_LO_V) / 16383
A_RAIL_REL_TOL = 1e-6                    # fitted step vs rail-derived step
PHASE_NOM, PHASE_TOL = 0.63482, 0.002    # b/a mod 1 of the regime
RES_MAX_STEPS = 1e-3                     # max |v - (a*code + b)| / a for interior values
RAIL_FRAC = -0.25                        # rails sit 0.25 step below the interior lattice
RAIL_FRAC_TOL = 0.002
CODE_MIN, CODE_MAX = -8192, 8191           # 14-bit ADC codes (non-rail values)
RAIL_LO_CODE, RAIL_HI_CODE = CODE_MIN, CODE_MAX  # saturation values read as full scale
ACTIVITY_MIN_DISTINCT = 100              # degeneracy floor only (NOT a plasma test): distinct codes
# Shot admissibility (judge repair 1): plasma present and channel healthy.
IP_SIGNAL = "amc/plasma_current"         # Analysed, kA, 30000 x <f4, one Blosc-LZ4 shuffle chunk
IP_NPTS = 30000
IP_MIN_KA = 100.0                        # max finite Ip must reach 100 kA (no-plasma shots: 10-35 kA)
BASELINE_N = 20000                       # first 10 ms of the trace (t = -0.15/-0.10 s, pre-breakdown)
BASELINE_MAX_ABS_CODE = 500              # healthy channel: |median code| <= 500 (normal -43..+98;
                                         # faulted/floating state sits at +3,580..+4,000)
PINNED_ATTRS = {
    "name": SIGNAL,
    "source": "xmo",
    "signal_type": "Raw",
    "uda_name": "/XMO/OMAHA/1LZ",
    "rank": 1,
    "dims": ["time"],
    "_ARRAY_DIMENSIONS": ["time"],
}


def keys(xml: str, tag: str) -> list[str]:
    return [html.unescape(m) for m in re.findall(rf"<{tag}>([^<]*)</{tag}>", xml)]


def zarray_ok(z: dict) -> bool:
    comp = z.get("compressor") or {}
    shape, chunks = z.get("shape"), z.get("chunks")
    return (z.get("zarr_format") == 2 and z.get("dtype") == "<f4" and isinstance(shape, list)
            and len(shape) == 1 and isinstance(chunks, list) and len(chunks) == 1
            and NPTS_MIN <= shape[0] <= NPTS_MAX and chunks[0] * NCHUNKS == shape[0]
            and z.get("order") == "C" and z.get("filters") is None and z.get("fill_value") == "NaN"
            and comp.get("id") == "blosc" and comp.get("cname") == "lz4" and comp.get("shuffle") == 1)


def attrs_ok(a: dict, shot: int, npts: int) -> bool:
    if any(a.get(k) != v for k, v in PINNED_ATTRS.items()):
        return False
    return a.get("shot_id") == shot and a.get("shape") == [npts]


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def decode_values(data: bytes, expected_values: int, pure_python: bool = False) -> array:
    raw, h = blosc_lz4.decode(data, pure_python=pure_python)
    if h["typesize"] != 4 or len(raw) != expected_values * 4:
        raise blosc_lz4.BloscError(f"unexpected chunk: typesize={h['typesize']} nbytes={len(raw)}")
    v = array("f")
    v.frombytes(raw)
    if sys.byteorder != "little":
        v.byteswap()
    return v


def fit_lattice(u: list[float]) -> tuple[float, float]:
    """Least-squares lattice fit over sorted distinct non-rail values.

    Returns (a, b_int) with b_int in [0, a): v ~ a*k + b_int for integers k.
    Seed step A_NOM; seed phase from the circular mean of (v/A_NOM mod 1) over
    |v| < 0.3 V (phase error there < 0.01 step); then two refits over values
    within 0.1 and 0.05 step of the current lattice.
    """
    small = [x for x in u if abs(x) < 0.3] or u
    ang = [2 * math.pi * ((x / A_NOM) % 1.0) for x in small]
    ph = (math.atan2(sum(map(math.sin, ang)), sum(map(math.cos, ang))) / (2 * math.pi)) % 1.0
    a, c = A_NOM, ph * A_NOM
    for tol in (0.1, 0.05):
        pts = []
        for x in u:
            f = (x - c) / a
            k = round(f)
            if abs(f - k) < tol:
                pts.append((k, x))
        if len(pts) < 2:
            raise ValueError("too few lattice points to fit")
        n = len(pts)
        mk = sum(p[0] for p in pts) / n
        mv = sum(p[1] for p in pts) / n
        sxx = sum((p[0] - mk) ** 2 for p in pts)
        if sxx == 0:
            raise ValueError("degenerate lattice fit (single code)")
        a = sum((p[0] - mk) * (p[1] - mv) for p in pts) / sxx
        c = mv - a * mk
    b_int = c - math.floor(c / a) * a
    return a, b_int


def anchor_offset(a: float, b_int: float) -> tuple[float, int]:
    """Integer anchor: shift the lattice offset by whole steps so that
    RAIL_LO_V lies nearest to lattice point CODE_MIN (it sits 0.25 step below
    it). Returns (b, shift) with b = b_int + shift*a."""
    shift = round((RAIL_LO_V - CODE_MIN * a - b_int) / a)
    return b_int + shift * a, shift


def convert(values, a_b=None) -> dict:
    """Map float32 volts to 14-bit codes, or report why the shot does not conform.

    Returns {"ok": bool, "reason": str, "a", "b", "b_int", "shift", "codes": array('h')?, stats...}.
    """
    u = sorted(set(values))
    out: dict = {"ok": False, "distinct_values": len(u)}
    if any(not math.isfinite(x) for x in u):
        out["reason"] = "nonfinite"
        return out
    interior = [x for x in u if x != RAIL_LO_V and x != RAIL_HI_V]
    try:
        a, b_int = fit_lattice(interior) if a_b is None else a_b
    except ValueError as exc:
        out["reason"] = f"fit_failed {exc}"
        return out
    b, shift = anchor_offset(a, b_int)
    out.update({"a": a, "b": b, "b_int": b_int, "phase": b_int / a, "anchor_shift": shift})
    if abs(a / A_NOM - 1) > A_REL_TOL:
        out["reason"] = f"step_off_nominal a={a:.7e}"
        return out
    if abs(a / A_RAIL - 1) > A_RAIL_REL_TOL:
        out["reason"] = f"step_off_rail_gain a={a:.9e} a_rail={A_RAIL:.9e}"
        return out
    if abs(b_int / a - PHASE_NOM) > PHASE_TOL:
        out["reason"] = f"phase_mismatch {b_int / a:.5f}"
        return out
    rail_lo_f = (RAIL_LO_V - b) / a
    rail_hi_f = (RAIL_HI_V - b) / a
    if (round(rail_lo_f) != CODE_MIN or round(rail_hi_f) != CODE_MAX
            or abs(rail_lo_f - CODE_MIN - RAIL_FRAC) > RAIL_FRAC_TOL
            or abs(rail_hi_f - CODE_MAX - RAIL_FRAC) > RAIL_FRAC_TOL):
        out["reason"] = f"rail_anchor_mismatch lo={rail_lo_f:.4f} hi={rail_hi_f:.4f}"
        return out
    lut = {}
    max_res = 0.0
    for x in interior:
        f = (x - b) / a
        k = round(f)
        r = abs(f - k)
        if r > max_res:
            max_res = r
        if r > RES_MAX_STEPS:
            out["reason"] = f"off_lattice v={x!r} residual={r:.4g} steps"
            out["max_residual_steps"] = r
            return out
        if not CODE_MIN <= k <= CODE_MAX:
            out["reason"] = f"interior_code_out_of_range {k}"
            return out
        lut[x] = k
    if RAIL_LO_V in u:
        lut[RAIL_LO_V] = RAIL_LO_CODE
    if RAIL_HI_V in u:
        lut[RAIL_HI_V] = RAIL_HI_CODE
    if len(set(lut.values())) != len(u):
        out["reason"] = (f"not_bijective values={len(u)} codes={len(set(lut.values()))} "
                         "(rail and full-scale lattice value both present)")
        return out
    if len(u) < ACTIVITY_MIN_DISTINCT:
        out["reason"] = f"degenerate distinct={len(u)}"
        return out
    codes = array("h", (lut[x] for x in values))
    out.update({"ok": True, "reason": "ok", "codes": codes, "max_residual_steps": max_res,
                "rail_lo_count": sum(1 for x in values if x == RAIL_LO_V),
                "rail_hi_count": sum(1 for x in values if x == RAIL_HI_V)})
    return out


def ip_zarray_ok(z: dict) -> bool:
    comp = z.get("compressor") or {}
    return (z.get("zarr_format") == 2 and z.get("dtype") == "<f4" and z.get("shape") == [IP_NPTS]
            and z.get("chunks") == [IP_NPTS] and z.get("order") == "C" and z.get("filters") is None
            and z.get("fill_value") == "NaN" and comp.get("id") == "blosc"
            and comp.get("cname") == "lz4" and comp.get("shuffle") == 1)


def ip_attrs_ok(a: dict, shot: int) -> bool:
    return (a.get("name") == IP_SIGNAL and a.get("units") == "kA" and a.get("shot_id") == shot
            and a.get("shape") == [IP_NPTS])


def plasma_check(z: dict, attrs: dict, chunk: bytes, shot: int, pure_python: bool = False) -> tuple[bool, str, float | None]:
    """PLASMA PRESENT: amc/plasma_current layout/attrs as pinned and max finite Ip >= 100 kA.
    Returns (ok, reason, ip_max_ka)."""
    if not ip_zarray_ok(z):
        return False, "ip_layout_mismatch", None
    if not ip_attrs_ok(attrs, shot):
        return False, "ip_attrs_mismatch", None
    v = decode_values(chunk, IP_NPTS, pure_python=pure_python)
    fin = [x for x in v if math.isfinite(x)]
    if not fin:
        return False, "no_plasma ip_all_nonfinite", None
    m = max(fin)
    if m < IP_MIN_KA:
        return False, f"no_plasma ip_max_ka={m:.1f}", m
    return True, "ok", m


def median_low(seq) -> int | float:
    s = sorted(seq)
    return s[(len(s) - 1) // 2]


def value_code(x: float, a: float, b: float) -> int:
    """Code of one value under lattice (a, b); rails -> full-scale codes (monotone map)."""
    if x == RAIL_LO_V:
        return RAIL_LO_CODE
    if x == RAIL_HI_V:
        return RAIL_HI_CODE
    return round((x - b) / a)


def health_check(baseline_median_code: int) -> tuple[bool, str]:
    """CHANNEL HEALTH: median code of the first 20,000 samples within +/-500 of 0."""
    if abs(baseline_median_code) > BASELINE_MAX_ABS_CODE:
        return False, f"channel_fault baseline_median_code={baseline_median_code}"
    return True, "ok"


def selftest() -> None:
    """Synthetic round trip: codes -> float32 volts (archive model) -> codes,
    plus rejection of off-lattice, wrong-gain, wrong-phase and degenerate input."""
    import random
    rng = random.Random(20261223)
    a = A_RAIL * (1 - 3.5e-8)
    b = a * (PHASE_NOM - 78)
    codes = []
    c = 75
    for i in range(60000):
        c += rng.choice((-3, -1, 0, 0, 1, 3))
        if 20000 <= i < 20600:
            c += rng.randint(-2500, 2500)
        c = max(RAIL_LO_CODE, min(RAIL_HI_CODE, c))
        codes.append(c)
    # both saturation values present (full-scale codes come only from the rails)
    codes[100:102] = [CODE_MIN, CODE_MAX]

    def volts(k):
        if k == CODE_MIN:
            return RAIL_LO_V
        if k == CODE_MAX:
            return RAIL_HI_V
        return f32(a * k + b)

    v = array("f", (volts(k) for k in codes))
    r = convert(v)
    if not r["ok"] or list(r["codes"]) != codes:
        raise SystemExit(f"xmo selftest FAIL round trip: {r.get('reason')}")
    if r["anchor_shift"] != -78 or r["rail_lo_count"] < 1 or r["rail_hi_count"] < 1:
        raise SystemExit(f"xmo selftest FAIL anchor {r['anchor_shift']}")
    bad = {
        "off_lattice": array("f", list(v[:5000]) + [f32(a * 7.5 + b)]),
        "beyond_14bit": array("f", list(v[:5000]) + [f32(a * 8192 + b)]),
        "rail_and_full_scale_lattice_value": array("f", list(v[:5000]) + [RAIL_LO_V, f32(a * CODE_MIN + b)]),
        "wrong_gain": array("f", (f32(k * a * 1.002 + b) for k in codes if CODE_MIN <= k <= CODE_MAX)),
        "wrong_phase": array("f", (f32(a * (k + 0.3) + b) for k in codes if CODE_MIN <= k <= CODE_MAX)),
        "degenerate": array("f", (volts(k) for k in [70, 71, 72, 73] * 1000)),
        "nonfinite": array("f", list(v[:5000]) + [float("nan")]),
    }
    for name, vals in bad.items():
        if convert(vals)["ok"]:
            raise SystemExit(f"xmo selftest FAIL: {name} accepted")
    # admissibility helpers
    if median_low([5, 1, 3, 2]) != 2 or median_low([3, 1, 2]) != 2:
        raise SystemExit("xmo selftest FAIL median_low")
    if not health_check(-41)[0] or not health_check(500)[0] or health_check(3800)[0] or health_check(-501)[0]:
        raise SystemExit("xmo selftest FAIL health_check")
    if median_low(codes[:BASELINE_N]) != value_code(median_low(v[:BASELINE_N]), r["a"], r["b"]):
        raise SystemExit("xmo selftest FAIL monotone median mapping")
    print(f"xmo lattice selftest ok (round trip {len(codes)} codes incl. rails, {len(bad)} rejection cases, admissibility helpers)")


def listing_objects(prefix: str, path: str) -> dict | None:
    xml = open(path, encoding="utf-8").read()
    if "<IsTruncated>true</IsTruncated>" in xml:
        print("listing truncated", file=sys.stderr)
        return None
    found = {}
    for blk in re.findall(r"<Contents>(.*?)</Contents>", xml, flags=re.S):
        key = keys(blk, "Key")[0]
        if not key.startswith(prefix):
            continue
        found[key[len(prefix):]] = (int(keys(blk, "Size")[0]), keys(blk, "ETag")[0].strip('"'))
    return found


def emit_rows(kind_prefix: str, shot: str, found: dict, names: list[str], url_prefix: str) -> int:
    for name in names:
        size, etag = found[name]
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            print(f"non-md5 etag {name} {etag}", file=sys.stderr)
            return 1
        kind = f"{kind_prefix}meta" if name.startswith(".") else f"{kind_prefix}chunk"
        print(f"{kind}\t{shot}\t{name}\t{size}\t{etag}\t{url_prefix}{name}")
    return 0


def main() -> int:
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "selftest":
        selftest()
        return 0
    if cmd == "shots":
        out = set()
        for p in args:
            for k in keys(open(p, encoding="utf-8").read(), "Prefix"):
                m = re.fullmatch(r"level1/shots/(\d+)\.zarr/", k)
                if m:
                    out.add(int(m.group(1)))
        for s in sorted(out):
            print(s)
        return 0
    if cmd == "token":
        t = keys(open(args[0], encoding="utf-8").read(), "NextContinuationToken")
        if t:
            print(t[0])
        return 0
    if cmd == "range":
        print(RANGE_LO, RANGE_HI)
        return 0
    if cmd == "windows":
        elig = [int(x) for x in open(args[0], encoding="utf-8").read().split()]
        n = len(elig)
        for i in range(NBINS):
            lo, hi = (i * n) // NBINS, ((i + 1) * n) // NBINS
            print(i, *elig[lo:hi])
        return 0
    if cmd == "check-zarray":
        try:
            z = json.load(open(args[0], encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"zarray_unreadable {exc}")
            return 1
        if not zarray_ok(z):
            print(f"zarray_ineligible shape={z.get('shape')} chunks={z.get('chunks')} dtype={z.get('dtype')}")
            return 1
        print(z["shape"][0])
        return 0
    if cmd == "classify":
        # classify <range_shots.txt> <shots dir> <eligible out> <ineligible out>
        missing = with_xmo = 0
        with open(args[2], "w", encoding="utf-8") as ok, open(args[3], "w", encoding="utf-8") as bad:
            for shot in open(args[0], encoding="utf-8").read().split():
                d = os.path.join(args[1], shot)
                zp = os.path.join(d, "coil.zarray")
                if os.path.exists(zp) and os.path.getsize(zp) > 0:
                    with_xmo += 1
                    try:
                        z = json.load(open(zp, encoding="utf-8"))
                    except ValueError:
                        bad.write(f"{shot} zarray_unreadable\n")
                        continue
                    if zarray_ok(z):
                        ok.write(f"{shot} {z['shape'][0]}\n")
                    else:
                        bad.write(f"{shot} zarray_ineligible shape={z.get('shape')} chunks={z.get('chunks')} dtype={z.get('dtype')}\n")
                elif not os.path.exists(os.path.join(d, "no_xmo")):
                    missing += 1
        print(with_xmo, missing)
        return 0
    if cmd == "objects":
        shot, path = args
        prefix = f"level1/shots/{shot}.zarr/{SIGNAL}/"
        found = listing_objects(prefix, path)
        if found is None:
            return 1
        want = [".zarray", ".zattrs"] + [str(i) for i in range(NCHUNKS)]
        missing = [n for n in want if n not in found]
        unexpected = [n for n in found if n not in want and n != ".zmetadata"]
        if missing or unexpected:
            print(f"object set mismatch: missing={missing} unexpected={unexpected[:8]}", file=sys.stderr)
            return 1
        return emit_rows("", shot, found, want, f"{BASE}/{prefix}")
    if cmd == "time-objects":
        shot, path, zpath = args
        prefix = f"level1/shots/{shot}.zarr/xmo/time/"
        found = listing_objects(prefix, path)
        if found is None:
            return 1
        z = json.load(open(zpath, encoding="utf-8"))
        nt = z["shape"][0] // z["chunks"][0]
        want = [".zarray", "0", str(nt - 1)]
        if any(w not in found for w in want):
            print(f"time objects missing {want}", file=sys.stderr)
            return 1
        return emit_rows("time_", shot, found, want, f"{BASE}/{prefix}")
    if cmd == "ip-objects":
        shot, path = args
        prefix = f"level1/shots/{shot}.zarr/{IP_SIGNAL}/"
        found = listing_objects(prefix, path)
        if found is None:
            return 1
        want = [".zarray", ".zattrs", "0"]
        missing = [n for n in want if n not in found]
        unexpected = [n for n in found if n not in want and n != ".zmetadata"]
        if missing or unexpected:
            print(f"ip object set mismatch: missing={missing} unexpected={unexpected[:8]}", file=sys.stderr)
            return 1
        return emit_rows("ip_", shot, found, want, f"{BASE}/{prefix}")
    if cmd == "ip-check":
        zp, ap_, cp, shot = args
        ok, reason, m = plasma_check(json.load(open(zp, encoding="utf-8")), json.load(open(ap_, encoding="utf-8")),
                                     open(cp, "rb").read(), int(shot))
        if not ok:
            print(reason)
            return 1
        print(f"{m:.1f}")
        return 0
    if cmd == "biggest":
        best = None
        for line in open(args[0], encoding="utf-8"):
            kind, _shot, name, size, _md5, _url = line.rstrip("\n").split("\t")
            if kind == "chunk" and (best is None or int(size) > best[0]):
                best = (int(size), name)
        print(best[1])
        return 0
    if cmd == "check-attrs":
        a = json.load(open(args[0], encoding="utf-8"))
        if not attrs_ok(a, int(args[1]), int(args[2])):
            print(f"attrs_mismatch {json.dumps({k: a.get(k) for k in list(PINNED_ATTRS) + ['shot_id', 'shape']})}")
            return 1
        print(f"attrs_ok uuid={a.get('uuid')}")
        return 0
    if cmd == "time-check":
        zpath, c0, cl, n = args[0], args[1], args[2], int(args[3])
        z = json.load(open(zpath, encoding="utf-8"))
        if (z.get("dtype") != "<f8" or z.get("shape") != [n] or not z.get("chunks")
                or n % z["chunks"][0] or z.get("filters") is not None):
            print(f"time_layout_mismatch {z.get('dtype')} {z.get('shape')} {z.get('chunks')}")
            return 1
        ch = z["chunks"][0]
        vals = []
        for p in (c0, cl):
            raw, _h = blosc_lz4.decode(open(p, "rb").read())
            if len(raw) != ch * 8:
                print("time_chunk_size_mismatch")
                return 1
            vals.append(struct.unpack(f"<{ch}d", raw))
        first, last = vals
        steps = [first[i + 1] - first[i] for i in range(ch - 1)] + [last[i + 1] - last[i] for i in range(ch - 1)]
        if max(abs(s - DT_S) for s in steps) > 1e-9:
            print(f"dt_mismatch dt~{(first[-1] - first[0]) / (ch - 1):.4e}")
            return 1
        span = (last[-1] - first[0]) / (n - 1)
        if abs(span - DT_S) > 1e-12:
            print(f"dt_span_mismatch {span:.6e}")
            return 1
        print(f"{first[0]:.6f}\t{span:.4e}\t{last[-1]:.6f}")
        return 0
    if cmd == "probe":
        path, n, path0 = args[0], int(args[1]), args[2]
        v = decode_values(open(path, "rb").read(), n // NCHUNKS)
        r = convert(v)
        if not r["ok"]:
            print(f"probe_reject {r['reason']} distinct={r['distinct_values']}")
            return 1
        c = r["codes"]
        pmed = median_low(c)
        ok, reason = health_check(pmed)
        if not ok:
            print(f"probe_reject {reason} (probe chunk median)")
            return 1
        v0 = decode_values(open(path0, "rb").read(), n // NCHUNKS)
        base = value_code(median_low(v0[:BASELINE_N]), r["a"], r["b"])
        ok, reason = health_check(base)
        if not ok:
            print(f"probe_reject {reason}")
            return 1
        print(f"probe_ok distinct={r['distinct_values']} codes={min(c)}..{max(c)} a={r['a']:.9e} "
              f"phase={r['phase']:.5f} shift={r['anchor_shift']} maxres={r['max_residual_steps']:.2e} "
              f"probe_median={pmed} baseline_median={base}")
        return 0
    raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    sys.exit(main())
