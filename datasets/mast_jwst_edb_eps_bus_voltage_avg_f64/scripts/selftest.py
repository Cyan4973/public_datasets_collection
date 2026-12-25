#!/usr/bin/env python3
"""Self-test of the EDB CSV parser (edb_day.py) and the independent verify
reader (verify_check.rederive) on synthetic SE_ZBUSVLT-like exports: a
1.024 s stream dithering between adjacent averaged-ADC lattice levels
v = k * 0.0024415552707065 V printed with 10 decimals."""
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
STEP_US = 1_024_000
N_FULL = 84_375
STEP = Decimal("0.0024415552707065")


def level(k: int) -> str:
    return f"{(k * STEP).quantize(Decimal('1e-10'))}"


def row(t: dt.datetime, v: str, kind: str = "float", frac: bool = True, mjd_shift: float = 0.0) -> str:
    stamp = t.strftime("%Y-%m-%d %H:%M:%S.%f") if frac else t.strftime("%Y-%m-%d %H:%M:%S")
    # theTime is printed truncated to milliseconds, as in the real export.
    if frac:
        stamp = stamp[:-3] + "000"
    mjd = (t - EPOCH).total_seconds() / 86400.0 + mjd_shift
    return f"{stamp},{mjd:.10f},{v},{kind}"


def synth(day: str, n: int = N_FULL, *, value=None, step_us: int = STEP_US,
          boundary=True, tail=False, hold=0.0, codes=(12779, 12780, 12781, 12782)) -> list[str]:
    start = dt.datetime.fromisoformat(day) + dt.timedelta(microseconds=339_000)
    lines = [edb_day.HEADER]
    if boundary:
        lines.append(row(start - dt.timedelta(microseconds=step_us), level(12781)))
    n_hold = int(n * hold)
    state = 1
    seed = 12345
    for i in range(n):
        t = start + dt.timedelta(microseconds=step_us * i)
        if value is not None:
            v = value
        elif i < n_hold:
            v = level(12780)
        else:
            # deterministic LCG random walk over adjacent codes (~45% held)
            seed = (seed * 1103515245 + 12345) & 0x7FFFFFFF
            r = seed % 100
            if r < 27 and state > 0:
                state -= 1
            elif r >= 73 and state < len(codes) - 1:
                state += 1
            v = level(codes[state])
        if i == 125 and step_us >= STEP_US:
            lines.append(row(t.replace(microsecond=0), v, frac=False))
            continue
        lines.append(row(t, v))
    if tail:
        lines.append(row(dt.datetime.fromisoformat(day) + dt.timedelta(days=1, seconds=0.1), level(12780)))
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
    # Real export levels (probe 2024-03-01 etc.) must sit on the lattice.
    for k, text in ((12777, "31.1957516938"), (12778, "31.1981932491"), (12780, "31.2030763596"),
                    (12781, "31.2055179149"), (12783, "31.2104010254")):
        v = float(text)
        assert round(v / edb_day.LATTICE_STEP_V) == k
        assert abs(v - k * edb_day.LATTICE_STEP_V) <= edb_day.LATTICE_TOL_V, text
        assert abs(Decimal(text) - k * verify_check.STEP) <= verify_check.TOL, text
        assert struct.unpack("<f", struct.pack("<f", v))[0] != v  # not float32-exact

    day = "2024-03-01"
    good = synth(day, tail=True)
    raw = enc(good)
    info = edb_day.parse_day(raw, day)
    assert info["rows_kept"] == N_FULL, info["rows_kept"]
    assert info["rows_dropped_before"] == 1 and info["rows_dropped_after"] == 1
    assert info["first_time"].startswith(day + " 00:00:00.339")
    assert info["cadence_fraction"] >= 0.99, info["cadence_fraction"]
    assert info["distinct"] == 4 and info["lattice_code_min"] == 12779 and info["lattice_code_max"] == 12782
    assert info["mode_fraction"] < 0.8, info["mode_fraction"]
    blob = edb_day.pack(info["values"])
    assert len(blob) == 8 * N_FULL
    vals = [float(l.split(",")[2]) for l in good[2:-1]]
    assert struct.unpack(f"<{len(vals)}d", blob) == tuple(vals)
    # CRLF variant parses identically.
    assert edb_day.parse_day(raw.replace(b"\n", b"\r\n"), day)["values"] == info["values"]
    # Independent reader agrees byte for byte, on cadence and on lattice codes.
    kept, off, on_cad, codes = verify_check.rederive(raw, day)
    assert off == 0 and edb_day.pack(kept) == blob
    assert on_cad / (len(kept) - 1) >= 0.99
    assert codes == {12779, 12780, 12781, 12782}, codes
    assert verify_check.stamp_us("2025-06-15 01:02:03.5") == 3_723_500_000
    assert verify_check.stamp_us("2025-06-15 01:02:03") == 3_723_000_000

    expect(edb_day.Malformed, enc(["theTime,MJD,euvalue"] + good[1:]), day, "header")
    bad = list(good); bad[100] = bad[100].replace(",float", ",real")
    expect(edb_day.Malformed, enc(bad), day, "sqldataType")
    bad = list(good); bad[100], bad[101] = bad[101], bad[100]
    expect(edb_day.Malformed, enc(bad), day, "time order")
    bad = list(good)
    t = dt.datetime.fromisoformat(bad[200].split(",")[0])
    bad[200] = row(t, level(12780), mjd_shift=1e-6)
    expect(edb_day.Malformed, enc(bad), day, "mjd")
    bad = list(good); bad[300] = replace_value(bad[300], "nan")
    expect(edb_day.Malformed, enc(bad), day, "nan")
    expect(edb_day.Malformed, b"<html>error</html>\n", day, "html")
    expect(edb_day.Malformed, b"", day, "empty")
    bad = list(good); bad[400] = replace_value(bad[400], "33.0024415553")
    expect(edb_day.Unusable, enc(bad), day, "range high")
    bad = list(good); bad[400] = replace_value(bad[400], "29.9999999999")
    expect(edb_day.Unusable, enc(bad), day, "range low")
    bad = list(good); bad[500] = replace_value(bad[500], "31.2040000000")
    expect(edb_day.Unusable, enc(bad), day, "off lattice")
    expect(edb_day.Unusable, enc(synth(day, n=49_999)), day, "short")
    expect(edb_day.Unusable, enc(synth(day, value=level(12780))), day, "constant")
    expect(edb_day.Unusable, enc(synth(day, codes=(12780, 12781))), day, "two levels")
    expect(edb_day.Unusable, enc(synth(day, hold=0.81)), day, "mode > 80%")
    edb_day.parse_day(enc(synth(day, hold=0.60)), day)  # 60% held is still usable
    # Other cadences: 256 ms and 4.096 s.
    expect(edb_day.Unusable, enc(synth(day, n=84_375, step_us=256_000)), day, "256 ms cadence")
    expect(edb_day.Unusable, enc(synth(day, n=21_000, step_us=4_096_000)), day, "4.096 s cadence")
    # Full-length day with every 40th row duplicated (an interleaved second
    # stream): 0 ms spacings on ~2.4% of steps -> unusable.
    base = synth(day, n=82_000)
    irr = base[:2]
    for i, x in enumerate(base[2:]):
        irr.append(x)
        if i % 40 == 0:
            irr.append(x)
    assert edb_day.MIN_ROWS <= len(irr) - 2 <= edb_day.MAX_ROWS
    expect(edb_day.Unusable, enc(irr), day, "irregular cadence")
    expect(edb_day.Unusable, enc(good[:1]), day, "header only")
    # Wrong requested day: all rows dated elsewhere -> unusable (0 kept).
    expect(edb_day.Unusable, raw, "2024-03-02", "wrong day")

    # verify reader rejects the same structural faults.
    for label, lines in (("v-header", ["a,b,c,d"] + good[1:]),
                         ("v-type", good[:50] + [good[50].replace(",float", ",int")] + good[51:]),
                         ("v-order", good[:60] + [good[61], good[60]] + good[62:]),
                         ("v-range", good[:70] + [replace_value(good[70], "33.5000000000")] + good[71:])):
        try:
            verify_check.rederive(enc(lines), day)
        except SystemExit:
            continue
        sys.exit(f"selftest {label}: verify reader accepted a bad export")
    lat = list(good); lat[500] = replace_value(lat[500], "31.20307635961")
    assert verify_check.rederive(enc(lat), day)[1] == 1
    lat = list(good); lat[500] = replace_value(lat[500], "31.2040000000")
    assert verify_check.rederive(enc(lat), day)[1] == 1
    slow = enc(synth(day, n=21_000, step_us=4_096_000))
    k2, _, c2, _ = verify_check.rederive(slow, day)
    assert c2 == 0 and len(k2) == 21_000
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
