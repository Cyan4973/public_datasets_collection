"""Synthetic self-test for hvcm_npy.py (header parsing, size check, de-interleave).

Builds small NPY v1 files in a temporary directory with numpy's exact header
layout (magic, version, 2-byte header length, padded dict, newline), then
checks that the reader recovers each channel bit-exactly against an
independent struct-based extraction, and that malformed headers are rejected.
"""
from __future__ import annotations

import math
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hvcm_npy  # noqa: E402


def make_npy(shape, descr="<f4", fortran=False, align=64, values=None, version=1) -> bytes:
    shape_text = "(" + ", ".join(str(s) for s in shape) + ("," if len(shape) == 1 else "") + ")"
    body = "{'descr': '%s', 'fortran_order': %s, 'shape': %s, }" % (descr, fortran, shape_text)
    pre = 10 if version == 1 else 12
    total = pre + len(body) + 1
    pad = (-total) % align
    header = (body + " " * pad + "\n").encode("latin-1")
    if version == 1:
        prefix = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header))
    else:
        prefix = b"\x93NUMPY\x02\x00" + struct.pack("<I", len(header))
    count = 1
    for s in shape:
        count *= s
    if values is None:
        values = [((i * 7919) % 1013) * 0.37 - 150.25 for i in range(count)]
    return prefix + header + struct.pack("<%df" % count, *values)


def expect_error(fn, label):
    try:
        fn()
    except hvcm_npy.NpyError:
        return
    raise SystemExit(f"selftest FAIL: {label} was not rejected")


def main() -> int:
    shape = (3, 5, 14)
    shape_text = "(3, 5, 14)"
    count = 3 * 5 * 14
    values = [((i * 7919) % 1013) * 0.37 - 150.25 for i in range(count)]
    values[4] = 137670.0
    values[17] = -2455.25
    with tempfile.TemporaryDirectory(prefix="hvcm_npy_selftest_") as tmp:
        tmpdir = Path(tmp)
        for align in (16, 64):
            path = tmpdir / f"ok_{align}.npy"
            path.write_bytes(make_npy(shape, align=align, values=values))
            header = hvcm_npy.open_checked(path, shape, shape_text)
            assert header["data_offset"] % align == 0, header
            raw = path.read_bytes()[header["data_offset"]:]
            ref = struct.unpack("<%df" % count, raw)
            seen = 0
            for pulse, block in hvcm_npy.iter_pulse_blocks(path, header):
                chans = hvcm_npy.deinterleave(block, 14)
                assert len(chans) == 14
                for c, arr in enumerate(chans):
                    expected = [ref[pulse * 70 + t * 14 + c] for t in range(5)]
                    got_bytes = hvcm_npy.to_le_bytes(arr)
                    if got_bytes != struct.pack("<5f", *expected):
                        raise SystemExit(f"selftest FAIL: pulse {pulse} channel {c} mismatch")
                seen += 1
            assert seen == 3
        # status classification
        assert hvcm_npy.record_status([float(i) for i in range(16)]) == "ok"
        assert hvcm_npy.record_status([float(i % 15) for i in range(100)]) == "low_diversity"
        assert hvcm_npy.record_status([1.0, 1.0, 2.0]) == "low_diversity"
        assert hvcm_npy.record_status([3.5, 3.5, 3.5]) == "constant"
        assert hvcm_npy.record_status([1.0, math.nan, 2.0]) == "nonfinite"
        assert hvcm_npy.record_status([1.0, math.inf, 1.0]) == "nonfinite"
        # rejections
        bad_cases = {
            "descr >f4": make_npy(shape, descr=">f4"),
            "descr <f8": make_npy(shape, descr="<f8"),
            "fortran order": make_npy(shape, fortran=True),
            "wrong shape": make_npy((3, 5, 13)),
            "version 2": make_npy(shape, version=2),
        }
        for label, blob in bad_cases.items():
            path = tmpdir / "bad.npy"
            path.write_bytes(blob)
            expect_error(lambda p=path: hvcm_npy.open_checked(p, shape, shape_text), label)
        good = make_npy(shape, values=values)
        for label, blob in {
            "truncated payload": good[:-4],
            "trailing payload": good + b"\x00\x00\x00\x00",
            "bad magic": b"\x93NUMPZ" + good[6:],
        }.items():
            path = tmpdir / "bad.npy"
            path.write_bytes(blob)
            expect_error(lambda p=path: hvcm_npy.open_checked(p, shape, shape_text), label)
        # Real CCL header layout (data offset 128) must parse and size-check.
        real_body = "{'descr': '<f4', 'fortran_order': False, 'shape': (2057, 4500, 14), }"
        real_header = (real_body + " " * (128 - 10 - len(real_body) - 1) + "\n").encode()
        prefix = b"\x93NUMPY\x01\x00" + struct.pack("<H", len(real_header)) + real_header
        parsed = hvcm_npy.parse_header(prefix)
        assert parsed["data_offset"] == 128 and parsed["header_len"] == 118, parsed
        hvcm_npy.check_header(parsed, hvcm_npy.EXPECTED_FILE_BYTES)
        expect_error(lambda: hvcm_npy.check_header(parsed, hvcm_npy.EXPECTED_FILE_BYTES - 4), "real size mismatch")
    print("selftest_hvcm_npy=ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
