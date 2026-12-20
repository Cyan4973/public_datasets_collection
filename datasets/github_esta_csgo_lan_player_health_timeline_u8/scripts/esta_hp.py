#!/usr/bin/env python3
"""ESTA LAN per-player health timelines (uint8).

Subcommands:
  check-downloads  validate the downloaded .json.xz payloads
  build            emit one uint8 hp timeline per (demo, player)

Extraction policy (shared contract with scripts/verify_hp.py, which
re-implements it independently):
  * demos in lan_files.tsv order (sorted by file name);
  * every entry of gameRounds in file order, except rounds with
    isWarmup == true (none observed); a null "frames" is an empty round;
  * every frame in round order; within a frame side "t" then side "ct";
    every entry of side["players"] (null -> empty);
  * a player is keyed by its integer steamID (> 0), never by side or slot,
    because teams swap sides at halftime; entries without a positive integer
    steamID are skipped and counted (none observed);
  * dead players remain listed in frames with hp 0 (isAlive false); those
    zeros are kept, they are the source value. Frames in which a player is
    absent (disconnects) contribute nothing for that player: no imputation;
  * hp must be a JSON integer in 0..100, else the build fails;
  * a steamID appearing twice in one frame is fatal;
  * a timeline is kept iff it has >= 1000 frames AND >= 50% of the longest
    timeline of the same demo (drops substitutes / short presences) AND it
    takes at least two distinct values;
  * kept timelines are numbered p00.. in order of first appearance.
Never emitted: steamID, name, ping, or any other field.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import lzma
import os
import sys
from pathlib import Path

DATASET_ID = "github_esta_csgo_lan_player_health_timeline_u8"
SERIES_ID = "player_hp_u8"
MIN_FRAMES = 1000
MIN_PRESENCE_FRACTION = 0.5
XZ_MAGIC = b"\xfd7zXZ\x00"


def read_file_list(path: Path) -> list[tuple[str, int, str]]:
    rows = []
    with path.open() as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != ["file", "size_bytes", "git_blob_sha1"]:
            raise SystemExit(f"unexpected header in {path}: {header}")
        for line in f:
            name, size, sha1 = line.rstrip("\n").split("\t")
            rows.append((name, int(size), sha1))
    names = [r[0] for r in rows]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit("file list must be sorted and unique")
    return rows


def git_blob_sha1_and_sha256(path: Path) -> tuple[str, str]:
    size = path.stat().st_size
    g = hashlib.sha1(b"blob %d\x00" % size)
    s = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            g.update(chunk)
            s.update(chunk)
    return g.hexdigest(), s.hexdigest()


def check_xz_json(path: Path) -> int:
    """Fully decode the xz stream (verifies CRCs); check it is a JSON object
    containing a "gameRounds" key and ending with "}"."""
    with path.open("rb") as f:
        if f.read(6) != XZ_MAGIC:
            raise ValueError("missing xz magic")
    total = 0
    first = b""
    last = b""
    found = False
    carry = b""
    with lzma.open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 22)
            if not chunk:
                break
            if not first:
                first = chunk[:64].lstrip()
            if not found and b'"gameRounds"' in carry + chunk:
                found = True
            carry = chunk[-16:]
            last = (last + chunk)[-64:]
            total += len(chunk)
    if not first.startswith(b"{"):
        raise ValueError("decoded payload is not a JSON object")
    if not last.rstrip().endswith(b"}"):
        raise ValueError("decoded JSON is truncated")
    if not found:
        raise ValueError('decoded JSON has no "gameRounds" key')
    return total


def cmd_check_downloads(args: argparse.Namespace) -> None:
    rows = read_file_list(Path(args.file_list))
    lan = Path(args.lan_dir)
    stamps = Path(args.stamp_dir)
    stamps.mkdir(parents=True, exist_ok=True)
    sums = []
    decoded_total = 0
    for i, (name, size, sha1) in enumerate(rows, 1):
        path = lan / name
        if not path.is_file():
            raise SystemExit(f"missing download {path}")
        if path.stat().st_size != size:
            path.unlink()
            raise SystemExit(f"size mismatch for {name}; removed, re-run download.sh")
        stamp = stamps / (name + ".ok")
        if stamp.is_file():
            got_sha1, got_sha256, dec = stamp.read_text().split()
            if got_sha1 == sha1 and os.path.getmtime(stamp) >= os.path.getmtime(path):
                sums.append((got_sha256, name))
                decoded_total += int(dec)
                continue
        got_sha1, got_sha256 = git_blob_sha1_and_sha256(path)
        if got_sha1 != sha1:
            path.unlink()
            raise SystemExit(
                f"git blob SHA-1 mismatch for {name}: expected {sha1} got {got_sha1}; removed"
            )
        try:
            dec = check_xz_json(path)
        except (ValueError, lzma.LZMAError, EOFError) as exc:
            path.unlink()
            raise SystemExit(f"invalid payload {name}: {exc}; removed")
        stamp.write_text(f"{got_sha1} {got_sha256} {dec}\n")
        sums.append((got_sha256, name))
        decoded_total += dec
        if i % 50 == 0 or i == len(rows):
            print(f"validated {i}/{len(rows)}", flush=True)
    with open(args.sha256sums, "w") as f:
        for sha, name in sums:
            f.write(f"{sha}  lan/{name}\n")
    print(
        f"payload_validation=ok files={len(rows)} "
        f"compressed_bytes={sum(r[1] for r in rows)} decoded_json_bytes={decoded_total}"
    )


def extract_timelines(path: Path) -> tuple[dict, list[list[int]], dict]:
    with lzma.open(path, "rb") as f:
        doc = json.load(f)
    if not isinstance(doc, dict) or not isinstance(doc.get("gameRounds"), list):
        raise SystemExit(f"{path.name}: no gameRounds list")
    order: list[int] = []
    timelines: dict[int, list[int]] = {}
    st = collections.Counter()
    for rnd in doc["gameRounds"]:
        if rnd.get("isWarmup") is True:
            st["warmup_rounds_skipped"] += 1
            continue
        st["rounds"] += 1
        frames = rnd.get("frames")
        if frames is None:
            st["rounds_null_frames"] += 1
            continue
        for frame in frames:
            st["frames"] += 1
            seen: set[int] = set()
            for side in ("t", "ct"):
                side_obj = frame.get(side) or {}
                for p in side_obj.get("players") or []:
                    sid = p.get("steamID")
                    if not isinstance(sid, int) or isinstance(sid, bool) or sid <= 0:
                        st["unkeyed_player_entries"] += 1
                        continue
                    if sid in seen:
                        raise SystemExit(f"{path.name}: steamID repeated within a frame")
                    seen.add(sid)
                    hp = p.get("hp")
                    if not isinstance(hp, int) or isinstance(hp, bool) or not 0 <= hp <= 100:
                        raise SystemExit(f"{path.name}: invalid hp {hp!r}")
                    if p.get("isAlive") is False and hp != 0:
                        st["dead_nonzero_hp"] += 1
                    if sid not in timelines:
                        timelines[sid] = []
                        order.append(sid)
                    timelines[sid].append(hp)
    longest = max((len(v) for v in timelines.values()), default=0)
    kept = []
    for sid in order:
        tl = timelines[sid]
        if len(tl) < MIN_FRAMES:
            st["players_dropped_short"] += 1
        elif len(tl) < MIN_PRESENCE_FRACTION * longest:
            st["players_dropped_low_presence"] += 1
        elif len(set(tl)) < 2:
            st["players_dropped_constant"] += 1
        else:
            kept.append(tl)
    st["players_seen"] = len(order)
    meta = {
        "demoId": doc.get("demoId"),
        "mapName": doc.get("mapName"),
        "tickRate": doc.get("tickRate"),
        "parseRate": (doc.get("parserParameters") or {}).get("parseRate"),
        "competitionName": doc.get("competitionName"),
    }
    return meta, kept, dict(st)


def cmd_build(args: argparse.Namespace) -> None:
    rows = read_file_list(Path(args.file_list))
    lan = Path(args.lan_dir)
    data_root = Path(args.data_root)
    out_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    if out_dir.exists():
        for old in out_dir.glob("*.bin"):
            old.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    hist = collections.Counter()
    totals = collections.Counter()
    maps = collections.Counter()
    parse_rates = collections.Counter()
    lengths = []
    agg = hashlib.sha256()
    tmp_index = index_path.with_suffix(".jsonl.tmp")
    with tmp_index.open("w") as idx:
        for i, (name, _size, _sha1) in enumerate(rows, 1):
            demo = name[: -len(".json.xz")]
            meta, kept, st = extract_timelines(lan / name)
            totals.update(st)
            maps[meta["mapName"]] += 1
            parse_rates[str(meta["parseRate"])] += 1
            if meta["demoId"] != demo:
                totals["demoid_filename_mismatch"] += 1
            for k, tl in enumerate(kept):
                payload = bytes(tl)
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{demo}__p{k:02d}.bin"
                (data_root / rel).write_bytes(payload)
                digest = hashlib.sha256(payload).hexdigest()
                agg.update(digest.encode())
                hist.update(payload)
                lengths.append(len(payload))
                row = {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(payload),
                    "value_count": len(payload),
                    "min": min(payload),
                    "max": max(payload),
                    "sha256": digest,
                    "source_file": f"data/lan/{name}",
                    "map_name": meta["mapName"],
                    "player_rank": k,
                }
                idx.write(json.dumps(row, sort_keys=True) + "\n")
            if i % 25 == 0 or i == len(rows):
                print(f"built {i}/{len(rows)} samples={len(lengths)}", flush=True)
    os.replace(tmp_index, index_path)

    total = sum(hist.values())
    lengths_sorted = sorted(lengths)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "demos": len(rows),
        "sample_count": len(lengths),
        "total_values": total,
        "total_size_bytes": total,
        "min_sample_values": lengths_sorted[0],
        "median_sample_values": lengths_sorted[len(lengths_sorted) // 2],
        "max_sample_values": lengths_sorted[-1],
        "hp100_share": hist[100] / total,
        "hp0_share": hist[0] / total,
        "distinct_values": len(hist),
        "histogram": {str(k): hist[k] for k in sorted(hist)},
        "maps": dict(sorted(maps.items(), key=lambda kv: str(kv[0]))),
        "parse_rates": dict(parse_rates),
        "policy_counters": dict(sorted(totals.items())),
        "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "histogram"}, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-downloads")
    c.add_argument("--file-list", required=True)
    c.add_argument("--lan-dir", required=True)
    c.add_argument("--stamp-dir", required=True)
    c.add_argument("--sha256sums", required=True)
    b = sub.add_parser("build")
    b.add_argument("--file-list", required=True)
    b.add_argument("--lan-dir", required=True)
    b.add_argument("--samples-dir", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    if args.cmd == "check-downloads":
        cmd_check_downloads(args)
    else:
        cmd_build(args)


if __name__ == "__main__":
    sys.exit(main())
