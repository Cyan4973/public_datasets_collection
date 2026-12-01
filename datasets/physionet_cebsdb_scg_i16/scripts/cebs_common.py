"""Shared constants and WFDB header parsing for the CEBS SCG recipe.

Used by validate_download.py and cebs_build.py. cebs_verify.py deliberately
does not import this module: it re-derives everything with its own header
parser, struct-based decoder and lattice estimator.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter
from pathlib import Path


DATASET_ID = "physionet_cebsdb_scg_i16"
SERIES_ID = "cebs_scg_chest_accel_5khz_i16"
NATURAL_RECORD_KIND = "complete_cebs_short_session_scg_channel"
SHA256SUMS_SHA256 = "75db8c9b809ef307aabeff2c0d1b780e1bb80d4df1044272ba0f980ed06f205e"
RECORDS_SHA256 = "e57a817f97c95cc265967a66e251591c65c52402ce733d5d4ad8bbecdd6e6dad"
EXPECTED_SHA256_ENTRIES = 185
EXPECTED_RECORDS_ENTRIES = 60

# Kept records: every distinct 5-minute session recording in the release.
#  - b001: basal session of subject 1 (its .dat is unique).
#  - p001..p020: post-music sessions. In release 1.0.0, b002.dat..b020.dat are
#    byte-identical to p002.dat..p020.dat (same SHA-256 in SHA256SUMS.txt) and
#    their WFDB checksums match the p headers, not the b headers, so the
#    original basal recordings of subjects 2-20 are not in the release. The
#    shared content is taken under the p name, whose header describes it.
#  - m001..m020 (50-minute music sessions) are not used; see README.
KEPT_RECORDS = ["b001"] + [f"p{n:03d}" for n in range(1, 21)]
DUPLICATE_PAIRS = [(f"b{n:03d}", f"p{n:03d}") for n in range(2, 21)]
SESSION_BY_PREFIX = {"b": "basal", "p": "post_music"}

SIGNAL_NAMES = ("I", "II", "RESP", "SCG")
SIGNAL_COUNT = 4
BYTES_PER_FRAME = SIGNAL_COUNT * 2
SAMPLING_FREQUENCY = "5000"
SCG_NAME = "SCG"

EXPECTED_DAT_BYTES = 250_880_400
EXPECTED_HEA_BYTES = 5_556
EXPECTED_TOTAL_FRAMES = 31_360_050
EXPECTED_SAMPLES = 21
EXPECTED_PRIMARY_VALUES = 31_360_050
EXPECTED_PRIMARY_BYTES = 62_720_100
EXPECTED_FRAMES = {"b001": 1_360_050, **{f"p{n:03d}": 1_500_000 for n in range(1, 21)}}

# Homogeneity assertions on every kept SCG channel. Each record's codes lie on
# one (generally non-integer) lattice step produced by the per-record
# range-normalizing gain; the full build on 2026-11-30 found estimated steps
# of 38.08-151.0 codes, with a lattice fit of 1.0 in every record.
MIN_DOMINANT_STEP = 30
MAX_DOMINANT_STEP = 200
MIN_LATTICE_FIT = 0.99
MAX_DISTINCT = 2048
MIN_DISTINCT = 64
MIN_TRANSITION_FRACTION = 0.05
MAX_RAIL_FRACTION = 0.01

RECORD_LINE = re.compile(r"([bmp][0-9]{3}) +4 +5000 +([0-9]+)")
SIGNAL_LINE = re.compile(
    r"([bmp][0-9]{3})\.dat +16 +([0-9]+(?:\.[0-9]+)?)\((-?[0-9]+)\)/mV"
    r" +(-?[0-9]+) +(-?[0-9]+) +(-?[0-9]+) +(-?[0-9]+) +(-?[0-9]+) +(\S+)"
)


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


def parse_header(path: Path, record_id: str) -> dict[str, object]:
    """Parse one CEBS WFDB header.

    Lines are stripped (the release has trailing spaces) and '#' comment
    lines ('#Baseline for subject 1', ...) are ignored. Field order per WFDB:
    file, format, gain(baseline)/units, ADC resolution, ADC zero, initial
    value, checksum, block size, description. The release writes 0 for ADC
    resolution, ADC zero and initial value; only the checksum is checkable.
    """
    text = path.read_text(encoding="latin-1")
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line and not line.startswith("#")]
    if len(lines) != SIGNAL_COUNT + 1:
        raise ValueError(f"{record_id}: expected {SIGNAL_COUNT} signal lines, got {len(lines) - 1}")
    match = RECORD_LINE.fullmatch(lines[0])
    if not match or match.group(1) != record_id:
        raise ValueError(f"{record_id}: unexpected record line {lines[0]!r}")
    frames = int(match.group(2))
    if frames <= 0:
        raise ValueError(f"{record_id}: non-positive frame count")
    signals = []
    for index, line in enumerate(lines[1:]):
        sig = SIGNAL_LINE.fullmatch(line)
        if not sig or sig.group(1) != record_id:
            raise ValueError(f"{record_id}: unexpected signal line {line!r}")
        name = sig.group(9)
        if name != SIGNAL_NAMES[index]:
            raise ValueError(f"{record_id}: signal {index} is {name!r}, expected {SIGNAL_NAMES[index]!r}")
        if sig.group(8) != "0":
            raise ValueError(f"{record_id}: non-zero block size")
        signals.append({
            "index": index,
            "name": name,
            "gain_text": sig.group(2),
            "gain_per_mv": float(sig.group(2)),
            "baseline": int(sig.group(3)),
            "checksum": int(sig.group(7)),
        })
    return {"record_id": record_id, "frames": frames, "signals": signals}


def scg_signal(header: dict[str, object]) -> dict[str, object]:
    matches = [s for s in header["signals"] if s["name"] == SCG_NAME]
    if len(matches) != 1:
        raise ValueError(f"{header['record_id']}: expected exactly one SCG signal")
    return matches[0]


def wfdb_checksum(values) -> int:
    total = sum(values) & 0xFFFF
    return total - 0x10000 if total >= 0x8000 else total


def lattice_profile(values) -> dict[str, object]:
    """Lattice step from the gaps between sorted distinct values, and fit.

    The rails (+/-32767) and the WFDB invalid code (-32768) are excluded from
    the distinct-value set. dominant_step is the most common gap between
    consecutive distinct values. The real-valued estimated_step averages the
    gaps within 1 code of the dominant gap, then refines it over the gaps
    within 1 code of m*step for m = 1..4 (normalised by m). The step is taken
    from value gaps rather than from |delta| because in noisy records the most
    common |delta| is a multiple of the step (p004: |delta| 149 = 3 x 49.65).
    lattice_fit is the fraction of non-zero |delta| values within 1 code of
    an integer multiple of estimated_step. dominant_abs_delta is reported for
    information only.
    """
    deltas = Counter(abs(b - a) for a, b in zip(values, values[1:]))
    zero = deltas.pop(0, 0)
    nonzero = sum(deltas.values())
    levels = sorted(v for v in set(values) if -32767 < v < 32767)
    gaps = Counter(b - a for a, b in zip(levels, levels[1:]))
    if not nonzero or not gaps:
        return {"zero_delta_fraction": 1.0, "dominant_step": 0, "estimated_step": 0.0,
                "lattice_fit": 0.0, "dominant_abs_delta": 0}
    dominant = max(gaps, key=lambda k: (gaps[k], -k))
    window = [dominant - 1, dominant, dominant + 1]
    step = sum(k * gaps.get(k, 0) for k in window) / sum(gaps.get(k, 0) for k in window)
    num = den = 0.0
    for m in range(1, 5):
        for k, count in gaps.items():
            if abs(k - m * step) <= 1.0:
                num += k * count
                den += m * count
    step = num / den
    fit = sum(v for k, v in deltas.items() if abs(k - round(k / step) * step) <= 1.0) / nonzero
    return {
        "zero_delta_fraction": round(zero / (len(values) - 1), 6),
        "dominant_step": dominant,
        "estimated_step": round(step, 4),
        "lattice_fit": round(fit, 6),
        "dominant_abs_delta": max(deltas, key=lambda k: (deltas[k], -k)),
    }
