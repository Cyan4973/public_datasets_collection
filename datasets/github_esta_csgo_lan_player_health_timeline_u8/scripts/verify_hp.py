#!/usr/bin/env python3
"""Independent verification for github_esta_csgo_lan_player_health_timeline_u8.

Re-derives every player hp timeline from the downloaded .json.xz files with
its own extraction code (same documented policy as scripts/esta_hp.py, not
the same code), then checks byte-for-byte equality with the emitted samples,
the sample index, the manifest totals and degeneracy rules.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "github_esta_csgo_lan_player_health_timeline_u8"
SERIES_ID = "player_hp_u8"
REQUIRED = {
    "dataset_id": DATASET_ID,
    "series_id": SERIES_ID,
    "numeric_kind": "uint",
    "bit_width": 8,
    "endianness": "little",
    "element_size_bytes": 1,
}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def rederive(path: Path) -> list[bytes]:
    with lzma.open(path, "rb") as f:
        doc = json.load(f)
    per_player: dict[int, bytearray] = {}
    first_seen: list[int] = []
    for rnd in doc["gameRounds"]:
        if rnd.get("isWarmup") is True:
            continue
        for frame in rnd.get("frames") or ():
            in_frame = []
            for side in ("t", "ct"):
                players = (frame.get(side) or {}).get("players") or ()
                for p in players:
                    sid = p.get("steamID")
                    if type(sid) is not int or sid <= 0:
                        continue
                    hp = p.get("hp")
                    if type(hp) is not int or hp < 0 or hp > 100:
                        fail(f"{path.name}: hp out of domain {hp!r}")
                    in_frame.append(sid)
                    buf = per_player.get(sid)
                    if buf is None:
                        buf = per_player[sid] = bytearray()
                        first_seen.append(sid)
                    buf.append(hp)
            if len(in_frame) != len(set(in_frame)):
                fail(f"{path.name}: duplicate steamID inside a frame")
    if not per_player:
        return []
    longest = max(len(b) for b in per_player.values())
    out = []
    for sid in first_seen:
        b = per_player[sid]
        if len(b) >= 1000 and 2 * len(b) >= longest and min(b) != max(b):
            out.append(bytes(b))
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file-list", required=True)
    ap.add_argument("--lan-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    lan = Path(args.lan_dir)

    names = [l.split("\t")[0] for l in Path(args.file_list).read_text().splitlines()[1:]]
    if len(names) != 680:
        fail(f"expected 680 LAN demos in file list, got {len(names)}")

    rows = [json.loads(l) for l in Path(args.index).read_text().splitlines() if l.strip()]
    by_demo: dict[str, list[dict]] = {}
    for r in rows:
        for k, v in REQUIRED.items():
            if r.get(k) != v:
                fail(f"index field {k}={r.get(k)!r} in {r.get('sample_path')}")
        if r["sample_size_bytes"] != r["value_count"]:
            fail("sample_size_bytes != value_count for uint8")
        demo = Path(r["sample_path"]).name.split("__p")[0]
        by_demo.setdefault(demo, []).append(r)

    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.glob("*.bin")}
    indexed = {Path(r["sample_path"]).name for r in rows}
    if on_disk != indexed:
        fail(f"sample files and index disagree: {len(on_disk ^ indexed)} differ")
    if len(indexed) != len(rows):
        fail("duplicate sample paths in index")

    hist = Counter()
    lengths = []
    n_checked = 0
    for i, name in enumerate(names, 1):
        demo = name[: -len(".json.xz")]
        expected = rederive(lan / name)
        got_rows = sorted(by_demo.get(demo, []), key=lambda r: r["sample_path"])
        if len(expected) != len(got_rows):
            fail(f"{demo}: expected {len(expected)} samples, index has {len(got_rows)}")
        for k, (exp, r) in enumerate(zip(expected, got_rows)):
            want_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{demo}__p{k:02d}.bin"
            if r["sample_path"] != want_rel:
                fail(f"unexpected sample path {r['sample_path']} (want {want_rel})")
            data = (data_root / r["sample_path"]).read_bytes()
            if data != exp:
                fail(f"{want_rel}: bytes differ from independent re-derivation")
            if len(data) != r["sample_size_bytes"]:
                fail(f"{want_rel}: size mismatch")
            if hashlib.sha256(data).hexdigest() != r.get("sha256"):
                fail(f"{want_rel}: sha256 mismatch")
            if min(data) != r.get("min") or max(data) != r.get("max"):
                fail(f"{want_rel}: min/max mismatch")
            if max(data) > 100 or min(data) == max(data) or len(data) < 1000:
                fail(f"{want_rel}: degenerate or out-of-domain sample")
            hist.update(data)
            lengths.append(len(data))
            n_checked += 1
        if i % 50 == 0 or i == len(names):
            print(f"verified {i}/{len(names)} demos samples={n_checked}", flush=True)

    if n_checked != len(rows):
        fail("not every index row was checked")
    total = sum(hist.values())
    if total < 10000 or sorted(lengths)[len(lengths) // 2] < 1000:
        fail("acceptance floor not met")
    top_value, top_count = hist.most_common(1)[0]
    if top_count / total >= 0.80:
        fail(f"value {top_value} fills {top_count / total:.3f} of the series")
    if len(hist) < 50:
        fail(f"only {len(hist)} distinct hp values")

    stats = json.loads(Path(args.stats).read_text())
    if stats["sample_count"] != len(rows) or stats["total_size_bytes"] != total:
        fail("ingest_stats.json disagrees with realized output")

    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one player_hp_u8 series")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(
            f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {len(rows)}/{total}"
        )

    print(
        f"verify_ok samples={len(rows)} values={total} distinct={len(hist)} "
        f"hp100_share={hist[100] / total:.4f} hp0_share={hist[0] / total:.4f} "
        f"median_len={sorted(lengths)[len(lengths) // 2]} min_len={min(lengths)} max_len={max(lengths)}"
    )


if __name__ == "__main__":
    sys.exit(main())
