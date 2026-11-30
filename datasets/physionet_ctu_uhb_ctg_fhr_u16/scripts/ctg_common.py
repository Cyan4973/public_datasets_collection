"""Shared constants and WFDB header parsing for the CTU-UHB CTG FHR recipe.

Used by validate_download.py and ctg_build.py. ctg_verify.py deliberately does
not import this module so that verification re-derives everything with its own
parser and decoder.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path


DATASET_ID = "physionet_ctu_uhb_ctg_fhr_u16"
SERIES_ID = "ctu_uhb_ctg_fhr_u16"
NATURAL_RECORD_KIND = "complete_ctu_uhb_intrapartum_ctg_recording_fhr_channel"
SOURCE_BASE = "https://physionet-open.s3.amazonaws.com/ctu-uhb-ctgdb/1.0.0/"
SHA256SUMS_SHA256 = "48f264e5ac64b2727014635bf71efe7dd6d52c948e2b8caa5f93067bafddcd0c"

EXPECTED_SHA256_ENTRIES = 1107  # 552 .hea + 552 .dat + RECORDS + ANNOTATIONS + wfdbcal
EXPECTED_RECORDS = 552
EXPECTED_RECORDS_1XXX = 506
EXPECTED_RECORDS_2XXX = 46
EXPECTED_DAT_BYTES = 39_300_708
EXPECTED_HEA_BYTES = 511_596
EXPECTED_TOTAL_FRAMES = 9_825_177
EXPECTED_PRIMARY_VALUES = EXPECTED_TOTAL_FRAMES
EXPECTED_PRIMARY_BYTES = 2 * EXPECTED_TOTAL_FRAMES
# '#Rec. type' header comment (signal acquisition, not an outcome field):
# 1 = external Doppler ultrasound, 2 = direct fetal scalp electrode (DECG),
# 12 = ultrasound then switched to scalp electrode, -1 = not recorded.
EXPECTED_REC_TYPES = {"1": 413, "2": 102, "12": 35, "-1": 2}

SIGNAL_COUNT = 2
BYTES_PER_FRAME = 4
SAMPLING_FREQUENCY = "4"
FHR_GAIN = 100  # ADC units per bpm
FHR_LATTICE = 25  # every stored FHR code is a multiple of 25 (0.25 bpm)
SIGNAL_LOSS_CODE = 0
# Realized code resolution (disclosure, not a filter): gcd of the non-zero FHR
# codes per record, and the records whose trailing segment after the last
# non-multiple-of-100 code holds >= COARSE_TAIL_MIN_SHARE of their non-zero codes
# (switch from 25-code to 100-code resolution inside the recording).
EXPECTED_NONZERO_GCD_TALLY = {25: 506, 100: 46}
EXPECTED_GCD100_BY_REC_TYPE = {"1": 14, "2": 31, "12": 1}
COARSE_STEP = 100
COARSE_TAIL_MIN_SHARE = 0.10
EXPECTED_RESOLUTION_SWITCH_RECORDS = ["1064", "1091", "1098", "1352", "1405", "1482", "2012", "2014"]

# Non-degeneracy rules shared by build and verify.
MIN_DISTINCT = 32
MIN_TRANSITION_FRACTION = 0.02
MAX_ZERO_FRACTION = 0.9
ZERO_DOMINATED_FRACTION = 0.5

RECORD_PATTERN = re.compile(r"[12][0-9]{3}")
REC_TYPE_PATTERN = re.compile(r"^#Rec\. type\s+(-?[0-9]+)\s*$", re.MULTILINE)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_sha256sums(path: Path) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in path.read_text(encoding="ascii").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-f]{64}) +(\S+)", line.strip())
        if not match:
            raise ValueError(f"malformed SHA256SUMS line: {line!r}")
        if match.group(2) in sums:
            raise ValueError(f"duplicate SHA256SUMS entry: {match.group(2)}")
        sums[match.group(2)] = match.group(1)
    return sums


def read_records(path: Path) -> list[str]:
    """Return record ids (e.g. 1001) in official RECORDS order."""
    ids = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line.strip():
            continue
        if not RECORD_PATTERN.fullmatch(line.strip()):
            raise ValueError(f"unexpected RECORDS entry: {line!r}")
        ids.append(line.strip())
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate RECORDS entries")
    return ids


def parse_header(path: Path, record_id: str) -> dict[str, object]:
    """Parse and validate one CTU-UHB WFDB header.

    Only the record line, the two signal lines and the '#Rec. type' comment
    are read; every other comment (clinical and outcome fields) is ignored.
    """
    text = path.read_text(encoding="ascii")
    lines = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    if len(lines) != SIGNAL_COUNT + 1:
        raise ValueError(f"{record_id}: expected {SIGNAL_COUNT} signal lines, got {len(lines) - 1}")
    record_fields = lines[0].split()
    if len(record_fields) != 4 or record_fields[0] != record_id:
        raise ValueError(f"{record_id}: unexpected record line {lines[0]!r}")
    if record_fields[1] != str(SIGNAL_COUNT) or record_fields[2] != SAMPLING_FREQUENCY:
        raise ValueError(f"{record_id}: record line deviates (signals/frequency): {lines[0]!r}")
    frames = int(record_fields[3])
    if frames <= 0:
        raise ValueError(f"{record_id}: non-positive frame count")
    expected = (
        (f"{record_id}.dat", "16", "100(0)/bpm", "12", "0", "0", "FHR"),
        (f"{record_id}.dat", "16", "100/nd", "12", "0", "0", "UC"),
    )
    signals = []
    for index, line in enumerate(lines[1:]):
        fields = line.split()
        if len(fields) != 9:
            raise ValueError(f"{record_id}: unexpected signal line {line!r}")
        filename, fmt, gain, resolution, zero, initial, checksum, block, name = fields
        if (filename, fmt, gain, resolution, zero, block, name) != expected[index]:
            raise ValueError(f"{record_id}: signal {index} deviates from the CTU-UHB layout: {line!r}")
        signals.append({"index": index, "name": name, "initial_value": int(initial), "checksum": int(checksum)})
    rec_types = REC_TYPE_PATTERN.findall(text)
    if len(rec_types) != 1 or rec_types[0] not in EXPECTED_REC_TYPES:
        raise ValueError(f"{record_id}: unexpected '#Rec. type' comment {rec_types}")
    return {"record_id": record_id, "frames": frames, "signals": signals, "rec_type": rec_types[0]}
