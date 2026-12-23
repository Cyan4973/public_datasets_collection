#!/usr/bin/env python3
"""Chest-circumference encoder counts from PhysioNet respiratory-dataset 1.0.0.

Reads PQ_rawData/Subject{N}_raw.csv (MATLAB writetable output of the trial's
Arduino logger) and writes column 'Chest circumference' (raw rotary-encoder
counts, quadrature 4 x 1024 counts per spool revolution) as one raw
little-endian uint16 sample per subject, in file row order.

Row policy (pinned; verify_chest.py re-derives it independently):
  * trailing padding: the maximal trailing block of rows whose time is < 0
    and whose five sensor columns are all 0 (MATLAB preallocated zeros(),
    time = t - t(1)) is removed;
  * every remaining row is kept iff 1 <= chest <= 65535. Rows outside that
    range are dropped and counted: 'empty' if all five sensor columns are 0,
    else 'corrupt' (serial frames such as '-69,-1' with Abd = -1);
  * post-trial idle tail: the logger always records a fixed window
    (timeLength = 1200 s in Code/DataCollection_30MAR23.m) that outlasts the
    trial; afterwards both tapes freeze. In the kept chest series (file
    order) the first run of identical consecutive kept values that is at
    least 3,000 values long (30 s) is found; the series is truncated at the
    start of that run (the run and everything after it are dropped). No run,
    no truncation;
  * no other filtering, no gap filling, no resampling, no rescaling.
Keep rule per subject: >= 60,000 kept values (600 s, half the logger window), >= 20 distinct values, most
frequent value below 90% of the sample, dropped non-padding rows <= 1% of
the data rows before the truncation point. Subjects failing it are not
emitted (reason logged).

Subcommands: selftest | header-check | check-downloads | build
Pure standard library.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import os
import struct
import sys
import tempfile
from pathlib import Path

DATASET_ID = "physionet_peep_reo_cpap_rotary_tape_chest_circumference_counts_u16"
SERIES_ID = "chest_circumference_counts_u16"
HEADER = [
    "Time [s]",
    "Gauge Pressure",
    "Inspiratory differenrtial pressure",
    "Expiratory differenrtial pressure",
    "Chest circumference",
    "Abdominal circumference",
    "Chest crossectional depth [mm]",
    "Chest crossectional width [mm]",
]
CHEST_COL = 4
SENSOR_COLS = (1, 2, 3, 4, 5)
MIN_VALUES = 60_000
MIN_DISTINCT = 20
MAX_MODE_SHARE = 0.90
MAX_DROP_SHARE = 0.01
JUMP_LOG = 256
IDLE_RUN = 3000


def parse_int(text: str, where: str) -> int:
    t = text.strip()
    body = t[1:] if t[:1] in "+-" else t
    if not body.isdigit():
        raise ValueError(f"{where}: non-integer value {text!r}")
    return int(t)


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            rows.append({
                "subject": int(row["subject"]),
                "filename": row["filename"],
                "size_bytes": int(row["size_bytes"]),
                "sha256": row["sha256"],
            })
    return rows


def extract(text_stream) -> tuple[list[int], dict]:
    """Return (kept chest counts, stats) for one *_raw.csv text stream."""
    reader = csv.reader(text_stream)
    header = next(reader)
    if header != HEADER:
        raise ValueError(f"unexpected header {header!r}")
    times: list[float] = []
    sensors: list[tuple[int, ...]] = []
    for lineno, row in enumerate(reader, start=2):
        if len(row) != len(HEADER):
            raise ValueError(f"line {lineno}: {len(row)} columns")
        times.append(float(row[0]))
        sensors.append(tuple(parse_int(row[c], f"line {lineno} col {c}") for c in SENSOR_COLS))
    n_rows = len(times)
    k = n_rows
    while k > 0 and times[k - 1] < 0 and all(v == 0 for v in sensors[k - 1]):
        k -= 1
    padding = n_rows - k
    pad_times = sorted({times[i] for i in range(k, n_rows)})
    chest_idx = SENSOR_COLS.index(CHEST_COL)
    kept: list[int] = []
    kept_rows: list[int] = []
    for i in range(k):
        v = sensors[i][chest_idx]
        if 1 <= v <= 65535:
            kept.append(v)
            kept_rows.append(i)
    # Post-trial idle tail: first run of >= IDLE_RUN identical kept values.
    cut = len(kept)
    run_start = 0
    for j in range(1, len(kept) + 1):
        if j == len(kept) or kept[j] != kept[run_start]:
            if j - run_start >= IDLE_RUN:
                cut = run_start
                break
            run_start = j
    truncated = len(kept) - cut
    cut_row = kept_rows[cut] if truncated else k   # data-row index (0-based) of the cut
    idle_run_len = 0
    if truncated:
        while cut + idle_run_len < len(kept) and kept[cut + idle_run_len] == kept[cut]:
            idle_run_len += 1
    kept = kept[:cut]
    empty = corrupt = 0
    corrupt_examples = []
    for i in range(cut_row):
        v = sensors[i][chest_idx]
        if 1 <= v <= 65535:
            continue
        if all(s == 0 for s in sensors[i]):
            empty += 1
        else:
            corrupt += 1
            if len(corrupt_examples) < 8:
                corrupt_examples.append({"row": i + 2, "time": times[i], "sensors": list(sensors[i])})
    neg_time = sum(1 for i in range(k) if times[i] < 0)
    backwards = sum(1 for i in range(1, k) if times[i] < times[i - 1])
    jumps = [(j, kept[j + 1] - kept[j]) for j in range(len(kept) - 1) if abs(kept[j + 1] - kept[j]) >= JUMP_LOG]
    stats = {
        "rows": n_rows,
        "data_rows": k,
        "padding_rows": padding,
        "padding_times": pad_times[:4],
        "trial_end_row_index": cut_row,
        "trial_end_csv_line": cut_row + 2,
        "trial_end_time_s": times[cut_row] if truncated else None,
        "truncated_values": truncated,
        "truncated_rows": k - cut_row,
        "idle_run_values": idle_run_len,
        "idle_run_value": sensors[cut_row][chest_idx] if truncated else None,
        "empty_rows": empty,
        "corrupt_rows": corrupt,
        "corrupt_examples": corrupt_examples,
        "negative_time_rows_in_data": neg_time,
        "backward_time_steps": backwards,
        "duration_s": times[k - 1] if k else 0.0,
        "large_jumps": len(jumps),
        "large_jump_examples": jumps[:8],
    }
    return kept, stats


def keep_decision(values: list[int], stats: dict, min_values: int = MIN_VALUES) -> str:
    if len(values) < min_values:
        return f"too_few_values:{len(values)}"
    counts = collections.Counter(values)
    if len(counts) < MIN_DISTINCT:
        return f"too_few_distinct:{len(counts)}"
    mode_share = counts.most_common(1)[0][1] / len(values)
    if mode_share >= MAX_MODE_SHARE:
        return f"mode_share:{mode_share:.4f}"
    dropped = stats["empty_rows"] + stats["corrupt_rows"]
    base = stats["trial_end_row_index"]
    if base and dropped / base > MAX_DROP_SHARE:
        return f"drop_share:{dropped}/{base}"
    return ""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_header_check(args) -> int:
    with open(args.file, "r", encoding="utf-8", newline="") as fh:
        first = fh.readline().rstrip("\r\n")
        second = fh.readline().rstrip("\r\n")
    if first.split(",") != HEADER:
        print(f"{args.name}: unexpected header {first[:200]!r}", file=sys.stderr)
        return 1
    cells = second.split(",")
    if len(cells) != 8:
        print(f"{args.name}: first data row has {len(cells)} cells", file=sys.stderr)
        return 1
    try:
        v = parse_int(cells[CHEST_COL], "row 2")
    except ValueError as exc:
        print(f"{args.name}: {exc}", file=sys.stderr)
        return 1
    # Range is a build-time row policy, not a download check: Subjects 43 and 44
    # log chest = 0 (tape not reporting) and are dropped by the keep rule.
    if v == 0:
        print(f"{args.name}: note first chest count is 0 (tape not reporting at start)")
    return 0


def cmd_check_downloads(args) -> int:
    sources = read_sources(Path(args.sources))
    ddir = Path(args.download_dir)
    total = 0
    lines = ["filename\tsize_bytes\tsha256"]
    for s in sources:
        p = ddir / s["filename"]
        if not p.is_file():
            print(f"missing {p}", file=sys.stderr)
            return 1
        size = p.stat().st_size
        digest = sha256_file(p)
        if size != s["size_bytes"] or digest != s["sha256"]:
            print(f"mismatch {s['filename']} size={size} sha256={digest}", file=sys.stderr)
            return 1
        total += size
        lines.append(f"{s['filename']}\t{size}\t{digest}")
    stray = sorted(x.name for x in ddir.iterdir() if x.name not in {s["filename"] for s in sources})
    if stray:
        print(f"stray files in {ddir}: {stray[:10]}", file=sys.stderr)
        return 1
    if len(sources) != args.expected_files or total != args.expected_bytes:
        print(f"set mismatch files={len(sources)} bytes={total}", file=sys.stderr)
        return 1
    Path(args.ledger).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"ok downloads files={len(sources)} bytes={total}")
    return 0


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    sources = read_sources(Path(args.sources))
    ddir = Path(args.download_dir)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows = []
    ingest = {}
    for s in sources:
        p = ddir / s["filename"]
        if p.stat().st_size != s["size_bytes"]:
            raise SystemExit(f"{p}: size differs from sources.tsv; re-run download.sh")
        with p.open("r", encoding="utf-8", newline="") as fh:
            values, stats = extract(fh)
        reason = keep_decision(values, stats)
        stats["kept_values"] = len(values)
        stats["drop_reason"] = reason
        ingest[s["filename"]] = stats
        msg = (f"{s['filename']}: rows={stats['rows']} padding={stats['padding_rows']} "
               f"empty={stats['empty_rows']} corrupt={stats['corrupt_rows']} kept={len(values)} "
               f"cut_row={stats['trial_end_row_index']} cut_t={stats['trial_end_time_s']} "
               f"truncated={stats['truncated_values']} "
               f"back_steps={stats['backward_time_steps']} jumps>={JUMP_LOG}:{stats['large_jumps']}")
        if reason:
            print(msg + f" DROPPED {reason}")
            continue
        name = f"subject{s['subject']:02d}_chest_counts.bin"
        raw = struct.pack(f"<{len(values)}H", *values)
        (out_dir / name).write_bytes(raw)
        print(msg + f" min={min(values)} max={max(values)} -> {name}")
        if stats["corrupt_examples"]:
            print(f"  corrupt examples: {stats['corrupt_examples'][:3]}")
        if stats["large_jump_examples"]:
            print(f"  large jumps (kept index, delta): {stats['large_jump_examples'][:5]}")
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": len(values),
            "subject": s["subject"],
            "source_file": f"PQ_rawData/{s['filename']}",
            "source_sha256": s["sha256"],
            "min": min(values),
            "max": max(values),
            "padding_rows": stats["padding_rows"],
            "empty_rows": stats["empty_rows"],
            "corrupt_rows": stats["corrupt_rows"],
            "trial_end_row_index": stats["trial_end_row_index"],
            "trial_end_time_s": stats["trial_end_time_s"],
            "truncated_values": stats["truncated_values"],
        })
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    (filt_dir / "ingest_stats.json").write_text(json.dumps(ingest, indent=1, sort_keys=True), encoding="utf-8")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    values = sum(r["value_count"] for r in index_rows)
    print(f"summary samples={len(index_rows)} dropped_subjects={len(sources) - len(index_rows)} "
          f"values={values} bytes={total}")
    return 0


def cmd_selftest(_args) -> int:
    header = ",".join(HEADER)
    rows = ["0,7938,8208,8183,22126,19049,20,28"]
    t = 0.0
    v = 22126
    for i in range(1, 12000):
        t += 0.01
        v += (i % 7 == 0) - (i % 11 == 0) + (i % 97 == 0) * 3
        rows.append(f"{t:.3f},7935,8208,8183,{v},19050,0,0")
    rows.insert(500, "5.0,8168,8178,8183,-69,-1,0,0")       # corrupt frame
    rows.insert(900, "9.0,8168,8178,8183,-36931,-1,0,0")    # corrupt frame
    rows.append(f"{t + 0.01:.3f},0,0,0,0,0,0,0")             # empty frame, positive time
    rows += ["-1.487,0,0,0,0,0,0,0"] * 50                     # padding
    text = header + "\n" + "\n".join(rows) + "\n"
    values, stats = extract(io.StringIO(text, newline=""))
    expected = [parse_int(r.split(",")[4], "x") for r in rows if 1 <= parse_int(r.split(",")[4], "x") <= 65535]
    assert values == expected, "kept values differ"
    assert len(values) == 12000, len(values)
    assert stats["padding_rows"] == 50 and stats["empty_rows"] == 1 and stats["corrupt_rows"] == 2, stats
    assert stats["truncated_values"] == 0 and stats["trial_end_time_s"] is None, stats
    assert keep_decision(values, stats, 10_000) == "", keep_decision(values, stats, 10_000)
    assert keep_decision(values, stats) == "too_few_values:12000"   # real rule: >= 60,000
    # Idle tail: a 2,999-value constant block mid-file (with a corrupt frame
    # inside it; runs are counted over kept values, so it stays one 2,999 run),
    # then a 3,500-value constant block, then live values again, then padding.
    # Only the second block and everything after it are cut.
    trows = []
    t, v = 0.0, 20000
    for i in range(12000):
        t += 0.01
        if 5000 <= i < 7999:
            vv = 20500                                         # 2,999 identical
        else:
            v += (i % 5 == 0) - (i % 7 == 0)
            vv = v
        trows.append(f"{t:.3f},1,1,1,{vv},1,0,0")
    trows.insert(6000, f"{t:.3f},1,1,1,-5,-1,0,0")              # corrupt inside the short run
    cut_t = t + 0.01
    for i in range(3500):
        t += 0.01
        trows.append(f"{t:.3f},1,1,1,30000,1,0,0")
    trows.append(f"{t + 0.01:.3f},1,1,1,-7,-1,0,0")             # corrupt after cut: not counted
    for i in range(4000):
        t += 0.01
        trows.append(f"{t:.3f},1,1,1,{30001 + i % 3},1,0,0")
    trows += ["-1.4,0,0,0,0,0,0,0"] * 5
    tv, ts = extract(io.StringIO(header + "\n" + "\n".join(trows) + "\n", newline=""))
    assert len(tv) == 12000 and tv[5000:7999] == [20500] * 2999, len(tv)
    assert ts["truncated_values"] == 3500 + 4000, ts["truncated_values"]
    assert ts["trial_end_row_index"] == 12001 and abs(ts["trial_end_time_s"] - cut_t) < 1e-6, ts
    assert ts["corrupt_rows"] == 1 and ts["idle_run_values"] == 3500, ts
    assert keep_decision(tv, ts, 10_000) == ""
    # A 3,000-value run is cut, a 2,999 run is not.
    for n, cut in ((3000, True), (2999, False)):
        body = [f"{i * 0.01:.2f},1,1,1,{100 + i % 50},1,0,0" for i in range(100)]
        body += [f"{(100 + i) * 0.01:.2f},1,1,1,7,1,0,0" for i in range(n)]
        bv, bs = extract(io.StringIO(header + "\n" + "\n".join(body) + "\n", newline=""))
        assert (len(bv) == 100) == cut and (bs["truncated_values"] == n) == cut, (n, len(bv))
    raw = struct.pack(f"<{len(values)}H", *values)
    assert raw[:2] == bytes([22126 & 0xFF, 22126 >> 8])
    # A zero mid-file chest with nonzero other sensors is corrupt, not padding.
    v2, s2 = extract(io.StringIO(header + "\n0,1,1,1,100,1,0,0\n0.1,1,1,1,0,1,0,0\n0.2,1,1,1,101,1,0,0\n", newline=""))
    assert v2 == [100, 101] and s2["corrupt_rows"] == 1 and s2["padding_rows"] == 0
    # Bad header and non-integer counts are fatal.
    for bad in (header.replace("differenrtial", "differential") + "\n0,1,1,1,1,1,0,0\n",
                header + "\n0,1,1,1,1.5,1,0,0\n"):
        try:
            extract(io.StringIO(bad, newline=""))
        except ValueError:
            pass
        else:
            raise AssertionError("expected failure")
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.csv"
        p.write_text(text, encoding="utf-8")
        ns = argparse.Namespace(file=str(p), name="x.csv")
        assert cmd_header_check(ns) == 0
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    h = sub.add_parser("header-check")
    h.add_argument("--file", required=True)
    h.add_argument("--name", required=True)
    c = sub.add_parser("check-downloads")
    c.add_argument("--sources", required=True)
    c.add_argument("--download-dir", required=True)
    c.add_argument("--ledger", required=True)
    c.add_argument("--expected-files", type=int, required=True)
    c.add_argument("--expected-bytes", type=int, required=True)
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--download-dir", required=True)
    b.add_argument("--data-root", required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "header-check": cmd_header_check,
            "check-downloads": cmd_check_downloads, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
