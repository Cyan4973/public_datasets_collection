#!/usr/bin/env python3
"""Build IDEAL whole-house mains power samples from the fetched ZIP member ranges.

Local files only. Each pinned member range (local header + raw DEFLATE data)
is stream-inflated to the .csv.gz it stores, which is stream-gunzipped to
'YYYY-MM-DD hh:mm:ss,<int>' text. No decompressed CSV or .csv.gz is written to
disk. Per home:

  ideal_mains_combined_power_w_u16/home<H>.bin   uint16 LE watts, file order
  ideal_mains_segment_start_unix_s_u32/home<H>.bin   uint32 LE (auxiliary)
  ideal_mains_segment_length_u32/home<H>.bin         uint32 LE (auxiliary)

A segment is a maximal run of consecutive readings whose timestamps step by
exactly +1 s; any other step (gap, duplicate, backwards) starts a new segment.
The two auxiliary arrays reconstruct every reading's timestamp exactly.
"""
from __future__ import annotations

import argparse
import array
import calendar
import csv
import datetime
import hashlib
import json
import re
import sys
import zlib
from pathlib import Path

DATASET_ID = "edinburgh_ideal_household_mains_apparent_power_1hz_u16"
PRIMARY = "ideal_mains_combined_power_w_u16"
AUX_START = "ideal_mains_segment_start_unix_s_u32"
AUX_LEN = "ideal_mains_segment_length_u32"
CHUNK = 1 << 20
LINE_RE = re.compile(rb"^(\d{4}-\d\d-\d\d) (\d\d):(\d\d):(\d\d),(\d+)$", re.M)
# IDEALdata.md known issue: "All sensor data in the hour between 08:50 and
# 09:50 on 17th April 2018 should be considered unreliable" (server error,
# too many data points). Kept as published; counted for the README.
ISSUE_START = calendar.timegm((2018, 4, 17, 8, 50, 0))
ISSUE_END = calendar.timegm((2018, 4, 17, 9, 50, 0))


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def text_chunks(range_file: Path, data_start: int):
    """Yield decompressed CSV text chunks from a ZIP member range."""
    with range_file.open("rb") as fh:
        fh.seek(data_start)
        inflater = zlib.decompressobj(-15)
        gunzip = zlib.decompressobj(31)
        while True:
            raw = fh.read(CHUNK)
            if not raw:
                break
            gz = inflater.decompress(raw)
            if inflater.unused_data:
                fail(f"{range_file.name}: DEFLATE stream ends before range end")
            while gz:
                txt = gunzip.decompress(gz)
                if txt:
                    yield txt
                if gunzip.eof:
                    gz = gunzip.unused_data
                    if gz:
                        gunzip = zlib.decompressobj(31)
                else:
                    gz = b""
        if not inflater.eof or not gunzip.eof:
            fail(f"{range_file.name}: truncated compressed stream")


class DayCache(dict):
    def __missing__(self, key: bytes) -> int:
        d = datetime.date.fromisoformat(key.decode("ascii"))
        value = calendar.timegm((d.year, d.month, d.day, 0, 0, 0))
        self[key] = value
        return value


def build_home(row: dict, range_file: Path, out_paths: dict[str, Path]) -> dict:
    data_start = int(row["data_offset"]) - int(row["lho"])
    days = DayCache()
    stats = {
        "home": int(row["home"]), "member": row["member"], "readings": 0, "min": None, "max": None,
        "above_255": 0, "zeros": 0, "segments": 0, "duplicate_steps": 0, "backward_steps": 0,
        "gap_steps": 0, "max_gap_s": 0, "first_unix": None, "last_unix": None, "issue_window_readings": 0,
    }
    distinct: set[int] = set()
    seg_start = array.array("I")
    seg_len = array.array("I")
    prev_t = None
    run = 0
    carry = b""
    sha = hashlib.sha256()
    tmp_primary = out_paths[PRIMARY].with_suffix(".part")
    with tmp_primary.open("wb") as out:
        for txt in text_chunks(range_file, data_start):
            buf = carry + txt
            cut = buf.rfind(b"\n")
            if cut < 0:
                carry = buf
                continue
            block, carry = buf[:cut], buf[cut + 1 :]
            matches = LINE_RE.findall(block)
            if len(matches) != block.count(b"\n") + 1:
                bad = next(line for line in block.split(b"\n") if not LINE_RE.fullmatch(line))
                fail(f"home {row['home']}: malformed line {bad[:80]!r}")
            values = array.array("H")
            try:
                values.extend(int(m[4]) for m in matches)
            except OverflowError:
                fail(f"home {row['home']}: value above 65535")
            hours = max(int(m[1]) for m in matches)
            minutes = max(int(m[2]) for m in matches)
            seconds = max(int(m[3]) for m in matches)
            if hours > 23 or minutes > 59 or seconds > 59:
                fail(f"home {row['home']}: out-of-range time field")
            times = [days[m[0]] + int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) for m in matches]
            for t in times:
                if prev_t is not None and t == prev_t + 1:
                    run += 1
                else:
                    if prev_t is not None:
                        seg_len.append(run)
                        step = t - prev_t
                        if step == 0:
                            stats["duplicate_steps"] += 1
                        elif step < 0:
                            stats["backward_steps"] += 1
                        else:
                            stats["gap_steps"] += 1
                            if step > stats["max_gap_s"]:
                                stats["max_gap_s"] = step
                    seg_start.append(t)
                    run = 1
                prev_t = t
            if stats["first_unix"] is None:
                stats["first_unix"] = times[0]
            stats["issue_window_readings"] += sum(1 for t in times if ISSUE_START <= t < ISSUE_END)
            lo, hi = min(values), max(values)
            stats["min"] = lo if stats["min"] is None else min(stats["min"], lo)
            stats["max"] = hi if stats["max"] is None else max(stats["max"], hi)
            stats["above_255"] += sum(1 for v in values if v > 255)
            stats["zeros"] += values.count(0)
            distinct.update(values)
            stats["readings"] += len(values)
            if sys.byteorder != "little":
                values.byteswap()
            raw = values.tobytes()
            sha.update(raw)
            out.write(raw)
    if carry:
        fail(f"home {row['home']}: text does not end with a newline")
    if prev_t is None:
        fail(f"home {row['home']}: no readings")
    seg_len.append(run)
    if sum(seg_len) != stats["readings"] or len(seg_len) != len(seg_start):
        fail(f"home {row['home']}: segment bookkeeping mismatch")
    stats["last_unix"] = prev_t
    stats["segments"] = len(seg_start)
    stats["distinct_values"] = len(distinct)
    if stats["min"] == stats["max"]:
        fail(f"home {row['home']}: constant series")
    tmp_primary.replace(out_paths[PRIMARY])
    for sid, arr in ((AUX_START, seg_start), (AUX_LEN, seg_len)):
        if sys.byteorder != "little":
            arr.byteswap()
        out_paths[sid].write_bytes(arr.tobytes())
    stats["sha256"] = sha.hexdigest()
    return stats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--pinned", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    member_dir = root / "downloads" / DATASET_ID / "members"
    rows = list(csv.DictReader(open(args.pinned, encoding="utf-8", newline=""), delimiter="\t"))
    for sid in (PRIMARY, AUX_START, AUX_LEN):
        d = root / "samples" / DATASET_ID / sid
        d.mkdir(parents=True, exist_ok=True)
        for stale in d.glob("*"):
            stale.unlink()
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    all_stats = []
    for row in rows:
        home = int(row["home"])
        range_file = member_dir / f"home{home}.zipmember"
        if not range_file.is_file() or range_file.stat().st_size != int(row["range_bytes"]):
            fail(f"missing or wrong-size {range_file}; run download.sh")
        out_paths = {sid: root / "samples" / DATASET_ID / sid / f"home{home}.bin" for sid in (PRIMARY, AUX_START, AUX_LEN)}
        st = build_home(row, range_file, out_paths)
        all_stats.append(st)
        print(
            f"home{home}: readings={st['readings']} min={st['min']} max={st['max']} above255={st['above_255'] / st['readings']:.4f} "
            f"zeros={st['zeros'] / st['readings']:.4f} distinct={st['distinct_values']} segments={st['segments']} dup={st['duplicate_steps']} "
            f"back={st['backward_steps']} gaps={st['gap_steps']} max_gap_s={st['max_gap_s']} "
            f"span={datetime.datetime.fromtimestamp(st['first_unix'], datetime.UTC):%Y-%m-%d}..{datetime.datetime.fromtimestamp(st['last_unix'], datetime.UTC):%Y-%m-%d}",
            flush=True,
        )
        common = {"home": home, "source_member": row["member"]}
        p = out_paths[PRIMARY]
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": PRIMARY, "sample_path": str(p.relative_to(root)),
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": p.stat().st_size, "value_count": st["readings"], "min": st["min"], "max": st["max"],
            "sha256": st["sha256"], "first_unix": st["first_unix"], "last_unix": st["last_unix"], **common,
        })
        for sid in (AUX_START, AUX_LEN):
            p = out_paths[sid]
            raw = p.read_bytes()
            vals = array.array("I", raw)
            if sys.byteorder != "little":
                vals.byteswap()
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": str(p.relative_to(root)),
                "numeric_kind": "uint", "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(raw), "value_count": len(vals), "min": min(vals), "max": max(vals),
                "sha256": hashlib.sha256(raw).hexdigest(), **common,
            })
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(s["readings"] for s in all_stats)
    summary = {
        "homes": len(all_stats),
        "readings": total,
        "primary_bytes": 2 * total,
        "above_255_fraction": sum(s["above_255"] for s in all_stats) / total,
        "zero_fraction": sum(s["zeros"] for s in all_stats) / total,
        "max_value": max(s["max"] for s in all_stats),
        "duplicate_steps": sum(s["duplicate_steps"] for s in all_stats),
        "backward_steps": sum(s["backward_steps"] for s in all_stats),
        "gap_steps": sum(s["gap_steps"] for s in all_stats),
        "segments": sum(s["segments"] for s in all_stats),
        "issue_window_readings": sum(s["issue_window_readings"] for s in all_stats),
        "per_home": all_stats,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_home"}))


if __name__ == "__main__":
    main()
