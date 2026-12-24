#!/usr/bin/env python3
"""Self-test of the EDB CSV parser (edb_day.py) and the independent verify
reader (verify_check.rederive) on synthetic exports."""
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


def row(t: dt.datetime, v: str, kind: str = "float", frac: bool = True, mjd_shift: float = 0.0) -> str:
    stamp = t.strftime("%Y-%m-%d %H:%M:%S.%f") if frac else t.strftime("%Y-%m-%d %H:%M:%S")
    mjd = (t - EPOCH).total_seconds() / 86400.0 + mjd_shift
    return f"{stamp},{mjd:.10f},{v},{kind}"


def synth(day: str, n: int = 84_300, *, value=None, boundary=True, tail=False) -> list[str]:
    start = dt.datetime.fromisoformat(day) + dt.timedelta(milliseconds=412)
    lines = [edb_day.HEADER]
    if boundary:
        lines.append(row(start - dt.timedelta(seconds=1.024), "0.5000000000"))
    for i in range(n):
        t = start + dt.timedelta(microseconds=1_024_000 * i)
        if value is None:
            v = f"{0.3 + 0.25 * math.sin(i / 997.0) if (i // 50) % 3 else 0.1234567891:.10f}"
        else:
            v = value
        lines.append(row(t.replace(microsecond=0) if i == 7 else t, v, frac=(i != 7)))
    if tail:
        lines.append(row(dt.datetime.fromisoformat(day) + dt.timedelta(days=1, seconds=0.3), "0.5000000000"))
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
    day = "2023-06-15"
    good = synth(day, tail=True)
    raw = enc(good)
    info = edb_day.parse_day(raw, day)
    assert info["rows_kept"] == 84_300, info["rows_kept"]
    assert info["rows_dropped_before"] == 1 and info["rows_dropped_after"] == 1
    assert info["first_time"].startswith(day + " 00:00:00.412")
    blob = edb_day.pack(info["values"])
    assert len(blob) == 8 * 84_300
    vals = [float(l.split(",")[2]) for l in good[2:-1]]
    assert struct.unpack(f"<{len(vals)}d", blob) == tuple(vals)
    # CRLF variant parses identically.
    assert edb_day.parse_day(raw.replace(b"\n", b"\r\n"), day)["values"] == info["values"]
    # Independent reader agrees byte for byte.
    kept, off = verify_check.rederive(raw, day)
    assert off == 0 and edb_day.pack(kept) == blob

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
    bad = list(good); bad[400] = bad[400].replace(bad[400].split(",")[2], "1.0000000001")
    expect(edb_day.Unusable, enc(bad), day, "range")
    expect(edb_day.Unusable, enc(synth(day, n=79_999)), day, "short")
    expect(edb_day.Unusable, enc(synth(day, value="0.7071067812")), day, "constant")
    expect(edb_day.Unusable, enc(good[:1]), day, "header only")
    # Wrong requested day: all rows dated elsewhere -> unusable (0 kept).
    expect(edb_day.Unusable, raw, "2023-06-16", "wrong day")

    # verify reader rejects the same structural faults.
    for label, lines in (("v-header", ["a,b,c,d"] + good[1:]),
                         ("v-type", good[:50] + [good[50].replace(",float", ",int")] + good[51:])):
        try:
            verify_check.rederive(enc(lines), day)
        except SystemExit:
            continue
        sys.exit(f"selftest {label}: verify reader accepted a bad export")
    lat = list(good); lat[500] = lat[500].replace(lat[500].split(",")[2], "0.12345678901")
    assert verify_check.rederive(enc(lat), day)[1] == 1
    print("selftest OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
