"""Pure-stdlib reader for the SNS HVCM CCL.npy waveform tensor.

CCL.npy (Mendeley Data kbbrw99vh8 v5) is an NPY v1 file holding a C-order
little-endian float32 tensor of shape (pulses, 4500 time samples, 14
channels).  Each pulse is therefore one contiguous 4500 x 14 block in which
the 14 channels are interleaved; channel c of a pulse is the stride-14 slice
starting at element c.  Nothing is converted: the native IEEE-754 float32
bit patterns are copied unchanged.
"""
from __future__ import annotations

import ast
import hashlib
import math
import struct
import sys
from array import array
from pathlib import Path

MAGIC = b"\x93NUMPY"
EXPECTED_DESCR = "<f4"
EXPECTED_SHAPE = (2057, 4500, 14)
EXPECTED_SHAPE_TEXT = "(2057, 4500, 14)"
EXPECTED_FILE_BYTES = 518_364_128
EXPECTED_SHA256 = "80a142040755d88fe4bc35a4be0e9b6ac74c5694544af6fa4ae333a9455c579d"
SAMPLE_INTERVAL_NS = 400
# Excluding more than this fraction of a channel's pulse records means the
# decode or the upstream file changed; fail instead of shipping a thin series.
MAX_EXCLUDED_FRACTION = 0.02
# A pulse-channel record with fewer distinct values than this is a dead or
# disconnected sensor trace (flat digitizer noise), not a waveform.  In CCL.npy
# such traces occur only for A+IGBT-I in 33 otherwise normal pulses (about 10
# levels around -11.5); every live record has at least 42 distinct values.
MIN_DISTINCT_VALUES = 16
# A pulse whose MOD-V peak stays below this did not fire (the modulator stayed
# idle and every channel is baseline noise).  In CCL.npy idle pulses peak at
# <= 358 while every firing pulse peaks at >= 5,582 (nominal ~1.2e5-1.45e5).
MOD_V_CHANNEL = 9
IDLE_MOD_V_PEAK = 1000.0

# (channel index, publisher label from load_dataset.py, series id, short description)
CHANNELS = [
    (0, "A+IGBT-I", "a_plus_igbt_i_f32", "IGBT current, H-bridge phase A, switch position '+'"),
    (1, "A+*IGBT-I", "a_plus_star_igbt_i_f32", "IGBT current, H-bridge phase A, complementary switch position '+*'"),
    (2, "B+IGBT-I", "b_plus_igbt_i_f32", "IGBT current, H-bridge phase B, switch position '+'"),
    (3, "B+*IGBT-I", "b_plus_star_igbt_i_f32", "IGBT current, H-bridge phase B, complementary switch position '+*'"),
    (4, "C+IGBT-I", "c_plus_igbt_i_f32", "IGBT current, H-bridge phase C, switch position '+'"),
    (5, "C+*IGBT-I", "c_plus_star_igbt_i_f32", "IGBT current, H-bridge phase C, complementary switch position '+*'"),
    (6, "A-FLUX", "a_flux_f32", "boost-transformer magnetic flux, phase A"),
    (7, "B-FLUX", "b_flux_f32", "boost-transformer magnetic flux, phase B"),
    (8, "C-FLUX", "c_flux_f32", "boost-transformer magnetic flux, phase C"),
    (9, "MOD-V", "mod_v_f32", "modulator output (klystron cathode) voltage"),
    (10, "MOD-I", "mod_i_f32", "modulator output current"),
    (11, "CB-I", "cb_i_f32", "capacitor-bank current"),
    (12, "CB-V", "cb_v_f32", "capacitor-bank voltage"),
    (13, "DV/DT", "dv_dt_f32", "time derivative of the modulator voltage"),
]
CHANNEL_LABELS = [label for _, label, _, _ in CHANNELS]


class NpyError(ValueError):
    pass


def parse_header(prefix: bytes) -> dict:
    """Parse an NPY v1/v2/v3 header from the first bytes of a file."""
    if len(prefix) < 10 or prefix[:6] != MAGIC:
        raise NpyError("missing \\x93NUMPY magic")
    major, minor = prefix[6], prefix[7]
    if major == 1:
        header_len = struct.unpack_from("<H", prefix, 8)[0]
        start = 10
    elif major in (2, 3):
        if len(prefix) < 12:
            raise NpyError("truncated v2 header")
        header_len = struct.unpack_from("<I", prefix, 8)[0]
        start = 12
    else:
        raise NpyError(f"unsupported NPY version {major}.{minor}")
    end = start + header_len
    if len(prefix) < end:
        raise NpyError("prefix shorter than declared header")
    raw = prefix[start:end]
    if not raw.endswith(b"\n"):
        raise NpyError("NPY header does not end with newline")
    text = raw.decode("latin-1")
    try:
        meta = ast.literal_eval(text.strip())
    except (ValueError, SyntaxError) as exc:
        raise NpyError(f"unparseable NPY header dict: {text!r}") from exc
    if not isinstance(meta, dict) or set(meta) != {"descr", "fortran_order", "shape"}:
        raise NpyError(f"unexpected NPY header keys: {text!r}")
    if end % 16 != 0 and major == 1:
        # numpy aligns the data offset to 16 (64 since numpy 1.x for new files);
        # an unaligned offset means a hand-made or damaged header.
        raise NpyError(f"data offset {end} is not 16-byte aligned")
    return {
        "version": (major, minor),
        "header_len": header_len,
        "data_offset": end,
        "descr": meta["descr"],
        "fortran_order": meta["fortran_order"],
        "shape": tuple(meta["shape"]),
        "header_text": text,
    }


def check_header(header: dict, file_size: int, expected_shape=EXPECTED_SHAPE, shape_text=EXPECTED_SHAPE_TEXT) -> None:
    if header["version"][0] != 1:
        raise NpyError(f"expected NPY v1, got {header['version']}")
    if header["descr"] != EXPECTED_DESCR:
        raise NpyError(f"descr {header['descr']!r} != {EXPECTED_DESCR!r}")
    if header["fortran_order"] is not False:
        raise NpyError("fortran_order is not False")
    if header["shape"] != tuple(expected_shape):
        raise NpyError(f"shape {header['shape']} != {tuple(expected_shape)}")
    if f"'shape': {shape_text}" not in header["header_text"]:
        raise NpyError(f"shape string {shape_text!r} not found verbatim in header")
    n_pulses, n_times, n_ch = expected_shape
    expected = header["data_offset"] + n_pulses * n_times * n_ch * 4
    if expected != file_size:
        raise NpyError(f"data offset + payload = {expected} != file size {file_size}")


def open_checked(path: Path, expected_shape=EXPECTED_SHAPE, shape_text=EXPECTED_SHAPE_TEXT) -> dict:
    with path.open("rb") as handle:
        prefix = handle.read(4096)
    header = parse_header(prefix)
    check_header(header, path.stat().st_size, expected_shape, shape_text)
    return header


def iter_pulse_blocks(path: Path, header: dict):
    n_pulses, n_times, n_ch = header["shape"]
    block = n_times * n_ch * 4
    with path.open("rb") as handle:
        handle.seek(header["data_offset"])
        for pulse in range(n_pulses):
            data = handle.read(block)
            if len(data) != block:
                raise NpyError(f"truncated pulse block {pulse}")
            yield pulse, data
        if handle.read(1):
            raise NpyError("trailing bytes after the declared tensor")


def deinterleave(block: bytes, n_ch: int) -> list[array]:
    """Split one C-order (times, channels) float32 LE block into per-channel arrays."""
    values = array("f")
    if values.itemsize != 4:
        raise NpyError("platform float is not 4 bytes")
    values.frombytes(block)
    if sys.byteorder != "little":
        values.byteswap()
    return [values[c::n_ch] for c in range(n_ch)]


def to_le_bytes(values: array) -> bytes:
    if sys.byteorder != "little":
        swapped = array("f", values)
        swapped.byteswap()
        return swapped.tobytes()
    return values.tobytes()


def record_status(values) -> str:
    """'ok', 'nonfinite', 'constant' or 'low_diversity' for one pulse-channel record."""
    for v in values:
        if not math.isfinite(v):
            return "nonfinite"
    distinct = len(set(values))
    if distinct == 1:
        return "constant"
    if distinct < MIN_DISTINCT_VALUES:
        return "low_diversity"
    return "ok"


def pulse_is_idle(channels) -> bool:
    """True when the MOD-V peak of a de-interleaved pulse is below IDLE_MOD_V_PEAK."""
    return max(channels[MOD_V_CHANNEL]) < IDLE_MOD_V_PEAK


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(8 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def main(argv: list[str]) -> int:
    """CLI: hvcm_npy.py check <CCL.npy>  -- header/size validation only."""
    if len(argv) != 3 or argv[1] != "check":
        print("usage: hvcm_npy.py check <CCL.npy>", file=sys.stderr)
        return 2
    path = Path(argv[2])
    header = open_checked(path)
    n_pulses, n_times, n_ch = header["shape"]
    # Spot-check the first and last pulse blocks decode to finite values.
    with path.open("rb") as handle:
        block = n_times * n_ch * 4
        for pulse in (0, n_pulses - 1):
            handle.seek(header["data_offset"] + pulse * block)
            chans = deinterleave(handle.read(block), n_ch)
            bad = [CHANNEL_LABELS[c] for c, arr in enumerate(chans) if record_status(arr) == "nonfinite"]
            if bad:
                raise NpyError(f"pulse {pulse}: non-finite values in {bad}")
    print(
        f"npy_validation=ok version={header['version'][0]}.{header['version'][1]} "
        f"header_len={header['header_len']} data_offset={header['data_offset']} "
        f"descr={header['descr']} fortran_order={header['fortran_order']} shape={header['shape']} "
        f"bytes={path.stat().st_size}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
