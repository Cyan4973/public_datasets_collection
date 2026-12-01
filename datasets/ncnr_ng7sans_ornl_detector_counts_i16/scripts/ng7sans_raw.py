#!/usr/bin/env python3
"""NCNR NG7 SANS VAX raw-file decoder, download validator and sample builder.

File layout (NCNR Igor macros, NCNR_DataReadWrite.ipf, ReadHeaderAndData /
SkipAndDecompressVAX):
  * 33,316 bytes total; 514-byte header, then 16,401 little-endian I*2 words
    (GBLoadWave /B /T={16,2} /S=514).
  * Header: run file name at bytes 2..22, RUN.DETCNT VAX F_floating at 47,
    RUN.TYPE 'RAW' at 75, detector type at 214 ('ORNL  '), beam-stop X
    position (realw[37], cm) VAX F_floating at 368.
  * Every word at index k with k % 1022 == 0 is a VAX record marker
    (17 of them: 0, 1022, ..., 16352); skipping them leaves 16,384 detector
    words = the 128x128 ORNL area detector, x fastest.
  * Words <= -10000 are NCNR's I*4->I*2 compression codes (counts > 32767),
    not counts. Frames containing any negative word are excluded.

Pure standard library.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

DATASET_ID = "ncnr_ng7sans_ornl_detector_counts_i16"
SERIES_ID = "ng7sans_ornl_detector_counts_i16"
FILE_BYTES = 33316
HEADER_BYTES = 514
RAW_WORDS = 16401
MARKER_PERIOD = 1022
MARKER_INDEXES = tuple(range(0, RAW_WORDS, MARKER_PERIOD))  # 17 markers
PIXELS = 128 * 128
DETTYPE_OFFSET = 0xD6  # 214
DETTYPE = b"ORNL "
RUNTYPE_OFFSET = 75
DETCNT_OFFSET = 47
BSTOP_X_OFFSET = 368

# Pinned frame-selection rule (see README).
BEAMSTOP_OUT_CM = -5.0     # beam-stop X <= -5 cm: stop parked out of the beam
MIN_TOTAL_COUNTS = PIXELS  # mean >= 1 count/pixel
MAX_ZERO_PIXELS = 1638     # <= 10% of 16,384 pixels may be zero

assert len(MARKER_INDEXES) == 17 and RAW_WORDS - len(MARKER_INDEXES) == PIXELS


def vax_f(buf: bytes, offset: int) -> float:
    """Decode a VAX F_floating value (PDP-11 word order, bias 128, 0.1f)."""
    b0, b1, b2, b3 = buf[offset : offset + 4]
    exponent = ((b1 & 0x7F) << 1) | (b0 >> 7)
    if exponent == 0:
        return 0.0
    return struct.unpack("<f", bytes((b2, b3, b0, b1)))[0] / 4.0


def decode(buf: bytes) -> dict:
    """Return header fields, marker words and the 16,384 detector words."""
    if len(buf) != FILE_BYTES:
        raise ValueError(f"size {len(buf)} != {FILE_BYTES}")
    words = struct.unpack(f"<{RAW_WORDS}h", buf[HEADER_BYTES:])
    markers = [words[k] for k in MARKER_INDEXES]
    pixels = [w for k, w in enumerate(words) if k % MARKER_PERIOD]
    return {
        "run_name": buf[2:23].decode("latin-1").rstrip(),
        "run_type": buf[RUNTYPE_OFFSET : RUNTYPE_OFFSET + 3],
        "det_type": buf[DETTYPE_OFFSET : DETTYPE_OFFSET + 6],
        "det_count": vax_f(buf, DETCNT_OFFSET),
        "beamstop_x_cm": vax_f(buf, BSTOP_X_OFFSET),
        "markers": markers,
        "pixels": pixels,
    }


def structure_problem(rec: dict) -> str | None:
    if rec["run_type"] != b"RAW":
        return f"run_type={rec['run_type']!r}"
    if not rec["det_type"].startswith(DETTYPE):
        return f"det_type={rec['det_type']!r}"
    if any(rec["markers"]):
        return f"nonzero_markers={rec['markers']}"
    if len(rec["pixels"]) != PIXELS:
        return "pixel_count"
    return None


def classify(buf: bytes) -> tuple[str, dict]:
    """Apply the pinned rule; return (decision, stats). decision 'keep' or reason."""
    try:
        rec = decode(buf)
    except ValueError as exc:
        return "structure", {"detail": str(exc)}
    problem = structure_problem(rec)
    px = rec["pixels"]
    total = sum(px)
    zeros = px.count(0)
    stats = {
        "run_name": rec["run_name"],
        "total_counts": total,
        "zero_pixels": zeros,
        "min": min(px),
        "max": max(px),
        "header_det_count": rec["det_count"],
        "beamstop_x_cm": rec["beamstop_x_cm"],
    }
    if problem:
        stats["detail"] = problem
        return "structure", stats
    if stats["min"] < 0:
        return "compressed_code", stats
    if abs(rec["det_count"] - total) > 0.5 + total * 2.0**-22:
        return "detcnt_mismatch", stats
    if rec["beamstop_x_cm"] <= BEAMSTOP_OUT_CM:
        return "beamstop_out", stats
    if total < MIN_TOTAL_COUNTS:
        return "low_total", stats
    if zeros > MAX_ZERO_PIXELS:
        return "sparse", stats
    return "keep", stats


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        for line in handle:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def local_name(row: dict) -> str:
    return f"{row['cycle']}__{row['experiment']}__{row['filename']}"


def data_root(repo_root: str, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else Path(repo_root) / p


# --------------------------------------------------------------------------
def cmd_check(args: argparse.Namespace) -> None:
    """Validate a list of freshly fetched .part files; rename good ones."""
    rows = {local_name(r): r for r in read_sources(Path(args.sources))}
    raw_dir = Path(args.raw_dir)
    good = bad = 0
    for name in Path(args.names).read_text(encoding="utf-8").split():
        row = rows[name]
        part = raw_dir / (name + ".part")
        if not part.is_file():
            bad += 1
            continue
        buf = part.read_bytes()
        if len(buf) != int(row["size_bytes"]) or hashlib.sha256(buf).hexdigest() != row["sha256"]:
            print(f"integrity_fail file={name} bytes={len(buf)}")
            part.unlink()
            bad += 1
            continue
        os.replace(part, raw_dir / name)
        good += 1
    print(f"batch_check ok={good} missing_or_bad={bad}")


def cmd_audit(args: argparse.Namespace) -> None:
    """Full post-download audit: integrity of every pinned file + structure."""
    rows = read_sources(Path(args.sources))
    raw_dir = Path(args.raw_dir)
    missing, integrity, structure = [], [], []
    for row in rows:
        name = local_name(row)
        path = raw_dir / name
        if not path.is_file():
            missing.append(name)
            continue
        buf = path.read_bytes()
        if len(buf) != int(row["size_bytes"]) or hashlib.sha256(buf).hexdigest() != row["sha256"]:
            integrity.append(name)
            continue
        try:
            rec = decode(buf)
            problem = structure_problem(rec)
        except ValueError as exc:
            problem = str(exc)
        if problem:
            structure.append((name, problem))
    report = {
        "pinned_files": len(rows),
        "missing": len(missing),
        "integrity_failures": len(integrity),
        "structure_failures": len(structure),
        "structure_failure_examples": structure[:20],
    }
    Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    if missing or integrity:
        raise SystemExit(f"FATAL: missing={len(missing)} integrity={len(integrity)}")
    # A handful of odd files is tolerated (build excludes them); a format
    # change across the selection is not.
    if len(structure) > 0.02 * len(rows):
        raise SystemExit(f"FATAL: {len(structure)} files fail VAX/ORNL structure checks")


def cmd_build(args: argparse.Namespace) -> None:
    root = data_root(args.repo_root, args.data_dir)
    rows = read_sources(Path(args.sources))
    raw_dir = root / "downloads" / DATASET_ID / "raw"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    decisions = {}
    counts: dict[str, int] = {}
    seen_content: dict[str, str] = {}
    index_rows = []
    per_cycle: dict[str, int] = {}
    experiments = set()
    for row in rows:
        name = local_name(row)
        buf = (raw_dir / name).read_bytes()
        if hashlib.sha256(buf).hexdigest() != row["sha256"]:
            raise SystemExit(f"FATAL: local file changed: {name}")
        decision, stats = classify(buf)
        payload = b""
        if decision == "keep":
            payload = struct.pack(f"<{PIXELS}h", *decode(buf)["pixels"])
            digest = hashlib.sha256(payload).hexdigest()
            if digest in seen_content:
                decision = "duplicate_content"
                stats["duplicate_of"] = seen_content[digest]
            else:
                seen_content[digest] = name
        counts[decision] = counts.get(decision, 0) + 1
        decisions[name] = {"decision": decision, **stats}
        if decision != "keep":
            continue
        sample_rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin"
        (root / sample_rel).write_bytes(payload)
        per_cycle[row["cycle"]] = per_cycle.get(row["cycle"], 0) + 1
        experiments.add((row["cycle"], row["experiment"]))
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": sample_rel,
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": PIXELS,
                "shape": [128, 128],
                "min": stats["min"],
                "max": stats["max"],
                "total_counts": stats["total_counts"],
                "zero_pixels": stats["zero_pixels"],
                "cycle": row["cycle"],
                "experiment": row["experiment"],
                "source_file": row["filename"],
                "source_url": row["url"],
                "source_sha256": row["sha256"],
                "sample_sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for item in index_rows:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
    with (filt_dir / "decisions.jsonl").open("w", encoding="utf-8") as handle:
        for name, item in decisions.items():
            handle.write(json.dumps({"file": name, **item}, sort_keys=True) + "\n")
    summary = {
        "pinned_files": len(rows),
        "decisions": dict(sorted(counts.items())),
        "kept_samples": len(index_rows),
        "kept_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "kept_values": sum(r["value_count"] for r in index_rows),
        "kept_experiments": len(experiments),
        "kept_cycles": len(per_cycle),
        "kept_per_cycle": dict(sorted(per_cycle.items())),
    }
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    if len(index_rows) < 50:
        raise SystemExit("FATAL: too few kept frames")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("--sources", required=True)
    p.add_argument("--raw-dir", required=True)
    p.add_argument("--names", required=True)
    p = sub.add_parser("audit")
    p.add_argument("--sources", required=True)
    p.add_argument("--raw-dir", required=True)
    p.add_argument("--report", required=True)
    p = sub.add_parser("build")
    p.add_argument("--sources", required=True)
    p.add_argument("--repo-root", required=True)
    p.add_argument("--data-dir", required=True)
    args = parser.parse_args()
    {"check": cmd_check, "audit": cmd_audit, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
