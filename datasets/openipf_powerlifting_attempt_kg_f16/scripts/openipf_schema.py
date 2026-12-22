"""Shared specification constants for the OpenIPF binary16 attempt recipe.

Only declarative constants live here (source schema, pins, series layout,
filter thresholds). build and verify implement the logic independently.
"""
from __future__ import annotations

import re

DATASET_ID = "openipf_powerlifting_attempt_kg_f16"

EXPECTED_HEADER = (
    "Name,Sex,Event,Equipment,Age,AgeClass,BirthYearClass,Division,BodyweightKg,WeightClassKg,"
    "Squat1Kg,Squat2Kg,Squat3Kg,Squat4Kg,Best3SquatKg,Bench1Kg,Bench2Kg,Bench3Kg,Bench4Kg,Best3BenchKg,"
    "Deadlift1Kg,Deadlift2Kg,Deadlift3Kg,Deadlift4Kg,Best3DeadliftKg,TotalKg,Place,Dots,Wilks,Glossbrenner,"
    "Goodlift,Tested,Country,State,Federation,ParentFederation,Date,MeetCountry,MeetState,MeetTown,MeetName,"
    "Sanctioned"
).split(",")

LICENSE_PATTERNS = (r"waived of all copyright and related or\s*neighboring rights",)

SNAPSHOT_MEMBER_RE = re.compile(
    r"(?P<dir>openipf-\d{4}-\d{2}-\d{2})/(?P<snapshot>openipf-\d{4}-\d{2}-\d{2}-[0-9a-f]{8})\.csv"
)

# The three competition lifts. Meet classification always uses all nine
# 1st-3rd attempt cells; only the lifts listed in EMITTED_LIFTS become series.
ALL_LIFTS = ("squat", "bench", "deadlift")
LIFT_COLUMNS = {
    "squat": ("Squat1Kg", "Squat2Kg", "Squat3Kg"),
    "bench": ("Bench1Kg", "Bench2Kg", "Bench3Kg"),
    "deadlift": ("Deadlift1Kg", "Deadlift2Kg", "Deadlift3Kg"),
}
# Squat is NOT emitted: on the 2026-12-19 snapshot the 16-bit Strict v2
# sibling check put squat vs deadlift at fdist 0.062 (< 0.15), d_bf 0.016
# (< 0.05) and c_top3 0.016 (< 0.10); it escaped the clone verdict only via the
# production-gap criterion (3.76 pp vs 3.0 pp), so it is treated as a sibling
# clone of deadlift. Squat cells still take part in meet classification.
EMITTED_LIFTS = ("bench", "deadlift")
SERIES_ID = {lift: f"openipf_{lift}_attempt_kg_f16" for lift in ALL_LIFTS}

# Source cell syntax for attempt loads: optional minus, integer, up to two decimals.
ATTEMPT_CELL_RE = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]{1,2})?")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")

# Rule (1): a meet (Federation, Date, MeetName) is kg-recorded when at least
# KG_MEET_MIN_SHARE of its non-empty Squat/Bench/Deadlift 1-3 cells are
# multiples of 0.5 kg.
KG_MEET_MIN_SHARE_NUM, KG_MEET_MIN_SHARE_DEN = 1, 2
# Rule (2): a lifter-lift entry (one row, one lift, cells 1-3) is dropped when
# any of its cells is not a multiple of 0.25 kg.
# A federation sample is emitted only when it holds at least this many values.
MIN_SAMPLE_VALUES = 1000
