"""Pinned constants for usdot_amcd_bsm_heading_speed_codes_u16.

Source: data.transportation.gov (USDOT ITS JPO ITS DataHub, Socrata) dataset
eezi-v4pm, "Advanced Messaging Concept Development Basic Safety Message".
SODA truth last modified 2018-11-09 (X-SODA2-Truth-Last-Modified); the table
is frozen, so the per-group row counts below are pinned and re-checked
against a live server-side count(*) group-by on every download.
"""

DATASET_ID = "usdot_amcd_bsm_heading_speed_codes_u16"
VIEW_ID = "eezi-v4pm"

LICENSE_ID = "CC_30_BY_SA"
LICENSE_NAME = "Creative Commons Attribution | Share Alike 3.0 Unported"
LICENSE_TERMS = "http://creativecommons.org/licenses/by-sa/3.0/legalcode"

# CSV projection and order used for every (obu_id, test_no) group. Fields other
# than speed and heading are downloaded only to build a local message-identity
# key (relay-copy collapse below); they are never emitted.
CSV_FIELDS = [":id", "obu_id", "test_no", "time_received", "mode_of_transmission",
              "latitude", "longitude", "elevation", "speed", "heading",
              "longitudinal_acceleration", "lateral_acceleration", "vertical_acceleration",
              "yaw_rate", "steering_wheel_angle", "brake_applied_status"]
COL = {name: i for i, name in enumerate(CSV_FIELDS)}
# Part-I payload fields forming the message-identity key (raw CSV text):
# everything except :id, obu_id, test_no, time_received, mode_of_transmission.
PAYLOAD_FIELDS = ["latitude", "longitude", "elevation", "speed", "heading",
                  "longitudinal_acceleration", "lateral_acceleration", "vertical_acceleration",
                  "yaw_rate", "steering_wheel_angle", "brake_applied_status"]
PAYLOAD_COLS = [COL[f] for f in PAYLOAD_FIELDS]
# Numeric columns checked at download time (brake_applied_status is a bit-string).
NUMERIC_FIELDS = ["time_received", "mode_of_transmission", "latitude", "longitude", "elevation",
                  "speed", "heading", "longitudinal_acceleration", "lateral_acceleration",
                  "vertical_acceleration", "yaw_rate", "steering_wheel_angle"]
CSV_SELECT = ",".join(CSV_FIELDS)
CSV_ORDER = "time_received,:id"
CSV_LIMIT = 200000  # above the largest group (72,400 rows): no paging

TOTAL_ROWS = 2593113

# (obu_id, test_no, server-side count(*)) from
# $select=obu_id,test_no,count(*)&$group=obu_id,test_no (probed 2026-12-20).
GROUPS = [
    (14, 1, 44728), (14, 2, 33548), (14, 3, 44070), (14, 4, 52966), (14, 5, 33148), (14, 6, 71744),
    (15, 1, 36905), (15, 2, 33185), (15, 3, 41650), (15, 4, 54467), (15, 5, 34650), (15, 6, 53713),
    (20, 1, 41205), (20, 2, 35224), (20, 3, 47047), (20, 4, 49557), (20, 5, 34252), (20, 6, 57739),
    (21, 1, 40515), (21, 2, 32293), (21, 3, 45662), (21, 4, 60205), (21, 5, 35910), (21, 6, 72400),
    (26, 1, 37937), (26, 2, 31108), (26, 3, 38164), (26, 4, 46209), (26, 5, 27960), (26, 6, 50856),
    (27, 1, 38097), (27, 2, 35125), (27, 3, 49965), (27, 4, 53573), (27, 5, 31944), (27, 6, 60702),
    (32, 1, 39004), (32, 2, 32517), (32, 3, 47674), (32, 4, 48520), (32, 5, 24480), (32, 6, 62629),
    (36, 1, 35355), (36, 2, 34963), (36, 3, 50021), (36, 4, 53965), (36, 5, 34162), (36, 6, 53092),
    (37, 1, 35768), (37, 2, 33292), (37, 3, 48429), (37, 4, 57957), (37, 5, 36278), (37, 6, 49765),
    (86, 1, 35469), (86, 2, 31636), (86, 3, 44686), (86, 4, 47218), (86, 5, 29009), (86, 6, 38801),
]
assert len(GROUPS) == 60 and sum(n for _, _, n in GROUPS) == TOTAL_ROWS


# Each table row is one VCC-server reception event: mode_of_transmission holds
# the ID of the forwarding roadside unit (87-92), so one DSRC BSM appears once
# per RSU in range, a few ms apart, with an identical payload (time_sent is
# blank, and there is no msgCnt/secMark). A row is a relay copy when an
# already-kept message with the identical payload key was received less than
# DEDUP_WINDOW_MS earlier. 50 ms = half the nominal 100 ms BSM interval, so the
# OBU's native repetition of a kinematic update in two consecutive 10 Hz BSMs
# (identical payload ~100 ms apart) is kept.
DEDUP_WINDOW_MS = 50


def csv_name(obu: int, test: int) -> str:
    # "bsm16" = 16-column projection; the earlier 6-column exports were named
    # bsm_obuNNN_testT.csv and are deleted by download.sh.
    return f"bsm16_obu{obu:03d}_test{test}.csv"


def sample_stem(obu: int, test: int) -> str:
    return f"obu{obu:03d}_test{test}"


# SAE J2735 Part-I lattices (DE_Heading: 0.0125 deg; DE_Speed: 0.02 m/s).
HEADING_STEP = "0.0125"
SPEED_STEP = "0.02"
HEADING_UNAVAILABLE = 28800  # DE_Heading 28800 = unavailable (published as 360)
SPEED_UNAVAILABLE = 8191     # DE_Speed 8191 = unavailable (published as 163.82)
LATTICE_TOL = 1e-6

# Per-record degenerate-output policy (applied to both series; the record is
# dropped whole, values are never edited).
MAX_MODE_SHARE = 0.80
MIN_DISTINCT = 64
MIN_MESSAGES = 1000

SERIES = [
    ("bsm_heading_code_u16", "heading"),
    ("bsm_speed_code_u16", "speed"),
]
