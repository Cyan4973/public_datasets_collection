#!/usr/bin/env python3
"""Resolve the pinned hourly LoadCell selection (sources.tsv).

Not part of the download/build path; documents how sources.tsv was produced.
All network I/O goes through curl (anonymous S3 ListObjectsV2 pages with
continuation tokens, then small HTTP range reads of 1,000-row windows).

Selection rule
--------------
* Epoch: 2015-06-01 .. 2016-03-19 (UTC). From 2016-03-20 on, LC2's baseline
  drifts by thousands of lbf (hour means of -1,650 on 03-21, -5,400 by late
  March, slowly returning to +2,300 by late September 2016) while the dynamic
  part is unchanged: a zero drift, not a physical tension, so it is left out.
  April-June 2016 also holds 720,650-byte files that open with zero rows, and
  no LoadCell files at all for most of May 2016.
* One candidate hour per calendar day, alternating 06 UTC (even day index) and
  18 UTC (odd day index); if that hour is missing or is not a full
  180,000-row file (size != 7,200,628 + len(stem)), try +1, -1, +2, -2 hours.
* The first full file is screened on three 1,000-row windows (rows 0, 89,500
  and 179,000) fetched with range GETs. All three must have: 50 Hz timestamps
  (step 0.02 s +- 1e-4) with the first one at the file hour; every LC2 value
  on the ADC lattice -0.028289670 + k * 0.088928741694 (so no failure
  constant); lag-1 autocorrelation >= 0.93; window mean in [-250, 1500] lbf;
  values in [-1500, 6000]; >= 300 distinct values. A day whose candidate fails
  is skipped (no further fallback). This drops the 2015-08-04 .. 2015-10-13
  channel failure (LC2 stuck at -746377.0 / 745599.6) and the calm
  2015-11-18 .. 2016-01-08 hours dominated by the ~35 lbf white noise floor.
* The passing days are thinned to TARGET evenly spaced files (index
  round(i * (N - 1) / (TARGET - 1))).
"""

from __future__ import annotations

import datetime as dt
import math
import re
import struct
import subprocess
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mois_lc2 as m  # noqa: E402

BUCKET = "https://marine-energy-data.s3.amazonaws.com/"
MONTHS = ["january", "february", "march", "april", "may", "june", "july",
          "august", "september", "october", "november", "december"]
EPOCH_START = dt.date(2015, 6, 1)
EPOCH_END = dt.date(2016, 3, 19)
TARGET = 130
WINDOW_ROWS = 1000
WINDOW_STARTS = (0, 89_500, 179_000)
WIN_MIN_LAG1 = 0.93
WIN_MIN_DISTINCT = 300


def curl(url: str, rng: str | None = None) -> bytes:
    cmd = ["curl", "-fsS", "--max-time", "120", "--retry", "5", "--retry-delay", "3", "--retry-all-errors"]
    if rng:
        cmd += ["-r", rng]
    cmd.append(url)
    return subprocess.run(cmd, check=True, capture_output=True).stdout


def list_prefix(prefix: str) -> list[dict]:
    out, token = [], None
    while True:
        q = {"list-type": "2", "prefix": prefix}
        if token:
            q["continuation-token"] = token
        xml = curl(BUCKET + "?" + urllib.parse.urlencode(q)).decode("utf-8")
        for c in re.findall(r"<Contents>(.*?)</Contents>", xml, re.S):
            out.append({
                "key": re.search(r"<Key>(.*?)</Key>", c).group(1),
                "size": int(re.search(r"<Size>(\d+)</Size>", c).group(1)),
                "etag": re.search(r"<ETag>(.*?)</ETag>", c).group(1).replace("&quot;", "").strip('"'),
                "last_modified": re.search(r"<LastModified>(.*?)</LastModified>", c).group(1),
            })
        mt = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", xml)
        if not mt:
            return out
        token = mt.group(1)


def window_screen(obj: dict, stem: str) -> str | None:
    """Return None if the three range-read windows pass, else a reason."""
    head = curl(BUCKET + obj["key"], "0-2047")
    try:
        raw_start = m.parse_layout(head, obj["size"], stem)
    except m.LayoutError as exc:
        return f"layout: {exc}"
    hour0 = m.hour_start_utc(stem).timestamp() + m.LABVIEW_EPOCH_OFFSET
    for w in WINDOW_STARTS:
        a = raw_start + w * m.COLS * 8
        b = a + WINDOW_ROWS * m.COLS * 8 - 1
        buf = curl(BUCKET + obj["key"], f"{a}-{b}")
        if len(buf) != WINDOW_ROWS * m.COLS * 8:
            return f"short range read at row {w}"
        v = struct.unpack(f"<{WINDOW_ROWS * m.COLS}d", buf)
        ts, lc2 = v[0::m.COLS], v[m.LC2_COL::m.COLS]
        if w == 0 and abs(ts[0] - hour0) > 1.0:
            return "first timestamp not at file hour"
        if any(abs(ts[i + 1] - ts[i] - m.DT) > m.DT_TOL for i in range(len(ts) - 1)):
            return f"timestamp step not 50 Hz near row {w}"
        for x in lc2:
            k = round((x - m.LC2_OFFSET) / m.LC2_STEP)
            if not math.isfinite(x) or abs(x - (m.LC2_OFFSET + k * m.LC2_STEP)) > m.LATTICE_TOL:
                return f"off-lattice/failure value {x!r} near row {w}"
        mean = sum(lc2) / len(lc2)
        if not m.MEAN_MIN <= mean <= m.MEAN_MAX:
            return f"window mean {mean:.1f} near row {w}"
        if min(lc2) < m.MIN_VALUE or max(lc2) > m.MAX_VALUE:
            return f"range near row {w}"
        if len(set(lc2)) < WIN_MIN_DISTINCT:
            return f"{len(set(lc2))} distinct near row {w}"
        r1 = m.lag1(lc2)
        if r1 < WIN_MIN_LAG1:
            return f"lag1 {r1:.3f} near row {w}"
    return None


def main() -> None:
    out_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "sources.tsv"
    objs = {}
    d = dt.date(EPOCH_START.year, EPOCH_START.month, 1)
    while d <= EPOCH_END:
        prefix = f"mois/{d.year}/{MONTHS[d.month - 1]}/loadcell/"
        listed = list_prefix(prefix)
        print(f"listed {prefix}: {len(listed)} keys", file=sys.stderr)
        for o in listed:
            name = o["key"].rsplit("/", 1)[-1]
            mt = re.fullmatch(r"(\d+)_(\d+)_0_(\d{4})_LoadCell\.tdms", name)
            if mt and o["size"] > 0:
                objs[(int(mt.group(3)), int(mt.group(1)), int(mt.group(2)))] = o
        d = dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)

    passing = []
    day = EPOCH_START
    idx = 0
    while day <= EPOCH_END:
        target = 6 if idx % 2 == 0 else 18
        chosen = None
        for off in (0, 1, -1, 2, -2):
            h = target + off
            o = objs.get((day.year, day.timetuple().tm_yday, h))
            if o is None:
                continue
            stem = m.stem_of(o["key"])
            if o["size"] != m.expected_size(stem):
                continue
            chosen = (h, o, stem)
            break
        if chosen is None:
            print(f"{day} no full file near {target:02d} UTC", file=sys.stderr)
        else:
            h, o, stem = chosen
            reason = window_screen(o, stem)
            if reason:
                print(f"{day} skip {stem}: {reason}", file=sys.stderr)
            else:
                print(f"{day} pass {stem}", file=sys.stderr)
                passing.append((day, target, o))
        day += dt.timedelta(days=1)
        idx += 1

    n = len(passing)
    if n < TARGET:
        sel = passing
    else:
        picks = sorted({round(i * (n - 1) / (TARGET - 1)) for i in range(TARGET)})
        sel = [passing[i] for i in picks]
    print(f"passing days {n}, selected {len(sel)}", file=sys.stderr)
    lines = ["day\ttarget_hour_utc\tkey\tsize_bytes\tetag\tlast_modified"]
    for day, target, o in sel:
        lines.append(f"{day.isoformat()}\t{target:02d}\t{o['key']}\t{o['size']}\t{o['etag']}\t{o['last_modified']}")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out_path} ({len(sel)} files, {sum(o['size'] for _, _, o in sel)} bytes)", file=sys.stderr)


if __name__ == "__main__":
    main()
