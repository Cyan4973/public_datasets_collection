#!/usr/bin/env python3
"""Pure-stdlib NAIF DAF/CK reader for the MSL / M2020 RSM gimbal recipe.

Adapted from datasets/naif_mro_sc_bus_attitude_ck_f64/scripts/ck_type3.py
(same DAF and CK type-3 layout rules), generalised to:

* whole local kernel files (not pre-cut segment ranges),
* both DAF binary formats (MSL kernels are BIG-IEEE, M2020 kernels switch
  from BIG-IEEE to LTL-IEEE at sol 299),
* several (instrument, reference-frame) pairs per file.

CK data type 3 segment layout (angular-velocity flag = 1):

    N pointing records of 7 doubles  [q0, q1, q2, q3, av1, av2, av3]
    N encoded-SCLK time tags
    floor((N-1)/100) time-tag directory entries (every 100th tag)
    NINTS interpolation-interval start times
    floor((NINTS-1)/100) interval-start directory entries
    NINTS, N

Only q0 (the scalar quaternion component, SPICE convention) is emitted. It is
copied bit-exactly: the stored IEEE double is byte-swapped to little-endian
when needed, with no float arithmetic.
"""
from __future__ import annotations

import array
import math
import struct
import sys

DAF_RECORD_BYTES = 1024
WORD_BYTES = 8
CK_IDWORD = b"DAF/CK  "
CK_ND = 2
CK_NI = 6
SUMMARY_WORDS = CK_ND + (CK_NI + 1) // 2  # 5 doubles = 40 bytes
SUMMARIES_PER_RECORD = (DAF_RECORD_BYTES - 3 * WORD_BYTES) // (SUMMARY_WORDS * WORD_BYTES)  # 25
QUATERNION_NORM_TOLERANCE = 1e-9
OFF_AXIS_TOLERANCE = 0.0  # observed exactly 0.0 in every probed record

# (rover, gimbal) -> (instrument id, reference frame id, rotation axis index
# in the SPICE quaternion [q0, q1, q2, q3]). Azimuth rotates about Z (q3),
# elevation about Y (q2): MSOPCK setups "Rotation in the segment is by AZ
# about Z axis" / "by EL about the Y axis".
GIMBALS = {
    ("msl", "azimuth"): (-76202, -76201, 3),
    ("msl", "elevation"): (-76204, -76203, 2),
    ("m2020", "azimuth"): (-168202, -168201, 3),
    ("m2020", "elevation"): (-168204, -168203, 2),
}
EXPECTED_TYPE = 3
EXPECTED_AV_FLAG = 1


class CKError(ValueError):
    pass


def endian_prefix(binary_format: bytes) -> str:
    if binary_format == b"BIG-IEEE":
        return ">"
    if binary_format == b"LTL-IEEE":
        return "<"
    raise CKError(f"unsupported DAF binary format {binary_format!r}")


def parse_file_record(record: bytes) -> dict:
    if len(record) < DAF_RECORD_BYTES:
        raise CKError(f"DAF file record must be {DAF_RECORD_BYTES} bytes, got {len(record)}")
    record = record[:DAF_RECORD_BYTES]
    if record[:8] != CK_IDWORD:
        raise CKError(f"not a DAF/CK file: identification word {record[:8]!r}")
    binary_format = record[88:96]
    endian = endian_prefix(binary_format)
    nd, ni = struct.unpack_from(endian + "ii", record, 8)
    if (nd, ni) != (CK_ND, CK_NI):
        raise CKError(f"unexpected CK summary dimensions ND={nd} NI={ni}")
    internal_name = record[16:76].decode("ascii", errors="replace").rstrip(" \x00")
    fward, bward, free = struct.unpack_from(endian + "iii", record, 76)
    if fward < 2 or bward < fward or free < 1:
        raise CKError(f"implausible DAF pointers FWARD={fward} BWARD={bward} FREE={free}")
    ftpstr = record[699:727]
    if not ftpstr.startswith(b"FTPSTR:") or not ftpstr.endswith(b":ENDFTP"):
        raise CKError("DAF FTP validation string is missing or corrupted")
    return {
        "endian": endian,
        "binary_format": binary_format.decode("ascii"),
        "internal_name": internal_name,
        "fward": fward,
        "bward": bward,
        "free": free,
    }


def parse_summary_record(record: bytes, endian: str, record_number: int) -> dict:
    if len(record) != DAF_RECORD_BYTES:
        raise CKError(f"summary record {record_number} must be {DAF_RECORD_BYTES} bytes")
    nxt, prv, nsum = struct.unpack_from(endian + "ddd", record, 0)
    for label, value in (("NEXT", nxt), ("PREV", prv), ("NSUM", nsum)):
        if not math.isfinite(value) or value != int(value) or value < 0:
            raise CKError(f"summary record {record_number}: non-integral {label}={value!r}")
    nsum_i = int(nsum)
    if nsum_i > SUMMARIES_PER_RECORD:
        raise CKError(f"summary record {record_number}: NSUM={nsum_i} exceeds capacity {SUMMARIES_PER_RECORD}")
    summaries = []
    for index in range(nsum_i):
        offset = 3 * WORD_BYTES + index * SUMMARY_WORDS * WORD_BYTES
        begin, end = struct.unpack_from(endian + "dd", record, offset)
        inst, frame, data_type, av_flag, start, stop = struct.unpack_from(endian + "6i", record, offset + 16)
        summaries.append(
            {
                "sclk_begin": begin,
                "sclk_end": end,
                "instrument": inst,
                "frame": frame,
                "data_type": data_type,
                "av_flag": av_flag,
                "start_word": start,
                "end_word": stop,
            }
        )
    return {"record_number": record_number, "next": int(nxt), "prev": int(prv), "nsum": nsum_i, "summaries": summaries}


def read_kernel(blob: bytes) -> tuple[dict, list[dict]]:
    """Parse the file record and walk the full summary chain of a whole CK."""
    if len(blob) % DAF_RECORD_BYTES:
        raise CKError(f"file size {len(blob)} is not a whole number of DAF records")
    header = parse_file_record(blob[:DAF_RECORD_BYTES])
    n_records = len(blob) // DAF_RECORD_BYTES
    summaries: list[dict] = []
    number = header["fward"]
    previous = 0
    seen = set()
    while number:
        if number in seen or number > n_records:
            raise CKError(f"summary chain points to invalid record {number}")
        seen.add(number)
        rec = blob[(number - 1) * DAF_RECORD_BYTES : number * DAF_RECORD_BYTES]
        parsed = parse_summary_record(rec, header["endian"], number)
        if parsed["prev"] != previous:
            raise CKError(f"broken PREV pointer in summary record {number}")
        summaries.extend(parsed["summaries"])
        previous = number
        number = parsed["next"]
    if previous != header["bward"]:
        raise CKError(f"summary chain ends at record {previous}, BWARD={header['bward']}")
    if (header["free"] - 1) * WORD_BYTES > len(blob):
        raise CKError("DAF FREE address lies beyond the end of the file")
    for ordinal, item in enumerate(summaries):
        if item["start_word"] < 1 or item["end_word"] < item["start_word"]:
            raise CKError(f"segment {ordinal}: invalid word addresses")
        if item["end_word"] * WORD_BYTES > len(blob):
            raise CKError(f"segment {ordinal}: extends beyond the end of the file")
        if not (math.isfinite(item["sclk_begin"]) and math.isfinite(item["sclk_end"])) or item["sclk_begin"] > item["sclk_end"]:
            raise CKError(f"segment {ordinal}: invalid SCLK coverage")
    return header, summaries


def type3_expected_length(n: int, nints: int) -> int:
    return 7 * n + n + (n - 1) // 100 + nints + (nints - 1) // 100 + 2


def decode_words(raw: bytes, endian: str) -> array.array:
    if len(raw) % WORD_BYTES:
        raise CKError(f"segment byte length {len(raw)} is not a multiple of 8")
    words = array.array("d")
    if words.itemsize != WORD_BYTES:
        raise CKError("platform double is not 8 bytes")
    words.frombytes(raw)
    native = "<" if sys.byteorder == "little" else ">"
    if endian != native:
        words.byteswap()
    return words


def _exact_count(value: float, label: str) -> int:
    if not math.isfinite(value) or value != int(value) or value < 1:
        raise CKError(f"invalid type-3 {label} word {value!r}")
    return int(value)


def split_type3(raw: bytes, endian: str, summary: dict, axis: int, label: str = "segment") -> dict:
    """Validate one CK type-3 segment of a single-axis gimbal and extract q0.

    ``axis`` is the index (2 or 3) of the only quaternion vector component
    allowed to be non-zero.
    """
    words = decode_words(raw, endian)
    length = len(words)
    if length < 10:
        raise CKError(f"{label}: segment too short ({length} words)")
    nints = _exact_count(words[-2], "NINTS")
    n = _exact_count(words[-1], "N")
    expected = type3_expected_length(n, nints)
    if expected != length:
        raise CKError(f"{label}: length {length} != type-3 length {expected} (N={n}, NINTS={nints})")
    if nints > n:
        raise CKError(f"{label}: NINTS={nints} exceeds N={n}")

    epoch_offset = 7 * n
    epochs = words[epoch_offset : epoch_offset + n]
    dir_offset = epoch_offset + n
    n_dir = (n - 1) // 100
    epoch_dir = words[dir_offset : dir_offset + n_dir]
    ints_offset = dir_offset + n_dir
    starts = words[ints_offset : ints_offset + nints]
    n_int_dir = (nints - 1) // 100
    int_dir = words[ints_offset + nints : ints_offset + nints + n_int_dir]

    for index, value in enumerate(words[: 7 * n]):
        if not math.isfinite(value):
            raise CKError(f"{label}: non-finite pointing word at record {index // 7}")
    previous = -math.inf
    for index, tick in enumerate(epochs):
        if not math.isfinite(tick) or tick <= previous:
            raise CKError(f"{label}: epochs not strictly increasing at record {index}")
        previous = tick
    for j, value in enumerate(epoch_dir):
        if value != epochs[100 * (j + 1) - 1]:
            raise CKError(f"{label}: epoch directory entry {j} mismatch")
    if starts[0] != epochs[0]:
        raise CKError(f"{label}: first interval start differs from first epoch")
    epoch_set = set(epochs)
    previous = -math.inf
    for k, value in enumerate(starts):
        if value <= previous or value not in epoch_set:
            raise CKError(f"{label}: interval start {k} is not an increasing epoch")
        previous = value
    for j, value in enumerate(int_dir):
        if value != starts[100 * (j + 1) - 1]:
            raise CKError(f"{label}: interval directory entry {j} mismatch")
    if epochs[0] < summary["sclk_begin"] or epochs[-1] > summary["sclk_end"]:
        raise CKError(f"{label}: epochs fall outside the descriptor SCLK coverage")

    off_axes = [c for c in (1, 2, 3) if c != axis]
    worst_norm = 0.0
    worst_off = 0.0
    negative_q0 = 0
    for record in range(n):
        base = 7 * record
        q = words[base : base + 4]
        deviation = abs(math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2] + q[3] * q[3]) - 1.0)
        worst_norm = max(worst_norm, deviation)
        for c in off_axes:
            worst_off = max(worst_off, abs(q[c]))
        if q[0] < 0:
            negative_q0 += 1
    if worst_norm > QUATERNION_NORM_TOLERANCE:
        raise CKError(f"{label}: quaternion norm deviates from 1 by {worst_norm:.3e}")
    if worst_off > OFF_AXIS_TOLERANCE:
        raise CKError(f"{label}: off-axis quaternion components reach {worst_off!r}; not a single-axis rotation about q{axis}")

    q0 = array.array("d", words[0 : 7 * n : 7])
    if sys.byteorder != "little":
        q0.byteswap()
    return {
        "n": n,
        "nints": nints,
        "q0_le": q0.tobytes(),
        "first_epoch": epochs[0],
        "last_epoch": epochs[-1],
        "max_quaternion_norm_deviation": worst_norm,
        "negative_q0_count": negative_q0,
    }


def gimbal_segments(summaries: list[dict], rover: str, gimbal: str) -> list[tuple[int, dict]]:
    """Segments of one (instrument, frame) pair, type 3 only, in SCLK order."""
    inst, frame, _axis = GIMBALS[(rover, gimbal)]
    chosen = [
        (ordinal, s)
        for ordinal, s in enumerate(summaries)
        if s["instrument"] == inst and s["frame"] == frame and s["data_type"] == EXPECTED_TYPE
    ]
    for ordinal, s in chosen:
        if s["av_flag"] != EXPECTED_AV_FLAG:
            raise CKError(f"segment {ordinal}: angular-velocity flag {s['av_flag']} != 1")
    chosen.sort(key=lambda item: (item[1]["sclk_begin"], item[1]["sclk_end"], item[1]["start_word"]))
    return chosen


def check_known_pairs(summaries: list[dict], rover: str) -> None:
    """Every segment of an rsm_tlmenc kernel must belong to the rover's two gimbals."""
    allowed = {(GIMBALS[(rover, g)][0], GIMBALS[(rover, g)][1]) for g in ("azimuth", "elevation")}
    for ordinal, s in enumerate(summaries):
        if (s["instrument"], s["frame"]) not in allowed or s["data_type"] != EXPECTED_TYPE:
            raise CKError(f"segment {ordinal}: unexpected (inst, frame, type)=({s['instrument']}, {s['frame']}, {s['data_type']}) for {rover}")


def le_doubles(raw: bytes) -> array.array:
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return values
