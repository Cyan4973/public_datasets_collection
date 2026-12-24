#!/usr/bin/env python3
"""Self-test of the EDB CSV parser (edb_day.py) and the independent verify
reader (verify_check.rederive) on synthetic SA_ZADUCMDX-like exports."""
from __future__ import annotations

import datetime as dt
import math
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import edb_day  # noqa: E402
import verify_check  # noqa: E402

EPOCH = dt.datetime(1858, 11, 17)
STEP_US = 256_000
MIN_OK_ROWS = edb_day.MIN_ROWS


def row(t: dt.datetime, v: str, kind: str = "float", frac: bool = True, mjd_shift: float = 0.0) -> str:
    stamp = t.strftime("%Y-%m-%d %H:%M:%S.%f") if frac else t.strftime("%Y-%m-%d %H:%M:%S")
    mjd = (t - EPOCH).total_seconds() / 86400.0 + mjd_shift
    return f"{stamp},{mjd:.10f},{v},{kind}"


def synth(day: str, n: int = 337_000, *, value=None, step_us: int = STEP_US,
          boundary=True, tail=False, hold=0.0) -> list[str]:
    start = dt.datetime.fromisoformat(day) + dt.timedelta(milliseconds=242)
    lines = [edb_day.HEADER]
    if boundary:
        lines.append(row(start - dt.timedelta(microseconds=step_us), "0.0086411742"))
    n_hold = int(n * hold)
    for i in range(n):
        t = start + dt.timedelta(microseconds=step_us * i)
        if value is not None:
            v = value
        elif i < n_hold:
            v = "-0.1078605920"
        else:
            # jitter with ~1/3 held repeats, as in the real stream
            v = f"{-0.5 + 0.8 * math.sin(i / 1234.5) + 0.01 * math.sin(i * 0.7) if i % 3 else -0.5:.10f}"
            if i % 3 == 0 and i > 0:
                v = lines[-1].split(",")[2]
        # one row without fractional seconds (whole-second stamp)
        if i == 125 and step_us >= STEP_US:
            t = t.replace(microsecond=0)
            lines.append(row(t, v, frac=False))
            continue
        lines.append(row(t, v))
    if tail:
        lines.append(row(dt.datetime.fromisoformat(day) + dt.timedelta(days=1, seconds=0.1), "0.5000000000"))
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


def main() -> int:
    day = "2025-06-15"
    good = synth(day, tail=True)
    raw = enc(good)
    info = edb_day.parse_day(raw, day)
    assert info["rows_kept"] == 337_000, info["rows_kept"]
    assert info["rows_dropped_before"] == 1 and info["rows_dropped_after"] == 1
    assert info["first_time"].startswith(day + " 00:00:00.242")
    assert info["cadence_fraction"] >= 0.99, info["cadence_fraction"]
    blob = edb_day.pack(info["values"])
    assert len(blob) == 8 * 337_000
    vals = [float(l.split(",")[2]) for l in good[2:-1]]
    assert struct.unpack(f"<{len(vals)}d", blob) == tuple(vals)
    # CRLF variant parses identically.
    assert edb_day.parse_day(raw.replace(b"\n", b"\r\n"), day)["values"] == info["values"]
    # Independent reader agrees byte for byte, and on cadence.
    kept, off, on_cad = verify_check.rederive(raw, day)
    assert off == 0 and edb_day.pack(kept) == blob
    assert on_cad / (len(kept) - 1) >= 0.99
    assert verify_check.stamp_us("2025-06-15 01:02:03.5") == 3_723_500_000
    assert verify_check.stamp_us("2025-06-15 01:02:03") == 3_723_000_000

    expect(edb_day.Malformed, enc(["theTime,MJD,euvalue"] + good[1:]), day, "header")
    bad = list(good); bad[100] = bad[100].replace(",float", ",real")
    expect(edb_day.Malformed, enc(bad), day, "sqldataType")
    bad = list(good); bad[100], bad[101] = bad[101], bad[100]
    expect(edb_day.Malformed, enc(bad), day, "time order")
    bad = list(good)
    t = dt.datetime.fromisoformat(bad[200].split(",")[0])
    bad[200] = row(t, "0.1000000000", mjd_shift=1e-6)
    expect(edb_day.Malformed, enc(bad), day, "mjd")
    bad = list(good); bad[300] = bad[300].replace(bad[300].split(",")[2], "nan")
    expect(edb_day.Malformed, enc(bad), day, "nan")
    expect(edb_day.Malformed, b"<html>error</html>\n", day, "html")
    expect(edb_day.Malformed, b"", day, "empty")
    bad = list(good); bad[400] = bad[400].replace(bad[400].split(",")[2], "3600.0000000001")
    expect(edb_day.Unusable, enc(bad), day, "range")
    expect(edb_day.Unusable, enc(synth(day, n=319_999)), day, "short")
    expect(edb_day.Unusable, enc(synth(day, value="0.0000000000")), day, "constant")
    expect(edb_day.Unusable, enc(synth(day, hold=0.81)), day, "mode > 80%")
    edb_day.parse_day(enc(synth(day, hold=0.70)), day)  # 70% held is still usable
    # Other cadences (commissioning regimes): 1.024 s and 64 ms.
    expect(edb_day.Unusable, enc(synth(day, n=84_000, step_us=1_024_000)), day, "1.024 s cadence")
    expect(edb_day.Unusable, enc(synth(day, n=337_000, step_us=64_000)), day, "64 ms cadence")
    # Full-length day with every 40th row duplicated (an interleaved second
    # stream): 0 ms spacings on ~2.4% of steps -> unusable.
    base = synth(day, n=330_000)
    irr = base[:2]
    for i, x in enumerate(base[2:]):
        irr.append(x)
        if i % 40 == 0:
            irr.append(x)
    assert MIN_OK_ROWS <= len(irr) - 2 <= edb_day.MAX_ROWS
    expect(edb_day.Unusable, enc(irr), day, "irregular cadence")
    expect(edb_day.Unusable, enc(good[:1]), day, "header only")
    # Wrong requested day: all rows dated elsewhere -> unusable (0 kept).
    expect(edb_day.Unusable, raw, "2025-06-16", "wrong day")

    # verify reader rejects the same structural faults.
    for label, lines in (("v-header", ["a,b,c,d"] + good[1:]),
                         ("v-type", good[:50] + [good[50].replace(",float", ",int")] + good[51:]),
                         ("v-order", good[:60] + [good[61], good[60]] + good[62:])):
        try:
            verify_check.rederive(enc(lines), day)
        except SystemExit:
            continue
        sys.exit(f"selftest {label}: verify reader accepted a bad export")
    lat = list(good); lat[500] = lat[500].replace(lat[500].split(",")[2], "0.12345678901")
    assert verify_check.rederive(enc(lat), day)[1] == 1
    slow = enc(synth(day, n=84_000, step_us=1_024_000))
    k2, _, c2 = verify_check.rederive(slow, day)
    assert c2 == 0 and len(k2) == 84_000
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
