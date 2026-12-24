#!/usr/bin/env python3
"""Independent verification for hf_sc2egset_starcraft2_player_camera_target_x_u16.

Re-derives every (replay, player) camera-target-x stream from the downloaded
pack zips with its own extraction code (same documented policy as
scripts/sc2cam.py, separate implementation), then checks byte equality with
the emitted samples, the sample index, ingest stats, manifest totals and
degeneracy rules.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import struct
import sys
import tomllib
import zipfile
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "hf_sc2egset_starcraft2_player_camera_target_x_u16"
SERIES_ID = "camera_target_x_u16"
FIXED = {
    "dataset_id": DATASET_ID,
    "series_id": SERIES_ID,
    "numeric_kind": "uint",
    "bit_width": 16,
    "endianness": "little",
    "element_size_bytes": 2,
}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def replay_streams(doc: dict) -> tuple[tuple, list[tuple[int, list[int]]]] | None:
    """None if the replay is excluded; else ((version, mapSizeX), [(playerID, values)])."""
    toon = doc.get("ToonPlayerDescMap")
    if not isinstance(toon, dict) or len(toon) != 2:
        return None
    pid_of_uid: dict[int, int] = {}
    for entry in toon.values():
        u, p = entry.get("userID"), entry.get("playerID")
        if not isinstance(u, int) or isinstance(u, bool) or not isinstance(p, int) or isinstance(p, bool):
            return None
        pid_of_uid[u] = p
    if len(pid_of_uid) != 2 or len(set(pid_of_uid.values())) != 2:
        return None
    if doc.get("details", {}).get("gameSpeed") != "Faster":
        return None
    msx = doc.get("initData", {}).get("gameDescription", {}).get("mapSizeX")
    if not isinstance(msx, int) or isinstance(msx, bool) or msx < 1:
        return None
    ev = doc.get("gameEvents")
    if not ev or not isinstance(ev, list):
        return None
    upper = min(256 * msx, 0xFFFF)
    out: dict[int, array] = {p: array('H') for p in pid_of_uid.values()}
    for e in ev:
        if e.get("evtTypeName") != "CameraUpdate" or e.get("target") is None:
            continue
        p = pid_of_uid.get(e["userid"]["userId"])
        if p is None:
            continue
        x = float(e["target"]["x"])
        m, ex = math.frexp(x)
        scaled = math.ldexp(m, ex + 8)
        if not scaled.is_integer() or not (0 <= scaled <= upper):
            fail(f"camera x {x!r} not on the 1/256 lattice within map width {msx}")
        out[p].append(int(scaled))
    return (doc.get("header", {}).get("version", ""), msx), sorted(out.items())


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--packs", required=True)
    ap.add_argument("--pack-dir", required=True)
    ap.add_argument("--tmp-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    tmp = Path(a.tmp_dir)
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)

    packs = [l.split("\t")[0] for l in Path(a.packs).read_text().splitlines()[1:] if l.strip()]
    index_rows = [json.loads(l) for l in Path(a.index).read_text().splitlines() if l.strip()]
    by_path = {}
    for r in index_rows:
        if r["sample_path"] in by_path:
            fail(f"duplicate index row {r['sample_path']}")
        by_path[r["sample_path"]] = r
    stats = json.loads(Path(a.stats).read_text())

    seen = set()
    drop = Counter()
    replays = []   # (seq, pack, hash, (version, msx), streams)
    for k, pack in enumerate(packs, 1):
        zpath = tmp / "inner.zip"
        with zipfile.ZipFile(Path(a.pack_dir) / f"{pack}.zip") as outer:
            with outer.open(pack + "_data.zip") as s, open(zpath, "wb") as d:
                shutil.copyfileobj(s, d, 1 << 22)
        n_pack = 0
        with zipfile.ZipFile(zpath) as inner:
            for name in sorted(inner.namelist()):
                if not name.endswith(".SC2Replay.json"):
                    continue
                h = name.split("/")[-1].split(".")[0]
                if h in seen:
                    continue
                seen.add(h)
                res = replay_streams(json.loads(inner.read(name)))
                if res is None:
                    drop["replay"] += 1
                    continue
                replays.append((len(replays), pack, h, res[0], res[1]))
                n_pack += 1
        zpath.unlink()
        print(f"[{k}/{len(packs)}] {pack}: {n_pack} replays re-derived", flush=True)
    tmp.rmdir()

    # Game-level dedup (same rule as the build, separate code): visit replays
    # by descending player-event count, then original order; the first replay
    # for each fingerprint wins.
    taken: set[tuple] = set()
    keep: set[int] = set()
    for seq, _pack, _h, vm, streams in sorted(
            replays, key=lambda r: (-sum(len(v) for _, v in r[4]), r[0])):
        if min(len(v) for _, v in streams) >= 50:
            fp = (vm, tuple(tuple(v[:50]) for _, v in streams))
            if fp in taken:
                drop["duplicate_game"] += 1
                continue
            taken.add(fp)
        keep.add(seq)

    expected_paths = []
    global_hist = Counter()
    total_values = 0
    for seq, pack, h, vm, res in replays:
        if seq not in keep:
            continue
        for pid, vals in res:
            if len(vals) < 100 or len(set(vals)) < 2:
                drop["stream"] += 1
                continue
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{pack}__{h}__p{pid}.bin"
            row = by_path.get(rel)
            if row is None:
                fail(f"missing index row for {rel}")
            want = struct.pack(f"<{len(vals)}H", *vals)
            got = (data_root / rel).read_bytes()
            if got != want:
                fail(f"sample bytes differ: {rel}")
            for key, val in FIXED.items():
                if row.get(key) != val:
                    fail(f"{rel}: index {key}={row.get(key)!r} != {val!r}")
            checks = {
                "sample_size_bytes": len(want),
                "value_count": len(vals),
                "min": min(vals),
                "max": max(vals),
                "distinct_values": len(set(vals)),
                "sha256": hashlib.sha256(want).hexdigest(),
                "pack": pack,
                "replay_hash": h,
                "player_id": pid,
                "game_version": vm[0],
                "map_size_x": vm[1],
            }
            for key, val in checks.items():
                if row.get(key) != val:
                    fail(f"{rel}: index {key}={row.get(key)!r} != {val!r}")
            expected_paths.append(rel)
            global_hist.update(vals)
            total_values += len(vals)

    if set(expected_paths) != set(by_path):
        extra = sorted(set(by_path) - set(expected_paths))[:5]
        fail(f"index has rows not re-derived: {extra}")
    on_disk = {str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID / SERIES_ID).iterdir()}
    if on_disk != set(expected_paths):
        fail(f"sample directory content differs from re-derived set ({len(on_disk)} vs {len(expected_paths)})")

    n = len(expected_paths)
    lens = sorted(by_path[p]["value_count"] for p in expected_paths)
    median = lens[n // 2] if n % 2 else (lens[n // 2 - 1] + lens[n // 2]) / 2
    total_bytes = 2 * total_values
    if n < 50 or total_values < 10_000 or median < 1000:
        fail(f"below floor: samples={n} values={total_values} median={median}")
    if len(global_hist) < 1000:
        fail(f"degenerate: only {len(global_hist)} distinct values overall")
    top_share = global_hist.most_common(1)[0][1] / total_values
    if top_share >= 0.8:
        fail(f"degenerate: top value share {top_share:.3f}")
    if len({by_path[p]["sha256"] for p in expected_paths}) != n:
        fail("duplicate sample contents")
    if stats.get("counters", {}).get("replay_duplicate_game", 0) != drop["duplicate_game"]:
        fail(f"ingest_stats replay_duplicate_game != re-derived {drop['duplicate_game']}")
    for key, val in (("sample_count", n), ("total_values", total_values),
                     ("total_size_bytes", total_bytes), ("median_values", median)):
        if stats.get(key) != val:
            fail(f"ingest_stats {key}={stats.get(key)!r} != {val!r}")

    man = tomllib.loads(Path(a.manifest).read_text())
    if man["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one camera_target_x_u16 series")
    s = series[0]
    if s.get("sample_count") != n or s.get("total_size_bytes") != total_bytes:
        fail(f"manifest totals {s.get('sample_count')}/{s.get('total_size_bytes')} "
             f"!= realized {n}/{total_bytes}")
    if s.get("role") != "primary" or s.get("numeric_kind") != "uint" or s.get("bit_width") != 16:
        fail("manifest series declaration mismatch")
    print(json.dumps({
        "verify": "ok", "samples": n, "values": total_values, "bytes": total_bytes,
        "median_values": median, "min_values": lens[0], "max_values": lens[-1],
        "distinct_values_global": len(global_hist), "top_value_share": round(top_share, 4),
        "dropped_replays": drop["replay"], "dropped_streams": drop["stream"],
        "dropped_duplicate_games": drop["duplicate_game"],
    }, sort_keys=True))


if __name__ == "__main__":
    main()
