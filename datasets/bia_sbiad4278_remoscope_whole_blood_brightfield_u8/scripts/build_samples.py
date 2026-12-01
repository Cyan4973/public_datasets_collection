#!/usr/bin/env python3
"""Build one raw uint8 772x1032 Remoscope frame per pinned experiment store.

Uses only files fetched by download.sh: the central directory and the
range-fetched chunk member (local header + payload) of each store.  The local
header is re-parsed, the CRC-32 from the central directory is re-checked, and
the 796,704 payload bytes are written unchanged (row-major 772 rows x 1032
columns, one byte per pixel).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import remo_tool as rt  # noqa: E402

DATASET_ID = "bia_sbiad4278_remoscope_whole_blood_brightfield_u8"
SERIES_ID = "remoscope_frame_u8"


def load_frame_pins(path: Path) -> dict[str, tuple[int, str]]:
    out = {}
    if not path.exists():
        return out
    for line in path.read_text().splitlines()[1:]:
        if line.strip():
            exp, k, sha = line.split("\t")[:3]
            out[exp] = (int(k), sha)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    root = Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    pins = rt.load_pins(recipe / "stores_pinned.tsv")
    frame_pins = load_frame_pins(recipe / "frames_pinned.tsv")

    if out_dir.exists():
        for f in out_dir.glob("*.bin"):
            f.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    rows = []
    seen_sha: dict[str, str] = {}
    for exp in sorted(pins):
        pin = pins[exp]
        _, chunks = rt.store_members(dl / "cd" / f"{exp}.cd.bin", pin)
        k = int((dl / "member" / f"{exp}.chunk").read_text().strip())
        order = rt.candidate_order(chunks)
        if k not in order:
            raise SystemExit(f"FATAL: {exp}: chunk {k} is not among the deterministic candidates {order}")
        m = chunks[k]
        buf = (dl / "member" / f"{exp}.member.bin").read_bytes()
        s, e = rt.member_range(m)
        e = min(e, pin["cd_offset"] - 1)
        if len(buf) != e - s + 1:
            raise SystemExit(f"FATAL: {exp}: member range length {len(buf)} != {e - s + 1}")
        data = rt.parse_local(buf, m)
        st = rt.frame_stats(data)
        prob = rt.frame_problem(st)
        if prob:
            raise SystemExit(f"FATAL: {exp}: chunk {k}: {prob}")
        sha = hashlib.sha256(data).hexdigest()
        if sha in seen_sha:
            raise SystemExit(f"FATAL: {exp} frame duplicates {seen_sha[sha]}")
        seen_sha[sha] = exp
        if exp in frame_pins and frame_pins[exp] != (k, sha):
            raise SystemExit(f"FATAL: {exp}: frame (chunk {k}, sha {sha}) differs from frames_pinned.tsv {frame_pins[exp]}")
        name = f"{exp}_chunk{k:05d}.bin"
        (out_dir / name).write_bytes(data)
        tel_path = dl / "telemetry" / f"{exp}.json"
        tel = json.loads(tel_path.read_text()) if tel_path.exists() else {}
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(data),
                "value_count": len(data),
                "shape": [rt.FRAME_H, rt.FRAME_W],
                "experiment": exp,
                "chunk_index": k,
                "fallback_attempt": order.index(k),
                "chunks_present": len(chunks),
                "crc32": f"{m.crc32:08x}",
                "sha256": sha,
                **st,
                "telemetry_led_pwm_val": tel.get("led_pwm_val"),
                "telemetry_mean_pixel_val": tel.get("mean_pixel_val"),
            }
        )
    if len(rows) != len(pins):
        raise SystemExit("FATAL: sample count differs from pinned stores")
    missing_pins = sorted(set(frame_pins) - set(pins))
    if missing_pins:
        raise SystemExit(f"FATAL: frames_pinned.tsv lists unknown stores {missing_pins}")
    with open(idx_dir / "samples.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(filt_dir / "frame_stats.tsv", "w") as f:
        cols = ["experiment", "chunk_index", "fallback_attempt", "mean", "std", "min", "max", "distinct", "mode",
                "mode_fraction", "telemetry_led_pwm_val", "telemetry_mean_pixel_val", "sha256"]
        f.write("\t".join(cols) + "\n")
        for r in rows:
            f.write("\t".join(str(r[c]) for c in cols) + "\n")
    means = [r["mean"] for r in rows]
    med = statistics.median(means)
    mad = statistics.median(abs(x - med) for x in means) or 1.0
    flagged = [(r["experiment"], r["mean"]) for r in rows if abs(r["mean"] - med) > 5 * 1.4826 * mad]
    leds = [float(r["telemetry_led_pwm_val"]) for r in rows if r["telemetry_led_pwm_val"] not in (None, "")]
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"samples={len(rows)} total_bytes={total} fallbacks={sum(1 for r in rows if r['fallback_attempt'])}")
    print(f"frame mean DN: min={min(means):.2f} median={med:.2f} max={max(means):.2f} MAD={mad:.2f}")
    if leds:
        print(f"telemetry led_pwm_val: n={len(leds)} min={min(leds)} median={statistics.median(leds)} max={max(leds)}")
    print(f"mean-DN outliers (>5 robust sigma): {flagged if flagged else 'none'}")


if __name__ == "__main__":
    main()
