#!/usr/bin/env python3
"""CogWear (PhysioNet consumer-grade-wearables 1.0.0) Galaxy Watch4 PPG GREEN helper.

Subcommands:
  selftest         validate both CSV parsers, both time-ordering paths and the
                   uint32 writer on synthetic inputs (run by download, build
                   and verify)
  plan             download helper: promote verified .part files, drop bad
                   files, write a curl config for what is still missing
  check-downloads  download helper: semantic validation of every fetched
                   samsung_bvp.csv (exact 'PPG GREEN,time' header, integral
                   counts in (0, 2^32), well-formed epoch time stamps)
  build            emit one little-endian uint32 sample per recording (rows in
                   time-stamp order) plus the sample index and ingest stats
  verify           independently re-parse every CSV (manual splitting, regex
                   integer parse, float-based time stamps, tuple sort, struct
                   packing) and check samples, index, stats and manifest

Pure standard library; no network access (download.sh does all transfers).
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import statistics
import struct
import sys
import tomllib

DATASET_ID = "physionet_cogwear_galaxy_watch4_ppg_green_raw_u32"
SERIES_ID = "cogwear_galaxy_watch4_ppg_green_counts_u32"
VERSION = "1.0.0"
TABLE_ROWS = 92                     # every samsung_bvp.csv listed in SHA256SUMS.txt
EXPECTED_FETCH = 86                 # files with the 'PPG GREEN,time' header
EXPECTED_FETCH_BYTES = 13_233_001
HEADER = ["PPG GREEN", "time"]
HEADER_LINE = b"PPG GREEN,time"
U32_MAX = 4_294_967_295
MIN_ROWS = 500                      # fewer rows is fatal (smallest real file: 811)
MAX_DISPLACEMENT = 200              # a row moved further by the time sort = spliced streams
GAP_MS = 1000                       # sorted step above this counts as a gap (kept)
MIN_DISTINCT = 256
MIN_RANGE = 1000
MAX_EXCLUDED = 4
HOLD_RUN = 5                        # runs of >= this many equal values are reported
NAME_RE = re.compile(
    r"^(pilot)/(\d+)/(baseline|cognitive_load)/samsung_bvp\.csv$"
    r"|^(survey_gamification)/(\d+)/(pre|post)/(baseline|cognitive_load|survey)/samsung_bvp\.csv$")
TIME_RE = re.compile(r"^([0-9]{9,10})(?:\.([0-9]{1,3}))?$")
VALUE_RE = re.compile(rb"^([0-9]+)\.0$")
SESSION_ORDER = {"": 0, "pre": 0, "post": 1}
CONDITION_ORDER = {"baseline": 0, "cognitive_load": 1, "survey": 2}
SCRIPT_DIR = Path(__file__).resolve().parent
FILE_TABLE = SCRIPT_DIR / "ppg_files.tsv"


# --------------------------------------------------------------------------
# inventory helpers
# --------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_checksums(download_dir: Path) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in (download_dir / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([0-9a-fA-F]{64})\s+\*?(?:\./)?(\S.*)", line.strip())
        if not match:
            raise SystemExit(f"malformed SHA256SUMS line: {line!r}")
        sums[match.group(2)] = match.group(1).lower()
    return sums


def parse_name(path: str) -> dict:
    m = NAME_RE.fullmatch(path)
    if not m:
        raise SystemExit(f"unexpected file name: {path}")
    if m.group(1):
        arm, subject, session, condition = "pilot", int(m.group(2)), "", m.group(3)
    else:
        arm, subject, session, condition = "survey", int(m.group(5)), m.group(6), m.group(7)
    rec = f"{arm}_{subject:02d}_" + (f"{session}_" if session else "") + condition
    return {"arm": arm, "subject": subject, "session": session, "condition": condition,
            "recording_id": rec,
            "order": (0 if arm == "pilot" else 1, subject, SESSION_ORDER[session], CONDITION_ORDER[condition])}


def load_file_table(download_dir: Path | None = None) -> list[dict]:
    """Pinned 92-row table (86 fetched), cross-checked against SHA256SUMS.txt if given."""
    lines = FILE_TABLE.read_text(encoding="utf-8").splitlines()
    if lines[0] != "path\tsize_bytes\tsha256\taction":
        raise SystemExit("ppg_files.tsv header changed")
    rows = []
    for line in lines[1:]:
        path, size, sha, action = line.split("\t")
        if action not in ("fetch", "skip_hr_raw_sensor"):
            raise SystemExit(f"bad action {action}")
        row = {"path": path, "size_bytes": int(size), "sha256": sha, "action": action}
        row.update(parse_name(path))
        rows.append(row)
    if len(rows) != TABLE_ROWS or len({r["path"] for r in rows}) != TABLE_ROWS:
        raise SystemExit("file table row count changed")
    fetch = [r for r in rows if r["action"] == "fetch"]
    if len(fetch) != EXPECTED_FETCH or sum(r["size_bytes"] for r in fetch) != EXPECTED_FETCH_BYTES:
        raise SystemExit("fetched file set in table changed")
    if download_dir is not None:
        sums = load_checksums(download_dir)
        listed = sorted(p for p in sums if p.endswith("/samsung_bvp.csv"))
        if listed != sorted(r["path"] for r in rows):
            raise SystemExit("SHA256SUMS.txt samsung_bvp.csv set differs from pinned table")
        for r in rows:
            if sums[r["path"]] != r["sha256"]:
                raise SystemExit(f"SHA256SUMS.txt hash differs from pinned table for {r['path']}")
    fetch.sort(key=lambda r: r["order"])
    return fetch


# --------------------------------------------------------------------------
# build-side parser (csv module, float value check, string time parse)
# --------------------------------------------------------------------------

def time_ms_build(cell: str) -> int:
    m = TIME_RE.fullmatch(cell)
    if not m:
        raise ValueError(f"malformed time stamp {cell!r}")
    frac = (m.group(2) or "").ljust(3, "0")
    return int(m.group(1)) * 1000 + int(frac)


def parse_csv_build(blob: bytes) -> tuple[list[int], list[int]]:
    """Return (time_ms, counts) in source row order; raise ValueError on any defect."""
    if not (blob.startswith(HEADER_LINE + b"\r\n") or blob.startswith(HEADER_LINE + b"\n")):
        raise ValueError("header is not exactly 'PPG GREEN,time'")
    reader = csv.reader(io.StringIO(blob.decode("ascii"), newline=""))
    if next(reader) != HEADER:
        raise ValueError("header mismatch")
    times: list[int] = []
    counts: list[int] = []
    for lineno, row in enumerate(reader, start=2):
        if len(row) != 2:
            raise ValueError(f"line {lineno}: {len(row)} fields")
        if row[0] == "" or row[1] == "":
            raise ValueError(f"line {lineno}: empty field")
        x = float(row[0])
        if not math.isfinite(x):
            raise ValueError(f"line {lineno}: non-finite value")
        if x != int(x):
            raise ValueError(f"line {lineno}: non-integral value {row[0]!r}")
        v = int(x)
        if not 0 < v <= U32_MAX:
            raise ValueError(f"line {lineno}: value {v} outside (0, 2^32)")
        counts.append(v)
        times.append(time_ms_build(row[1]))
    if len(counts) < MIN_ROWS:
        raise ValueError(f"only {len(counts)} rows")
    return times, counts


def time_order_build(times: list[int]) -> list[int]:
    """Stable permutation putting rows in time-stamp order (ties keep row order)."""
    return sorted(range(len(times)), key=lambda i: (times[i], i))


def order_stats(times: list[int], counts: list[int], perm: list[int]) -> dict:
    moved = sum(1 for k, i in enumerate(perm) if k != i)
    disp = max(abs(k - i) for k, i in enumerate(perm))
    st = [times[i] for i in perm]
    sv = [counts[i] for i in perm]
    steps = [st[k] - st[k - 1] for k in range(1, len(st))]
    gaps = [s for s in steps if s > GAP_MS]
    tv_row = sum(abs(counts[k] - counts[k - 1]) for k in range(1, len(counts)))
    tv_sorted = sum(abs(sv[k] - sv[k - 1]) for k in range(1, len(sv)))
    run = longest = 1
    holds = 0
    for k in range(1, len(sv)):
        if sv[k] == sv[k - 1]:
            run += 1
        else:
            if run >= HOLD_RUN:
                holds += 1
            run = 1
        longest = max(longest, run)
    if run >= HOLD_RUN:
        holds += 1
    return {
        "rows_moved_by_time_sort": moved,
        "max_displacement": disp,
        "duplicate_time_stamps": len(times) - len(set(times)),
        "median_step_ms": statistics.median(steps),
        "gap_count": len(gaps),
        "max_gap_ms": max(gaps) if gaps else 0,
        "t_first_ms": st[0],
        "t_last_ms": st[-1],
        "tv_row_order": tv_row,
        "tv_time_order": tv_sorted,
        "equal_neighbor_pairs": sum(1 for k in range(1, len(sv)) if sv[k] == sv[k - 1]),
        "longest_equal_run": longest,
        "hold_runs_ge5": holds,
    }


def write_le_uint32(values: list[int], path: Path) -> bytes:
    out = array.array("I", values)
    if out.itemsize != 4:
        raise SystemExit("platform unsigned int is not 4 bytes")
    if sys.byteorder != "little":
        out.byteswap()
    data = out.tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return data


# --------------------------------------------------------------------------
# verify-side parser (manual splitting, regex integer parse, float times)
# --------------------------------------------------------------------------

def parse_csv_verify(blob: bytes) -> tuple[list[int], list[int]]:
    lines = blob.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    lines = [ln[:-1] if ln.endswith(b"\r") else ln for ln in lines]
    if not lines or lines[0] != HEADER_LINE:
        raise ValueError("header mismatch")
    times, counts = [], []
    for n, ln in enumerate(lines[1:], start=2):
        parts = ln.split(b",")
        if len(parts) != 2:
            raise ValueError(f"line {n}: field count {len(parts)}")
        m = VALUE_RE.fullmatch(parts[0])
        if not m:
            raise ValueError(f"line {n}: value not printed as integral '<digits>.0'")
        v = int(m.group(1))
        if v == 0 or v > U32_MAX:
            raise ValueError(f"line {n}: out of range")
        t = parts[1]
        if not re.fullmatch(rb"[0-9]{9,10}(\.[0-9]{1,3})?", t):
            raise ValueError(f"line {n}: bad time")
        times.append(int(round(float(t) * 1000.0)))
        counts.append(v)
    if len(counts) < MIN_ROWS:
        raise ValueError("too few rows")
    return times, counts


def time_order_verify(times: list[int], counts: list[int]) -> tuple[list[int], int]:
    """Values in time order via a tuple sort, plus the maximum row displacement."""
    tagged = sorted(zip(times, range(len(times)), counts))
    disp = max(abs(k - tag[1]) for k, tag in enumerate(tagged))
    return [tag[2] for tag in tagged], disp


def pack_le_uint32(values: list[int]) -> bytes:
    return struct.pack(f"<{len(values)}I", *values)


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def _synthetic(n: int, eol: bytes, swaps: tuple[int, ...] = ()) -> tuple[bytes, list[int], list[int]]:
    t0 = 1669796618752
    times = [t0 + 40 * i for i in range(n)]
    vals = [2_000_000 + int(30000 * math.sin(i / 6.0)) + i for i in range(n)]
    rows = list(zip(times, vals))
    for k in swaps:                      # out-of-order rows, as in the source
        rows[k], rows[k + 1] = rows[k + 1], rows[k]
    body = HEADER_LINE + eol
    for t, v in rows:
        ts = f"{t // 1000}.{t % 1000:03d}".rstrip("0").rstrip(".")
        body += f"{v}.0,{ts}".encode() + eol
    return body, times, vals


def cmd_selftest(_args) -> None:
    for eol in (b"\r\n", b"\n"):
        blob, times, vals = _synthetic(MIN_ROWS + 37, eol, swaps=(3, 100, 101 + 5, 400))
        bt, bc = parse_csv_build(blob)
        vt, vc = parse_csv_verify(blob)
        assert bt == vt and bc == vc, "parsers disagree"
        perm = time_order_build(bt)
        ordered_b = [bc[i] for i in perm]
        ordered_v, disp = time_order_verify(vt, vc)
        assert ordered_b == ordered_v == vals, "time ordering does not restore the signal"
        st = order_stats(bt, bc, perm)
        assert st["max_displacement"] == disp == 1 and st["rows_moved_by_time_sort"] == 8, st
        assert st["gap_count"] == 0 and st["median_step_ms"] == 40, st
    # trailing-zero time stamps ('1669796618.75', '1669796618') parse identically
    assert time_ms_build("1669796618.75") == 1669796618750 == int(round(float("1669796618.75") * 1000))
    assert time_ms_build("1669796618") == 1669796618000
    # writer and endianness
    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"selftest_{DATASET_ID}_{os.getpid()}.bin"
    try:
        data = write_le_uint32([2217901, U32_MAX, 1], tmp)
        assert data == pack_le_uint32([2217901, U32_MAX, 1])
        assert data[:4] == bytes([0xAD, 0xD7, 0x21, 0x00]), "endianness"
    finally:
        tmp.unlink(missing_ok=True)
    # spliced streams are detected by displacement
    times = [1000 * 40 * i for i in range(600)] + [1000 * 40 * i + 7 for i in range(600)]
    _, d = time_order_verify(times, list(range(1, 1201)))
    assert d > MAX_DISPLACEMENT and order_stats(times, list(range(1, 1201)),
                                               time_order_build(times))["max_displacement"] == d
    pad = b"".join(b"2000000.0,1669796618.752\r\n" for _ in range(MIN_ROWS))
    bad = {
        "header": b"Samsung HR Raw Sensor,time\r\n" + pad,
        "denormal": HEADER_LINE + b"\r\n2.720177e-39,1760267826.0\r\n" + pad,
        "fraction": HEADER_LINE + b"\r\n2217901.5,1767084708.834\r\n" + pad,
        "empty": HEADER_LINE + b"\r\n,1767084708.834\r\n" + pad,
        "empty_t": HEADER_LINE + b"\r\n2217901.0,\r\n" + pad,
        "nan": HEADER_LINE + b"\r\nnan,1767084708.834\r\n" + pad,
        "zero": HEADER_LINE + b"\r\n0.0,1767084708.834\r\n" + pad,
        "big": HEADER_LINE + b"\r\n4294967296.0,1767084708.834\r\n" + pad,
        "fields": HEADER_LINE + b"\r\n2217901.0,1767084708.834,1\r\n" + pad,
        "bad_t": HEADER_LINE + b"\r\n2217901.0,1767084708.8345\r\n" + pad,
        "short": HEADER_LINE + b"\r\n" + b"2000000.0,1669796618.752\r\n" * (MIN_ROWS - 1),
    }
    for name, blob in bad.items():
        for parser in (parse_csv_build, parse_csv_verify):
            try:
                parser(blob)
            except ValueError:
                continue
            raise SystemExit(f"selftest: {parser.__name__} accepted bad input {name}")
    print("selftest ok parsers=csv-module/manual-split order=key-sort/tuple-sort writer=array/struct")


# --------------------------------------------------------------------------
# download helpers
# --------------------------------------------------------------------------

def cmd_plan(args) -> None:
    download_dir = Path(args.download_dir)
    rows = load_file_table(download_dir)
    pending = []
    for r in rows:
        final = download_dir / "files" / r["path"]
        part = final.with_name(final.name + ".part")
        if final.exists():
            if final.stat().st_size == r["size_bytes"] and sha256_file(final) == r["sha256"]:
                continue
            print(f"drop_invalid file={r['path']}")
            final.unlink()
        if part.exists():
            if part.stat().st_size == r["size_bytes"] and sha256_file(part) == r["sha256"]:
                os.replace(part, final)
                continue
            part.unlink()
        pending.append(r)
    with open(args.config, "w", encoding="utf-8") as cfg:
        for r in pending:
            out = download_dir / "files" / (r["path"] + ".part")
            out.parent.mkdir(parents=True, exist_ok=True)
            cfg.write(f'url = "{args.base_url}/{r["path"]}"\n')
            cfg.write(f'output = "{out}"\n')
    Path(args.pending_out).write_text(str(len(pending)), encoding="utf-8")
    print(f"plan files={len(rows)} pending={len(pending)}")


def cmd_check_downloads(args) -> None:
    download_dir = Path(args.download_dir)
    rows = load_file_table(download_dir)
    wanted = {str(Path("files") / r["path"]) for r in rows}
    present = {str(p.relative_to(download_dir)) for p in (download_dir / "files").rglob("*") if p.is_file()}
    if present != wanted:
        raise SystemExit(f"unexpected or missing files under files/: "
                         f"{sorted(present - wanted)[:5]} {sorted(wanted - present)[:5]}")
    inventory, total = [], 0
    for r in rows:
        blob = (download_dir / "files" / r["path"]).read_bytes()
        if len(blob) != r["size_bytes"] or hashlib.sha256(blob).hexdigest() != r["sha256"]:
            raise SystemExit(f"checksum/size mismatch: {r['path']}")
        try:
            times, counts = parse_csv_build(blob)
        except ValueError as exc:
            raise SystemExit(f"semantic check failed for {r['path']}: {exc}")
        total += len(counts)
        inventory.append({"path": r["path"], "rows": len(counts), "min": min(counts), "max": max(counts)})
    (download_dir / "download_inventory.json").write_text(
        json.dumps({"files": len(rows), "total_rows": total, "records": inventory}, indent=1) + "\n",
        encoding="utf-8")
    print(f"check_downloads ok files={len(rows)} rows={total}")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def sample_rel(recording_id: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{recording_id}.bin"


def cmd_build(args) -> None:
    cmd_selftest(args)
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_root) / SERIES_ID
    rows = load_file_table(download_dir)
    if samples_dir.exists():
        for old in samples_dir.glob("*"):
            old.unlink()
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_rows, excluded, seen = [], [], {}
    agg = hashlib.sha256()
    for r in rows:
        blob = (download_dir / "files" / r["path"]).read_bytes()
        if hashlib.sha256(blob).hexdigest() != r["sha256"]:
            raise SystemExit(f"checksum mismatch: {r['path']}")
        times, counts = parse_csv_build(blob)
        perm = time_order_build(times)
        st = order_stats(times, counts, perm)
        values = [counts[i] for i in perm]
        reason = None
        if st["max_displacement"] > MAX_DISPLACEMENT:
            reason = (f"spliced/overlapping streams: time sort moves a row {st['max_displacement']} "
                      f"positions (> {MAX_DISPLACEMENT})")
        elif max(values) - min(values) < MIN_RANGE or len(set(values)) < MIN_DISTINCT:
            reason = "degenerate (range or distinct-value count too small)"
        payload = hashlib.sha256(pack_le_uint32(values)).hexdigest()
        if reason is None and payload in seen:
            reason = f"duplicate payload of {seen[payload]}"
        if reason:
            excluded.append({"recording_id": r["recording_id"], "path": r["path"], "reason": reason})
            continue
        seen[payload] = r["recording_id"]
        rel = sample_rel(r["recording_id"])
        data = write_le_uint32(values, data_root / rel)
        agg.update(data)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": len(values),
            "source_file": r["path"],
            "source_sha256": r["sha256"],
            "recording_id": r["recording_id"],
            "arm": r["arm"],
            "subject": r["subject"],
            "session": r["session"],
            "condition": r["condition"],
            "min": min(values),
            "max": max(values),
            "mean": round(statistics.fmean(values), 3),
            "distinct_values": len(set(values)),
            "values_ge_2_21": sum(1 for v in values if v >= 1 << 21),
            "sample_sha256": hashlib.sha256(data).hexdigest(),
        }
        row.update(st)
        index_rows.append(row)
    if len(excluded) > MAX_EXCLUDED:
        raise SystemExit(f"too many exclusions: {excluded}")
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts_n = [row["value_count"] for row in index_rows]
    total = sum(counts_n)

    def arm_summary(arm: str) -> dict:
        sel = [row for row in index_rows if row["arm"] == arm]
        return {"samples": len(sel), "subjects": len({row["subject"] for row in sel}),
                "values": sum(row["value_count"] for row in sel),
                "median_of_recording_means": statistics.median(row["mean"] for row in sel),
                "median_recording_span": statistics.median(row["max"] - row["min"] for row in sel)}

    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "source_files": len(rows),
        "samples": len(index_rows),
        "excluded": excluded,
        "subjects": len({(row["arm"], row["subject"]) for row in index_rows}),
        "arms": {arm: arm_summary(arm) for arm in ("pilot", "survey")},
        "total_values": total,
        "total_bytes": 4 * total,
        "median_values": statistics.median(counts_n),
        "min_values": min(counts_n),
        "max_values": max(counts_n),
        "samples_below_1000_values": sum(1 for n in counts_n if n < 1000),
        "global_min": min(row["min"] for row in index_rows),
        "global_max": max(row["max"] for row in index_rows),
        "values_ge_2_21": sum(row["values_ge_2_21"] for row in index_rows),
        "rows_moved_by_time_sort": sum(row["rows_moved_by_time_sort"] for row in index_rows),
        "recordings_with_gaps": sum(1 for row in index_rows if row["gap_count"]),
        "total_gaps": sum(row["gap_count"] for row in index_rows),
        "max_gap_ms": max(row["max_gap_ms"] for row in index_rows),
        "longest_equal_run": max(row["longest_equal_run"] for row in index_rows),
        "hold_runs_ge5": sum(row["hold_runs_ge5"] for row in index_rows),
        "equal_neighbor_pairs": sum(row["equal_neighbor_pairs"] for row in index_rows),
        "tv_time_over_row_order_median": statistics.median(
            row["tv_time_order"] / row["tv_row_order"] for row in index_rows),
        "aggregate_output_sha256": agg.hexdigest(),
    }
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded"}, sort_keys=True))
    print(f"excluded={json.dumps(excluded)}")


# --------------------------------------------------------------------------
# verify
# --------------------------------------------------------------------------

def cmd_verify(args) -> None:
    cmd_selftest(args)
    download_dir = Path(args.download_dir)
    data_root = Path(args.data_root)
    rows = load_file_table(download_dir)
    index = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    by_rec = {row["recording_id"]: row for row in index}
    if len(by_rec) != len(index):
        raise SystemExit("duplicate recording in index")
    agg = hashlib.sha256()
    excluded, seen, used, means = [], {}, set(), {"pilot": [], "survey": []}
    total = 0
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    for r in rows:
        path = download_dir / "files" / r["path"]
        if sha256_file(path) != r["sha256"]:
            raise SystemExit(f"checksum mismatch: {r['path']}")
        times, counts = parse_csv_verify(path.read_bytes())
        values, disp = time_order_verify(times, counts)
        lo, hi = min(values), max(values)
        expected = pack_le_uint32(values)
        reason = None
        if disp > MAX_DISPLACEMENT:
            reason = "spliced"
        elif hi - lo < MIN_RANGE or len(set(values)) < MIN_DISTINCT:
            reason = "degenerate"
        ph = hashlib.sha256(expected).hexdigest()
        if reason is None and ph in seen:
            reason = "duplicate"
        if reason:
            excluded.append(r["recording_id"])
            if r["recording_id"] in by_rec:
                raise SystemExit(f"excluded recording present in index: {r['recording_id']}")
            continue
        seen[ph] = r["recording_id"]
        row = by_rec.get(r["recording_id"])
        if row is None:
            raise SystemExit(f"missing index row for {r['recording_id']}")
        used.add(r["recording_id"])
        for key in required:
            if key not in row:
                raise SystemExit(f"index row missing {key}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 32, "little", 4):
            raise SystemExit(f"index typing mismatch for {r['recording_id']}")
        if row["sample_path"] != sample_rel(r["recording_id"]):
            raise SystemExit(f"sample_path mismatch for {r['recording_id']}")
        actual = (data_root / row["sample_path"]).read_bytes()
        if actual != expected:
            raise SystemExit(f"sample bytes differ from independent re-parse: {r['recording_id']}")
        if row["value_count"] != len(values) or row["sample_size_bytes"] != len(actual):
            raise SystemExit(f"index size mismatch for {r['recording_id']}")
        if (row["min"], row["max"], row["distinct_values"], row["max_displacement"]) != \
                (lo, hi, len(set(values)), disp):
            raise SystemExit(f"index statistics mismatch for {r['recording_id']}")
        agg.update(actual)
        total += len(values)
        means[r["arm"]].append(sum(values) / len(values))
    if used != set(by_rec):
        raise SystemExit("index has rows for unknown recordings")
    if len(excluded) > MAX_EXCLUDED:
        raise SystemExit(f"too many exclusions: {excluded}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    if sorted(p.name for p in sample_dir.iterdir()) != sorted(Path(row["sample_path"]).name for row in index):
        raise SystemExit("sample directory contents differ from index")
    if stats["total_values"] != total or stats["samples"] != len(index) or \
            stats["aggregate_output_sha256"] != agg.hexdigest() or \
            sorted(e["recording_id"] for e in stats["excluded"]) != sorted(excluded):
        raise SystemExit("ingest_stats.json disagrees with independent recomputation")
    # one regime across the two study arms: recording DC levels must overlap
    pm, sm = statistics.median(means["pilot"]), statistics.median(means["survey"])
    if not 0.8 < pm / sm < 1.25:
        raise SystemExit(f"pilot/survey DC levels differ (medians {pm:.0f} vs {sm:.0f}); split the series")
    counts_n = [row["value_count"] for row in index]
    if not (total >= 10_000 or 4 * total >= 100_000) or statistics.median(counts_n) < 1000:
        raise SystemExit("acceptance floor not met")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != 4 * total:
        raise SystemExit(f"manifest totals mismatch: manifest {s['sample_count']}/{s['total_size_bytes']} "
                         f"realized {len(index)}/{4 * total}")
    print(f"verify ok samples={len(index)} values={total} bytes={4 * total} "
          f"median={statistics.median(counts_n)} below1000={sum(1 for n in counts_n if n < 1000)} "
          f"dc_median pilot={pm:.0f} survey={sm:.0f} excluded={excluded} agg_sha256={agg.hexdigest()}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("plan")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--base-url", required=True)
    p.add_argument("--config", required=True)
    p.add_argument("--pending-out", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--download-dir", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--download-dir", required=True)
        p.add_argument("--samples-root", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = parser.parse_args()
    {"selftest": cmd_selftest, "plan": cmd_plan, "check-downloads": cmd_check_downloads,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
