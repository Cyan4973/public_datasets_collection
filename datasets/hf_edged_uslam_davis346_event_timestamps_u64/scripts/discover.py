#!/usr/bin/env python3
"""Helpers for discover.sh: parse bag heads and trailing index sections."""
from __future__ import annotations

import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rosbag1  # noqa: E402

# Approximate per-message payload sizes of the non-event topics (bytes,
# including record overhead) used only for the event-volume estimate.
OTHER_BYTES = {"sensor_msgs/Image": 90_100, "sensor_msgs/Imu": 370, "geometry_msgs/PoseStamped": 110}


def main() -> int:
    if sys.argv[1] == "index-pos":
        print(rosbag1.read_bag_header(io.BytesIO(Path(sys.argv[2]).read_bytes()))["index_pos"])
        return 0
    out = Path(sys.argv[2])
    for line in (out / "bags.txt").read_text().splitlines():
        path, size, sha = line.split()
        size = int(size)
        n = path.replace("/", "_")
        h = rosbag1.read_bag_header(io.BytesIO((out / f"{n}.head").read_bytes()))
        tail = (out / f"{n}.tail").read_bytes()
        idx = rosbag1.read_index_section(io.BytesIO(b"\0" * h["index_pos"] + tail), h, size)
        totals: dict[int, int] = {}
        for c in idx["chunks"]:
            for k, v in c["per_conn"].items():
                totals[k] = totals.get(k, 0) + v
        t0 = min(c["start_ns"] for c in idx["chunks"])
        t1 = max(c["end_ns"] for c in idx["chunks"])
        other = 0
        n_ev = 0
        for k, c in idx["conns"].items():
            if c["topic"] == "/dvs/events":
                n_ev = totals[k]
            else:
                other += totals[k] * OTHER_BYTES.get(c["type"], 200)
            other += totals[k] * 12
        est_events = (h["index_pos"] - other) / 13
        clock = "unix_epoch" if t0 > 1_000_000_000 * 1_000_000_000 else "boot_relative"
        topics = ",".join(sorted(c["topic"] for c in idx["conns"].values()))
        print(f"{path:48s} size={size:>11d} chunks={h['chunk_count']:5d} event_msgs={n_ev:5d} "
              f"dur={(t1 - t0) / 1e9:6.1f}s clock={clock:13s} t0={t0} est_events={est_events / 1e6:6.1f}M "
              f"est_u64_MB={est_events * 8 / 1e6:5.0f} topics={topics}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
