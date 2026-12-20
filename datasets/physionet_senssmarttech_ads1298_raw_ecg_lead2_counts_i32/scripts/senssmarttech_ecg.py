#!/usr/bin/env python3
"""SensSmartTech (PhysioNet senssmarttech 1.0.0) ECG lead II helper.

Subcommands:
  selftest         validate both CSV parsers and the int32 writer on synthetic
                   inputs (run by download, build and verify)
  plan             download helper: promote verified .part files, drop bad
                   files, write a curl config for what is still missing
  check-downloads  download helper: semantic validation of every fetched
                   *_ecg.csv (exact header, integer 24-bit lead codes,
                   time axis with at most 16 corrupt non-advancing stamps)
                   and an inventory JSON
  build            emit one little-endian int32 lead II sample per recording
                   plus the sample index and ingest stats
  verify           independently re-parse every CSV (manual line splitting,
                   no csv module) and check samples, index, stats, manifest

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

DATASET_ID = "physionet_senssmarttech_ads1298_raw_ecg_lead2_counts_i32"
SERIES_ID = "senssmarttech_ecg_lead_ii_counts_i32"
VERSION = "1.0.0"
EXPECTED_FILES = 338
EXPECTED_SUBJECTS = 32
EXPECTED_TOTAL_BYTES = 174_738_445
HEADER = ["t", "lead_I", "lead_II", "v3", "v4"]
HEADER_LINE = b"t,lead_I,lead_II,v3,v4"
LEAD_COLUMN = 2                       # lead_II
INT24_MIN, INT24_MAX = -8_388_608, 8_388_607
INT16_MIN, INT16_MAX = -32_768, 32_767
NOMINAL_STEP_MS = 2.0                 # 500 Hz
STEP_TOLERANCE_MS = 0.5               # t is printed with 0.1 ms resolution
MIN_ROWS = 1000
MAX_BACKWARD_STAMPS = 16              # corrupt (non-advancing) t stamps tolerated per file
MIN_DISTINCT = 256                    # fewer distinct codes = degenerate
MIN_RANGE = 1000                      # max - min below this = degenerate
MAX_EXCLUDED_FRACTION = 0.01
NAME_RE = re.compile(r"^CSV/((\d+)_(\d\d-\d\d-\d\d))_ecg\.csv$")
INT_RE = re.compile(rb"^-?[0-9]+$")
SCRIPT_DIR = Path(__file__).resolve().parent
FILE_TABLE = SCRIPT_DIR / "ecg_files.tsv"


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


def load_file_table(download_dir: Path | None = None) -> list[dict]:
    """Pinned 338-file table, cross-checked against SHA256SUMS.txt if given."""
    rows = []
    lines = FILE_TABLE.read_text(encoding="utf-8").splitlines()
    if lines[0] != "path\tsize_bytes\tsha256":
        raise SystemExit("ecg_files.tsv header changed")
    for line in lines[1:]:
        path, size, sha = line.split("\t")
        match = NAME_RE.fullmatch(path)
        if not match:
            raise SystemExit(f"unexpected file name in table: {path}")
        rows.append({
            "path": path,
            "recording_id": match.group(1),
            "subject": int(match.group(2)),
            "clock": match.group(3),
            "size_bytes": int(size),
            "sha256": sha,
        })
    if len(rows) != EXPECTED_FILES:
        raise SystemExit(f"file table count {len(rows)} != {EXPECTED_FILES}")
    if len({r["path"] for r in rows}) != EXPECTED_FILES:
        raise SystemExit("duplicate path in file table")
    if len({r["subject"] for r in rows}) != EXPECTED_SUBJECTS:
        raise SystemExit("subject count changed")
    if sum(r["size_bytes"] for r in rows) != EXPECTED_TOTAL_BYTES:
        raise SystemExit("aggregate size in file table changed")
    rows.sort(key=lambda r: (r["subject"], r["clock"]))
    if download_dir is not None:
        sums = load_checksums(download_dir)
        listed = sorted(p for p in sums if NAME_RE.fullmatch(p))
        if listed != sorted(r["path"] for r in rows):
            raise SystemExit("SHA256SUMS.txt *_ecg.csv set differs from pinned table")
        for r in rows:
            if sums[r["path"]] != r["sha256"]:
                raise SystemExit(f"SHA256SUMS.txt hash differs from pinned table for {r['path']}")
    return rows


# --------------------------------------------------------------------------
# build-side parser (csv module)
# --------------------------------------------------------------------------

def parse_csv_build(blob: bytes) -> dict:
    """Parse one *_ecg.csv; return time axis and lead II codes; raise on any defect."""
    if not blob.startswith(HEADER_LINE + b"\r\n") and not blob.startswith(HEADER_LINE + b"\n"):
        raise ValueError("header is not exactly 't,lead_I,lead_II,v3,v4'")
    text = blob.decode("ascii")
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader)
    if header != HEADER:
        raise ValueError(f"header mismatch {header}")
    times: list[float] = []
    lead = array.array("i")
    for lineno, row in enumerate(reader, start=2):
        if len(row) != 5:
            raise ValueError(f"line {lineno}: {len(row)} fields")
        t = float(row[0])
        if not math.isfinite(t):
            raise ValueError(f"line {lineno}: non-finite t")
        for k in range(1, 5):
            cell = row[k]
            if not INT_RE.fullmatch(cell.encode("ascii")):
                raise ValueError(f"line {lineno}: non-integer {HEADER[k]} value {cell!r}")
            v = int(cell)
            if v < INT24_MIN or v > INT24_MAX:
                raise ValueError(f"line {lineno}: {HEADER[k]}={v} outside signed 24-bit range")
            if k == LEAD_COLUMN:
                lead.append(v)
        times.append(t)
    return {"times": times, "lead": lead}


def time_axis_stats(times: list[float]) -> dict:
    if len(times) < MIN_ROWS:
        raise ValueError(f"only {len(times)} rows")
    if times[0] < 0:
        raise ValueError("negative first time stamp")
    # A stamp that does not advance past the latest good stamp is a corrupt
    # time stamp (the lead values on those rows stay continuous; see README).
    # It is counted, not fatal, up to MAX_BACKWARD_STAMPS per file. Gaps are
    # measured against the latest good stamp, allowing 2.0 ms per row since.
    gaps = []
    backward = []
    short = 0
    ref, ref_i = times[0], 0
    for i in range(1, len(times)):
        if times[i] <= ref:
            backward.append({"row": i + 1, "t_ms": times[i]})
            continue
        rows_since = i - ref_i
        step = times[i] - ref
        if step > rows_since * NOMINAL_STEP_MS + STEP_TOLERANCE_MS:
            gaps.append({"row": i + 1, "step_ms": round(step, 3), "rows_since_good": rows_since})
        elif rows_since == 1 and step < NOMINAL_STEP_MS - STEP_TOLERANCE_MS:
            short += 1
        ref, ref_i = times[i], i
    if len(backward) > MAX_BACKWARD_STAMPS:
        raise ValueError(f"{len(backward)} non-advancing time stamps (> {MAX_BACKWARD_STAMPS}), "
                         f"first at row {backward[0]['row']}")
    duration = times[-1] - times[0]
    return {
        "t_first_ms": times[0],
        "t_last_ms": times[-1],
        "mean_step_ms": round(duration / (len(times) - 1), 6),
        "gap_count": len(gaps),
        "gaps": gaps[:20],
        "short_step_count": short,
        "backward_stamp_count": len(backward),
        "backward_stamps": backward[:20],
    }


def write_le_int32(values: array.array, path: Path) -> bytes:
    out = array.array("i", values)
    if out.itemsize != 4:
        raise SystemExit("platform int is not 4 bytes")
    if sys.byteorder != "little":
        out.byteswap()
    data = out.tobytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)
    return data


# --------------------------------------------------------------------------
# verify-side parser (manual splitting, struct packing)
# --------------------------------------------------------------------------

def parse_csv_verify(blob: bytes) -> tuple[list[float], list[int]]:
    lines = blob.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    lines = [ln[:-1] if ln.endswith(b"\r") else ln for ln in lines]
    if not lines or lines[0] != HEADER_LINE:
        raise ValueError("header mismatch")
    times, lead = [], []
    for n, ln in enumerate(lines[1:], start=2):
        parts = ln.split(b",")
        if len(parts) != 5:
            raise ValueError(f"line {n}: field count {len(parts)}")
        for k in (1, 2, 3, 4):
            p = parts[k]
            body = p[1:] if p[:1] == b"-" else p
            if not body or not body.isdigit():
                raise ValueError(f"line {n}: non-integer field {k}")
            v = int(p)
            if not INT24_MIN <= v <= INT24_MAX:
                raise ValueError(f"line {n}: out of 24-bit range")
        t = float(parts[0])
        if not math.isfinite(t):
            raise ValueError(f"line {n}: non-finite t")
        times.append(t)
        lead.append(int(parts[2]))
    return times, lead


def verify_time_axis(times: list[float]):
    """Independent re-derivation: (gap_count, backward_count) or None if fatal."""
    if len(times) < MIN_ROWS or times[0] < 0:
        return None
    good = [0]
    for i in range(1, len(times)):
        if times[i] > times[good[-1]]:
            good.append(i)
    backward = len(times) - len(good)
    if backward > MAX_BACKWARD_STAMPS:
        return None
    gaps = sum(1 for a, b in zip(good, good[1:])
               if times[b] - times[a] > (b - a) * NOMINAL_STEP_MS + STEP_TOLERANCE_MS)
    return gaps, backward


def pack_le_int32(values: list[int]) -> bytes:
    return struct.pack(f"<{len(values)}i", *values)


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def cmd_selftest(_args) -> None:
    good_rows = [(1.9, -119138, -141424, 91895, 87150), (3.9, -120543, -142435, 91599, 87010),
                 (5.88, 8388607, -8388608, 0, -1), (7.9, 5, 6, 7, 8)]
    for eol in (b"\r\n", b"\n"):
        blob = HEADER_LINE + eol + b"".join(
            (f"{r[0]},{r[1]},{r[2]},{r[3]},{r[4]}".encode() + eol) for r in good_rows)
        b = parse_csv_build(blob)
        t2, l2 = parse_csv_verify(blob)
        assert list(b["lead"]) == [r[2] for r in good_rows] == l2, "lead mismatch"
        assert b["times"] == t2 == [r[0] for r in good_rows], "time mismatch"
    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"selftest_{DATASET_ID}_{os.getpid()}.bin"
    try:
        data = write_le_int32(b["lead"], tmp)
        assert data == pack_le_int32(l2), "writer mismatch"
        assert data[:4] == bytes([0x90, 0xD7, 0xFD, 0xFF]), "endianness"   # -141424
        assert data[8:12] == bytes([0x00, 0x00, 0x80, 0xFF]), "int24 min"
    finally:
        tmp.unlink(missing_ok=True)
    bad_blobs = {
        "header": b"t,lead_I,lead_II,v3\r\n1.0,1,2,3\r\n",
        "float_code": HEADER_LINE + b"\r\n1.0,1,2.5,3,4\r\n",
        "blank": HEADER_LINE + b"\r\n1.0,1,,3,4\r\n",
        "range": HEADER_LINE + b"\r\n1.0,1,8388608,3,4\r\n",
        "fields": HEADER_LINE + b"\r\n1.0,1,2,3\r\n",
        "nan": HEADER_LINE + b"\r\n1.0,1,2,3,nan\r\n",
        "nan_t": HEADER_LINE + b"\r\nnan,1,2,3,4\r\n",
        "bad_t": HEADER_LINE + b"\r\nabc,1,2,3,4\r\n",
    }
    for name, blob in bad_blobs.items():
        for parser in (parse_csv_build, parse_csv_verify):
            try:
                parser(blob)
            except ValueError:
                continue
            raise SystemExit(f"selftest: {parser.__name__} accepted bad input {name}")
    times = [0.3 + 2.0 * i for i in range(MIN_ROWS + 5)]
    times[500] += 0.05
    st = time_axis_stats(times)
    assert st["gap_count"] == 0, st
    times2 = times[:600] + [t + 10.0 for t in times[600:]]
    assert time_axis_stats(times2)["gap_count"] == 1
    times3 = times[:600] + [times[599] - 1636.4 * k for k in (1, 2, 3, 4)] + times[604:]
    st3 = time_axis_stats(times3)
    assert (st3["backward_stamp_count"], st3["gap_count"]) == (4, 0), st3
    assert verify_time_axis(times3) == (0, 4)
    times4 = list(times)
    for k in range(17):
        times4[100 + 2 * k] = 0.0
    for bad in (times[:10], times4):
        try:
            time_axis_stats(bad)
        except ValueError:
            continue
        raise SystemExit("selftest: time_axis_stats accepted bad axis")
    assert verify_time_axis(times4) is None and verify_time_axis(times[:10]) is None
    assert verify_time_axis(times2) == (1, 0)
    print("selftest ok parsers=csv-module,manual-split writer=array/struct")


# --------------------------------------------------------------------------
# download helpers
# --------------------------------------------------------------------------

def cmd_plan(args) -> None:
    download_dir = Path(args.download_dir)
    rows = load_file_table(download_dir)
    pending = []
    for r in rows:
        final = download_dir / r["path"]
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
            out = download_dir / (r["path"] + ".part")
            out.parent.mkdir(parents=True, exist_ok=True)
            cfg.write(f'url = "{args.base_url}/{r["path"]}"\n')
            cfg.write(f'output = "{out}"\n')
    Path(args.pending_out).write_text(str(len(pending)), encoding="utf-8")
    print(f"plan files={len(rows)} pending={len(pending)}")


def cmd_check_downloads(args) -> None:
    download_dir = Path(args.download_dir)
    rows = load_file_table(download_dir)
    extra = sorted(p.name for p in (download_dir / "CSV").iterdir()
                   if p.name not in {Path(r["path"]).name for r in rows})
    if extra:
        raise SystemExit(f"unexpected files in CSV/: {extra[:5]}")
    inventory = []
    total_rows = 0
    gap_recs = 0
    for r in rows:
        path = download_dir / r["path"]
        blob = path.read_bytes()
        if len(blob) != r["size_bytes"] or hashlib.sha256(blob).hexdigest() != r["sha256"]:
            raise SystemExit(f"checksum/size mismatch: {r['path']}")
        try:
            parsed = parse_csv_build(blob)
            st = time_axis_stats(parsed["times"])
        except ValueError as exc:
            raise SystemExit(f"semantic check failed for {r['path']}: {exc}")
        n = len(parsed["lead"])
        total_rows += n
        gap_recs += st["gap_count"] > 0
        inventory.append({"path": r["path"], "rows": n, "gap_count": st["gap_count"],
                          "backward_stamp_count": st["backward_stamp_count"],
                          "lead_ii_min": min(parsed["lead"]), "lead_ii_max": max(parsed["lead"])})
    (download_dir / "download_inventory.json").write_text(
        json.dumps({"files": len(rows), "total_rows": total_rows,
                    "recordings_with_gaps": gap_recs, "records": inventory}, indent=1) + "\n",
        encoding="utf-8")
    print(f"check_downloads ok files={len(rows)} rows={total_rows} recordings_with_gaps={gap_recs}")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def sample_rel(recording_id: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{recording_id}.bin"


def is_degenerate(values) -> str | None:
    lo, hi = min(values), max(values)
    if hi - lo < MIN_RANGE:
        return f"range {hi - lo} < {MIN_RANGE}"
    if len(set(values)) < MIN_DISTINCT:
        return f"distinct < {MIN_DISTINCT}"
    return None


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
    total_values = outside16 = gap_recs = gap_total = back_total = 0
    back_recs = []
    for r in rows:
        blob = (download_dir / r["path"]).read_bytes()
        if hashlib.sha256(blob).hexdigest() != r["sha256"]:
            raise SystemExit(f"checksum mismatch: {r['path']}")
        parsed = parse_csv_build(blob)
        st = time_axis_stats(parsed["times"])
        lead = parsed["lead"]
        reason = is_degenerate(lead)
        payload_hash = hashlib.sha256(lead.tobytes()).hexdigest()
        if reason is None and payload_hash in seen:
            reason = f"duplicate payload of {seen[payload_hash]}"
        if reason:
            excluded.append({"recording_id": r["recording_id"], "reason": reason})
            continue
        seen[payload_hash] = r["recording_id"]
        rel = sample_rel(r["recording_id"])
        data = write_le_int32(lead, data_root / rel)
        agg.update(data)
        n = len(lead)
        out16 = sum(1 for v in lead if v < INT16_MIN or v > INT16_MAX)
        total_values += n
        outside16 += out16
        gap_recs += st["gap_count"] > 0
        gap_total += st["gap_count"]
        back_total += st["backward_stamp_count"]
        if st["backward_stamp_count"]:
            back_recs.append({"recording_id": r["recording_id"], "rows": st["backward_stamps"]})
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": n,
            "source_file": r["path"],
            "source_sha256": r["sha256"],
            "subject": r["subject"],
            "recording_id": r["recording_id"],
            "min": min(lead),
            "max": max(lead),
            "mean": round(statistics.fmean(lead), 3),
            "distinct_values": len(set(lead)),
            "values_outside_int16": out16,
            "t_first_ms": st["t_first_ms"],
            "t_last_ms": st["t_last_ms"],
            "mean_step_ms": st["mean_step_ms"],
            "gap_count": st["gap_count"],
            "short_step_count": st["short_step_count"],
            "backward_stamp_count": st["backward_stamp_count"],
            "sample_sha256": hashlib.sha256(data).hexdigest(),
        })
    if len(excluded) > MAX_EXCLUDED_FRACTION * len(rows):
        raise SystemExit(f"too many exclusions: {excluded}")
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = [row["value_count"] for row in index_rows]
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "source_files": len(rows),
        "samples": len(index_rows),
        "excluded": excluded,
        "subjects": len({row["subject"] for row in index_rows}),
        "total_values": total_values,
        "total_bytes": 4 * total_values,
        "median_values": statistics.median(counts),
        "min_values": min(counts),
        "max_values": max(counts),
        "global_min": min(row["min"] for row in index_rows),
        "global_max": max(row["max"] for row in index_rows),
        "values_outside_int16": outside16,
        "fraction_outside_int16": round(outside16 / total_values, 6),
        "recordings_entirely_within_int16": sum(1 for row in index_rows if row["values_outside_int16"] == 0),
        "recordings_with_time_gaps": gap_recs,
        "total_time_gaps": gap_total,
        "total_backward_time_stamps": back_total,
        "recordings_with_backward_time_stamps": back_recs,
        "aggregate_output_sha256": agg.hexdigest(),
    }
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded"}, sort_keys=True))
    print(f"excluded={excluded}")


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
    excluded, seen, used = [], {}, set()
    total_values = outside16 = gap_recs = back_total = 0
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    for r in rows:
        blob = (download_dir / r["path"]).read_bytes()
        if sha256_file(download_dir / r["path"]) != r["sha256"]:
            raise SystemExit(f"checksum mismatch: {r['path']}")
        times, lead = parse_csv_verify(blob)
        axis = verify_time_axis(times)
        if axis is None:
            raise SystemExit(f"bad time axis: {r['path']}")
        ngaps, nback = axis
        lo, hi = min(lead), max(lead)
        reason = None
        if hi - lo < MIN_RANGE or len(set(lead)) < MIN_DISTINCT:
            reason = "degenerate"
        expected = pack_le_int32(lead)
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
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            raise SystemExit(f"index typing mismatch for {r['recording_id']}")
        if row["sample_path"] != sample_rel(r["recording_id"]):
            raise SystemExit(f"sample_path mismatch for {r['recording_id']}")
        actual = (data_root / row["sample_path"]).read_bytes()
        if actual != expected:
            raise SystemExit(f"sample bytes differ from independent re-parse: {r['recording_id']}")
        if row["value_count"] != len(lead) or row["sample_size_bytes"] != len(actual):
            raise SystemExit(f"index size mismatch for {r['recording_id']}")
        o16 = sum(1 for v in lead if v < INT16_MIN or v > INT16_MAX)
        if (row["min"], row["max"], row["distinct_values"], row["values_outside_int16"], row["gap_count"],
                row["backward_stamp_count"]) != (lo, hi, len(set(lead)), o16, ngaps, nback):
            raise SystemExit(f"index statistics mismatch for {r['recording_id']}")
        agg.update(actual)
        total_values += len(lead)
        outside16 += o16
        gap_recs += ngaps > 0
        back_total += nback
    if used != set(by_rec):
        raise SystemExit("index has rows for unknown recordings")
    if len(excluded) > MAX_EXCLUDED_FRACTION * len(rows):
        raise SystemExit(f"too many exclusions: {excluded}")
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(row["sample_path"]).name for row in index):
        raise SystemExit("sample directory contents differ from index")
    if stats["total_values"] != total_values or stats["samples"] != len(index) or \
            stats["aggregate_output_sha256"] != agg.hexdigest() or \
            stats["values_outside_int16"] != outside16 or stats["recordings_with_time_gaps"] != gap_recs or \
            stats["total_backward_time_stamps"] != back_total or \
            sorted(e["recording_id"] for e in stats["excluded"]) != sorted(excluded):
        raise SystemExit("ingest_stats.json disagrees with independent recomputation")
    counts = [row["value_count"] for row in index]
    if not (total_values >= 10_000 or 4 * total_values >= 100_000) or statistics.median(counts) < 1000:
        raise SystemExit("acceptance floor not met")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != 4 * total_values:
        raise SystemExit(f"manifest totals mismatch: manifest {s['sample_count']}/{s['total_size_bytes']} "
                         f"realized {len(index)}/{4 * total_values}")
    print(f"verify ok samples={len(index)} values={total_values} bytes={4 * total_values} "
          f"median={statistics.median(counts)} outside_int16={outside16} "
          f"recordings_with_gaps={gap_recs} excluded={excluded} agg_sha256={agg.hexdigest()}")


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
