#!/usr/bin/env python3
"""Validation helper called by download.sh (no network I/O here).

Subcommands
  files SOURCES                             "rover file_name size_bytes label_name" per pinned kernel
  check-kernel SOURCES SEGMENTS FILE PATH   full semantic check of a downloaded kernel; prints its sha256
  check-label SOURCES FILE PATH             pinned label sha256 and identity check
"""
from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ck_rsm as ck  # noqa: E402


def load_tsv(path: str) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows:
        raise SystemExit(f"{path} is empty")
    return rows


def source_row(sources: list[dict], name: str) -> dict:
    for row in sources:
        if row["file_name"] == name:
            return row
    raise SystemExit(f"{name} is not pinned in sources.tsv")


def validate_kernel(row: dict, seg_rows: list[dict], blob: bytes) -> dict:
    """Shared by download.sh and build.py. Returns parsed kernel facts."""
    name = row["file_name"]
    rover = row["rover"]
    if len(blob) != int(row["size_bytes"]):
        raise ck.CKError(f"{name}: {len(blob)} bytes, pinned {row['size_bytes']}")
    sha = hashlib.sha256(blob).hexdigest()
    if row["sha256"] not in ("", "-") and sha != row["sha256"]:
        raise ck.CKError(f"{name}: sha256 {sha} != pinned {row['sha256']}")
    if row["md5"] not in ("", "-") and hashlib.md5(blob).hexdigest() != row["md5"]:
        raise ck.CKError(f"{name}: md5 differs from the PDS4 label pin {row['md5']}")
    header, summaries = ck.read_kernel(blob)
    got = (header["binary_format"], header["fward"], header["bward"], len(summaries))
    want = (row["binary_format"], int(row["fward"]), int(row["bward"]), int(row["segment_count"]))
    if got != want:
        raise ck.CKError(f"{name}: (format, FWARD, BWARD, segments)={got} != pinned {want}")
    ck.check_known_pairs(summaries, rover)
    if len(seg_rows) != len(summaries):
        raise ck.CKError(f"{name}: {len(summaries)} descriptors, {len(seg_rows)} pinned")
    for ordinal, (s, pin) in enumerate(zip(summaries, seg_rows)):
        want_d = (int(pin["instrument"]), int(pin["frame"]), int(pin["data_type"]), int(pin["av_flag"]),
                  int(pin["start_word"]), int(pin["end_word"]), float(pin["sclk_begin"]), float(pin["sclk_end"]))
        got_d = (s["instrument"], s["frame"], s["data_type"], s["av_flag"], s["start_word"], s["end_word"], s["sclk_begin"], s["sclk_end"])
        if int(pin["ordinal"]) != ordinal or got_d != want_d:
            raise ck.CKError(f"{name} segment {ordinal}: descriptor {got_d} != pinned {want_d}")
    gimbals = {}
    for gimbal in ("azimuth", "elevation"):
        axis = ck.GIMBALS[(rover, gimbal)][2]
        parts = []
        n_total = nints_total = 0
        worst = 0.0
        for ordinal, s in ck.gimbal_segments(summaries, rover, gimbal):
            raw = blob[(s["start_word"] - 1) * 8 : s["end_word"] * 8]
            result = ck.split_type3(raw, header["endian"], s, axis, label=f"{name} segment {ordinal}")
            pin = seg_rows[ordinal]
            if (result["n"], result["nints"]) != (int(pin["n"]), int(pin["nints"])):
                raise ck.CKError(f"{name} segment {ordinal}: (N, NINTS) differs from pin")
            parts.append((ordinal, result))
            n_total += result["n"]
            nints_total += result["nints"]
            worst = max(worst, result["max_quaternion_norm_deviation"])
        if (n_total, nints_total) != (int(row[f"{gimbal}_n"]), int(row[f"{gimbal}_nints"])):
            raise ck.CKError(f"{name} {gimbal}: totals ({n_total}, {nints_total}) differ from pin")
        gimbals[gimbal] = {"parts": parts, "n": n_total, "nints": nints_total, "max_norm_dev": worst}
    return {"sha256": sha, "header": header, "summaries": summaries, "gimbals": gimbals}


def cmd_files(args: list[str]) -> None:
    for row in load_tsv(args[0]):
        print(row["rover"], row["file_name"], row["size_bytes"], row["label_name"])


def cmd_check_kernel(args: list[str]) -> None:
    sources_path, segments_path, name, path = args
    row = source_row(load_tsv(sources_path), name)
    seg_rows = [r for r in load_tsv(segments_path) if r["file_name"] == name]
    facts = validate_kernel(row, seg_rows, Path(path).read_bytes())
    print(facts["sha256"])


def cmd_check_label(args: list[str]) -> None:
    sources_path, name, path = args
    row = source_row(load_tsv(sources_path), name)
    raw = Path(path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if digest != row["label_sha256"]:
        raise SystemExit(f"{path}: sha256 {digest} != pinned {row['label_sha256']}")
    text = raw.decode("utf-8", errors="replace")
    if row["rover"] == "msl":
        if f'PRODUCT_ID                   = "{name}"' not in text:
            raise SystemExit(f"{path}: PRODUCT_ID mismatch")
    elif f"<file_name>{name}</file_name>" not in text or f"<md5_checksum>{row['md5']}</md5_checksum>" not in text:
        raise SystemExit(f"{path}: file_name / md5_checksum mismatch")
    print(f"label ok {path}")


COMMANDS = {"files": (cmd_files, 1), "check-kernel": (cmd_check_kernel, 4), "check-label": (cmd_check_label, 3)}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        raise SystemExit(__doc__)
    func, arity = COMMANDS[sys.argv[1]]
    if len(sys.argv) - 2 != arity:
        raise SystemExit(f"{sys.argv[1]} expects {arity} arguments")
    try:
        func(sys.argv[2:])
    except ck.CKError as error:
        raise SystemExit(f"invalid CK payload: {error}") from error
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
