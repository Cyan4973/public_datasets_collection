#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the current-clamp decode path and value policy.

Builds a tiny DANDI:001261-like NWB/HDF5 file byte by byte (superblock v0, v1 object headers
with a continuation block, symbol-table groups with a two-level root B-tree) whose
/acquisition holds two CurrentClampSeries sweeps (contiguous unfiltered float64 `data`,
unit 'volts', conversion 1.0, offset 0.0, resolution -1.0, plus a scalar `starting_time` with
rate 10000.0 and unit 'seconds', as in the real files) and one decoy TimeSeries that must be
skipped. The byte-level writer helpers are imported (not copied) from the accepted recipe's
synthetic test, datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64/scripts/selftest.py.

The sweeps mimic real step-current responses on a slightly non-affine digitizer lattice
(level spacing 3.22038e-6 V drifting by about 3e-5 relative across the range, as observed).
cc.read_file_layout and verify_cc.walk must locate the same spans; cc.stats/cc.exclusion and
verify_cc.policy must accept the clean sweeps and agree on every statistic; every corrupted
variant must be rejected structurally (chunked, filtered, float32 dtype, rank 2, unit,
conversion, offset, no CurrentClampSeries at all) or by both value policies (rate, short,
NaN, +Inf, float32-exact 2^-15 V lattice, 10x coarser lattice, 3.2236e-6 V lattice,
0.1/2^15 V lattice, constant, mostly constant, out of range, unquantized, off-lattice jitter).
"""

from __future__ import annotations

import importlib.util
import math
import random
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import cc as C  # noqa: E402
import verify_cc as V  # noqa: E402

H = C.H
_spec = importlib.util.spec_from_file_location("openscope_wheel_selftest", C.READER_DIR / "selftest.py")
B = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(B)

ROWS = 20_000
STEP = 3.22038e-6
CURV = -1.7e-15        # v(k) = STEP*k + CURV*k^2 + BASE: spacing drifts by ~3e-5 relative over the range
BASE = -0.1


def level(k: int, step: float = STEP, curv: float = CURV) -> float:
    return BASE + step * k + curv * k * k


def synthetic_codes(seed: int, rows: int = ROWS) -> list[int]:
    """Rest at about -65 mV, a current step (hyperpolarizing or depolarizing with spikes), recovery."""
    rng = random.Random(seed)
    rest = round((0.035) / STEP)            # -65 mV
    amp = -4000 if seed % 2 else 3000      # odd seeds hyperpolarize, even seeds depolarize and spike
    codes, v = [], float(rest)
    for i in range(rows):
        target = rest + (amp if 4000 <= i < 14000 else 0)
        v += (target - v) / 200.0
        c = round(v + rng.gauss(0, 3))
        if amp > 0 and 4000 <= i < 14000 and i % 900 < 12:   # crude action potential
            c += round(28000 * math.sin(math.pi * (i % 900) / 12))
        codes.append(c)
    return codes


def sweep_values(seed: int, mutate: str) -> list[float]:
    codes = synthetic_codes(seed)
    if mutate == "short":
        codes = codes[:5000]
    if mutate == "dyadic":           # widened float32 on a 2^-15 V lattice
        return [round(level(c) * 32768 / 10) * 10 / 32768 for c in codes]
    if mutate == "coarse10":
        return [level(c // 10, 10 * STEP, 0.0) for c in codes]
    if mutate == "lattice32236":
        return [level(c, 3.22357e-6, 0.0) for c in codes]
    if mutate == "lattice30518":
        return [BASE + c * (0.1 / 32768) for c in codes]
    if mutate == "constant":
        return [level(codes[0])] * len(codes)
    if mutate == "mostly_constant":
        return [level(c) if i % 3 == 0 else level(100) for i, c in enumerate(codes)]
    if mutate == "unquantized":
        rng = random.Random(seed)
        return [level(c) + rng.uniform(-1, 1) * STEP for c in codes]
    values = [level(c) for c in codes]
    if mutate == "off_lattice":
        for i in range(0, len(values), 997):
            values[i] += 0.37 * STEP
    if mutate == "out_of_range":
        values[100] = 1.0
    if mutate == "nan":
        values[7] = math.nan
    if mutate == "inf":
        values[7] = math.inf
    return values


def make_file(mutate: str = "") -> tuple[bytes, list[bytes]]:
    w = B.Writer()
    heap = B.GlobalHeap(w, ["CurrentClampSeries", "TimeSeries", "responses to current steps", "no comments",
                            "core", "volts", "V", "seconds", "NWBFile"])
    vstr = lambda name, text: B.attribute(name, B.VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: B.attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    sweeps, raws = [], []
    for number in (1, 2):
        values = sweep_values(number, mutate if number == 2 else "")
        raw = struct.pack(f"<{len(values)}d", *values)
        raws.append(raw)
        rows = len(values)
        attrs = [vstr("unit", "V" if mutate == "unit" else "volts"),
                 f64("conversion", 0.5 if mutate == "conversion" else 1.0), f64("resolution", -1.0),
                 f64("offset", 0.01 if mutate == "offset" else 0.0)]
        if mutate == "f32_dtype":
            data = B.dataset(w, struct.pack(f"<{rows}f", *values), (rows,), 4, B.F32LE, attrs, split=2)
        elif mutate == "rank2":
            data = B.dataset(w, raw, (rows // 2, 2), 8, H.H5T_IEEE_F64LE, attrs, split=2)
        else:
            data = B.dataset(w, raw, (rows,), 8, H.H5T_IEEE_F64LE, attrs, split=2,
                             chunked=mutate == "chunked", filtered=mutate == "filtered")
        start = B.dataset(w, struct.pack("<d", 0.0), (), 8, H.H5T_IEEE_F64LE,
                          [f64("rate", 20000.0 if mutate == "rate" and number == 2 else C.RATE_HZ),
                           vstr("unit", "seconds")])
        gain = B.dataset(w, struct.pack("<d", 1.0), (), 8, H.H5T_IEEE_F64LE, [])
        kind = "TimeSeries" if mutate == "no_ccs" else "CurrentClampSeries"
        sweeps.append((f"constant_response_{number:03d}",
                       B.group_header(w, [("data", data), ("gain", gain), ("starting_time", start)],
                                      [vstr("comments", "no comments"),
                                       vstr("description", "responses to current steps"),
                                       vstr("namespace", "core"), vstr("neurodata_type", kind)])))
    decoy_data = B.dataset(w, struct.pack("<3d", 1.0, 2.0, 3.0), (3,), 8, H.H5T_IEEE_F64LE, [vstr("unit", "V")])
    decoy = B.group_header(w, [("data", decoy_data)], [vstr("namespace", "core"), vstr("neurodata_type", "TimeSeries")])
    acquisition = B.group_header(w, sweeps + [("decoy_timeseries", decoy)])
    empty = B.group_header(w, [("placeholder", decoy_data)])
    root_btree, root_heap = B.group(w, [("acquisition", acquisition), ("analysis", empty),
                                        ("general", empty), ("stimulus", empty)], two_level=True)
    root = B.object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap)),
                               (H.MSG_ATTRIBUTE, vstr("neurodata_type", "NWBFile"))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, B.UNDEF, len(w.buf), B.UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), raws


def fail(msg: str) -> None:
    raise SystemExit(f"selftest FAILED: {msg}")


def decode_both(payload: bytes):
    layouts, skipped = C.read_file_layout(H.H5File(payload, len(payload)))
    return layouts, skipped, V.walk(payload)


def main() -> int:
    payload, raws = make_file()
    layouts, skipped, walked = decode_both(payload)
    if skipped != ["decoy_timeseries"]:
        fail(f"decoy not skipped: {skipped}")
    if [(l["sweep"], l["data_address"], l["rows"], l["rate"], l["starting_time_unit"]) for l in layouts] != walked:
        fail(f"layouts {layouts} vs verify walk {walked}")
    for lay, raw in zip(layouts, raws):
        span = payload[lay["data_address"]: lay["data_address"] + lay["data_bytes"]]
        if span != raw:
            fail("located span differs from the synthetic float64 bytes")
        st = C.stats(span)
        reason = C.exclusion(lay, st)
        vreason, vst = V.policy(span, lay["rate"], lay["starting_time_unit"])
        if reason or vreason:
            fail(f"clean sweep rejected: {reason!r} / {vreason!r}")
        for key in ("value_count", "distinct_values", "min", "max", "top_count", "float32_exact_values",
                    "nearest_gap", "median_unit_gap"):
            if st[key] != vst[key]:
                fail(f"{key}: cc {st[key]!r} vs verify {vst[key]!r}")
        print(f"selftest decode_ok {lay['sweep']} rows={st['value_count']} distinct={st['distinct_values']} "
              f"range={st['min']:.5f}..{st['max']:.5f} gap={st['nearest_gap']:.7e}/{st['median_unit_gap']:.7e} "
              f"dev={st['lattice_dev']:.2g}")

    for case in ("chunked", "filtered", "f32_dtype", "rank2", "unit", "conversion", "offset", "no_ccs"):
        bad, _ = make_file(case)
        for name, fn in (("cc", lambda p: C.read_file_layout(H.H5File(p, len(p)))), ("verify", V.walk)):
            try:
                fn(bad)
            except ValueError:
                pass
            else:
                fail(f"{name} accepted structural case {case}")
    for case in ("rate", "short", "nan", "inf", "dyadic", "coarse10", "lattice32236", "lattice30518", "constant",
                 "mostly_constant", "out_of_range", "unquantized", "off_lattice"):
        bad, bad_raws = make_file(case)
        layouts, _, walked = decode_both(bad)
        lay = layouts[1]
        r1 = C.exclusion(lay, C.stats(bad_raws[1]))
        r2, _ = V.policy(bad_raws[1], walked[1][3], walked[1][4])
        if not r1 or not r2:
            fail(f"value case {case} accepted: cc={r1!r} verify={r2!r}")
        if C.exclusion(layouts[0], C.stats(bad_raws[0])):
            fail(f"value case {case}: clean first sweep rejected")
    for case, bad in (("bad_eof", payload + b"\0" * 8), ("bad_signature", b"\0" + payload[1:])):
        try:
            H.H5File(bad, len(bad))
        except ValueError:
            pass
        else:
            fail(f"reader accepted {case}")
    print("selftest ok: 8 structural and 13 value-policy corruptions rejected by both decoders")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
