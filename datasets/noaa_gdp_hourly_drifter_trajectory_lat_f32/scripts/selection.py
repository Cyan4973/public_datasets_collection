"""Shared constants and the metadata-level trajectory selection for the GDP hourly recipe."""
from __future__ import annotations

import datetime
import math

ZARR_BASE = "https://noaa-oar-hourly-gdp-pds.s3.amazonaws.com/latest/gdp-v2.01.1.zarr"
N_TRAJ = 19396           # rowsize / location_type / id / end_date length (one chunk each)
N_OBS = 197214787        # lat / lon length (= sum(rowsize))
CHUNK = 385186           # lat / lon chunk length
MIN_POINTS = 1000        # minimum hourly points per kept trajectory
# Trajectories whose DAC "last good date" is before 2020-01-01 are the GDP v2.01
# float32-precision regime; trajectories ending 2020+ carry full float64 positions
# (probe 2026-12-22: 71/71 sampled pre-2020 GPS drifters float32-exact, 94/94
# sampled 2020+ GPS drifters not). Exactness is still asserted per value in build.
END_BEFORE = datetime.datetime(2020, 1, 1, tzinfo=datetime.timezone.utc).timestamp()
GPS = 1                  # location_type comments: "0 (Argos), 1 (GPS)"

# var -> (zarr dtype, itemsize, struct format)
TRAJ_VARS = {
    "rowsize": ("<i4", 4, "i"),
    "location_type": ("|i1", 1, "b"),
    "id": ("<i8", 8, "q"),
    "end_date": ("<f4", 4, "f"),
}
OBS_VARS = ("lat", "lon")


def check_attrs(meta: dict) -> None:
    lt = meta["location_type/.zattrs"]
    if lt.get("comments") != "0 (Argos), 1 (GPS)":
        raise SystemExit(f"location_type encoding changed: {lt.get('comments')!r}")
    if meta["lat/.zattrs"].get("units") != "degrees_north" or meta["lon/.zattrs"].get("units") != "degrees_east":
        raise SystemExit("lat/lon units changed")
    if meta["end_date/.zattrs"].get("units") != "seconds since 1970-01-01 00:00:00":
        raise SystemExit("end_date units changed")
    top = meta[".zattrs"]
    if top.get("license") != "freely available" or top.get("doi") != "10.25921/x46c-3620" \
            or "version 2.01.1" not in top.get("history", ""):
        raise SystemExit("global attributes (license/doi/version) changed")


def select(arrays: dict, meta: dict) -> dict:
    """Return {'kept': [...], 'counts': {...}} from decoded trajectory arrays."""
    check_attrs(meta)
    rs, lt, ids, ed = arrays["rowsize"], arrays["location_type"], arrays["id"], arrays["end_date"]
    if sum(rs) != N_OBS or min(rs) <= 0:
        raise SystemExit("rowsize does not tile the obs dimension")
    if set(lt) - {0, 1}:
        raise SystemExit(f"unexpected location_type values {sorted(set(lt))}")
    if len(set(ids)) != N_TRAJ:
        raise SystemExit("drifter ids are not unique")
    kept = []
    counts = {"trajectories": N_TRAJ, "argos": 0, "gps_short": 0, "gps_end_nan": 0, "gps_end_2020plus": 0}
    off = 0
    for i in range(N_TRAJ):
        r = rs[i]
        if lt[i] != GPS:
            counts["argos"] += 1
        elif r < MIN_POINTS:
            counts["gps_short"] += 1
        elif not math.isfinite(ed[i]):
            counts["gps_end_nan"] += 1
        elif ed[i] >= END_BEFORE:
            counts["gps_end_2020plus"] += 1
        else:
            kept.append({"traj_index": i, "drifter_id": ids[i], "start": off, "count": r,
                         "end_date": float(ed[i])})
        off += r
    counts["selected"] = len(kept)
    return {"kept": kept, "counts": counts}
