#!/usr/bin/env python3
"""Build Portland I-205 speed-trap detector-day samples (uint8 LE) from local
SODA CSV exports only.

Usage: build.py <DATA_ROOT>

Per detector and local (America/Los_Angeles) calendar day:
  volume sample = the `volume` of every status-2 (ATMS OK) row with a
                  non-empty volume, in starttime order, one uint8 each;
  speed sample  = the `speed` (integer mph) of every status-2 row with a
                  non-empty speed > 0, in starttime order, one uint8 each.
Detector-day QC (scripts/pins.py) decides which samples are written.
"""
import gzip
import hashlib
import json
import os
import shutil
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402

DAY0 = (2011, 9, 15)
MDAYS = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]


def parse_ts(s):
    """'2011-10-04T14:31:00.000Z' -> UTC seconds since 2011-09-15T00:00:00Z."""
    mo, d = int(s[5:7]), int(s[8:10])
    doy = sum(MDAYS[: mo - 1]) + d - 1
    return (doy - 257) * 86400 + int(s[11:13]) * 3600 + int(s[14:16]) * 60 + int(s[17:19])


DST_END = parse_ts(pins.DST_END_UTC + ".000Z")


def local_day(t):
    """Local calendar-day index (0 = 2011-09-15) for UTC seconds t.
    PDT (UTC-7) before 2011-11-06 09:00 UTC, PST (UTC-8) from then on."""
    off = 7 * 3600 if t < DST_END else 8 * 3600
    return (t - off) // 86400


def day_label(i):
    y, m, d = DAY0
    d += i
    while d > MDAYS[m - 1]:
        d -= MDAYS[m - 1]
        m += 1
    return "%04d%02d%02d" % (y, m, d)


def read_detector(path):
    """Return {day: {'rows', 'status': Counter, 'vol': [...], 'spd': [...]}}."""
    days = {}
    with gzip.open(path, "rt", encoding="ascii", newline="") as f:
        header = f.readline().rstrip("\r\n")
        if header != pins.HEADER_LINE:
            raise SystemExit("FATAL: %s header %r" % (path, header))
        for line in f:
            p = line.rstrip("\r\n").split(",")
            t = parse_ts(p[1][1:-1])
            di = local_day(t)
            rec = days.get(di)
            if rec is None:
                rec = days[di] = {"rows": 0, "status": Counter(), "vol": [], "spd": []}
            st = int(p[4][1:-1])
            rec["rows"] += 1
            rec["status"][st] += 1
            if st != pins.OK_STATUS:
                continue
            if p[2] != "":
                rec["vol"].append(int(p[2][1:-1]))
            if p[3] != "":
                s = int(p[3][1:-1])
                if s > 0:
                    rec["spd"].append(s)
    return days


def mode_ok(vals):
    top = Counter(vals).most_common(1)[0][1]
    return top * pins.MAX_MODE_SHARE_DEN < pins.MAX_MODE_SHARE_NUM * len(vals)


def qc_day(rec):
    """Return (volume_reason, speed_reason); None means kept."""
    n = rec["rows"]
    not_ok = n - rec["status"][0] - rec["status"][2]
    if not_ok * pins.MAX_NOT_OK_SHARE_DEN > pins.MAX_NOT_OK_SHARE_NUM * n:
        return "not_ok_status_share", "not_ok_status_share"
    vol, spd = rec["vol"], rec["spd"]
    if len(vol) < pins.MIN_KEPT_VALUES:
        vr = "too_few_values"
    elif not mode_ok(vol):
        vr = "mode_share"
    elif len(set(vol)) < pins.MIN_DISTINCT_VOLUME:
        vr = "too_few_distinct"
    else:
        vr = None
    if vr is not None:
        return vr, "volume_day_rejected"
    if len(spd) < pins.MIN_KEPT_VALUES:
        sr = "too_few_values"
    elif not mode_ok(spd):
        sr = "mode_share"
    elif len(set(spd)) < pins.MIN_DISTINCT_SPEED:
        sr = "too_few_distinct"
    else:
        sr = None
    return None, sr


def main():
    data_root = sys.argv[1]
    did = pins.DATASET_ID
    dl = os.path.join(data_root, "downloads", did)
    out_root = os.path.join(data_root, "samples", did)
    idx_dir = os.path.join(data_root, "index", did)
    filt = os.path.join(data_root, "filtered", did)
    for p in (out_root, idx_dir):
        if os.path.isdir(p):
            shutil.rmtree(p)
    for s in (pins.VOLUME_SERIES, pins.SPEED_SERIES):
        os.makedirs(os.path.join(out_root, s))
    os.makedirs(idx_dir)
    os.makedirs(filt, exist_ok=True)

    index = []
    stats = {"detectors": {}, "reject_volume": Counter(), "reject_speed": Counter(),
             "volume_value_hist": Counter(), "speed_value_hist": Counter()}
    for det in pins.SPEED_TRAP_DETECTORS:
        path = os.path.join(dl, pins.local_file(det))
        if not os.path.isfile(path):
            raise SystemExit("FATAL: missing %s (run download.sh)" % path)
        days = read_detector(path)
        dstat = {"days": len(days), "status": Counter(), "kept_volume_days": 0, "kept_speed_days": 0,
                 "day_rows": {}, "rejects": {}}
        for di in sorted(days):
            rec = days[di]
            dstat["status"].update(rec["status"])
            if not 0 <= di < pins.LOCAL_DAYS:
                raise SystemExit("FATAL: det %d row on local day %d outside period" % (det, di))
        if det in pins.EXCLUDED_DETECTORS:
            dstat["excluded"] = pins.EXCLUDED_DETECTORS[det]
            dstat["status"] = dict(sorted(dstat["status"].items()))
            stats["detectors"][str(det)] = dstat
            print("det %d excluded: %s" % (det, pins.EXCLUDED_DETECTORS[det][:60]))
            continue
        for di in sorted(days):
            rec = days[di]
            label = day_label(di)
            vr, sr = qc_day(rec)
            dstat["day_rows"][label] = rec["rows"]
            if vr is not None:
                stats["reject_volume"][vr] += 1
                dstat["rejects"][label] = vr
            if sr is not None:
                stats["reject_speed"][sr] += 1
            for sid, vals, reason in ((pins.VOLUME_SERIES, rec["vol"], vr), (pins.SPEED_SERIES, rec["spd"], sr)):
                if reason is not None:
                    continue
                data = bytes(vals)
                rel = "samples/%s/%s/%s_det%d.bin" % (did, sid, label, det)
                with open(os.path.join(data_root, rel), "wb") as f:
                    f.write(data)
                stored = list(data)
                index.append({
                    "dataset_id": did, "series_id": sid, "sample_path": rel,
                    "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                    "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(data),
                    "min": min(stored), "max": max(stored),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "detectorid": det, "local_date": label, "rows_in_day": rec["rows"],
                })
                if sid == pins.VOLUME_SERIES:
                    dstat["kept_volume_days"] += 1
                    stats["volume_value_hist"].update(stored)
                else:
                    dstat["kept_speed_days"] += 1
                    stats["speed_value_hist"].update(stored)
        dstat["status"] = dict(sorted(dstat["status"].items()))
        stats["detectors"][str(det)] = dstat
        print("det %d days=%d kept volume=%d speed=%d" % (det, len(days), dstat["kept_volume_days"], dstat["kept_speed_days"]))

    index.sort(key=lambda r: r["sample_path"])
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for r in index:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {}
    for sid in (pins.VOLUME_SERIES, pins.SPEED_SERIES):
        rows = [r for r in index if r["series_id"] == sid]
        sizes = sorted(r["value_count"] for r in rows)
        summary[sid] = {"sample_count": len(rows), "total_size_bytes": sum(sizes),
                        "median_values": sizes[len(sizes) // 2] if sizes else 0,
                        "min_values": sizes[0] if sizes else 0, "max_values": sizes[-1] if sizes else 0}
        print("%s samples=%d bytes=%d median=%d" % (sid, len(rows), sum(sizes), summary[sid]["median_values"]))
    stats["summary"] = summary
    for k in ("reject_volume", "reject_speed"):
        stats[k] = dict(stats[k])
    for k in ("volume_value_hist", "speed_value_hist"):
        stats[k] = {str(v): c for v, c in sorted(stats[k].items())}
    with open(os.path.join(filt, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    if not index:
        raise SystemExit("FATAL: no samples written")


if __name__ == "__main__":
    main()
