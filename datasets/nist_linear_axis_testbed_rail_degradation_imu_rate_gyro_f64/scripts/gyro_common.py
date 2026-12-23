"""Shared constants and helpers for the NIST linear-axis rate-gyro recipe."""
import os
import re

DATASET_ID = "nist_linear_axis_testbed_rail_degradation_imu_rate_gyro_f64"
SERIES_ID = "gyro_y_rate"
EDIID = "6EF435207EF17114E0532457068155831934"
BASE_URL = "https://data.nist.gov/od/ds/" + EDIID + "/"

# 0.005 deg/s expressed in rad/s, exactly as LabVIEW prints the 1-LSB value.
STEP = 8.7266462599716482e-5
LATTICE_REL_TOL = 1e-9

DIRECTIONS = ("Negative", "Positive")
SPEEDS = ("Fast", "Moderate", "Slow")
RUNS = tuple(range(1, 51))
MEMBERS_PER_ZIP = len(DIRECTIONS) * len(SPEEDS) * len(RUNS)  # 300

MEMBER_RE = re.compile(
    r"^(\d{8})/Test 01/Sensor Box Data/X/(Positive|Negative)/Run (\d\d)/(Fast|Moderate|Slow)/Rate Gyroscopes\.txt$")

# Column layout of 'Rate Gyroscopes.txt' (README.pdf, "Sensor Box Data Formats"):
# 0 time (s, LabVIEW epoch), 1 X angular velocity, 2 Y angular velocity,
# 3 Z angular velocity (rad/s), 4 temperature (C).
N_COLUMNS = 5
TIME_COL = 0
GYRO_COL = 2

# LabVIEW %.16E: sign, one digit, '.', 16 digits, 'E', signed exponent.
FULL_PRECISION_RE = re.compile(rb"^-?[0-9]\.[0-9]{16}E[+-][0-9]{1,3}$")

SOURCES_HEADER = ["folder_ordinal", "date", "zip_size", "zip_sha256", "cd_offset",
                  "cd_tail_sha256", "gyro_members", "gyro_compressed_bytes"]

MEMBERS_HEADER = ["member_id", "lh_off", "csize", "usize", "crc32", "name"]


def load_sources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="ascii") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != SOURCES_HEADER:
            raise SystemExit("FATAL: sources.tsv header changed: %r" % header)
        for line in f:
            if not line.strip():
                continue
            p = line.rstrip("\n").split("\t")
            if len(p) != len(SOURCES_HEADER):
                raise SystemExit("FATAL: malformed sources.tsv row %r" % line)
            rows.append({
                "folder_ordinal": int(p[0]), "date": p[1], "zip_size": int(p[2]),
                "zip_sha256": p[3], "cd_offset": int(p[4]), "cd_tail_sha256": p[5],
                "gyro_members": int(p[6]), "gyro_compressed_bytes": int(p[7]),
            })
    if len(rows) != 14 or len({r["date"] for r in rows}) != 14:
        raise SystemExit("FATAL: sources.tsv must list 14 distinct dated zips")
    return rows


def member_id(direction, run, speed):
    return "%s_run%02d_%s" % (direction.lower(), run, speed.lower())


def sample_name(date, mid):
    return "%s_%s" % (date, mid)


def load_members(path):
    out = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != MEMBERS_HEADER:
            raise SystemExit("FATAL: %s header changed" % path)
        for line in f:
            p = line.rstrip("\n").split("\t")
            if len(p) != len(MEMBERS_HEADER):
                raise SystemExit("FATAL: malformed members row in %s" % path)
            out.append({"member_id": p[0], "lh_off": int(p[1]), "csize": int(p[2]),
                        "usize": int(p[3]), "crc32": int(p[4]), "name": p[5]})
    return out
