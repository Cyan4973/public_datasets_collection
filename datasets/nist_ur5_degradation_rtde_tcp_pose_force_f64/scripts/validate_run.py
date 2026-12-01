"""Semantic check of one downloaded UR5 run file (used by download.sh).

usage: validate_run.py <run.csv>

Every line must parse as a 13-group tuple shaped [1, 6 x 12] (rtde_rows.py),
ROBOT_TIME must be strictly increasing, and the file must hold at least 5,000
rows (the runs are 6,000-11,000 rows of 8 ms).  Prints one summary line.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rtde_rows  # noqa: E402

MIN_ROWS = 5000
PERIOD = 0.008


def main():
    path = sys.argv[1]
    n = 0
    prev = None
    off_grid = 0
    for _no, groups in rtde_rows.iter_rows(path):
        t = groups[rtde_rows.TIME_GROUP][0]
        if prev is not None:
            if not t > prev:
                raise SystemExit("FATAL: %s ROBOT_TIME not increasing at row %d (%r after %r)" % (path, n + 1, t, prev))
            if abs((t - prev) - PERIOD) > 5e-5:
                off_grid += 1
        prev = t
        n += 1
    if n < MIN_ROWS:
        raise SystemExit("FATAL: %s has only %d rows" % (path, n))
    name = os.path.basename(path)
    if name.endswith(".part"):
        name = name[:-5]
    print("valid %s rows=%d time_gaps_off_8ms=%d" % (name, n, off_grid))


if __name__ == "__main__":
    main()
