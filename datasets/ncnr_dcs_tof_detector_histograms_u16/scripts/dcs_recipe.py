#!/usr/bin/env python3
"""NCNR DCS TOF histograms recipe helper: download check/audit and build.

Subcommands
  check  --sources S --raw-dir D --names N   verify freshly fetched *.part files
                                             (size + server sha256), rename into place
  audit  --sources S --raw-dir D --report R  re-hash every pinned file and confirm
                                             the payloads are Octave-1-L DCS run files
  build  --sources S --repo-root R --data-dir D
                                             apply the pinned selection rule and emit
                                             one uint16 sample per kept run

Selection rule (rows are processed in sources.tsv order: cycle, try_rank):
  1. cycle quota: once KEEP_PER_CYCLE runs are kept for a cycle, the remaining
     candidates of that cycle are not decoded (decision not_needed_cycle_quota)
  2. gunzip + Octave-1-L parse failure        -> reject_parse_error
  3. no 'histodata' variable                  -> reject_no_histodata
  4. histodata not 1024 x 913 or precision != 7 (float64)
                                              -> exclude_shape_or_precision
  5. 'comments' matches CALIB_RE (vanadium, empty can, dark counts, background,
     blank, cadmium, alignment, test, white-beam mode, calibration)
                                              -> exclude_calibration_comment
  6. any value non-integral or negative       -> reject_nonintegral_or_negative
  7. any value > 65535                        -> reject_count_above_u16 (never clipped)
  8. zero fraction > MAX_ZERO_FRACTION        -> exclude_zero_fraction
  9. fewer than MIN_DISTINCT distinct values  -> exclude_low_information
 10. same 'user' string (normalized) as a run already kept in this cycle
                                              -> exclude_same_user_in_cycle
 11. payload identical to a kept sample       -> exclude_duplicate_payload
 12. otherwise keep.
"""
from __future__ import annotations

import argparse
import array
import collections
import gzip
import hashlib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import octave_bin as ob  # noqa: E402

DATASET_ID = "ncnr_dcs_tof_detector_histograms_u16"
SERIES_ID = "dcs_histodata_counts_u16"
BASE_URL = "https://www.ncnr.nist.gov/pub/ncnrdata/dcs/"
N_TCHAN = 1024
N_DET = 913
KEEP_PER_CYCLE = 2
MAX_ZERO_FRACTION = 0.65
MIN_DISTINCT = 16
U16_MAX = 65535
CALIB_RE = re.compile(
    r"\b(vanadium|vana|van|v[-_ ]?(?:foil|can|sheet|std|standard)|empty|mt|ec"
    r"|dark\s*(?:counts?|current)|darkcounts?|background|backgr\w*|bkg\w*|bgd|bgr|bck\w*"
    r"|blank|cadmium|cd|align\w*|tests?|testing|white\s*(?:beam|bm)|beam\s*off"
    r"|no\s*sample|calib\w*)\b|^\s*(?:v|dark)\b",
    re.IGNORECASE,
)
HEADER_VARS = ("comments", "user", "duration", "ch_wl", "ch_res", "ch_ms",
               "ch_srdenom", "tsdmin", "temp_setpoint", "start_date", "datamax")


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
    missing, mismatched, not_octave = [], [], []
    for row in rows:
        path = raw / local_name(row["path"])
        if not path.is_file():
            missing.append(row["path"])
            continue
        data = path.read_bytes()
        if len(data) != int(row["size_bytes"]) or hashlib.sha256(data).hexdigest() != row["sha256"]:
            mismatched.append(row["path"])
            continue
        try:
            head = gzip.GzipFile(fileobj=__import__("io").BytesIO(data)).read(64)
        except OSError:
            head = b""
        if not head.startswith(ob.MAGIC + b"\x00") or b"command" not in head:
            not_octave.append(row["path"])
    report = {
        "pinned": len(rows),
        "missing": len(missing),
        "mismatched": len(mismatched),
        "not_octave_dcs": len(not_octave),
        "missing_examples": missing[:20],
        "mismatched_examples": mismatched[:20],
        "not_octave_examples": not_octave[:20],
    }
    Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    if missing or mismatched:
        raise SystemExit("audit failed: missing or mismatched pinned files")
    if len(not_octave) > 0.02 * len(rows):
        raise SystemExit("audit failed: too many payloads are not gzip'd Octave-1-L DCS run files")
    print("audit ok")


def norm_user(s: str) -> str:
    return " ".join(s.lower().split())


def header_info(d: dict) -> dict:
    info = {}
    for k in HEADER_VARS:
        if k not in d:
            continue
        typ = d[k][0]
        try:
            info[k] = ob.text(d[k]) if typ in (5, 7) else ob.scalar(d[k])
        except ob.OctaveFormatError:
            pass
    return info


def decide(gz: bytes) -> tuple[str, dict, tuple | None]:
    """Steps 2-9 of the selection rule. Returns (decision, info, values)."""
    try:
        d = ob.parse(gzip.decompress(gz), want={"histodata"})
    except (ob.OctaveFormatError, OSError, EOFError, UnicodeDecodeError) as exc:
        return "reject_parse_error", {"error": str(exc)[:160]}, None
    info = header_info(d)
    if "histodata" not in d or d["histodata"][0] != 2:
        return "reject_no_histodata", info, None
    prec, rows, cols, vals = d["histodata"][1]
    info["histodata_shape"] = [rows, cols]
    info["histodata_precision"] = prec
    if rows != N_TCHAN or cols != N_DET or prec != 7:
        return "exclude_shape_or_precision", info, None
    if CALIB_RE.search(str(info.get("comments", ""))):
        return "exclude_calibration_comment", info, None
    for v in vals:
        if v < 0 or v != int(v):
            return "reject_nonintegral_or_negative", info, None
    vmax = max(vals)
    info["max"] = int(vmax)
    if vmax > U16_MAX:
        return "reject_count_above_u16", info, None
    zf = vals.count(0.0) / len(vals)
    info["zero_fraction"] = round(zf, 6)
    if zf > MAX_ZERO_FRACTION:
        return "exclude_zero_fraction", info, None
    if len(set(vals)) < MIN_DISTINCT:
        return "exclude_low_information", info, None
    return "candidate", info, vals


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
    kept_per_cycle: dict[str, int] = collections.Counter()
    users_per_cycle: dict[str, set] = collections.defaultdict(set)
    seen_payload: dict[str, str] = {}
    reasons = collections.Counter()
    index_rows = []
    total_bytes = 0
    with (filt_dir / "decisions.jsonl").open("w", encoding="utf-8") as dec:
        for row in rows:
            cycle = row["cycle"]
            entry = {"path": row["path"], "cycle": cycle, "try_rank": int(row["try_rank"])}
            if kept_per_cycle[cycle] >= KEEP_PER_CYCLE:
                decision, info, vals = "not_needed_cycle_quota", {}, None
            else:
                data = (raw / local_name(row["path"])).read_bytes()
                if hashlib.sha256(data).hexdigest() != row["sha256"]:
                    raise SystemExit(f"local file does not match pinned sha256: {row['path']}")
                decision, info, vals = decide(data)
                if decision == "candidate":
                    user = norm_user(str(info.get("user", "")))
                    payload = array.array("H", (int(v) for v in vals))
                    if sys.byteorder != "little":
                        payload.byteswap()
                    blob = payload.tobytes()
                    digest = hashlib.sha256(blob).hexdigest()
                    if user in users_per_cycle[cycle]:
                        decision = "exclude_same_user_in_cycle"
                    elif digest in seen_payload:
                        decision = "exclude_duplicate_payload"
                        entry["duplicate_of"] = seen_payload[digest]
                    else:
                        decision = "keep"
                        seen_payload[digest] = row["path"]
                        users_per_cycle[cycle].add(user)
                        kept_per_cycle[cycle] += 1
                        name = local_name(row["path"])[: -len(".dcs.gz")] + ".u16le.bin"
                        (out_dir / name).write_bytes(blob)
                        total_bytes += len(blob)
                        index_rows.append({
                            "dataset_id": DATASET_ID,
                            "series_id": SERIES_ID,
                            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
                            "numeric_kind": "uint",
                            "bit_width": 16,
                            "endianness": "little",
                            "element_size_bytes": 2,
                            "sample_size_bytes": len(blob),
                            "value_count": len(payload),
                            "sample_shape": [N_DET, N_TCHAN],
                            "sample_axes": ["detector", "tof_channel"],
                            "layout": "detector_major (Octave column-major histodata[1024 tchan x 913 det] as stored)",
                            "min": min(payload),
                            "max": max(payload),
                            "zero_fraction": info["zero_fraction"],
                            "sample_sha256": digest,
                            "source_path": row["path"],
                            "source_url": BASE_URL + row["path"],
                            "source_sha256": row["sha256"],
                            "cycle": cycle,
                            "duration_s": info.get("duration"),
                            "wavelength_angstrom": info.get("ch_wl"),
                            "chopper_resolution_mode": info.get("ch_res"),
                            "master_speed_rpm": info.get("ch_ms"),
                            "speed_ratio_denominator": info.get("ch_srdenom"),
                            "tsdmin_us": info.get("tsdmin"),
                            "temp_setpoint_k": info.get("temp_setpoint"),
                            "start_date": info.get("start_date"),
                        })
            reasons[decision] += 1
            entry["decision"] = decision
            for key in ("error", "histodata_shape", "histodata_precision", "max",
                        "zero_fraction", "comments", "user", "duration", "ch_wl"):
                if key in info:
                    entry[key] = info[key]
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
        "years": sorted({r["cycle"][:4] for r in index_rows}),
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
