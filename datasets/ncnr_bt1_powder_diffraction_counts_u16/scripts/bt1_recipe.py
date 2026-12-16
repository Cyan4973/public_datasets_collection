#!/usr/bin/env python3
"""NCNR BT-1 recipe tool: download checks, download audit, and build.

  check  --sources S --raw-dir D --names N   verify freshly fetched <name>.part
                                             files (size + sha256), rename the
                                             good ones into place, delete bad
  audit  --sources S --raw-dir D --report R  every pinned file present with
                                             exact size/sha256; ICP header
                                             sanity over the whole set
  build  --sources S --repo-root R --data-dir D

Local file name of a pinned source: its path with '/' replaced by '__'.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bt1_parse  # noqa: E402

DATASET_ID = "ncnr_bt1_powder_diffraction_counts_u16"
SERIES_ID = "bt1_cu311_detector_counts_u16"
KEEP_MONO = "CU311"
KEEP_NDET = 32
MIN_DISTINCT = 16  # near-empty background scans (e.g. closed shutter) carry < 16 distinct counts
MIN_VALUES = 1000
U16_MAX = 65535
HEADER_FAIL_MAX_FRACTION = 0.05
BASE_URL = "https://www.ncnr.nist.gov/pub/ncnrdata/bt1/"


def local_name(path: str) -> str:
    return path.replace("/", "__")


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        for line in handle:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_check(args) -> None:
    pinned = {local_name(r["path"]): r for r in read_sources(Path(args.sources))}
    raw = Path(args.raw_dir)
    ok = bad = 0
    for name in Path(args.names).read_text(encoding="utf-8").split():
        row = pinned[name]
        part = raw / (name + ".part")
        if not part.is_file():
            bad += 1
            continue
        if part.stat().st_size == int(row["size_bytes"]) and sha256_file(part) == row["sha256"]:
            os.replace(part, raw / name)
            ok += 1
        else:
            print(f"bad payload (size/sha256 mismatch): {row['path']}")
            part.unlink()
            bad += 1
    print(f"batch_check ok={ok} missing_or_bad={bad}")


def cmd_audit(args) -> None:
    rows = read_sources(Path(args.sources))
    raw = Path(args.raw_dir)
    missing, mismatched = [], []
    header_fail = 0
    tags = collections.Counter()
    for row in rows:
        path = raw / local_name(row["path"])
        if not path.is_file():
            missing.append(row["path"])
            continue
        data = path.read_bytes()
        if len(data) != int(row["size_bytes"]) or hashlib.sha256(data).hexdigest() != row["sha256"]:
            mismatched.append(row["path"])
            continue
        first = data.split(b"\n", 1)[0].decode("latin-1").strip()
        m = bt1_parse.LINE1_RE.match(first)
        if not m:
            header_fail += 1
        else:
            tags[(m.group("tag"), m.group("type"))] += 1
    report = {
        "pinned": len(rows),
        "missing": len(missing),
        "mismatched": len(mismatched),
        "header_pattern_failures": header_fail,
        "tag_type_counts": {f"{k[0]}/{k[1]}": v for k, v in sorted(tags.items())},
        "missing_examples": missing[:20],
        "mismatched_examples": mismatched[:20],
    }
    Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    if missing or mismatched:
        raise SystemExit("audit failed: missing or mismatched pinned files")
    if header_fail > HEADER_FAIL_MAX_FRACTION * len(rows):
        raise SystemExit("audit failed: too many files without an ICP header line (not BT-1 raw files)")
    if tags.get(("NEUT", "RAW"), 0) < 0.5 * len(rows):
        raise SystemExit("audit failed: fewer than half of the files are NEUT/RAW scans")
    print("audit ok")


def decide(text: str) -> tuple[str, dict | None, list[int] | None]:
    """Return (decision, parsed, detector-major values)."""
    try:
        rec = bt1_parse.parse(text)
    except bt1_parse.BT1NotAngleScan as exc:
        return "exclude_not_angle_scan", {"error": str(exc)[:160]}, None
    except bt1_parse.BT1Error as exc:
        return "reject_parse_error", {"error": str(exc)[:160]}, None
    if rec["type"] != "RAW":
        return "exclude_type_not_raw", rec, None
    if rec["tag"] != "NEUT":
        return "exclude_preset_not_neut", rec, None
    if rec["ndet"] != KEEP_NDET:
        return "exclude_ndet_not_32", rec, None
    if rec["mono"] != KEEP_MONO:
        return "exclude_mono_not_cu311", rec, None
    values = bt1_parse.detector_major(rec["steps"])
    if len(values) < MIN_VALUES:
        return "exclude_short_scan", rec, None
    if max(values) > U16_MAX:
        return "reject_count_above_u16", rec, None
    if max(values) == 0:
        return "exclude_all_zero", rec, None
    if len(set(values)) < MIN_DISTINCT:
        return "exclude_low_information", rec, None
    return "keep", rec, values


def cmd_build(args) -> None:
    repo_root = Path(args.repo_root)
    data_root = Path(args.data_dir)
    if not data_root.is_absolute():
        data_root = repo_root / data_root
    rows = read_sources(Path(args.sources))
    raw = data_root / "downloads" / DATASET_ID / "raw"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    seen_payload: dict[str, str] = {}
    reasons = collections.Counter()
    index_rows = []
    total_bytes = 0
    with (filt_dir / "decisions.jsonl").open("w", encoding="utf-8") as dec:
        for row in rows:
            src = raw / local_name(row["path"])
            data = src.read_bytes()
            if hashlib.sha256(data).hexdigest() != row["sha256"]:
                raise SystemExit(f"local file does not match pinned sha256: {row['path']}")
            decision, rec, values = decide(data.decode("latin-1"))
            extra = {}
            if values is not None:
                payload = array.array("H", values)
                if sys.byteorder != "little":
                    payload.byteswap()
                blob = payload.tobytes()
                digest = hashlib.sha256(blob).hexdigest()
                if digest in seen_payload:
                    decision = "exclude_duplicate_payload"
                    extra["duplicate_of"] = seen_payload[digest]
                else:
                    seen_payload[digest] = row["path"]
                    name = local_name(row["path"])[: -len(".bt1")] + ".u16le.bin"
                    (out_dir / name).write_bytes(blob)
                    total_bytes += len(blob)
                    n_steps = len(rec["steps"])
                    index_rows.append({
                        "dataset_id": DATASET_ID,
                        "series_id": SERIES_ID,
                        "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                        "numeric_kind": "uint",
                        "bit_width": 16,
                        "endianness": "little",
                        "element_size_bytes": 2,
                        "sample_size_bytes": len(blob),
                        "value_count": len(values),
                        "sample_shape": [rec["ndet"], n_steps],
                        "sample_axes": ["detector", "step"],
                        "layout": "detector_major",
                        "min": min(values),
                        "max": max(values),
                        "sample_sha256": digest,
                        "source_path": row["path"],
                        "source_url": BASE_URL + row["path"],
                        "source_sha256": row["sha256"],
                        "cycle": row["path"].split("/")[0],
                        "n_steps": n_steps,
                        "n_det": rec["ndet"],
                        "npts_header": rec["npts_header"],
                        "file_layout": rec["layout"],
                        "monochromator": rec["mono"],
                        "wavelength_angstrom": rec["wavelength"],
                        "monitor_preset": rec["monitor"],
                        "prefactor": rec["prefactor"],
                    })
            reasons[decision] += 1
            entry = {"path": row["path"], "decision": decision}
            if rec is not None:
                for key in ("error", "tag", "type", "mono", "ndet", "layout"):
                    if key in rec:
                        entry[key] = rec[key]
                if "steps" in rec:
                    entry["n_steps"] = len(rec["steps"])
            entry.update(extra)
            dec.write(json.dumps(entry, sort_keys=True) + "\n")
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {
        "sources": len(rows),
        "decisions": dict(sorted(reasons.items())),
        "samples": len(index_rows),
        "values": sum(r["value_count"] for r in index_rows),
        "bytes": total_bytes,
        "cycles": len({r["cycle"] for r in index_rows}),
    }
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    if not index_rows:
        raise SystemExit("no samples kept")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--sources", required=True)
    c.add_argument("--raw-dir", required=True)
    c.add_argument("--names", required=True)
    a = sub.add_parser("audit")
    a.add_argument("--sources", required=True)
    a.add_argument("--raw-dir", required=True)
    a.add_argument("--report", required=True)
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    args = ap.parse_args()
    {"check": cmd_check, "audit": cmd_audit, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
