#!/usr/bin/env python3
"""Pure-stdlib NAIF DAF/SPK reader for the MSL / M2020 rover surface-location
SPK recipe.

DAF layout (NAIF "DAF Required Reading"):

* record 1 (1024 bytes) is the file record: LOCIDW (8 chars, 'DAF/SPK '),
  ND, NI (int32), LOCIFN (60 chars), FWARD, BWARD, FREE (int32), LOCFMT
  (8 chars at byte 88, 'BIG-IEEE' or 'LTL-IEEE'), and the FTP validation
  string at bytes 699..727.
* summary records form a doubly linked list starting at FWARD: three control
  doubles NEXT, PREV, NSUM, then NSUM summaries of ND doubles + NI int32
  (packed into ceil(NI/2) doubles). For SPK: ND = 2 (start/stop epoch, TDB
  seconds past J2000), NI = 6 (target, centre, frame, data type, start word,
  end word). Words are 1-based 8-byte addresses into the file.

SPK data type 9 (Lagrange interpolation, unequal time steps) segment:

    N states of 6 doubles [x, y, z, vx, vy, vz]   (km, km/s)
    N epochs (TDB seconds past J2000), non-decreasing
    floor((N-1)/100) epoch directory entries (epochs 100, 200, ...)
    polynomial degree, N

Only state word 1 (x) of every state is emitted. Doubles are copied
bit-exactly: the stored IEEE-754 word is byte-swapped to little-endian when
the file is BIG-IEEE, with no float arithmetic.
"""
from __future__ import annotations

import array
import math
import struct
import sys

DAF_RECORD_BYTES = 1024
WORD_BYTES = 8
SPK_IDWORD = b"DAF/SPK "
SPK_ND = 2
SPK_NI = 6
SUMMARY_WORDS = SPK_ND + (SPK_NI + 1) // 2  # 5 doubles = 40 bytes
SUMMARIES_PER_RECORD = (DAF_RECORD_BYTES - 3 * WORD_BYTES) // (SUMMARY_WORDS * WORD_BYTES)  # 25

ROVER_TARGET = {"msl": -76, "m2020": -168}
MARS_CENTER = 499
IAU_MARS_FRAME = 10014
ROVER_SPK_TYPE = 9


class SPKError(ValueError):
    pass


def endian_prefix(binary_format: bytes) -> str:
    if binary_format == b"BIG-IEEE":
        return ">"
    if binary_format == b"LTL-IEEE":
        return "<"
    raise SPKError(f"unsupported DAF binary format {binary_format!r}")


def parse_file_record(record: bytes) -> dict:
    if len(record) < DAF_RECORD_BYTES:
        raise SPKError(f"DAF file record must be {DAF_RECORD_BYTES} bytes, got {len(record)}")
    record = record[:DAF_RECORD_BYTES]
    if record[:8] != SPK_IDWORD:
        raise SPKError(f"not a DAF/SPK file: identification word {record[:8]!r}")
    binary_format = record[88:96]
    endian = endian_prefix(binary_format)
    nd, ni = struct.unpack_from(endian + "ii", record, 8)
    if (nd, ni) != (SPK_ND, SPK_NI):
        raise SPKError(f"unexpected SPK summary dimensions ND={nd} NI={ni}")
    internal_name = record[16:76].decode("ascii", errors="replace").rstrip(" \x00")
    fward, bward, free = struct.unpack_from(endian + "iii", record, 76)
    if fward < 2 or bward < fward or free < 1:
        raise SPKError(f"implausible DAF pointers FWARD={fward} BWARD={bward} FREE={free}")
    ftpstr = record[699:727]
    if not ftpstr.startswith(b"FTPSTR:") or not ftpstr.endswith(b":ENDFTP"):
        raise SPKError("DAF FTP validation string is missing or corrupted")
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
        raise SPKError(f"summary record {record_number} must be {DAF_RECORD_BYTES} bytes")
    nxt, prv, nsum = struct.unpack_from(endian + "ddd", record, 0)
    for label, value in (("NEXT", nxt), ("PREV", prv), ("NSUM", nsum)):
        if not math.isfinite(value) or value != int(value) or value < 0:
            raise SPKError(f"summary record {record_number}: non-integral {label}={value!r}")
    nsum_i = int(nsum)
    if nsum_i > SUMMARIES_PER_RECORD:
        raise SPKError(f"summary record {record_number}: NSUM={nsum_i} exceeds capacity {SUMMARIES_PER_RECORD}")
    summaries = []
    for index in range(nsum_i):
        offset = 3 * WORD_BYTES + index * SUMMARY_WORDS * WORD_BYTES
        begin, end = struct.unpack_from(endian + "dd", record, offset)
        target, center, frame, data_type, start, stop = struct.unpack_from(endian + "6i", record, offset + 16)
        summaries.append(
            {
                "et_begin": begin,
                "et_end": end,
                "target": target,
                "center": center,
                "frame": frame,
                "data_type": data_type,
                "start_word": start,
                "end_word": stop,
            }
        )
    return {"record_number": record_number, "next": int(nxt), "prev": int(prv), "nsum": nsum_i, "summaries": summaries}


def walk_summaries(read_record, header: dict, n_records: int | None = None) -> list[dict]:
    """Walk the summary chain. read_record(n) returns the 1024 bytes of record n."""
    summaries: list[dict] = []
    number = header["fward"]
    previous = 0
    seen = set()
    while number:
        if number in seen or (n_records is not None and number > n_records):
            raise SPKError(f"summary chain points to invalid record {number}")
        seen.add(number)
        parsed = parse_summary_record(read_record(number), header["endian"], number)
        if parsed["prev"] != previous:
            raise SPKError(f"summary record {number}: PREV={parsed['prev']} expected {previous}")
        for s in parsed["summaries"]:
            s["summary_record"] = number
        summaries.extend(parsed["summaries"])
        previous, number = number, parsed["next"]
    if previous != header["bward"]:
        raise SPKError(f"summary chain ends at record {previous}, BWARD={header['bward']}")
    return summaries


def read_kernel(blob: bytes) -> tuple[dict, list[dict]]:
    """Parse the file record and walk the full summary chain of a whole SPK."""
    if len(blob) % DAF_RECORD_BYTES:
        raise SPKError(f"file size {len(blob)} is not a whole number of DAF records")
    header = parse_file_record(blob[:DAF_RECORD_BYTES])
    n_records = len(blob) // DAF_RECORD_BYTES

    def rec(n: int) -> bytes:
        return blob[(n - 1) * DAF_RECORD_BYTES : n * DAF_RECORD_BYTES]

    summaries = walk_summaries(rec, header, n_records)
    if not summaries:
        raise SPKError("kernel has no segments")
    for s in summaries:
        if s["start_word"] < 1 or s["end_word"] < s["start_word"] or s["end_word"] * WORD_BYTES > len(blob):
            raise SPKError(f"segment word range {s['start_word']}..{s['end_word']} outside file")
    return header, summaries


def rover_segments(summaries: list[dict], rover: str) -> list[dict]:
    """Segments for the rover body, any centre/frame/type (selection is checked separately)."""
    target = ROVER_TARGET[rover]
    return [s for s in summaries if s["target"] == target]


def select_rover_segments(summaries: list[dict], rover: str) -> list[dict]:
    """All segments describing the rover body, in time order.

    Every segment with target = rover must be centre 499, frame 10014
    (IAU_MARS), type 9. Most kernels hold exactly one; the SPKMERGE kernel
    msl_surf_rover_loc_0000_2003 holds five, because a type-9 segment holds at
    most 9999 states. Sorted by start epoch, the segments must abut exactly
    (each et_begin equals the previous et_end) so that concatenating them is
    the kernel's single rover track with no gap or overlap.
    """
    target = ROVER_TARGET[rover]
    body = rover_segments(summaries, rover)
    if not body:
        raise SPKError(f"no segment describes target {target}")
    for s in body:
        if (s["center"], s["frame"], s["data_type"]) != (MARS_CENTER, IAU_MARS_FRAME, ROVER_SPK_TYPE):
            raise SPKError(
                f"rover segment with centre {s['center']} frame {s['frame']} type {s['data_type']} "
                "(expected centre 499, frame 10014, type 9)"
            )
    body = sorted(body, key=lambda s: (s["et_begin"], s["et_end"]))
    for prev, cur in zip(body, body[1:]):
        if cur["et_begin"] != prev["et_end"]:
            raise SPKError(f"rover segments do not abut: {prev['et_end']!r} -> {cur['et_begin']!r}")
    for s in body:
        if not s["et_end"] > s["et_begin"]:
            raise SPKError("rover segment with empty coverage")
    return body


def type9_expected_length(n: int) -> int:
    return 6 * n + n + (n - 1) // 100 + 2


def decode_type9(blob: bytes, seg: dict, endian: str) -> dict:
    """Validate a type-9 segment and return its typed arrays (native doubles)."""
    start = (seg["start_word"] - 1) * WORD_BYTES
    end = seg["end_word"] * WORD_BYTES
    words = seg["end_word"] - seg["start_word"] + 1
    if words < 9:
        raise SPKError("type-9 segment too short")
    degree, n_f = struct.unpack_from(endian + "dd", blob, end - 2 * WORD_BYTES)
    if not (math.isfinite(n_f) and n_f == int(n_f) and n_f >= 2):
        raise SPKError(f"bad state count N={n_f!r}")
    n = int(n_f)
    if not (math.isfinite(degree) and degree == int(degree) and 1 <= degree <= 27):
        raise SPKError(f"bad polynomial degree {degree!r}")
    if type9_expected_length(n) != words:
        raise SPKError(f"type-9 length mismatch: N={n} implies {type9_expected_length(n)} words, descriptor has {words}")
    vals = array.array("d")
    vals.frombytes(blob[start:end])
    if endian == ">" and sys.byteorder == "little" or endian == "<" and sys.byteorder == "big":
        vals.byteswap()
    states = vals[: 6 * n]
    epochs = vals[6 * n : 7 * n]
    ndir = (n - 1) // 100
    directory = vals[7 * n : 7 * n + ndir]
    for v in vals[: 7 * n + ndir]:
        if not math.isfinite(v):
            raise SPKError("non-finite value in type-9 segment")
    for i in range(1, n):
        if epochs[i] < epochs[i - 1]:
            raise SPKError(f"epochs decrease at index {i}")
    for k in range(ndir):
        if directory[k] != epochs[100 * (k + 1) - 1]:
            raise SPKError(f"epoch directory entry {k} does not match epoch {100 * (k + 1)}")
    if epochs[0] > seg["et_begin"] or epochs[-1] < seg["et_end"]:
        raise SPKError("descriptor coverage not inside the epoch span")
    return {"n": n, "degree": int(degree), "states": states, "epochs": epochs}


def x_bytes_le(blob: bytes, seg: dict, endian: str, n: int) -> bytes:
    """State word 1 (x) of every state, little-endian, copied without arithmetic."""
    start = (seg["start_word"] - 1) * WORD_BYTES
    out = bytearray(8 * n)
    for i in range(n):
        w = blob[start + 48 * i : start + 48 * i + 8]
        out[8 * i : 8 * i + 8] = w[::-1] if endian == ">" else w
    return bytes(out)


def epoch_bytes_le(blob: bytes, seg: dict, endian: str, n: int) -> bytes:
    start = (seg["start_word"] - 1) * WORD_BYTES + 48 * n
    out = bytearray(8 * n)
    for i in range(n):
        w = blob[start + 8 * i : start + 8 * i + 8]
        out[8 * i : 8 * i + 8] = w[::-1] if endian == ">" else w
    return bytes(out)
