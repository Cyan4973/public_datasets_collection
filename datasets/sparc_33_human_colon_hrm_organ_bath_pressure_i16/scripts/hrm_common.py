"""Shared constants and inventory reader for the SPARC 33 colon HRM recipe.

Only pinned metadata lives here. The build parser (hrm_build.py) and the
verify parser (hrm_verify.py) are deliberately separate implementations.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re

DATASET_ID = "sparc_33_human_colon_hrm_organ_bath_pressure_i16"
SERIES_ID = "colon_luminal_pressure_0p1mmhg_i16"
PENNSIEVE_DATASET = 33
PENNSIEVE_VERSION = 3
DOI = "10.26275/ryft-516s"
LICENSE_LABEL = "Creative Commons Attribution"
BUCKET_HOST = "https://sparc-prod-aod-discover-publish50-use1.s3.amazonaws.com"
PRIMARY_PREFIX = "33/files/primary/"

# Pinned documentation file: files/docs/Description_of_data_files.docx (v3).
DOCS_KEY = "33/files/docs/Description_of_data_files.docx"
DOCS_VERSION = "qOR1pF3jTCjzT22Ap89tbea4t43iG08R"
DOCS_SIZE = 46473
DOCS_SHA256_B64 = "iPP4Qhmi3uI3Lr1k/owiH4Ee9q6pm2iIrQBU8IE23bI="

# Excluded subject folders (resolved by range-GET probes of all 34 recordings,
# see README.md and scripts/probe_groups.py). Never downloaded.
EXCLUDED_THREE_DECIMAL = ["sub-01", "sub-11", "sub-13", "sub-14", "sub-15", "sub-17", "sub-39", "sub-41"]
EXCLUDED_50HZ_STEP = ["sub-27", "sub-28", "sub-29", "sub-31"]

INT16_MIN, INT16_MAX = -32768, 32767
SCALE = 10  # stored code = mmHg * 10 (units of 0.1 mmHg)
TIME_STEP_HUNDREDTHS = 10  # 0.1 s
MAX_MALFORMED_ROWS = 10
MAX_NON_NUMERIC_LINES = 40
MIN_VALUES_PER_SAMPLE = 1000
MAX_TOP_VALUE_SHARE = 0.80

RECIPE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES_TSV = os.path.join(RECIPE_DIR, "scripts", "files.tsv")

SUBJECT_RE = re.compile(r"^sub-\d{2}$")


def read_inventory(path: str = FILES_TSV) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            f = line.split("\t")
            if len(f) != 7 or not SUBJECT_RE.match(f[0]):
                raise SystemExit(f"bad files.tsv line: {line!r}")
            rows.append({
                "subject": f[0],
                "data_version": f[1], "data_size": int(f[2]), "data_sha256": f[3],
                "params_version": f[4], "params_size": int(f[5]), "params_sha256": f[6],
            })
    subjects = [r["subject"] for r in rows]
    if len(set(subjects)) != len(subjects) or subjects != sorted(subjects):
        raise SystemExit("files.tsv subjects must be unique and sorted")
    if set(subjects) & set(EXCLUDED_THREE_DECIMAL + EXCLUDED_50HZ_STEP):
        raise SystemExit("files.tsv lists an excluded subject")
    return rows


def sha256_b64(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return base64.b64encode(h.digest()).decode("ascii")


def data_path(download_dir: str, subject: str) -> str:
    return os.path.join(download_dir, "primary", f"{subject}.txt")


def params_path(download_dir: str, subject: str) -> str:
    return os.path.join(download_dir, "primary", f"{subject}_params.txt")


PARAM_RATE_RE = re.compile(r"^Sample rate \(Hz\) = (.*)$", re.M)
PARAM_UNITS_RE = re.compile(r"^Units = (.*)$", re.M)
PARAM_CAL_RE = re.compile(r"^Calibration status = (.*)$", re.M)
PARAM_SPACING_RE = re.compile(r"^Sensor spacing = (.*)$", re.M)
PARAM_ERRFLAG_RE = re.compile(r"^sensor error flag = (.*)$", re.M)


def check_params(text: str) -> dict:
    """Return the acquisition fields used by the recipe; raise ValueError on mismatch.

    Only these five fields are read. Demographic fields of the params file are
    never read, stored or logged.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    def one(regex, name, required=True):
        found = [m.strip() for m in regex.findall(text)]
        if len(found) > 1:
            raise ValueError(f"params: {name} appears {len(found)} times")
        if not found:
            if required:
                raise ValueError(f"params: {name} missing")
            return None
        return found[0]

    rate = one(PARAM_RATE_RE, "Sample rate (Hz)")
    units = one(PARAM_UNITS_RE, "Units")
    cal = one(PARAM_CAL_RE, "Calibration status", required=False)
    spacing = one(PARAM_SPACING_RE, "Sensor spacing")
    errflag = one(PARAM_ERRFLAG_RE, "sensor error flag", required=False)
    if rate != "10":
        raise ValueError(f"params: sample rate {rate!r} != '10'")
    if units != '" (mmHg)"':
        raise ValueError(f"params: units {units!r} != '\" (mmHg)\"'")
    if cal is not None and cal != '"calibrated"':
        raise ValueError(f"params: calibration status {cal!r} != '\"calibrated\"'")
    if spacing != "1.000000":
        raise ValueError(f"params: sensor spacing {spacing!r} != '1.000000'")
    return {
        "sample_rate_hz": 10,
        "units": "mmHg",
        "calibration_status": "calibrated" if cal else "not_stated",
        "sensor_spacing_cm": 1.0,
        "sensor_error_flag": errflag,
    }
