#!/usr/bin/env python3
"""Self-test for matv5.py and the capture selection on synthetic MAT v5 files.

Writes MAT v5 structures with an independent minimal writer (small data
element packing, 8-byte padding, field-name tables, miCOMPRESSED and plain
miMATRIX variables, compact integer storage like MATLAB's), then checks that
the streaming reader and igbt_transients.iter_captures recover every value
bit-exactly and apply the exclusion rules. Run from a scratch directory:
    python3 -I scripts/selftest_matv5.py /tmp/somewhere
"""

from __future__ import annotations

import io
import math
import random
import struct
import sys
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import matv5  # noqa: E402
import igbt_transients as it  # noqa: E402


def elem(mtype: int, data: bytes) -> bytes:
    if len(data) <= 4:
        return struct.pack("<HH", mtype, len(data)) + data + b"\0" * (4 - len(data))
    return struct.pack("<II", mtype, len(data)) + data + b"\0" * ((8 - len(data) % 8) % 8)


def matrix(cls: int, dims, name: str, body: bytes, complex_=False) -> bytes:
    flags = struct.pack("<II", cls | (0x0800 if complex_ else 0), 0)
    inner = (elem(6, flags) + elem(5, struct.pack(f"<{len(dims)}i", *dims))
             + elem(1, name.encode()) + body)
    return struct.pack("<II", 14, len(inner)) + inner


def double(vals, name="", dims=None) -> bytes:
    dims = dims or (1, len(vals))
    return matrix(6, dims, name, elem(9, struct.pack(f"<{len(vals)}d", *vals)))


def compact_u8(vals, name="") -> bytes:  # MATLAB stores integer-valued doubles compactly
    return matrix(6, (1, len(vals)), name, elem(2, bytes(vals)))


def char(s: str, name="") -> bytes:
    return matrix(4, (1, len(s)), name, elem(4, struct.pack(f"<{len(s)}H", *map(ord, s))))


def struct_arr(elems: list[dict], name="", flen=32) -> bytes:
    fields = list(elems[0])
    names = b"".join(f.encode().ljust(flen, b"\0") for f in fields)
    body = elem(5, struct.pack("<i", flen)) + elem(1, names)
    for e in elems:
        for f in fields:
            body += e[f]
    return matrix(2, (1, len(elems)), name, body)


def header() -> bytes:
    text = b"MATLAB 5.0 MAT-file, Platform: PCWIN, Created on: synthetic selftest"
    return text.ljust(116, b" ") + b"\0" * 8 + struct.pack("<H2s", 0x0100, b"IM")


def capture(vals, dt) -> dict:
    td = struct_arr([{
        "dt": double([dt]),
        "gateSignalVoltage": double([0.5] * len(vals)),
        "gateEmitterVoltage": double([v * 2 for v in vals]),
        "collectorEmitterVoltage": double(vals) if not isinstance(vals, bytes) else compact_u8(vals),
        "collectorEmitterCurrentSignal": double([1.0] * len(vals)),
    }])
    return {"date": char("12/24/2008 4:11:48 PM.250341892"), "timeEpoch": double([3313008708.0]),
            "timeDomain": td, "frequencyDomain": struct_arr([{"dxAmplitude": compact_u8([1])}])}


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    n = it.CAPTURE_LEN
    step = 0.0024414064
    good = [2.1166991952 + step * rng.randrange(0, 200) for _ in range(n)]
    good2 = [-0.3 + 0.03125 * rng.randrange(0, 255) for _ in range(n)]
    caps = [
        capture(good, 1.6e-08),                     # kept
        capture(good, 4e-09),                     # dt_not_16ns
        capture([2.5] * n, 1.6e-08),                # degenerate (constant)
        capture(bytes([3] * n), 1.6e-08),           # storage_not_miDOUBLE
        capture(good[:1000], 1.6e-08),              # length_not_125000
        capture(good[:-1] + [math.nan], 1.6e-08),   # non_finite_values
        capture(good2, 1.6e-08),                    # kept
    ]
    pwm = struct_arr([{"time": char("12/24/2008 4:11:47 PM"), "lowTemp": compact_u8([99]),
                       "switchingFrequency": matrix(6, (1, 1), "", elem(4, struct.pack("<H", 1000)))}] * 2)
    meas = struct_arr([{"pwmTempControllerState": pwm, "transient": struct_arr(caps),
                        "steadyState": struct_arr([{"date": char("x"), "timeEpoch": double([math.nan])}] * 3)}],
                      name="measurement", flen=64)
    comp = zlib.compress(meas, 6)
    mat = header() + struct.pack("<II", 15, len(comp)) + comp

    # 1) reader on a compressed variable followed by a plain one
    extra = double([1.5, 2.5, 3.5], name="plain")
    blob = mat + extra + b"\0" * ((8 - len(extra) % 8) % 8)
    seen = []
    want = lambda p, c, d: len(p) == 3 and p[-1][1] == "collectorEmitterVoltage"
    variables = list(matv5.iter_variables(io.BytesIO(blob), want_numeric=want))
    assert [v["name"] for v in variables] == ["measurement", "plain"], [v["name"] for v in variables]
    tr = variables[0]["elems"][0]["transient"]["elems"]
    got = matv5.decode_values(9, tr[0]["timeDomain"]["elems"][0]["collectorEmitterVoltage"]["real"])
    assert list(got) == good, "bit-exact round trip failed"
    assert matv5.decode_values(9, variables[1]["real"]) == (1.5, 2.5, 3.5)
    assert variables[0]["elems"][0]["pwmTempControllerState"]["elems"][1]["time"] == "12/24/2008 4:11:47 PM"
    sf = variables[0]["elems"][0]["pwmTempControllerState"]["elems"][0]["switchingFrequency"]
    assert matv5.decode_values(sf["mtype"], sf["real"]) == (1000,)
    seen.append("reader")

    # 2) truncated compressed stream must fail loudly
    try:
        list(matv5.iter_variables(io.BytesIO(mat[:-50])))
    except matv5.MatError:
        seen.append("truncation")
    else:
        raise AssertionError("truncated input accepted")

    # 3) end-to-end selection through a zip member
    zpath = out / "synthetic.zip"
    member = it.PREFIX + "Device 9/Device9  1.mat"
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member, mat)
    with zipfile.ZipFile(zpath) as zf:
        info = zf.getinfo(member)
    it.MEMBERS = [("Device 9/Device9  1.mat", info.compress_size, info.file_size, info.CRC)]
    results = [(e, reason) for _s, e, _c, _d, reason, _r, _st in it.iter_captures(zpath)]
    expect = [(0, None), (1, "dt_not_16ns"), (2, "degenerate_capture"), (3, "storage_not_miDOUBLE"),
              (4, "length_not_125000"), (5, "non_finite_values"), (6, None)]
    assert results == expect, results
    kept = [(e, raw) for _s, e, _c, _d, reason, raw, _st in it.iter_captures(zpath) if reason is None]
    assert kept[1][1] == struct.pack(f"<{n}d", *good2)
    seen.append("selection")
    print("selftest ok:", ", ".join(seen))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
