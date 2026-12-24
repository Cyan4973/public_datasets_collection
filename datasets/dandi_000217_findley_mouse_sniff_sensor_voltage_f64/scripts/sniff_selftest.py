#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the sniff decode path and value policy.

Builds a tiny Findley-like NWB/HDF5 file byte by byte (superblock v0, v1 object
headers with a continuation block, symbol-table groups with a two-level root
B-tree) holding /acquisition/sniff_signal with a contiguous unfiltered float64
`data` (unit 'V', conversion 1.0, resolution -1.0) and a scalar
`starting_time` (attributes rate 0.00125, unit 'seconds'), as in the real
files. The byte-level HDF5 writer helpers are imported (not copied) from the
accepted recipe's synthetic test,
datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64/scripts/selftest.py.

The signal is a lattice-exact quasi-periodic sniff trace v = (k + PHASE) * STEP.
sniff.read_layout and verify_sniff.walk must locate the same span, both value
policies must accept it and agree on every statistic, and every corrupted
variant must be rejected: structurally (chunked, filtered, float32, rank 2,
unit, conversion, offset, an extra acquisition series, a missing
starting_time) or by the value policy of both sniff.py and verify_sniff.py
(rate attribute, short, NaN, +Inf, off-lattice, dyadic float32-exact lattice,
constant, mostly constant, beyond +-10 V, more than 5% of values pinned within
8 codes of an amplifier rail); a negative-baseline variant on the same lattice
(as in several real sessions) and a variant with 3% of values at a rail (as in
mouse2069_ses04) must be accepted by both.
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
import sniff as S  # noqa: E402
import verify_sniff as V  # noqa: E402

H = S.H
_spec = importlib.util.spec_from_file_location("openscope_wheel_selftest", S.READER_DIR / "selftest.py")
B = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(B)

ROWS = 120_000


def synthetic_codes(rows: int = ROWS) -> list[int]:
    rng = random.Random(217)
    codes, phase, rate = [], 0.0, 8.0
    for i in range(rows):
        if i % 4000 == 0:
            rate = rng.uniform(3.0, 12.0)
        phase += 2 * math.pi * rate * S.RATE_ATTR
        codes.append(2300 + round(180 * math.sin(phase) + 40 * math.sin(phase * 0.13) + rng.gauss(0, 2)))
    return codes


def synthetic_values(mutate: str) -> list[float]:
    rows = 50_000 if mutate == "short" else ROWS
    codes = synthetic_codes(rows)
    if mutate == "negative_baseline":   # accepted: same lattice, baseline below 0 V
        codes = [c - 2600 for c in codes]
    if mutate == "out_of_range":
        codes = [c + 14000 for c in codes]
    if mutate == "constant":
        codes = [2300] * rows
    if mutate == "mostly_constant":
        codes = [2300 if i % 10 else c for i, c in enumerate(codes)]
    if mutate in ("rail_saturated", "rail_minor"):   # noisy rail plateau, spread over +-7 codes
        rng = random.Random(5585)
        span = rows * (8 if mutate == "rail_saturated" else 3) // 100
        codes = [S.RAIL_CODES[0] + rng.randint(-7, 7) if 1000 <= i < 1000 + span else c
                 for i, c in enumerate(codes)]
    if mutate == "dyadic":
        return [c / 4096.0 for c in codes]
    values = [(c + S.PHASE) * S.STEP for c in codes]
    if mutate == "off_lattice":
        values[777] += 0.3 * S.STEP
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
    heap = B.GlobalHeap(w, ["TimeSeries", "no description", "no comments", "core", "V", "volts", "seconds",
                            "NWBFile"])
    vstr = lambda name, text: B.attribute(name, B.VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: B.attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    data_attrs = [vstr("unit", "volts" if mutate == "unit" else "V"),
                  f64("conversion", 0.5 if mutate == "conversion" else 1.0), f64("resolution", -1.0)]
    if mutate == "offset":
        data_attrs.append(f64("offset", 0.25))
    if mutate == "f32_dtype":
        data = B.dataset(w, struct.pack(f"<{rows}f", *values), (rows,), 4, B.F32LE, data_attrs, split=2)
    elif mutate == "rank2":
        data = B.dataset(w, raw, (rows // 2, 2), 8, H.H5T_IEEE_F64LE, data_attrs, split=2)
    else:
        data = B.dataset(w, raw, (rows,), 8, H.H5T_IEEE_F64LE, data_attrs, split=2,
                         chunked=mutate == "chunked", filtered=mutate == "filtered")
    start = B.dataset(w, struct.pack("<d", 0.0), (), 8, H.H5T_IEEE_F64LE,
                      [f64("rate", 0.001 if mutate == "rate" else S.RATE_ATTR), vstr("unit", "seconds")])
    members = [("data", data)] if mutate == "no_starting_time" else [("data", data), ("starting_time", start)]
    series_attrs = [vstr("comments", "no comments"), vstr("description", "no description"),
                    vstr("namespace", "core"), vstr("neurodata_type", "TimeSeries")]
    sniff = B.group_header(w, members, series_attrs)
    acq_entries = [("sniff_signal", sniff)]
    if mutate == "extra_member":
        acq_entries.append(("sniff_signal_copy", sniff))
    acquisition = B.group_header(w, acq_entries)
    empty = B.group_header(w, [("placeholder", start)])
    root_btree, root_heap = B.group(w, [("acquisition", acquisition), ("analysis", empty),
                                        ("general", empty), ("processing", empty)], two_level=True)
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
    layout = S.read_layout(H.H5File(payload, len(payload)))
    walked = V.walk(payload)
    return layout, walked


def main() -> int:
    payload, raw = make_file()
    layout, walked = decode_both(payload)
    if (layout["data_address"], layout["rows"], layout["rate_attr"], layout["starting_time_unit"]) != walked:
        fail(f"layout {layout} vs verify walk {walked}")
    span = payload[layout["data_address"]: layout["data_address"] + layout["data_bytes"]]
    if span != raw or layout["rows"] != ROWS:
        fail("located span differs from the synthetic float64 bytes")
    st = S.stats(span)
    reason = S.exclusion(layout, st)
    vreason, vst = V.policy(span, walked[2], walked[3])
    codes = synthetic_codes()
    if reason or vreason:
        fail(f"clean file rejected: {reason!r} / {vreason!r}")
    for key in ("value_count", "distinct_values", "min", "max", "top_count", "float32_exact_values",
                "code_min", "code_max", "repeated_consecutive_values", "rail_share"):
        if st[key] != vst[key]:
            fail(f"{key}: sniff {st[key]!r} vs verify {vst[key]!r}")
    if (st["code_min"], st["code_max"], st["distinct_values"]) != (min(codes), max(codes), len(set(codes))):
        fail(f"codes {st['code_min']}..{st['code_max']} distinct {st['distinct_values']}")
    print(f"selftest decode_ok rows={ROWS} codes={st['code_min']}..{st['code_max']} "
          f"distinct={st['distinct_values']} f32={st['float32_exact_values']} lattice_err={st['lattice_err_codes']:.2g}")

    for case in ("chunked", "filtered", "f32_dtype", "rank2", "unit", "conversion", "offset", "extra_member",
                 "no_starting_time"):
        bad, _ = make_file(case)
        for name, fn in (("sniff", lambda p: S.read_layout(H.H5File(p, len(p)))), ("verify", V.walk)):
            try:
                fn(bad)
            except ValueError:
                pass
            else:
                fail(f"{name} accepted structural case {case}")
    for case in ("rate", "short", "nan", "inf", "off_lattice", "dyadic", "constant", "mostly_constant",
                 "out_of_range", "rail_saturated"):
        bad, bad_raw = make_file(case)
        lay, wk = decode_both(bad)
        r1 = S.exclusion(lay, S.stats(bad_raw))
        r2, _ = V.policy(bad_raw, wk[2], wk[3])
        if not r1 or not r2:
            fail(f"value case {case} accepted: sniff={r1!r} verify={r2!r}")
    good, good_raw = make_file("negative_baseline")
    lay, wk = decode_both(good)
    st1 = S.stats(good_raw)
    r1, (r2, st2) = S.exclusion(lay, st1), V.policy(good_raw, wk[2], wk[3])
    if r1 or r2 or st1["min"] >= 0 or st1["min"] != st2["min"] or st1["code_min"] != st2["code_min"]:
        fail(f"negative-baseline case: sniff={r1!r} verify={r2!r} min={st1.get('min')}")
    good, good_raw = make_file("rail_minor")
    lay, wk = decode_both(good)
    st1 = S.stats(good_raw)
    r1, (r2, st2) = S.exclusion(lay, st1), V.policy(good_raw, wk[2], wk[3])
    if r1 or r2 or not 0.02 < st1["rail_share"] < 0.05 or st1["rail_share"] != st2["rail_share"] \
            or st1["top_count"] > 0.01 * ROWS:
        fail(f"rail-minor case: sniff={r1!r} verify={r2!r} rail_share={st1.get('rail_share')}")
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
