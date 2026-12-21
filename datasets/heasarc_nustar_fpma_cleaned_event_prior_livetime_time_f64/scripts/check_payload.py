#!/usr/bin/env python3
"""Semantic validation used by download.sh.

  check_payload.py evidence <html>
      The NASA SMD data-license page must still carry the CC0 sentence.
  check_payload.py all <evt_dir> <sources.tsv> <plan.tsv>
      Validate every pinned file, delete any invalid file (so a re-run
      refetches it) and write <plan.tsv> (file, size, naxis2, sha256).

Per-file checks against the pinned sources.tsv row: exact gzip size, clean
gzip (CRC) decode, every HDU's FITS CHECKSUM sums to -0, EVENTS DATASUM
matches, pinned header values (NAXIS1/NAXIS2/offsets/CHECKSUM/DATASUM/
TSTART/TSTOP/SOFTVER/CALDBVER), the regime checks, NAXIS2 >= 1000, TIME
finite, non-decreasing and inside [TSTART, TSTOP], PRIOR finite and >= 0.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import html
import math
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nustar_fits as nf  # noqa: E402

CC0_SENTENCE = ("data that is provided from a NASA-led mission including observations, engineering, "
                "calibration, and auxiliary data are licensed as Creative Commons Zero")


def fail(msg: str) -> None:
    print(f"INVALID {msg}", file=sys.stderr)
    raise SystemExit(1)


def check_evidence(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)))
    text = re.sub(r"\s+([.,])", r"\1", text)
    if CC0_SENTENCE not in text:
        fail(f"{path}: NASA SMD CC0 sentence not found")
    print("evidence_ok nasa_smd_cc0")


def load_sources(sources: Path) -> list[dict]:
    with sources.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def check_all(evt_dir: Path, sources: Path, plan: Path) -> None:
    rows = load_sources(sources)
    if len({r["obsid"] for r in rows}) != len(rows):
        fail("duplicate obsid in sources.tsv")
    out, bad = [], 0
    for i, pin in enumerate(rows, 1):
        path = evt_dir / pin["file_name"]
        try:
            sha = validate(path, pin)
        except (SystemExit, OSError) as exc:
            print(f"INVALID {pin['file_name']}: {exc!r}", file=sys.stderr)
            path.unlink(missing_ok=True)
            bad += 1
            continue
        out.append(f"{pin['file_name']}\t{pin['size_bytes']}\t{pin['naxis2']}\t{sha}\n")
        if i % 20 == 0:
            print(f"validated {i}/{len(rows)}", flush=True)
    if bad:
        fail(f"{bad} files failed semantic validation and were deleted; re-run download.sh")
    plan.write_text("file_name\tsize_bytes\tnaxis2\tsha256\n" + "".join(out), encoding="utf-8")
    print(f"validated_all files={len(out)}")


def validate(path: Path, pin: dict) -> str:
    obsid = pin["obsid"]
    gz = path.read_bytes()
    if len(gz) != int(pin["size_bytes"]):
        fail(f"{obsid}: size {len(gz)} != pinned {pin['size_bytes']}")
    if gz[:2] != b"\x1f\x8b":
        fail(f"{obsid}: not a gzip payload")
    try:
        raw = gzip.decompress(gz)
    except (OSError, EOFError) as exc:
        fail(f"{obsid}: gzip decode failed: {exc}")
    if len(raw) % nf.BLOCK:
        fail(f"{obsid}: FITS length {len(raw)} not a multiple of 2880")
    # Every HDU must satisfy the FITS checksum convention.
    pos, nhdu = 0, 0
    while pos < len(raw):
        cards, dpos = nf.read_header(raw, pos)
        end = dpos + nf.padded(nf.data_size(cards))
        if end > len(raw):
            fail(f"{obsid}: HDU {nhdu} overruns the file")
        if "CHECKSUM" in cards and nf.datasum(raw[pos:end]) != 0xFFFFFFFF:
            fail(f"{obsid}: HDU {nhdu} ({cards.get('EXTNAME', 'PRIMARY')}) CHECKSUM mismatch")
        pos, nhdu = end, nhdu + 1
    try:
        prim, ev, dpos = nf.find_events(raw)
        offs, naxis1, naxis2 = nf.scalar_d_offsets(ev)
    except nf.FitsError as exc:
        fail(f"{obsid}: {exc}")
    bad = nf.regime_problems(prim, ev, obsid)
    if bad:
        fail(f"{obsid}: regime {bad}")
    if nf.datasum(raw[dpos:dpos + nf.padded(nf.data_size(ev))]) != int(ev["DATASUM"]):
        fail(f"{obsid}: EVENTS DATASUM mismatch")
    for key, have in (("naxis1", naxis1), ("naxis2", naxis2), ("events_data_offset", dpos),
                      ("time_offset", offs["TIME"]), ("prior_offset", offs["PRIOR"]),
                      ("events_checksum", ev.get("CHECKSUM")), ("events_datasum", ev.get("DATASUM")),
                      ("tstart", ev.get("TSTART")), ("tstop", ev.get("TSTOP")),
                      ("softver", ev.get("SOFTVER")), ("caldbver", ev.get("CALDBVER"))):
        if str(have) != pin[key]:
            fail(f"{obsid}: {key}={have!r} differs from pin {pin[key]!r}")
    if naxis2 < nf.MIN_EVENTS:
        fail(f"{obsid}: NAXIS2={naxis2} below the {nf.MIN_EVENTS}-event cut")
    t0, t1 = float(ev["TSTART"]), float(ev["TSTOP"])
    prev = -math.inf
    to, po = offs["TIME"], offs["PRIOR"]
    for i in range(naxis2):
        row = dpos + i * naxis1
        (t,) = struct.unpack_from(">d", raw, row + to)
        (p,) = struct.unpack_from(">d", raw, row + po)
        if not math.isfinite(t) or t < prev or t < t0 or t > t1:
            fail(f"{obsid}: TIME {t!r} at row {i} not finite/non-decreasing/inside [TSTART,TSTOP]")
        if not math.isfinite(p) or p < 0.0:
            fail(f"{obsid}: PRIOR {p!r} at row {i} not finite or negative")
        prev = t
    return hashlib.sha256(gz).hexdigest()


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "evidence":
        check_evidence(Path(sys.argv[2]))
    elif len(sys.argv) == 5 and sys.argv[1] == "all":
        check_all(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    else:
        fail("usage: check_payload.py evidence <html> | all <dir> <sources.tsv> <plan.tsv>")


if __name__ == "__main__":
    main()
