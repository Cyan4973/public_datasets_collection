"""Pinned constants for usdot_dcm_portland_i205_loop_20s_volume_speed_u8.

Everything download.sh, build.py and verify.py agree on lives here.
Source: data.transportation.gov Socrata view 6bhp-rgk2 ("Portland, Oregon Test
Data Set Freeway Loop Detector Data", USDOT ITS JPO Data Capture & Management,
CC BY-SA 3.0, doi:10.21949/1504472).
"""

DATASET_ID = "usdot_dcm_portland_i205_loop_20s_volume_speed_u8"
VIEW_ID = "6bhp-rgk2"
META_URL = "https://data.transportation.gov/api/views/6bhp-rgk2.json"
SODA_CSV = "https://data.transportation.gov/resource/6bhp-rgk2.csv"

# Licence evidence required in the view JSON.
LICENSE_ID = "CC_30_BY_SA"
LICENSE_NAME = "Creative Commons Attribution | Share Alike 3.0 Unported"
LICENSE_TERMS = "http://creativecommons.org/licenses/by-sa/3.0/legalcode"
ROWS_UPDATED_AT = 1506636310  # 2017-09-28; the table is a frozen 2011 test set

# Projected columns, in this order. occupancy and dqflags are not fetched.
SELECT = ["detectorid", "starttime", "volume", "speed", "status"]
HEADER_LINE = '"detectorid","starttime","volume","speed","status"'

# Every one of the 69 detectors has exactly this many rows (pinned from a
# one-off $group=detectorid count(*) probe on 2026-12-23; that aggregate takes
# >120 s and is not run at download time). A short CSV with HTTP 200 is a
# Socrata truncation and is rejected.
ROWS_PER_DETECTOR = 259540
FIRST_STARTTIME = "2011-09-15T07:00:00.000Z"   # 2011-09-15 00:00:00 PDT
LAST_STARTTIME = "2011-11-15T07:59:40.000Z"    # 2011-11-14 23:59:40 PST

# The 52 detectors whose max(speed) over the whole table is > 0: the dual-loop
# speed-trap detectors. In the documented PORTAL layout (stations 1xxx =
# mainline, 5xxx = on-ramp; detectorclass 1 = mainline, 5 = on-ramp) each
# station's mainline lanes are listed first and the station's on-ramp loop
# follows; the 17 never-speed detectors are exactly those trailing loops.
SPEED_TRAP_DETECTORS = [
    1345, 1346, 1347, 1348, 1353, 1354, 1355, 1361, 1362, 1363,
    1369, 1370, 1371, 1377, 1378, 1379, 1385, 1386, 1387, 1393,
    1394, 1395, 1401, 1402, 1403, 1409, 1410, 1411, 1417, 1418,
    1419, 1730, 1731, 1732, 1809, 1810, 1811, 1856, 1857, 1858,
    1941, 1942, 1943, 1945, 1946, 1947, 1949, 1950, 1951, 1953,
    1954, 1955,
]
# Not downloaded: on-ramp loops (speed always 0, status-2 rows with volume 0,
# metered-ramp regime). Listed for documentation only.
ONRAMP_DETECTORS = [
    1350, 1358, 1366, 1374, 1382, 1390, 1398, 1406, 1414, 1422,
    1735, 1812, 1861, 1944, 1948, 1952, 1956,
]

# Detectors downloaded but excluded from the output, with the evidence.
EXCLUDED_DETECTORS = {
    1385: ("malfunctioning: volume chatter up to 82 vehicles/20 s on status-3 rows "
           "(1,103 rows >= 25), status-3 share 5-67 % per day, and 952 status-2 "
           "speed=0 rows plus ~24,500 status-2 speeds below 15 mph, also on "
           "uncongested weekend days (probe 2026-12-23)"),
}

# Row rule (both series): only rows whose ATMS status is 2 (OK).
#   status 0 'Inhibited' rows carry volume 0 (or empty) and no speed even in
#   the peak hour, alternating with 8-10-vehicle intervals: the 0 is a missed
#   poll fill, not a count. status 3 'Suspect' carries chatter and isolated
#   one-vehicle speeds; 1/4/5 are failures.
OK_STATUS = 2
# Speed additionally requires speed > 0 (a 0 mph 20-s mean with vehicles
# counted is a failed speed-trap pairing, not a stopped-traffic average).

# Detector-day QC (local America/Los_Angeles calendar day).
MIN_KEPT_VALUES = 1000          # status-2 rows (volume) / status-2 speed>0 rows (speed)
MAX_NOT_OK_SHARE_NUM = 1        # rows with status not in {0, 2} over the day's rows
MAX_NOT_OK_SHARE_DEN = 10       #   must be <= 1/10
MAX_MODE_SHARE_NUM = 4          # most common stored value must cover < 4/5
MAX_MODE_SHARE_DEN = 5
MIN_DISTINCT_VOLUME = 6
MIN_DISTINCT_SPEED = 20

# DST end inside the period: 2011-11-06 02:00 PDT = 09:00 UTC.
DST_END_UTC = "2011-11-06T09:00:00"

LOCAL_DAYS = 61                 # 2011-09-15 .. 2011-11-14

VOLUME_SERIES = "i205_mainline_loop_20s_volume_u8"
SPEED_SERIES = "i205_mainline_loop_20s_speed_mph_u8"


def csv_url(detector):
    q = ("$select=" + ",".join(SELECT)
         + "&$where=detectorid=%d" % detector
         + "&$order=starttime&$limit=300000")
    return SODA_CSV + "?" + q


def local_file(detector):
    return "det_%d.csv.gz" % detector
