"""Shared WFDB header parsing for the download validator and the build.

verify (mmg_verify.py) deliberately does not import this module.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

DATASET_ID = "physionet_mmgdb_sara_uterine_mmg_i16"
SERIES_ID = "mmgdb_sara_uterine_mmg_codes_i16"
EXPECTED_RECORDS = 25
EXPECTED_DAT_BYTES = 225_843_840
EXPECTED_FRAMES = 763_200
EXPECTED_VALUES = 112_921_920
ALLOWED_NSIG = (147, 148)
SAMPLING_FREQUENCY = "32"
EXCLUDED_RECORDS = ("sensorpositions",)


class HeaderError(ValueError):
    pass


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
        digest, name = line.split(None, 1)
        sums[name.strip()] = digest.lower()
    return sums


def read_records(path: Path) -> list[str]:
    records = [line.strip() for line in path.read_text(encoding="ascii").splitlines() if line.strip()]
    return [record for record in records if record not in EXCLUDED_RECORDS]


def parse_header(path: Path, record: str) -> dict:
    """Parse a WFDB single-segment header written by mat2wfdb for mmgdb."""
    lines = [line.rstrip() for line in path.read_text(encoding="ascii").splitlines()]
    body = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
    if not body:
        raise HeaderError(f"{path}: empty header")
    record_line = body[0].split()
    if len(record_line) != 4:
        raise HeaderError(f"{path}: record line {body[0]!r} must be 'name nsig fs nframes'")
    name, nsig_text, fs_text, frames_text = record_line
    if name != record:
        raise HeaderError(f"{path}: record name {name!r} != {record!r}")
    if fs_text != SAMPLING_FREQUENCY:
        raise HeaderError(f"{path}: sampling frequency {fs_text!r} != {SAMPLING_FREQUENCY!r}")
    nsig = int(nsig_text)
    frames = int(frames_text)
    if nsig not in ALLOWED_NSIG:
        raise HeaderError(f"{path}: nsig {nsig} not in {ALLOWED_NSIG}")
    if frames <= 0:
        raise HeaderError(f"{path}: frames {frames}")
    signal_lines = body[1:]
    if len(signal_lines) != nsig:
        raise HeaderError(f"{path}: {len(signal_lines)} signal lines != nsig {nsig}")
    signals = []
    for line in signal_lines:
        fields = line.split()
        if len(fields) != 9:
            raise HeaderError(f"{path}: signal line {line!r} must have 9 fields")
        fname, fmt, gain_spec, adc_res, adc_zero, init_value, checksum, block_size, label = fields
        if fname != f"{record}.dat" or fmt != "16":
            raise HeaderError(f"{path}: signal line {line!r}: file/format")
        if adc_res != "0" or adc_zero != "0" or block_size != "0":
            raise HeaderError(f"{path}: signal line {line!r}: adc resolution/zero/block size must be 0")
        if not gain_spec.endswith("/pT") or "(" not in gain_spec or ")" not in gain_spec:
            raise HeaderError(f"{path}: signal line {line!r}: gain spec must be 'gain(baseline)/pT'")
        gain_text, rest = gain_spec[: -len("/pT")].split("(", 1)
        baseline_text = rest.rstrip(")")
        gain = float(gain_text)
        if not gain > 0:
            raise HeaderError(f"{path}: non-positive gain in {line!r}")
        if not label.startswith("M"):
            raise HeaderError(f"{path}: unexpected channel label {label!r}")
        signals.append(
            {
                "label": label,
                "gain_text": gain_text,
                "gain": gain,
                "baseline": int(baseline_text),
                "init_value": int(init_value),
                "checksum": int(checksum),
            }
        )
    labels = [signal["label"] for signal in signals]
    if len(set(labels)) != len(labels):
        raise HeaderError(f"{path}: duplicate channel labels")
    return {"record": record, "nsig": nsig, "fs": fs_text, "frames": frames, "signals": signals}
