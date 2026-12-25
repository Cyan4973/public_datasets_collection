#!/usr/bin/env python3
"""Synthetic end-to-end self-test of the ABP/TCD decode path and value policy.

Builds a small DANDI:002055-like NWB/HDF5 file byte by byte (superblock v0, v1
object headers, symbol-table groups with a two-level root B-tree) holding
/acquisition/ABPTrace and /acquisition/TCDtrace (and optionally TempTrace),
each a TimeSeries with contiguous unfiltered float64 `data` (unit, conversion
1.0, offset 0.0, resolution -1.0) and float64 `timestamps` i/240 s, as in the
real files. The byte-level HDF5 writer helpers are imported (not copied) from
the accepted recipe's synthetic test,
datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64/scripts/selftest.py.

ABP is a held pulse waveform on a 0.2 mmHg step written with two decimals; TCD
a velocity envelope on a 0.03 cm/s step. cpb.read_layout and verify_cpb.walk
must locate the same spans (the TCD companion is validated structurally but
not emitted), both ABP value policies must accept the clean file and
agree on every statistic, and every corrupted variant must be rejected by both:
structurally (chunked, filtered, float32, rank 2, unit, conversion, offset,
missing timestamps, unexpected acquisition member) or by the value policy
(300 Hz timestamps, short, NaN, 0.01 lattice, constant, flatline, too many
artifacts, too many off-grid interpolated values, wrong description). Variants
with a short interpolated run, a short flush artifact and a TempTrace member
must be accepted by both.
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
import cpb as S  # noqa: E402
import verify_cpb as V  # noqa: E402

H = S.H
_spec = importlib.util.spec_from_file_location("openscope_wheel_selftest", S.READER_DIR / "selftest.py")
B = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(B)

ROWS = 24_001
ABP, TCD = S.SERIES[0]["id"], S.COMPANION["id"]


def abp_values(rows: int, mutate: str) -> list[float]:
    rng = random.Random(2055)
    out, held = [], 0.0
    for i in range(rows):
        if i % 2 == 0:   # sample-and-hold pairs, as in the source
            phase = (i % 200) / 200.0
            p = 70 + 25 * math.exp(-((phase - 0.2) / 0.08) ** 2) + 3 * math.sin(i / 3000) + rng.gauss(0, 0.3)
            step = 0.01 if mutate == "fine_lattice" else 0.2
            held = round(round(p / step) * step, 2)
        out.append(held)
    if mutate == "constant":
        out = [70.0] * rows
    if mutate == "flatline":
        out[1000:1000 + 2500] = [out[1000]] * 2500
    if mutate in ("artifact", "artifact_minor"):
        span = rows * (8 if mutate == "artifact" else 2) // 100
        out[500:500 + span] = [round(300.0 + 0.2 * (k % 7), 2) for k in range(span)]
    if mutate in ("offgrid", "offgrid_minor"):
        span = rows * (8 if mutate == "offgrid" else 1) // 100
        a, b = out[3000], out[3000 + span]
        out[3000:3000 + span] = [a + (b - a) * k / span + 1e-4 for k in range(span)]
    if mutate == "nan":
        out[7] = math.nan
    return out


def tcd_values(rows: int) -> list[float]:
    rng = random.Random(30)
    out = []
    for i in range(rows):
        v = 40 + 12 * math.sin(2 * math.pi * (i % 200) / 200.0) + 4 * math.sin(i / 5000) + rng.gauss(0, 0.5)
        out.append(round(round(v / 0.03) * 0.03, 2))
    return out


def make_file(mutate: str = "") -> tuple[bytes, dict]:
    rows = 5_000 if mutate == "short" else ROWS
    vals = {ABP: abp_values(rows, mutate), TCD: tcd_values(rows)}
    dt = 1 / 300 if mutate == "rate300" else 1 / 240
    times = [i * dt for i in range(rows)]
    w = B.Writer()
    heap = B.GlobalHeap(w, ["TimeSeries", "no comments", "core", "mmHg", "mm Hg", "cm/s", "seconds", "NWBFile",
                            "Radial artery blood pressure", "MCA blood velocity", "Femoral pressure",
                            "degrees Celcius", "Nasal temperature"])
    vstr = lambda name, text: B.attribute(name, B.VLEN_STR, heap.ref(text))  # noqa: E731
    f64 = lambda name, value: B.attribute(name, H.H5T_IEEE_F64LE, struct.pack("<d", value))  # noqa: E731
    raw_ts = struct.pack(f"<{rows}d", *times)
    raws = {}

    def series(group: str, unit: str, desc: str, values: list[float], sid: str | None) -> int:
        raw = struct.pack(f"<{rows}d", *values)
        if sid:
            raws[sid] = raw
        attrs = [vstr("unit", "mm Hg" if (mutate == "unit" and group == "ABPTrace") else unit),
                 f64("conversion", 0.5 if (mutate == "conversion" and group == "TCDtrace") else 1.0),
                 f64("offset", 1.0 if (mutate == "offset" and group == "ABPTrace") else 0.0),
                 f64("resolution", -1.0)]
        mine = group == "ABPTrace"
        if mine and mutate == "f32_dtype":
            data = B.dataset(w, struct.pack(f"<{rows}f", *values), (rows,), 4, B.F32LE, attrs, split=2)
        elif mine and mutate == "rank2":
            data = B.dataset(w, raw[:8 * (rows // 2) * 2], (rows // 2, 2), 8, H.H5T_IEEE_F64LE, attrs, split=2)
        else:
            data = B.dataset(w, raw, (rows,), 8, H.H5T_IEEE_F64LE, attrs, split=2,
                             chunked=mine and mutate == "chunked", filtered=mine and mutate == "filtered")
        ts = B.dataset(w, raw_ts, (rows,), 8, H.H5T_IEEE_F64LE, [vstr("unit", "seconds")])
        members = [("data", data)] if (mine and mutate == "no_timestamps") else [("data", data), ("timestamps", ts)]
        gattrs = [vstr("comments", "no comments"), vstr("description", desc), vstr("namespace", "core"),
                  vstr("neurodata_type", "TimeSeries")]
        return B.group_header(w, members, gattrs)

    abp_desc = "Femoral pressure" if mutate == "description" else "Radial artery blood pressure"
    entries = [("ABPTrace", series("ABPTrace", "mmHg", abp_desc, vals[ABP], ABP)),
               ("TCDtrace", series("TCDtrace", "cm/s", "MCA blood velocity", vals[TCD], TCD))]
    if mutate == "temp":
        entries.append(("TempTrace", series("TempTrace", "degrees Celcius", "Nasal temperature",
                                            [33.0 + (i % 8) * 0.1 for i in range(rows)], None)))
    if mutate == "extra_member":
        entries.append(("HRTrace", entries[1][1]))
    acquisition = B.group_header(w, entries)
    empty = B.group_header(w, [("placeholder", entries[0][1])])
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
    return bytes(w.buf), raws


def fail(msg: str) -> None:
    raise SystemExit(f"selftest FAILED: {msg}")


def both(payload: bytes) -> dict:
    """Decode with both paths; return {sid: (build reason, build stats, verify reason, verify stats, raw)}."""
    layout = S.read_layout(H.H5File(payload, len(payload)))
    walked = V.walk(payload)
    out = {}
    for s in S.SERIES:
        lay = layout[s["id"]]
        addr, n, taddr, desc = walked[s["id"]]
        if (lay["data_address"], lay["rows"], lay["ts_address"], lay["description"]) != (addr, n, taddr, desc):
            fail(f"{s['id']}: layout {lay} vs verify walk {walked[s['id']]}")
        raw = payload[addr: addr + 8 * n]
        raw_ts = payload[taddr: taddr + 8 * n]
        st = S.stats(raw, s)
        r1 = S.exclusion(s, lay, S.timestamp_error(raw_ts), st)
        r2, vst = V.policy(s["id"], raw, raw_ts, desc)
        out[s["id"]] = (r1, st, r2, vst, raw)
    return out


KEYS = ("value_count", "distinct_values", "min", "max", "top_count", "longest_run", "off_grid_values",
        "artifact_values", "float32_exact_values", "repeated_consecutive_values")


def accept(case: str) -> dict:
    payload, raws = make_file(case)
    res = both(payload)
    for sid, (r1, st, r2, vst, raw) in res.items():
        if r1 or r2:
            fail(f"{case or 'clean'} {sid} rejected: build {r1!r} / verify {r2!r}")
        if raw != raws[sid]:
            fail(f"{case or 'clean'} {sid}: located span differs from the synthetic bytes")
        for k in KEYS:
            if st[k] != vst[k]:
                fail(f"{case or 'clean'} {sid} {k}: build {st[k]!r} vs verify {vst[k]!r}")
        if abs(st["gap_mode"] - vst["gap_mode"]) > 1e-9:
            fail(f"{case or 'clean'} {sid} gap_mode {st['gap_mode']} vs {vst['gap_mode']}")
    return res


def main() -> int:
    res = accept("")
    if set(res) != {ABP}:
        fail(f"emitted series {sorted(res)} != [{ABP}] (TCD must be checked, not emitted)")
    a = res[ABP][1]
    if a["gap_mode"] != 0.2 or a["off_grid_values"] or a["artifact_values"]:
        fail(f"clean stats ABP {a}")
    payload, raws = make_file("")
    lay = S.read_layout(H.H5File(payload, len(payload)))[TCD]
    if payload[lay["data_address"]: lay["data_address"] + lay["data_bytes"]] != raws[TCD]:
        fail("TCD companion span not located")
    print(f"selftest decode_ok rows={ROWS} ABP distinct={a['distinct_values']} {a['min']}..{a['max']} "
          f"(TCD companion located, not emitted)")
    r = accept("offgrid_minor")[ABP][1]
    if not 0 < r["off_grid_values"] <= 0.05 * ROWS:
        fail(f"offgrid_minor off_grid_values {r['off_grid_values']}")
    r = accept("artifact_minor")[ABP][1]
    if not 0 < r["artifact_values"] <= 0.05 * ROWS:
        fail(f"artifact_minor artifact_values {r['artifact_values']}")
    accept("temp")

    for case in ("chunked", "filtered", "f32_dtype", "rank2", "unit", "conversion", "offset", "no_timestamps",
                 "extra_member"):
        bad, _ = make_file(case)
        for name, fn in (("cpb", lambda p: S.read_layout(H.H5File(p, len(p)))), ("verify", V.walk)):
            try:
                fn(bad)
            except ValueError:
                pass
            else:
                fail(f"{name} accepted structural case {case}")
    for case in ("rate300", "short", "nan", "fine_lattice", "constant", "flatline", "artifact", "offgrid",
                 "description"):
        bad, _ = make_file(case)
        r1, _, r2, _, _ = both(bad)[ABP]
        if not r1 or not r2:
            fail(f"value case {case} accepted: cpb={r1!r} verify={r2!r}")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
