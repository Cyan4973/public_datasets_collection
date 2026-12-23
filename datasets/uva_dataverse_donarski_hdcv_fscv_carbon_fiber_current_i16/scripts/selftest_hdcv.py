#!/usr/bin/env python3
"""Synthetic self-test of hdcv.py: build flattened .hdcv-like files and check
the structural walk, lattice fit, int16 code recovery, and rejection paths.

The structural gap bytes are the literal bytes observed between sections of
a real file (datafile 115550); config text and the current payload are
synthetic. Run: python3 -I selftest_hdcv.py
"""
from __future__ import annotations

import math
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hdcv  # noqa: E402

PRE = bytes.fromhex(
    "00002706000000410001e1ca000000013fb999999999999a3ee4f8b588e368f1"
    "000000000000000100000000020000000000000000000000010000000000000000"
)
C2W = bytes.fromhex("0000000300000000000000000000000000000000")
G01 = bytes.fromhex(
    "00000000000000000012008004000000010004000000010000000000010000000a5265616c506f696e7473"
    "12008004000000010005000300000100000000035200000000000000000000000000000000000000"
)
G12 = bytes.fromhex(
    "00000000000000000012008004000000010004000000010000000000010000000a5265616c506f696e7473"
    "12008004000000010005000300000100000000000000000000000000000000000000000000000000"
)
G2D = bytes.fromhex(
    "00000000000000000012008004000000010004000000010000000000000000000100000000e50ad8e700000001477beefd"
)
DT = struct.pack(">d", 1e-5)


def config(gain: int = 1000) -> bytes:
    text = (
        "\r\nTue, Oct 7, 2025 10:49 AM\r\n[Core Cluster]\n"
        'SampRate = "100000.000000"\nCVF = "10.000000"\n\n[Setup Cluster]\n'
        'Wavespecs.<size(s)> = "2"\nWavespecs 0.Waveform Type = "Triangle"\n'
        'Wavespecs 0.V1 = "-0.400000"\nWavespecs 0.V2 = "1.300000"\n'
        'Wavespecs 0.Data points per scan = "850"\nWavespecs 0.Scan rate = "400.000000"\n'
        f'Analog in.<size(s)> = "1"\nAnalog in 0.Gain = "{gain}"\nAnalog in 1.Gain = "200"\n'
        '\n[Experiment control cluster]\nRun duration = "30.000000"\n'
    ).encode("latin-1")
    text += b" " * 200  # parse_config_block requires >= 100 bytes
    return struct.pack(">I", len(text)) + text


def triangle() -> list[float]:
    up = [-0.4 + 0.004 * i for i in range(425)]
    down = [1.3 - 0.004 * i for i in range(425)]
    return up + down + [-0.4] * (10000 - 850)


def waveform(values: list[float]) -> bytes:
    return DT + struct.pack(">I", len(values)) + struct.pack(f">{len(values)}f", *values)


def make_file(codes: list[int], n_scans: int, step: float, phi: float, gain: int = 1000, trailing: bytes = b"", poly=None) -> bytes:
    body = PRE + config(gain) + C2W + waveform(triangle()) + G01 + waveform([0.0] * 10000) + G12
    body += waveform([0.0] * 10000) + G2D + struct.pack(">III", n_scans, 1, 850)
    if poly is not None:
        vals = [hdcv.cal_value(c, poly) for c in codes]
    else:
        vals = [(c + phi) * step for c in codes]
    body += struct.pack(f">{len(vals)}f", *vals)
    return body + trailing


def expect_error(fn, label: str) -> None:
    try:
        fn()
    except hdcv.HdcvError as exc:
        print(f"ok reject {label}: {exc}")
        return
    raise SystemExit(f"FAIL: {label} was not rejected")


def main() -> None:
    rng = random.Random(1234)
    n_scans = 7
    codes = []
    for s in range(n_scans):
        for i in range(850):
            base = 4000 * math.sin(2 * math.pi * i / 850) + 20 * s
            codes.append(int(round(base + rng.gauss(0, 3))))
    codes[5] = -31000
    codes[6] = 32000
    # Calibration-polynomial round trip (the production path), including codes
    # near the int16 extremes where the cubic term is ~0.25 code.
    buf = make_file(codes, n_scans, 0.0, 0.0, poly=hdcv.CAL_POLY)
    info = hdcv.locate(buf)
    vals = hdcv.read_current(buf, info)
    uniq = sorted(set(vals))
    mapping, worst = hdcv.quantize_poly(uniq)
    assert [mapping[v] for v in vals] == codes, "poly code mismatch"
    assert worst < 0.01, worst
    print(f"ok polynomial roundtrip worst={worst:.5f} codes={min(codes)}..{max(codes)}")
    # A pure affine lattice (no cubic term) must NOT pass the polynomial model at large |code|.
    lin = make_file(codes, n_scans, hdcv.CAL_POLY[1], hdcv.CAL_POLY[0] / hdcv.CAL_POLY[1])
    li = hdcv.locate(lin)
    _, worst_lin = hdcv.quantize_poly(sorted(set(hdcv.read_current(lin, li))))
    assert worst_lin > 0.05, worst_lin
    print(f"ok affine lattice rejected by polynomial model (residual {worst_lin:.3f} code)")
    # Half-code offset must be rejected.
    for frac in (0.5, 0.3):
        shifted = tuple([hdcv.CAL_POLY[0] + frac * hdcv.CAL_POLY[1]] + list(hdcv.CAL_POLY[1:]))
        try:
            _, worst_s = hdcv.quantize_poly(sorted(set(hdcv.read_current(make_file(codes, n_scans, 0, 0, poly=shifted), info))))
        except hdcv.HdcvError as exc:
            print(f"ok {frac}-code offset rejected: {exc}")
            continue
        assert worst_s > 0.25, worst_s
        print(f"ok {frac}-code offset rejected (residual {worst_s:.3f} code)")
    for phi in (0.2206, -0.43, 0.0):
        buf = make_file(codes, n_scans, hdcv.NOMINAL_STEP_NA, phi)
        info = hdcv.locate(buf)
        assert info["n_scans"] == n_scans and info["trailing_bytes"] == 0, info
        assert not hdcv.config_problems(info["config"]), hdcv.config_problems(info["config"])
        vals = hdcv.read_current(buf, info)
        uniq = sorted(set(vals))
        step, fphi = hdcv.fit_lattice(uniq)
        mapping, worst = hdcv.quantize_map(uniq, step, fphi)
        out = [mapping[v] for v in vals]
        assert out == codes, f"code mismatch at phi={phi}"
        assert worst < 0.01, worst
        print(f"ok roundtrip phi={phi} fitted_phi={fphi:.6f} step={step:.9f} worst={worst:.5f}")
    good = make_file(codes, n_scans, hdcv.NOMINAL_STEP_NA, 0.2206)
    expect_error(lambda: hdcv.locate(good + b"\x00" * 64), "trailing 64-byte block")
    expect_error(lambda: hdcv.locate(good[:-4]), "partial final scan")
    expect_error(lambda: hdcv.locate(b"\x00" * 100), "bad preamble")
    bad_gain = make_file(codes, n_scans, hdcv.NOMINAL_STEP_NA, 0.0, gain=200)
    probs = hdcv.config_problems(hdcv.locate(bad_gain)["config"])
    assert probs and "Gain" in probs[0], probs
    print(f"ok config filter rejects gain 200: {probs}")
    # Off-lattice values must produce a large residual
    noisy = [(c + 0.2206) * hdcv.NOMINAL_STEP_NA + rng.uniform(-0.1, 0.1) for c in codes]
    uniq = sorted(set(struct.unpack(f">{len(noisy)}f", struct.pack(f">{len(noisy)}f", *noisy))))
    step, phi = hdcv.fit_lattice(uniq)
    _, worst = hdcv.quantize_map(uniq, step, phi)
    assert worst > 0.1, worst
    try:
        _, worst_p = hdcv.quantize_poly(uniq)
        assert worst_p > 0.1, worst_p
    except hdcv.HdcvError as exc:
        print(f"ok polynomial model rejects off-lattice data: {exc}")
    print(f"ok off-lattice data shows residual {worst:.3f} code")
    # Wrong gain lattice (step 0.06441) must fail the step check or residual
    try:
        uniq = sorted(set((c + 0.1) * 0.06441 for c in codes))
        step, phi = hdcv.fit_lattice(uniq)
        _, worst = hdcv.quantize_map(uniq, step, phi)
        assert worst > 0.01, worst
        print(f"ok gain-200 lattice shows residual {worst:.3f}")
    except hdcv.HdcvError as exc:
        print(f"ok reject gain-200 lattice: {exc}")
    print("selftest passed")


if __name__ == "__main__":
    main()
