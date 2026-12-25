#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the PSC decode path and value policy.

Builds a small DANDI:001752-like NWB/HDF5 file byte by byte (superblock v0, v1
object headers with a continuation block, symbol-table groups with a two-level
root B-tree) holding /acquisition/VoltageClampSeries with a contiguous
unfiltered float64 `data` (unit 'amperes', conversion 1.0, offset 0.0,
resolution 1000.0), an `electrode` soft link, a scalar `gain` and a scalar
`starting_time` (rate 1000.0, unit 'second'), plus a decoy
/stimulus/presentation/VoltageClampStimulusSeries holding the 3-value command
waveform, as in the real files. The byte-level HDF5 writer helpers are
imported (not copied) from the accepted recipe's synthetic test,
datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64/scripts/selftest.py.

The signal is a lattice-exact PSC-like trace v = (k + PHASE) * STEP A (noisy
holding-current baseline with fast-rise / exponential-decay events). psc.read_layout
and verify_psc.walk must locate the same span (and never the stimulus decoy),
both value policies must accept it with the same statistics and step, and
every corrupted variant must be rejected: structurally (chunked, filtered,
float32, rank 2, unit, conversion, offset, an extra acquisition series, a
missing starting_time) or by both value policies (short, NaN, +Inf, an
off-lattice float trace like the sub-Mfa250904 files, 2% of values jittered off
the lattice, a dyadic float32-exact lattice, constant, mostly constant, beyond
+-100 nA). An outward (IPSC-like, positive) trace on another step must be
accepted by both.
"""

from __future__ import annotations

import importlib.util
import math
import random
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # never leave caches in the imported reader's recipe directory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import psc as S  # noqa: E402
import verify_psc as V  # noqa: E402

H = S.H
_spec = importlib.util.spec_from_file_location("openscope_wheel_selftest", S.READER_DIR / "selftest.py")
B = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(B)

ROWS = 120_000
STEP = 2.143936980207943e-15
PHASE = 0.6347


def synthetic_codes(rows: int = ROWS, base: int = -9000, sign: int = -1, seed: int = 1752) -> list[int]:
    rng = random.Random(seed)
    codes, event = [], 0.0
    for i in range(rows):
        if rng.random() < 0.002:
            event += rng.uniform(300, 3000)
        event *= 0.97
        codes.append(base + round(sign * event + rng.gauss(0, 60) + 200 * math.sin(i / 9000)))
    return codes


def synthetic_values(mutate: str) -> list[float]:
    rows = 50_000 if mutate == "short" else ROWS
    step = STEP
    if mutate == "outward":
        codes, step = synthetic_codes(rows, base=40000, sign=1, seed=7), 1.17e-14
    else:
        codes = synthetic_codes(rows)
    if mutate == "constant":
        codes = [-9000] * rows
    if mutate == "mostly_constant":
        codes = [-9000 if i % 10 else c for i, c in enumerate(codes)]
    if mutate == "dyadic":
        return [c * 2.0 ** -48 for c in codes]
    if mutate == "off_lattice":
        rng = random.Random(250904)
        return [(c + PHASE) * step + rng.gauss(0, 1e-15) for c in codes]
    values = [(c + PHASE) * step for c in codes]
    if mutate == "jitter":
        rng = random.Random(3)
        values = [v + 0.37 * step if rng.random() < 0.02 else v for v in values]
    if mutate == "out_of_range":
        values = [v + 2e-7 for v in values]
    if mutate == "nan":
        values[5] = math.nan
    if mutate == "inf":
        values[5] = math.inf
    return values


def make_file(mutate: str = "") -> tuple[bytes, bytes]:
    values = synthetic_values(mutate)
    raw = struct.pack(f"<{len(values)}d", *values)
    rows = len(values)
    w = B.Writer()
    heap = B.GlobalHeap(w, ["VoltageClampSeries", "VoltageClampStimulusSeries", "no description", "core",
                            "amperes", "volts", "second", "NWBFile"])
    vstr = lambda name, text: B.attribute(name, B.VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: B.attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    data_attrs = [vstr("unit", "volts" if mutate == "unit" else "amperes"),
                  f64("conversion", 1e-12 if mutate == "conversion" else 1.0),
                  f64("offset", 1e-12 if mutate == "offset" else 0.0), f64("resolution", 1000.0)]
    if mutate == "f32_dtype":
        data = B.dataset(w, struct.pack(f"<{rows}f", *values), (rows,), 4, B.F32LE, data_attrs, split=2)
    elif mutate == "rank2":
        data = B.dataset(w, raw, (rows // 2, 2), 8, H.H5T_IEEE_F64LE, data_attrs, split=2)
    else:
        data = B.dataset(w, raw, (rows,), 8, H.H5T_IEEE_F64LE, data_attrs, split=2,
                         chunked=mutate == "chunked", filtered=mutate == "filtered")
    start = B.dataset(w, struct.pack("<d", 0.0), (), 8, H.H5T_IEEE_F64LE,
                      [f64("rate", 1000.0), vstr("unit", "second")])
    gain = B.dataset(w, struct.pack("<d", 1.0), (), 8, H.H5T_IEEE_F64LE, [])
    members = [("data", data), ("electrode", "/general/intracellular_ephys/electrode"), ("gain", gain)]
    if mutate != "no_starting_time":
        members.append(("starting_time", start))
    series_attrs = [vstr("description", "no description"), vstr("namespace", "core"),
                    vstr("neurodata_type", "VoltageClampSeries")]
    series = B.group_header(w, members, series_attrs)
    acq_entries = [("VoltageClampSeries", series)]
    if mutate == "extra_series":
        acq_entries.append(("VoltageClampSeries_1", series))
    acquisition = B.group_header(w, acq_entries)
    stim_raw = struct.pack("<3d", -0.07, -0.07, -0.07)
    stim_data = B.dataset(w, stim_raw, (3,), 8, H.H5T_IEEE_F64LE,
                          [vstr("unit", "volts"), f64("conversion", 1.0), f64("resolution", -1.0)])
    stim_series = B.group_header(w, [("data", stim_data), ("gain", gain), ("starting_time", start)],
                                 [vstr("namespace", "core"), vstr("neurodata_type", "VoltageClampStimulusSeries")])
    presentation = B.group_header(w, [("VoltageClampStimulusSeries", stim_series)])
    stimulus = B.group_header(w, [("presentation", presentation)])
    empty = B.group_header(w, [("placeholder", start)])
    root_btree, root_heap = B.group(w, [("acquisition", acquisition), ("analysis", empty), ("general", empty),
                                        ("processing", empty), ("stimulus", stimulus)], two_level=True)
    root = B.object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap)),
                               (H.MSG_ATTRIBUTE, vstr("neurodata_type", "NWBFile"))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    superblock = (H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
                  + struct.pack("<QQQQ", 0, B.UNDEF, len(w.buf), B.UNDEF)
                  + struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", root_btree, root_heap))
    assert len(superblock) == 96
    w.buf[0:96] = superblock
    return bytes(w.buf), raw


def fail(msg: str) -> None:
    raise SystemExit(f"selftest FAILED: {msg}")


def decode_both(payload: bytes):
    return S.read_layout(H.H5File(payload, len(payload))), V.walk(payload)


def check_accepted(case: str) -> None:
    payload, raw = make_file(case)
    layout, walked = decode_both(payload)
    if (layout["data_address"], layout["rows"]) != walked:
        fail(f"{case}: layout {layout} vs verify walk {walked}")
    span = payload[layout["data_address"]: layout["data_address"] + layout["data_bytes"]]
    if span != raw:
        fail(f"{case}: located span differs from the synthetic float64 bytes")
    if layout["rate_attr"] != 1000.0 or layout["gain"] != 1.0 or "electrode" not in layout["members"]:
        fail(f"{case}: attributes {layout}")
    st = S.stats(span)
    reason = S.exclusion(layout, st)
    vreason, vst = V.policy(span)
    if reason or vreason:
        fail(f"{case}: clean file rejected: {reason!r} / {vreason!r}")
    for key in ("value_count", "distinct_values", "min", "max", "top_count", "float32_exact_values",
                "repeated_consecutive_values", "code_span", "sha256"):
        if st[key] != vst[key]:
            fail(f"{case}: {key}: psc {st[key]!r} vs verify {vst[key]!r}")
    if abs(st["step"] / vst["step"] - 1) > 1e-9 or st["lattice_share"] != 1.0 or vst["lattice_share"] != 1.0:
        fail(f"{case}: step {st['step']} vs {vst['step']} lattice {st['lattice_share']}/{vst['lattice_share']}")
    want_step = 1.17e-14 if case == "outward" else STEP
    if abs(st["step"] / want_step - 1) > 1e-6:
        fail(f"{case}: inferred step {st['step']} != synthetic {want_step}")
    print(f"selftest {case or 'clean'} ok rows={st['value_count']} distinct={st['distinct_values']} "
          f"step={st['step']:.6g} span={st['code_span']} f32={st['float32_exact_values']} "
          f"max_err={st['lattice_max_err_codes']:.2g}")


def main() -> int:
    check_accepted("")
    check_accepted("outward")
    for case in ("chunked", "filtered", "f32_dtype", "rank2", "unit", "conversion", "offset", "extra_series",
                 "no_starting_time"):
        bad, _ = make_file(case)
        for name, fn in (("psc", lambda p: S.read_layout(H.H5File(p, len(p)))), ("verify", V.walk)):
            try:
                fn(bad)
            except ValueError:
                pass
            else:
                fail(f"{name} accepted structural case {case}")
    for case in ("short", "nan", "inf", "off_lattice", "jitter", "dyadic", "constant", "mostly_constant",
                 "out_of_range"):
        bad, bad_raw = make_file(case)
        lay, _ = decode_both(bad)
        r1 = S.exclusion(lay, S.stats(bad_raw))
        r2, _ = V.policy(bad_raw)
        if not r1 or not r2:
            fail(f"value case {case} accepted: psc={r1!r} verify={r2!r}")
        print(f"selftest reject {case}: psc={r1!r} verify={r2!r}")
    payload, _ = make_file()
    for case, bad in (("bad_eof", payload + b"\0" * 8), ("bad_signature", b"\0" + payload[1:])):
        try:
            H.H5File(bad, len(bad))
        except ValueError:
            pass
        else:
            fail(f"reader accepted {case}")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
