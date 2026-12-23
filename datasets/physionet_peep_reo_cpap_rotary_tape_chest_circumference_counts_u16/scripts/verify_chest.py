#!/usr/bin/env python3
"""Independent verifier for the chest-circumference encoder-count samples.

Re-reads every pinned PQ_rawData/Subject{N}_raw.csv with a byte-level line
splitter (not the csv module used by the builder), re-applies the pinned row
and keep policy, and checks: sample bytes, index rows (fields, sizes, min/max
from the stored uint16), the set of emitted subjects, stray files, degenerate
series, and the manifest sample_count / total_size_bytes.
"""
from __future__ import annotations

import argparse
import array
import json
import sys
import tomllib
from pathlib import Path

DATASET_ID = "physionet_peep_reo_cpap_rotary_tape_chest_circumference_counts_u16"
SERIES_ID = "chest_circumference_counts_u16"
HEADER = (b"Time [s],Gauge Pressure,Inspiratory differenrtial pressure,"
          b"Expiratory differenrtial pressure,Chest circumference,Abdominal circumference,"
          b"Chest crossectional depth [mm],Chest crossectional width [mm]")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg: str) -> None:
    print(f"FAIL {msg}", file=sys.stderr)
    sys.exit(1)


def rederive(path: Path) -> tuple[list[int], int, int]:
    lines = path.read_bytes().replace(b"\r\n", b"\n").split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    if lines[0] != HEADER:
        fail(f"{path.name}: header differs")
    recs = []
    for no, line in enumerate(lines[1:], start=2):
        cells = line.split(b",")
        if len(cells) != 8:
            fail(f"{path.name}:{no}: {len(cells)} cells")
        try:
            sens = [int(c) for c in cells[1:6]]
        except ValueError:
            fail(f"{path.name}:{no}: non-integer sensor cell")
        recs.append((float(cells[0]), sens))
    end = len(recs)
    while end and recs[end - 1][0] < 0 and not any(recs[end - 1][1]):
        end -= 1
    # Walk data rows; track the current run of identical in-range chest counts
    # by its first row. Stop at the first run reaching 3,000 values.
    kept: list[int] = []
    run_val, run_row, run_n = None, -1, 0
    cut_row = end
    for i in range(end):
        c = recs[i][1][3]
        if not (0 < c < 65536):
            continue
        if c == run_val:
            run_n += 1
        else:
            run_val, run_row, run_n = c, i, 1
        kept.append(c)
        if run_n == 3000:
            cut_row = run_row
            break
    if cut_row < end:
        del kept[len(kept) - 3000:]
        truncated = sum(1 for i in range(cut_row, end) if 0 < recs[i][1][3] < 65536)
        cut_time = recs[cut_row][0]
    else:
        truncated, cut_time = 0, None
    dropped = cut_row - len(kept)
    return kept, cut_row, dropped, truncated, cut_time


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    ddir = Path(a.download_dir)
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"

    src_lines = Path(a.sources).read_text(encoding="utf-8").splitlines()
    if src_lines[0].split("\t") != ["subject", "filename", "size_bytes", "sha256"]:
        fail("sources.tsv header")
    sources = [ln.split("\t") for ln in src_lines[1:]]
    if [int(s[0]) for s in sources] != list(range(1, 81)):
        fail("sources.tsv must list subjects 1..80")

    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    by_path = {}
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index row {r['sample_path']}")
        by_path[r["sample_path"]] = r

    expected_paths = set()
    total_bytes = total_values = total_trunc = 0
    cut_times: list = []
    for subj, fname, size, _sha in sources:
        p = ddir / fname
        if not p.is_file() or p.stat().st_size != int(size):
            fail(f"{fname}: missing or wrong size")
        kept, cut_row, dropped, truncated, cut_time = rederive(p)
        distinct = len(set(kept))
        counts: dict[int, int] = {}
        for v in kept:
            counts[v] = counts.get(v, 0) + 1
        mode_share = max(counts.values()) / len(kept) if kept else 1.0
        keep = (len(kept) >= 60_000 and distinct >= 20 and mode_share < 0.90
                and (cut_row == 0 or dropped / cut_row <= 0.01))
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/subject{int(subj):02d}_chest_counts.bin"
        if not keep:
            if rel in by_path or (root / rel).exists():
                fail(f"{fname}: fails keep rule but was emitted")
            print(f"dropped {fname}: values={len(kept)} distinct={distinct} mode_share={mode_share:.3f} "
                  f"dropped_rows={dropped}/{cut_row} cut_t={cut_time} truncated={truncated}")
            continue
        expected_paths.add(rel)
        r = by_path.get(rel)
        if r is None:
            fail(f"{fname}: passes keep rule but has no index row")
        want = array.array("H", kept)
        if sys.byteorder != "little":
            want.byteswap()
        got = (root / rel).read_bytes()
        if got != want.tobytes():
            fail(f"{rel}: bytes differ from re-derived chest counts")
        stored = array.array("H")
        stored.frombytes(got)
        if sys.byteorder != "little":
            stored.byteswap()
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(got),
            "value_count": len(kept), "min": min(stored), "max": max(stored), "subject": int(subj),
            "trial_end_row_index": cut_row, "trial_end_time_s": cut_time, "truncated_values": truncated,
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{rel}: index {k}={r.get(k)!r} expected {v!r}")
        if min(stored) == max(stored) or distinct < 20:
            fail(f"{rel}: degenerate")
        total_bytes += len(got)
        total_values += len(kept)
        total_trunc += truncated
        cut_times.append((cut_time, int(subj)))

    if set(by_path) != expected_paths:
        fail(f"index/sample set mismatch: extra={sorted(set(by_path) - expected_paths)[:5]}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sdir.iterdir()}
    if on_disk != expected_paths:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")
    if not expected_paths:
        fail("no samples")

    man = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series")
    if ser[0]["sample_count"] != len(expected_paths) or ser[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals sample_count={ser[0]['sample_count']} total_size_bytes={ser[0]['total_size_bytes']} "
             f"realized {len(expected_paths)} / {total_bytes}")
    untrunc = sorted(s for t, s in cut_times if t is None)
    timed = sorted((t, s) for t, s in cut_times if t is not None)
    print(f"truncation: untruncated_subjects={untrunc} truncated_values={total_trunc} "
          f"earliest_cuts={timed[:3]} latest_cut={timed[-1:]}")
    print(f"verify ok samples={len(expected_paths)} values={total_values} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
