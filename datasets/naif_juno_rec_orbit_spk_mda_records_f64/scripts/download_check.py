#!/usr/bin/env python3
"""Payload validation for download.sh (and reused by build.py).

  download_check.py files SOURCES_TSV
  download_check.py size SOURCES_TSV NAME
  download_check.py check SOURCES_TSV SEGMENTS_TSV NAME PATH   -> prints sha256

`check` rejects a file unless its size and MD5 equal the PDS volume pins, it
is a BIG-IEEE DAF/SPK with an intact FTP string, its whole summary chain
(forward NEXT and backward PREV links, ending at BWARD) yields the pinned
number of summaries, and every pinned Juno/Jupiter type-1 segment is present
with the same descriptor (ordinal, word range, ET coverage) and a valid
type-1 layout. No other summary may match the keep rule.
"""
from __future__ import annotations

import csv
import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_type1 as spk  # noqa: E402


def load(path: str) -> list[dict]:
    with open(path, encoding="ascii", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def keep(s: dict) -> bool:
    return s["type"] == 1 and s["target"] == -61 and s["center"] == 5 and s["frame"] == 1


def check_file(src: dict, seg_rows: list[dict], path: Path) -> tuple[str, list[dict], dict]:
    data = path.read_bytes()
    name = src["file_name"]
    if len(data) != int(src["size_bytes"]):
        raise spk.SPKError(f"{name}: {len(data)} bytes, pinned {src['size_bytes']}")
    if hashlib.md5(data).hexdigest() != src["md5"]:
        raise spk.SPKError(f"{name}: MD5 differs from the PDS checksum.tab pin")
    fr = spk.parse_file_record(data[:1024])
    if fr["format"] != src["format"] or (fr["fward"], fr["bward"], fr["free"]) != (int(src["fward"]), int(src["bward"]), int(src["free"])):
        raise spk.SPKError(f"{name}: file record differs from pins")
    if len(data) < (fr["free"] - 1) * 8:
        raise spk.SPKError(f"{name}: file shorter than FREE address")
    summaries = spk.walk_summaries(fr, lambda n: data[(n - 1) * 1024 : n * 1024])
    if len(summaries) != int(src["n_summaries"]):
        raise spk.SPKError(f"{name}: {len(summaries)} summaries, pinned {src['n_summaries']}")
    kept = [s for s in summaries if keep(s)]
    pins = [r for r in seg_rows if r["file_name"] == name]
    if len(kept) != len(pins) or len(kept) != int(src["n_kept_segments"]):
        raise spk.SPKError(f"{name}: {len(kept)} kept segments, pinned {len(pins)}")
    for s, p in zip(kept, pins):
        got = (s["ordinal"], s["summary_record"], s["begin"], s["end"], repr(s["et_begin"]), repr(s["et_end"]))
        want = (int(p["ordinal"]), int(p["summary_record"]), int(p["begin_word"]), int(p["end_word"]), p["et_begin"], p["et_end"])
        if got != want:
            raise spk.SPKError(f"{name}: segment descriptor {got} differs from pin {want}")
        if spk.type1_record_count(s["end"] - s["begin"] + 1) != int(p["n_records"]):
            raise spk.SPKError(f"{name}: segment {s['ordinal']} record count differs from pin")
    return hashlib.sha256(data).hexdigest(), kept, fr


def main() -> None:
    cmd = sys.argv[1]
    if cmd == "files":
        for row in load(sys.argv[2]):
            print(row["file_name"])
    elif cmd == "size":
        print(next(r["size_bytes"] for r in load(sys.argv[2]) if r["file_name"] == sys.argv[3]))
    elif cmd == "check":
        sources, segments, name, path = load(sys.argv[2]), load(sys.argv[3]), sys.argv[4], Path(sys.argv[5])
        src = next(r for r in sources if r["file_name"] == name)
        try:
            digest, kept, fr = check_file(src, segments, path)
            endian = fr["endian"]
            data = path.read_bytes()
            for s in kept:  # full structural validation of each kept segment
                spk.split_type1(data[(s["begin"] - 1) * 8 : s["end"] * 8], endian, s["et_begin"], s["et_end"], f"{name}#{s['ordinal']}")
        except spk.SPKError as exc:
            print(f"INVALID: {exc}", file=sys.stderr)
            sys.exit(2)
        print(digest)
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
