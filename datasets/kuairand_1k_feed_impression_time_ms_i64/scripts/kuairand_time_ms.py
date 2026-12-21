#!/usr/bin/env python3
"""KuaiRand-1K standard-feed request timestamps (time_ms) as little-endian int64.

build:  stream each standard log CSV with the csv module, group the contiguous
        user_id blocks, and write one '<q' sample per (log window, user).
verify: independently re-derive every sample with a plain line splitter (no csv
        module), compare bytes/hashes with the written samples and the index,
        and enforce floors and non-degeneracy.
Pure standard library; never loads a whole CSV into memory.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "kuairand_1k_feed_impression_time_ms_i64"
SERIES_ID = "kuairand_1k_feed_request_time_ms_i64"
HEADER = [
    "user_id", "video_id", "date", "hourmin", "time_ms", "is_click", "is_like",
    "is_follow", "is_comment", "is_forward", "is_hate", "long_view", "play_time_ms",
    "duration_ms", "profile_stay_time", "comment_stay_time", "is_profile_enter",
    "is_rand", "tab",
]
COL_USER = HEADER.index("user_id")
COL_DATE = HEADER.index("date")
COL_TIME = HEADER.index("time_ms")
COL_RAND = HEADER.index("is_rand")
DAY_MS = 86_400_000
# 2022-04-07 00:00 .. 2022-05-10 00:00 UTC+8: the published 2022-04-08..2022-05-08
# span with a 1-day margin. A few thousand rows per file carry a request stamp up to
# ~2 h before their window opens while their date/hourmin columns already read the
# next day (date=YYYYMMDD of the window start, hourmin=0); they are counted in
# ingest_stats.json (rows_outside_utc8_window) and kept.
GLOBAL_MIN_MS = 1_649_260_800_000
GLOBAL_MAX_MS = 1_652_112_000_000
# Official README table, KuaiRand-1K: "15 policies" 11,713,045 interactions (the two
# standard logs) and "Random policy" 43,028 interactions (the random log).
OFFICIAL_STANDARD_INTERACTIONS = 11_713_045
OFFICIAL_RANDOM_INTERACTIONS = 43_028
N_USERS = 1000
WINDOWS = [
    # (window tag, file, first date, last date, window start ms UTC+8, window end ms UTC+8)
    ("w0408_0421", "log_standard_4_08_to_4_21_1k.csv", 20220408, 20220421,
     1_649_347_200_000, 1_650_556_800_000),
    ("w0422_0508", "log_standard_4_22_to_5_08_1k.csv", 20220422, 20220508,
     1_650_556_800_000, 1_652_025_600_000),
]
RANDOM_LOG = "log_random_4_22_to_5_08_1k.csv"
MIN_MEDIAN_VALUES = 1000
MIN_TOTAL_VALUES = 10_000


def le_bytes(values: array) -> bytes:
    if sys.byteorder != "little":
        values = array("q", values)
        values.byteswap()
    return values.tobytes()


def parse_int(token: str, where: str) -> int:
    if not token or not (token.isdigit() or (token[0] == "-" and token[1:].isdigit())):
        raise SystemExit(f"FATAL: non-integer token {token!r} at {where}")
    return int(token)


def local_date_utc8(ms: int) -> int:
    import datetime as dt
    t = dt.datetime.fromtimestamp(ms / 1000, tz=dt.timezone(dt.timedelta(hours=8)))
    return t.year * 10000 + t.month * 100 + t.day


def build(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    samples_dir.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows_out: list[dict] = []
    file_stats: dict[str, dict] = {}
    standard_rows = 0

    for tag, name, d0, d1, w0, w1 in WINDOWS:
        path = downloads / name
        seen_users: set[int] = set()
        n_rows = 0
        rand_rows = 0
        date_mismatch_utc8 = 0
        out_of_window_utc8 = 0
        tmin, tmax = None, None
        block_user = None
        block = array("q")

        def flush() -> None:
            if block_user is None:
                return
            fname = f"{tag}_user{block_user:04d}.bin"
            payload = le_bytes(block)
            (samples_dir / fname).write_bytes(payload)
            runs = 1 + sum(1 for i in range(1, len(block)) if block[i] != block[i - 1])
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{fname}",
                "numeric_kind": "int",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(block),
                "source_file": name,
                "log_window": tag,
                "user_id": block_user,
                "min": min(block),
                "max": max(block),
                "distinct_stamps": runs,
                "sha256": hashlib.sha256(payload).hexdigest(),
            })

        with path.open("r", encoding="ascii", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader)
            if header != HEADER:
                raise SystemExit(f"FATAL: {name}: header {header!r} != documented 19 columns")
            for lineno, rec in enumerate(reader, 2):
                if len(rec) != 19:
                    raise SystemExit(f"FATAL: {name}:{lineno}: {len(rec)} fields")
                where = f"{name}:{lineno}"
                user = parse_int(rec[COL_USER], where)
                date = parse_int(rec[COL_DATE], where)
                t = parse_int(rec[COL_TIME], where)
                if not 0 <= user < N_USERS:
                    raise SystemExit(f"FATAL: {where}: user_id {user} outside 0..999")
                if not d0 <= date <= d1:
                    raise SystemExit(f"FATAL: {where}: date {date} outside {d0}..{d1}")
                if not GLOBAL_MIN_MS <= t < GLOBAL_MAX_MS:
                    raise SystemExit(f"FATAL: {where}: time_ms {t} outside 2022-04-07..2022-05-09 (UTC+8)")
                if not (w0 - DAY_MS) <= t < (w1 + DAY_MS):
                    raise SystemExit(f"FATAL: {where}: time_ms {t} outside file window {tag} +/- 1 day")
                if not w0 <= t < w1:
                    out_of_window_utc8 += 1
                if rec[COL_RAND] != "0":
                    rand_rows += 1
                if n_rows % 997 == 0 and local_date_utc8(t) != date:
                    date_mismatch_utc8 += 1
                if user != block_user:
                    flush()
                    if user in seen_users:
                        raise SystemExit(f"FATAL: {where}: user_id {user} appears in a second block")
                    seen_users.add(user)
                    block_user = user
                    block = array("q")
                elif t < block[-1]:
                    raise SystemExit(f"FATAL: {where}: time_ms decreases within user {user} block ({block[-1]} -> {t})")
                block.append(t)
                n_rows += 1
                tmin = t if tmin is None or t < tmin else tmin
                tmax = t if tmax is None or t > tmax else tmax
        flush()
        standard_rows += n_rows
        file_stats[name] = {
            "rows": n_rows,
            "users": len(seen_users),
            "min_time_ms": tmin,
            "max_time_ms": tmax,
            "rows_with_is_rand_nonzero": rand_rows,
            "rows_outside_utc8_window": out_of_window_utc8,
            "sampled_date_vs_utc8_mismatches_every_997th_row": date_mismatch_utc8,
        }
        print(f"parsed {name}: rows={n_rows} users={len(seen_users)} min={tmin} max={tmax} "
              f"is_rand!=0:{rand_rows} outside_utc8_window:{out_of_window_utc8}", flush=True)

    # Random-exposure log: counted only, for the official-total consistency check.
    random_rows = 0
    with (downloads / RANDOM_LOG).open("r", encoding="ascii", newline="") as fh:
        reader = csv.reader(fh)
        if next(reader) != HEADER:
            raise SystemExit(f"FATAL: {RANDOM_LOG}: unexpected header")
        for rec in reader:
            if len(rec) != 19:
                raise SystemExit(f"FATAL: {RANDOM_LOG}: malformed row")
            random_rows += 1
    print(f"standard_rows={standard_rows} (official {OFFICIAL_STANDARD_INTERACTIONS}) "
          f"random_rows={random_rows} (official {OFFICIAL_RANDOM_INTERACTIONS})")
    if standard_rows != OFFICIAL_STANDARD_INTERACTIONS:
        raise SystemExit("FATAL: standard-log row count does not equal the official KuaiRand-1K 15-policy total")
    if random_rows != OFFICIAL_RANDOM_INTERACTIONS:
        raise SystemExit("FATAL: random-log row count does not equal the official KuaiRand-1K random-policy total")

    rows_out.sort(key=lambda r: r["sample_path"])
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")

    counts = [r["value_count"] for r in rows_out]
    per_user: dict[int, int] = {}
    for r in rows_out:
        per_user[r["user_id"]] = per_user.get(r["user_id"], 0) + r["value_count"]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "files": file_stats,
        "random_log_rows_counted_not_emitted": random_rows,
        "standard_rows": standard_rows,
        "official_standard_interactions": OFFICIAL_STANDARD_INTERACTIONS,
        "official_random_interactions": OFFICIAL_RANDOM_INTERACTIONS,
        "sample_count": len(rows_out),
        "total_values": sum(counts),
        "total_bytes": 8 * sum(counts),
        "median_values": statistics.median(counts),
        "min_values": min(counts),
        "max_values": max(counts),
        "samples_below_1000_values": sum(1 for c in counts if c < 1000),
        "constant_samples": sum(1 for r in rows_out if r["min"] == r["max"]),
        "alt_user_across_windows": {
            "users": len(per_user),
            "median_values": statistics.median(per_user.values()),
            "users_below_1000_values": sum(1 for c in per_user.values() if c < 1000),
        },
        "distinct_stamp_fraction": sum(r["distinct_stamps"] for r in rows_out) / sum(counts),
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, indent=2, sort_keys=True))
    if stats["median_values"] < MIN_MEDIAN_VALUES or stats["total_values"] < MIN_TOTAL_VALUES:
        raise SystemExit("FATAL: output below repository floor")


def verify(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = Path(args.manifest)
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("FATAL: duplicate sample_path in index")
    for r in index:
        if r["dataset_id"] != DATASET_ID or r["series_id"] != SERIES_ID:
            raise SystemExit(f"FATAL: bad ids in index row {r['sample_path']}")
        if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("int", 64, "little", 8):
            raise SystemExit(f"FATAL: bad type fields in index row {r['sample_path']}")

    # Independent re-derivation: plain line splitting, no csv module. Each user
    # block is compared against its sample file as soon as the block closes.
    checked: set[str] = set()
    counts: list[int] = []
    total_values = 0
    total_bytes = 0
    constant = 0
    stamp_probe: set[int] = set()

    def check_block(sp: str, values: list[int]) -> None:
        nonlocal total_values, total_bytes, constant
        row = by_path.get(sp)
        if row is None:
            raise SystemExit(f"FATAL: re-derived sample {sp} missing from index")
        data = (data_root / sp).read_bytes()
        want = struct.pack(f"<{len(values)}q", *values)
        if data != want:
            raise SystemExit(f"FATAL: {sp}: bytes differ from independent re-derivation")
        if hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise SystemExit(f"FATAL: {sp}: sha256 mismatch with index")
        if row["value_count"] != len(values) or row["sample_size_bytes"] != len(data):
            raise SystemExit(f"FATAL: {sp}: index counts mismatch")
        if row["min"] != min(values) or row["max"] != max(values):
            raise SystemExit(f"FATAL: {sp}: index min/max mismatch")
        if min(values) == max(values):
            constant += 1
        stamp_probe.update(values[:: max(1, len(values) // 50)])
        checked.add(sp)
        counts.append(len(values))
        total_values += len(values)
        total_bytes += len(data)

    standard_rows = 0
    for tag, name, d0, d1, w0, w1 in WINDOWS:
        with (downloads / name).open("rb") as fh:
            head = fh.readline().decode("ascii").rstrip("\r\n")
            if head.split(",") != HEADER:
                raise SystemExit(f"FATAL: {name}: header mismatch")
            current_user = None
            current: list[int] = []
            closed: set[int] = set()
            for raw in fh:
                parts = raw.rstrip(b"\r\n").split(b",")
                if len(parts) != 19:
                    raise SystemExit(f"FATAL: {name}: malformed line")
                user = int(parts[COL_USER])
                t = int(parts[COL_TIME])
                if not (GLOBAL_MIN_MS <= t < GLOBAL_MAX_MS and (w0 - DAY_MS) <= t < (w1 + DAY_MS)):
                    raise SystemExit(f"FATAL: {name}: time_ms {t} out of range")
                if user != current_user:
                    if current_user is not None:
                        check_block(f"samples/{DATASET_ID}/{SERIES_ID}/{tag}_user{current_user:04d}.bin", current)
                        closed.add(current_user)
                    if user in closed:
                        raise SystemExit(f"FATAL: {name}: user {user} split across blocks")
                    current_user = user
                    current = []
                elif t < current[-1]:
                    raise SystemExit(f"FATAL: {name}: non-monotone time_ms for user {user}")
                current.append(t)
                standard_rows += 1
            if current_user is not None:
                check_block(f"samples/{DATASET_ID}/{SERIES_ID}/{tag}_user{current_user:04d}.bin", current)
    with (downloads / RANDOM_LOG).open("rb") as fh:
        random_rows = sum(1 for _ in fh) - 1
    if standard_rows != OFFICIAL_STANDARD_INTERACTIONS or random_rows != OFFICIAL_RANDOM_INTERACTIONS:
        raise SystemExit(f"FATAL: row counts {standard_rows}/{random_rows} != official "
                         f"{OFFICIAL_STANDARD_INTERACTIONS}/{OFFICIAL_RANDOM_INTERACTIONS}")

    if checked != set(by_path):
        extra = sorted(set(by_path) - checked)[:5]
        raise SystemExit(f"FATAL: index rows without a re-derived source block: {extra}")
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in samples_dir.glob("*")}
    if on_disk != set(by_path):
        raise SystemExit("FATAL: stray or missing files in samples directory")

    n = len(counts)
    median = statistics.median(counts)
    distinct_global = len(stamp_probe)
    if median < MIN_MEDIAN_VALUES or total_values < MIN_TOTAL_VALUES:
        raise SystemExit(f"FATAL: below floor median={median} total={total_values}")
    if constant > 0.05 * n:
        raise SystemExit(f"FATAL: {constant}/{n} samples are constant")
    if distinct_global < 1000:
        raise SystemExit("FATAL: series looks degenerate (few distinct stamps)")

    # Manifest totals must match the realized output.
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        tomllib = None
    if tomllib is not None:
        meta = tomllib.loads(manifest.read_text(encoding="utf-8"))
        series = [s for s in meta["series"] if s["id"] == SERIES_ID]
        if len(series) != 1:
            raise SystemExit("FATAL: manifest series missing")
        if series[0]["sample_count"] != n or series[0]["total_size_bytes"] != total_bytes:
            raise SystemExit(
                f"FATAL: manifest sample_count/total_size_bytes {series[0]['sample_count']}/"
                f"{series[0]['total_size_bytes']} != realized {n}/{total_bytes}")
    print(f"verify_ok samples={n} values={total_values} bytes={total_bytes} median={median} "
          f"min={min(counts)} max={max(counts)} below_1000={sum(1 for c in counts if c < 1000)} "
          f"constant={constant} standard_rows={standard_rows} random_rows={random_rows}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["build", "verify"])
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", default="")
    args = ap.parse_args()
    if args.mode == "build":
        build(args)
    else:
        verify(args)


if __name__ == "__main__":
    main()
