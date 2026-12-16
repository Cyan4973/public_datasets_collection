#!/usr/bin/env python3
"""Build per-function-day invocation-count samples from the Azure Functions
Trace 2019 tar.xz.

Parser: tarfile streaming mode 'r|xz' over the pinned archive (members are
visited in archive order; only the selected invocations_per_function_md.anon.dNN.csv
members are read, everything else is skipped by the stream). Each selected
member is split into lines; the header must be exactly
HashOwner,HashApp,HashFunction,Trigger,1,...,1440 and every data row must have
1,444 fields, 64-hex hashes, a known trigger group and 1,440 unsigned decimal
integer counts (anything else is fatal).

One sample per data row (function-day), in file order, written as 1,440 raw
little-endian uint16 values. Rows are never clamped or concatenated:
  * a row with any minute count > 65,535 is skipped and listed;
  * a row whose most common minute value covers >= 99% of the 1,440 minutes
    (integer test mode_count * 100 >= 99 * 1440; mostly all-zero rows of
    rarely invoked functions and every-minute timers) is skipped and listed
    in filtered/<id>/skipped_modal_rows.tsv;
  * a row whose 2,880-byte uint16 payload is byte-identical to a payload
    already kept anywhere in the d01..dNN block (processed in (day, source_row)
    file order) is skipped and listed in filtered/<id>/skipped_duplicate_rows.tsv
    with the name of the kept first occurrence. Only first occurrences are kept.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tarfile
from array import array
from collections import Counter
from pathlib import Path

SERIES_ID = "invocations_per_minute_u16"
MINUTES = 1440
HEADER = ["HashOwner", "HashApp", "HashFunction", "Trigger"] + [str(i) for i in range(1, MINUTES + 1)]
TRIGGERS = {"http", "timer", "event", "queue", "storage", "orchestration", "others"}
HEX64 = re.compile(r"^[0-9a-f]{64}$")
U16_MAX = 65535
MEMBER_RE = re.compile(r"^invocations_per_function_md\.anon\.d(\d\d)\.csv$")


def member_day(name: str):
    m = MEMBER_RE.match(name)
    return int(m.group(1)) if m else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--source", required=True)
    ap.add_argument("--first-day", type=int, required=True)
    ap.add_argument("--last-day", type=int, required=True)
    ap.add_argument("--max-mode-share-percent", type=int, required=True)
    ap.add_argument("--expect-invocation-files", type=int, required=True)
    args = ap.parse_args()
    if sys.byteorder != "little":
        raise SystemExit("this builder assumes a little-endian host for array.tobytes()")

    data_root = Path(args.data_root)
    samples_dir = data_root / "samples" / args.dataset_id / SERIES_ID
    index_path = data_root / "index" / args.dataset_id / "samples.jsonl"
    filtered_dir = data_root / "filtered" / args.dataset_id
    stats_path = filtered_dir / "ingest_stats.json"
    modal_path = filtered_dir / "skipped_modal_rows.tsv"
    dup_path = filtered_dir / "skipped_duplicate_rows.tsv"
    for path in (samples_dir, index_path.parent, filtered_dir):
        path.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.u16"):
        old.unlink()

    wanted = set(range(args.first_day, args.last_day + 1))
    seen_days: set[int] = set()
    members: list[dict] = []
    per_day: dict[str, dict] = {}
    skipped_over_u16: list[dict] = []
    modal_rows: list[str] = []
    modal_value_hist: Counter = Counter()
    index_rows: list[dict] = []
    kept_hist: Counter = Counter()
    all_zero_values = 0
    all_values = 0
    # payload -> [first_sample_name, trigger of first occurrence, copies (first + skipped)]
    block_vectors: dict[bytes, list] = {}
    dup_rows: list[str] = []
    kept_triggers: Counter = Counter()

    with tarfile.open(args.source, mode="r|xz") as tf:
        for member in tf:
            members.append({"name": member.name, "size": member.size, "type": member.type.decode("ascii", "replace")})
            day = member_day(member.name)
            if day is None or day not in wanted:
                continue
            if not member.isfile():
                raise SystemExit(f"{member.name}: not a regular file")
            if day in seen_days:
                raise SystemExit(f"{member.name}: duplicate member")
            seen_days.add(day)
            data = tf.extractfile(member).read()
            if len(data) != member.size or not data.endswith(b"\n"):
                raise SystemExit(f"{member.name}: truncated or unterminated member")
            lines = data.decode("ascii").split("\n")
            del data
            if lines[-1] != "":
                raise SystemExit(f"{member.name}: missing final newline")
            lines.pop()
            if lines[0].split(",") != HEADER:
                raise SystemExit(f"{member.name}: unexpected header {lines[0][:200]!r}")
            tag = f"d{day:02d}"
            stats = {"rows": 0, "kept": 0, "skipped_over_u16": 0, "skipped_modal": 0,
                     "skipped_exact_duplicate": 0, "skipped_exact_duplicate_of_same_day": 0,
                     "duplicate_keys": 0,
                     "zero_values_all_rows": 0, "zero_values_kept": 0}
            keys: set[tuple] = set()
            for row_no, line in enumerate(lines[1:], start=1):
                fields = line.split(",")
                if len(fields) != MINUTES + 4:
                    raise SystemExit(f"{tag} row {row_no}: {len(fields)} fields")
                owner, app, func, trig = fields[:4]
                if not (HEX64.match(owner) and HEX64.match(app) and HEX64.match(func)):
                    raise SystemExit(f"{tag} row {row_no}: malformed hash")
                if trig not in TRIGGERS:
                    raise SystemExit(f"{tag} row {row_no}: unknown trigger {trig!r}")
                tokens = fields[4:]
                for tok in tokens:
                    if not tok.isdigit() or not tok.isascii():
                        raise SystemExit(f"{tag} row {row_no}: non-integer count {tok!r}")
                values = [int(tok) for tok in tokens]
                stats["rows"] += 1
                key = (owner, app, func, trig)
                if key in keys:
                    stats["duplicate_keys"] += 1
                keys.add(key)
                tally = Counter(values)
                zeros = tally.get(0, 0)
                stats["zero_values_all_rows"] += zeros
                all_zero_values += zeros
                all_values += MINUTES
                vmax = max(values)
                if vmax > U16_MAX:
                    stats["skipped_over_u16"] += 1
                    skipped_over_u16.append({"day": tag, "source_row": row_no, "trigger": trig,
                                             "hash_function": func[:16], "max": vmax,
                                             "values_over_u16": sum(1 for v in values if v > U16_MAX)})
                    continue
                # most common value; ties broken by the smallest value
                mode_count = max(tally.values())
                mode_value = min(v for v, c in tally.items() if c == mode_count)
                if mode_count * 100 >= args.max_mode_share_percent * MINUTES:
                    stats["skipped_modal"] += 1
                    modal_value_hist[mode_value] += 1
                    modal_rows.append(f"{tag}\t{row_no}\t{trig}\t{func[:16]}\t{mode_value}\t{mode_count}")
                    continue
                payload = array("H", values).tobytes()
                first = block_vectors.get(payload)
                if first is not None:
                    first[2] += 1
                    stats["skipped_exact_duplicate"] += 1
                    if first[0].startswith(tag + "_"):
                        stats["skipped_exact_duplicate_of_same_day"] += 1
                    dup_rows.append(f"{tag}\t{row_no}\t{trig}\t{func[:16]}\t{first[0]}")
                    continue
                name = f"{tag}_r{row_no:06d}.u16"
                block_vectors[payload] = [name, trig, 1]
                (samples_dir / name).write_bytes(payload)
                kept_hist.update(tally)
                kept_triggers[trig] += 1
                stats["kept"] += 1
                stats["zero_values_kept"] += zeros
                index_rows.append({
                    "dataset_id": args.dataset_id,
                    "series_id": SERIES_ID,
                    "sample_path": f"samples/{args.dataset_id}/{SERIES_ID}/{name}",
                    "numeric_kind": "uint",
                    "bit_width": 16,
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": len(payload),
                    "value_count": MINUTES,
                    "day": tag,
                    "source_row": row_no,
                    "trigger": trig,
                    "hash_owner": owner[:16],
                    "hash_app": app[:16],
                    "hash_function": func[:16],
                    "min": min(values),
                    "max": vmax,
                    "sum": sum(values),
                    "zero_count": zeros,
                    "distinct": len(tally),
                    "mode_value": mode_value,
                    "mode_count": mode_count,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                })
            del lines
            per_day[tag] = stats
            print(f"{tag}: rows={stats['rows']} kept={stats['kept']} over_u16={stats['skipped_over_u16']} "
                  f"modal={stats['skipped_modal']} dup={stats['skipped_exact_duplicate']} "
                  f"dup_same_day={stats['skipped_exact_duplicate_of_same_day']}",
                  flush=True)

    invocation_members = [m for m in members if member_day(m["name"]) is not None]
    if len(invocation_members) != args.expect_invocation_files:
        raise SystemExit(f"expected {args.expect_invocation_files} invocation files, found {len(invocation_members)}")
    if seen_days != wanted:
        raise SystemExit(f"missing selected days: {sorted(wanted - seen_days)}")

    with index_path.open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    with modal_path.open("w", encoding="utf-8") as handle:
        handle.write("day\tsource_row\ttrigger\thash_function_prefix\tmode_value\tmode_count\n")
        for line in modal_rows:
            handle.write(line + "\n")
    with dup_path.open("w", encoding="utf-8") as handle:
        handle.write("day\tsource_row\ttrigger\thash_function_prefix\tfirst_sample_name\n")
        for line in dup_rows:
            handle.write(line + "\n")

    kept_values = sum(kept_hist.values())
    total_rows = sum(s["rows"] for s in per_day.values())
    kept_rows = len(index_rows)
    top = sorted(kept_hist.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
    repeated = sorted(block_vectors.values(), key=lambda r: (-r[2], r[0]))[:10]
    stats_out = {
        "dataset_id": args.dataset_id,
        "source": Path(args.source).name,
        "days": sorted(per_day),
        "archive_members": members,
        "per_day": per_day,
        "rows_total": total_rows,
        "rows_kept": kept_rows,
        "rows_skipped_over_u16": len(skipped_over_u16),
        "rows_skipped_modal": len(modal_rows),
        "skipped_over_u16": skipped_over_u16,
        "skipped_modal_list": str(modal_path.relative_to(data_root)),
        "skipped_modal_mode_value_hist": {str(k): v for k, v in sorted(modal_value_hist.items())},
        "zero_fraction_all_parsed_rows": round(all_zero_values / all_values, 6) if all_values else None,
        "zero_fraction_kept": round(kept_hist.get(0, 0) / kept_values, 6) if kept_values else None,
        "kept_value_top10_share": [[v, round(c / kept_values, 6)] for v, c in top],
        "kept_values_over_255": sum(c for v, c in kept_hist.items() if v > 255),
        "kept_values_over_4095": sum(c for v, c in kept_hist.items() if v > 4095),
        "kept_max": max(kept_hist) if kept_hist else None,
        "kept_distinct_values": len(kept_hist),
        "rows_skipped_exact_duplicate": len(dup_rows),
        "rows_skipped_exact_duplicate_of_same_day": sum(s["skipped_exact_duplicate_of_same_day"] for s in per_day.values()),
        "skipped_duplicate_list": str(dup_path.relative_to(data_root)),
        "most_repeated_vectors": [{"first_sample_name": r[0], "copies": r[2], "trigger": r[1]} for r in repeated],
        "most_repeated_vectors_note": "copies = rows in the block with this exact vector (kept first occurrence + skipped duplicates)",
        "kept_distinct_vectors": len(block_vectors),
        "kept_trigger_counts": dict(sorted(kept_triggers.items())),
        "sample_count": kept_rows,
        "total_size_bytes": kept_rows * MINUTES * 2,
    }
    stats_path.write_text(json.dumps(stats_out, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats_out.items()
                      if k not in ("archive_members", "skipped_over_u16", "per_day")}, sort_keys=True))
    print(f"samples={kept_rows} bytes={kept_rows * MINUTES * 2}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
