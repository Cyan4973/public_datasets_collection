"""Synthetic self-test of the prefix checker, build and verify (no network, temp dir only).

Writes a small synthetic .npy prefix with the pinned header and rows on the
gyro/accel lattices, runs check_prefix -> build -> verify end to end with
patched row counts, checks that the emitted bytes equal the source columns,
and checks that malformed inputs are rejected.
"""
from __future__ import annotations

import hashlib
import io
import math
import os
import random
import struct
import sys
import tempfile
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import imu_common as C  # noqa: E402
import build  # noqa: E402
import check_prefix  # noqa: E402
import verify  # noqa: E402

N = 3000


def make_rows(n: int, seed: int = 7) -> list[tuple]:
    rnd = random.Random(seed)
    rows, t = [], 0.0
    for i in range(n):
        t += 0.005 + rnd.choice((0.000012, 0.000016, 0.000018))
        gx = rnd.randint(95, 130) * C.GYRO_STEP
        gy = rnd.randint(10, 40) * C.GYRO_STEP
        gz = rnd.randint(-40, 80) * C.GYRO_STEP
        ax = rnd.randint(-1250, -1100) * C.ACCEL_STEP
        ay = rnd.randint(-380, -280) * C.ACCEL_STEP
        az = rnd.randint(8650, 8820) * C.ACCEL_STEP
        temp = 31.0 + rnd.randint(0, 600) / 512.0
        rows.append((t, gx, gy, gz, ax, ay, az, temp))
    rows[5] = (rows[5][0], -0.0) + rows[5][2:]  # negative zero must survive byte-exact
    return rows


def write_prefix(path: str, rows: list[tuple], header: bytes = C.HEADER) -> None:
    with open(path, "wb") as fh:
        fh.write(header)
        for r in rows:
            fh.write(struct.pack("<8d", *r))


def manifest_text(n: int) -> str:
    out = [f'dataset_id = "{C.DATASET_ID}"']
    for sid, col, role, step in C.SERIES:
        out += ["[[series]]", f'id = "{sid}"', f'role = "{role}"', 'numeric_kind = "float"',
                "bit_width = 64", "sample_count = 1", f"total_size_bytes = {8 * n}",
                f'output_path = "samples/{C.DATASET_ID}/{sid}/"']
    return "\n".join(out) + "\n"


def run(mod, *argv) -> int:
    sys.argv = [mod.__name__, *argv]
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            return mod.main()
    except C.ValidationError:
        return 1


def patch(n: int, path: str) -> None:
    C.PREFIX_ROWS = n
    C.PREFIX_BYTES = C.HEADER_LEN + n * C.ROW_BYTES
    data = open(path, "rb").read()
    C.WINDOW_PINS = [(0, 1000, hashlib.sha256(data[:1000]).hexdigest()),
                     (len(data) - 640, 640, hashlib.sha256(data[-640:]).hexdigest())]
    C.PREFIX_SHA256 = hashlib.sha256(data).hexdigest()


def expect_reject(label: str, rows: list[tuple], header: bytes = C.HEADER, tmp: str = "") -> None:
    p = os.path.join(tmp, "bad_" + label)
    write_prefix(p, rows, header)
    C.PREFIX_SHA256 = ""
    data = open(p, "rb").read()
    C.WINDOW_PINS = [(0, 64, hashlib.sha256(data[:64]).hexdigest())]
    C.PREFIX_ROWS = len(rows)
    C.PREFIX_BYTES = len(data)
    if run(check_prefix, p) == 0:
        raise SystemExit(f"selftest: check_prefix accepted malformed input '{label}'")


def main() -> int:
    saved = {k: getattr(C, k) for k in ("PREFIX_ROWS", "PREFIX_BYTES", "WINDOW_PINS", "PREFIX_SHA256")}
    assert len(C.HEADER) == C.HEADER_LEN == 80
    assert hashlib.sha256(C.HEADER).hexdigest() == C.HEADER_SHA256
    assert C.HEADER_LEN + C.FULL_ROWS * C.ROW_BYTES == C.FULL_SIZE
    assert saved["PREFIX_BYTES"] == 960_000_080
    # the first real source row (author-phase probe) sits on the lattice
    assert not C.lattice_failures([0.02982740420888747, 0.0290284558818637], C.GYRO_STEP)
    assert not C.lattice_failures([10.5045556640625, -1.4346166992187501], C.ACCEL_STEP)
    assert len(C.lattice_failures([0.0298, math.nan, math.inf, 40000 * C.GYRO_STEP], C.GYRO_STEP)) == 4

    with tempfile.TemporaryDirectory(prefix="tumvi_imu_selftest_") as tmp:
        data_root = os.path.join(tmp, "data")
        recipe = os.path.join(tmp, "recipe")
        dl = os.path.join(data_root, "downloads", C.DATASET_ID)
        os.makedirs(dl)
        os.makedirs(recipe)
        rows = make_rows(N)
        src = os.path.join(dl, C.PREFIX_NAME)
        write_prefix(src, rows)
        with open(os.path.join(recipe, "manifest.toml"), "w") as fh:
            fh.write(manifest_text(N))
        patch(N, src)
        old_chunk = C.CHUNK_ROWS
        C.CHUNK_ROWS = 700  # exercise multi-chunk paths with a ragged last chunk
        assert run(check_prefix, src) == 0, "check_prefix rejected valid synthetic prefix"
        assert run(build, data_root, recipe) == 0, "build failed on synthetic prefix"
        for sid, col, role, step in C.SERIES:
            got = open(os.path.join(data_root, "samples", C.DATASET_ID, sid, C.SAMPLE_NAME), "rb").read()
            want = b"".join(struct.pack("<d", r[col]) for r in rows)
            assert got == want, f"{sid}: emitted bytes differ from source column"
        assert run(verify, data_root, recipe) == 0, "verify failed on synthetic build"

        # tampering with a sample must be caught by verify
        p = os.path.join(data_root, "samples", C.DATASET_ID, "accel_z", C.SAMPLE_NAME)
        b = bytearray(open(p, "rb").read())
        b[8 * 17:8 * 18] = struct.pack("<d", rows[17][6] + C.ACCEL_STEP)
        open(p, "wb").write(bytes(b))
        assert run(verify, data_root, recipe) != 0, "verify accepted a tampered sample"
        C.CHUNK_ROWS = old_chunk

        # malformed inputs must be rejected by check_prefix
        bad = list(rows)
        bad[100] = bad[100][:1] + (bad[100][1] + 1e-7,) + bad[100][2:]
        expect_reject("off_lattice_gyro", bad, tmp=tmp)
        bad = list(rows)
        bad[200] = bad[200][:6] + (math.nan,) + bad[200][7:]
        expect_reject("nan_accel", bad, tmp=tmp)
        bad = list(rows)
        bad[300] = bad[300][:7] + (math.inf,)
        expect_reject("inf_temperature", bad, tmp=tmp)
        bad = list(rows)
        bad[400] = (bad[399][0],) + bad[400][1:]
        expect_reject("repeated_timestamp", bad, tmp=tmp)
        expect_reject("header_shape", rows, C.HEADER.replace(b"79964381", b"79964382"), tmp=tmp)
        expect_reject("header_dtype", rows, C.HEADER.replace(b"<f8", b">f8"), tmp=tmp)
        # wrong size
        p = os.path.join(tmp, "short")
        write_prefix(p, rows)
        patch(N, p)
        with open(p, "ab") as fh:
            fh.write(b"\0" * 64)
        if run(check_prefix, p) == 0:
            raise SystemExit("selftest: check_prefix accepted wrong size")

    for k, v in saved.items():
        setattr(C, k, v)
    print("selftest OK: synthetic check_prefix/build/verify round trip and 8 rejection cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
