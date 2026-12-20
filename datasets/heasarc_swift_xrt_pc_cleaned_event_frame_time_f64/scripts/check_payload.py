#!/usr/bin/env python3
"""Semantic validation used by download.sh.

  check_payload.py evidence <html>
      The NASA SMD data-license page must still carry the CC0 sentence.
  check_payload.py all <evt_dir> <sources.tsv> <plan.tsv>
      Run the evt check on every pinned file, delete any invalid file (so a
      re-run refetches it) and write <plan.tsv> (file, size, naxis2, sha256).
  check_payload.py evt <file.gz> <sources.tsv> <obsid>
      Validate one downloaded sw<obsid>xpcw3po_cl.evt.gz against its pinned
      sources.tsv row: exact gzip size, clean gzip (CRC) decode, every HDU's
      FITS CHECKSUM sums to -0, EVENTS DATASUM matches, pinned header values
      (NAXIS1/NAXIS2/CHECKSUM/DATASUM/TSTART/TSTOP/PROCVER), the regime
      checks, NAXIS2 >= 1000, and TIME finite, non-decreasing and inside
      [TSTART, TSTOP].  Prints the SHA-256 of the gzip file on success.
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
import swift_fits as sf  # noqa: E402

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


def check_evt(path: Path, sources: Path, obsid: str) -> None:
    rows = [r for r in load_sources(sources) if r["obsid"] == obsid]
    if len(rows) != 1:
        fail(f"{obsid}: expected exactly one sources.tsv row, found {len(rows)}")
    print(validate(path, rows[0]))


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
        if i % 250 == 0:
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
    if len(raw) % sf.BLOCK:
        fail(f"{obsid}: FITS length {len(raw)} not a multiple of 2880")
    # Every HDU must satisfy the FITS checksum convention.
    pos, nhdu = 0, 0
    while pos < len(raw):
        cards, dpos = sf.read_header(raw, pos)
        end = dpos + sf.padded(sf.data_size(cards))
        if end > len(raw):
            fail(f"{obsid}: HDU {nhdu} overruns the file")
        if "CHECKSUM" in cards and sf.datasum(raw[pos:end]) != 0xFFFFFFFF:
            fail(f"{obsid}: HDU {nhdu} ({cards.get('EXTNAME', 'PRIMARY')}) CHECKSUM mismatch")
        pos, nhdu = end, nhdu + 1
    try:
        prim, ev, dpos = sf.find_events(raw)
        toff, naxis1, naxis2 = sf.time_column(ev)
    except sf.FitsError as exc:
        fail(f"{obsid}: {exc}")
    bad = sf.regime_problems(prim, ev, obsid)
    if bad:
        fail(f"{obsid}: regime {bad}")
    if sf.datasum(raw[dpos:dpos + sf.padded(sf.data_size(ev))]) != int(ev["DATASUM"]):
        fail(f"{obsid}: EVENTS DATASUM mismatch")
    for key, have in (("naxis1", naxis1), ("naxis2", naxis2), ("events_data_offset", dpos),
                      ("time_offset", toff), ("events_checksum", ev.get("CHECKSUM")),
                      ("events_datasum", ev.get("DATASUM")), ("tstart", ev.get("TSTART")),
                      ("tstop", ev.get("TSTOP")), ("procver", ev.get("PROCVER"))):
        if str(have) != pin[key]:
            fail(f"{obsid}: {key}={have!r} differs from pin {pin[key]!r}")
    if naxis2 < sf.MIN_EVENTS:
        fail(f"{obsid}: NAXIS2={naxis2} below the {sf.MIN_EVENTS}-event cut")
    t0, t1 = float(ev["TSTART"]), float(ev["TSTOP"])
    prev = -math.inf
    for (t,) in struct.iter_unpack(">d", b"".join(
            raw[dpos + i * naxis1 + toff:dpos + i * naxis1 + toff + 8] for i in range(naxis2))):
        if not math.isfinite(t) or t < prev or t < t0 or t > t1:
            fail(f"{obsid}: TIME {t!r} not finite/non-decreasing/inside [TSTART,TSTOP]")
        prev = t
    return hashlib.sha256(gz).hexdigest()


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "evidence":
        check_evidence(Path(sys.argv[2]))
    elif len(sys.argv) == 5 and sys.argv[1] == "all":
        check_all(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    elif len(sys.argv) == 5 and sys.argv[1] == "evt":
        check_evt(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    else:
        fail("usage: check_payload.py evidence <html> | all <dir> <sources.tsv> <plan.tsv> | evt <file.gz> <sources.tsv> <obsid>")


if __name__ == "__main__":
    main()
