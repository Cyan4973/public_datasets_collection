#!/usr/bin/env python3
"""SC2EGSet per-player CameraUpdate target.x -> uint16 samples.

Subcommands:
  check-downloads  validate the pinned outer pack zips (size, sha256, zip
                   structure, SC2InfoExtractorGo summary JSON) and write
                   SHA256SUMS
  build            emit one LE uint16 sample per (replay, active player)

Pure standard library. The outer pack zips store their members with bzip2
(zip method 12); the inner <pack>_data.zip holds one deflated
<hash>.SC2Replay.json per replay. The inner zip is extracted to a temporary
file, replays are parsed one at a time, and the temporary file is deleted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import zipfile
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "hf_sc2egset_starcraft2_player_camera_target_x_u16"
SERIES_ID = "camera_target_x_u16"
SCALE = 256          # SC2 replay protocol camera target unit: 1/256 map cell
MIN_EVENTS = 100     # walkover / instant-leave streams below this are dropped
DEDUP_PREFIX = 50    # game fingerprint: first N camera values of each player
REPLAY_SUFFIX = ".SC2Replay.json"


def log(msg: str) -> None:
    print(msg, flush=True)


def fatal(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def read_packs(path: Path) -> list[tuple[str, int, str]]:
    rows = []
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != ["name", "size_bytes", "sha256"]:
            fatal(f"unexpected packs.tsv header {header}")
        for line in f:
            name, size, sha = line.rstrip("\n").split("\t")
            rows.append((name, int(size), sha))
    if not rows:
        fatal("packs.tsv is empty")
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 22)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# --------------------------------------------------------------------------
def cmd_check_downloads(a: argparse.Namespace) -> None:
    packs = read_packs(Path(a.packs))
    pack_dir = Path(a.pack_dir)
    lines = []
    for i, (name, size, sha) in enumerate(packs, 1):
        p = pack_dir / f"{name}.zip"
        if not p.is_file() or p.stat().st_size != size:
            fatal(f"{p} missing or wrong size (expected {size})")
        got = sha256_file(p)
        if got != sha:
            fatal(f"{p.name} sha256 {got} != pinned {sha}")
        try:
            with zipfile.ZipFile(p) as z:
                names = z.namelist()
                data_member = f"{name}_data.zip"
                summary_member = f"{name}_summary.json"
                if data_member not in names or summary_member not in names:
                    fatal(f"{p.name}: missing {data_member} or {summary_member}: {names}")
                info = z.getinfo(data_member)
                if info.file_size < 100_000:
                    fatal(f"{p.name}: {data_member} implausibly small ({info.file_size})")
                summary = json.loads(z.read(summary_member))
        except zipfile.BadZipFile as e:
            fatal(f"{p.name}: bad zip: {e}")
        gv = (summary.get("Summary") or {}).get("gameVersions")
        if not isinstance(gv, dict) or not gv:
            fatal(f"{p.name}: summary JSON lacks Summary.gameVersions")
        n_replays = sum(int(v) for v in gv.values())
        log(f"[{i}/{len(packs)}] ok {name} size={size} replays_in_summary={n_replays} "
            f"versions={sorted(gv)}")
        lines.append(f"{sha}  packs/{name}.zip\n")
    with open(a.sha256sums, "w") as f:
        f.writelines(lines)
    log(f"check-downloads ok: {len(packs)} packs, SHA256SUMS written")


# --------------------------------------------------------------------------
def extract_streams(doc: dict, ctr: Counter) -> tuple[str, list[tuple[int, array]], dict]:
    """Return (status, [(playerID, values)], meta) for one replay document."""
    toon = doc.get("ToonPlayerDescMap")
    if not isinstance(toon, dict) or len(toon) != 2:
        return "not_two_players", [], {}
    players = []
    for v in toon.values():
        uid, pid = v.get("userID"), v.get("playerID")
        if type(uid) is not int or type(pid) is not int:
            return "bad_toon_map", [], {}
        players.append((pid, uid))
    if len({u for _, u in players}) != 2 or len({p for p, _ in players}) != 2:
        return "bad_toon_map", [], {}
    if (doc.get("details") or {}).get("gameSpeed") != "Faster":
        return "not_faster_speed", [], {}
    gd = (doc.get("initData") or {}).get("gameDescription") or {}
    msx = gd.get("mapSizeX")
    if type(msx) is not int or msx <= 0:
        return "bad_map_size", [], {}
    events = doc.get("gameEvents")
    if not isinstance(events, list) or not events:
        return "no_game_events", [], {}
    limit = min(msx * SCALE, 65535)
    by_uid = {u: array("H") for _, u in players}
    for e in events:
        if e.get("evtTypeName") != "CameraUpdate":
            continue
        tgt = e.get("target")
        if tgt is None:
            ctr["events_null_target"] += 1
            continue
        buf = by_uid.get(e["userid"]["userId"])
        if buf is None:
            ctr["events_non_player_user"] += 1
            continue
        x = tgt["x"]
        if type(x) not in (int, float):
            fatal(f"non-numeric camera target x {x!r}")
        v = x * SCALE
        iv = int(v)
        if iv != v or iv < 0 or iv > limit:
            fatal(f"camera target x={x!r} is not an integer multiple of 1/{SCALE} "
                  f"within [0, mapSizeX*{SCALE}={msx * SCALE}]: scaling changed?")
        buf.append(iv)
        ctr["events_player_kept"] += 1
    meta = {
        "game_version": (doc.get("header") or {}).get("version", ""),
        "map_size_x": msx,
    }
    return "ok", [(pid, by_uid[uid]) for pid, uid in sorted(players)], meta


def cmd_build(a: argparse.Namespace) -> None:
    packs = read_packs(Path(a.packs))
    pack_dir = Path(a.pack_dir)
    data_root = Path(a.data_root)
    sample_dir = Path(a.samples_dir) / SERIES_ID
    tmp_dir = Path(a.tmp_dir)
    index_path = Path(a.index)
    stats_path = Path(a.stats)
    if sample_dir.parent.exists():
        shutil.rmtree(sample_dir.parent)
    sample_dir.mkdir(parents=True)
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    ctr: Counter = Counter()
    per_pack: dict[str, Counter] = {}
    seen_hashes: set[str] = set()
    # Phase 1: collect the raw player streams of every eligible replay.
    cands = []   # (order, pack, hash, streams, meta)
    for pi, (pack, _size, _sha) in enumerate(packs, 1):
        inner_path = tmp_dir / f"{pack}_data.zip"
        with zipfile.ZipFile(pack_dir / f"{pack}.zip") as outer:
            with outer.open(f"{pack}_data.zip") as src, open(inner_path, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 22)
        pc = Counter()
        with zipfile.ZipFile(inner_path) as inner:
            names = sorted(n for n in inner.namelist() if n.endswith(REPLAY_SUFFIX))
            pc["other_members"] = len(inner.namelist()) - len(names)
            if not names:
                fatal(f"{pack}: inner zip holds no {REPLAY_SUFFIX} files")
            for name in names:
                h = name[: -len(REPLAY_SUFFIX)].rsplit("/", 1)[-1]
                pc["replays"] += 1
                if h in seen_hashes:
                    pc["replay_duplicate_hash"] += 1
                    continue
                seen_hashes.add(h)
                doc = json.loads(inner.read(name))
                status, streams, meta = extract_streams(doc, ctr)
                del doc
                if status != "ok":
                    pc["replay_skip_" + status] += 1
                    continue
                cands.append((len(cands), pack, h, streams, meta))
        inner_path.unlink()
        per_pack[pack] = pc
        log(f"[{pi}/{len(packs)}] {pack}: read {dict(sorted(pc.items()))}")
    tmp_dir.rmdir()

    # Phase 2: game-level dedup. The same game is sometimes present as several
    # replay files (saved by different clients, or a crashed game resumed from
    # replay, whose recording replays the original up to the resume point).
    # Fingerprint = (game version, mapSizeX, first DEDUP_PREFIX values of each
    # player stream in playerID order); only replays whose player streams all
    # have >= DEDUP_PREFIX values take part. Per group the replay with the
    # most player camera events is kept (ties: first in pack/name order).
    groups: dict[tuple, list] = {}
    for c in cands:
        _o, _pack, _h, streams, meta = c
        if all(len(v) >= DEDUP_PREFIX for _pid, v in streams):
            key = (meta["game_version"], meta["map_size_x"]) + tuple(
                v[:DEDUP_PREFIX].tobytes() for _pid, v in streams)
            groups.setdefault(key, []).append(c)
    losers: set[int] = set()
    dup_groups = 0
    for members in groups.values():
        if len(members) < 2:
            continue
        dup_groups += 1
        best = max(members, key=lambda c: (sum(len(v) for _p, v in c[3]), -c[0]))
        for c in members:
            if c is not best:
                losers.add(c[0])
                log(f"dedup: drop {c[1]}/{c[2]} (same game as kept {best[1]}/{best[2]})")
    ctr["dedup_groups"] = dup_groups

    agg = hashlib.sha256()
    lengths = []
    rows = []
    for order, pack, h, streams, meta in cands:
        pc = per_pack[pack]
        if order in losers:
            pc["replay_duplicate_game"] += 1
            continue
        pc["replays_used"] += 1
        for pid, vals in streams:
            if len(vals) == 0:
                pc["stream_drop_empty"] += 1
                continue
            if len(vals) < MIN_EVENTS:
                pc["stream_drop_below_min_events"] += 1
                continue
            if min(vals) == max(vals):
                pc["stream_drop_constant"] += 1
                continue
            stored = array("H", vals)
            if sys.byteorder != "little":
                stored.byteswap()
            raw = stored.tobytes()
            fname = f"{pack}__{h}__p{pid}.bin"
            out = sample_dir / fname
            out.write_bytes(raw)
            digest = hashlib.sha256(raw).hexdigest()
            agg.update(digest.encode())
            lengths.append(len(vals))
            pc["samples"] += 1
            pc["values"] += len(vals)
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": len(vals),
                "min": min(vals),
                "max": max(vals),
                "distinct_values": len(set(vals)),
                "sha256": digest,
                "pack": pack,
                "replay_hash": h,
                "player_id": pid,
                "game_version": meta["game_version"],
                "map_size_x": meta["map_size_x"],
            })
    for pack, pc in per_pack.items():
        for k, v in pc.items():
            ctr[k] += v
        per_pack[pack] = dict(sorted(pc.items()))
        log(f"{pack}: {per_pack[pack]}")
    if len({r["sha256"] for r in rows}) != len(rows):
        fatal("identical sample contents survived game-level dedup")

    with open(index_path, "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    lengths.sort()
    n = len(lengths)
    if n == 0:
        fatal("no samples emitted")
    median = lengths[n // 2] if n % 2 else (lengths[n // 2 - 1] + lengths[n // 2]) / 2
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "scale": SCALE,
        "min_events": MIN_EVENTS,
        "dedup_prefix": DEDUP_PREFIX,
        "sample_count": n,
        "total_values": sum(lengths),
        "total_size_bytes": 2 * sum(lengths),
        "median_values": median,
        "min_values": lengths[0],
        "max_values": lengths[-1],
        "counters": dict(sorted(ctr.items())),
        "per_pack": per_pack,
        "aggregate_sha256": agg.hexdigest(),
    }
    with open(stats_path, "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    log(json.dumps({k: v for k, v in stats.items() if k != "per_pack"}, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-downloads")
    c.add_argument("--packs", required=True)
    c.add_argument("--pack-dir", required=True)
    c.add_argument("--sha256sums", required=True)
    b = sub.add_parser("build")
    b.add_argument("--packs", required=True)
    b.add_argument("--pack-dir", required=True)
    b.add_argument("--samples-dir", required=True)
    b.add_argument("--tmp-dir", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    b.add_argument("--data-root", required=True)
    a = ap.parse_args()
    {"check-downloads": cmd_check_downloads, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
