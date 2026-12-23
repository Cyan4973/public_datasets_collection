#!/usr/bin/env python3
"""Pure-stdlib reader for UNC/Venton-lab HDCV acquisition files (.hdcv).

No public specification exists; the layout below was reverse-engineered from
the UVA Dataverse doi:10.18130/V3/CSSH1Y files (LabVIEW flattened data, all
big-endian):

  0x00  i32 9990, i32 65, i32 ?, i32 ?, f64 0.1, f64 1e-5, ... (fixed preamble)
  0x41  u32 L, then L bytes of INI-style text config ([Core Cluster] ...)
  cfg_end   u32 n_waveforms (= 3)
  per waveform (LabVIEW waveform flatten):
            16-byte t0, f64 dt (= 1e-5), u32 n (= 10000), n x f32 Y,
            then a flattened variant attribute block; waveform 0 is the
            applied triangle (-0.4 .. +1.3 V) and carries the attribute
            'RealPoints' = i32 850; waveforms 1 and 2 are all-zero.
  dims      u32 n_scans, u32 1, u32 850
  data      n_scans x 850 f32 working-electrode current (nA), scan-major,
            running exactly to end of file.

The waveform walk uses the dt marker, the 'RealPoints' attribute is checked
explicitly, and the dims triple is accepted only if it is unique and its
payload ends exactly at EOF, so a trailing auxiliary block would be rejected
rather than silently mis-parsed.
"""
from __future__ import annotations

import math
import re
import struct

MAGIC = (9990, 65)
CFG_LEN_OFFSET = 0x41
DT_MARKER = struct.pack(">d", 1e-5)
POINTS_PER_SCAN = 850
SCAN_BYTES = POINTS_PER_SCAN * 4
DIMS_BYTES = 12
N_WAVEFORMS = 3
WAVEFORM_POINTS = 10000
# Observed distance from config end to the dims triple (3 waveforms + attributes).
WAVEFORM_SECTION_BYTES = 120273
NOMINAL_STEP_NA = 0.32223299  # Analog-in-0 gain 1000 DAQ lattice step (nA/code)
# DAQ scaling polynomial current_nA = sum(CAL_POLY[j] * code**j) for the
# Analog-in-0 gain-1000 channel.  The stored floats are NOT a pure affine image
# of the codes: a linear fit leaves a smooth cubic residual of up to ~0.011 code
# at |code| ~ 14000 (NI-DAQ style calibration polynomial).  These coefficients
# were fitted once by least squares on all 29,497 distinct (code, value) pairs
# of the 192 pinned files (codes -14514..15293); every value of every file then
# sits within 0.00076 code (float32 rounding) of its lattice point.  Pinning the
# polynomial makes the codes absolute and consistent across files.
CAL_POLY = (
    0.07110841831474085,
    0.3222329302722376,
    -4.9235537379052435e-12,
    2.713123882687501e-15,
)
REQUIRED_CONFIG = {
    "SampRate": ("num", 100000.0),
    "CVF": ("num", 10.0),
    "Wavespecs 0.Waveform Type": ("str", "Triangle"),
    "Wavespecs 0.V1": ("num", -0.4),
    "Wavespecs 0.V2": ("num", 1.3),
    "Wavespecs 0.Data points per scan": ("num", 850.0),
    "Wavespecs 0.Scan rate": ("num", 400.0),
    "Analog in.<size(s)>": ("num", 1.0),
    "Analog in 0.Gain": ("num", 1000.0),
}


class HdcvError(ValueError):
    pass


def _u32(buf: bytes, pos: int) -> int:
    if pos < 0 or pos + 4 > len(buf):
        raise HdcvError(f"u32 read out of range at {pos}")
    return struct.unpack_from(">I", buf, pos)[0]


def parse_config_block(buf: bytes) -> tuple[str, int]:
    """Return (config text, offset just past the config block)."""
    if len(buf) < CFG_LEN_OFFSET + 4:
        raise HdcvError("file shorter than preamble")
    if struct.unpack_from(">2i", buf, 0) != MAGIC:
        raise HdcvError(f"bad preamble {struct.unpack_from('>2i', buf, 0)}")
    n = _u32(buf, CFG_LEN_OFFSET)
    start = CFG_LEN_OFFSET + 4
    if not 100 <= n <= 1_000_000 or start + n > len(buf):
        raise HdcvError(f"implausible config length {n}")
    text = buf[start : start + n].decode("latin-1")
    if "[Core Cluster]" not in text or "[Setup Cluster]" not in text:
        raise HdcvError("config block lacks [Core Cluster]/[Setup Cluster]")
    return text, start + n


def parse_ini(text: str) -> dict[str, str]:
    return dict(re.findall(r'^(.*?) = "(.*)"\r?$', text, re.M))


def config_problems(cfg: dict[str, str]) -> list[str]:
    problems = []
    for key, (kind, want) in REQUIRED_CONFIG.items():
        got = cfg.get(key)
        if got is None:
            problems.append(f"{key} missing")
        elif kind == "str":
            if got.strip() != want:
                problems.append(f"{key}={got!r}")
        else:
            try:
                ok = abs(float(got) - want) <= 1e-6 * max(1.0, abs(want))
            except ValueError:
                ok = False
            if not ok:
                problems.append(f"{key}={got!r}")
    return problems


def locate(buf: bytes) -> dict:
    """Walk the structure and return config, scan count, and data offset."""
    text, cfg_end = parse_config_block(buf)
    cfg = parse_ini(text)
    pos = cfg_end
    if _u32(buf, pos) != N_WAVEFORMS:
        raise HdcvError(f"expected {N_WAVEFORMS} waveforms, got {_u32(buf, pos)}")
    pos += 4
    waves = []
    for i in range(N_WAVEFORMS):
        j = buf.find(DT_MARKER, pos, pos + 96)
        if j < 0:
            raise HdcvError(f"waveform {i}: dt marker not found after {pos}")
        n = _u32(buf, j + 8)
        if n != WAVEFORM_POINTS:
            raise HdcvError(f"waveform {i}: unexpected point count {n}")
        data = j + 12
        end = data + 4 * n
        if end > len(buf):
            raise HdcvError(f"waveform {i}: truncated")
        waves.append((data, end))
        pos = end
    # Waveform 0 is the applied triangle; check its range and the RealPoints attribute.
    w0 = struct.unpack_from(f">{WAVEFORM_POINTS}f", buf, waves[0][0])
    if abs(min(w0) + 0.4) > 1e-5 or abs(max(w0) - 1.3) > 1e-5:
        raise HdcvError(f"applied waveform range {min(w0)}..{max(w0)} is not -0.4..1.3 V")
    rp = buf.find(b"\x00\x00\x00\x0aRealPoints", waves[0][1], waves[1][0])
    if rp < 0:
        raise HdcvError("RealPoints attribute not found after applied waveform")
    real_points = _u32(buf, rp + 14 + 17)
    if real_points != POINTS_PER_SCAN:
        raise HdcvError(f"RealPoints={real_points}, expected {POINTS_PER_SCAN}")
    # Dims triple (n_scans, 1, 850) whose payload ends exactly at EOF.
    candidates = []
    lim = min(len(buf) - DIMS_BYTES, waves[-1][1] + 4096)
    for p in range(waves[-1][1], lim + 1):
        if buf[p + 4 : p + 12] != b"\x00\x00\x00\x01\x00\x00\x03\x52":
            continue
        ns = _u32(buf, p)
        if ns >= 1 and p + DIMS_BYTES + ns * SCAN_BYTES == len(buf):
            candidates.append((p, ns))
    if len(candidates) != 1:
        raise HdcvError(f"expected one dims triple ending at EOF, found {candidates}")
    dims_pos, n_scans = candidates[0]
    return {
        "config": cfg,
        "cfg_end": cfg_end,
        "n_scans": n_scans,
        "data_offset": dims_pos + DIMS_BYTES,
        "waveform_section_bytes": dims_pos - cfg_end,
        "trailing_bytes": len(buf) - (dims_pos + DIMS_BYTES + n_scans * SCAN_BYTES),
    }


def read_current(buf: bytes, info: dict) -> tuple[float, ...]:
    n = info["n_scans"] * POINTS_PER_SCAN
    values = struct.unpack_from(f">{n}f", buf, info["data_offset"])
    return values


def fit_lattice(uniq: list[float]) -> tuple[float, float]:
    """Fit value = (code + phi) * step over sorted unique values; phi in [-0.5, 0.5)."""
    if len(uniq) < 3:
        raise HdcvError("too few distinct values to fit a lattice")
    lo, hi = uniq[0], uniq[-1]
    k = round((hi - lo) / NOMINAL_STEP_NA)
    if k < 2:
        raise HdcvError("degenerate value span")
    step0 = (hi - lo) / k
    cs = [round((x - lo) / step0) for x in uniq]
    n = len(uniq)
    mx = sum(cs) / n
    my = sum(uniq) / n
    sxx = sum((c - mx) ** 2 for c in cs)
    sxy = sum((c - mx) * (y - my) for c, y in zip(cs, uniq))
    step = sxy / sxx
    if abs(step / NOMINAL_STEP_NA - 1.0) > 1e-4:
        raise HdcvError(f"fitted step {step!r} deviates from nominal {NOMINAL_STEP_NA}")
    # intercept = value at relative code 0; phi = its fractional lattice
    # position, i.e. the sub-code offset of the zero-current point, in [-0.5, 0.5)
    intercept = my - step * mx
    a = intercept / step
    phi = a - math.floor(a + 0.5)
    return step, phi


def cal_value(code: float, poly: tuple[float, ...] = CAL_POLY) -> float:
    return sum(c * code**j for j, c in enumerate(poly))


def cal_slope(code: float, poly: tuple[float, ...] = CAL_POLY) -> float:
    return sum(j * c * code ** (j - 1) for j, c in enumerate(poly) if j)


def quantize_poly(uniq: list[float], poly: tuple[float, ...] = CAL_POLY) -> tuple[dict[float, int], float]:
    """Invert the calibration polynomial for each distinct value.

    Returns (value -> int16 code map, max residual in codes), where the residual
    is |value - P(code)| / P'(code).  The map is checked to be strictly
    increasing (one code per value, no collisions).
    """
    mapping: dict[float, int] = {}
    worst = 0.0
    prev = None
    for x in uniq:
        y = (x - poly[0]) / poly[1]
        for _ in range(4):
            y -= (cal_value(y, poly) - x) / cal_slope(y, poly)
        c = math.floor(y + 0.5)
        r = abs(x - cal_value(c, poly)) / cal_slope(c, poly)
        if r > worst:
            worst = r
        if not -32768 <= c <= 32767:
            raise HdcvError(f"code {c} for value {x} does not fit int16")
        if prev is not None and c <= prev:
            raise HdcvError(f"code collision/non-monotonic map at value {x}")
        prev = c
        mapping[x] = c
    return mapping, worst


def quantize_map(uniq: list[float], step: float, phi: float) -> tuple[dict[float, int], float]:
    """Map each distinct value to its int16 code; return (map, max residual in codes)."""
    mapping: dict[float, int] = {}
    worst = 0.0
    for x in uniq:
        y = x / step - phi
        c = math.floor(y + 0.5)
        r = abs(y - c)
        if r > worst:
            worst = r
        if not -32768 <= c <= 32767:
            raise HdcvError(f"code {c} for value {x} does not fit int16")
        mapping[x] = c
    return mapping, worst
