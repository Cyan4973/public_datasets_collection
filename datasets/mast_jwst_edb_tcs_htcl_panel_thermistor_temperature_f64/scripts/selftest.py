#!/usr/bin/env python3
"""Self-test of the EDB CSV parser (edb_day.py) and the independent verify
reader (verify_check) on synthetic ST_ZTC*A-like exports: a 32.768 s
heater-cycle sawtooth over levels of the nonlinear thermistor-calibration
lattice, printed with 10 decimals, plus real export level strings."""
from __future__ import annotations

import datetime as dt
import struct
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edb_day  # noqa: E402
import verify_check  # noqa: E402

EPOCH = dt.datetime(1858, 11, 17)
STEP_US = 32_768_000
N_FULL = 2_636
# Real export level strings (probes 2022-08-01 .. 2026-12-21): the lowest
# six heater-panel levels and the top four passive NIRSpec-panel levels.
REAL_LOW = ["279.9365714229", "279.9598015145", "279.9830365866",
            "280.0062766522", "280.0295217243", "280.0527718159"]
REAL_HIGH = ["283.4885384893", "283.5127638274", "283.5369960088", "283.5612350694"]


def make_levels(start: float = 280.20, n: int = 40) -> list[str]:
    out = [start]
    for _ in range(n - 1):
        t = out[-1]
        s = edb_day.lattice_step(t)
        s = edb_day.lattice_step(t + s / 2)
        out.append(t + s)
    return [f"{x:.10f}" for x in out]


LEVELS = make_levels()
CYCLE = [2, 14, 24, 30, 26, 20, 15, 10, 6, 3]  # ~5.5 min heater cycle (10 x 32.768 s)


def row(t: dt.datetime, v: str, kind: str = "float", frac: bool = True, mjd_shift: float = 0.0) -> str:
    stamp = t.strftime("%Y-%m-%d %H:%M:%S.%f") if frac else t.strftime("%Y-%m-%d %H:%M:%S")
    if frac:
        stamp = stamp[:-3] + "000"   # theTime is truncated to milliseconds
    mjd = (t - EPOCH).total_seconds() / 86400.0 + mjd_shift
    return f"{stamp},{mjd:.10f},{v},{kind}"


def synth(day: str, n: int = N_FULL, *, value=None, step_us: int = STEP_US,
          boundary=True, tail=False, hold=0.0, span=None) -> list[str]:
    start = dt.datetime.fromisoformat(day) + dt.timedelta(microseconds=26_098_000)
    lines = [edb_day.HEADER]
    if boundary:
        lines.append(row(start - dt.timedelta(microseconds=step_us), LEVELS[10]))
    n_hold = int(n * hold)
    seed = 12345
    for i in range(n):
        t = start + dt.timedelta(microseconds=step_us * i)
        if value is not None:
            v = value
        elif i < n_hold:
            v = LEVELS[12]
        else:
            seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
            k = CYCLE[i % len(CYCLE)] + (seed % 5) - 2
            if span is not None:
                k = k % span
            v = LEVELS[max(0, min(len(LEVELS) - 1, k))]
        if i == 125:
            lines.append(row(t.replace(microsecond=0), v, frac=False))
            continue
        lines.append(row(t, v))
    if tail:
        lines.append(row(dt.datetime.fromisoformat(day) + dt.timedelta(days=1, seconds=2.374), LEVELS[20]))
    return lines


def enc(lines: list[str]) -> bytes:
    return ("\n".join(lines) + "\n").encode("ascii")


def expect(exc_type, raw: bytes, day: str, label: str) -> None:
    try:
        edb_day.parse_day(raw, day)
    except exc_type:
        return
    except Exception as exc:  # noqa: BLE001
        sys.exit(f"selftest {label}: expected {exc_type.__name__}, got {exc!r}")
    sys.exit(f"selftest {label}: expected {exc_type.__name__}, parsed OK")


def replace_value(line: str, v: str) -> str:
    parts = line.split(",")
    parts[2] = v
    return ",".join(parts)


def main() -> int:
    # Real export levels sit on the calibration lattice (both implementations)
    # and are not float32-exact.
    for group in (REAL_LOW, REAL_HIGH):
        fl = [float(x) for x in group]
        for a, b, r in edb_day.lattice_ratios(fl):
            assert abs(r - 1) < 0.01, (a, b, r)
        assert verify_check.lattice_bad([Decimal(x) for x in group]) == 0
        for v in fl:
            assert struct.unpack("<f", struct.pack("<f", v))[0] != v
    # A 3 mK shift or a half step is off the lattice for both implementations.
    for off in ("279.9628015145", "279.9481864687"):
        lv = sorted(REAL_LOW[:2] + [off] + REAL_LOW[3:])
        assert any(abs(r - round(r)) > edb_day.LATTICE_TOL or round(r) < 1
                   for _, _, r in edb_day.lattice_ratios([float(x) for x in lv])), off
        assert verify_check.lattice_bad([Decimal(x) for x in lv]) >= 1, off
    # Wide coverage holes (e.g. 37 steps) are not tested.
    hole = [Decimal("282.5484780921"), Decimal("283.4401081970")]
    assert verify_check.lattice_bad(hole) == 0

    day = "2025-06-15"
    good = synth(day, tail=True)
    raw = enc(good)
    info = edb_day.parse_day(raw, day)
    assert info["rows_kept"] == N_FULL, info["rows_kept"]
    assert info["rows_dropped_before"] == 1 and info["rows_dropped_after"] == 1
    assert info["first_time"].startswith(day + " 00:00:26.098")
    assert info["cadence_fraction"] >= 0.99, info["cadence_fraction"]
    assert info["distinct"] >= 20, info["distinct"]
    assert info["mode_fraction"] < 0.2, info["mode_fraction"]
    assert info["lattice_worst_residual"] < 0.01, info["lattice_worst_residual"]
    blob = edb_day.pack(info["values"])
    assert len(blob) == 8 * N_FULL
    vals = [float(l.split(",")[2]) for l in good[2:-1]]
    assert struct.unpack(f"<{len(vals)}d", blob) == tuple(vals)
    assert edb_day.parse_day(raw.replace(b"\n", b"\r\n"), day)["values"] == info["values"]
    # Independent reader agrees byte for byte, on cadence and on the lattice.
    kept, too_fine, on_cad, levels = verify_check.rederive(raw, day)
    assert too_fine == 0 and edb_day.pack(kept) == blob
    assert on_cad / (len(kept) - 1) >= 0.99
    assert len(levels) == info["distinct"] and verify_check.lattice_bad(levels) == 0
    assert verify_check.stamp_ms("2025-06-15 01:02:03.5") == 3_723_500
    assert verify_check.stamp_ms("2025-06-15 01:02:03") == 3_723_000

    expect(edb_day.Malformed, enc(["theTime,MJD,euvalue"] + good[1:]), day, "header")
    bad = list(good); bad[100] = bad[100].replace(",float", ",real")
    expect(edb_day.Malformed, enc(bad), day, "sqldataType")
    bad = list(good); bad[100], bad[101] = bad[101], bad[100]
    expect(edb_day.Malformed, enc(bad), day, "time order")
    bad = list(good)
    t = dt.datetime.fromisoformat(bad[200].split(",")[0])
    bad[200] = row(t, LEVELS[12], mjd_shift=1e-6)
    expect(edb_day.Malformed, enc(bad), day, "mjd")
    bad = list(good); bad[300] = replace_value(bad[300], "nan")
    expect(edb_day.Malformed, enc(bad), day, "nan")
    expect(edb_day.Malformed, b"<html>error</html>\n", day, "html")
    expect(edb_day.Malformed, b"", day, "empty")
    bad = list(good); bad[400] = replace_value(bad[400], "295.0100000000")
    expect(edb_day.Unusable, enc(bad), day, "range high")
    bad = list(good); bad[400] = replace_value(bad[400], "269.9900000000")
    expect(edb_day.Unusable, enc(bad), day, "range low")
    bad = list(good); bad[400] = replace_value(bad[400], LEVELS[12] + "1")
    expect(edb_day.Unusable, enc(bad), day, "11 decimals")
    half = f"{(float(LEVELS[12]) + float(LEVELS[13])) / 2:.10f}"
    bad = list(good); bad[500] = replace_value(bad[500], half)
    expect(edb_day.Unusable, enc(bad), day, "off lattice (half step)")
    shifted = f"{float(LEVELS[12]) + 0.004:.10f}"
    bad = list(good); bad[500] = replace_value(bad[500], shifted)
    expect(edb_day.Unusable, enc(bad), day, "off lattice (4 mK)")
    expect(edb_day.Unusable, enc(synth(day, n=1_999)), day, "short")
    expect(edb_day.Unusable, enc(synth(day, value=LEVELS[12])), day, "constant")
    expect(edb_day.Unusable, enc(synth(day, span=5)), day, "five levels (heater idle)")
    edb_day.parse_day(enc(synth(day, span=10)), day)       # 10 levels still usable
    expect(edb_day.Unusable, enc(synth(day, hold=0.80)), day, "mode >= 80%")
    edb_day.parse_day(enc(synth(day, hold=0.60)), day)     # 60% held is usable
    # Other cadences: 16.384 s (too many rows) and 65.536 s (too few).
    expect(edb_day.Unusable, enc(synth(day, n=5_273, step_us=16_384_000)), day, "16.384 s cadence")
    expect(edb_day.Unusable, enc(synth(day, n=1_318, step_us=65_536_000)), day, "65.536 s cadence")
    # 2,600 rows with every 40th row duplicated (an interleaved second
    # stream): 0 ms spacings on ~2.5% of steps -> unusable.
    base = synth(day, n=2_600)
    irr = base[:2]
    for i, x in enumerate(base[2:]):
        irr.append(x)
        if i % 40 == 0:
            irr.append(x)
    assert edb_day.MIN_ROWS <= len(irr) - 2 <= edb_day.MAX_ROWS
    expect(edb_day.Unusable, enc(irr), day, "irregular cadence")
    expect(edb_day.Unusable, enc(good[:1]), day, "header only")
    expect(edb_day.Unusable, raw, "2025-06-16", "wrong day")

    # verify reader rejects the same structural faults.
    for label, lines in (("v-header", ["a,b,c,d"] + good[1:]),
                         ("v-type", good[:50] + [good[50].replace(",float", ",int")] + good[51:]),
                         ("v-order", good[:60] + [good[61], good[60]] + good[62:]),
                         ("v-range", good[:70] + [replace_value(good[70], "300.0000000000")] + good[71:])):
        try:
            verify_check.rederive(enc(lines), day)
        except SystemExit:
            continue
        sys.exit(f"selftest {label}: verify reader accepted a bad export")
    fine = list(good); fine[500] = replace_value(fine[500], LEVELS[12] + "1")
    assert verify_check.rederive(enc(fine), day)[1] == 1
    lat = list(good); lat[500] = replace_value(lat[500], half)
    assert verify_check.lattice_bad(verify_check.rederive(enc(lat), day)[3]) >= 1
    slow = enc(synth(day, n=1_318, step_us=65_536_000))
    k2, _, c2, _ = verify_check.rederive(slow, day)
    assert c2 == 0 and len(k2) == 1_318
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
