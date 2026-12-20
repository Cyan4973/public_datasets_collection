#!/usr/bin/env python3
"""Build per-(match, player) int16 centimetre pitch-x tracks from SkillCorner
broadcast-tracking JSONL files.

One sample = the time-ordered x coordinate of one player_id over every frame
(both periods, file order) in which that player appears in player_data with a
non-null x. Values are metres with two decimals; stored as round(x*100) int16.
"""
import argparse
import csv
import hashlib
import json
import math
import sys
from array import array
from pathlib import Path

DATASET_ID = "skillcorner_aleague_broadcast_tracking_player_x_cm_i16"
SERIES_ID = "player_x_cm_i16"
MIN_TRACK_FRAMES = 1000
ENVELOPE_CM = 9999  # |x| <= 99.99 m; real pitches are <= 53 m half-length


def load_sources(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def lineup(match_json_path):
    meta = json.loads(Path(match_json_path).read_text())
    players = {int(p["id"]) for p in meta["players"]}
    referees = {int(r["id"]) for r in meta.get("referees") or [] if r.get("id") is not None}
    ball_obj = meta.get("ball", {}).get("trackable_object")
    return meta, players, referees, ball_obj


def to_cm(x, where):
    scaled = x * 100.0
    cm = round(scaled)
    if abs(scaled - cm) >= 1e-6:
        raise SystemExit(f"{where}: x={x!r} is not on the 0.01 m lattice")
    if not -32768 <= cm <= 32767:
        raise SystemExit(f"{where}: x={x!r} outside int16 range")
    if abs(cm) > ENVELOPE_CM:
        raise SystemExit(f"{where}: x={x!r} outside the +-{ENVELOPE_CM} cm envelope")
    return cm


def parse_match(path, match_id, lineup_ids, excluded_ids):
    tracks = {}  # player_id -> dict
    stats = {
        "lines": 0,
        "frames_without_period": 0,
        "frames_without_period_with_players": 0,
        "null_x_entries": 0,
        "player_entries": 0,
    }
    last_frame = None
    seen_period2 = False
    with open(path, "rb") as fh:
        for lineno, raw in enumerate(fh, 1):
            if not raw.strip():
                continue
            rec = json.loads(raw)
            stats["lines"] += 1
            frame = rec["frame"]
            if not isinstance(frame, int):
                raise SystemExit(f"{path}:{lineno}: non-integer frame {frame!r}")
            if last_frame is not None and frame <= last_frame:
                raise SystemExit(f"{path}:{lineno}: frames not strictly increasing")
            last_frame = frame
            period = rec["period"]
            pdata = rec.get("player_data") or []
            if period not in (1, 2):
                if period is not None:
                    raise SystemExit(f"{path}:{lineno}: unexpected period {period!r}")
                stats["frames_without_period"] += 1
                if any(p.get("x") is not None for p in pdata):
                    stats["frames_without_period_with_players"] += 1
                continue
            if period == 2:
                seen_period2 = True
            elif seen_period2:
                raise SystemExit(f"{path}:{lineno}: period 1 frame after period 2")
            seen = set()
            for p in pdata:
                pid = p["player_id"]
                if pid in seen:
                    raise SystemExit(f"{path}:{lineno}: duplicate player_id {pid}")
                seen.add(pid)
                stats["player_entries"] += 1
                if pid in excluded_ids:
                    raise SystemExit(f"{path}:{lineno}: player_id {pid} is ball/referee")
                if pid not in lineup_ids:
                    raise SystemExit(f"{path}:{lineno}: player_id {pid} not in lineup")
                x = p.get("x")
                if x is None:
                    stats["null_x_entries"] += 1
                    continue
                if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
                    raise SystemExit(f"{path}:{lineno}: bad x {x!r}")
                cm = to_cm(x, f"{path}:{lineno}")
                t = tracks.get(pid)
                if t is None:
                    t = tracks[pid] = {
                        "values": array("h"),
                        "frames": array("l"),
                        "periods": array("b"),
                        "detected": 0,
                    }
                t["values"].append(cm)
                t["frames"].append(frame)
                t["periods"].append(period)
                if p.get("is_detected") is True:
                    t["detected"] += 1
                elif p.get("is_detected") is not False:
                    raise SystemExit(f"{path}:{lineno}: is_detected not boolean")
    return tracks, stats


def track_meta(t):
    frames, periods = t["frames"], t["periods"]
    n = len(frames)
    p1 = sum(1 for p in periods if p == 1)
    gaps = 0
    for i in range(1, n):
        if periods[i] == periods[i - 1] and frames[i] - frames[i - 1] != 1:
            gaps += 1
    return {
        "period1_values": p1,
        "period2_values": n - p1,
        "period_boundary_index": p1,
        "first_frame": frames[0],
        "last_frame": frames[-1],
        "frame_gaps_within_period": gaps,
        "detected_values": t["detected"],
        "detected_fraction": round(t["detected"] / n, 6),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--skip-size-check", action="store_true")
    args = ap.parse_args()

    root = Path(args.repo_root) / args.data_dir
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()

    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host for array('h')")

    rows = []
    build_stats = {"matches": [], "dropped_short_tracks": []}
    for src in load_sources(args.sources):
        match_id = int(src["match_id"])
        mdir = dl / "matches" / str(match_id)
        tpath = mdir / f"{match_id}_tracking_extrapolated.jsonl"
        mpath = mdir / f"{match_id}_match.json"
        if not args.skip_size_check:
            if tpath.stat().st_size != int(src["tracking_size"]):
                raise SystemExit(f"{tpath}: size differs from sources.tsv")
            if mpath.stat().st_size != int(src["match_json_size"]):
                raise SystemExit(f"{mpath}: size differs from sources.tsv")
        meta, players, referees, ball_obj = lineup(mpath)
        excluded = set(referees)
        if ball_obj is not None:
            excluded.add(int(ball_obj))
        if players & excluded:
            raise SystemExit(f"{match_id}: lineup ids overlap ball/referee ids")
        tracks, stats = parse_match(tpath, match_id, players, excluded)
        kept = dropped = 0
        for pid in sorted(tracks):
            t = tracks[pid]
            n = len(t["values"])
            if n < MIN_TRACK_FRAMES:
                dropped += 1
                build_stats["dropped_short_tracks"].append(
                    {"match_id": match_id, "player_id": pid, "values": n})
                continue
            vals = t["values"]
            if min(vals) == max(vals):
                raise SystemExit(f"{match_id}/{pid}: constant track")
            payload = vals.tobytes()
            name = f"{match_id}_{pid}.bin"
            path = out_dir / name
            path.write_bytes(payload)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.relative_to(root)),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": n,
                "match_id": match_id,
                "player_id": pid,
                "pitch_length_m": meta.get("pitch_length"),
                "pitch_width_m": meta.get("pitch_width"),
                "unit": "centimetre",
                "min": min(vals),
                "max": max(vals),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            row.update(track_meta(t))
            rows.append(row)
            kept += 1
        stats.update({"match_id": match_id, "tracks_kept": kept, "tracks_dropped_short": dropped})
        build_stats["matches"].append(stats)
        print(f"match {match_id}: lines={stats['lines']} kept={kept} dropped_short={dropped} "
              f"null_x={stats['null_x_entries']}", flush=True)

    rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total_vals = sum(r["value_count"] for r in rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    det = sum(r["detected_values"] for r in rows)
    lens = sorted(r["value_count"] for r in rows)
    build_stats.update({
        "sample_count": len(rows),
        "total_values": total_vals,
        "total_size_bytes": total_bytes,
        "median_values": lens[len(lens) // 2] if lens else 0,
        "detected_fraction_overall": round(det / total_vals, 6) if total_vals else 0,
    })
    (filt_dir / "build_stats.json").write_text(json.dumps(build_stats, indent=1, sort_keys=True))
    print(f"samples={len(rows)} values={total_vals} bytes={total_bytes} "
          f"median={build_stats['median_values']} detected={build_stats['detected_fraction_overall']} "
          f"dropped_short={len(build_stats['dropped_short_tracks'])}")
    if not rows:
        raise SystemExit("no samples produced")


if __name__ == "__main__":
    main()
