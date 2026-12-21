#!/usr/bin/env python3
"""Validation helper called by download.sh and imported by build.py (no
network I/O here).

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
import spk_rover as spk  # noqa: E402


def load_tsv(path: str | Path) -> list[dict]:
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
    """Shared by download.sh and build.py.

    Returns {"sha256", "header", "segments": [(segment, decoded)], "x_le": bytes}.
    Raises spk.SPKError on any mismatch with the pins or any semantic defect.
    """
    name = row["file_name"]
    rover = row["rover"]
    if len(blob) != int(row["size_bytes"]):
        raise spk.SPKError(f"{name}: {len(blob)} bytes, pinned {row['size_bytes']}")
    sha = hashlib.sha256(blob).hexdigest()
    if row["sha256"] not in ("", "-") and sha != row["sha256"]:
        raise spk.SPKError(f"{name}: sha256 {sha} != pinned {row['sha256']}")
    if row["md5"] not in ("", "-") and hashlib.md5(blob).hexdigest() != row["md5"]:
        raise spk.SPKError(f"{name}: md5 differs from the PDS4 label pin {row['md5']}")
    header, summaries = spk.read_kernel(blob)
    got = (header["binary_format"], header["fward"], header["bward"], len(summaries))
    want = (row["binary_format"], int(row["fward"]), int(row["bward"]), int(row["segment_count"]))
    if got != want:
        raise spk.SPKError(f"{name}: (format, FWARD, BWARD, segments)={got} != pinned {want}")
    segs = spk.select_rover_segments(summaries, rover)
    if len(segs) != int(row["rover_segment_count"]) or len(segs) != len(seg_rows):
        raise spk.SPKError(f"{name}: {len(segs)} rover segments, pinned {row['rover_segment_count']}")
    decoded = []
    x_parts = []
    total = 0
    for seg, pin in zip(segs, sorted(seg_rows, key=lambda r: int(r["ordinal"]))):
        got = (seg["start_word"], seg["end_word"], repr(seg["et_begin"]), repr(seg["et_end"]))
        want = (int(pin["start_word"]), int(pin["end_word"]), pin["et_begin"], pin["et_end"])
        if got != want:
            raise spk.SPKError(f"{name}: rover segment {pin['ordinal']} descriptor {got} != pinned {want}")
        dec = spk.decode_type9(blob, seg, header["endian"])
        if dec["n"] != int(pin["n"]) or dec["degree"] != int(pin["degree"]):
            raise spk.SPKError(f"{name}: segment {pin['ordinal']} N/degree {dec['n']}/{dec['degree']} != pinned")
        states = dec["states"]
        nonzero_v = sum(1 for i in range(dec["n"]) for k in (3, 4, 5) if states[6 * i + k] != 0.0)
        if nonzero_v:
            raise spk.SPKError(f"{name}: {nonzero_v} non-zero velocity words in rover segment {pin['ordinal']}")
        for i in range(dec["n"]):
            r2 = states[6 * i] ** 2 + states[6 * i + 1] ** 2 + states[6 * i + 2] ** 2
            if not 3300.0 ** 2 < r2 < 3450.0 ** 2:
                raise spk.SPKError(f"{name}: state {i} radius {r2 ** 0.5:.3f} km is not on the Mars surface")
        decoded.append((seg, dec))
        x_parts.append(spk.x_bytes_le(blob, seg, header["endian"], dec["n"]))
        total += dec["n"]
    if total != int(row["n_total"]):
        raise spk.SPKError(f"{name}: {total} states, pinned {row['n_total']}")
    # Abutting segments share their boundary state: check it is the same state.
    for (_, a), (_, b) in zip(decoded, decoded[1:]):
        if a["epochs"][-1] != b["epochs"][0] or list(a["states"][-6:]) != list(b["states"][:6]):
            raise spk.SPKError(f"{name}: abutting rover segments do not share their boundary state")
    return {"sha256": sha, "header": header, "segments": decoded, "x_le": b"".join(x_parts)}


def check_label(row: dict, path: Path) -> str:
    body = path.read_bytes()
    sha = hashlib.sha256(body).hexdigest()
    if sha != row["label_sha256"]:
        raise SystemExit(f"{path.name}: sha256 {sha} != pinned {row['label_sha256']}")
    text = body.decode("utf-8", errors="replace")
    name = row["file_name"]
    if row["rover"] == "msl":
        if f'"{name}"' not in text or '"MSL-M-SPICE-6-V1.0"' not in text:
            raise SystemExit(f"{path.name}: does not describe {name}")
    elif f"<file_name>{name}</file_name>" not in text:
        raise SystemExit(f"{path.name}: does not describe {name}")
    return sha


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "files" and len(argv) == 3:
        for row in load_tsv(argv[2]):
            print(row["rover"], row["file_name"], row["size_bytes"], row["label_name"])
        return 0
    if cmd == "check-kernel" and len(argv) == 6:
        sources, segments = load_tsv(argv[2]), load_tsv(argv[3])
        name = argv[4]
        row = source_row(sources, name)
        seg_rows = [r for r in segments if r["file_name"] == name]
        try:
            facts = validate_kernel(row, seg_rows, Path(argv[5]).read_bytes())
        except spk.SPKError as exc:
            print(f"INVALID: {exc}", file=sys.stderr)
            return 1
        print(facts["sha256"])
        return 0
    if cmd == "check-label" and len(argv) == 5:
        row = source_row(load_tsv(argv[2]), argv[3])
        print(check_label(row, Path(argv[4])))
        return 0
    raise SystemExit(__doc__)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
