#!/usr/bin/env python3
"""Independently re-derive every SkillCorner player-x track and check samples,
index, and manifest.

Independence from build_tracks.py: x is parsed as an exact decimal
(json parse_float=Decimal) and converted with Decimal arithmetic, samples are
re-encoded with struct '<h', and download sha256 values are re-hashed.
"""
import argparse
import csv
import hashlib
import json
import re
import struct
from decimal import Decimal
from pathlib import Path

DATASET_ID = "skillcorner_aleague_broadcast_tracking_player_x_cm_i16"
SERIES_ID = "player_x_cm_i16"
MIN_TRACK_FRAMES = 1000
MIN_DISTINCT = 16
REQUIRED_INDEX = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_series(manifest_path):
    """Tiny TOML subset reader: pull sample_count/total_size_bytes per [[series]]."""
    out, cur = {}, None
    for line in Path(manifest_path).read_text().splitlines():
        s = line.strip()
        if s == "[[series]]":
            cur = {}
            continue
        if s.startswith("["):
            cur = None
            continue
        if cur is None:
            continue
        m = re.match(r'^(\w+)\s*=\s*(.+)$', s)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        if k == "id":
            cur["id"] = v.strip('"')
            out[cur["id"]] = cur
        elif k in ("sample_count", "total_size_bytes"):
            cur[k] = int(v)
        elif k == "role":
            cur[k] = v.strip('"')
    return out


def derive(path, lineup_ids, ball_obj):
    tracks = {}
    prev = None
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            rec = json.loads(line, parse_float=Decimal)
            fr = rec["frame"]
            if prev is not None and fr <= prev:
                raise SystemExit(f"{path}: non-increasing frame {fr}")
            prev = fr
            per = rec["period"]
            if per is None:
                continue
            if per not in (1, 2):
                raise SystemExit(f"{path}: bad period {per!r}")
            ids = [p["player_id"] for p in rec["player_data"]]
            if len(ids) != len(set(ids)):
                raise SystemExit(f"{path}: duplicate player in frame {fr}")
            for p in rec["player_data"]:
                pid = p["player_id"]
                if pid == ball_obj or pid not in lineup_ids:
                    raise SystemExit(f"{path}: non-player id {pid} in frame {fr}")
                x = p["x"]
                if x is None:
                    continue
                d = Decimal(x) * 100
                if d != d.to_integral_value():
                    raise SystemExit(f"{path}: x={x} has more than two decimals")
                cm = int(d)
                if not -32768 <= cm <= 32767:
                    raise SystemExit(f"{path}: x={x} outside int16")
                t = tracks.setdefault(pid, {"v": [], "per": [], "fr": [], "det": 0})
                t["v"].append(cm)
                t["per"].append(per)
                t["fr"].append(fr)
                if p["is_detected"]:
                    t["det"] += 1
    return tracks


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--skip-hash", action="store_true")
    ap.add_argument("--skip-manifest", action="store_true")
    args = ap.parse_args()

    root = Path(args.repo_root) / args.data_dir
    dl = root / "downloads" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID

    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    by_path = {}
    for r in rows:
        for k in REQUIRED_INDEX:
            if k not in r:
                raise SystemExit(f"index row lacks {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"],
                r["endianness"], r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            raise SystemExit(f"index row has wrong type fields: {r['sample_path']}")
        if r["sample_path"] in by_path:
            raise SystemExit(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r
    on_disk = {str(p.relative_to(root)) for p in sample_dir.glob("*.bin")}
    if on_disk != set(by_path):
        raise SystemExit(f"sample files and index differ: {len(on_disk)} files vs {len(by_path)} rows")

    expected = set()
    sources = list(csv.DictReader(open(args.sources, newline=""), delimiter="\t"))
    for src in sources:
        mid = int(src["match_id"])
        mdir = dl / "matches" / str(mid)
        tpath = mdir / f"{mid}_tracking_extrapolated.jsonl"
        mpath = mdir / f"{mid}_match.json"
        if not args.skip_hash:
            if sha256_file(tpath) != src["tracking_sha256"]:
                raise SystemExit(f"{tpath}: sha256 mismatch")
            if sha256_file(mpath) != src["match_json_sha256"]:
                raise SystemExit(f"{mpath}: sha256 mismatch")
        meta = json.loads(mpath.read_text())
        lineup_ids = {p["id"] for p in meta["players"]}
        ball_obj = meta["ball"]["trackable_object"]
        tracks = derive(tpath, lineup_ids, ball_obj)
        for pid, t in sorted(tracks.items()):
            if len(t["v"]) < MIN_TRACK_FRAMES:
                continue
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{mid}_{pid}.bin"
            expected.add(rel)
            if rel not in by_path:
                raise SystemExit(f"missing sample {rel}")
            r = by_path[rel]
            want = struct.pack(f"<{len(t['v'])}h", *t["v"])
            got = (root / rel).read_bytes()
            if got != want:
                raise SystemExit(f"{rel}: bytes differ from re-derivation")
            n = len(t["v"])
            p1 = t["per"].count(1)
            checks = {
                "value_count": n,
                "sample_size_bytes": 2 * n,
                "match_id": mid,
                "player_id": pid,
                "min": min(t["v"]),
                "max": max(t["v"]),
                "period_boundary_index": p1,
                "period1_values": p1,
                "period2_values": n - p1,
                "first_frame": t["fr"][0],
                "last_frame": t["fr"][-1],
                "detected_values": t["det"],
                "sha256": hashlib.sha256(got).hexdigest(),
            }
            for k, v in checks.items():
                if r.get(k) != v:
                    raise SystemExit(f"{rel}: index {k}={r.get(k)!r} != {v!r}")
            if abs(r["detected_fraction"] - t["det"] / n) > 1e-6:
                raise SystemExit(f"{rel}: detected_fraction mismatch")
            if len(set(t["v"])) < MIN_DISTINCT:
                raise SystemExit(f"{rel}: degenerate track ({len(set(t['v']))} distinct values)")
            if max(abs(t["v"][i] - t["v"][i - 1]) for i in range(1, n)) == 0:
                raise SystemExit(f"{rel}: constant track")
        print(f"verified match {mid}", flush=True)

    if expected != set(by_path):
        raise SystemExit(f"index has {len(set(by_path) - expected)} unexpected samples")

    count = len(rows)
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    total_vals = sum(r["value_count"] for r in rows)
    lens = sorted(r["value_count"] for r in rows)
    median = lens[len(lens) // 2]
    if total_vals < 10000 and total_bytes < 100000:
        raise SystemExit("below repository volume floor")
    if median < 1000:
        raise SystemExit(f"median sample length {median} < 1000")
    if not args.skip_manifest:
        ms = manifest_series(args.manifest)
        s = ms.get(SERIES_ID)
        if not s or s.get("role") != "primary":
            raise SystemExit("manifest lacks primary series " + SERIES_ID)
        if s.get("sample_count") != count or s.get("total_size_bytes") != total_bytes:
            raise SystemExit(f"manifest counts {s.get('sample_count')}/{s.get('total_size_bytes')} "
                             f"!= realized {count}/{total_bytes}")
    print(f"verify ok: samples={count} values={total_vals} bytes={total_bytes} median={median}")


if __name__ == "__main__":
    main()
