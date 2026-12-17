"""Constants and the pinned bag table shared by download validation and build.

verify_events.py deliberately does not import this module or rosbag1.py; it
re-declares the constants it needs.
"""
from __future__ import annotations

import csv

DATASET_ID = "hf_edged_uslam_davis346_event_timestamps_u64"
SERIES_ID = "dvs_event_ts_ns_u64"
REVISION = "23fc89c1e188593675b5624dd2bd2e6f7de71811"
EVENTS_TOPIC = "/dvs/events"
EVENTS_TYPE = "dvs_msgs/EventArray"
EVENTS_MD5 = "5e8beee5a6c107e504c2e78903c224b8"
SENSOR_HEIGHT = 260
SENSOR_WIDTH = 346
MIN_EVENTS = 1000
# All three pinned bags carry Unix-epoch ROS time (2025). A value outside this
# window would mean a different clock regime (e.g. boot-relative time as in the
# excluded auto_circle_unfiltered.bag) and is fatal.
EPOCH_NS_MIN = 1_700_000_000_000_000_000
EPOCH_NS_MAX = 1_800_000_000_000_000_000

INT_FIELDS = ("size_bytes", "index_pos", "conn_count", "chunk_count", "event_msgs")


def load_bags(path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    for r in rows:
        for k in INT_FIELDS:
            r[k] = int(r[k])
    return rows
